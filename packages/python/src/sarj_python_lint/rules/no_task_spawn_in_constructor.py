from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SPAWNERS = ("asyncio.create_task", "asyncio.ensure_future")
_CONSTRUCTORS = frozenset({"__init__", "__post_init__", "init"})
_MESSAGE = (
    "This constructor starts a background task and does not keep the handle on the object. "
    "Nothing can await or cancel it, it can outlive a failed construction, and its errors go unobserved. "
    "Start it from an explicit async start method, keep the handle, and cancel it from a matching close method."
)
_BAD = """\
import asyncio


class Relay:
    def __init__(self, queue) -> None:
        self._queue = queue
        asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        await self._queue.get()
"""
_GOOD = """\
import asyncio


class Relay:
    def __init__(self, queue) -> None:
        self._queue = queue
        self._pump: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._pump = asyncio.create_task(self._drain())

    async def close(self) -> None:
        if self._pump is not None:
            self._pump.cancel()

    async def _drain(self) -> None:
        await self._queue.get()
"""


@final
class NoTaskSpawnInConstructor(Rule):
    id = "no-task-spawn-in-constructor"
    code = "SARJ650"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not spawn an unowned background task from a constructor.",
        rationale=(
            "A task created in a constructor or init function starts before the caller can finish building the "
            "object. A constructor that fails after spawning leaves the task running with no owner, and the task "
            "can read state that is not set yet."
        ),
        remediation=(
            "Create the task in an async start method or lifespan hook, keep the handle, and cancel and await it "
            "from a matching close method."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Matches calls to asyncio.create_task and asyncio.ensure_future, imported from asyncio, written "
                "directly in the body of a function named __init__, __post_init__ or init, when the task is "
                "discarded or kept only in a local name. A task is accepted when the call sits inside an assignment "
                "to an attribute or subscript, inside a method call on an attribute or subscript (add, append, "
                "update), when it is awaited or returned, or when its local name is later used in one of those ways. "
                "Task groups, loop methods and helper functions called from the constructor are not followed."
            ),
            "Nested functions, lambdas, tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="task-spawned-in-init",
                title="The constructor starts a task nothing owns",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("jobs/relay.py", _BAD),),
                focus_path=PurePosixPath("jobs/relay.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="task-spawned-in-start",
                title="An explicit start method owns the task",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("jobs/relay.py", _GOOD),),
                focus_path=PurePosixPath("jobs/relay.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not ("create_task" in context.symbol_source or "ensure_future" in context.symbol_source)
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        proof = AsyncApiProof(context)
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                message=_MESSAGE,
                severity=Severity.WARNING,
            )
            for call in context.nodes(ast.Call)
            if _owner_name(call, context) in _CONSTRUCTORS
            and not _stored_on_attribute(call, context)
            and any(proof.imported(call.func, name) for name in _SPAWNERS)
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _owner_name(node: ast.AST, context: PythonFileContext) -> str | None:
    current = context.parents.get(node)
    while current is not None:
        match current:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                return name
            case ast.Lambda() | ast.ClassDef():
                return None
            case _:
                current = context.parents.get(current)
    return None


def _stored_on_attribute(call: ast.Call, context: PythonFileContext) -> bool:
    if _owned_context(call, context):
        return True
    function = _enclosing_function(call, context)
    if function is None:
        return False
    names = _local_names(call, context)
    return any(
        _owned_context(node, context)
        for node in ast.walk(function)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in names
    )


def _enclosing_function(node: ast.AST, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    current = context.parents.get(node)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return current
            case _:
                current = context.parents.get(current)
    return None


def _owned_context(node: ast.AST, context: PythonFileContext) -> bool:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        match current:
            case ast.Await() | ast.Return() | ast.Yield() | ast.YieldFrom():
                return True
            case ast.Assign(targets=targets):
                return any(_has_owner_target(target) for target in targets)
            case ast.AnnAssign(target=target) | ast.AugAssign(target=target):
                return _has_owner_target(target)
            case ast.Call(func=ast.Attribute(value=ast.Attribute() | ast.Subscript())):
                return True
            case _:
                pass
        current = context.parents.get(current)
    return False


def _has_owner_target(target: ast.AST) -> bool:
    return any(isinstance(node, ast.Attribute | ast.Subscript) for node in ast.walk(target))


def _local_names(call: ast.Call, context: PythonFileContext) -> frozenset[str]:
    current = context.parents.get(call)
    while current is not None and not isinstance(current, ast.stmt):
        match current:
            case ast.NamedExpr(target=ast.Name(id=name)):
                return frozenset({name})
            case _:
                current = context.parents.get(current)
    match current:
        case ast.Assign(targets=targets):
            return frozenset(node.id for target in targets for node in ast.walk(target) if isinstance(node, ast.Name))
        case ast.AnnAssign(target=ast.Name(id=name)):
            return frozenset({name})
        case _:
            return frozenset()
