from __future__ import annotations

import ast
import re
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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._logging import is_logger_expr
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._suite_flow import literal_truth


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import Literal

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity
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
_DROPPED_MESSAGE = (
    "This loop drops {caught} for one item and goes on, so the caller cannot tell which items failed. Collect the "
    "failures, let it propagate, or log at warning or error level."
)
_HTTPX = (
    "ConnectError ConnectTimeout HTTPError HTTPStatusError InvalidURL NetworkError PoolTimeout ProtocolError "
    "ReadError ReadTimeout RemoteProtocolError RequestError TimeoutException TransportError WriteError WriteTimeout"
)
_SMTP = (
    "SMTPAuthenticationError SMTPConnectError SMTPDataError SMTPException SMTPHeloError SMTPRecipientsRefused "
    "SMTPResponseException SMTPSenderRefused SMTPServerDisconnected"
)
_REQUESTS = "ConnectTimeout ConnectionError HTTPError ReadTimeout RequestException Timeout"
_PSYCOPG = "DatabaseError Error OperationalError"
_REDIS = "ConnectionError RedisError ResponseError TimeoutError"
_REMOTE_CLIENT_FAILURES = frozenset(
    f"{module}.{name}"
    for modules, names in (
        (
            "aiohttp aiohttp.client_exceptions",
            "ClientConnectionError ClientConnectorError ClientError ClientResponseError",
        ),
        ("asyncpg asyncpg.exceptions", "InterfaceError PostgresConnectionError PostgresError"),
        ("botocore.exceptions", "BotoCoreError ClientError"),
        ("ftplib", "Error error_perm error_proto error_reply error_temp"),
        (
            "google.api_core.exceptions",
            "GoogleAPICallError GoogleAPIError InternalServerError RetryError ServiceUnavailable",
        ),
        ("http.client", "BadStatusLine HTTPException IncompleteRead RemoteDisconnected"),
        ("httpx", _HTTPX),
        ("poplib", "error_proto"),
        ("psycopg psycopg.errors psycopg2 psycopg2.errors", _PSYCOPG),
        ("redis redis.asyncio redis.exceptions", _REDIS),
        ("requests requests.exceptions", _REQUESTS),
        ("smtplib", _SMTP),
        ("sqlalchemy.exc", "DBAPIError OperationalError SQLAlchemyError"),
        ("urllib.error", "HTTPError URLError"),
    )
    for module in modules.split()
    for name in names.split()
)
_REMOTE_CLIENT_PACKAGES = tuple(sorted({name.partition(".")[0] for name in _REMOTE_CLIENT_FAILURES}))
_EMPTY_HANDLER = re.compile(r"^[ \t]*except\b[^\n]*:[^\n]*\n[ \t]*(?:continue|pass)\b", re.MULTILINE)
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
_READ_CALLS = frozenset({"exists", "fetch", "get", "head", "options", "ping", "read"})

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
            "no traceback survives. Leaked resources and partial cleanups then go unnoticed. A loop that ends "
            "each item with a remote call and an empty handler hides which items failed in the same way."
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
                "A handler without any log call is reported, as a warning, only in one shape: a try statement with "
                "one handler and no else or finally is the last statement of a for loop without else, the handler "
                "is exactly pass or continue, and every caught type is a listed HTTP, SMTP, FTP, POP3, Redis, "
                "PostgreSQL, SQLAlchemy, Google API or botocore client error, including those clients' own timeout "
                "classes (OSError and the builtin TimeoutError are not listed). A module-level tuple of listed "
                "types is followed when its name is bound once in the file. The guarded body must leave nothing to "
                "observe: no return, break, continue or yield, no attribute, item, global or nonlocal assignment, "
                "no cleanup call (close, cancel, unlink, rollback and similar), no call that takes another call's "
                "result as an argument, at least one call that is not a read by name (get, head, fetch and "
                "similar), and no name bound there read elsewhere in the function. while loops, handlers that "
                "sleep or return, and code after the try in the loop are out of scope: they are usually retries, "
                "probes and typed failures."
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
        if "except" not in source:
            return []
        debug_form = "debug" in source or "trace" in source
        dropped_form = any(package in source for package in _REMOTE_CLIENT_PACKAGES) and (
            _EMPTY_HANDLER.search(context.source) is not None
        )
        if not (debug_form or dropped_form):
            return []
        if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
            return []
        tree = context.tree
        if tree is None or context.has_wildcard_import:
            return []
        diagnostics: list[Diagnostic] = []
        if debug_form:
            diagnostics.extend(_debug_only(context, tree))
        if dropped_form:
            diagnostics.extend(_dropped_in_loop(context))
        return sorted(
            (item for item in diagnostics if not context.suppressions.is_suppressed(item.line, self.code)),
            key=lambda item: (item.line, item.col),
        )


def _debug_only(context: PythonFileContext, tree: ast.Module) -> Iterator[Diagnostic]:
    local_classes = frozenset(node.name for node in tree.body if isinstance(node, ast.ClassDef))
    parents = context.parents
    for node in context.nodes(ast.Try, ast.TryStar):
        for handler in node.handlers:
            caught = _caught_names(handler.type, context.imports, local_classes)
            if caught is not None and _hidden_body(handler.body, _enclosing_function(node, parents), context.imports):
                yield _diagnostic(context, handler, _MESSAGE.format(caught=", ".join(caught)), Severity.ERROR)


def _dropped_in_loop(context: PythonFileContext) -> Iterator[Diagnostic]:
    for loop in context.nodes(ast.For, ast.AsyncFor):
        match loop:
            case (
                ast.For(body=[*_, ast.Try() | ast.TryStar() as statement], orelse=[])
                | ast.AsyncFor(body=[*_, ast.Try() | ast.TryStar() as statement], orelse=[])
            ):
                pass
            case _:
                continue
        match statement:
            case (
                ast.Try(
                    body=[_, *_] as body,
                    handlers=[
                        ast.ExceptHandler(type=ast.expr() as caught, body=[ast.Continue() | ast.Pass()]) as handler
                    ],
                    orelse=[],
                    finalbody=[],
                )
                | ast.TryStar(
                    body=[_, *_] as body,
                    handlers=[
                        ast.ExceptHandler(type=ast.expr() as caught, body=[ast.Continue() | ast.Pass()]) as handler
                    ],
                    orelse=[],
                    finalbody=[],
                )
            ):
                members = _tuple_members(caught, context)
            case _:
                continue
        if (
            members
            and all(context.imports.resolved_qualified_name(item) in _REMOTE_CLIENT_FAILURES for item in members)
            and _unobserved(body, _enclosing_function(statement, context.parents), context)
        ):
            names = ", ".join(ast.unparse(item) for item in members)
            yield _diagnostic(context, handler, _DROPPED_MESSAGE.format(caught=names), Severity.WARNING)


def _diagnostic(
    context: PythonFileContext, handler: ast.ExceptHandler, message: str, severity: DiagnosticSeverity
) -> Diagnostic:
    return Diagnostic(
        path=context.path,
        line=handler.lineno,
        col=handler.col_offset + 1,
        code=NoSwallowedException.code,
        message=message,
        severity=severity,
    )


def _tuple_members(expression: ast.expr, context: PythonFileContext) -> Sequence[ast.expr]:
    match expression:
        case ast.Tuple(elts=members):
            return members
        case ast.Name(id=name) if name not in context.imports.bindings:
            return _constant_members(name, context)
        case _:
            return [expression]


def _constant_members(name: str, context: PythonFileContext) -> Sequence[ast.expr]:
    stores = [node for node in context.nodes(ast.Name) if node.id == name and not isinstance(node.ctx, ast.Load)]
    if len(stores) != 1 or any(node.arg == name for node in context.nodes(ast.arg)):
        return ()
    match context.parents.get(stores[0]):
        case ast.Assign(targets=[_], value=ast.Tuple(elts=members)) as statement if isinstance(
            context.parents.get(statement), ast.Module
        ):
            return members
        case _:
            return ()


def _unobserved(
    body: Sequence[ast.stmt], function: ast.FunctionDef | ast.AsyncFunctionDef | None, context: PythonFileContext
) -> bool:
    effects = [node for item in body for node in walk(item)]
    if any(_observable(node) for node in effects):
        return False
    calls = {name for node in effects if (name := _call_name(node)) is not None}
    if calls - {"raise_for_status"} <= _READ_CALLS:
        return False
    bound = {node.id for node in effects if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    return not bound or not _read_elsewhere(bound, body, function, context)


def _read_elsewhere(
    bound: set[str],
    body: Sequence[ast.stmt],
    function: ast.FunctionDef | ast.AsyncFunctionDef | None,
    context: PythonFileContext,
) -> bool:
    if any(bound.intersection(node.names) for node in context.nodes(ast.Global, ast.Nonlocal)):
        return True
    first, last = (
        min((item.lineno for item in body), default=0),
        max((item.end_lineno or item.lineno for item in body), default=0),
    )
    scope_first, scope_last = (
        (1, len(context.source_lines)) if function is None else (function.lineno, function.end_lineno or last)
    )
    return any(
        name.id in bound
        and isinstance(name.ctx, ast.Load)
        and not first <= name.lineno <= last
        and scope_first <= name.lineno <= scope_last
        for name in context.nodes(ast.Name)
    )


def _call_name(node: ast.AST) -> str | None:
    match node:
        case ast.Call(func=ast.Attribute(attr=name) | ast.Name(id=name)):
            return name
        case _:
            return None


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
        case ast.Call(args=arguments, keywords=keywords):
            return _call_name(node) in _CLEANUP_CALLS or any(
                isinstance(value, ast.Call | ast.Await)
                for value in (*arguments, *(keyword.value for keyword in keywords))
            )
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
