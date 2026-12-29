from __future__ import annotations

from typing import TYPE_CHECKING, Final, final, override

from sqlglot import exp

from sarj_sql_lint._postgres_ctas import mask_copy_input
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
from sarj_sql_lint.rules._org_schema import (
    ORG_COLUMN,
    is_authored_migration,
    relation_key,
    relation_name,
    table_facts,
)
from sarj_sql_lint.rules._schema_invariants import (
    clean_column_key,
    is_numeric_column,
    is_temporal_column,
    parse_migration_schema,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_sql_lint.rules._org_schema import TableFacts
    from sarj_sql_lint.rules._schema_invariants import TableDef


_BOOKKEEPING: Final = frozenset({"created_at", "updated_at", ORG_COLUMN})
_FIXED_SIZE_TYPES: Final = (exp.DataType.Type.BOOLEAN, exp.DataType.Type.UUID)
_MAX_VALUES: Final = 2


@final
class NoNarrowOneToOneTable(Rule):
    id = "no-narrow-one-to-one-table"
    code = "SARJ149"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A new one-to-one table should not hold only one or two small values that fit on its parent.",
        rationale=(
            "When a table's primary key is also its foreign key to a parent, each parent has at most one row in it. "
            "If that row holds only a flag, a number or a timestamp, the table is a nullable column stored "
            "somewhere else: it needs its own store, its own writes and a join or second query wherever the parent "
            "is read."
        ),
        remediation=(
            "Add the values as nullable columns on the parent table. Keep the separate table only when the parent "
            "row must not be written or read with it, such as a busy or replicated parent, different access or "
            "different retention, and say so in an exact SARJ149 suppression. For an already-applied migration, "
            "leave it unchanged and move the values in forward migrations."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only CREATE TABLE in authored PostgreSQL migrations is checked; dumps, generated migrations, rollback sections and files, temporary tables and tables defined with LIKE are excluded.",
            "The primary key must be one column that the same CREATE TABLE declares as a foreign key to another table. One-to-one tables with their own id and a UNIQUE parent reference, composite keys, and keys added by a later ALTER TABLE are not reported.",
            "Up to two columns besides the key are allowed for a report, all of boolean, numeric, date, time or UUID type. created_at, updated_at and organization_id are not counted. A text, JSON, array, binary or other column of unbounded size makes the table silent, because a separate table can be right for wide or secret values.",
            "SQL does not show how often the parent is written, who may read it or how long rows are kept, so each finding needs review.",
        ),
        examples={
            "flag-in-its-own-table": RuleExample(
                title="A reminder timestamp gets its own one-to-one table",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_invoice_reminder.sql": "-- migrate:up\n"
                    "CREATE TABLE invoice_reminder (\n"
                    "  invoice_id UUID PRIMARY KEY REFERENCES invoice (id) ON DELETE CASCADE,\n"
                    "  reminded_at TIMESTAMPTZ NOT NULL\n"
                    ");\n"
                },
                focus_path="migrations/001_invoice_reminder.sql",
                expected_count=1,
                public=True,
            ),
            "column-on-the-parent": RuleExample(
                title="The reminder timestamp is a column on the invoice",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_invoice_reminder.sql": "-- migrate:up\n"
                    "ALTER TABLE invoice ADD COLUMN reminded_at TIMESTAMPTZ;\n"
                },
                focus_path="migrations/001_invoice_reminder.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if "references" not in source.casefold() or not is_authored_migration(path, source):
            return []
        extensions = [
            (fact, parent) for fact in table_facts(source) if (parent := _one_to_one_parent(fact)) is not None
        ]
        if not extensions:
            return []
        tables = {".".join(table.table_key): table for table in parse_migration_schema(source).tables}
        findings: list[Diagnostic] = []
        for fact, parent in extensions:
            if (table := tables.get(relation_key(fact.table))) is None:
                continue
            values = [column for column in table.column_order if _is_value(column, table)]
            if len(values) > _MAX_VALUES or not all(_has_fixed_size(column) for column in values):
                continue
            location = source_location(source, fact.start)
            names = " and ".join(f"`{clean_column_key(column)}`" for column in values) or "a yes/no fact"
            findings.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=(
                        f"New table `{relation_name(fact.table)}` stores only {names} for each `{parent}` row. Use "
                        f"nullable columns on `{parent}` instead, or say in an exact SARJ149 suppression why its rows "
                        "cannot hold them."
                    ),
                    severity=DefaultLevel.WARNING,
                )
            )
        return findings


def _one_to_one_parent(fact: TableFacts) -> str | None:
    if not fact.created or fact.temporary or fact.copies_columns or len(fact.primary_key) != 1:
        return None
    return next(
        (
            relation_name(key.target)
            for key in fact.foreign_keys
            if key.columns == fact.primary_key and relation_key(key.target) != relation_key(fact.table)
        ),
        None,
    )


def _is_value(column: exp.ColumnDef, table: TableDef) -> bool:
    return (name := clean_column_key(column)) not in table.pk_columns and name not in _BOOKKEEPING


def _has_fixed_size(column: exp.ColumnDef) -> bool:
    return (
        is_numeric_column(column)
        or is_temporal_column(column)
        or (isinstance(column.kind, exp.DataType) and column.kind.is_type(*_FIXED_SIZE_TYPES))
    )
