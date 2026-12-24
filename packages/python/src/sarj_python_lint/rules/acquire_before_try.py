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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._statement_blocks import statement_blocks


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PG_LOCK_RE: Final = re.compile(r"pg_(?:try_)?advisory_lock\(")
_PG_RELEASE_RE: Final = re.compile(r"pg_advisory_unlock|\.close\(\)")
_ACQUIRE_TOKENS: Final = ("acquire", "advisory", "-=")
_BUFFERED_FETCH: Final = frozenset({"fetchone", "fetchall", "fetchmany"})
_COMPOUND_STMTS: Final = (
    ast.Try,
    ast.TryStar,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
)
_MESSAGE: Final = (
    "An await between this acquire and the try block that releases it can be cancelled, and then nothing releases it. "
    "Use `async with` if the object supports it; otherwise acquire on the line directly before `try`."
)
_SESSION_LOCK_MESSAGE: Final = (
    "An await between taking this session lock and the try block that releases it can be cancelled, and then a pooled "
    "connection keeps the lock. Take the lock inside the try block, and close the connection unless the unlock "
    "succeeded."
)
_BAD: Final = (
    "async def with_advisory_lock(cursor: object, conn: object, key: int):\n"
    '    await cursor.execute("SELECT pg_try_advisory_lock(%s)", (key,))\n'
    "    acquired = await cursor.fetchone()\n"
    "    await conn.commit()\n"
    "    try:\n"
    "        yield acquired\n"
    "    finally:\n"
    '        await cursor.execute("SELECT pg_advisory_unlock(%s)", (key,))\n'
)
_GOOD: Final = (
    "async def with_advisory_lock(cursor: object, conn: object, key: int):\n"
    "    try:\n"
    '        await cursor.execute("SELECT pg_try_advisory_lock(%s)", (key,))\n'
    "        acquired = await cursor.fetchone()\n"
    "        await conn.commit()\n"
    "        yield acquired\n"
    "    finally:\n"
    '        await cursor.execute("SELECT pg_advisory_unlock(%s)", (key,))\n'
)


@final
class AcquireBeforeTry(Rule):
    id = "acquire-before-try"
    code = "SARJ799"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Acquire a lock, semaphore, or counter as the last statement before the try block that releases it.",
        rationale=(
            "An await suspension point between acquiring a lock, semaphore, or counter and entering the try/finally "
            "block that releases it can be cancelled, leaking the acquired resource."
        ),
        remediation=(
            "Use `async with` for an asyncio lock or semaphore. Otherwise put the acquire or increment on the line "
            "directly before try. Do not move it inside a try whose finally always releases: a cancelled acquire then "
            "releases a lock that another task holds. A PostgreSQL session lock is different: the server can grant it "
            "while the query is being cancelled, and a rollback does not release it. Take it inside the try block, and "
            "close the connection unless the unlock succeeded."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks sibling statements within the same block for syntactic acquire/release pairs: PostgreSQL "
                "advisory lock literals (pg_advisory_lock/pg_try_advisory_lock <-> pg_advisory_unlock/.close()), "
                "zero-argument X.acquire() <-> X.release(), and counter increments T += n <-> T -= n."
            ),
            (
                "Reports only when an await expression (excluding already-buffered .fetchone()/.fetchall()/.fetchmany() "
                "calls) sits between the acquisition and the sibling try whose finally or bare/BaseException handler "
                "releases the same resource."
            ),
            (
                "Does not report a session advisory lock taken directly before try, although cancelling that query can "
                "also leave the lock on a pooled connection."
            ),
            "Abstains on test paths, generated files, and releases performed in callbacks or separate functions.",
        ),
        examples={
            "await-between-acquire-and-try": RuleExample(
                title="An await sits between acquiring a session advisory lock and entering the try/finally block",
                outcome=ExampleOutcome.MATCH,
                files={"app/locks.py": _BAD},
                focus_path="app/locks.py",
                expected_count=1,
                public=True,
            ),
            "acquire-inside-try": RuleExample(
                title="Acquiring inside the try block keeps cancellation cleanup intact",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/locks.py": _GOOD},
                focus_path="app/locks.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            is_test_path(context.path)
            or is_test_support_path(context.path)
            or context.generated
            or not _may_contain_finding(context.source)
            or context.tree is None
        ):
            return []
        findings: list[Diagnostic] = []
        for block in statement_blocks(context.tree, include_module=True):
            _check_block(block, context, findings)
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _may_contain_finding(source: str) -> bool:
    return "await" in source and any(token in source for token in _ACQUIRE_TOKENS)


def _check_block(block: Sequence[ast.stmt], context: PythonFileContext, findings: list[Diagnostic]) -> None:
    for index, stmt in enumerate(block):
        if isinstance(stmt, _COMPOUND_STMTS) or (key := _acquire_key(stmt)) is None:
            continue
        for later_index in range(index + 1, len(block)):
            candidate = block[later_index]
            if isinstance(candidate, ast.Try) and _try_releases(candidate, key):
                if later_index > index + 1 and _has_cancellable_await(block[index + 1 : later_index]):
                    findings.append(
                        Diagnostic(
                            context.path,
                            stmt.lineno,
                            stmt.col_offset + 1,
                            AcquireBeforeTry.code,
                            _SESSION_LOCK_MESSAGE if key[0] == "pglock" else _MESSAGE,
                            Severity.ERROR,
                        )
                    )
                break


def _acquire_key(stmt: ast.stmt) -> tuple[str, str] | None:
    if any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and _PG_LOCK_RE.search(node.value) is not None
        for node in walk_ast(stmt)
    ):
        return ("pglock", "")
    for node in walk_ast(stmt):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "acquire"
            and not node.args
        ):
            return ("acquire", ast.unparse(node.func.value))
    if isinstance(stmt, ast.AugAssign) and isinstance(stmt.op, ast.Add):
        return ("count", ast.unparse(stmt.target))
    return None


def _try_releases(try_stmt: ast.Try, key: tuple[str, str]) -> bool:
    if _body_releases(try_stmt.finalbody, key):
        return True
    return any(
        (handler.type is None or (isinstance(handler.type, ast.Name) and handler.type.id == "BaseException"))
        and _body_releases(handler.body, key)
        for handler in try_stmt.handlers
    )


def _body_releases(body: Sequence[ast.stmt], key: tuple[str, str]) -> bool:
    if not body:
        return False
    kind, target = key
    if kind == "count":
        return any(
            isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Sub) and ast.unparse(node.target) == target
            for stmt in body
            for node in walk_ast(stmt)
        )
    source = "\n".join(ast.unparse(stmt) for stmt in body)
    if kind == "pglock":
        return _PG_RELEASE_RE.search(source) is not None
    return f"{target}.release(" in source


def _has_cancellable_await(stmts: Sequence[ast.stmt]) -> bool:
    for stmt in stmts:
        for node in walk_ast(stmt):
            if isinstance(node, ast.Await) and not _is_buffered_fetch(node.value):
                return True
    return False


def _is_buffered_fetch(expr: ast.expr) -> bool:
    return isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr in _BUFFERED_FETCH
