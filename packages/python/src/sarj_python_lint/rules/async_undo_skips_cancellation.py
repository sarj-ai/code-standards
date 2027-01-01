import ast
from dataclasses import dataclass
from types import MappingProxyType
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
from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._ast_names import is_none, terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint._file_context import PythonFileContext


_BAD = "async def publish(storage, catalog, path, data):\n    await storage.upload(path, data)\n    try:\n        await catalog.add(path)\n    except Exception:\n        await storage.delete(path)\n        raise\n"
_GOOD = _BAD.replace("except Exception:", "except BaseException:")
_MESSAGE = (
    "`await {undo}(...)` is skipped when this task is cancelled: CancelledError is a BaseException, "
    "so `except Exception` does not catch it. Undo and re-raise under `except BaseException`, "
    "or in `finally` unless the work succeeded."
)
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_SUSPENSIONS = (ast.Await, ast.AsyncWith, ast.AsyncFor, ast.Yield)
_UNDO_VERBS = frozenset(
    {
        "abort",
        "aclose",
        "cancel",
        "cleanup",
        "close",
        "delete",
        "deregister",
        "destroy",
        "discard",
        "disconnect",
        "drop",
        "release",
        "remove",
        "restore",
        "revert",
        "revoke",
        "shutdown",
        "stop",
        "teardown",
        "terminate",
        "undo",
        "unlock",
        "unpublish",
        "unregister",
        "unsubscribe",
    }
)
_UNDO_PREFIXES = ("clean_up", "roll_back_", "rollback_", "tear_down")
_CALL_WRAPPERS = frozenset({"create_task", "ensure_future", "gather", "shield", "wait_for"})
_THREAD_RUNNERS = MappingProxyType({"run_in_executor": 1, "run_in_threadpool": 0, "run_sync": 0, "to_thread": 0})
_LOGGERS = frozenset({"log", "logger", "logging"})
_CANCELLATIONS = frozenset({"BaseException", "Cancelled", "CancelledError"})


@dataclass(frozen=True, slots=True)
class _SkippedUndo:
    handler: ast.ExceptHandler
    undo: str


@final
class AsyncUndoSkipsCancellation(Rule):
    id = "async-undo-skips-cancellation"
    code = "SARJ860"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Undo earlier async work on cancellation too, not only on Exception.",
        rationale=(
            "A timeout, a closed request or a shutdown can cancel the task by raising CancelledError, which is a "
            "BaseException. A handler for Exception never runs then, so the uploaded file, claimed row or open "
            "connection that it would have undone stays behind."
        ),
        remediation=(
            "Catch BaseException, undo and re-raise, or undo in `finally` unless a success flag was set. The cancelled "
            "call may already have succeeded, so check that its result is not in use before undoing it. Keep the undo "
            "short: it runs after the deadline that cancelled the task. Shield it if a second cancellation must not "
            "stop it; under anyio or Trio it must be shielded, because every later await is cancelled again."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Recognizes an undo by the first word of the awaited function's name, such as delete, release or disconnect, so a call like stop_timer also counts. Other names, bare transaction rollbacks and calls that are not awaited are not reported.",
            "Only handlers for Exception that also raise are checked. A handler that always swallows the error, handles named exceptions only or uses `except*` is not reported.",
            "Not reported when the handler tests or copies the caught exception before the undo, when the undo depends on a condition other than whether a value exists, or when the body only waits for shielded work.",
            "Not reported when the same or an enclosing try statement in the function handles cancellation by calling something other than a logger, or calls the same undo in `finally`. An undo in `finally` under another name is not recognized.",
            "Cannot see cleanup that a caller or a context manager performs. Tests, test support and generated files are excluded.",
        ),
        examples={
            "undo-only-on-exception": RuleExample(
                title="Cancellation leaves the uploaded file behind",
                outcome=ExampleOutcome.MATCH,
                files={"app/publish.py": _BAD},
                focus_path="app/publish.py",
                expected_count=1,
                public=True,
            ),
            "undo-on-every-failure": RuleExample(
                title="Cancellation also deletes the uploaded file",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/publish.py": _GOOD},
                focus_path="app/publish.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not all(word in context.symbol_source for word in ("Exception", "await"))
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        diagnostics: list[Diagnostic] = []
        for node in context.nodes(ast.Try):
            if (skipped := _skipped_undo(node, context)) is None:
                continue
            handler = skipped.handler
            if context.suppressions.is_suppressed(handler.lineno, self.code):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=handler.lineno,
                    col=handler.col_offset + 1,
                    code=self.code,
                    message=_MESSAGE.format(undo=skipped.undo),
                    severity=Severity.WARNING,
                )
            )
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _skipped_undo(node: ast.Try, context: PythonFileContext) -> _SkippedUndo | None:
    handler = next((item for item in node.handlers if "Exception" in _caught_names(item, context)), None)
    if handler is None or not any(isinstance(item, ast.Raise) for item in _own_nodes(handler.body)):
        return None
    undo = _first_undo(handler)
    if undo is None or not _can_be_cancelled(node.body):
        return None
    tries = _tries_reached_by_cancellation(node, context)
    if not tries or any(_handles_cancellation(reached, undo, context) for reached in tries):
        return None
    return _SkippedUndo(handler, undo)


def _tries_reached_by_cancellation(node: ast.Try, context: PythonFileContext) -> list[ast.Try]:
    reached = [node]
    child: ast.AST = node
    while (parent := context.parents.get(child)) is not None:
        match parent:
            case ast.AsyncFunctionDef():
                return reached
            case ast.FunctionDef() | ast.Lambda() | ast.ClassDef():
                return []
            case ast.With() if any(_shields_scope(item.context_expr) for item in parent.items):
                return []
            case ast.Try() if child in parent.body:
                reached.append(parent)
            case _:
                pass
        child = parent
    return []


def _shields_scope(expression: ast.expr) -> bool:
    return isinstance(expression, ast.Call) and any(
        keyword.arg == "shield" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        for keyword in expression.keywords
    )


def _handles_cancellation(node: ast.Try, undo: str, context: PythonFileContext) -> bool:
    return any(
        _catches_cancellation(handler, context) and _does_more_than_log(handler) for handler in node.handlers
    ) or any(undo in _undo_names(call) for call in _own_nodes(node.finalbody) if isinstance(call, ast.Call))


def _catches_cancellation(handler: ast.ExceptHandler, context: PythonFileContext) -> bool:
    names = _caught_names(handler, context)
    return None in names or not names.isdisjoint(_CANCELLATIONS)


def _does_more_than_log(handler: ast.ExceptHandler) -> bool:
    return any(
        isinstance(item, ast.Call)
        for statement in handler.body
        if not _logs(statement)
        for item in _own_nodes([statement])
    )


def _logs(statement: ast.stmt) -> bool:
    match statement:
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=receiver))):
            return (terminal_name(receiver) or "").strip("_") in _LOGGERS
        case _:
            return False


def _caught_names(handler: ast.ExceptHandler, context: PythonFileContext) -> set[str | None]:
    match handler.type:
        case ast.Tuple(elts=types):
            return {_exception_name(caught, context) for caught in types}
        case ast.expr() as caught:
            return {_exception_name(caught, context)}
        case None:
            return {None}


def _exception_name(caught: ast.expr, context: PythonFileContext) -> str | None:
    if not isinstance(caught, ast.Name | ast.Attribute):
        return None
    if (imported := context.imports.resolved_qualified_name(caught)) is not None:
        return imported.rpartition(".")[2]
    if isinstance(caught, ast.Name) and _is_assigned(caught.id, context):
        return None
    return terminal_name(caught)


def _is_assigned(name: str, context: PythonFileContext) -> bool:
    return name in context.imports.shadowed_names and not any(item.name == name for item in context.nodes(ast.ClassDef))


def _can_be_cancelled(body: list[ast.stmt]) -> bool:
    return any(
        isinstance(item, _SUSPENSIONS) and not (isinstance(item, ast.Await) and _is_shielded(item.value))
        for item in _own_nodes(body)
    )


def _is_shielded(expression: ast.expr) -> bool:
    match expression:
        case ast.Call(func=function, args=[wrapped, *_]):
            name = terminal_name(function)
            return name == "shield" or (name == "wait_for" and _is_shielded(wrapped))
        case _:
            return False


def _undo_names(expression: ast.expr) -> list[str]:
    match expression:
        case ast.Call(func=function, args=arguments):
            called = terminal_name(function)
        case ast.Starred(value=ast.GeneratorExp(elt=repeated) | ast.ListComp(elt=repeated)):
            return _undo_names(repeated)
        case _:
            return []
    if called in _CALL_WRAPPERS:
        return [name for argument in arguments for name in _undo_names(argument)]
    if called is not None and called in _THREAD_RUNNERS:
        position = _THREAD_RUNNERS[called]
        called = terminal_name(arguments[position]) if len(arguments) > position else None
    return [called] if called is not None and _names_an_undo(called) else []


def _names_an_undo(called: str) -> bool:
    words = called.strip("_").lower()
    return words.partition("_")[0] in _UNDO_VERBS or words.startswith(_UNDO_PREFIXES)


def _first_undo(handler: ast.ExceptHandler) -> str | None:
    pending: list[ast.AST] = list(reversed(handler.body))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Await) and (undone := _undo_names(node.value)):
            return undone[0]
        if _decides_on_the_error(node, handler.name):
            return None
        if not _may_be_skipped(node):
            pending.extend(reversed(children(node)))
    return None


def _decides_on_the_error(node: ast.AST, error: str | None) -> bool:
    match node:
        case ast.If(test=value) | ast.IfExp(test=value) | ast.While(test=value) | ast.Match(subject=value):
            return _mentions(value, error)
        case ast.Assign(value=value) | ast.NamedExpr(value=value) | ast.AnnAssign(value=ast.expr() as value):
            return _mentions(value, error)
        case _:
            return False


def _may_be_skipped(node: ast.AST) -> bool:
    match node:
        case ast.If(test=test) | ast.IfExp(test=test) | ast.While(test=test):
            return not _asks_whether_it_exists(test)
        case _:
            return isinstance(node, (*_FUNCTIONS, ast.ExceptHandler, ast.Match))


def _asks_whether_it_exists(test: ast.expr) -> bool:
    match test:
        case ast.Name() | ast.Attribute():
            return True
        case ast.Compare(ops=[ast.IsNot()], comparators=[compared]):
            return is_none(compared)
        case _:
            return False


def _mentions(expression: ast.expr, name: str | None) -> bool:
    return name is not None and any(isinstance(item, ast.Name) and item.id == name for item in _own_nodes([expression]))


def _own_nodes(roots: Iterable[ast.AST]) -> Iterator[ast.AST]:
    pending = list(roots)[::-1]
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _FUNCTIONS):
            pending.extend(reversed(children(node)))
