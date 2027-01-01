from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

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
    in_dbmate_down_section,
    is_dump_file,
    is_generated_migration,
    is_migration_source,
    is_mysql,
    is_postgres_migration,
    is_sqlite,
    locate,
    mask_sql,
    mask_sql_literals_and_comments,
    quoted_identifier_spans,
    redirect_to_model,
    source_location,
    split_statements,
    sql_code_matches,
    sql_relation_key,
)
from sarj_sql_lint.rules._copy_input import sql_before_copy_input


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_sql_lint.rule_base import SourceLocation


_DDL_START = rf"(?<!{POSTGRES_IDENTIFIER_CONTINUATION})"
_DDL_END = rf"(?!{POSTGRES_IDENTIFIER_CONTINUATION})"


@dataclass(frozen=True, slots=True)
class DdlCheck:
    pattern: re.Pattern[str]
    message: str
    mysql_supported: bool
    sqlite_supported: bool = True
    autofix_supported: bool = True


_CHECKS = (
    DdlCheck(
        re.compile(
            rf"{_DDL_START}CREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:(?:TEMP(?:ORARY)?|UNLOGGED)\s+)?TABLE(?>\s+)(?!IF\s+NOT\s+EXISTS\b)",
            re.ASCII | re.IGNORECASE,
        ),
        "`CREATE TABLE` without `IF NOT EXISTS` — use the supported existence guard.",
        mysql_supported=True,
    ),
    DdlCheck(
        re.compile(rf"{_DDL_START}ADD\s+COLUMN(?>\s+)(?!IF\s+NOT\s+EXISTS\b)", re.ASCII | re.IGNORECASE),
        "`ADD COLUMN` without `IF NOT EXISTS` — use the supported existence guard.",
        mysql_supported=False,
        sqlite_supported=False,
    ),
    DdlCheck(
        re.compile(
            rf"{_DDL_START}CREATE\s+(?:UNIQUE\s+)?INDEX(?>\s+)(?!CONCURRENTLY{_DDL_END}|IF\s+NOT\s+EXISTS\b)",
            re.ASCII | re.IGNORECASE,
        ),
        "`CREATE INDEX` without `IF NOT EXISTS` — use the supported existence guard.",
        mysql_supported=False,
    ),
    DdlCheck(
        re.compile(
            rf"{_DDL_START}CREATE\s+SCHEMA(?>\s+)(?!IF\s+NOT\s+EXISTS\b)",
            re.ASCII | re.IGNORECASE,
        ),
        "`CREATE SCHEMA` without `IF NOT EXISTS` — use the supported existence guard.",
        mysql_supported=True,
        sqlite_supported=False,
    ),
    DdlCheck(
        re.compile(
            rf"{_DDL_START}CREATE\s+(?:EXTENSION|(?:(?:TEMP(?:ORARY)?|UNLOGGED)\s+)?SEQUENCE|"
            r"MATERIALIZED\s+VIEW|FOREIGN\s+TABLE|COLLATION|SERVER|USER\s+MAPPING)"
            r"(?>\s+)(?!IF\s+NOT\s+EXISTS\b)",
            re.ASCII | re.IGNORECASE,
        ),
        "`CREATE` statement without `IF NOT EXISTS` — use the supported existence guard.",
        mysql_supported=False,
        sqlite_supported=False,
    ),
    DdlCheck(
        re.compile(rf"{_DDL_START}CREATE\s+STATISTICS(?>\s+)(?!IF\s+NOT\s+EXISTS\b)", re.ASCII | re.IGNORECASE),
        "`CREATE STATISTICS` without `IF NOT EXISTS` — use the supported existence guard; name unnamed statistics explicitly.",
        mysql_supported=False,
        sqlite_supported=False,
        autofix_supported=False,
    ),
    DdlCheck(
        re.compile(rf"{_DDL_START}DROP\s+TABLE(?>\s+)(?!IF\s+EXISTS\b)", re.ASCII | re.IGNORECASE),
        "`DROP TABLE` without `IF EXISTS` — use the supported existence guard.",
        mysql_supported=True,
    ),
    DdlCheck(
        re.compile(rf"{_DDL_START}DROP\s+INDEX(?>\s+)(?!(?:CONCURRENTLY\s+)?IF\s+EXISTS\b)", re.ASCII | re.IGNORECASE),
        "`DROP INDEX` without `IF EXISTS` — use the supported existence guard.",
        mysql_supported=False,
    ),
    DdlCheck(
        re.compile(rf"{_DDL_START}DROP\s+VIEW(?>\s+)(?!IF\s+EXISTS\b)", re.ASCII | re.IGNORECASE),
        "`DROP VIEW` without `IF EXISTS` — use the supported existence guard.",
        mysql_supported=True,
    ),
    DdlCheck(
        re.compile(
            rf"{_DDL_START}DROP\s+(?>ACCESS\s+METHOD|AGGREGATE|CAST|COLLATION|CONVERSION|DATABASE|DOMAIN|"
            r"EVENT\s+TRIGGER|EXTENSION|FOREIGN\s+(?:DATA\s+WRAPPER|TABLE)|FUNCTION|GROUP|"
            r"(?:PROCEDURAL\s+)?LANGUAGE|MATERIALIZED\s+VIEW|OPERATOR(?:\s+(?:CLASS|FAMILY))?|"
            r"POLICY|PROCEDURE|PUBLICATION|ROLE|ROUTINE|RULE|SCHEMA|SEQUENCE|SERVER|STATISTICS|"
            r"SUBSCRIPTION|TABLESPACE|TEXT\s+SEARCH\s+(?:CONFIGURATION|DICTIONARY|PARSER|TEMPLATE)|"
            r"TRANSFORM|TRIGGER|TYPE|USER(?:\s+MAPPING)?)"
            r"(?>\s+)(?!IF\s+EXISTS\b)",
            re.ASCII | re.IGNORECASE,
        ),
        "`DROP` statement without `IF EXISTS` — use the supported existence guard.",
        mysql_supported=False,
        sqlite_supported=False,
    ),
    DdlCheck(
        re.compile(
            rf"{_DDL_START}DROP\s+(?:COLUMN|CONSTRAINT|ATTRIBUTE)(?>\s+)(?!IF\s+EXISTS\b)", re.ASCII | re.IGNORECASE
        ),
        "`DROP COLUMN`/`CONSTRAINT`/`ATTRIBUTE` without `IF EXISTS` — use the supported existence guard.",
        mysql_supported=False,
        sqlite_supported=False,
    ),
)

_IDENTIFIER = rf"{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*"
_ALTER_TABLE = re.compile(
    rf"{_DDL_START}ALTER\s+(?:FOREIGN\s+)?TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{_IDENTIFIER}(?:\s*\*)?\s+",
    re.ASCII | re.IGNORECASE,
)
_IMPLICIT_COLUMN = re.compile(
    r"(?P<operation>ADD|DROP)\s+"
    rf"(?!(?:COLUMN|CONSTRAINT|CHECK|UNIQUE|PRIMARY|FOREIGN|NOT\s+NULL|IF\s+(?:NOT\s+)?EXISTS){_DDL_END})"
    rf"(?!EXCLUDE(?:\s*\(|\s+USING{_DDL_END}))"
    rf"{POSTGRES_IDENTIFIER_PART}",
    re.ASCII | re.IGNORECASE,
)
_DROP_GENERATED = re.compile(
    rf"ALTER\s+(?:COLUMN\s+)?{POSTGRES_IDENTIFIER_PART}\s+"
    r"DROP\s+(?:IDENTITY|EXPRESSION)\b(?!\s+IF\s+EXISTS\b)",
    re.ASCII | re.IGNORECASE,
)

_GUARDED_CONCURRENT_BUILD = re.compile(
    rf"{_DDL_START}CREATE\s+(?:UNIQUE\s+)?INDEX\s+CONCURRENTLY\s+IF\s+NOT\s+EXISTS\s+(?P<name>{_IDENTIFIER})",
    re.ASCII | re.IGNORECASE,
)
_INDEX_REPAIR = re.compile(
    rf"{_DDL_START}(?:(?P<drop>DROP)\s+INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+EXISTS\s+)?"
    r"|REINDEX\s+(?:\([^()]*\)\s*)?INDEX\s+(?:CONCURRENTLY\s+)?)"
    rf"(?P<names>{_IDENTIFIER}(?:\s*,\s*{_IDENTIFIER})*)",
    re.ASCII | re.IGNORECASE,
)
_NAME = re.compile(_IDENTIFIER, re.ASCII | re.IGNORECASE)
_VALIDITY_CHECK = re.compile(rf"{_DDL_START}indisvalid{_DDL_END}", re.ASCII | re.IGNORECASE)
_HIDDEN_FAILED_BUILD = (
    "A failed concurrent build can leave an invalid index. `IF NOT EXISTS` then makes the retry skip the build, "
    "and the migration is recorded as applied. Remove `IF NOT EXISTS` so that the retry fails visibly."
)


@final
class IdempotentDdl(Rule):
    id = "idempotent-ddl"
    code = "SARJ102"
    documentation = RuleDocumentation(
        summary="DDL omits a supported IF [NOT] EXISTS guard, or the guard hides a failed concurrent index build.",
        rationale="Supported existence guards help replay DDL after partial application. A transactional migration runner such as dbmate owns version tracking and rollback; this rule does not require every statement to be independently replayable. CREATE INDEX CONCURRENTLY is the exception: a failed build can leave an INVALID index, and IF NOT EXISTS makes the retry accept it. Queries cannot use that index, and a unique one may not enforce uniqueness.",
        remediation="Use the native IF NOT EXISTS or IF EXISTS form where this rule supports it. Keep ADD CONSTRAINT as plain DDL in versioned transactional migrations; do not synthesize catalog-query DO blocks or catch duplicate-object errors solely for replay. Build a concurrent index without IF NOT EXISTS so that a retry fails visibly, or run DROP INDEX CONCURRENTLY IF EXISTS for it in an earlier section of the same migration. With dbmate, several sections in one file need version 2.37 or later: older versions run only the first one or record the migration too early.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Checks native guards on table/index/schema/extension/sequence creation, materialized views, foreign tables, statistics, collations, servers and user mappings; PostgreSQL DROP object families; and ADD/DROP COLUMN, DROP CONSTRAINT/ATTRIBUTE and DROP IDENTITY/EXPRESSION.",
            "CREATE TYPE, CREATE DOMAIN, ADD CONSTRAINT and rename operations have no native replay guard and are excluded. CREATE INDEX CONCURRENTLY needs no guard. CREATE OR REPLACE is not required because replacing an existing definition changes behavior. An outer ALTER TABLE IF EXISTS does not guard missing columns and is not required.",
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS is a warning without a fix. It is accepted when the same migration drops an index of that name earlier, reindexes it later or reads pg_index.indisvalid for any index; schemas are not compared. dbmate down sections are ignored. A drop in dynamic SQL, REINDEX TABLE, a validity check in a later migration and a runner that repairs invalid indexes are not recognized.",
            "Dialect-specific DDL forms are checked only where the guard syntax is supported. Existence guards do not verify that an existing object's definition matches the intended schema.",
            "Analysis stops at COPY FROM STDIN because raw data framing and commands after its terminator are not modeled.",
            "Safe fixes add only supported PostgreSQL existence guards to parseable authored DDL. They intentionally make an existing or absent object a no-op on replay; stored function and procedure bodies, dumps, generator-owned files, unsupported syntax and other dialects remain unchanged.",
        ),
        examples={
            "unguarded-table-creation": RuleExample(
                title="Table creation that fails on replay",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/001_orders.sql": "CREATE TABLE orders (id BIGINT PRIMARY KEY);\n"},
                fixed_files={
                    "migrations/001_orders.sql": "CREATE TABLE IF NOT EXISTS orders (id BIGINT PRIMARY KEY);\n"
                },
                focus_path="migrations/001_orders.sql",
                expected_count=1,
                public=True,
            ),
            "guarded-table-creation": RuleExample(
                title="Replay-safe table creation",
                outcome=ExampleOutcome.NO_MATCH,
                files={"migrations/001_orders.sql": "CREATE TABLE IF NOT EXISTS orders (id BIGINT PRIMARY KEY);\n"},
                focus_path="migrations/001_orders.sql",
                expected_count=0,
                public=True,
            ),
            "unguarded-index-creation": RuleExample(
                title="An index creation that fails when replayed",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/001_orders.sql": "CREATE INDEX orders_total ON orders (total);\n"},
                fixed_files={
                    "migrations/001_orders.sql": "CREATE INDEX IF NOT EXISTS orders_total ON orders (total);\n"
                },
                focus_path="migrations/001_orders.sql",
                expected_count=1,
                public=True,
                scenario="index-existence",
            ),
            "guarded-index-creation": RuleExample(
                title="A replay-safe index creation",
                outcome=ExampleOutcome.NO_MATCH,
                files={"migrations/001_orders.sql": "CREATE INDEX IF NOT EXISTS orders_total ON orders (total);\n"},
                focus_path="migrations/001_orders.sql",
                expected_count=0,
                public=True,
                scenario="index-existence",
            ),
            "concurrent-index-creation": RuleExample(
                title="A concurrent index build that fails loudly on retry",
                outcome=ExampleOutcome.NO_MATCH,
                files={"migrations/001_orders.sql": "CREATE INDEX CONCURRENTLY orders_total ON orders (total);\n"},
                focus_path="migrations/001_orders.sql",
                expected_count=0,
            ),
            "guard-hides-failed-concurrent-build": RuleExample(
                title="A retry that accepts the invalid index of a failed build",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_orders.sql": "-- migrate:up transaction:false\n"
                    "CREATE INDEX CONCURRENTLY IF NOT EXISTS orders_total ON orders (total);\n\n"
                    "-- migrate:down transaction:false\nDROP INDEX CONCURRENTLY IF EXISTS orders_total;\n"
                },
                focus_path="migrations/001_orders.sql",
                expected_count=1,
                public=True,
                scenario="concurrent-index-retry",
            ),
            "retry-rebuilds-concurrent-index": RuleExample(
                title="A retry that removes what a failed build left behind",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_orders.sql": "-- migrate:up transaction:false\n"
                    "DROP INDEX CONCURRENTLY IF EXISTS orders_total;\n\n"
                    "-- migrate:down transaction:false\nDROP INDEX CONCURRENTLY IF EXISTS orders_total;\n\n"
                    "-- migrate:up transaction:false\n"
                    "CREATE INDEX CONCURRENTLY IF NOT EXISTS orders_total ON orders (total);\n\n"
                    "-- migrate:down transaction:false\nDROP INDEX CONCURRENTLY IF EXISTS orders_total;\n"
                },
                focus_path="migrations/001_orders.sql",
                expected_count=0,
                public=True,
                scenario="concurrent-index-retry",
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = sql_before_copy_input(source)
        if is_dump_file(source, path) or not is_migration_source(path, source):
            return []
        model_owned = is_generated_migration(path, source)

        findings = _native_guard_findings(source)
        if not (is_mysql(source) or is_sqlite(source)):
            for statement in split_statements(mask_sql_literals_and_comments(source, mask_dollar_literals=True)):
                text = "\n".join(fragment for _, fragment in statement)
                findings.extend(
                    (locate(statement, offset), message) for offset, message in _table_action_findings(text)
                )
        diags = [
            Diagnostic(path=path, line=location.line, col=location.column, code=self.code, message=message)
            for location, message in findings
        ]
        if is_postgres_migration(path, source):
            diags.extend(
                Diagnostic(
                    path, location.line, location.column, self.code, _HIDDEN_FAILED_BUILD, severity=DefaultLevel.WARNING
                )
                for location in _hidden_failed_builds(source)
            )
        return redirect_to_model(diags, model_owned=model_owned)


def _hidden_failed_builds(source: str) -> list[SourceLocation]:
    if "CONCURRENTLY" not in source.upper():
        return []
    code = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
    builds = [
        build
        for build in sql_code_matches(_GUARDED_CONCURRENT_BUILD, code)
        if not in_dbmate_down_section(source, build.start())
    ]
    if not builds or any(
        not in_dbmate_down_section(source, check.start())
        for check in _VALIDITY_CHECK.finditer(mask_sql_literals_and_comments(source))
    ):
        return []
    repairs = [
        (repair, {sql_relation_key(name.group())[-1] for name in _NAME.finditer(repair["names"])})
        for repair in sql_code_matches(_INDEX_REPAIR, code)
        if not in_dbmate_down_section(source, repair.start())
    ]
    return [
        source_location(source, build.start())
        for build in builds
        if not any(
            sql_relation_key(build["name"])[-1] in names and (repair.start() < build.start()) == bool(repair["drop"])
            for repair, names in repairs
        )
    ]


def _native_guard_findings(source: str) -> list[tuple[SourceLocation, str]]:
    checks = ddl_checks(source)
    findings: list[tuple[SourceLocation, str]] = []
    for statement in split_statements(mask_sql(source, mask_dollar_literals=True)):
        text = "\n".join(fragment for _, fragment in statement)
        text_upper = text.upper()
        if "CREATE" not in text_upper and "DROP" not in text_upper and "ADD" not in text_upper:
            continue
        for check in checks:
            findings.extend((locate(statement, match.start()), check.message) for match in check.pattern.finditer(text))
    return findings


def ddl_checks(source: str) -> list[DdlCheck]:
    if is_mysql(source):
        return [check for check in _CHECKS if check.mysql_supported]
    if is_sqlite(source):
        return [check for check in _CHECKS if check.sqlite_supported]
    return list(_CHECKS)


def _table_action_findings(text: str) -> list[tuple[int, str]]:
    findings: list[tuple[int, str]] = []
    for table in sql_code_matches(_ALTER_TABLE, text):
        for start, end in _action_ranges(text, table.end()):
            action = text[start:end]
            if match := _IMPLICIT_COLUMN.match(action):
                operation = match.group("operation").upper()
                guard = "IF NOT EXISTS" if operation == "ADD" else "IF EXISTS"
                findings.append((start, f"`{operation} COLUMN` without `{guard}` — use the supported existence guard."))
            elif _DROP_GENERATED.match(action):
                findings.append(
                    (
                        start,
                        "`DROP IDENTITY`/`DROP EXPRESSION` without `IF EXISTS` — use the supported existence guard.",
                    )
                )
    return findings


def _action_ranges(text: str, start: int) -> list[tuple[int, int]]:
    identifiers = dict(quoted_identifier_spans(text))
    ranges: list[tuple[int, int]] = []
    depth = 0
    cursor = start
    while cursor < len(text):
        if end := identifiers.get(cursor):
            cursor = end
            continue
        match text[cursor]:
            case "(":
                depth += 1
            case ")":
                depth -= 1
            case "," if depth == 0:
                ranges.append((start, cursor))
                start = cursor + 1
            case _:
                pass
        cursor += 1
    ranges.append((start, len(text)))
    return [(left + len(text[left:right]) - len(text[left:right].lstrip()), right) for left, right in ranges]
