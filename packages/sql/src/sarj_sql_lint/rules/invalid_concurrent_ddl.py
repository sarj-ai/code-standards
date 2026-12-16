from __future__ import annotations

from bisect import bisect_right
from enum import StrEnum
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

from sqlglot import exp
from sqlglot.errors import SqlglotError

from sarj_sql_lint._postgres import parse_postgres
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dbmate_directives,
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_migration_source,
    is_postgres,
    mask_sql,
    mask_sql_comments,
    source_location,
    sql_comments,
)
from sarj_sql_lint.rules._copy_input import sql_before_copy_input
from sarj_sql_lint.rules._migration_timeouts import TimeoutSetting, migration_timeout_controls


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_sql_lint.rule_base import DbmateDirective


_NON_PRODUCTION = frozenset({"test", "tests", "testing", "__tests__", "clickhouse", "d1", "mariadb", "mysql", "sqlite"})
_RELATION = rf"{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART}){{0,2}}"
_DROP = re.compile(
    rf"\s*DROP\s+INDEX\s+CONCURRENTLY\s+(?:IF\s+EXISTS\s+)?"
    rf"(?P<targets>{_RELATION}(?:\s*,\s*{_RELATION})*)"
    r"(?:\s+(?P<option>CASCADE|RESTRICT))?\s*",
    re.IGNORECASE,
)
_REFRESH = re.compile(
    rf"\s*REFRESH\s+MATERIALIZED\s+VIEW\s+CONCURRENTLY\s+{_RELATION}\s+WITH\s+NO\s+DATA\s*",
    re.IGNORECASE,
)
_CREATE_HEAD = re.compile(r"\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+CONCURRENTLY\b", re.IGNORECASE)
_TX_MODE = (
    r"(?:ISOLATION\s+LEVEL\s+(?:SERIALIZABLE|REPEATABLE\s+READ|READ\s+COMMITTED|READ\s+UNCOMMITTED)"
    r"|READ\s+(?:WRITE|ONLY)|(?:NOT\s+)?DEFERRABLE)"
)
_BEGIN = re.compile(
    rf"\s*(?:BEGIN(?:\s+(?:WORK|TRANSACTION))?|START\s+TRANSACTION)"
    rf"(?:\s+{_TX_MODE}(?:(?:\s*,\s*|\s+){_TX_MODE})*)?\s*",
    re.IGNORECASE,
)
_END = re.compile(
    r"\s*(?:COMMIT|END|ROLLBACK|ABORT)(?:\s+(?:WORK|TRANSACTION))?"
    r"(?:\s+AND\s+(?P<no>NO\s+)?(?P<chain>CHAIN))?\s*",
    re.IGNORECASE,
)
_BEGIN_ATOMIC = re.compile(r"\bBEGIN\s+ATOMIC\b", re.IGNORECASE)
_PREPARE = re.compile(r"\s*PREPARE\s+TRANSACTION\b", re.IGNORECASE)
_NON_NEWLINE = re.compile(r"[^\r\n]")
_INDEX_TIMEOUTS = frozenset({TimeoutSetting.LOCK, TimeoutSetting.STATEMENT})
_INDEX_TIMEOUT_WORD = re.compile(r"\b(?:lock_timeout|statement_timeout)\b", re.IGNORECASE)


class _TransactionContext(StrEnum):
    EXPLICIT = "cannot execute inside a transaction block."
    DBMATE_TIMEOUT_BATCH = (
        "must run alone in its dbmate `transaction:false` section. "
        "A timeout statement in the same section puts the SQL batch in an implicit transaction."
    )


class _IndexRestriction(StrEnum):
    CREATE_TRANSACTION = "`CREATE INDEX CONCURRENTLY`"
    DROP_TRANSACTION = "`DROP INDEX CONCURRENTLY`"
    DROP_MULTIPLE_TARGETS = "`DROP INDEX CONCURRENTLY` accepts only one index per statement."
    DROP_CASCADE = "`DROP INDEX CONCURRENTLY` does not support `CASCADE`."
    REFRESH_NO_DATA = "`REFRESH MATERIALIZED VIEW CONCURRENTLY` cannot be combined with `WITH NO DATA`."

    def message(self, transaction: _TransactionContext | None) -> str:
        if self in {_IndexRestriction.CREATE_TRANSACTION, _IndexRestriction.DROP_TRANSACTION}:
            return f"{self.value} {transaction}"
        return self.value


class _Statement(NamedTuple):
    start: int
    text: str


@final
class InvalidConcurrentDdl(Rule):
    id = "invalid-concurrent-ddl"
    code = "SARJ125"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Keep concurrent PostgreSQL DDL in supported execution contexts.",
        rationale=(
            "PostgreSQL rejects concurrent index creation and removal inside a transaction block. "
            "dbmate sends each section as one query, so a timeout statement alongside a concurrent index "
            "command starts an implicit transaction even with transaction:false. "
            "Concurrent index removal also rejects multiple targets and CASCADE, and a concurrent "
            "materialized-view refresh cannot request WITH NO DATA."
        ),
        remediation=(
            "Run concurrent index commands outside a transaction, using transaction:false for the relevant "
            "dbmate section and keeping the concurrent command alone in that section. "
            "Drop one index per concurrent command without CASCADE. Choose either a "
            "concurrent populated refresh or a nonconcurrent WITH NO DATA refresh. Preserve deployment "
            "and atomicity requirements when changing transaction boundaries."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only authored PostgreSQL migrations are checked; tests, fixtures, dumps and recognized generator-owned migrations are excluded.",
            "Transaction proof comes from explicit BEGIN/START TRANSACTION or a valid dbmate up/down directive. COMMIT/END/ROLLBACK/ABORT, AND [NO] CHAIN and section boundaries are tracked; ROLLBACK TO a savepoint keeps the transaction active. Unknown caller transactions and other migration runners are not inferred.",
            "For complete, unambiguous dbmate sections with transaction:false, the rule detects SET or RESET of lock_timeout or statement_timeout in the same section as a concurrent index command.",
            "Only parseable CREATE INDEX CONCURRENTLY statements and complete DROP INDEX or REFRESH MATERIALIZED VIEW command forms are inspected. Dollar-quoted procedural and scalar bodies are ignored; SQL-standard BEGIN ATOMIC routine bodies cause file-level abstention. Dynamic SQL, REINDEX and external catalog restrictions are not inferred.",
            "A parsed COPY FROM STDIN command ends analysis, preserving earlier findings while ignoring inline native input and all later commands.",
            "One finding per command combines all demonstrated restrictions. No automatic transaction or DDL rewrite is safe.",
        ),
        examples={
            "transactional-concurrent-index": RuleExample(
                title="A concurrent index build cannot execute in the runner's transaction",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_index.sql": "-- migrate:up\nCREATE INDEX CONCURRENTLY account_email ON account(email);\n"
                },
                focus_path="migrations/001_index.sql",
                expected_count=1,
                public=False,
            ),
            "nontransactional-concurrent-index": RuleExample(
                title="The runner explicitly executes the concurrent index outside a transaction",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_index.sql": "-- migrate:up transaction:false\n"
                    "CREATE INDEX CONCURRENTLY account_email ON account(email);\n"
                    "-- migrate:down transaction:false\nDROP INDEX CONCURRENTLY account_email;\n"
                },
                focus_path="migrations/001_index.sql",
                expected_count=0,
                public=True,
            ),
            "batched-concurrent-index-timeout": RuleExample(
                title="A timeout statement puts a dbmate concurrent index build in an implicit transaction",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_index.sql": "-- migrate:up transaction:false\nSET lock_timeout = '5s';\n"
                    "CREATE INDEX CONCURRENTLY account_email ON account(email);\n"
                    "-- migrate:down transaction:false\nDROP INDEX CONCURRENTLY account_email;\n"
                },
                focus_path="migrations/001_index.sql",
                expected_count=1,
                public=True,
            ),
            "unsupported-concurrent-drop-options": RuleExample(
                title="A concurrent index drop supports one target without CASCADE",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/002_remove.sql": "DROP INDEX CONCURRENTLY IF EXISTS account_a, account_b CASCADE;\n"
                },
                focus_path="migrations/002_remove.sql",
                expected_count=1,
                public=False,
            ),
            "incompatible-refresh-options": RuleExample(
                title="A concurrent refresh cannot leave the view unpopulated",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/003_refresh.sql": "REFRESH MATERIALIZED VIEW CONCURRENTLY summary WITH NO DATA;\n"},
                focus_path="migrations/003_refresh.sql",
                expected_count=1,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = sql_before_copy_input(source)
        if not _supports_concurrent_ddl_analysis(path, source):
            return []
        directives = dbmate_directives(source)
        boundaries = tuple(directive.match.start() for directive in directives)
        timeout_batches = _dbmate_timeout_batches(source, directives, boundaries)
        section = -1
        transactional = False
        implicit_transaction: _TransactionContext | None = None
        findings: list[Diagnostic] = []
        for statement in _statements(source, section_starts=boundaries if timeout_batches else ()):
            current_section = bisect_right(boundaries, statement.start) - 1
            if current_section != section:
                section = current_section
                transactional = directives[section].transactional if section >= 0 else False
                implicit_transaction = _TransactionContext.DBMATE_TIMEOUT_BATCH if section in timeout_batches else None
            transactional = _transaction_after(statement.text, transactional=transactional)
            transaction = _TransactionContext.EXPLICIT if transactional else implicit_transaction
            restrictions = _index_restrictions(statement.text, in_transaction=transaction is not None)
            if not restrictions:
                continue
            location = source_location(source, statement.start)
            findings.append(
                Diagnostic(
                    path,
                    location.line,
                    location.column,
                    self.code,
                    " ".join(restriction.message(transaction) for restriction in restrictions),
                    severity=DefaultLevel.ERROR,
                )
            )
        return findings


def _supports_concurrent_ddl_analysis(path: Path, source: str) -> bool:
    upper = source.upper()
    return (
        "CONCURRENTLY" in upper
        and _NON_PRODUCTION.isdisjoint(part.casefold() for part in path.parts)
        and not is_dump_file(source, path)
        and not is_generated_migration(path, source)
        and is_migration_source(path, source)
        and is_postgres(source)
        and ("ATOMIC" not in upper or _BEGIN_ATOMIC.search(mask_sql(source, mask_dollar_literals=True)) is None)
    )


def _transaction_after(text: str, *, transactional: bool) -> bool:
    if _BEGIN.fullmatch(text) is not None:
        return True
    if (ended := _END.fullmatch(text)) is not None:
        return transactional and ended.group("chain") is not None and ended.group("no") is None
    return transactional and _PREPARE.match(text) is None


def _dbmate_timeout_batches(
    source: str, directives: tuple[DbmateDirective, ...], boundaries: tuple[int, ...]
) -> frozenset[int]:
    if (
        not directives
        or _INDEX_TIMEOUT_WORD.search(source) is None
        or not any(not directive.transactional for directive in directives)
        or tuple(directive.section for directive in directives) != ("up", "down") * (len(directives) // 2)
    ):
        return frozenset()
    comment_lines = {
        comment.line
        for comment in sql_comments(source, mask_dollar_literals=True)
        if not comment.block and comment.column == 1
    }
    if any(
        source_location(source, directive.match.start()).line not in comment_lines or "\n" in directive.match["header"]
        for directive in directives
    ):
        return frozenset()
    ends = (*boundaries[1:], len(source))
    return frozenset(
        section
        for section, directive in enumerate(directives)
        if not directive.transactional
        and any(
            control.setting in _INDEX_TIMEOUTS
            for control in migration_timeout_controls(source[boundaries[section] : ends[section]])
        )
    )


def _statements(source: str, *, section_starts: tuple[int, ...] = ()) -> Iterator[_Statement]:
    uncommented_chars = list(mask_sql_comments(source))
    for start, end in dollar_quoted_spans(source):
        uncommented_chars[start:end] = _NON_NEWLINE.sub(" ", source[start:end])
    uncommented = "".join(uncommented_chars)
    masked = mask_sql(uncommented, mask_dollar_literals=True)
    query_separators = [match.start() for match in re.finditer(r";", masked)]
    if section_starts:
        query_separators.extend(section_starts)
        query_separators.sort()
    start = 0
    for end in (*query_separators, len(masked)):
        text = uncommented[start:end]
        if text.strip():
            leading = len(text) - len(text.lstrip())
            yield _Statement(start + leading, text[leading:])
        start = end + 1


def _index_restrictions(text: str, *, in_transaction: bool) -> list[_IndexRestriction]:
    if (dropped := _DROP.fullmatch(text)) is not None:
        restrictions: list[_IndexRestriction] = []
        if in_transaction:
            restrictions.append(_IndexRestriction.DROP_TRANSACTION)
        if "," in mask_sql(dropped.group("targets")):
            restrictions.append(_IndexRestriction.DROP_MULTIPLE_TARGETS)
        if (dropped.group("option") or "").upper() == "CASCADE":
            restrictions.append(_IndexRestriction.DROP_CASCADE)
        return restrictions
    if _REFRESH.fullmatch(text) is not None:
        return [_IndexRestriction.REFRESH_NO_DATA]
    if in_transaction and _CREATE_HEAD.match(text) is not None and _is_concurrent_create(text):
        return [_IndexRestriction.CREATE_TRANSACTION]
    return []


def _is_concurrent_create(text: str) -> bool:
    try:
        parsed = parse_postgres(text)
    except SqlglotError, RecursionError:
        return False
    if len(parsed) != 1 or not isinstance(created := parsed[0], exp.Create):
        return False
    if not isinstance(index := created.args.get("this"), exp.Index) or not isinstance(
        params := index.args.get("params"), exp.IndexParameters
    ):
        return False
    return (
        created.args.get("kind") == "INDEX"
        and created.args.get("concurrently") is True
        and created.find(exp.Command) is None
        and bool(params.args.get("columns"))
        and (not created.args.get("exists") or isinstance(index.args.get("this"), exp.Identifier))
    )
