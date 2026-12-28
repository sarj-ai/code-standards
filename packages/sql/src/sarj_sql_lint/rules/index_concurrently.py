from __future__ import annotations

import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dbmate_transactional,
    is_dump_file,
    is_postgres,
    mask_sql,
    mask_sql_comments,
    source_location,
    sql_relation_key,
)


if TYPE_CHECKING:
    from pathlib import Path


_DDL_START = rf"(?<!{POSTGRES_IDENTIFIER_CONTINUATION})"
_DDL_END = rf"(?!{POSTGRES_IDENTIFIER_CONTINUATION})"

PATTERN = re.compile(
    rf"{_DDL_START}CREATE\s+(?:UNIQUE\s+)?INDEX(?>\s+)(?!CONCURRENTLY{_DDL_END})",
    re.IGNORECASE,
)


_QUALIFIED_IDENTIFIER = (
    rf"{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*(?![A-Za-z0-9_$\u0080-\U0010ffff]|\s*\.)"
)
_ON_TABLE_RE = re.compile(
    rf"(?<![A-Za-z0-9_$\u0080-\U0010ffff])ON\s+(?:ONLY\s+)?({_QUALIFIED_IDENTIFIER})", re.IGNORECASE
)

_CREATE_TABLE_RE = re.compile(
    rf"{_DDL_START}CREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:(?:TEMP(?:ORARY)?|UNLOGGED)\s+)?TABLE\s+"
    rf"(?:IF\s+NOT\s+EXISTS\s+)?({_QUALIFIED_IDENTIFIER})",
    re.IGNORECASE,
)


@final
class IndexConcurrently(Rule):
    id = "index-concurrently"
    code = "SARJ108"
    documentation = RuleDocumentation(
        summary="CREATE INDEX without CONCURRENTLY — locks the table against writes.",
        rationale="Building an index normally blocks writes to an existing PostgreSQL table for the duration of the build.",
        remediation=(
            "Use CREATE INDEX CONCURRENTLY in a nontransactional migration. With dbmate, give every concurrent build "
            "its own transaction:false section, because any other statement there starts an implicit transaction. "
            "In the section that runs just before it, drop the same index if it exists, because an interrupted build "
            "leaves an invalid index. Down sections run from last to first, so a rollback build is followed in the "
            "file by its drop."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The same-file CREATE TABLE exemption preserves explicit schema differences and quoted identifier case.",
            "Explicit pg_temp and pg_temp_N targets are exempt because temporary tables cannot block writes from other sessions.",
            "Valid catalog qualifiers use schema/relation identity; the current database is not resolved.",
            "Mixed qualified/unqualified references with the same relation name remain potentially fresh; search_path is not resolved. UTF-8 names use ASCII-only unquoted case folding; escaped Unicode identifiers and server-side name truncation are not resolved.",
            "Conditional creation and transaction boundaries are not re-evaluated by the same-file exemption.",
            "There is no autofix: a concurrent build gives up the migration's transaction and timeouts, and PostgreSQL rejects it on a partitioned table, which one file cannot show.",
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
        if is_dump_file(source, path):
            return []

        masked = mask_sql(source, mask_dollar_literals=True)
        uncommented = mask_sql_comments(source)
        if not is_postgres(source):
            return []

        created: dict[tuple[str, ...], int] = {}
        created_by_basename: dict[str, int] = {}
        for match in _CREATE_TABLE_RE.finditer(uncommented):
            if _is_live(masked, match.start()):
                name = sql_relation_key(match.group(1))
                created.setdefault(name, match.start())
                created_by_basename.setdefault(name[-1], match.start())

        diags: list[Diagnostic] = []
        for match in PATTERN.finditer(masked):
            pos = match.start()
            target = _target_table(uncommented, masked, match.end())
            if target is not None:
                if target[:-1] == ("pg_temp",):
                    continue
                created_at = (
                    created_by_basename.get(target[-1], pos)
                    if len(target) == 1
                    else min(created.get(target, pos), created.get(target[-1:], pos))
                )
                if created_at < pos:
                    continue
            location = source_location(source, pos)
            diags.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=(
                        "Give this build its own dbmate `transaction:false` section, with no `SET` timeout or other "
                        "statement, and use `CREATE INDEX CONCURRENTLY`. Run `DROP INDEX CONCURRENTLY IF EXISTS` "
                        "for the same index in the section that runs just before it, so a retry replaces the invalid "
                        "index an interrupted build leaves. dbmate rolls back from the last section to the first, so "
                        "for a `migrate:down` build that drop goes in the next `migrate:down` section of the file."
                        if dbmate_transactional(source, pos) is True
                        else "Use `CREATE INDEX CONCURRENTLY` — a plain CREATE INDEX locks the table against writes for the whole build."
                    ),
                )
            )
        return diags


def _is_live(masked: str, pos: int) -> bool:
    return pos < len(masked) and not masked[pos].isspace()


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
