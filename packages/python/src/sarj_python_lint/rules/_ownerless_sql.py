import ast
import re
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._clickhouse_server_reads import reads_only_system_tables
from sarj_python_lint.rules._postgres_server_reads import (
    only_ages_rows,
    only_locks_rows,
    selects_only_constants,
    uses_only_server_state,
)
from sarj_python_lint.rules._sql import sql_string_value, strip_sql_noise


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_QUERY_KEYWORDS = frozenset({"query", "sql", "statement", "command", "operation"})
_CLICKHOUSE_METHODS = frozenset({"command", "query"})
_UNOWNED_STATEMENT = re.compile(
    r"\A\s*(?:CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|SET\s+(?:LOCAL\s+|SESSION\s+)?ROLE)\b", re.IGNORECASE
)
_TRUNCATE = re.compile(r"\s*TRUNCATE\b[^;]*;?\s*", re.IGNORECASE)


def has_no_store_owner(call: ast.Call, context: PythonFileContext) -> bool:
    query = query_argument(call)
    sql = literal_sql(_module_constant(query, context), context)
    if sql is not None and _UNOWNED_STATEMENT.search(strip_sql_noise(sql)) is not None:
        return True
    if (fixed := _fixed_sql(query, context)) is None:
        return False
    return (
        uses_only_server_state(fixed)
        or (_is_clickhouse_call(call) and reads_only_system_tables(fixed))
        or selects_only_constants(fixed)
        or only_ages_rows(fixed)
        or (only_locks_rows(fixed) and _discards_result(call, context))
    )


def empties_tables_or_reads_server(call: ast.Call, context: PythonFileContext) -> bool:
    query = query_argument(call)
    match query:
        case ast.Call(func=ast.Attribute(attr="format", value=ast.Call() as template)) as composed:
            fixed = _fixed_sql(template, context)
            return fixed is not None and _is_truncate(fixed) and not _adds_a_statement(composed)
        case _:
            fixed = _fixed_sql(query, context)
            return fixed is not None and (_is_truncate(fixed) or uses_only_server_state(fixed))


def _adds_a_statement(composed: ast.Call) -> bool:
    return any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and ";" in node.value
        for node in walk_ast(composed)
    )


def _is_truncate(sql: str) -> bool:
    return _TRUNCATE.fullmatch(strip_sql_noise(sql)) is not None


def _is_clickhouse_call(call: ast.Call) -> bool:
    return isinstance(call.func, ast.Attribute) and call.func.attr in _CLICKHOUSE_METHODS


def _discards_result(call: ast.Call, context: PythonFileContext) -> bool:
    match call.func:
        case ast.Attribute(attr="execute", value=ast.Name(id=name)):
            nodes = tuple(walk_ast(containing_scope(context, call)))
        case _:
            return False
    return _is_only_a_connection(name, nodes) and any(
        isinstance(node, ast.Expr) and (node.value is call or _awaits(node.value, call)) for node in nodes
    )


def _awaits(node: ast.expr, call: ast.Call) -> bool:
    return isinstance(node, ast.Await) and node.value is call


def _is_only_a_connection(name: str, nodes: Sequence[ast.AST]) -> bool:
    stores = [
        node for node in nodes if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store)
    ]
    connections = [
        node.optional_vars
        for node in nodes
        if isinstance(node, ast.withitem)
        and isinstance(node.context_expr, ast.Call)
        and isinstance(node.context_expr.func, ast.Attribute)
        and node.context_expr.func.attr == "connection"
    ]
    return bool(stores) and all(any(store is connection for connection in connections) for store in stores)


def _fixed_sql(node: ast.expr | None, context: PythonFileContext) -> str | None:
    match node:
        case ast.Call(func=func, args=[query]) if _is_sql_constructor(func, context):
            return sql_string_value(query, interpolation_placeholder=None)
        case ast.expr():
            return sql_string_value(node, interpolation_placeholder=None)
        case None:
            return None


def query_argument(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg in _QUERY_KEYWORDS), None)


def literal_sql(node: ast.expr | None, context: PythonFileContext) -> str | None:
    match node:
        case ast.Call(func=ast.Attribute(attr="format", value=template)):
            return literal_sql(template, context)
        case ast.Call(func=func, args=[query, *_]) if _is_sql_constructor(func, context):
            return sql_string_value(query)
        case None:
            return None
        case _:
            return sql_string_value(node)


def _module_constant(node: ast.expr | None, context: PythonFileContext) -> ast.expr | None:
    if not isinstance(node, ast.Name) or context.tree is None:
        return node
    values = [
        statement.value
        for statement in context.tree.body
        if isinstance(statement, ast.Assign | ast.AnnAssign)
        and any(isinstance(target, ast.Name) and target.id == node.id for target in _targets(statement))
    ]
    return values[0] if len(values) == 1 else None


def _is_sql_constructor(func: ast.expr, context: PythonFileContext) -> bool:
    return (
        context.imports.resolves(func, sources=frozenset({"psycopg.sql"}), symbol="SQL")
        or context.imports.resolves(func, sources=frozenset({"sqlalchemy"}), symbol="text")
        or (
            isinstance(func, ast.Attribute)
            and func.attr == "SQL"
            and context.imports.resolves(func.value, sources=frozenset({"psycopg"}), symbol="sql")
        )
    )


def _targets(statement: ast.Assign | ast.AnnAssign) -> list[ast.expr]:
    return statement.targets if isinstance(statement, ast.Assign) else [statement.target]


def containing_scope(context: PythonFileContext, node: ast.AST) -> ast.AST:
    current = node
    while (parent := context.parents.get(current)) is not None:
        if isinstance(parent, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            return parent
        current = parent
    return current
