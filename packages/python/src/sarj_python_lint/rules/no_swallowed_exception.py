from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._logging import is_logger_expr
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._suite_flow import literal_truth


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import Literal

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex

_RUFF_OWNED_BROAD_HANDLERS = frozenset({"Exception", "BaseException"})
LOOKUP_EXCEPTIONS = frozenset(
    {"AttributeError", "FileNotFoundError", "IndexError", "KeyError", "LookupError", "StopIteration"}
)
_DELIBERATE_CONTROL_SIGNALS = LOOKUP_EXCEPTIONS | {
    "FileExistsError",
    "GeneratorExit",
    "ImportError",
    "KeyboardInterrupt",
    "ModuleNotFoundError",
    "StopAsyncIteration",
    "SystemExit",
}


def _builtin_exception_names(root: type[BaseException]) -> Iterator[str]:
    yield root.__name__
    for child in root.__subclasses__():
        if child.__module__ == "builtins" and not child.__name__.startswith("_"):
            yield from _builtin_exception_names(child)


BUILTIN_EXCEPTIONS = frozenset(_builtin_exception_names(BaseException))
_HIDDEN_LEVELS = frozenset({"debug", "trace"})
_MESSAGE = (
    "This handler records {caught} only at debug or trace level and continues. Let it propagate, return a typed "
    "failure, or log a safe description at warning or error level."
)

type _ExceptionOption = Literal["exc_info", "exception"]

_SOURCE = """\
import logging

from google.api_core.exceptions import GoogleAPIError

logger = logging.getLogger(__name__)


def delete_object(store, path: str) -> None:
    try:
        store.delete(path=path)
    except (GoogleAPIError, OSError) as error:
{handler}
"""


@final
class NoSwallowedException(Rule):
    id = "no-swallowed-exception"
    code = "SARJ597"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Surface caught operational failures instead of recording them only at debug level.",
        rationale=(
            "A handler that catches a specific failure, writes it only to a debug or trace log and then continues "
            "makes the failure invisible: production log levels drop the record, the caller observes success and "
            "no traceback survives. Leaked resources and partial cleanups then go unnoticed."
        ),
        remediation=(
            "Let the error propagate, or handle it explicitly with a typed result the caller must inspect. For "
            "deliberate best-effort cleanup, log a safe description at warning or error level. If the exception "
            "is safe to log, attach it with logger.exception(...), logger.warning(..., exc_info=True) or "
            "logger.opt(exception=error).warning(...)."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only handlers whose whole body is debug/trace logging, optionally with pass, an ellipsis, continue "
                "or a bare return from a function annotated -> None, are reported. For resolved Loguru loggers, "
                "the last opt() controls exception attachment and bound or logged fields add record context. "
                "For other loggers, the call and then the latest binding take precedence when setting exc_info. "
                "The rule allows ambiguous exception options and unpacked keywords. Statically falsy values for "
                "the resolved traceback option leave the exception unattached. Info-level records and handlers "
                "without any log call are out of scope because they often implement deliberate fallbacks, retries "
                "and disconnects."
            ),
            (
                "Bare, Exception and BaseException handlers belong to Ruff BLE001, S110 and S112. CancelledError "
                "belongs to SARJ458. ImportError probes, process control, iteration protocol, expected lookups "
                "(KeyError, IndexError, LookupError, AttributeError, FileNotFoundError, FileExistsError) and "
                "exception classes defined in the same module are treated as deliberate signals."
            ),
            (
                "Exception types must be builtins or imported names; aliases, tuples bound to variables and dynamic "
                "expressions abstain. Logger receivers are recognised by name. contextlib.suppress, code after the "
                "try statement, tests, test support and generated files are not analysed."
            ),
        ),
        examples={
            "debug-only-cleanup": RuleExample(
                title="A cleanup failure is visible only at debug level",
                outcome=ExampleOutcome.MATCH,
                files={
                    "storage/cleanup.py": _SOURCE.format(
                        handler='        logger.debug("cleanup unavailable", extra={"error": type(error).__name__})'
                    )
                },
                focus_path="storage/cleanup.py",
                expected_count=1,
                public=True,
            ),
            "warning-with-traceback": RuleExample(
                title="Best-effort cleanup is recorded with the exception attached",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "storage/cleanup.py": _SOURCE.format(
                        handler='        logger.warning("cleanup failed", exc_info=error)'
                    )
                },
                focus_path="storage/cleanup.py",
                expected_count=0,
                public=True,
            ),
            "propagate": RuleExample(
                title="The failure propagates to the owner",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "storage/cleanup.py": "def delete_object(store, path: str) -> None:\n    store.delete(path=path)\n"
                },
                focus_path="storage/cleanup.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        source = context.symbol_source
        if "except" not in source or not ("debug" in source or "trace" in source):
            return []
        if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
            return []
        tree = context.tree
        if tree is None or context.has_wildcard_import:
            return []
        local_classes = frozenset(node.name for node in tree.body if isinstance(node, ast.ClassDef))
        parents = context.parents
        diagnostics: list[Diagnostic] = []
        for node in context.nodes(ast.Try, ast.TryStar):
            for handler in node.handlers:
                caught = _caught_names(handler.type, context.imports, local_classes)
                if caught is None or not _hidden_body(
                    handler.body, _enclosing_function(node, parents), context.imports
                ):
                    continue
                if context.suppressions.is_suppressed(handler.lineno, self.code):
                    continue
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=handler.lineno,
                        col=handler.col_offset + 1,
                        code=self.code,
                        message=_MESSAGE.format(caught=", ".join(caught)),
                        severity=Severity.ERROR,
                    )
                )
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _caught_names(
    expression: ast.expr | None, imports: ImportIndex, local_classes: frozenset[str]
) -> tuple[str, ...] | None:
    match expression:
        case ast.Tuple():
            elements = expression.elts
        case None:
            return None
        case _:
            elements = [expression]
    names: list[str] = []
    for element in elements:
        if (name := _operational_failure(element, imports, local_classes)) is None:
            return None
        names.append(name)
    return tuple(names)


def _operational_failure(expression: ast.expr, imports: ImportIndex, local_classes: frozenset[str]) -> str | None:
    ignored = _RUFF_OWNED_BROAD_HANDLERS | _DELIBERATE_CONTROL_SIGNALS
    match expression:
        case ast.Name(id=name) if imports.builtin_is_unshadowed(name):
            return None if name in ignored or name not in BUILTIN_EXCEPTIONS else name
        case ast.Name(id=name) if name in local_classes:
            return None
        case _:
            qualified = imports.resolved_qualified_name(expression)
            if qualified is None or qualified.rsplit(".", 1)[-1] in ignored | {"CancelledError"}:
                return None
            return ast.unparse(expression)


def _enclosing_function(
    node: ast.AST, parents: Mapping[ast.AST, ast.AST]
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    current = parents.get(node)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return current
            case ast.ClassDef() | ast.Lambda():
                return None
            case _:
                current = parents.get(current)
    return None


def _hidden_body(
    body: Sequence[ast.stmt], function: ast.FunctionDef | ast.AsyncFunctionDef | None, imports: ImportIndex
) -> bool:
    logged = False
    for statement in body:
        match statement:
            case ast.Pass() | ast.Continue() | ast.Expr(value=ast.Constant()):
                continue
            case ast.Return(value=None) | ast.Return(value=ast.Constant(value=None)) if _returns_none(function):
                continue
            case ast.Expr(value=ast.Call() as call) if _hidden_log(call, imports):
                logged = True
            case _:
                return False
    return logged


def _returns_none(function: ast.FunctionDef | ast.AsyncFunctionDef | None) -> bool:
    return function is not None and isinstance(function.returns, ast.Constant) and function.returns.value is None


def _hidden_log(call: ast.Call, imports: ImportIndex) -> bool:
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _HIDDEN_LEVELS:
        return False
    receiver = call.func.value
    latest_options: ast.Call | None = None
    modifiers: list[ast.Call] = []
    exc_info_calls = [call]
    while (
        isinstance(receiver, ast.Call)
        and isinstance(receiver.func, ast.Attribute)
        and receiver.func.attr in {"bind", "opt"}
    ):
        if receiver.func.attr == "bind":
            exc_info_calls.append(receiver)
        elif latest_options is None:
            latest_options = receiver
        modifiers.append(receiver)
        receiver = receiver.func.value
    if imports.resolved_qualified_name(receiver) == "loguru.logger":
        return latest_options is None or not _may_attach_exception((latest_options,), "exception")
    return (
        is_logger_expr(receiver)
        and not _may_attach_exception(exc_info_calls, "exc_info")
        and not any(
            keyword.arg in {None, "exception"}
            for modifier in modifiers
            for keyword in modifier.keywords
        )
    )


def _may_attach_exception(calls: Sequence[ast.Call], option: _ExceptionOption) -> bool:
    for call in calls:
        for keyword in call.keywords:
            if keyword.arg is None:
                return True
            if keyword.arg == option:
                return literal_truth(keyword.value) is not False
    return False
