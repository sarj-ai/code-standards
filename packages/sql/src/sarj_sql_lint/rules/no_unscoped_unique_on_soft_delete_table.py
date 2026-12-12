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
    has_inline_primary_key,
    has_inline_unique,
    has_not_null,
    is_authored_postgres_migration,
    parse_migration_schema,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_sql_lint.rules._schema_invariants import MigrationSchema, TableDef


_SOFT_DELETE = re.compile(r"\bdeleted_at\b", re.IGNORECASE)
_UNIQUE = re.compile(r"\bUNIQUE\b", re.IGNORECASE)


@final
class NoUnscopedUniqueOnSoftDeleteTable(Rule):
    id = "no-unscoped-unique-on-soft-delete-table"
    code = "SARJ148"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Avoid unscoped UNIQUE constraints on tables with soft-delete deleted_at columns.",
        rationale=(
            "A table-wide UNIQUE constraint on a soft-delete table (one with a nullable deleted_at column) retains "
            "deleted rows in the unique index, permanently blocking re-creation of a new active record with the "
            "same natural key."
        ),
        remediation=(
            "Replace the unscoped UNIQUE constraint with a partial unique index scoped to live rows: "
            "CREATE UNIQUE INDEX ... ON table_name (col) WHERE deleted_at IS NULL."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks CREATE TABLE definitions (and same-migration ALTER TABLE ADD CONSTRAINT UNIQUE statements for tables created in the same file) in authored PostgreSQL migrations; dumps, generated migrations, down migrations, ClickHouse/MySQL/SQLite files, and COPY input are excluded.",
            "Applies only when the table declares a nullable deleted_at column; UNIQUE constraints that include deleted_at, PRIMARY KEY constraints, and superkeys containing the table's PRIMARY KEY (such as composite foreign-key targets) are excluded.",
            "ALTER TABLE statements targeting a soft-delete table created in an earlier migration are not checked because table columns are not resolved across files.",
        ),
        examples={
            "unscoped-unique-on-soft-delete": RuleExample(
                title="Unscoped UNIQUE on email permanently blocks re-creating a soft-deleted user",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_users.sql": (
                        "CREATE TABLE app_user (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  email TEXT NOT NULL UNIQUE,\n"
                        "  deleted_at TIMESTAMPTZ\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_users.sql",
                expected_count=1,
                public=True,
            ),
            "partial-unique-index-on-soft-delete": RuleExample(
                title="Partial unique index scopes uniqueness to active rows where deleted_at IS NULL",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_users.sql": (
                        "CREATE TABLE app_user (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  email TEXT NOT NULL,\n"
                        "  deleted_at TIMESTAMPTZ\n"
                        ");\n"
                        "CREATE UNIQUE INDEX idx_app_user_email_active\n"
                        "  ON app_user (email) WHERE deleted_at IS NULL;\n"
                    )
                },
                focus_path="supabase/migrations/001_users.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if (
            _SOFT_DELETE.search(source) is None
            or _UNIQUE.search(source) is None
            or not is_authored_postgres_migration(path, source)
        ):
            return []
        schema = parse_migration_schema(source)
        findings: list[Diagnostic] = []
        for table in schema.tables:
            if not _is_soft_delete_table(schema, table):
                continue
            for offset, key_desc in _unscoped_uniques(schema, table):
                location = source_location(source, offset)
                findings.append(self._diagnostic(path, location.line, location.column, key_desc))
        return findings

    def _diagnostic(self, path: Path, line: int, col: int, key_desc: str) -> Diagnostic:
        return Diagnostic(
            path=path,
            line=line,
            col=col,
            code=self.code,
            message=(
                f"Unscoped UNIQUE ({key_desc}) on a soft-delete table with nullable `deleted_at` prevents "
                "re-creating records after soft deletion. Use a partial unique index "
                "`CREATE UNIQUE INDEX ... WHERE deleted_at IS NULL` instead."
            ),
            severity=DefaultLevel.WARNING,
        )


def _is_soft_delete_table(schema: MigrationSchema, table: TableDef) -> bool:
    deleted_col = table.columns.get("deleted_at")
    return (
        deleted_col is not None
        and not has_not_null(deleted_col)
        and not schema.is_set_not_null_later(table.table_key, "deleted_at")
    )


def _unscoped_uniques(schema: MigrationSchema, table: TableDef) -> list[tuple[int, str]]:
    matches: list[tuple[int, str]] = []
    for column in table.column_order:
        col_name = clean_column_key(column)
        if col_name != "deleted_at" and not has_inline_primary_key(column) and has_inline_unique(column):
            matches.append((column_source_offset(table.offset, column), col_name))
    for spec in (*table.table_uniques, *schema.alter_uniques(table.table_key)):
        if "deleted_at" in spec.columns or (table.pk_columns and table.pk_columns.issubset(spec.columns)):
            continue
        matches.append((spec.offset, ", ".join(spec.columns)))
    return matches
