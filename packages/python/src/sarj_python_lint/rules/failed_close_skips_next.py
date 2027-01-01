import ast
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_BAD = "class Session:\n    async def aclose(self):\n        await self.stream.aclose()\n        await self.client.aclose()\n"
_GOOD = (
    "class Session:\n"
    "    async def aclose(self):\n"
    "        try:\n"
    "            await self.stream.aclose()\n"
    "        finally:\n"
    "            await self.client.aclose()\n"
)
_SEQUENCE = (
    "If `{first}` fails or is cancelled, `{skipped}` never runs. Put the later close in `finally`, "
    "or register the closes in reverse order with `contextlib.AsyncExitStack`, which runs them all."
)
_GATHERED = (
    "If one `{first}` fails, `gather` raises at once: the other closes are no longer awaited and their errors are lost. "
    "Pass `return_exceptions=True` and raise the failures together."
)
_CLOSE_VERBS = frozenset({"aclose", "cleanup", "close", "disconnect", "shutdown", "stop", "teardown", "terminate"})
_CALL_WRAPPERS = frozenset({"create_task", "ensure_future", "shield", "wait_for"})
_EVERY_ERROR = frozenset({"BaseException", "Exception"})
_EXITS = (ast.Break, ast.Continue, ast.Raise, ast.Return)
_SUSPENSIONS = (ast.Await, ast.AsyncFor, ast.AsyncWith)
_THREAD_RUNNERS = MappingProxyType({"run_in_executor": 1, "run_in_threadpool": 0, "run_sync": 0, "to_thread": 0})


class _Close(NamedTuple):
    call: str
    target: str
    statement: ast.stmt | ast.expr
    can_stop_the_rest: bool


class _SkippedClose(NamedTuple):
    node: ast.stmt | ast.expr
    message: str


@final
class FailedCloseSkipsNext(Rule):
    id = "failed-close-skips-next"
    code = "SARJ886"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Close every resource even when an earlier async close fails.",
        rationale=(
            "Cleanup that awaits one close after another stops at the first one that raises or is cancelled. Every "
            "resource after it stays open: a connection pool, a room or a log queue that nothing else will close."
        ),
        remediation=(
            "Register the closes with `contextlib.AsyncExitStack`, or nest two closes in `try`/`finally`. The stack runs "
            "them in reverse, so register the one that must run first last: `push_async_callback` for an async close, "
            "`callback` for a synchronous one. To close many at once, gather with `return_exceptions=True` and raise the "
            "failures as one exception group."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Recognizes a close by the function's name: aclose, cleanup, close, disconnect, shutdown, stop, teardown or terminate. A longer name that starts with one of these counts when it is private or takes no arguments, so `close_order(order)` does not. A short name with arguments, such as `broker.close(order)`, counts even when it is a business action.",
            "Only `finally` blocks and functions that are named as a close are checked for closes in a row. Code after the `yield` of a context manager and a loop that closes one item after another are not reported, and closes that share one `try` are found only when that `try` is at the top level of the block.",
            "The first close must be awaited and may not be returned. An `if` with an `else` or an early exit, closes of the same object, and closes of an object and one of its parts are not reported.",
            "A close under its own `try` or `contextlib.suppress` counts as handled, whatever that `try` catches. A close of the base class through `super()` is assumed not to fail, because many base classes do nothing there. A helper in the same file is trusted when it catches every Exception around all that it awaits.",
            "Any other close is assumed to fail or be cancelled, even one that never does. Tests, test support and generated files are excluded.",
        ),
        examples={
            "closes-in-a-row": RuleExample(
                title="A failed stream close leaves the client open",
                outcome=ExampleOutcome.MATCH,
                files={"app/session.py": _BAD},
                focus_path="app/session.py",
                expected_count=1,
                public=True,
            ),
            "close-in-finally": RuleExample(
                title="The client closes even when the stream does not",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/session.py": _GOOD},
                focus_path="app/session.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "await" not in context.symbol_source
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        quiet = _functions_that_handle_their_errors(context)
        found: list[_SkippedClose] = []
        for node in context.nodes(ast.Try, ast.TryStar):
            found.extend(_skipped_closes(node.finalbody, quiet))
        for node in context.nodes(ast.AsyncFunctionDef):
            if _names_a_close(node.name) or node.name == "__aexit__":
                found.extend(_skipped_closes(node.body, quiet))
        found.extend(
            _SkippedClose(node, _GATHERED.format(first=first))
            for node in context.nodes(ast.Await)
            if (first := _first_gathered_close(node.value, quiet)) is not None
        )
        return [
            Diagnostic(
                path=context.path,
                line=finding.node.lineno,
                col=finding.node.col_offset + 1,
                code=self.code,
                message=finding.message,
                severity=Severity.WARNING,
            )
            for finding in sorted(found, key=lambda item: (item.node.lineno, item.node.col_offset))
            if not context.suppressions.is_suppressed(finding.node.lineno, self.code)
        ]


def _functions_that_handle_their_errors(context: PythonFileContext) -> frozenset[str]:
    handled: dict[str, bool] = {}
    for function in context.nodes(ast.AsyncFunctionDef):
        owned = isinstance(context.parents.get(function), ast.ClassDef)
        call = f"self.{function.name}()" if owned else f"{function.name}()"
        handled[call] = handled.get(call, True) and _handles_its_errors(function)
    return frozenset(call for call, every in handled.items() if every)


def _handles_its_errors(function: ast.AsyncFunctionDef) -> bool:
    waiting = [statement for statement in function.body if _suspends(statement)]
    return bool(waiting) and all(map(_handles_every_error, waiting))


def _suspends(*nodes: ast.AST) -> bool:
    return any(isinstance(item, _SUSPENSIONS) for node in nodes for item in walk_ast(node))


def _handles_every_error(statement: ast.stmt) -> bool:
    match statement:
        case ast.Try(handlers=handlers, orelse=[], finalbody=last):
            return (
                any(_catches_every_error(handler.type) for handler in handlers)
                and not _suspends(*handlers, *last)
                and not any(isinstance(item, ast.Raise) for handler in handlers for item in walk_ast(handler))
            )
        case ast.With(items=[ast.withitem(context_expr=ast.Call(func=function, args=caught))]):
            return terminal_name(function) == "suppress" and any(
                terminal_name(error) in _EVERY_ERROR for error in caught
            )
        case _:
            return False


def _catches_every_error(caught: ast.expr | None) -> bool:
    match caught:
        case ast.Tuple(elts=types):
            return any(map(_catches_every_error, types))
        case ast.expr():
            return terminal_name(caught) in _EVERY_ERROR
        case None:
            return True


def _skipped_closes(body: Sequence[ast.stmt], quiet: AbstractSet[str]) -> list[_SkippedClose]:
    found: list[_SkippedClose] = []
    first: _Close | None = None
    for close in _closes_in(body):
        if first is None:
            first = close if close.can_stop_the_rest and close.call not in quiet else None
        elif _are_separate(first.target, close.target):
            found.append(_SkippedClose(first.statement, _SEQUENCE.format(first=first.call, skipped=close.call)))
            break
    for statement in body:
        if isinstance(statement, ast.Try):
            found.extend(_skipped_closes(statement.body, quiet))
    return found


def _closes_in(body: Sequence[ast.stmt]) -> Iterator[_Close]:
    for statement in body:
        match statement:
            case ast.If(body=nested, orelse=[]) if not any(isinstance(node, _EXITS) for node in walk_ast(statement)):
                yield from _closes_in(nested)
            case ast.For(body=nested, orelse=[]) | ast.AsyncFor(body=nested, orelse=[]) | ast.AsyncWith(body=nested):
                yield from _closes_in(nested)
            case ast.With(items=items, body=nested) if not any(_suppresses(item.context_expr) for item in items):
                yield from _closes_in(nested)
            case ast.Expr(value=ast.Await(value=value)):
                yield from _close_of(value, statement, can_stop_the_rest=True)
            case ast.Expr(value=value) | ast.Return(value=ast.Await(value=value)):
                yield from _close_of(value, statement, can_stop_the_rest=False)
            case _:
                pass


def _suppresses(expression: ast.expr) -> bool:
    return isinstance(expression, ast.Call) and terminal_name(expression.func) == "suppress"


def _close_of(expression: ast.expr, statement: ast.stmt | ast.expr, *, can_stop_the_rest: bool) -> Iterator[_Close]:
    if not isinstance(expression, ast.Call):
        return
    called = terminal_name(expression.func)
    if called in _CALL_WRAPPERS:
        if expression.args:
            yield from _close_of(expression.args[0], statement, can_stop_the_rest=can_stop_the_rest)
        return
    function, arguments = expression.func, expression.args
    if called is not None and called in _THREAD_RUNNERS:
        position = _THREAD_RUNNERS[called]
        if len(arguments) <= position:
            return
        function, arguments = arguments[position], arguments[position + 1 :]
        called = terminal_name(function)
    if called is None or not _is_a_close(called, takes_arguments=bool(arguments or expression.keywords)):
        return
    target = ast.unparse(
        function.value if isinstance(function, ast.Attribute) and called in _CLOSE_VERBS else expression
    )
    yield _Close(f"{ast.unparse(function)}()", target, statement, can_stop_the_rest and target != "super()")


def _is_a_close(called: str, *, takes_arguments: bool) -> bool:
    return called in _CLOSE_VERBS or (_names_a_close(called) and (called.startswith("_") or not takes_arguments))


def _names_a_close(called: str) -> bool:
    return called.strip("_").partition("_")[0] in _CLOSE_VERBS


def _are_separate(first: str, second: str) -> bool:
    return first != second and not first.startswith(f"{second}.") and not second.startswith(f"{first}.")


def _first_gathered_close(expression: ast.expr, quiet: AbstractSet[str]) -> str | None:
    match expression:
        case ast.Call(func=function, args=[wrapped, *_]) if terminal_name(function) in _CALL_WRAPPERS:
            return _first_gathered_close(wrapped, quiet)
        case ast.Call(func=function, args=arguments, keywords=keywords) if terminal_name(function) == "gather":
            pass
        case _:
            return None
    if any(keyword.arg in {"return_exceptions", None} for keyword in keywords):
        return None
    closes = [
        close for argument in arguments for close in _close_of(_repeated(argument), argument, can_stop_the_rest=True)
    ]
    many = len(closes) > 1 or any(isinstance(argument, ast.Starred) for argument in arguments)
    if len(closes) != len(arguments) or not many:
        return None
    return next((close.call for close in closes if close.call not in quiet), None)


def _repeated(argument: ast.expr) -> ast.expr:
    match argument:
        case ast.Starred(value=ast.GeneratorExp(elt=repeated) | ast.ListComp(elt=repeated)):
            return repeated
        case _:
            return argument
