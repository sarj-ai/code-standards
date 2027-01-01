from __future__ import annotations

import ast
from itertools import chain
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import has_own_yield, own_scope, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


type _Method = ast.FunctionDef | ast.AsyncFunctionDef

_ACQUIRE_METHODS: Final = frozenset({"acquire", "connection"})
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_POOL_NAME: Final = re.compile(r"(?:^|[._])pool$")
_CONNECTION_NAME: Final = re.compile(r"(?:^|_)(?:conn|connection)$")
_HELD_ARGUMENT: Final = re.compile(r"(?:^|_)a?(?:con|conn|connection|cursor|cur|tx|txn|trx|transaction)$")
_MESSAGE = (
    "This acquires a second connection from `{pool}` while the connection acquired on line {line} is still held. "
    "Under load every task can hold one connection and wait for another until the pool times out. Reuse the held "
    "connection, or release it before acquiring again."
)
_METHOD_MESSAGE = (
    "`self.{method}()` acquires a second connection from `{pool}` while the connection acquired on line {line} is "
    "still held. Under load every task can hold one connection and wait for another until the pool times out. Run "
    "the query on the held connection, or call the method after releasing it."
)


@final
class NoNestedPoolAcquisition(Rule):
    id = "no-nested-pool-acquisition"
    code = "SARJ616"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not acquire a second connection from a pool while holding one from it.",
        rationale=(
            "A bounded pool hands out at most its maximum size of connections. Code that holds one connection and "
            "waits for a second from the same pool deadlocks once every connection is held by a task that waits for "
            "another: each waits until the acquisition timeout, so the pool stalls under exactly the load it exists "
            "for. With one free connection the same code passes every test."
        ),
        remediation=(
            "Pass the connection already held to the inner work, or finish and release it before acquiring the next "
            "one. When two sessions are required, size the pool for it and acquire both in one documented place."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `with` and `async with` items that call `.connection()` or `.acquire()` on a name or attribute "
                "chain, such as psycopg_pool and asyncpg pools, and items that hand one pool to a helper and bind a "
                "connection, such as `read_only(self.pool) as conn`. A pool is a name that ends in `pool`. The inner "
                "acquisition must use the same receiver text and sit lexically inside the outer `with` statement, or "
                "later in the same statement, within one function."
            ),
            (
                "Follows `self.method()` calls into methods of the same class, through further `self` calls, when the "
                "method acquires from the same pool attribute of `self`. An async method counts only where it is awaited or entered."
            ),
            (
                "A helper or method whose arguments mention a held connection, cursor or transaction is taken to reuse "
                "it, so `self.save(await conn.fetchval(query))` is missed when `save` acquires again, and so "
                "is a method that opens `ensure(self.pool, conn)` for an optional `conn` that the caller left out."
            ),
            (
                "Acquisitions in nested functions, lambdas, generator expressions or classes, through other objects, inherited methods, module "
                "functions or `enter_async_context`, and receivers rebound between the two acquisitions are not traced. "
                "A reentrant object with these method names would be reported; suppress it with a rationale."
            ),
            (
                "Tests and generated files are excluded, because tests deliberately open concurrent sessions against a "
                "fixture pool sized for them."
            ),
        ),
        examples={
            "nested-acquisition": RuleExample(
                title="An inner block waits for a second connection from the same pool",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/orders.py": "async def copy_order(pool, order_id):\n"
                    "    async with pool.connection() as source:\n"
                    "        row = await source.execute('select 1')\n"
                    "        async with pool.connection() as target:\n"
                    "            await target.execute('select 2')\n"
                },
                focus_path="app/orders.py",
                expected_count=1,
                public=True,
            ),
            "method-acquires-again": RuleExample(
                title="A method called under a held connection reads on a second one",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/orders.py": "class OrderStore:\n"
                    "    async def get(self, order_id):\n"
                    "        async with self.pool.connection() as conn:\n"
                    "            return await conn.execute('select 1')\n"
                    "\n"
                    "    async def update(self, order_id, changes):\n"
                    "        async with self.pool.connection() as conn:\n"
                    "            if not changes:\n"
                    "                return await self.get(order_id)\n"
                    "            return await conn.execute('update orders set paid = true')\n"
                },
                focus_path="app/orders.py",
                expected_count=1,
            ),
            "reuse-held-connection": RuleExample(
                title="The inner work reuses the connection already held",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/orders.py": "async def copy_order(pool, order_id):\n"
                    "    async with pool.connection() as connection:\n"
                    "        await connection.execute('select 1')\n"
                    "        await connection.execute('select 2')\n"
                },
                focus_path="app/orders.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        symbols = context.symbol_source
        if "pool" not in symbols and not any(method in symbols for method in _ACQUIRE_METHODS):
            return []
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        parents = context.parents
        found: dict[ast.expr, str] = {}
        for class_ in context.nodes(ast.ClassDef):
            found.update(_method_acquisitions(class_, parents))
        for statement in context.nodes(ast.With, ast.AsyncWith):
            found.update(_direct_acquisitions(statement, parents))
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, message, severity=Severity.ERROR)
            for node, message in sorted(found.items(), key=lambda entry: (entry[0].lineno, entry[0].col_offset))
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _direct_acquisitions(
    statement: ast.With | ast.AsyncWith, parents: Mapping[ast.AST, ast.AST]
) -> Iterator[tuple[ast.expr, str]]:
    for item in statement.items:
        receiver = _acquired_pool(item)
        if receiver is None or _receives_connection(item.context_expr, parents):
            continue
        if (held := _held_line(frozenset({receiver}), item, parents)) is not None:
            yield item.context_expr, _MESSAGE.format(pool=receiver, line=held[1])


def _acquired_pool(item: ast.withitem) -> str | None:
    match item:
        case ast.withitem(context_expr=ast.Call(func=ast.Attribute(value=receiver, attr=method))) if (
            method in _ACQUIRE_METHODS
        ):
            return _dotted(receiver)
        case ast.withitem(context_expr=ast.Call() as call, optional_vars=ast.Name(id=name)) if _CONNECTION_NAME.search(
            name
        ):
            pools = [
                pool
                for argument in (*call.args, *(keyword.value for keyword in call.keywords))
                if (pool := _dotted(argument)) is not None and _POOL_NAME.search(pool)
            ]
            return pools[0] if len(pools) == 1 else None
        case _:
            return None


def _dotted(node: ast.expr) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _held_line(receivers: frozenset[str], node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> tuple[str, int] | None:
    child = node
    current = parents.get(node)
    while current is not None and not isinstance(current, (*_SCOPES, ast.GeneratorExp)):
        if isinstance(current, (ast.With, ast.AsyncWith)):
            for item in _entered_before(current, child):
                receiver = _acquired_pool(item)
                if receiver in receivers:
                    return receiver, item.context_expr.lineno
        child, current = current, parents.get(current)
    return None


def _entered_before(statement: ast.With | ast.AsyncWith, child: ast.AST) -> list[ast.withitem]:
    return statement.items[: statement.items.index(child)] if isinstance(child, ast.withitem) else statement.items


def _method_acquisitions(class_: ast.ClassDef, parents: Mapping[ast.AST, ast.AST]) -> Iterator[tuple[ast.Call, str]]:
    methods = {
        statement.name: statement
        for statement in class_.body
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    acquired = {name: _own_pools(method, parents) for name, method in methods.items()}
    if not any(acquired.values()):
        return
    calls = {name: list(_calls_run_in(method, methods, parents)) for name, method in methods.items()}
    _add_pools_of_callees(acquired, calls)
    for call, callee in chain.from_iterable(calls.values()):
        if (held := _held_line(acquired[callee], call, parents)) is not None:
            yield call, _METHOD_MESSAGE.format(method=callee, pool=held[0], line=held[1])


def _own_pools(method: _Method, parents: Mapping[ast.AST, ast.AST]) -> frozenset[str]:
    pools = (
        _acquired_pool(node)
        for node in own_scope(method)
        if isinstance(node, ast.withitem) and not _receives_connection(node.context_expr, parents)
    )
    return frozenset(pool for pool in pools if pool and pool.startswith("self.") and _POOL_NAME.search(pool))


def _calls_run_in(
    method: _Method, methods: Mapping[str, _Method], parents: Mapping[ast.AST, ast.AST]
) -> Iterator[tuple[ast.Call, str]]:
    for node in own_scope(method):
        if not isinstance(node, ast.Call):
            continue
        callee = _self_method(node)
        if callee in methods and _runs_here(node, methods[callee], parents) and not _receives_connection(node, parents):
            yield node, callee


def _add_pools_of_callees(acquired: dict[str, frozenset[str]], calls: Mapping[str, list[tuple[ast.Call, str]]]) -> None:
    changed = True
    while changed:
        changed = False
        for name, edges in calls.items():
            reached = acquired[name].union(*(acquired[callee] for _, callee in edges))
            changed = changed or reached != acquired[name]
            acquired[name] = reached


def _self_method(call: ast.Call) -> str:
    match call.func:
        case ast.Attribute(value=ast.Name(id="self"), attr=name):
            return name
        case _:
            return ""


def _runs_here(call: ast.Call, method: _Method, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(call):
        case ast.Await() | ast.withitem():
            return True
        case ast.For(iter=iterated) | ast.AsyncFor(iter=iterated) | ast.comprehension(iter=iterated):
            return iterated is call
        case _:
            return isinstance(method, ast.FunctionDef) and not has_own_yield(method)


def _receives_connection(call: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match call:
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if (
            method in _ACQUIRE_METHODS and _dotted(receiver) != "self"
        ):
            return False
        case ast.Call():
            pass
        case _:
            return False
    if any(
        keyword.arg and _HELD_ARGUMENT.search(keyword.arg) and not _is_none(keyword.value) for keyword in call.keywords
    ):
        return True
    held = _held_names(call, parents)
    for argument in (*call.args, *(keyword.value for keyword in call.keywords)):
        for node in walk_ast(argument):
            match node:
                case ast.Name(id=name) | ast.Attribute(attr=name) if name in held or _HELD_ARGUMENT.search(name):
                    return True
                case _:
                    pass
    return False


def _held_names(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> frozenset[str]:
    entered: list[ast.withitem] = []
    child = node
    current = parents.get(node)
    while current is not None and not isinstance(current, _SCOPES):
        if isinstance(current, (ast.With, ast.AsyncWith)):
            entered = [*_entered_before(current, child), *entered]
        child, current = current, parents.get(current)
    names: frozenset[str] = frozenset()
    for item in entered:
        if item.optional_vars is not None and (
            _acquired_pool(item) is not None or names & _names_in(item.context_expr)
        ):
            names |= frozenset(
                node.id
                for node in walk_ast(item.optional_vars)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
            )
    return names


def _is_none(expression: ast.expr) -> bool:
    return isinstance(expression, ast.Constant) and expression.value is None


def _names_in(expression: ast.expr) -> frozenset[str]:
    return frozenset(node.id for node in walk_ast(expression) if isinstance(node, ast.Name))
