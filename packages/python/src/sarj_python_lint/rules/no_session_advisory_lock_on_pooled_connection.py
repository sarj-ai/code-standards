from __future__ import annotations

import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._native_object_contracts import SourcePosition
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import sql_string_value


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


_ACQUIRE_METHODS: Final = frozenset({"acquire", "connection"})
_QUERY_METHODS: Final = frozenset({"execute", "fetch", "fetchrow", "fetchval"})
_SESSION_LOCK: Final = re.compile(r"\bpg_(?:try_)?advisory_lock(?:_shared)?\s*\(", re.IGNORECASE)
_TRY_LOCK: Final = re.compile(r"\bpg_try_advisory_lock(?=(?:_shared)?\s*\()", re.IGNORECASE)
_TRY_LOCK_COLUMNS: Final = frozenset({"pg_try_advisory_lock", "pg_try_advisory_lock_shared"})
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
_FIXED = (
    "from contextlib import asynccontextmanager\n"
    "@asynccontextmanager\n"
    "async def tick_lock(pool, key):\n"
    "    async with pool.connection() as connection, connection.transaction():\n"
    "        cursor = await connection.execute('SELECT pg_try_advisory_xact_lock(%s)', (key,))\n"
    "        acquired = (await cursor.fetchone())[0]\n"
    "        yield acquired\n"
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
        autofix=AutofixPolicy.SAFE,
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
            (
                "Fixes only a `with pool.connection()` block that tries the lock, reads the result, yields it, and "
                "unlocks the same key in `finally`. It leaves blocks with comments in the `try`, files that read the "
                "result column by the name of the lock function, and files that mention `autocommit`."
            ),
            (
                "The fix cannot see a pool that another file configures with `autocommit`. There it opens a "
                "transaction that stays open across the `yield`, so `idle_in_transaction_session_timeout` applies."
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
                fixed_files={"app/scheduler_store.py": _FIXED},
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
            borrow = _unclosed_borrow(call, parents)
            if borrow is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    _MESSAGE.format(pool=ast.unparse(borrow.pool)),
                    severity=Severity.ERROR,
                    fixes=_build_fix(borrow.statement, call, context),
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


@dataclass(frozen=True, slots=True)
class _Borrow:
    statement: ast.With | ast.AsyncWith
    pool: ast.expr


def _unclosed_borrow(call: ast.Call, parents: Mapping[ast.AST, ast.AST]) -> _Borrow | None:
    current = parents.get(call)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                return None
            case ast.With(items=items) | ast.AsyncWith(items=items):
                for item in items:
                    if (receiver := _pool_receiver(item)) is not None:
                        return None if _closed_in_finally(current, item.optional_vars) else _Borrow(current, receiver)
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


def _build_fix(statement: ast.With | ast.AsyncWith, lock: ast.Call, context: PythonFileContext) -> tuple[Fix, ...]:
    match statement.items, statement.body:
        case (
            [
                ast.withitem(
                    context_expr=ast.Call(func=ast.Attribute(attr="connection")),
                    optional_vars=ast.Name(id=connection) as bound,
                )
            ],
            [
                ast.Assign(value=taken),
                *reads,
                (
                    ast.Assign(targets=[ast.Name(id=acquired)]) | ast.AnnAssign(target=ast.Name(id=acquired))
                ) as last_read,
                ast.Try(handlers=[], orelse=[]) as guarded,
            ],
        ) if (
            _awaited(taken) is lock
            and _runs_on(lock, connection)
            and all(
                isinstance(read, ast.Assign | ast.AnnAssign) and not _uses(read, connection)
                for read in (*reads, last_read)
            )
            and (yielded := _yielded_under_unlock(guarded, lock, acquired)) is not None
            and "autocommit" not in context.source
            and _follows_as(bound, context)
            and not _reads_result_column_named_after_function(context)
            and comment_line_numbers(context.source).isdisjoint(range(guarded.lineno, _end(guarded).line + 1))
            and (renamed := _transaction_lock_name(lock.args[0], context)) is not None
        ):
            return (
                Fix(
                    "Hold the lock for one transaction",
                    AutofixPolicy.SAFE,
                    python_source_hash(context.source),
                    (
                        _edit(_end(bound), _end(bound), f", {connection}.transaction()"),
                        renamed,
                        _edit(_start(guarded), _start(yielded), ""),
                        _edit(_end(yielded), _end(guarded), ""),
                    ),
                ),
            )
        case _:
            return ()


def _awaited(expression: ast.expr) -> ast.expr:
    return expression.value if isinstance(expression, ast.Await) else expression


def _runs_on(call: ast.Call, connection: str) -> bool:
    match call:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="execute"), keywords=[]):
            return receiver == connection
        case _:
            return False


def _uses(statement: ast.stmt, name: str) -> bool:
    return any(
        (isinstance(node, ast.Name) and node.id == name)
        or (isinstance(node, ast.Attribute) and node.attr == "connection")
        for node in walk_ast(statement)
    )


def _follows_as(bound: ast.Name, context: PythonFileContext) -> bool:
    return context.source.splitlines()[bound.lineno - 1].encode()[: bound.col_offset].endswith(b" as ")


def _reads_result_column_named_after_function(context: PythonFileContext) -> bool:
    return any(
        (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _TRY_LOCK_COLUMNS)
        or (isinstance(node, ast.Attribute) and node.attr in _TRY_LOCK_COLUMNS)
        or (isinstance(node, ast.Name) and node.id in _TRY_LOCK_COLUMNS)
        for node in context.nodes(ast.Constant, ast.Attribute, ast.Name)
    )


def _yielded_under_unlock(guarded: ast.Try, lock: ast.Call, acquired: str) -> ast.Expr | None:
    match guarded:
        case ast.Try(
            body=[ast.Expr(value=ast.Yield(value=ast.Name(id=yielded))) as result],
            finalbody=[ast.If(test=ast.Name(id=tested), body=[ast.Expr(value=released)], orelse=[])],
        ) if yielded == tested == acquired and _unlocks(_awaited(released), lock):
            return result
        case _:
            return None


def _unlocks(released: ast.expr, lock: ast.Call) -> bool:
    match lock.args[0]:
        case ast.Constant(value=str(taken)):
            unlock = ast.Constant(_TRY_LOCK.sub("pg_advisory_unlock", taken))
            expected = ast.Call(func=lock.func, args=[unlock, *lock.args[1:]], keywords=[])
            return ast.dump(released) == ast.dump(expected)
        case _:
            return False


def _transaction_lock_name(query: ast.expr, context: PythonFileContext) -> TextEdit | None:
    literal = ast.get_source_segment(context.source, query)
    if literal is None or "\n" in literal:
        return None
    names = list(_TRY_LOCK.finditer(literal))
    if len(names) != 1:
        return None
    start = query.col_offset + len(literal[: names[0].start()].encode())
    end = start + len(names[0][0])
    return _edit(SourcePosition(query.lineno, start), SourcePosition(query.lineno, end), "pg_try_advisory_xact_lock")


def _start(node: ast.stmt | ast.expr) -> SourcePosition:
    return SourcePosition(node.lineno, node.col_offset)


def _end(node: ast.stmt | ast.expr) -> SourcePosition:
    return SourcePosition(node.end_lineno or node.lineno, node.end_col_offset or node.col_offset)


def _edit(start: SourcePosition, end: SourcePosition, replacement: str) -> TextEdit:
    return TextEdit(start.line, start.column + 1, end.line, end.column + 1, replacement)
