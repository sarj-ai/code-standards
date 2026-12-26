from __future__ import annotations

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
from sarj_sql_lint.rules._column_contracts import child, unparenthesize
from sarj_sql_lint.rules._later_checks import is_rollback, later_defaults
from sarj_sql_lint.rules._schema_invariants import (
    clean_column_key,
    column_source_offset,
    default_expression,
    is_authored_postgres_migration,
    is_generated_or_identity,
    is_text_column,
    is_text_type,
    parse_migration_schema,
    string_literal_default,
)


if TYPE_CHECKING:
    from pathlib import Path


_DEFAULT = re.compile(r"\bDEFAULT\b", re.IGNORECASE)
_EMPTY_STRING = "''"


@final
class NoEmptyStringDefaultSql(Rule):
    id = "no-empty-string-default-sql"
    code = "SARJ147"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Avoid empty-string DEFAULT '' sentinels on text columns.",
        rationale=(
            "Using DEFAULT '' on a text column encodes missing data as an empty-string sentinel rather than NULL, "
            "masking omitted fields during inserts and forcing queries to check both IS NULL and ''."
        ),
        remediation=(
            "Make the column nullable (omit NOT NULL and DEFAULT '') when absence is valid, or drop DEFAULT '' "
            "and require callers to supply a real non-empty value. When the migration has already run, leave it "
            "unchanged and drop the default with ALTER TABLE ... ALTER COLUMN ... DROP DEFAULT in a new migration, "
            "after every INSERT names the column."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks CREATE TABLE column definitions and ALTER TABLE ADD COLUMN and ALTER COLUMN SET DEFAULT statements in authored PostgreSQL migrations; dumps, generated migrations, down migrations, ClickHouse/MySQL/SQLite files, and COPY input are excluded.",
            "Flags TEXT, VARCHAR, CHAR, and BPCHAR columns declaring DEFAULT '' (including explicit text casts such as ''::TEXT).",
            "Generated and identity columns are excluded.",
            "SET DEFAULT '' is skipped when a cast or the same file gives the column a non-text type. When only another migration declares the type, it is reported for every type, including BYTEA, HSTORE and TSVECTOR.",
            "A default is accepted when a later statement or a later migration under the same migrations directory drops or replaces it, or drops the column or table; a replacement that is empty again is reported where it is set, unless it is inside a DO block or written as E'' or $$$$. Table renames and SET SCHEMA are followed; column renames, dynamic SQL and files over 1 MB are not.",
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
        other_types = {
            (owner.table_key, clean_column_key(column))
            for owner, column in schema.declared_columns()
            if not is_text_column(column)
        }
        declarations = [
            *((owner, column) for owner, column in schema.declared_columns() if _has_empty_string_default(column)),
            *(
                (change, change.column)
                for change in schema.altered_defaults
                if _sets_empty_text(change.column)
                and (change.table_key, clean_column_key(change.column)) not in other_types
            ),
        ]
        findings: list[Diagnostic] = []
        for declaration, column in declarations:
            offset = column_source_offset(declaration.offset, column)
            name = clean_column_key(column)
            if is_rollback(path, source, offset) or _EMPTY_STRING not in later_defaults(
                path, source, declaration, name, _EMPTY_STRING
            ):
                continue
            location = source_location(source, offset)
            findings.append(self._diagnostic(path, location.line, location.column, name))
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
            severity=DefaultLevel.ERROR,
        )


def _has_empty_string_default(column: exp.ColumnDef) -> bool:
    return (
        is_text_column(column) and not is_generated_or_identity(column) and _is_empty_string(default_expression(column))
    )


def _sets_empty_text(column: exp.AlterColumn) -> bool:
    default = child(column, "default")
    if default is None or not _is_empty_string(default):
        return False
    value = unparenthesize(default)
    return not isinstance(value, exp.Cast) or is_text_type(child(value, "to"))


def _is_empty_string(default: exp.Expr | None) -> bool:
    if default is None:
        return False
    literal = string_literal_default(default)
    return literal is not None and not literal
