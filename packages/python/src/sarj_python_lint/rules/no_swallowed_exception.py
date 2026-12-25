from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import walk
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
_SILENT_MESSAGE = (
    "This code drops {caught} without a log, a raise or a recorded result, so the caller reports success. Let it "
    "propagate, return a typed failure, or log a safe description at warning or error level."
)
_REMOTE_CLIENT_FAILURES: Final[Mapping[str, frozenset[str]]] = {
    "aiohttp": frozenset({"ClientConnectionError", "ClientConnectorError", "ClientError", "ClientResponseError"}),
    "asyncpg": frozenset({"InterfaceError", "PostgresConnectionError", "PostgresError"}),
    "botocore": frozenset({"BotoCoreError", "ClientError"}),
    "ftplib": frozenset({"Error", "error_perm", "error_proto", "error_reply", "error_temp"}),
    "google": frozenset(
        {"GoogleAPICallError", "GoogleAPIError", "InternalServerError", "RetryError", "ServiceUnavailable"}
    ),
    "http": frozenset({"BadStatusLine", "HTTPException", "IncompleteRead", "RemoteDisconnected"}),
    "httpx": frozenset(
        {
            "ConnectError",
            "ConnectTimeout",
            "InvalidURL",
            "PoolTimeout",
            "ReadTimeout",
            "TimeoutException",
            "WriteTimeout",
            "HTTPError",
            "HTTPStatusError",
            "NetworkError",
            "ProtocolError",
            "ReadError",
            "RemoteProtocolError",
            "RequestError",
            "TransportError",
            "WriteError",
        }
    ),
    "psycopg": frozenset({"DatabaseError", "Error", "OperationalError"}),
    "psycopg2": frozenset({"DatabaseError", "Error", "OperationalError"}),
    "poplib": frozenset({"error_proto"}),
    "redis": frozenset({"ConnectionError", "RedisError", "ResponseError", "TimeoutError"}),
    "requests": frozenset(
        {"ConnectTimeout", "ConnectionError", "HTTPError", "ReadTimeout", "RequestException", "Timeout"}
    ),
    "smtplib": frozenset(
        {
            "SMTPAuthenticationError",
            "SMTPConnectError",
            "SMTPDataError",
            "SMTPException",
            "SMTPHeloError",
            "SMTPRecipientsRefused",
            "SMTPResponseException",
            "SMTPSenderRefused",
            "SMTPServerDisconnected",
        }
    ),
    "sqlalchemy": frozenset({"DBAPIError", "OperationalError", "SQLAlchemyError"}),
    "urllib": frozenset({"HTTPError", "URLError"}),
}
_SLEEPS = frozenset({"anyio.sleep", "asyncio.sleep", "time.sleep"})
_CLEANUP_CALLS = frozenset(
    {
        "aclose",
        "cancel",
        "close",
        "disconnect",
        "kill",
        "quit",
        "release",
        "rollback",
        "shutdown",
        "stop",
        "terminate",
        "unlink",
    }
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
        summary="Surface caught operational failures instead of dropping them or recording them only at debug level.",
        rationale=(
            "A handler that catches a specific failure, writes it only to a debug or trace log and then continues "
            "makes the failure invisible: production log levels drop the record, the caller observes success and "
            "no traceback survives. Leaked resources and partial cleanups then go unnoticed. An empty handler "
            "around a remote call whose result nothing reads hides the failure in the same way."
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
                "the resolved traceback option leave the exception unattached. Info-level records are out of scope "
                "because they often implement deliberate fallbacks, retries and disconnects."
            ),
            (
                "A handler without any log call, or a contextlib.suppress block, is reported only when every caught "
                "type is a listed HTTP, SMTP, FTP, POP3, Redis, PostgreSQL, SQLAlchemy, Google API or botocore "
                "client error, including those clients' own timeout classes (OSError and the builtin TimeoutError "
                "are not listed; a module-level tuple of listed types in the same file is followed). The handler "
                "body must be only pass, an ellipsis, continue, sleep calls or a bare return from a function "
                "annotated -> None, and nothing may observe the guarded body: no else clause, no return, break, "
                "continue or yield, no attribute or item assignment, no cleanup call (close, cancel, unlink, kill "
                "and similar), and no name bound there is read elsewhere in the function. Handlers that return a "
                "value and suppress blocks for other types are not reported: in the product repositories they "
                "were deliberate probes, typed failures and best-effort cleanup."
            ),
            (
                "Bare, Exception and BaseException handlers belong to Ruff BLE001, S110 and S112. CancelledError "
                "belongs to SARJ458. ImportError probes, process control, iteration protocol, expected lookups "
                "(KeyError, IndexError, LookupError, AttributeError, FileNotFoundError, FileExistsError) and "
                "exception classes defined in the same module are treated as deliberate signals."
            ),
            (
                "Exception types must be builtins or imported names; aliases, tuples bound to variables and dynamic "
                "expressions abstain. Logger receivers are recognised by name. Code after the try statement, tests, "
                "test support and generated files are not analysed."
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
            "silent-remote-failure": RuleExample(
                title="A failed remote call is dropped and the loop continues",
                outcome=ExampleOutcome.MATCH,
                files={
                    "calls/cancel.py": (
                        "import httpx\n\n\n"
                        "async def cancel_calls(client: httpx.AsyncClient, call_ids: list[str]) -> None:\n"
                        "    for call_id in call_ids:\n"
                        "        try:\n"
                        "            response = await client.delete(call_id)\n"
                        "            response.raise_for_status()\n"
                        "        except httpx.HTTPError:\n"
                        "            continue\n"
                    )
                },
                focus_path="calls/cancel.py",
                expected_count=1,
                public=False,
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
        if not ("except" in source or "suppress" in source) or not any(
            marker in source for marker in ("debug", "trace", *_REMOTE_CLIENT_FAILURES)
        ):
            return []
        if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
            return []
        tree = context.tree
        if tree is None or context.has_wildcard_import:
            return []
        local_classes = frozenset(node.name for node in tree.body if isinstance(node, ast.ClassDef))
        diagnostics = [
            diagnostic
            for diagnostic in _diagnostics(context, local_classes)
            if not context.suppressions.is_suppressed(diagnostic.line, self.code)
        ]
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _diagnostics(context: PythonFileContext, local_classes: frozenset[str]) -> Iterator[Diagnostic]:
    for node in context.nodes(ast.Try, ast.TryStar):
        for handler in node.handlers:
            if (message := _finding_message(handler, node, context, local_classes)) is not None:
                yield _diagnostic(context, handler, message)
    if "suppress" not in context.symbol_source:
        return
    for block in context.nodes(ast.With, ast.AsyncWith):
        if (message := _suppress_message(block, context)) is not None:
            yield _diagnostic(context, block, message)


def _diagnostic(
    context: PythonFileContext, node: ast.ExceptHandler | ast.With | ast.AsyncWith, message: str
) -> Diagnostic:
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=NoSwallowedException.code,
        message=message,
        severity=Severity.ERROR,
    )


def _finding_message(
    handler: ast.ExceptHandler,
    statement: ast.Try | ast.TryStar,
    context: PythonFileContext,
    local_classes: frozenset[str],
) -> str | None:
    function = _enclosing_function(statement, context.parents)
    caught = _caught_names(handler.type, context.imports, local_classes)
    if caught is not None and _hidden_body(handler.body, function, context.imports):
        return _MESSAGE.format(caught=", ".join(caught))
    if (
        handler.type is None
        or statement.orelse
        or not all(_continues(item, function) or _sleeps(item, context.imports) for item in handler.body)
    ):
        return None
    return _silent_message(_tuple_members(handler.type, context), statement.body, function, context)


def _suppress_message(statement: ast.With | ast.AsyncWith, context: PythonFileContext) -> str | None:
    for item in statement.items:
        match item.context_expr:
            case ast.Call(func=func, args=[_, *_] as caught, keywords=[]) if (
                context.imports.resolved_qualified_name(func) == "contextlib.suppress"
            ):
                return _silent_message(caught, statement.body, _enclosing_function(statement, context.parents), context)
            case _:
                pass
    return None


def _tuple_members(expression: ast.expr, context: PythonFileContext) -> Sequence[ast.expr]:
    match expression:
        case ast.Tuple(elts=members):
            return members
        case ast.Name(id=name) if context.tree is not None:
            values = [
                statement.value
                for statement in context.tree.body
                if isinstance(statement, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name for target in statement.targets)
            ]
            match values:
                case [ast.Tuple(elts=members)]:
                    return members
                case _:
                    return [expression]
        case _:
            return [expression]


def _sleeps(statement: ast.stmt, imports: ImportIndex) -> bool:
    match statement:
        case ast.Expr(value=ast.Await(value=ast.Call(func=func)) | ast.Call(func=func)):
            return imports.resolved_qualified_name(func) in _SLEEPS
        case _:
            return False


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
        if _continues(statement, function):
            continue
        match statement:
            case ast.Expr(value=ast.Call() as call) if _hidden_log(call, imports):
                logged = True
            case _:
                return False
    return logged


def _continues(statement: ast.stmt, function: ast.FunctionDef | ast.AsyncFunctionDef | None) -> bool:
    match statement:
        case ast.Pass() | ast.Continue() | ast.Expr(value=ast.Constant()):
            return True
        case ast.Return(value=None) | ast.Return(value=ast.Constant(value=None)):
            return _returns_none(function)
        case _:
            return False


def _silent_message(
    caught: Sequence[ast.expr],
    body: Sequence[ast.stmt],
    function: ast.FunctionDef | ast.AsyncFunctionDef | None,
    context: PythonFileContext,
) -> str | None:
    if not body or not all(_remote_client_failure(item, context.imports) for item in caught):
        return None
    effects = [node for item in body for node in walk(item)]
    if any(_observable(node) for node in effects):
        return None
    bound = {node.id for node in effects if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    first, last = body[0].lineno, body[-1].end_lineno or body[-1].lineno
    scope_first, scope_last = (
        (1, len(context.source_lines)) if function is None else (function.lineno, function.end_lineno)
    )
    if any(
        name.id in bound
        and isinstance(name.ctx, ast.Load)
        and not first <= name.lineno <= last
        and scope_first <= name.lineno <= (scope_last or name.lineno)
        for name in context.nodes(ast.Name)
    ):
        return None
    return _SILENT_MESSAGE.format(caught=", ".join(ast.unparse(item) for item in caught))


def _observable(node: ast.AST) -> bool:
    match node:
        case (
            ast.Return()
            | ast.Break()
            | ast.Continue()
            | ast.Yield()
            | ast.YieldFrom()
            | ast.Attribute(ctx=ast.Store())
            | ast.Subscript(ctx=ast.Store())
        ):
            return True
        case ast.Call(func=ast.Attribute(attr=name) | ast.Name(id=name)):
            return name in _CLEANUP_CALLS
        case _:
            return False


def _remote_client_failure(expression: ast.expr, imports: ImportIndex) -> bool:
    if (qualified := imports.resolved_qualified_name(expression)) is None:
        return False
    package, _, rest = qualified.partition(".")
    return rest.rsplit(".", 1)[-1] in _REMOTE_CLIENT_FAILURES.get(package, frozenset())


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
        and not any(keyword.arg in {None, "exception"} for modifier in modifiers for keyword in modifier.keywords)
    )


def _may_attach_exception(calls: Sequence[ast.Call], option: _ExceptionOption) -> bool:
    for call in calls:
        for keyword in call.keywords:
            if keyword.arg is None:
                return True
            if keyword.arg == option:
                return literal_truth(keyword.value) is not False
    return False
