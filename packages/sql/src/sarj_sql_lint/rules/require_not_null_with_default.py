from __future__ import annotations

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
from sarj_sql_lint.rules._schema_invariants import (
    clean_column_key,
    column_source_offset,
    default_expression,
    has_inline_primary_key,
    has_not_null,
    is_authored_postgres_migration,
    is_generated_or_identity,
    is_null_default,
    parse_migration_schema,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sqlglot import exp


_DEFAULT = re.compile(r"\bDEFAULT\b", re.IGNORECASE)


@final
class RequireNotNullWithDefault(Rule):
    id = "require-not-null-with-default"
    code = "SARJ143"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Require NOT NULL on columns that declare a non-null DEFAULT.",
        rationale=(
            "Declaring a concrete DEFAULT value indicates the column has a known fallback, yet omitting NOT NULL "
            "still permits explicit NULL writes. That turns booleans into accidental three-state logic and turns "
            "counters, timestamps, and JSONB containers into unexpected nullability hazards."
        ),
        remediation=(
            "Add NOT NULL to the column definition when NULL is not a distinct domain value, or remove the non-null "
            "DEFAULT (or use DEFAULT NULL) if absence is genuinely meaningful."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks CREATE TABLE column definitions and ALTER TABLE ADD COLUMN statements in authored PostgreSQL migrations; dumps, generated migrations, down migrations, ClickHouse/MySQL/SQLite files, and COPY input are excluded.",
            "Columns with DEFAULT NULL, PRIMARY KEY (inline or table-level), SERIAL types, generated/identity columns, or a subsequent ALTER TABLE ... ALTER COLUMN ... SET NOT NULL in the same migration are excluded.",
            "No automatic fix is applied because adding NOT NULL tightens the runtime schema contract and requires verifying that no writer intentionally stores NULL.",
        ),
        examples={
            "nullable-boolean-with-default": RuleExample(
                title="Boolean column with a non-null DEFAULT but no NOT NULL allows accidental tri-state NULL",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_account.sql": (
                        "CREATE TABLE account (\n  id UUID PRIMARY KEY,\n  is_active BOOLEAN DEFAULT TRUE\n);\n"
                    )
                },
                focus_path="supabase/migrations/001_account.sql",
                expected_count=1,
                public=True,
            ),
            "not-null-boolean-with-default": RuleExample(
                title="NOT NULL pairs with DEFAULT to guarantee a two-state boolean column",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_account.sql": (
                        "CREATE TABLE account (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  is_active BOOLEAN NOT NULL DEFAULT TRUE\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_account.sql",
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
            for column in table.column_order:
                col_name = clean_column_key(column)
                if (
                    col_name in table.pk_columns
                    or schema.is_set_not_null_later(table.table_key, col_name)
                    or not _needs_not_null(column)
                ):
                    continue
                location = source_location(source, column_source_offset(table.offset, column))
                findings.append(self._diagnostic(path, location.line, location.column, col_name))
        for added in schema.added_columns:
            col_name = clean_column_key(added.column)
            if schema.is_set_not_null_later(added.table_key, col_name) or not _needs_not_null(added.column):
                continue
            location = source_location(source, column_source_offset(added.offset, added.column))
            findings.append(self._diagnostic(path, location.line, location.column, col_name))
        return findings

    def _diagnostic(self, path: Path, line: int, col: int, column_name: str) -> Diagnostic:
        return Diagnostic(
            path=path,
            line=line,
            col=col,
            code=self.code,
            message=(
                f"Column `{column_name}` declares a non-null DEFAULT without NOT NULL, allowing accidental NULL "
                "inserts. Add NOT NULL or remove the non-null DEFAULT if NULL is an intentional state."
            ),
            severity=DefaultLevel.WARNING,
        )


def _needs_not_null(column: exp.ColumnDef) -> bool:
    if has_not_null(column) or has_inline_primary_key(column) or is_generated_or_identity(column):
        return False
    default = default_expression(column)
    return default is not None and not is_null_default(default)
