from __future__ import annotations

import ast
from collections.abc import Sequence
import re
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._postgres_server_reads import (
    only_ages_rows,
    only_locks_rows,
    selects_only_constants,
    uses_only_server_state,
)
from sarj_python_lint.rules._sql import sql_string_value, strip_sql_noise
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_execution_calls


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_POOL_TYPES = frozenset({"AsyncConnectionPool", "ConnectionPool"})
_SQL_METHODS = frozenset(
    {
        "execute",
        "executemany",
        "executescript",
        "exec_driver_sql",
        "fetch",
        "fetchrow",
        "fetchval",
        "query",
        "command",
    }
)
_QUERY_KEYWORDS = frozenset({"query", "sql", "statement", "command", "operation"})
_SQL_START = re.compile(
    r"\A\s*(?:SELECT\b|WITH\s+\S+[\s\S]*?\bAS\s*\(|INSERT\s+INTO\b|"
    r"UPDATE\s+\S+[\s\S]*?\bSET\b|DELETE\s+FROM\b|LOCK\s+TABLE\b|SET\s+(?:LOCAL|TRANSACTION)\b)",
    re.IGNORECASE,
)
_UNOWNED_STATEMENT = re.compile(
    r"\A\s*(?:CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|SET\s+(?:LOCAL\s+|SESSION\s+)?ROLE)\b", re.IGNORECASE
)


@final
class NoRawConnectionInTests(Rule):
    id = "no-raw-connection-in-tests"
    code = "SARJ429"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not execute raw SQL or acquire raw database connections in tests.",
        rationale=(
            "Tests that reach through a pool couple assertions and setup to persistence internals, bypass the "
            "application boundary, and duplicate transaction ownership."
        ),
        remediation=(
            "Exercise the owning store/service API. Do not move SQL into a test-only probe to hide it. To let time pass "
            "for a stored row, move its own timestamps back: SET locked_at = locked_at - INTERVAL '31 minutes'. Use an "
            "exact SARJ429 suppression for deliberate database bootstrap or transaction fault testing."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        aliases=("no-raw-sql-in-tests",),
        limitations=(
            "Migration tests are not checked: their raw SQL and pre-migration rows are the subject under test.",
            "Schema, isolation and privilege statements (CREATE, ALTER, DROP, TRUNCATE, GRANT, REVOKE, SET [LOCAL|SESSION] ROLE) have no store API and are not reported. A probe's own SQL is checked where it executes, not at execute_test_query call sites.",
            "A SELECT written as one literal in the call, fully parsed, that reads only information_schema or listed PostgreSQL catalogs (such as pg_locks and pg_stat_activity), or asks only for the server clock, database, setting or backend, has no store API and is not reported. The same holds for ending a backend and refreshing the session's statistics. Application tables, unlisted functions and catalogs, quoted relation names, custom operators, advisory locks and composed SQL stay reported.",
            "A SELECT of number or string literals and nothing else, such as SELECT 1, reads no stored data: it only asks whether the connection works, and is not reported.",
            "An UPDATE whose every assignment moves a column back by an interval (locked_at = locked_at - INTERVAL '31 minutes', make_interval(...) or %s::interval) is how a test lets time pass for a stored row, which no store API does. It is not reported. Setting a time to a value or to NOW() minus an interval, moving it forward, an amount read from a column, a bare parameter whose type is unknown, any other assignment, FROM, RETURNING, subqueries and function calls keep the finding. A column that itself stores an interval looks the same and is not told apart.",
            "In a function whose SQL is all exempt, a raw connection is still reported when it or its cursor is passed on, returned or yielded, or when it is not bound by `with ... as name`.",
            "A SELECT of one number or string literal that locks rows (FOR UPDATE, FOR SHARE and their variants) only holds or probes a lock, which no store API can do. It is not reported when it is a statement of its own on a name bound by `with ....connection() as name`, because Psycopg returns the rows on a new cursor that is dropped there. A selected column, a kept result, a cursor receiver, a connection passed in, a subquery or a function call keeps the finding.",
            "Raw SQL execution is checked in tests, conftest.py and shared test-support helpers; generated code is excluded. Standalone SQL examples and store/service calls are not execution.",
            "Import-proven Psycopg connection/pool flows, including constructor-injected members, aliases and dynamic query arguments, are followed. SQL-shaped literals in execute/query/fetch-like calls are also checked across drivers, including concatenation, f-strings and import-proven SQL/text constructors. Schema statements are also recognised through single-assignment module constants.",
            "Opaque non-Psycopg builders and interprocedural receiver flows are not inferred. Raw connection acquisition keeps its existing fixture/support exclusions when no SQL execution is found in that scope.",
        ),
        examples={
            "test-probe-executes-sql": RuleExample(
                title="An injected test probe still bypasses the owning store",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/fixtures/probe.py": "from psycopg_pool import AsyncConnectionPool\n\nclass Probe:\n    def __init__(self, pool: AsyncConnectionPool):\n        self._pool = pool\n\n    async def seed(self):\n        async with self._pool.connection() as conn:\n            await conn.execute('INSERT INTO jobs (id) VALUES (%s)', (job_id,))\n"
                },
                focus_path="tests/fixtures/probe.py",
                expected_count=1,
                public=True,
            ),
            "test-uses-store-boundary": RuleExample(
                title="A test reads through the owning store API",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_orders.py": "async def load_rows(store: OrderStore):\n    return await store.list_orders()\n"
                },
                focus_path="tests/test_orders.py",
                expected_count=0,
                public=True,
            ),
            "lock-waiters": RuleExample(
                scenario="server-state",
                title="Only the server knows who waits for a lock",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/locks.py": "async def someone_waits(conn):\n    cursor = await conn.execute(\n        'SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = %s', ('Lock',)\n    )\n    return await cursor.fetchone()\n"
                },
                focus_path="tests/locks.py",
                expected_count=0,
                public=True,
            ),
            "row-lock-held-by-rival": RuleExample(
                scenario="row-lock",
                title="A second session holds the row lock that the store must wait for",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_runs.py": "async def test_finish_waits(pool, runs, run):\n    async with pool.connection() as rival, rival.transaction():\n        await rival.execute('SELECT 1 FROM run WHERE id = %s FOR UPDATE', (run.id,))\n        await runs.finish(run)\n"
                },
                focus_path="tests/test_runs.py",
                expected_count=0,
                public=True,
            ),
            "row-lock-reads-column": RuleExample(
                scenario="row-lock",
                title="A locking query that also reads the stored status",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_runs.py": "async def test_finish(pool, runs, run):\n    await runs.finish(run)\n    async with pool.connection() as conn:\n        cursor = await conn.execute('SELECT status FROM run WHERE id = %s FOR UPDATE', (run.id,))\n        assert await cursor.fetchone() == ('done',)\n"
                },
                focus_path="tests/test_runs.py",
                expected_count=1,
                public=True,
            ),
            "claim-grows-old": RuleExample(
                scenario="time-passes",
                title="Half an hour passes for a claimed job",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_queue.py": "async def test_stale_claim_is_released(conn, queue):\n    await queue.claim()\n    await conn.execute(\"UPDATE job SET locked_at = locked_at - INTERVAL '31 minutes'\")\n    assert await queue.release_stale() == 1\n"
                },
                focus_path="tests/test_queue.py",
                expected_count=0,
                public=True,
            ),
            "claim-grows-old-and-changes": RuleExample(
                scenario="time-passes",
                title="The same update also rewrites the attempts that the queue owns",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_queue.py": "async def test_stale_claim_is_released(conn, queue):\n    await queue.claim()\n    await conn.execute(\"UPDATE job SET locked_at = locked_at - INTERVAL '31 minutes', attempts = 3\")\n    assert await queue.release_stale() == 1\n"
                },
                focus_path="tests/test_queue.py",
                expected_count=1,
                public=True,
            ),
            "lock-waiters-with-rows": RuleExample(
                scenario="server-state",
                title="A catalog query that also reads an application table",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/locks.py": "async def job_waits(conn):\n    cursor = await conn.execute('SELECT count(*) FROM pg_stat_activity JOIN jobs ON jobs.pid = pg_stat_activity.pid')\n    return await cursor.fetchone()\n"
                },
                focus_path="tests/locks.py",
                expected_count=1,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or _is_migration_test(context.path):
            return []
        calls = _test_sql_calls(context)
        diagnostics = _sql_diagnostics(context, calls, self.code)
        path = context.path
        if any(
            (
                not is_test_path(path),
                path.name == "conftest.py",
                is_test_support_path(path),
                _is_non_collected_test_support(path),
            )
        ):
            return diagnostics
        connections = _connection_diagnostics(context, calls, self.code)
        return sorted([*diagnostics, *connections], key=lambda item: (item.line, item.col))


def _sql_diagnostics(context: PythonFileContext, calls: Sequence[ast.Call], code: str) -> list[Diagnostic]:
    return [
        Diagnostic(
            path=context.path,
            line=call.lineno,
            col=call.col_offset + 1,
            code=code,
            message="test code executes raw SQL; use the owning store/service API or an exact SARJ429 exception for deliberate database-level testing",
        )
        for call in calls
        if not context.suppressions.is_suppressed(call.lineno, code) and not _unowned_statement(call, context)
    ]


def _unowned_statement(call: ast.Call, context: PythonFileContext) -> bool:
    query = _query_argument(call)
    sql = _literal_sql(_module_constant(query, context), context)
    if sql is not None and _UNOWNED_STATEMENT.search(strip_sql_noise(sql)) is not None:
        return True
    if (fixed := _fixed_sql(query, context)) is None:
        return False
    return (
        uses_only_server_state(fixed)
        or selects_only_constants(fixed)
        or only_ages_rows(fixed)
        or (only_locks_rows(fixed) and _discards_result(call, context))
    )


def _discards_result(call: ast.Call, context: PythonFileContext) -> bool:
    match call.func:
        case ast.Attribute(attr="execute", value=ast.Name(id=name)):
            nodes = tuple(walk_ast(_containing_scope(context, call)))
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


def _connection_diagnostics(context: PythonFileContext, calls: Sequence[ast.Call], code: str) -> list[Diagnostic]:
    tree = context.tree
    if tree is None:
        return []
    sql_scopes = {_containing_scope(context, call) for call in calls}
    owned_scopes = {_containing_scope(context, call) for call in calls if not _unowned_statement(call, context)}
    diagnostics: list[Diagnostic] = []
    scopes: list[ast.Module | ast.FunctionDef | ast.AsyncFunctionDef] = [
        tree,
        *context.nodes(ast.FunctionDef),
        *context.nodes(ast.AsyncFunctionDef),
    ]
    for scope in scopes:
        if scope in owned_scopes:
            continue
        nodes = _scope_nodes(scope)
        for call in _raw_connections(scope, nodes, _proven_pool_names(scope, nodes)):
            if context.suppressions.is_suppressed(call.lineno, code) or (
                scope in sql_scopes and not _hands_on_connection(call, nodes, context)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=code,
                    message="test acquires a raw database connection; use the owning store/service or an explicit test-support boundary",
                )
            )
    return diagnostics


def _hands_on_connection(acquisition: ast.Call, nodes: Sequence[ast.AST], context: PythonFileContext) -> bool:
    for node in nodes:
        if not isinstance(node, (ast.With, ast.AsyncWith)):
            continue
        for item in node.items:
            if item.context_expr is acquisition and isinstance(item.optional_vars, ast.Name):
                uses = tuple(walk_ast(node))
                names = {item.optional_vars.id, *_cursor_names(item.optional_vars.id, uses)}
                return any(
                    isinstance(use, ast.Name)
                    and use.id in names
                    and isinstance(use.ctx, ast.Load)
                    and not isinstance(context.parents.get(use), ast.Attribute)
                    for use in uses
                )
    return True


def _cursor_names(connection: str, nodes: Sequence[ast.AST]) -> frozenset[str]:
    names: set[str] = set()
    for node in nodes:
        match node:
            case (
                ast.withitem(
                    context_expr=ast.Call(func=ast.Attribute(attr="cursor", value=ast.Name(id=owner))),
                    optional_vars=ast.Name(id=name),
                )
                | ast.Assign(
                    value=ast.Call(func=ast.Attribute(attr="cursor", value=ast.Name(id=owner))),
                    targets=[ast.Name(id=name)],
                )
            ) if owner == connection:
                names.add(name)
            case _:
                pass
    return frozenset(names)


def _raw_connections(
    scope: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef, nodes: Sequence[ast.AST], names: frozenset[str]
) -> list[ast.Call]:
    return [
        node
        for node in nodes
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "connection"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in names
        and not _is_internal_fixture_connection(scope, node, nodes)
    ]


def _test_sql_calls(context: PythonFileContext) -> list[ast.Call]:
    path = context.path
    if not (is_test_path(path) or is_test_support_path(path) or "test_support" in path.parts):
        return []
    candidates = [
        node
        for node in context.nodes(ast.Call)
        if isinstance(node.func, ast.Attribute) and node.func.attr in _SQL_METHODS
    ]
    if not candidates:
        return []
    calls: list[ast.Call] = []
    for node in candidates:
        value = _execution_sql(node, context)
        if value is not None and _SQL_START.search(strip_sql_noise(value)):
            calls.append(node)
    matched_calls = set(calls)
    if any(
        isinstance(node.func, ast.Attribute)
        and node.func.attr in {"execute", "executemany"}
        and node not in matched_calls
        for node in candidates
    ):
        calls.extend(_direct_execution_calls(context))
    unique = {(call.lineno, call.col_offset): call for call in calls}
    return sorted(unique.values(), key=lambda item: (item.lineno, item.col_offset))


def _direct_execution_calls(context: PythonFileContext) -> list[ast.Call]:
    return [
        call
        for call in psycopg_execution_calls(context, include_injected=True, include_probes=True)
        if isinstance(call.func, ast.Attribute) and call.func.attr in _SQL_METHODS
    ]


def _execution_sql(call: ast.Call, context: PythonFileContext) -> str | None:
    return _literal_sql(_query_argument(call), context)


def _query_argument(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg in _QUERY_KEYWORDS), None)


def _literal_sql(node: ast.expr | None, context: PythonFileContext) -> str | None:
    match node:
        case ast.Call(func=ast.Attribute(attr="format", value=template)):
            return _literal_sql(template, context)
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


def _containing_scope(context: PythonFileContext, node: ast.AST) -> ast.AST:
    current = node
    while (parent := context.parents.get(current)) is not None:
        if isinstance(parent, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            return parent
        current = parent
    return current


def _is_non_collected_test_support(path: Path) -> bool:
    return "tests" in path.parts and not (path.name.startswith("test_") or path.name.endswith("_test.py"))


def _is_migration_test(path: Path) -> bool:
    parts = path.parts
    return any(
        part == "tests" and index + 1 < len(parts) and parts[index + 1] == "migrations"
        for index, part in enumerate(parts)
    )


def _proven_pool_names(
    scope: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef, nodes: Sequence[ast.AST]
) -> frozenset[str]:
    names: set[str] = set()
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        _pool_parameter_names(scope, names)
    for node in nodes:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if _tail(node.annotation) in _POOL_TYPES:
                names.add(node.target.id)
        elif (
            isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and _tail(node.value.func) in _POOL_TYPES
        ):
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
    return frozenset(names)


def _scope_nodes(scope: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    nodes: list[ast.AST] = []
    pending: list[ast.AST] = list(reversed(scope.body))
    while pending:
        node = pending.pop()
        nodes.append(node)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        pending.extend(reversed(list(child_nodes(node))))
    return nodes


def _tail(node: ast.expr | None) -> str:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case ast.Subscript(value=value):
            return _tail(value)
        case _:
            return ""


def _is_internal_fixture_connection(
    scope: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef, connection_call: ast.Call, nodes: Sequence[ast.AST]
) -> bool:
    if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)) or not _is_pytest_fixture(scope):
        return False
    context_item = next(
        (
            item
            for node in nodes
            if isinstance(node, (ast.With, ast.AsyncWith))
            for item in node.items
            if item.context_expr is connection_call
        ),
        None,
    )
    if context_item is None:
        return False
    if context_item.optional_vars is None:
        return True
    if not isinstance(context_item.optional_vars, ast.Name):
        return False
    bound_name = context_item.optional_vars.id
    return not any(
        isinstance(node, (ast.Return, ast.Yield, ast.YieldFrom))
        and node.value is not None
        and any(isinstance(value, ast.Name) and value.id == bound_name for value in walk_ast(node.value))
        for node in nodes
    )


def _is_pytest_fixture(scope: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        _tail(decorator.func if isinstance(decorator, ast.Call) else decorator) == "fixture"
        for decorator in scope.decorator_list
    )


def _pool_parameter_names(scope: ast.FunctionDef | ast.AsyncFunctionDef, names: set[str]) -> None:
    names.update(
        argument.arg
        for argument in [*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs]
        if _tail(argument.annotation) in _POOL_TYPES
    )
