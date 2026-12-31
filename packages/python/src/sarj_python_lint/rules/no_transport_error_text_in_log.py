from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._logging import LOG_METHODS, is_logger_expr
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


type _HttpKind = Literal["response", "client"]

_HTTP_LIBRARIES: Final = frozenset({"httpx", "requests", "aiohttp", "urllib3", "httpcore"})
_ERROR_SUFFIXES: Final = ("Error", "Exception", "Timeout")
_NON_MESSAGE_KEYWORDS: Final = frozenset({"exc_info", "exception", "stack_info", "stacklevel"})
_HTTP_VERBS: Final = frozenset({"get", "post", "put", "patch", "delete", "request", "send"})
_BODY_ATTRIBUTES: Final = frozenset({"text", "content"})
_BODY_METHODS: Final = frozenset({"text", "read", "json", "content"})
_ERROR_ATTRIBUTES: Final = frozenset({"text", "content", "args", "message", "url", "request", "body"})
_ERROR_NAMES: Final = frozenset(
    {"TooManyRedirects", "InvalidURL", "InvalidSchema", "MissingSchema", "UnsupportedProtocol"}
)
_CLIENT_SUFFIXES: Final = ("Client", "Session", "Pool", "Manager")
_URL_PREFIXES: Final = ("http://", "https://", "/")
_NO_CLIENTS: Final[frozenset[str]] = frozenset()
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_MESSAGE = (
    "This {sink} renders an HTTP exception or response body, which can carry the request URL, the response body or a recipient identifier "
    "past log masking. Log the status code and the exception type, or a fixed message."
)
_REJECTED = """\
import aiohttp
from loguru import logger


async def recognize(client: aiohttp.ClientSession, payload: dict[str, str]) -> None:
    try:
        async with client.post("https://api.example.test/transcribe", json=payload) as response:
            response.raise_for_status()
    except aiohttp.ClientError as exc:
        logger.exception("Hamsa API client error", error=str(exc))
"""
_ACCEPTED = _REJECTED.replace(
    'exception("Hamsa API client error", error=str(exc))',
    'error("Hamsa API client error", error_type=type(exc).__name__)',
)
_ADVISORY_RAISE = """\
import aiohttp


async def receive(ws: aiohttp.ClientWebSocketResponse) -> str:
    try:
        return await ws.receive_str()
    except aiohttp.WSMessageTypeError as exc:
        message = f"Realtime STT stream ended with close code {ws.close_code}: {exc}"
        raise ConnectionError(message) from exc
"""
_SAFE_RAISE = _ADVISORY_RAISE.replace(": {exc}", "")


@final
class NoTransportErrorTextInLog(Rule):
    id = "no-transport-error-text-in-log"
    code = "SARJ660"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not log or raise the text of an HTTP transport error or a response body.",
        rationale=(
            "The text of an HTTP client exception includes the request URL, and a response body echoes whatever the "
            "remote service chose to return, including names, addresses and phone numbers from the request. Copying "
            "either into a log line or a new exception moves personal data into log storage and error reports, "
            "past any masker that only inspects structured fields."
        ),
        remediation=(
            "Log the status code and `type(exc).__name__`, or a fixed message with an identifier you control. "
            "Keep the original exception reachable with `raise ... from exc` so a traceback still shows it."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "An error requires a direct log argument of the form `exc`, `str(exc)`, `repr(exc)` or an f-string of "
                "these, with unshadowed builtins and an imported HTTP exception class among the types caught by "
                "`except`. The log statement must precede control flow or rebinding in the handler. Other rendering "
                "forms, response bodies and raised exceptions emit warnings."
            ),
            (
                "Checks an `except` handler that names an exception class imported from httpx, requests, aiohttp, "
                "urllib3 or httpcore, and logger calls or `raise` expressions inside it that pass the bound "
                "exception (directly, through str, repr, an f-string, `%`, `format`, a slice, a conditional, a "
                "walrus or a local alias), its `args`, `message`, `request` or `url`, or the body of its `response` "
                "(`text`, `content`, `json()`)."
            ),
            (
                "Also checks the same sinks for the body (`text`, `content`, `text()`, `read()`, `json()`) of a "
                "local variable that holds an HTTP response: assigned from a call on a client created by one of those "
                "libraries or annotated with its type, on a `self` attribute declared as such a client or only ever "
                "assigned one, or from a call on a client-like name whose first argument looks like a URL, in a file "
                "that imports one of those libraries."
            ),
            (
                "A handler for a broad `Exception`, or for a wrapper error type, is not followed back to the call "
                "that failed. Taint is followed in source order without branch analysis. Tests and generated files are excluded."
            ),
        ),
        examples={
            "logs-transport-error-text": RuleExample(
                title="The log line renders the HTTP client exception",
                outcome=ExampleOutcome.MATCH,
                files={"speech/hamsa.py": _REJECTED},
                focus_path="speech/hamsa.py",
                expected_count=1,
                public=True,
            ),
            "logs-error-type": RuleExample(
                title="The log line carries only the exception type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"speech/hamsa.py": _ACCEPTED},
                focus_path="speech/hamsa.py",
                expected_count=0,
                public=True,
            ),
            "wraps-websocket-error-text": RuleExample(
                title="A raised connection error includes the WebSocket exception text",
                outcome=ExampleOutcome.MATCH,
                files={"speech/stream.py": _ADVISORY_RAISE},
                focus_path="speech/stream.py",
                expected_count=1,
                public=True,
                scenario="websocket-close",
            ),
            "raises-with-websocket-close-code": RuleExample(
                title="A raised connection error carries the WebSocket close code",
                outcome=ExampleOutcome.NO_MATCH,
                files={"speech/stream.py": _SAFE_RAISE},
                focus_path="speech/stream.py",
                expected_count=0,
                public=True,
                scenario="websocket-close",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        imports = context.imports
        if not _imports_http_library(context):
            return []
        findings: list[Diagnostic] = []
        ambiguous = ambiguous_import_names(context)
        renderers = _unshadowed_renderers(imports, ambiguous)
        for handler in context.nodes(ast.ExceptHandler):
            if handler.name is None or not _catches_transport_error(handler.type, imports):
                continue
            error_calls: frozenset[ast.Call] = (
                frozenset(_direct_logs(handler.body, handler.name, renderers))
                if not isinstance(context.parents[handler], ast.TryStar)
                and _catches_transport_error(handler.type, imports, ambiguous)
                else frozenset()
            )
            findings.extend(_diagnostics(context, handler.body, handler.name, error_calls=error_calls))
        method_clients = _method_clients(context)
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            clients = method_clients.get(function, _NO_CLIENTS)
            findings.extend(_diagnostics(context, function.body, None, function.args, clients=clients))
        unique: dict[tuple[int, int], Diagnostic] = {}
        for item in findings:
            location = (item.line, item.col)
            previous = unique.get(location)
            if previous is None or previous.severity is Severity.WARNING or item.severity is Severity.ERROR:
                unique[location] = item
        return sorted(unique.values(), key=lambda item: (item.line, item.col))


def _unshadowed_renderers(imports: ImportIndex, ambiguous: frozenset[str]) -> frozenset[str]:
    return frozenset(
        name
        for name in ("str", "repr")
        if imports.builtin_is_unshadowed(name) and not ambiguous.intersection({name, "*"})
    )


def _imports_http_library(context: PythonFileContext) -> bool:
    for node in context.nodes(ast.Import, ast.ImportFrom):
        if isinstance(node, ast.ImportFrom):
            modules = [node.module or ""] if node.level == 0 else []
        else:
            modules = [alias.name for alias in node.names]
        if any(module.split(".", maxsplit=1)[0] in _HTTP_LIBRARIES for module in modules):
            return True
    return False


def _catches_transport_error(
    node: ast.expr | None, imports: ImportIndex, ambiguous: frozenset[str] = frozenset()
) -> bool:
    match node:
        case ast.Tuple(elts=elements):
            return any(_catches_transport_error(element, imports, ambiguous) for element in elements)
        case ast.Name() | ast.Attribute():
            if ambiguous and _chain_root(node) in ambiguous:
                return False
            if (qualified := imports.resolved_qualified_name(node)) is None:
                return False
            module, _, symbol = qualified.rpartition(".")
            return module.split(".", maxsplit=1)[0] in _HTTP_LIBRARIES and (
                symbol.endswith(_ERROR_SUFFIXES) or symbol in _ERROR_NAMES
            )
        case _:
            return False


def _scope_walk(statements: Sequence[ast.stmt], *, shadowed: str | None = None) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [item for item in reversed(statements) if not isinstance(item, _SCOPES)]
    while pending:
        node = pending.pop()
        if shadowed is not None and isinstance(node, ast.ExceptHandler) and node.name == shadowed:
            continue
        yield node
        pending.extend(reversed([child for child in child_nodes(node) if not isinstance(child, _SCOPES)]))


@dataclass(frozen=True, slots=True)
class _Sink:
    call: ast.Call
    kind: str
    arguments: tuple[ast.expr, ...]


def _diagnostics(
    context: PythonFileContext,
    statements: Sequence[ast.stmt],
    error: str | None,
    arguments: ast.arguments | None = None,
    *,
    error_calls: frozenset[ast.Call] = frozenset(),
    clients: frozenset[str] = _NO_CLIENTS,
) -> Iterator[Diagnostic]:
    tainted: set[str] = set() if error is None else {error}
    bodies = _response_names(statements, context.imports, arguments, clients)
    for node in _scope_walk(statements, shadowed=error):
        alias = _alias(node)
        if alias is not None:
            if _renders(alias[1], tainted, error, bodies):
                tainted.add(alias[0])
            elif isinstance(alias[1], ast.Constant):
                tainted.discard(alias[0])
            continue
        sink = _sink(node)
        if sink is None or not any(_renders(item, tainted, error, bodies) for item in sink.arguments):
            continue
        if not context.suppressions.is_suppressed(sink.call.lineno, "SARJ660"):
            yield Diagnostic(
                context.path,
                sink.call.lineno,
                sink.call.col_offset + 1,
                "SARJ660",
                _MESSAGE.format(sink=sink.kind),
                severity=Severity.ERROR if sink.call in error_calls else Severity.WARNING,
            )


def _direct_logs(statements: Sequence[ast.stmt], error: str, renderers: frozenset[str]) -> Iterator[ast.Call]:
    for statement in statements:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr)) or any(
            isinstance(node, ast.Name) and node.id == error and isinstance(node.ctx, ast.Store)
            for node in walk_ast(statement)
        ):
            return
        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
            continue
        call = statement.value
        if _sink(call) is not None and any(
            _direct_text(argument, error, renderers)
            for argument in (
                *call.args,
                *(keyword.value for keyword in call.keywords if keyword.arg not in _NON_MESSAGE_KEYWORDS),
            )
        ):
            yield call


def _direct_text(node: ast.expr, error: str, renderers: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=name):
            return name == error
        case ast.Call(func=ast.Name(id=renderer), args=[ast.Name(id=name)], keywords=[]):
            return name == error and renderer in renderers
        case ast.JoinedStr(values=values):
            return any(
                isinstance(value, ast.FormattedValue) and _direct_text(value.value, error, renderers)
                for value in values
            )
        case _:
            return False


def _alias(node: ast.AST) -> tuple[str, ast.expr] | None:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            return name, value
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
            return name, value
        case ast.NamedExpr(target=ast.Name(id=name), value=value):
            return name, value
        case _:
            return None


def _sink(node: ast.AST) -> _Sink | None:
    match node:
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if method in LOG_METHODS and is_logger_expr(
            receiver
        ):
            arguments = [
                *node.args,
                *(keyword.value for keyword in node.keywords if keyword.arg not in _NON_MESSAGE_KEYWORDS),
                *_bound_values(receiver),
            ]
            return _Sink(node, "log call", tuple(arguments))
        case ast.Raise(exc=ast.Call() as constructor):
            return _Sink(
                constructor, "raised exception", (*constructor.args, *(item.value for item in constructor.keywords))
            )
        case _:
            return None


def _bound_values(receiver: ast.expr) -> Iterator[ast.expr]:
    current = receiver
    while isinstance(current, ast.Call) and isinstance(current.func, ast.Attribute):
        if current.func.attr == "bind":
            yield from (keyword.value for keyword in current.keywords)
        current = current.func.value


def _response_names(
    statements: Sequence[ast.stmt],
    imports: ImportIndex,
    arguments: ast.arguments | None,
    attribute_clients: frozenset[str],
) -> frozenset[str]:
    bodies: set[str] = set()
    clients: set[str] = set(attribute_clients)

    def record(name: str, value: ast.expr | None, annotation: ast.expr | None = None) -> None:
        for kind in (_http_kind(annotation, imports), _http_kind(value, imports)):
            if kind == "client":
                clients.add(name)
            elif kind == "response":
                bodies.add(name)
        if value is not None and _is_http_call(value, clients):
            bodies.add(name)

    if arguments is not None:
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
            record(argument.arg, None, argument.annotation)
    for node in _scope_walk(statements):
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.NamedExpr(target=ast.Name(id=name), value=value)
            ):
                record(name, value)
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value):
                record(name, value, annotation)
            case ast.With(items=items) | ast.AsyncWith(items=items):
                for item in items:
                    if isinstance(item.optional_vars, ast.Name):
                        record(item.optional_vars.id, item.context_expr)
            case _:
                pass
    return frozenset(bodies)


def _method_clients(context: PythonFileContext) -> dict[ast.AST, frozenset[str]]:
    methods: dict[ast.AST, frozenset[str]] = {}
    for owner in context.nodes(ast.ClassDef):
        methods.update(dict.fromkeys(owner.body, _attribute_clients(owner, context)))
    return methods


def _attribute_clients(owner: ast.ClassDef, context: PythonFileContext) -> frozenset[str]:
    declared: dict[str, bool] = {}
    assigned: dict[str, bool] = {}
    for member in owner.body:
        if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name):
            declared[f"self.{member.target.id}"] = _is_client_type(member.annotation, context.imports)
        if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        parameters = _client_parameters(member, context.imports)
        for target in _self_stores(member):
            name = f"self.{target.attr}"
            match context.parents.get(target):
                case ast.AnnAssign(annotation=annotation):
                    declared[name] = _is_client_type(annotation, context.imports)
                case ast.Assign(value=ast.Constant(value=None)):
                    pass
                case ast.Assign(value=value):
                    assigned[name] = _is_client_value(value, context.imports, parameters) and assigned.get(name, True)
                case _:
                    assigned[name] = False
    return frozenset(name for name, holds_client in (assigned | declared).items() if holds_client)


def _self_stores(method: ast.AST) -> Iterator[ast.Attribute]:
    for node in walk_ast(method):
        match node:
            case ast.Attribute(value=ast.Name(id="self"), ctx=ast.Store()):
                yield node
            case _:
                pass


def _client_parameters(method: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> frozenset[str]:
    arguments = method.args
    rebound = {node.id for node in walk_ast(method) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    return frozenset(
        argument.arg
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        if argument.arg not in rebound and _is_client_type(argument.annotation, imports)
    )


def _is_client_type(node: ast.expr | None, imports: ImportIndex) -> bool:
    match node:
        case ast.BinOp(left=left, op=ast.BitOr(), right=ast.Constant(value=None)):
            return _is_client_type(left, imports)
        case ast.Name() | ast.Attribute():
            return _http_kind(node, imports) == "client"
        case _:
            return False


def _is_client_value(node: ast.expr, imports: ImportIndex, parameters: frozenset[str]) -> bool:
    match node:
        case ast.BoolOp(op=ast.Or(), values=values):
            return all(_is_client_value(value, imports, parameters) for value in values)
        case ast.Name(id=name):
            return name in parameters
        case ast.Call():
            return _http_kind(node, imports) == "client"
        case _:
            return False


def _http_kind(node: ast.expr | None, imports: ImportIndex) -> _HttpKind | None:
    if node is None:
        return None
    inner = node.value if isinstance(node, ast.Await) else node
    is_call = isinstance(inner, ast.Call)
    target = inner.func if isinstance(inner, ast.Call) else inner
    if not isinstance(target, (ast.Name, ast.Attribute)):
        return None
    if (qualified := imports.resolved_qualified_name(target)) is None:
        return None
    module, _, symbol = qualified.rpartition(".")
    if module.split(".", maxsplit=1)[0] not in _HTTP_LIBRARIES:
        return None
    if symbol.endswith("Response") or (is_call and symbol in _HTTP_VERBS):
        return "response"
    return "client" if symbol.endswith(_CLIENT_SUFFIXES) else None


def _is_http_call(value: ast.expr, clients: AbstractSet[str]) -> bool:
    inner = value.value if isinstance(value, ast.Await) else value
    if not (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr in _HTTP_VERBS):
        return False
    receiver = inner.func.value
    match receiver:
        case ast.Name(id=name) if name in clients:
            return True
        case ast.Attribute(value=ast.Name(id="self"), attr=name) if f"self.{name}" in clients:
            return True
        case _:
            pass
    return _client_like(receiver) and _url_like(inner)


def _client_like(receiver: ast.expr) -> bool:
    match receiver:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            lowered = name.lower()
            return "client" in lowered or "session" in lowered or lowered in {"httpx", "requests", "http"}
        case _:
            return False


def _url_like(call: ast.Call) -> bool:
    argument = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg in {"url", "uri"}), None)
    match argument:
        case ast.Constant(value=str() as text):
            return text.startswith(_URL_PREFIXES)
        case ast.JoinedStr(values=[ast.Constant(value=str() as text), *_]):
            return text.startswith(_URL_PREFIXES)
        case ast.JoinedStr(values=[ast.FormattedValue(value=value), *_]):
            return _urlish_name(value)
        case ast.BinOp(left=ast.Constant(value=str() as text)):
            return text.startswith(_URL_PREFIXES)
        case ast.BinOp(left=left):
            return _urlish_name(left)
        case ast.expr():
            return _urlish_name(argument)
        case _:
            return False


def _urlish_name(node: ast.expr) -> bool:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return any(part in name.lower() for part in ("url", "uri", "endpoint"))
        case _:
            return False


def _renders(node: ast.expr, tainted: set[str], error: str | None, bodies: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=local):
            return local in tainted
        case ast.Attribute(value=owner, attr=attribute):
            return _renders_attribute(owner, attribute, error, bodies)
        case ast.Call(func=ast.Name(id="str" | "repr"), args=[argument]):
            return _renders(argument, tainted, error, bodies)
        case ast.Call(func=ast.Attribute(attr="format"), args=arguments, keywords=keywords):
            return any(_renders(item, tainted, error, bodies) for item in (*arguments, *(k.value for k in keywords)))
        case ast.Call(func=ast.Attribute(value=owner, attr=method)) if method in _BODY_METHODS:
            return _rooted_in(owner, error, bodies)
        case ast.Await(value=value) | ast.NamedExpr(value=value) | ast.Subscript(value=value):
            return _renders(value, tainted, error, bodies)
        case ast.IfExp(body=body, orelse=orelse):
            return _renders(body, tainted, error, bodies) or _renders(orelse, tainted, error, bodies)
        case ast.JoinedStr(values=values):
            return any(
                isinstance(value, ast.FormattedValue) and _renders(value.value, tainted, error, bodies)
                for value in values
            )
        case ast.BinOp(left=left, op=ast.Mod() | ast.Add(), right=right):
            return _renders(left, tainted, error, bodies) or _renders(right, tainted, error, bodies)
        case ast.Tuple(elts=elements) | ast.List(elts=elements):
            return any(_renders(item, tainted, error, bodies) for item in elements)
        case ast.Dict(values=values):
            return any(_renders(item, tainted, error, bodies) for item in values)
        case _:
            return False


def _chain_root(node: ast.expr) -> str | None:
    current = node
    while True:
        match current:
            case ast.Attribute(value=inner) | ast.Subscript(value=inner) | ast.Await(value=inner):
                current = inner
            case ast.Call(func=inner):
                current = inner
            case ast.Name(id=name):
                return name
            case _:
                return None


def _rooted_in(owner: ast.expr, error: str | None, bodies: frozenset[str]) -> bool:
    root = _chain_root(owner)
    return root is not None and (root == error or root in bodies)


def _renders_attribute(owner: ast.expr, attribute: str, error: str | None, bodies: frozenset[str]) -> bool:
    if (root := _chain_root(owner)) is None:
        return False
    return (root == error and attribute in _ERROR_ATTRIBUTES) or (root in bodies and attribute in _BODY_ATTRIBUTES)
