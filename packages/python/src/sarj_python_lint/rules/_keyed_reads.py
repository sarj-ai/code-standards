import ast
from dataclasses import dataclass
from itertools import count
import re
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._sql import splices_sql, template_parameters
from sarj_python_lint.rules._store_sql import parse_store_sql, relation_key, sql_child, store_queries
from sarj_python_lint.rules._store_writes import own_nodes, sql_arg


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._store_sql import StoreQuery
    from sarj_python_lint.rules._store_writes import Function, MethodPair


_ROW_LIMITS = ("limit", "offset", "fetch")
_PLACEHOLDER: Final = re.compile(r"%%|%(?:\((?P<name>[^)]+)\))?[sbt]")


@dataclass(frozen=True, slots=True)
class _KeyedRead:
    key: exp.Expr
    projection: exp.Expr
    filters: frozenset[exp.Expr]


def shared_read_table(pair: MethodPair, context: PythonFileContext) -> str | None:
    single, bulk = _only_query(pair.singleton, context), _only_query(pair.bulk, context)
    if single is None or bulk is None or sql_child(single.statement, "order") is not None:
        return None
    spliced = _spliced_sql(single)
    if spliced is None or spliced != _spliced_sql(bulk):
        return None
    numbers: dict[str, int] = {}
    one, many = _with_numbered_values(single, numbers), _with_numbered_values(bulk, numbers)
    if one is None or many is None or set(_keyed_reads(one, many=False)).isdisjoint(_keyed_reads(many, many=True)):
        return None
    source = sql_child(single.statement, "from_")
    relation = relation_key(sql_arg(source, "this")) if source is not None else None
    return ".".join(relation) if relation is not None else None


def _only_query(method: Function, context: PythonFileContext) -> StoreQuery | None:
    executions = [
        node
        for node in own_nodes(method)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute"
    ]
    queries = [query for query in store_queries(context) if query.method is method]
    return queries[0] if len(queries) == 1 and len(executions) <= 1 else None


def _spliced_sql(query: StoreQuery) -> tuple[str, ...] | None:
    spliced: list[ast.expr] = []
    formatted = False
    parts = {id(node): node for root in (*query.execution.args[:1], query.node) for node in walk(root)}
    for node in parts.values():
        match node:
            case ast.BinOp():
                return None
            case ast.Interpolation() if splices_sql(node):
                spliced.append(node.value)
            case ast.FormattedValue():
                spliced.append(node.value)
            case ast.Call(func=ast.Attribute(attr="format")):
                formatted = True
                spliced.extend([*node.args, *(keyword.value for keyword in node.keywords)])
            case _:
                continue
    if "{" in query.sql and not formatted:
        return None
    return tuple(ast.dump(value) for value in spliced)


def _with_numbered_values(query: StoreQuery, numbers: dict[str, int]) -> exp.Expr | None:
    values = _bound_values(query)
    assigned = _assigned_names(query)
    positions = count()

    def numbered(match: re.Match[str]) -> str:
        if match[0] == "%%":
            return match[0]
        value = values.get(match["name"] or str(next(positions)))
        known = value is not None and assigned.isdisjoint(_read_names(value))
        text = ast.dump(value) if value is not None and known else f"unknown {len(numbers)}"
        return f"%(value_{numbers.setdefault(text, len(numbers))})s"

    statements = parse_store_sql(_PLACEHOLDER.sub(numbered, query.sql))
    return statements[0] if len(statements) == 1 else None


def _bound_values(query: StoreQuery) -> dict[str, ast.expr]:
    call = query.execution
    given = [*call.args[1:2], *(keyword.value for keyword in call.keywords if keyword.arg == "params")]
    match template_parameters(query.node) or (given[0] if given else None):
        case ast.Tuple(elts=values) | ast.List(elts=values) if not any(
            isinstance(value, ast.Starred) for value in values
        ):
            return {str(position): value for position, value in enumerate(values)}
        case ast.Dict(keys=keys, values=values) if None not in keys:
            return {
                key.value: value
                for key, value in zip(keys, values, strict=True)
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
        case _:
            return {}


def _assigned_names(query: StoreQuery) -> set[str]:
    if query.method is None:
        return set()
    return {
        node.id for node in own_nodes(query.method) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }


def _read_names(value: ast.expr) -> set[str]:
    return {node.id for node in walk(value) if isinstance(node, ast.Name)}


def _keyed_reads(statement: exp.Expr, *, many: bool) -> Iterator[_KeyedRead]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    where = sql_child(statement, "where")
    if (
        not isinstance(statement, exp.Select)
        or where is None
        or any(sql_child(statement, limit) is not None for limit in _ROW_LIMITS)
    ):
        return
    projection = statement.copy()
    projection.set("where", None)
    projection.set("order", None)
    condition = sql_arg(where, "this")
    predicates = tuple(condition.flatten()) if isinstance(condition, exp.And) else (condition,)
    for predicate in predicates:
        if not isinstance(predicate, exp.EQ):
            continue
        key, bound = sql_arg(predicate, "this"), sql_arg(predicate, "expression")
        if (
            isinstance(key, exp.Column)
            and bound is not None
            and isinstance(bound, exp.Any) is many
            and bound.find(exp.Placeholder) is not None
            and bound.find(exp.Column, exp.Select) is None
        ):
            filters = (other for other in predicates if other is not None and other is not predicate)
            yield _KeyedRead(key, projection, frozenset(filters))
