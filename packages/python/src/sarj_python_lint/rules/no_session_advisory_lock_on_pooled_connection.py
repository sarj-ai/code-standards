from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import sql_string_value


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


_ACQUIRE_METHODS: Final = frozenset({"acquire", "connection"})
_QUERY_METHODS: Final = frozenset({"execute", "fetch", "fetchrow", "fetchval"})
_SESSION_LOCK: Final = re.compile(r"\bpg_(?:try_)?advisory_lock(?:_shared)?\s*\(", re.IGNORECASE)
_MESSAGE = (
    "This takes a session-level advisory lock on a connection borrowed from `{pool}`. The lock belongs to the "
    "backend, not the borrower: a cancellation or failed unlock returns the connection to the pool still holding it, "
    "and every other worker sees the lock as busy until the connection is recycled. Use the `_xact_` lock inside "
    "a transaction, or close the connection in `finally` unless it is known to hold no lock."
)
_PRE_FIX = (
    "from contextlib import asynccontextmanager\n"
    "@asynccontextmanager\n"
    "async def tick_lock(pool, key):\n"
    "    async with pool.connection() as connection:\n"
    "        cursor = await connection.execute('SELECT pg_try_advisory_lock(%s)', (key,))\n"
    "        acquired = (await cursor.fetchone())[0]\n"
    "        try:\n"
    "            yield acquired\n"
    "        finally:\n"
    "            if acquired:\n"
    "                await connection.execute('SELECT pg_advisory_unlock(%s)', (key,))\n"
)
_TRANSACTION_SCOPED = (
    "from contextlib import asynccontextmanager\n"
    "@asynccontextmanager\n"
    "async def tick_lock(pool, key):\n"
    "    async with pool.connection() as connection, connection.transaction():\n"
    "        cursor = await connection.execute('SELECT pg_try_advisory_xact_lock(%s)', (key,))\n"
    "        yield (await cursor.fetchone())[0] is True\n"
)
_CLOSED_UNLESS_CLEAN = (
    "from contextlib import asynccontextmanager\n"
    "@asynccontextmanager\n"
    "async def tick_lock(pool, key):\n"
    "    async with pool.connection() as connection:\n"
    "        holds_no_lock = False\n"
    "        try:\n"
    "            cursor = await connection.execute('SELECT pg_try_advisory_lock(%s)', (key,))\n"
    "            acquired = (await cursor.fetchone())[0]\n"
    "            holds_no_lock = not acquired\n"
    "            yield acquired\n"
    "        finally:\n"
    "            if not holds_no_lock:\n"
    "                await connection.close()\n"
)


@final
class NoSessionAdvisoryLockOnPooledConnection(Rule):
    id = "no-session-advisory-lock-on-pooled-connection"
    code = "SARJ699"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Take Postgres advisory locks at transaction scope, or on a connection that is closed after use, never at session scope on a pooled connection.",
        rationale=(
            "`pg_advisory_lock` and `pg_try_advisory_lock` hold until explicitly unlocked or the backend session "
            "ends; COMMIT and ROLLBACK do not release them. A pooled connection outlives its borrower, so when the "
            "borrower is cancelled between the lock and the unlock, the unlock query fails, or a transaction-mode "
            "pooler sends the unlock to another backend, the lock stays on a connection that goes back to the pool. "
            "Every other worker then reads the lock as busy and silently skips its scheduled work until that "
            "connection is recycled, with no error raised."
        ),
        remediation=(
            "Use `pg_try_advisory_xact_lock` or `pg_advisory_xact_lock` inside `connection.transaction()`, so the "
            "lock ends with the transaction. When the lock must outlive a transaction, close the connection in "
            "`finally` unless it is known to hold no lock, or take it on a dedicated unpooled connection."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks string literals passed as the first argument of `.execute()`, `.fetch()`, `.fetchrow()` or "
                "`.fetchval()` that call `pg_advisory_lock`, `pg_try_advisory_lock` or their `_shared` forms, inside a "
                "`with` or `async with` item that calls `.connection()` or `.acquire()`, within one function."
            ),
            (
                "The connection counts as discarded when a `finally` block inside that `with` statement calls "
                "`.close()` on the bound connection name; the condition guarding the close is not evaluated."
            ),
            (
                "SQL held in variables, constants or composed objects, connections acquired outside a `with` item or "
                "passed in from a caller, and locks taken through helper calls are not traced."
            ),
            "Tests and generated files are excluded, because test doubles and probes carry lock SQL deliberately.",
        ),
        examples={
            "session-lock-on-pooled-connection": RuleExample(
                title="A session-level lock is unlocked in finally on a pooled connection",
                outcome=ExampleOutcome.MATCH,
                files={"app/scheduler_store.py": _PRE_FIX},
                focus_path="app/scheduler_store.py",
                expected_count=1,
                public=True,
            ),
            "transaction-scoped-lock": RuleExample(
                title="A transaction-scoped lock ends with the transaction",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/scheduler_store.py": _TRANSACTION_SCOPED},
                focus_path="app/scheduler_store.py",
                expected_count=0,
                public=True,
            ),
            "connection-closed-unless-clean": RuleExample(
                title="The connection is closed in finally unless it is known to hold no lock",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/scheduler_store.py": _CLOSED_UNLESS_CLEAN},
                focus_path="app/scheduler_store.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            _SESSION_LOCK.search(context.source) is None
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        parents = context.parents
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if not _takes_session_lock(call):
                continue
            pool = _unclosed_pool(call, parents)
            if pool is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    _MESSAGE.format(pool=pool),
                    severity=Severity.ERROR,
                )
            )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _takes_session_lock(call: ast.Call) -> bool:
    match call:
        case ast.Call(func=ast.Attribute(attr=method), args=[ast.Constant() | ast.TemplateStr() as query, *_]) if (
            method in _QUERY_METHODS
        ):
            return _SESSION_LOCK.search(sql_string_value(query) or "") is not None
        case _:
            return False


def _unclosed_pool(call: ast.Call, parents: Mapping[ast.AST, ast.AST]) -> str | None:
    current = parents.get(call)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                return None
            case ast.With(items=items) | ast.AsyncWith(items=items):
                for item in items:
                    if (receiver := _pool_receiver(item)) is not None:
                        return None if _closed_in_finally(current, item.optional_vars) else ast.unparse(receiver)
            case _:
                pass
        current = parents.get(current)
    return None


def _pool_receiver(item: ast.withitem) -> ast.expr | None:
    match item.context_expr:
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if method in _ACQUIRE_METHODS:
            return receiver
        case _:
            return None


def _closed_in_finally(statement: ast.With | ast.AsyncWith, bound: ast.expr | None) -> bool:
    if not isinstance(bound, ast.Name):
        return False
    return any(
        _closes(node, bound.id)
        for block in walk_ast(statement)
        if isinstance(block, (ast.Try, ast.TryStar))
        for final_statement in block.finalbody
        for node in walk_ast(final_statement)
    )


def _closes(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="close")):
            return receiver == name
        case _:
            return False
