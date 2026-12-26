from __future__ import annotations

import ast
from itertools import pairwise
import re
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_ASYNC_SLEEPS: Final = frozenset({"asyncio.sleep", "anyio.sleep", "trio.sleep"})
_DURATION_KEYWORDS: Final = frozenset({"delay", "seconds"})
_CONSTANT_NAME: Final = re.compile(r"_*[A-Z][A-Z0-9_]*")
_MESSAGE: Final = (
    "fixed sleep before an assertion guesses how long the code under test needs; await its signal or poll "
    "the condition with a deadline"
)

type _TestFunction = ast.FunctionDef | ast.AsyncFunctionDef


@final
class NoFixedSleepBeforeAssert(Rule):
    id = "no-fixed-sleep-before-assert"
    code = "SARJ455"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not sleep for a fixed interval and then assert in a test.",
        rationale=(
            "A fixed sleep followed by an assertion guesses how long the code under test needs. On a loaded CI "
            "runner the guess is too short and the test flakes; on an idle one every run pays the whole interval."
        ),
        remediation=(
            "Await the signal the code exposes, such as an event, future, queue item, or fake callback, or poll the "
            "condition with a deadline. For lock contention, wait with a deadline for evidence that the task is "
            "blocked on the lock before checking its completion. If the test uses a virtual clock, patches time "
            "or deliberately checks a quiet window, name that reason in an exact SARJ455 suppression."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only pytest-collected test functions in test_*.py and *_test.py modules are inspected; fixtures, helpers, nested functions, and conftest.py are not.",
            (
                "A direct assert must immediately follow the sleep in the same block. For a saved completion "
                "check, four consecutive statements must create a task with asyncio.create_task, await asyncio.sleep "
                "with a positive numeric literal, save that task's done() result and assert the saved name. "
                "The last two steps may use not. Only the assert can follow a with or async with exit."
            ),
            "The rule cannot distinguish virtual clocks, patched time or intentional quiet windows from real delays.",
            "A duration is fixed only when built from numeric literals and UPPER_CASE constants; durations read from other names or from calls are not reported.",
            "Sleeps inside loops are treated as polling, and time.sleep in an async test is left to Ruff ASYNC251.",
        ),
        examples={
            "test-sleeps-then-asserts": RuleExample(
                title="A test waits a guessed interval before asserting",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_monitor.py": "import asyncio\n\n\nasync def test_reports_silence(monitor):\n    monitor.start()\n"
                    "    await asyncio.sleep(0.5)\n    assert monitor.reason == 'silence'\n"
                },
                focus_path="tests/test_monitor.py",
                expected_count=1,
                public=True,
            ),
            "test-awaits-signal-then-asserts": RuleExample(
                title="A test awaits the signal with a deadline before asserting",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_monitor.py": "import asyncio\n\n\nasync def test_reports_silence(monitor):\n    monitor.start()\n"
                    "    await asyncio.wait_for(monitor.fired.wait(), timeout=5)\n"
                    "    assert monitor.reason == 'silence'\n"
                },
                focus_path="tests/test_monitor.py",
                expected_count=0,
                public=True,
            ),
            "test-blocks-then-asserts": RuleExample(
                title="A synchronous test blocks for a guessed interval before asserting",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_worker.py": "import time\n\n\ndef test_worker_drains_queue(worker, queue):\n    worker.start()\n"
                    "    time.sleep(1)\n    assert queue.pending() == 0\n"
                },
                focus_path="tests/test_worker.py",
                expected_count=1,
                scenario="blocking-sleep",
                public=True,
            ),
            "test-polls-with-deadline-then-asserts": RuleExample(
                title="A synchronous test polls the condition with a deadline before asserting",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_worker.py": "import time\n\n\ndef test_worker_drains_queue(worker, queue):\n    worker.start()\n"
                    "    deadline = time.monotonic() + 5\n"
                    "    while queue.pending() and time.monotonic() < deadline:\n        time.sleep(0.01)\n"
                    "    assert queue.pending() == 0\n"
                },
                focus_path="tests/test_worker.py",
                expected_count=0,
                scenario="blocking-sleep",
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        signals = context.symbol_source
        if not _is_collected_test_module(path) or "sleep" not in signals or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.imports
        diagnostics = [
            Diagnostic(path=path, line=statement.lineno, col=statement.col_offset + 1, code=self.code, message=_MESSAGE)
            for test in collected_tests(tree.body)
            for statement in _sleeps_before_assertions(test.body, test, imports)
        ]
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _is_collected_test_module(path: Path) -> bool:
    return path.suffix == ".py" and (path.stem.startswith("test_") or path.stem.endswith("_test"))


def _sleeps_before_assertions(
    block: Sequence[ast.stmt], test: _TestFunction, imports: ImportIndex
) -> Iterator[ast.stmt]:
    for index, (previous, following) in enumerate(pairwise(block)):
        if not isinstance(following, ast.Assert):
            continue
        if _is_fixed_sleep(previous, test, imports):
            yield previous
        match previous:
            case ast.With() | ast.AsyncWith():
                preceding = previous.body
            case ast.Assign() | ast.AnnAssign():
                preceding = block[max(0, index - 2) : index + 1]
            case _:
                continue
        match preceding:
            case [*_, creation, sleep, saved] if _is_positive_asyncio_sleep(sleep, imports):
                if _asserts_saved_completion(creation, saved, following, imports):
                    yield sleep
            case _:
                pass
    for statement in block:
        for nested in _straight_line_blocks(statement):
            yield from _sleeps_before_assertions(nested, test, imports)


def _is_positive_asyncio_sleep(statement: ast.stmt, imports: ImportIndex) -> bool:
    match statement:
        case ast.Expr(value=ast.Await(value=ast.Call() as call)):
            if imports.resolved_qualified_name(call.func) != "asyncio.sleep":
                return False
            delay = call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "delay"), None)
            if isinstance(delay, ast.Constant):
                value = delay.value
                return isinstance(value, int | float) and not isinstance(value, bool) and value > 0
        case _:
            pass
    return False


def _asserts_saved_completion(
    creation: ast.stmt, statement: ast.stmt, assertion: ast.Assert, imports: ImportIndex
) -> bool:
    match statement:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
        ):
            check = _without_not(assertion.test)
            if not isinstance(check, ast.Name) or check.id != name:
                return False
            match _without_not(value):
                case ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="done"), args=[], keywords=[]):
                    return _creates_task(creation, receiver, imports)
                case _:
                    return False
        case _:
            return False


def _creates_task(statement: ast.stmt, receiver: str, imports: ImportIndex) -> bool:
    match statement:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as call)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as call)
        ):
            return name == receiver and imports.resolved_qualified_name(call.func) == "asyncio.create_task"
        case _:
            return False


def _without_not(expression: ast.expr) -> ast.expr:
    while isinstance(expression, ast.UnaryOp) and isinstance(expression.op, ast.Not):
        expression = expression.operand
    return expression


def _straight_line_blocks(statement: ast.stmt) -> list[list[ast.stmt]]:
    match statement:
        case ast.If(body=body, orelse=orelse):
            return [body, orelse]
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return [body]
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            return [body, *(handler.body for handler in handlers), orelse, finalbody]
        case ast.Match(cases=cases):
            return [case.body for case in cases]
        case _:
            return []


def _is_fixed_sleep(statement: ast.stmt, test: _TestFunction, imports: ImportIndex) -> bool:
    match statement:
        case ast.Expr(value=ast.Await(value=ast.Call() as call)):
            return imports.resolved_qualified_name(call.func) in _ASYNC_SLEEPS and _has_fixed_duration(call)
        case ast.Expr(value=ast.Call() as call) if isinstance(test, ast.FunctionDef):
            return imports.resolved_qualified_name(call.func) == "time.sleep" and _has_fixed_duration(call)
        case _:
            return False


def _has_fixed_duration(call: ast.Call) -> bool:
    duration = (
        call.args[0]
        if call.args
        else next((keyword.value for keyword in call.keywords if keyword.arg in _DURATION_KEYWORDS), None)
    )
    match duration:
        case None | ast.Constant(value=0):
            return False
        case _:
            return _is_fixed(duration)


def _is_fixed(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=int() | float()):
            return True
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _CONSTANT_NAME.fullmatch(name) is not None
        case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=operand):
            return _is_fixed(operand)
        case ast.BinOp(left=left, op=ast.Add() | ast.Sub() | ast.Mult() | ast.Div() | ast.FloorDiv(), right=right):
            return _is_fixed(left) and _is_fixed(right)
        case _:
            return False
