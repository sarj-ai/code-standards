from __future__ import annotations

from collections.abc import Sequence
import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    source_location,
)
from sarj_sql_lint.rules._later_checks import is_checked_or_dropped_later
from sarj_sql_lint.rules._schema_invariants import (
    check_references_column,
    clean_column_key,
    column_source_offset,
    default_expression,
    is_authored_postgres_migration,
    is_generated_or_identity,
    is_text_column,
    parse_migration_schema,
    string_literal_default,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sqlglot import exp

    from sarj_sql_lint.rule_base import SourceLocation


_DEFAULT = re.compile(r"\bDEFAULT\b", re.IGNORECASE)
_STATUS_COLUMN_NAME = re.compile(r"^(?:status|state|phase|outcome|.+_(?:status|state))$", re.IGNORECASE)


@final
class RequireCheckOnDefaultedStatusText(Rule):
    id = "require-check-on-defaulted-status-text"
    code = "SARJ144"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Require a CHECK constraint on status/state text columns with literal defaults.",
        rationale=(
            "Using TEXT instead of PostgreSQL ENUM avoids rigid type migrations, but a status or state text column "
            "that declares a literal string DEFAULT (such as 'pending') signals a closed symbolic domain. Without a "
            "CHECK constraint, typos and retired states can be written unchecked by any writer or ad-hoc SQL."
        ),
        remediation=(
            "In CREATE TABLE, add an inline or table-level CHECK constraint enumerating the valid values, such as "
            "CHECK (status IN ('pending', 'active', 'completed')). For a column added to an existing table, use "
            "ALTER TABLE ... ADD CONSTRAINT ... CHECK (...) NOT VALID and run VALIDATE CONSTRAINT in a later migration, "
            "because an inline CHECK scans every row under an exclusive lock. When the migration has already run, leave "
            "it unchanged and add the constraint with NOT VALID in a new migration."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks CREATE TABLE column definitions and ALTER TABLE ADD COLUMN statements in authored PostgreSQL migrations; dumps, generated migrations, down migrations, ClickHouse/MySQL/SQLite files, and COPY input are excluded.",
            "Targets TEXT/VARCHAR/CHAR columns named status, state, phase, outcome, *_status, or *_state that declare a non-empty string literal DEFAULT.",
            "Any column-level, table-level, or same-migration ALTER TABLE ADD CONSTRAINT CHECK referencing the column satisfies this rule.",
            (
                "Later migrations under the same migrations directory satisfy it when they leave a CHECK that tests the "
                "column with IN or = ANY, or drop the column or table. Table renames and SET SCHEMA are followed; column and "
                "constraint renames, type changes, dynamic SQL and files over 1 MB are not."
            ),
        ),
        examples={
            "unconstrained-status-default": RuleExample(
                title="Status text column with a literal default has no CHECK constraint",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_job.sql": (
                        "CREATE TABLE job (\n  id UUID PRIMARY KEY,\n  status TEXT NOT NULL DEFAULT 'pending'\n);\n"
                    )
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=1,
                public=True,
            ),
            "constrained-status-default": RuleExample(
                title="CHECK constraint enforces the closed set of allowed status values",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_job.sql": (
                        "CREATE TABLE job (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed'))\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _DEFAULT.search(source) is None or not is_authored_postgres_migration(path, source):
            return []
        schema = parse_migration_schema(source)
        findings: list[Diagnostic] = []
        for table in schema.tables:
            checks = schema.all_checks(table.table_key)
            for column in table.column_order:
                col_name = clean_column_key(column)
                default_val = _defaulted_status_literal(column, col_name)
                if (
                    default_val is None
                    or _has_check_for_column(checks, col_name)
                    or is_checked_or_dropped_later(path, source, table, col_name)
                ):
                    continue
                location = source_location(source, column_source_offset(table.offset, column))
                advice = f"Add CHECK ({col_name} IN (...)) to constrain the closed domain."
                findings.append(self._diagnostic(path, location, col_name, default_val, advice))
        for added in schema.added_columns:
            col_name = clean_column_key(added.column)
            default_val = _defaulted_status_literal(added.column, col_name)
            if (
                default_val is None
                or _has_check_for_column(schema.all_checks(added.table_key), col_name)
                or is_checked_or_dropped_later(path, source, added, col_name)
            ):
                continue
            location = source_location(source, column_source_offset(added.offset, added.column))
            advice = (
                f"Add the constraint with ALTER TABLE ... ADD CONSTRAINT ... CHECK ({col_name} IN (...)) NOT VALID, "
                "then run VALIDATE CONSTRAINT in a later migration."
            )
            findings.append(self._diagnostic(path, location, col_name, default_val.replace("'", "''"), advice))
        return findings

    def _diagnostic(
        self, path: Path, location: SourceLocation, column_name: str, default_val: str, advice: str
    ) -> Diagnostic:
        return Diagnostic(
            path=path,
            line=location.line,
            col=location.column,
            code=self.code,
            message=(
                f"Status column `{column_name}` declares literal DEFAULT '{default_val}' without a CHECK constraint. "
                f"{advice}"
            ),
            severity=DefaultLevel.ERROR,
        )


def _defaulted_status_literal(column: exp.ColumnDef, col_name: str) -> str | None:
    if is_generated_or_identity(column) or not is_text_column(column):
        return None
    if _STATUS_COLUMN_NAME.match(col_name.strip('"')) is None:
        return None
    if (default := default_expression(column)) is None:
        return None
    return string_literal_default(default) or None


def _has_check_for_column(checks: Sequence[exp.Expr], col_name: str) -> bool:
    return any(check_references_column(check, col_name) for check in checks)
