import ast
from itertools import pairwise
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
from sarj_python_lint.rules._ast_index import children, statement_blocks
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._imports import target_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


type _Loop = ast.For | ast.AsyncFor

_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_LOOPS: Final = (ast.For, ast.AsyncFor, ast.While)
_TENACITY: Final = frozenset({"tenacity"})
_RETRYERS: Final = frozenset({"Retrying", "AsyncRetrying"})
_AFTER_TENACITY: Final = (
    "Tenacity has returned the result or raised by now, so this line never runs. Give the operation to the retryer "
    "instead of looping over it: `return Retrying(...)(operation)`."
)
_AFTER_ASYNC_TENACITY: Final = (
    "Tenacity has returned the result or raised by now, so this line never runs. Give an `async def` function to the "
    "retryer instead of looping over it: `return await AsyncRetrying(...)(operation)`. Not a lambda: Tenacity would "
    "hand back its coroutine without awaiting or repeating it."
)
_AFTER_LAST_ATTEMPT: Final = (
    "The loop already returns or raises in its last attempt, so this error should never be seen. Loop only over the "
    "attempts that may be repeated, and make the last one after the loop, where its own result or error ends the "
    "function."
)
_PATH: Final = "app/orders.py"
_HEADER: Final = """\
import asyncio
from collections.abc import Awaitable, Callable

ATTEMPTS = 3


async def save_order[T](write: Callable[[], Awaitable[T]]) -> T:
"""


@final
class NoImpossibleRetryEnd(Rule):
    id = "no-impossible-retry-end"
    code = "SARJ875"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not end a retry loop with code that cannot run.",
        rationale=(
            "A retry loop that returns or raises in its last attempt never ends by itself. Type checkers cannot see "
            "that, so a made-up `raise AssertionError` or `return None` follows it. The loop then depends on a "
            "comparison such as `attempt == ATTEMPTS`. If someone changes the range, sets the limit to 0 or repeats a "
            "waiting time, the caller gets an empty `AssertionError`, or a `None` that looks like a result, instead of "
            "the error that happened."
        ),
        remediation=(
            "Loop over the attempts that may be repeated, and make the last attempt after the loop: `return await "
            "write()`. Its error reaches the caller without a check. With Tenacity, give the operation to the retryer: "
            "`return await AsyncRetrying(..., reraise=True)(operation)`. The operation must be an `async def` function. "
            "A lambda, or another callable that only returns an awaitable, comes back un-awaited and is never repeated, "
            "and no type checker reports it. Wrap such a callable: `async def attempt(): return await write()`."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "After a loop over `Retrying(...)` or `AsyncRetrying(...)`, any statement is reported when the "
                "`with attempt:` block ends with `return`. A retryer held in a variable or returned by a function is "
                "not followed, and one with `retry_error_callback` or unpacked options is skipped, because it can end "
                "the loop."
            ),
            (
                "After another `for` loop, only `raise AssertionError` and `assert False` are reported, and only if "
                "the loop returns, raises, compares its own variable, and catches an exception or sleeps. The rule "
                "trusts the assertion and does not prove that the last attempt always ends the function."
            ),
            "Loops with `break` or `else`, `while` loops, tests, test support code and generated files are excluded.",
        ),
        examples={
            "last-attempt-inside": RuleExample(
                title="The loop has to know which attempt is the last",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: _HEADER
                    + """\
    for attempt in range(ATTEMPTS):
        try:
            return await write()
        except ConnectionError:
            if attempt == ATTEMPTS - 1:
                raise
            await asyncio.sleep(2**attempt)
    raise AssertionError("unreachable")
"""
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "last-attempt-after": RuleExample(
                title="The last attempt ends the function with its own result or error",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: _HEADER
                    + """\
    for attempt in range(ATTEMPTS - 1):
        try:
            return await write()
        except ConnectionError:
            await asyncio.sleep(2**attempt)
    return await write()
"""
                },
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        return [
            finding
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            for block in statement_blocks(function.body)
            for finding in self._impossible_ends(block, context)
        ]

    def _impossible_ends(self, block: Sequence[ast.stmt], context: PythonFileContext) -> Iterator[Diagnostic]:
        for position, (loop, after) in enumerate(pairwise(block)):
            if not isinstance(loop, (ast.For, ast.AsyncFor)) or loop.orelse or _has_own_break(loop):
                continue
            if _ends_in_tenacity(loop, context.imports):
                message = _AFTER_ASYNC_TENACITY if isinstance(loop, ast.AsyncFor) else _AFTER_TENACITY
            elif _asserts_impossible(block[position + 1 : position + 3]) and _decides_last_attempt(loop):
                message = _AFTER_LAST_ATTEMPT
            else:
                continue
            yield Diagnostic(
                context.path, after.lineno, after.col_offset + 1, self.code, message, severity=Severity.WARNING
            )


def _ends_in_tenacity(loop: _Loop, imports: ImportIndex) -> bool:
    match loop:
        case (
            ast.For(target=ast.Name(id=attempt), iter=ast.Call() as retryer, body=[ast.With() as block])
            | ast.AsyncFor(target=ast.Name(id=attempt), iter=ast.Call() as retryer, body=[ast.With() as block])
        ):
            return (
                imports.resolved_symbol(retryer.func, sources=_TENACITY) in _RETRYERS
                and not any(keyword.arg in {None, "retry_error_callback"} for keyword in retryer.keywords)
                and [ast.unparse(item) for item in block.items] == [attempt]
                and isinstance(block.body[-1], ast.Return)
            )
        case _:
            return False


def _asserts_impossible(after: Sequence[ast.stmt]) -> bool:
    match after:
        case [ast.Assign(targets=[ast.Name(id=name)]), ast.Raise(exc=ast.Call(args=[ast.Name(id=message)]) as error)]:
            return name == message and terminal_name(error.func) == "AssertionError"
        case [ast.Raise(exc=ast.Call(func=error)), *_] | [ast.Raise(exc=ast.Name() as error), *_]:
            return terminal_name(error) == "AssertionError"
        case [ast.Assert(test=ast.Constant(value=False)), *_]:
            return True
        case _:
            return False


def _decides_last_attempt(loop: _Loop) -> bool:
    names = target_names(loop.target)
    nodes = list(_own_nodes(loop.body))
    return (
        any(isinstance(node, ast.Return) for node in nodes)
        and any(isinstance(node, ast.Raise) for node in nodes)
        and any(
            isinstance(node, ast.ExceptHandler)
            or (isinstance(node, ast.Call) and terminal_name(node.func) in {"sleep", "_sleep"})
            for node in nodes
        )
        and any(
            _counts(side, names)
            for node in nodes
            if isinstance(node, ast.Compare)
            for side in (node.left, *node.comparators)
        )
    )


def _counts(side: ast.expr, names: Collection[str]) -> bool:
    match side:
        case ast.Name(id=name):
            return name in names
        case ast.BinOp(left=left, right=right):
            return _counts(left, names) or _counts(right, names)
        case _:
            return False


def _has_own_break(loop: _Loop) -> bool:
    pending: list[ast.AST] = list(loop.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Break):
            return True
        if isinstance(node, _LOOPS):
            pending.extend(node.orelse)
        elif not isinstance(node, _SCOPES):
            pending.extend(children(node))
    return False


def _own_nodes(statements: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPES):
            pending.extend(children(node))
