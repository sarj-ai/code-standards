from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sqlglot import exp
from sqlglot.errors import SqlglotError

from sarj_sql_lint._postgres import parse_postgres
from sarj_sql_lint.rule_base import (
    NON_POSTGRES_SQL_PARTS,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    is_dump_file,
    is_generated_migration,
    is_postgres,
    mask_sql,
    normalize_sql_identifier,
    source_location,
)
from sarj_sql_lint.rules._column_contracts import child, column_key, unparenthesize
from sarj_sql_lint.rules._copy_input import sql_before_copy_input


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


_CAST_OR_COLON = re.compile(r"\bCAST\b|::", re.IGNORECASE)
_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_PARENTHESIS = re.compile(r"[()]")
_POSTGRES_IDENTIFIER_BYTES = 63
_REMEDIATION = (
    "Check the intended day boundaries and EXPLAIN. For a calendar day on a timestamp without time zone, "
    "compare the column with >= day start and < next day start."
)
_EXAMPLE_PATH = "queries/readings.sql"
_EXAMPLE_SCHEMA = (
    "CREATE TEMP TABLE readings (id bigint PRIMARY KEY, recorded_at timestamp without time zone);\n"
    "CREATE INDEX readings_recorded_at_idx ON pg_temp.readings (recorded_at);\n"
)
_EXAMPLE_CAST = "SELECT id FROM pg_temp.readings WHERE CAST(recorded_at AS date) = DATE '2030-01-08';\n"
_EXAMPLE_RANGE = (
    "SELECT id FROM pg_temp.readings\n"
    "WHERE recorded_at >= TIMESTAMP '2030-01-08' AND recorded_at < TIMESTAMP '2030-01-09';\n"
)


@dataclass(frozen=True, slots=True)
class _Relation:
    schema: str
    name: str


@dataclass(frozen=True, slots=True)
class _Table:
    relation: _Relation
    timestamps: frozenset[str]


@final
class PreferTimestampRangePredicate(Rule):
    id: str = "prefer-timestamp-range-predicate"
    code: str = "SARJ134"
    documentation = RuleDocumentation(
        summary="Prefer a half-open timestamp range for a date cast on a directly indexed column.",
        rationale=(
            "A date cast changes the equality operand from the timestamp key to an expression. "
            "A half-open range leaves the original key available for a B-tree index condition."
        ),
        remediation=_REMEDIATION,
        category=RuleCategory.PERFORMANCE,
        default_level=DefaultLevel.WARNING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The same PostgreSQL file must declare a fresh table, a plain single-column B-tree and a direct SELECT "
                "on that schema-qualified relation. Use pg_temp to qualify references to a temporary table."
            ),
            (
                "Only equality with a typed ISO date under WHERE or AND is checked. Timezone-aware columns, derived "
                "relations, uncertain index definitions and intervening statements that may change the schema abstain."
            ),
        ),
        examples=(
            RuleExample(
                example_id="cast-of-indexed-timestamp",
                title="A day filter casts the indexed timestamp",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.sql(_EXAMPLE_PATH, _EXAMPLE_SCHEMA + _EXAMPLE_CAST),),
                focus_path=PurePosixPath(_EXAMPLE_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="half-open-timestamp-range",
                title="A day filter compares the original timestamp",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.sql(_EXAMPLE_PATH, _EXAMPLE_SCHEMA + _EXAMPLE_RANGE),),
                focus_path=PurePosixPath(_EXAMPLE_PATH),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _CAST_OR_COLON.search(source) is None:
            return []
        upper = source.upper()
        if (
            not all(keyword in upper for keyword in ("CREATE", "INDEX", "WHERE"))
            or any(part.lower() in NON_POSTGRES_SQL_PARTS for part in path.parts)
            or not is_postgres(source)
            or is_dump_file(source, path)
            or is_generated_migration(path, source)
        ):
            return []
        code = sql_before_copy_input(source)
        if not _balanced_parentheses(code):
            return []
        try:
            offsets = list(_candidate_offsets(parse_postgres(code)))
        except SqlglotError, RecursionError:
            return []
        message = "The date cast prevents a range condition on the plain timestamp B-tree. " + _REMEDIATION
        return [
            Diagnostic(path, location.line, location.column, self.code, message, DefaultLevel.WARNING)
            for location in (source_location(source, offset) for offset in offsets)
        ]


def _balanced_parentheses(source: str) -> bool:
    depth = 0
    for match in _PARENTHESIS.finditer(mask_sql(source, mask_dollar_literals=True)):
        depth += 1 if match[0] == "(" else -1
        if depth < 0:
            return False
    return depth == 0


def _candidate_offsets(statements: list[exp.Expr | None]) -> Iterator[int]:
    table: _Table | None = None
    indexed: set[str] = set()
    for statement in statements:
        match statement:
            case None | exp.Analyze():
                continue
            case exp.Select() if table is not None:
                yield from _select_offsets(statement, table.relation, indexed)
            case exp.Insert() if table is not None and _inserts_into(statement, table.relation):
                continue
            case exp.Create() if table is not None and (column := _plain_index_column(statement, table.relation)):
                if column in table.timestamps:
                    indexed.add(column)
                continue
            case _:
                pass
        table = _fresh_table(statement)
        indexed.clear()


def _fresh_table(statement: exp.Expr | None) -> _Table | None:
    if (
        not isinstance(statement, exp.Create)
        or statement.kind != "TABLE"
        or statement.args.get("exists")
        or statement.args.get("replace")
    ):
        return None
    schema = child(statement, "this")
    if not isinstance(schema, exp.Schema) or child(statement, "expression") is not None:
        return None
    properties = child(statement, "properties")
    temporary = properties is not None and all(
        isinstance(prop, exp.TemporaryProperty) for prop in properties.iter_expressions()
    )
    if properties is not None and not temporary:
        return None
    relation = _relation(child(schema, "this"), default_schema="pg_temp" if temporary else "")
    if relation is None or (temporary and relation.schema != "pg_temp"):
        return None
    timestamps = _table_timestamps(schema)
    return _Table(relation, timestamps) if timestamps else None


def _table_timestamps(schema: exp.Schema) -> frozenset[str]:
    columns = tuple(node for node in schema.iter_expressions() if node.arg_key == "expressions")
    if not all(isinstance(column, exp.ColumnDef) for column in columns):
        return frozenset()
    return frozenset(
        column_key(column)
        for column in columns
        if isinstance(column, exp.ColumnDef)
        and isinstance(kind := child(column, "kind"), exp.DataType)
        and kind.is_type(exp.DType.TIMESTAMP)
    )


def _relation(node: exp.Expr | None, *, default_schema: str = "") -> _Relation | None:
    if not isinstance(node, exp.Table) or node.catalog:
        return None
    qualifier = child(node, "db")
    schema = _identifier_key(qualifier) if qualifier is not None else default_schema
    name = _identifier_key(child(node, "this"))
    return _Relation(schema, name) if schema and name else None


def _identifier_key(node: exp.Expr | None) -> str:
    if not isinstance(node, exp.Identifier) or len(node.name.encode("utf-8")) > _POSTGRES_IDENTIFIER_BYTES:
        return ""
    return normalize_sql_identifier(node.sql(dialect="postgres"))


def _inserts_into(statement: exp.Insert, relation: _Relation) -> bool:
    target = child(statement, "this")
    return _relation(child(target, "this") if isinstance(target, exp.Schema) else target) == relation


def _plain_index_column(statement: exp.Create, relation: _Relation) -> str | None:
    index = child(statement, "this")
    if (
        statement.kind != "INDEX"
        or statement.args.get("exists")
        or not isinstance(index, exp.Index)
        or _relation(child(index, "table")) != relation
    ):
        return None
    params = child(index, "params")
    if not isinstance(params, exp.IndexParameters) or child(params, "where") is not None:
        return None
    method = child(params, "using")
    if method is not None and method.name != "btree":
        return None
    keys = tuple(node for node in params.iter_expressions() if node.arg_key == "columns")
    if len(keys) != 1:
        return None
    match child(keys[0], "this"):
        case exp.Column(table="") as column:
            return column_key(column)
        case _:
            return None


def _select_offsets(query: exp.Select, relation: _Relation, indexed: set[str]) -> Iterator[int]:
    if not indexed or child(query, "with_") is not None or query.args.get("joins"):
        return
    from_clause = child(query, "from_")
    where = child(query, "where")
    table = child(from_clause, "this") if from_clause is not None else None
    predicate = child(where, "this") if where is not None else None
    if not isinstance(table, exp.Table) or _relation(table) != relation or predicate is None:
        return
    alias = child(table, "alias")
    if alias is not None and any(node.arg_key == "columns" for node in alias.iter_expressions()):
        return
    owner = _identifier_key(child(alias, "this")) if alias is not None else relation.name
    for column in _date_predicate_columns(predicate):
        if column.db or (column.table and _identifier_key(child(column, "table")) != owner):
            continue
        name = child(column, "this")
        if name is not None and column_key(column) in indexed and isinstance(offset := name.meta.get("start"), int):
            yield offset


def _date_predicate_columns(predicate: exp.Expr) -> Iterator[exp.Column]:
    match unparenthesize(predicate):
        case exp.And() as conjunction:
            yield from _date_predicate_columns(conjunction.left)
            yield from _date_predicate_columns(conjunction.right)
        case exp.EQ(left=left, right=right):
            for subject, day in ((left, right), (right, left)):
                match _date_cast_operand(subject), _date_cast_operand(day):
                    case exp.Column() as operand, exp.Literal() as literal if _is_iso_day(literal):
                        yield operand
                    case _:
                        continue
        case _:
            return


def _date_cast_operand(node: exp.Expr) -> exp.Expr | None:
    cast = unparenthesize(node)
    if (
        type(cast) is exp.Cast
        and isinstance(target := child(cast, "to"), exp.DataType)
        and target.is_type(exp.DType.DATE)
        and (operand := child(cast, "this")) is not None
    ):
        return unparenthesize(operand)
    return None


def _is_iso_day(node: exp.Literal) -> bool:
    if not node.is_string or _ISO_DAY.fullmatch(node.name) is None:
        return False
    try:
        date.fromisoformat(node.name)
    except ValueError:
        return False
    return True
