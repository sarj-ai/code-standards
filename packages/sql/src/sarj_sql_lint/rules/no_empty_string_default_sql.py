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
    is_authored_postgres_migration,
    is_generated_or_identity,
    is_text_column,
    parse_migration_schema,
    string_literal_default,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sqlglot import exp


_DEFAULT = re.compile(r"\bDEFAULT\b", re.IGNORECASE)


@final
class NoEmptyStringDefaultSql(Rule):
    id = "no-empty-string-default-sql"
    code = "SARJ147"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Avoid empty-string DEFAULT '' sentinels on text columns.",
        rationale=(
            "Using DEFAULT '' on a text column encodes missing data as an empty-string sentinel rather than NULL, "
            "masking omitted fields during inserts and forcing queries to check both IS NULL and ''."
        ),
        remediation=(
            "Make the column nullable (omit NOT NULL and DEFAULT '') when absence is valid, or drop DEFAULT '' "
            "and require callers to supply a real non-empty value."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks CREATE TABLE column definitions and ALTER TABLE ADD COLUMN statements in authored PostgreSQL migrations; dumps, generated migrations, down migrations, ClickHouse/MySQL/SQLite files, and COPY input are excluded.",
            "Flags TEXT, VARCHAR, CHAR, and BPCHAR columns declaring DEFAULT '' (including explicit text casts such as ''::TEXT).",
            "Generated and identity columns are excluded.",
        ),
        examples={
            "empty-string-default": RuleExample(
                title="Empty string default hides missing descriptions behind a sentinel",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_group.sql": (
                        "CREATE TABLE team_group (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  description TEXT NOT NULL DEFAULT ''\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_group.sql",
                expected_count=1,
                public=True,
            ),
            "nullable-text-without-sentinel": RuleExample(
                title="Nullable text column represents absence with NULL instead of ''",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_group.sql": (
                        "CREATE TABLE team_group (\n  id UUID PRIMARY KEY,\n  description TEXT\n);\n"
                    )
                },
                focus_path="supabase/migrations/001_group.sql",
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
                if not _has_empty_string_default(column):
                    continue
                col_name = clean_column_key(column)
                location = source_location(source, column_source_offset(table.offset, column))
                findings.append(self._diagnostic(path, location.line, location.column, col_name))
        for added in schema.added_columns:
            if not _has_empty_string_default(added.column):
                continue
            col_name = clean_column_key(added.column)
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
                f"Text column `{column_name}` uses empty-string sentinel DEFAULT ''. Use a nullable column (NULL "
                "for absence) or remove DEFAULT '' so callers provide a real value."
            ),
            severity=DefaultLevel.WARNING,
        )


def _has_empty_string_default(column: exp.ColumnDef) -> bool:
    if is_generated_or_identity(column) or not is_text_column(column):
        return False
    if (default := default_expression(column)) is None:
        return False
    literal = string_literal_default(default)
    return literal is not None and not literal
