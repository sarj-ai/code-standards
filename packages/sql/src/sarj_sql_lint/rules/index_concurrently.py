from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dbmate_transactional,
    in_dbmate_down_section,
    is_dump_file,
    is_postgres,
    mask_sql,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    source_location,
    sql_relation_key,
)


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


_DDL_START = rf"(?<!{POSTGRES_IDENTIFIER_CONTINUATION})"
_DDL_END = rf"(?!{POSTGRES_IDENTIFIER_CONTINUATION})"

PATTERN = re.compile(
    r"\bCREATE\s+(?:UNIQUE\s+)?INDEX(?>\s+)(?!CONCURRENTLY\b)",
    re.IGNORECASE,
)

_DROP_INDEX_RE = re.compile(
    rf"{_DDL_START}DROP\s+INDEX(?>\s+)(?!CONCURRENTLY{_DDL_END})",
    re.IGNORECASE,
)

_REINDEX_RE = re.compile(
    rf"{_DDL_START}REINDEX"
    rf"(?:\s*\((?P<options>[^)]*)\)\s*|\s+)"
    rf"(?P<kind>INDEX|TABLE|SCHEMA|DATABASE){_DDL_END}"
    rf"(?:\s+(?P<concurrently>CONCURRENTLY){_DDL_END})?",
    re.IGNORECASE,
)

_QUALIFIED_IDENTIFIER = (
    rf"{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*(?![A-Za-z0-9_$\u0080-\U0010ffff]|\s*\.)"
)
_QUALIFIED_IDENTIFIER_RE = re.compile(_QUALIFIED_IDENTIFIER)
_ON_TABLE_RE = re.compile(
    rf"(?<![A-Za-z0-9_$\u0080-\U0010ffff])ON\s+(?:ONLY\s+)?({_QUALIFIED_IDENTIFIER})", re.IGNORECASE
)

_CREATE_TABLE_RE = re.compile(
    r"\bCREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:(?:TEMP(?:ORARY)?|UNLOGGED)\s+)?TABLE\s+"
    rf"(?:IF\s+NOT\s+EXISTS\s+)?({_QUALIFIED_IDENTIFIER})",
    re.IGNORECASE,
)

_CREATE_INDEX_NAMED_RE = re.compile(
    rf"{_DDL_START}CREATE\s+(?:UNIQUE\s+)?INDEX\s+"
    rf"(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"
    rf"(?!ON{_DDL_END})({_QUALIFIED_IDENTIFIER})\s+"
    rf"ON\s+(?:ONLY\s+)?({_QUALIFIED_IDENTIFIER})",
    re.IGNORECASE,
)

_IF_EXISTS_RE = re.compile(rf"\s*IF\s+EXISTS{_DDL_END}", re.IGNORECASE)
_CASCADE_ONLY_RE = re.compile(r"CASCADE", re.IGNORECASE)
_RESTRICT_ONLY_RE = re.compile(r"RESTRICT", re.IGNORECASE)
_REINDEX_CONCURRENTLY_OPTION_RE = re.compile(r"CONCURRENTLY(?:(?:\s+|(?='))(?P<val>.+))?", re.IGNORECASE)
_PG_TEMP_SCHEMA_RE = re.compile(r"pg_temp(?:_\d+)?")
_TRUTHY_PG_BOOLEANS = frozenset({"true", "t", "on", "yes", "y", "1"})
_MIN_QUOTED_VALUE_LEN = 2


@dataclass(frozen=True, slots=True)
class _ScanState:
    path: Path
    source: str
    uncommented: str
    masked: str
    identifiers_masked: str
    code: str
    created: Mapping[tuple[str, ...], int]
    created_by_basename: Mapping[str, int]
    fresh_indexes: Mapping[tuple[str, ...], int]
    fresh_indexes_by_basename: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class _DropIndexTargets:
    targets: tuple[tuple[str, ...], ...]
    is_cascade: bool
    is_multi: bool
    all_parsed: bool


@final
class IndexConcurrently(Rule):
    id = "index-concurrently"
    code = "SARJ108"
    documentation = RuleDocumentation(
        summary="CREATE INDEX, DROP INDEX, or REINDEX without CONCURRENTLY — locks the table.",
        rationale=(
            "Building an index or running REINDEX normally blocks writes to an existing PostgreSQL table, "
            "and plain DROP INDEX takes ACCESS EXCLUSIVE on the table, blocking both reads and writes."
        ),
        remediation=(
            "Use CREATE INDEX CONCURRENTLY, DROP INDEX CONCURRENTLY, or REINDEX ... CONCURRENTLY "
            "in a nontransactional migration."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The same-file CREATE TABLE exemption preserves explicit schema differences and quoted identifier case.",
            "Explicit pg_temp and pg_temp_N targets are exempt because temporary tables cannot block writes from other sessions.",
            "Valid catalog qualifiers use schema/relation identity; the current database is not resolved.",
            "Mixed qualified/unqualified references with the same relation name remain potentially fresh; search_path is not resolved. UTF-8 names use ASCII-only unquoted case folding; escaped Unicode identifiers and server-side name truncation are not resolved.",
            "Conditional creation and transaction boundaries are not re-evaluated by the same-file exemption.",
            "DROP INDEX and REINDEX checks emit warnings on forward migrations only (dbmate migrate:down sections and *.down.sql files are skipped); DROP INDEX ... CASCADE and REINDEX SYSTEM are exempt because PostgreSQL forbids CONCURRENTLY there.",
        ),
        examples={
            "blocking-index-build": RuleExample(
                title="Blocking index build on an existing table",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/002_email_index.sql": "CREATE INDEX users_email_idx ON users(email);\n"},
                focus_path="migrations/002_email_index.sql",
                expected_count=1,
                public=True,
            ),
            "concurrent-index-build": RuleExample(
                title="Concurrent index build",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/002_email_index.sql": "CREATE INDEX CONCURRENTLY users_email_idx ON users(email);\n"
                },
                focus_path="migrations/002_email_index.sql",
                expected_count=0,
                public=True,
            ),
            "blocking-index-drop": RuleExample(
                title="Blocking index drop on an existing table",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/003_drop_email_index.sql": "DROP INDEX IF EXISTS users_email_idx;\n"},
                focus_path="migrations/003_drop_email_index.sql",
                expected_count=1,
                public=True,
                scenario="drop-index",
            ),
            "concurrent-index-drop": RuleExample(
                title="Concurrent index drop",
                outcome=ExampleOutcome.NO_MATCH,
                files={"migrations/003_drop_email_index.sql": "DROP INDEX CONCURRENTLY IF EXISTS users_email_idx;\n"},
                focus_path="migrations/003_drop_email_index.sql",
                expected_count=0,
                public=True,
                scenario="drop-index",
            ),
            "blocking-reindex": RuleExample(
                title="Blocking REINDEX on an existing index",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/004_reindex_email.sql": "REINDEX INDEX users_email_idx;\n"},
                focus_path="migrations/004_reindex_email.sql",
                expected_count=1,
                public=True,
                scenario="reindex",
            ),
            "concurrent-reindex": RuleExample(
                title="Concurrent REINDEX",
                outcome=ExampleOutcome.NO_MATCH,
                files={"migrations/004_reindex_email.sql": "REINDEX INDEX CONCURRENTLY users_email_idx;\n"},
                focus_path="migrations/004_reindex_email.sql",
                expected_count=0,
                public=True,
                scenario="reindex",
            ),
            "scalar-dollar-data": RuleExample(
                title="SQL keywords inside scalar dollar data are not executed",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_data.sql": "SELECT $data$CREATE INDEX orders_idx ON orders(id);$data$;\n"
                },
                focus_path="supabase/migrations/001_data.sql",
                expected_count=0,
                public=True,
                scenario="dollar-quoted-sql",
            ),
            "executable-dollar-body": RuleExample(
                title="Executable dollar-quoted migration SQL remains checked",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_body.sql": "DO $$ BEGIN CREATE INDEX orders_idx ON orders(id); END $$;\n"
                },
                focus_path="supabase/migrations/001_body.sql",
                expected_count=1,
                public=True,
                scenario="dollar-quoted-sql",
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if is_dump_file(source, path) or not is_postgres(source):
            return []

        state = _build_scan_state(path, source, self.code)
        diags = _check_create_indexes(state)
        if not path.name.lower().endswith(".down.sql"):
            diags.extend(_check_drop_indexes(state))
            diags.extend(_check_reindexes(state))

        diags.sort(key=lambda diag: (diag.line, diag.col))
        return diags


def _build_scan_state(path: Path, source: str, code: str) -> _ScanState:
    masked = mask_sql(source, mask_dollar_literals=True)
    uncommented = mask_sql_comments(source)
    identifiers_masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)

    created: dict[tuple[str, ...], int] = {}
    created_by_basename: dict[str, int] = {}
    for match in _CREATE_TABLE_RE.finditer(uncommented):
        if _is_live(masked, match.start()):
            name = sql_relation_key(match.group(1))
            created.setdefault(name, match.start())
            created_by_basename.setdefault(name[-1], match.start())

    fresh_indexes: dict[tuple[str, ...], int] = {}
    fresh_indexes_by_basename: dict[str, int] = {}
    for match in _CREATE_INDEX_NAMED_RE.finditer(identifiers_masked):
        if not _is_live(masked, match.start()):
            continue
        target_table = sql_relation_key(match.group(2))
        if _is_fresh_or_temp(target_table, match.start(), created, created_by_basename):
            idx_name = sql_relation_key(match.group(1))
            idx_key = (*target_table[:-1], idx_name[-1]) if len(target_table) > 1 else idx_name
            fresh_indexes.setdefault(idx_key, match.start())
            fresh_indexes_by_basename.setdefault(idx_name[-1], match.start())

    return _ScanState(
        path=path,
        source=source,
        uncommented=uncommented,
        masked=masked,
        identifiers_masked=identifiers_masked,
        code=code,
        created=created,
        created_by_basename=created_by_basename,
        fresh_indexes=fresh_indexes,
        fresh_indexes_by_basename=fresh_indexes_by_basename,
    )


def _check_create_indexes(state: _ScanState) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    for match in PATTERN.finditer(state.masked):
        pos = match.start()
        target = _target_table(state.uncommented, state.masked, match.end())
        if target is not None and _is_fresh_or_temp(target, pos, state.created, state.created_by_basename):
            continue
        location = source_location(state.source, pos)
        diags.append(
            Diagnostic(
                path=state.path,
                line=location.line,
                col=location.column,
                code=state.code,
                message=(
                    "Set `transaction:false` on this section’s `-- migrate:up` or `-- migrate:down` directive, replace `SET LOCAL` "
                    "timeouts with session `SET`/`RESET`, and use `CREATE INDEX CONCURRENTLY` — "
                    "dbmate otherwise runs it in a transaction where CONCURRENTLY is illegal."
                    if dbmate_transactional(state.source, pos) is True
                    else "Use `CREATE INDEX CONCURRENTLY` — a plain CREATE INDEX locks the table against writes for the whole build."
                ),
            )
        )
    return diags


def _is_live(masked: str, pos: int) -> bool:
    return pos < len(masked) and not masked[pos].isspace()


def _is_fresh_or_temp(
    target: tuple[str, ...],
    pos: int,
    created: Mapping[tuple[str, ...], int],
    created_by_basename: Mapping[str, int],
) -> bool:
    if target[:-1] == ("pg_temp",):
        return True
    created_at = (
        created_by_basename.get(target[-1], pos)
        if len(target) == 1
        else min(created.get(target, pos), created.get(target[-1:], pos))
    )
    return created_at < pos


def _target_table(source: str, masked: str, start: int) -> tuple[str, ...] | None:
    end = masked.find(";", start)
    stmt_end = len(masked) if end == -1 else end
    return next(
        (
            sql_relation_key(match.group(1))
            for match in _ON_TABLE_RE.finditer(source, start, stmt_end)
            if _is_live(masked, match.start())
        ),
        None,
    )


def _warning(state: _ScanState, pos: int, message: str) -> Diagnostic:
    location = source_location(state.source, pos)
    return Diagnostic(
        path=state.path,
        line=location.line,
        col=location.column,
        code=state.code,
        message=message,
        severity=DefaultLevel.WARNING,
    )


def _check_drop_indexes(state: _ScanState) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    for match in _DROP_INDEX_RE.finditer(state.identifiers_masked):
        pos = match.start()
        if not _is_live(state.masked, pos) or in_dbmate_down_section(state.source, pos):
            continue
        parsed = _drop_index_targets(state.identifiers_masked, state.masked, match.end())
        if parsed.is_cascade or (
            parsed.all_parsed
            and parsed.targets
            and all(
                _is_fresh_or_temp(target, pos, state.fresh_indexes, state.fresh_indexes_by_basename)
                for target in parsed.targets
            )
        ):
            continue
        transactional = dbmate_transactional(state.source, pos) is True
        if transactional and parsed.is_multi:
            message = (
                "Put each `DROP INDEX CONCURRENTLY` statement alone in its own dbmate `transaction:false` migration "
                "or section — a plain DROP INDEX takes ACCESS EXCLUSIVE on the table, and PostgreSQL forbids dropping "
                "multiple indexes concurrently in one statement or running CONCURRENTLY inside a transaction."
            )
        elif transactional:
            message = (
                "Run `DROP INDEX CONCURRENTLY` alone in its own dbmate `transaction:false` migration or section — "
                "a plain DROP INDEX takes ACCESS EXCLUSIVE on the table, and dbmate otherwise runs it in a transaction."
            )
        elif parsed.is_multi:
            message = (
                "Drop each index separately with `DROP INDEX CONCURRENTLY` — a plain DROP INDEX takes ACCESS EXCLUSIVE "
                "on the table, and PostgreSQL forbids dropping multiple indexes concurrently in one statement."
            )
        else:
            message = "Use `DROP INDEX CONCURRENTLY` — a plain DROP INDEX takes ACCESS EXCLUSIVE on the table."
        diags.append(_warning(state, pos, message))
    return diags


def _drop_index_targets(identifiers_masked: str, masked: str, start: int) -> _DropIndexTargets:
    end = masked.find(";", start)
    stmt_end = len(masked) if end == -1 else end
    if_exists = _IF_EXISTS_RE.match(masked[start:stmt_end])
    pos = start + (if_exists.end() if if_exists is not None else 0)

    targets: list[tuple[str, ...]] = []
    is_multi = False
    complete = True
    while pos < stmt_end:
        while pos < stmt_end and identifiers_masked[pos].isspace():
            pos += 1
        if pos >= stmt_end:
            complete = False
            break
        ident_match = _QUALIFIED_IDENTIFIER_RE.match(identifiers_masked, pos, stmt_end)
        if ident_match is None:
            complete = False
            break
        targets.append(sql_relation_key(ident_match.group(0)))
        pos = ident_match.end()
        while pos < stmt_end and identifiers_masked[pos].isspace():
            pos += 1
        if pos < stmt_end and identifiers_masked[pos] == ",":
            is_multi = True
            pos += 1
            continue
        break

    tail_masked = masked[pos:stmt_end].strip()
    is_cascade = complete and bool(targets) and _CASCADE_ONLY_RE.fullmatch(tail_masked) is not None
    all_parsed = (
        complete and bool(targets) and (not tail_masked or _RESTRICT_ONLY_RE.fullmatch(tail_masked) is not None)
    )
    return _DropIndexTargets(targets=tuple(targets), is_cascade=is_cascade, is_multi=is_multi, all_parsed=all_parsed)


def _check_reindexes(state: _ScanState) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    for match in _REINDEX_RE.finditer(state.masked):
        pos = match.start()
        if (
            in_dbmate_down_section(state.source, pos)
            or match.group("concurrently") is not None
            or (
                match.group("options") is not None
                and _reindex_options_concurrently(
                    state.uncommented,
                    state.masked,
                    match.start("options"),
                    match.end("options"),
                )
            )
            or _reindex_target_exempt(state, match.group("kind").upper(), match.end(), pos)
        ):
            continue
        message = (
            "Run `REINDEX ... CONCURRENTLY` alone in its own dbmate `transaction:false` migration or section — "
            "a plain REINDEX locks the table against writes, and dbmate otherwise runs it in a transaction."
            if dbmate_transactional(state.source, pos) is True
            else "Use `REINDEX ... CONCURRENTLY` — a plain REINDEX locks the table against writes for the duration of the rebuild."
        )
        diags.append(_warning(state, pos, message))
    return diags


def _reindex_options_concurrently(uncommented: str, masked: str, start: int, end: int) -> bool:
    concurrent = False
    comma_positions = [start + m.start() for m in re.finditer(r",", masked[start:end])]
    part_start = start
    for part_end in (*comma_positions, end):
        option = uncommented[part_start:part_end].strip()
        part_start = part_end + 1
        parsed = _REINDEX_CONCURRENTLY_OPTION_RE.fullmatch(option)
        if parsed is None:
            continue
        if (value := parsed.group("val")) is None:
            concurrent = True
            continue
        cleaned = value.strip()
        if len(cleaned) >= _MIN_QUOTED_VALUE_LEN and cleaned[0] == "'" and cleaned[-1] == "'":
            cleaned = cleaned[1:-1].strip()
        concurrent = cleaned.lower() in _TRUTHY_PG_BOOLEANS
    return concurrent


def _reindex_target_exempt(state: _ScanState, kind: str, start: int, pos: int) -> bool:
    end = state.masked.find(";", start)
    stmt_end = len(state.masked) if end == -1 else end
    ident_match = _QUALIFIED_IDENTIFIER_RE.search(state.identifiers_masked, start, stmt_end)
    if ident_match is None:
        return False
    target = sql_relation_key(ident_match.group(0))
    match kind:
        case "TABLE":
            return _is_fresh_or_temp(target, pos, state.created, state.created_by_basename)
        case "INDEX":
            return _is_fresh_or_temp(target, pos, state.fresh_indexes, state.fresh_indexes_by_basename)
        case "SCHEMA":
            return len(target) == 1 and _PG_TEMP_SCHEMA_RE.fullmatch(target[0]) is not None
        case _:
            return False
