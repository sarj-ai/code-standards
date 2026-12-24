from __future__ import annotations

from bisect import bisect_left, bisect_right
from functools import lru_cache
from itertools import chain
import re
from typing import TYPE_CHECKING, final, override

from sqlglot import exp
from sqlglot.errors import SqlglotError

from sarj_sql_lint._postgres import parse_postgres
from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    is_dump_file,
    is_generated_migration,
    is_postgres,
    mask_sql,
    mask_sql_literals_and_comments,
    redirect_to_model,
    source_location,
)
from sarj_sql_lint.rules._later_checks import is_retyped_or_dropped_later
from sarj_sql_lint.rules._schema_invariants import (
    clean_column_key,
    column_source_offset,
    is_authored_postgres_migration,
    parse_migration_schema,
)


if TYPE_CHECKING:
    from pathlib import Path


PATTERN = re.compile(
    r'(?P<type>\b(?:VARCHAR|CHAR(?:ACTER)?\s+VARYING))"?\s*\(',
    re.IGNORECASE,
)


_COLUMN_SEPARATORS = frozenset(",;(")


@lru_cache(maxsize=8)
def _non_type_name_spans(source: str) -> tuple[tuple[int, int], ...] | None:
    try:
        statements = [statement for statement in parse_postgres(source) if statement is not None]
    except SqlglotError, RecursionError:
        return None
    if any(statement.find(exp.Command) is not None for statement in statements):
        return None
    spans: list[tuple[int, int]] = []
    for node in chain.from_iterable(statement.walk() for statement in statements):
        if not isinstance(node, (exp.Identifier, exp.Anonymous)):
            continue
        if isinstance(node, exp.Identifier) and _catalog_varchar(node.find_ancestor(exp.DataType)):
            continue
        start, end = node.meta.get("start"), node.meta.get("end")
        if isinstance(start, int) and isinstance(end, int):
            spans.append((start, end + 1))
    return tuple(sorted(spans))


def _retired_types(path: Path, source: str, types: list[int]) -> set[int]:
    if not types or not is_authored_postgres_migration(path, source):
        return set()
    schema = parse_migration_schema(source)
    declared = [(table, column) for table in schema.tables for column in table.column_order]
    retired: set[int] = set()
    for declaration, column in chain(declared, ((added, added.column) for added in schema.added_columns)):
        if not _is_bounded_varchar(column.kind):
            continue
        begin = column_source_offset(declaration.offset, column)
        index = bisect_left(types, begin)
        if index == len(types) or not _COLUMN_SEPARATORS.isdisjoint(source[begin : types[index]]):
            continue
        if is_retyped_or_dropped_later(path, source, declaration, clean_column_key(column)):
            retired.add(types[index])
    return retired


def _is_bounded_varchar(kind: exp.Expr | None) -> bool:
    return (
        isinstance(kind, exp.DataType)
        and kind.is_type(exp.DataType.Type.VARCHAR)
        and any(isinstance(item, exp.DataTypeParam) for item in kind.iter_expressions())
    )


def _catalog_varchar(datatype: exp.DataType | None) -> bool:
    kind = None if datatype is None else datatype.args.get("kind")
    if not isinstance(kind, exp.Dot):
        return False
    namespace, name = kind.left, kind.right
    if not isinstance(namespace, exp.Identifier) or not isinstance(name, exp.Identifier):
        return False
    namespace_name = namespace.name if namespace.quoted else namespace.name.lower()
    type_name = name.name if name.quoted else name.name.lower()
    return namespace_name == "pg_catalog" and type_name == "varchar"


@final
class PreferTextOverVarchar(Rule):
    id = "prefer-text-over-varchar"
    code = "SARJ104"
    documentation = RuleDocumentation(
        summary="VARCHAR(n) — use TEXT (+ CHECK length if needed).",
        rationale="PostgreSQL gives VARCHAR(n) no storage or performance advantage, while its length cap obscures a business constraint.",
        remediation="Use TEXT and express a real maximum length with an explicit CHECK constraint when needed. When the migration has already run, leave it unchanged and convert the column with ALTER TABLE ... ALTER COLUMN ... TYPE TEXT in a new migration.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Automatic literal fixes require one literal-only SELECT or one simple CREATE TABLE with canonical typed literal defaults, with no other statements, reads, CTEs, operators, other constraints, custom casts or callouts. The external PostgreSQL built-in catalog must be canonical and unmodified; source-visible mutations are refused.",
            "Autofix only replaces an exact short ordinary ASCII literal's canonical pg_catalog.varchar(n) cast when an existing direct pg_catalog.text cast already owns its result. Positive valid bounds must preserve every input character; columns, overlength strings, custom types, escaped literals and absent outer text boundaries remain manual.",
            "MySQL and SQLite sources are excluded because their VARCHAR behavior differs.",
            "Complete parseable PostgreSQL statements distinguish bounded builtin types from function names and custom schema types, including exact lower-case quoted varchar and pg_catalog qualification. Fragments and unsupported procedural syntax retain unquoted lexical detection.",
            "A CREATE TABLE or ADD COLUMN declaration is accepted when a later migration under the same migrations directory changes that column's type or drops the column or table; a new VARCHAR(n) type is reported where it is written. Table renames and SET SCHEMA are followed; column renames, dynamic SQL and files over 1 MB are not.",
        ),
        examples={
            "safe-literal-under-text-boundary": RuleExample(
                title="An existing text boundary preserves the short literal contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "queries/literal.sql": "SELECT CAST(CAST('abc' AS pg_catalog.varchar(8)) AS pg_catalog.text) AS name;\n"
                },
                fixed_files={
                    "queries/literal.sql": "SELECT CAST(CAST('abc' AS pg_catalog.text) AS pg_catalog.text) AS name;\n"
                },
                focus_path="queries/literal.sql",
                expected_count=1,
            ),
            "bounded-varchar-column": RuleExample(
                title="Length-limited VARCHAR column",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/001_users.sql": "CREATE TABLE users (name VARCHAR(255) NOT NULL);\n"},
                focus_path="migrations/001_users.sql",
                expected_count=1,
                public=True,
            ),
            "text-with-length-check": RuleExample(
                title="Text column with an explicit length constraint",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_users.sql": "CREATE TABLE users (name TEXT NOT NULL CHECK (char_length(name) <= 255));\n"
                },
                focus_path="migrations/001_users.sql",
                expected_count=0,
                public=True,
            ),
            "quoted-builtin-varchar": RuleExample(
                title="A quoted builtin still declares a bounded VARCHAR column",
                outcome=ExampleOutcome.MATCH,
                files={"migrations/001_users.sql": 'CREATE TABLE users (name "varchar"(255));\n'},
                focus_path="migrations/001_users.sql",
                expected_count=1,
                public=True,
                scenario="type-name-ownership",
            ),
            "qualified-function-varchar": RuleExample(
                title="A schema-qualified function keeps its own contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={"queries/name.sql": "SELECT app.varchar(255);\n"},
                focus_path="queries/name.sql",
                expected_count=0,
                public=True,
                scenario="type-name-ownership",
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if is_dump_file(source, path):
            return []
        model_owned = is_generated_migration(path, source)
        if not is_postgres(source):
            return []

        types: list[int] = []
        masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
        candidates = tuple(PATTERN.finditer(masked))
        non_types = _non_type_name_spans(source) if candidates else None
        starts = tuple(first for first, _ in non_types) if non_types is not None else ()
        code = mask_sql(source, mask_dollar_literals=True)
        for match in candidates:
            start = match.start("type")
            if not code[start].strip() and (
                non_types is None or source[start - 1 : match.end("type") + 1] != '"varchar"'
            ):
                continue
            preceding = bisect_right(starts, start) - 1
            if non_types is not None and preceding >= 0 and start < non_types[preceding][1]:
                continue
            types.append(start)
        retired = _retired_types(path, source, types)
        diags = [self._diagnostic(path, source, start) for start in types if start not in retired]
        return redirect_to_model(diags, model_owned=model_owned)

    def _diagnostic(self, path: Path, source: str, start: int) -> Diagnostic:
        location = source_location(source, start)
        return Diagnostic(
            path=path,
            line=location.line,
            col=location.column,
            code=self.code,
            message=(
                "Use TEXT (+ CHECK length if needed) — VARCHAR(n) has "
                "no benefit in Postgres and hides a business rule in DDL."
            ),
        )
