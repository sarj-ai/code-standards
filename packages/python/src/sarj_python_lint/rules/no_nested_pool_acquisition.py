from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_ACQUIRE_METHODS: Final = frozenset({"acquire", "connection"})
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_MESSAGE = (
    "This acquires a second connection from `{pool}` while the connection acquired on line {line} is still held. "
    "Under load every task can hold one connection and wait for another until the pool times out. Reuse the held "
    "connection, or release it before acquiring again."
)


@final
class NoNestedPoolAcquisition(Rule):
    id = "no-nested-pool-acquisition"
    code = "SARJ616"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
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
                "chain, such as psycopg_pool and asyncpg pools. The inner acquisition must use the same receiver text "
                "and sit lexically inside the outer `with` statement, or later in the same statement, within one function."
            ),
            (
                "Acquisitions in nested functions, lambdas or classes, acquisitions through helper calls, and receivers "
                "rebound between the two acquisitions are not traced. A reentrant object with these method names would "
                "be reported; suppress it with a rationale."
            ),
            (
                "Tests and generated files are excluded, because tests deliberately open concurrent sessions against a "
                "fixture pool sized for them."
            ),
        ),
        examples=(
            RuleExample(
                example_id="nested-acquisition",
                title="An inner block waits for a second connection from the same pool",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/orders.py",
                        "async def copy_order(pool, order_id):\n"
                        "    async with pool.connection() as source:\n"
                        "        row = await source.execute('select 1')\n"
                        "        async with pool.connection() as target:\n"
                        "            await target.execute('select 2')\n",
                    ),
                ),
                focus_path=PurePosixPath("app/orders.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="reuse-held-connection",
                title="The inner work reuses the connection already held",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/orders.py",
                        "async def copy_order(pool, order_id):\n"
                        "    async with pool.connection() as connection:\n"
                        "        await connection.execute('select 1')\n"
                        "        await connection.execute('select 2')\n",
                    ),
                ),
                focus_path=PurePosixPath("app/orders.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        symbols = context.symbol_source
        if not any(method in symbols for method in _ACQUIRE_METHODS):
            return []
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        parents = context.parents
        findings: list[Diagnostic] = []
        for statement in context.nodes(ast.With, ast.AsyncWith):
            for index, item in enumerate(statement.items):
                receiver = _acquired_pool(item)
                if receiver is None:
                    continue
                held = _held_line(receiver, statement, index, parents)
                call = item.context_expr
                if held is None or context.suppressions.is_suppressed(call.lineno, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        call.lineno,
                        call.col_offset + 1,
                        self.code,
                        _MESSAGE.format(pool=receiver, line=held),
                        severity=Severity.WARNING,
                    )
                )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _acquired_pool(item: ast.withitem) -> str | None:
    match item.context_expr:
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if method in _ACQUIRE_METHODS:
            return _dotted(receiver)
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


def _held_line(
    receiver: str, statement: ast.With | ast.AsyncWith, index: int, parents: Mapping[ast.AST, ast.AST]
) -> int | None:
    for earlier in statement.items[:index]:
        if _acquired_pool(earlier) == receiver:
            return earlier.context_expr.lineno
    for enclosing in _enclosing_withs(statement, parents):
        for item in enclosing.items:
            if _acquired_pool(item) == receiver:
                return item.context_expr.lineno
    return None


def _enclosing_withs(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> Iterator[ast.With | ast.AsyncWith]:
    current = parents.get(node)
    while current is not None and not isinstance(current, _SCOPES):
        if isinstance(current, (ast.With, ast.AsyncWith)):
            yield current
        current = parents.get(current)
