from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import TYPE_CHECKING, final, override

from sqlglot import exp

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
from sarj_sql_lint.rules._later_checks import is_ordered_or_dropped_later
from sarj_sql_lint.rules._schema_invariants import (
    check_references_column,
    column_source_offset,
    is_authored_postgres_migration,
    is_numeric_column,
    is_temporal_column,
    parse_migration_schema,
)


if TYPE_CHECKING:
    from pathlib import Path


_CREATE_TABLE = re.compile(r"\bCREATE\b", re.IGNORECASE)
_MIN_PREFIX = "min_"
_TEMPORAL_PAIRS: tuple[tuple[str, str], ...] = (
    ("started_at", "ended_at"),
    ("starts_at", "ends_at"),
    ("start_at", "end_at"),
    ("valid_from", "valid_to"),
    ("effective_from", "effective_to"),
    ("start_date", "end_date"),
)


@final
class RequireOrderedRangeCheck(Rule):
    id = "require-ordered-range-check"
    code = "SARJ146"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Require an ordering CHECK constraint on paired range columns.",
        rationale=(
            "Tables with paired lower/upper bound columns (such as started_at/ended_at, valid_from/valid_to, or "
            "min_*/max_*) permit inverted intervals unless constrained by the schema. Enforcing ordering in SQL "
            "prevents negative durations and nonsensical ranges across all writers."
        ),
        remediation=(
            "Add a table-level CHECK constraint ordering the pair, such as "
            "CHECK (ended_at IS NULL OR ended_at >= started_at) or CHECK (max_value >= min_value). When the migration has "
            "already run, leave it unchanged and add the constraint with ALTER TABLE ... ADD CONSTRAINT ... NOT VALID "
            "in a new migration."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks CREATE TABLE definitions in authored PostgreSQL migrations; dumps, generated migrations, down migrations, ClickHouse/MySQL/SQLite files, and COPY input are excluded.",
            "Matches curated temporal pairs (started_at/ended_at, starts_at/ends_at, start_at/end_at, valid_from/valid_to, effective_from/effective_to, start_date/end_date) with temporal types and min_<stem>/max_<stem> pairs with compatible temporal or numeric types.",
            "A CHECK constraint in the same CREATE TABLE or a same-migration ALTER TABLE satisfies this rule when one inequality, BETWEEN or range constructor in it references both columns; the direction is not verified.",
            "An EXCLUDE constraint or generated column that builds a range from the pair already rejects inverted rows but is not recognised; add the CHECK as well.",
            (
                "Later migrations under the same migrations directory satisfy it when they leave a CHECK that compares the "
                "two columns directly, such as ended_at >= started_at, or drop a column or the table. Table renames and "
                "SET SCHEMA are followed; column and constraint renames, a dropped column added again, dynamic SQL and files "
                "over 1 MB are not. Whether the rest of the condition weakens the comparison is not verified."
            ),
        ),
        examples={
            "unchecked-time-range": RuleExample(
                title="Paired started_at and ended_at columns without an ordering CHECK allow inverted intervals",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_session.sql": (
                        "CREATE TABLE session (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  started_at TIMESTAMPTZ NOT NULL,\n"
                        "  ended_at TIMESTAMPTZ\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_session.sql",
                expected_count=1,
                public=True,
            ),
            "checked-time-range": RuleExample(
                title="Table-level CHECK prevents ended_at from preceding started_at",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_session.sql": (
                        "CREATE TABLE session (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  started_at TIMESTAMPTZ NOT NULL,\n"
                        "  ended_at TIMESTAMPTZ,\n"
                        "  CHECK (ended_at IS NULL OR ended_at >= started_at)\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_session.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _CREATE_TABLE.search(source) is None or not is_authored_postgres_migration(path, source):
            return []
        schema = parse_migration_schema(source)
        findings: list[Diagnostic] = []
        for table in schema.tables:
            checks = schema.all_checks(table.table_key)
            for low_name, high_name in _range_pairs(table.columns):
                if _has_joint_check(checks, low_name, high_name) or is_ordered_or_dropped_later(
                    path, source, table, low_name, high_name
                ):
                    continue
                low_col = table.columns[low_name]
                location = source_location(source, column_source_offset(table.offset, low_col))
                findings.append(
                    Diagnostic(
                        path=path,
                        line=location.line,
                        col=location.column,
                        code=self.code,
                        message=(
                            f"Range columns `{low_name}` and `{high_name}` lack an ordering CHECK constraint. "
                            f"Add CHECK ({high_name} IS NULL OR {high_name} >= {low_name}) to prevent inverted intervals."
                        ),
                        severity=DefaultLevel.ERROR,
                    )
                )
        return findings


def _range_pairs(columns: Mapping[str, exp.ColumnDef]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for low_name, high_name in _TEMPORAL_PAIRS:
        low_col = columns.get(low_name)
        high_col = columns.get(high_name)
        if (
            low_col is not None
            and high_col is not None
            and is_temporal_column(low_col)
            and is_temporal_column(high_col)
        ):
            pairs.append((low_name, high_name))
            seen.add((low_name, high_name))
    for col_name, low_col in columns.items():
        if not col_name.startswith(_MIN_PREFIX) or len(col_name) <= len(_MIN_PREFIX):
            continue
        high_name = f"max_{col_name.removeprefix(_MIN_PREFIX)}"
        if (col_name, high_name) in seen:
            continue
        high_col = columns.get(high_name)
        if high_col is None:
            continue
        if _compatible_orderable(low_col, high_col):
            pairs.append((col_name, high_name))
            seen.add((col_name, high_name))
    return pairs


def _compatible_orderable(low: exp.ColumnDef, high: exp.ColumnDef) -> bool:
    return (is_numeric_column(low) and is_numeric_column(high)) or (
        is_temporal_column(low) and is_temporal_column(high)
    )


def _has_joint_check(checks: Sequence[exp.Expr], low_name: str, high_name: str) -> bool:
    return any(
        check_references_column(node, low_name) and check_references_column(node, high_name)
        for check in checks
        for node in check.walk()
        if _tests_order(node)
    )


def _tests_order(node: exp.Expr) -> bool:
    return isinstance(node, exp.GT | exp.GTE | exp.LT | exp.LTE | exp.Between) or (
        isinstance(node, exp.Anonymous) and node.name.lower().endswith("range")
    )
