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
    has_not_null,
    is_authored_postgres_migration,
    parse_migration_schema,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_sql_lint.rules._schema_invariants import MigrationSchema, TableDef, UniqueSpec


_UNIQUE = re.compile(r"\bUNIQUE\b", re.IGNORECASE)
_MIN_COMPOSITE_COLUMNS = 2


@final
class RequireExplicitNullsInUnique(Rule):
    id = "require-explicit-nulls-in-unique"
    code = "SARJ145"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Make NULL handling explicit on multi-column UNIQUE constraints with nullable columns.",
        rationale=(
            "In PostgreSQL, standard UNIQUE constraints treat NULL values as distinct, so UNIQUE (tenant_id, external_id) "
            "silently permits unlimited duplicate rows where external_id IS NULL. Authors frequently expect uniqueness "
            "to prevent duplicate null-valued combinations."
        ),
        remediation=(
            "Declare UNIQUE NULLS NOT DISTINCT (...) (PostgreSQL 15+) when at most one NULL row is allowed per key, "
            "UNIQUE NULLS DISTINCT (...) when rows with a NULL may repeat, or replace the constraint with a partial "
            "unique index CREATE UNIQUE INDEX ... WHERE nullable_col IS NOT NULL."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks multi-column UNIQUE constraints in CREATE TABLE and same-migration ALTER TABLE ADD CONSTRAINT statements in authored PostgreSQL migrations; dumps, generated migrations, down migrations, ClickHouse/MySQL/SQLite files, and COPY input are excluded.",
            "Constraints that specify NULLS NOT DISTINCT or NULLS DISTINCT, single-column UNIQUE constraints, constraints whose columns are all NOT NULL or PRIMARY KEY, and superkeys that contain the table's PRIMARY KEY (such as composite foreign-key targets) are excluded.",
            "ALTER TABLE ADD CONSTRAINT UNIQUE targeting a table defined in an earlier migration is not checked because column nullability is not resolved across files.",
        ),
        examples={
            "ambiguous-nullable-unique": RuleExample(
                title="Multi-column UNIQUE with a nullable column allows duplicate NULL rows",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_integration.sql": (
                        "CREATE TABLE integration (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  organization_id UUID NOT NULL,\n"
                        "  channel_id TEXT,\n"
                        "  UNIQUE (organization_id, channel_id)\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_integration.sql",
                expected_count=1,
                public=True,
            ),
            "explicit-nulls-not-distinct": RuleExample(
                title="NULLS NOT DISTINCT makes duplicate NULL semantics explicit",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_integration.sql": (
                        "CREATE TABLE integration (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  organization_id UUID NOT NULL,\n"
                        "  channel_id TEXT,\n"
                        "  UNIQUE NULLS NOT DISTINCT (organization_id, channel_id)\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_integration.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _UNIQUE.search(source) is None or not is_authored_postgres_migration(path, source):
            return []
        schema = parse_migration_schema(source)
        findings: list[Diagnostic] = []
        for table in schema.tables:
            for spec in (*table.table_uniques, *schema.alter_uniques(table.table_key)):
                nullable_cols = _nullable_unique_columns(schema, table, spec)
                if not nullable_cols:
                    continue
                location = source_location(source, spec.offset)
                findings.append(
                    Diagnostic(
                        path=path,
                        line=location.line,
                        col=location.column,
                        code=self.code,
                        message=(
                            f"Multi-column UNIQUE ({', '.join(spec.columns)}) includes nullable column(s) "
                            f"{', '.join(nullable_cols)} without explicit NULL handling, so PostgreSQL allows "
                            "duplicate NULL combinations. Use UNIQUE NULLS NOT DISTINCT (...) to reject them, or "
                            "UNIQUE NULLS DISTINCT (...) if they are intended."
                        ),
                        severity=DefaultLevel.ERROR,
                    )
                )
        return findings


def _nullable_unique_columns(
    schema: MigrationSchema,
    table: TableDef,
    spec: UniqueSpec,
) -> list[str]:
    if (
        len(spec.columns) < _MIN_COMPOSITE_COLUMNS
        or spec.has_explicit_nulls
        or (table.pk_columns and table.pk_columns.issubset(spec.columns))
    ):
        return []
    return [
        col_name
        for col_name in spec.columns
        if (col_def := table.columns.get(col_name)) is not None
        and not has_not_null(col_def)
        and col_name not in table.pk_columns
        and not schema.is_set_not_null_later(table.table_key, col_name)
    ]
