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
from sarj_python_lint.rules._ast_names import enclosing_scope, is_none, unqualified_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_RECEIVES: Final = frozenset({"receive", "receive_str", "receive_bytes", "receive_json"})
_TIME_LIMITS: Final = frozenset({"timeout", "timeout_at", "fail_after", "fail_at", "move_on_after", "move_on_at"})
_SERVER_SOCKETS: Final = frozenset({"WebSocket", "WebSocketResponse"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_HANDS_OVER: Final = (
    ast.Call,
    ast.keyword,
    ast.Return,
    ast.Yield,
    ast.Assign,
    ast.AnnAssign,
    ast.Tuple,
    ast.List,
    ast.Set,
    ast.Dict,
)
_MESSAGE: Final = (
    "This WebSocket never notices that its peer is gone: without traffic the read waits forever, so no error is raised "
    "and nothing reconnects. Pass `heartbeat=<seconds>` to `ws_connect`."
)
_PATH: Final = "app/prices.py"
_BODY: Final = """\
import aiohttp


async def follow_prices(session: aiohttp.ClientSession, url: str, publish) -> None:
    async with session.ws_connect(url{option}) as ws:
        async for message in ws:
            publish(message.data)
"""


@final
class RequireWebsocketHeartbeat(Rule):
    id = "require-websocket-heartbeat"
    code = "SARJ898"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="An aiohttp WebSocket client without a heartbeat never notices that its peer is gone.",
        rationale=(
            "A peer can vanish without closing the connection, for example when its machine dies or a network device "
            "drops the connection. aiohttp sends no pings by default, so a read then waits with no error, and "
            "code that reconnects after an error never runs. Sending data does not help soon: it can take the system "
            "many minutes to give up on unacknowledged data."
        ),
        remediation=(
            "Pass `heartbeat=<seconds>`. aiohttp then pings after that time without data and waits half of it for the "
            "answer. Without an answer a waiting read returns an `ERROR` message; if nothing was reading, the loop just "
            "ends with `close_code` 1006. Treat both as a lost connection. Any standard WebSocket server answers pings by itself."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `ws_connect` on a receiver whose name ends in `session`, in a file that imports aiohttp and "
                "also reads that connection without a time limit. When the connection leaves the function that made it, an "
                "unlimited read elsewhere in the file counts when its socket is named like one (`ws`, `websocket`)."
            ),
            (
                "Silent for any given `heartbeat` except `None`, for `autoping=False`, where the caller handles pings "
                "itself, for a receive timeout, for a `timeout` that is not built in the call, and for unpacked options."
            ),
            (
                "A read started as its own task is not followed, and a time limit that a caller puts around the whole function is not seen. A heartbeat made of application messages is not recognized. Connections read in another file, other "
                "WebSocket libraries, servers, tests and generated files are not checked."
            ),
        ),
        examples={
            "silent-peer": RuleExample(
                title="The loop waits forever after the peer vanished",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(option="")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "pinged-peer": RuleExample(
                title="A missing answer ends the connection after about 30 seconds",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(option=", heartbeat=20")},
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
            or not _imports_aiohttp(context)
        ):
            return []
        return [
            Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for call in context.nodes(ast.Call)
            if _connects_without_heartbeat(call)
            and not _has_time_limit(call, context, whole_connection=True)
            and _is_read_without_limit(call, context)
        ]


def _imports_aiohttp(context: PythonFileContext) -> bool:
    return any(
        name.name.partition(".")[0] == "aiohttp" for node in context.nodes(ast.Import) for name in node.names
    ) or any(
        node.level == 0 and node.module is not None and node.module.partition(".")[0] == "aiohttp"
        for node in context.nodes(ast.ImportFrom)
    )


def _connects_without_heartbeat(call: ast.Call) -> bool:
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "ws_connect":
        return False
    session = call.func.value.func if isinstance(call.func.value, ast.Call) else call.func.value
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    return (
        unqualified_name(session).lower().endswith("session")
        and None not in options
        and "receive_timeout" not in options
        and is_none(options.get("heartbeat", ast.Constant(None)))
        and _answers_pings(options.get("autoping"))
        and not _may_limit_reads(options.get("timeout"))
    )


def _answers_pings(autoping: ast.expr | None) -> bool:
    return autoping is None or (isinstance(autoping, ast.Constant) and autoping.value is True)


def _may_limit_reads(timeout: ast.expr | None) -> bool:
    match timeout:
        case None | ast.Constant():
            return False
        case ast.Call(func=func, args=[], keywords=keywords) if unqualified_name(func) == "ClientWSTimeout":
            return any(keyword.arg != "ws_close" and not is_none(keyword.value) for keyword in keywords)
        case _:
            return True


def _is_read_without_limit(connection: ast.Call, context: PythonFileContext) -> bool:
    holder = enclosing_scope(context.parents, connection, (ast.withitem, ast.stmt))
    match holder:
        case ast.withitem(optional_vars=None) | ast.Expr():
            return False
        case (
            ast.withitem(optional_vars=ast.Name(id=name))
            | ast.Assign(targets=[ast.Name(id=name)])
            | ast.AnnAssign(target=ast.Name(id=name))
        ):
            lifetime = (ast.AsyncWith, ast.With) if isinstance(holder, ast.withitem) else _FUNCTIONS
            scope = enclosing_scope(context.parents, holder, lifetime) or context.tree
            uses = [
                use
                for use in context.nodes(ast.Name)
                if use.id == name and isinstance(use.ctx, ast.Load) and _is_inside(use, scope, context)
            ]
            return any(_reads_forever(use, context) for use in uses) or (
                any(_is_handed_over(use, context) for use in uses) and _any_received_socket_waits(context)
            )
        case ast.Assign(targets=[ast.Attribute(attr=attribute)]) | ast.AnnAssign(target=ast.Attribute(attr=attribute)):
            return any(use.attr == attribute and _reads_forever(use, context) for use in context.nodes(ast.Attribute))
        case _:
            return _any_received_socket_waits(context)


def _is_inside(node: ast.AST, scope: ast.AST | None, context: PythonFileContext) -> bool:
    parent = context.parents.get(node)
    while parent is not None and parent is not scope:
        parent = context.parents.get(parent)
    return parent is scope


def _is_handed_over(use: ast.Name, context: PythonFileContext) -> bool:
    return isinstance(context.parents.get(use), _HANDS_OVER)


def _reads_forever(socket: ast.expr, context: PythonFileContext) -> bool:
    parent = context.parents.get(socket)
    match parent:
        case ast.AsyncFor(iter=iterated) if iterated is socket:
            return not _has_time_limit(parent, context)
        case ast.Attribute(attr=method) if method in _RECEIVES:
            read = context.parents.get(parent)
            return (
                isinstance(read, ast.Call)
                and not read.args
                and not read.keywords
                and isinstance(context.parents.get(read), ast.Await)
                and not _has_time_limit(read, context)
            )
        case _:
            return False


def _any_received_socket_waits(context: PythonFileContext) -> bool:
    return any(
        _is_socket(socket) and _reads_forever(socket, context) and not _is_another_connection(socket, context)
        for socket in [*context.nodes(ast.Name), *context.nodes(ast.Attribute)]
    )


def _is_another_connection(socket: ast.expr, context: PythonFileContext) -> bool:
    if not isinstance(socket, ast.Name):
        return False
    function = enclosing_scope(context.parents, socket, _FUNCTIONS)
    return any(
        name.id == socket.id
        and isinstance(name.ctx, ast.Store)
        and enclosing_scope(context.parents, name, _FUNCTIONS) is function
        for name in context.nodes(ast.Name)
    ) or any(
        parameter.arg == socket.id
        and parameter.annotation is not None
        and unqualified_name(parameter.annotation) in _SERVER_SOCKETS
        and enclosing_scope(context.parents, parameter, _FUNCTIONS) is function
        for parameter in context.nodes(ast.arg)
    )


def _is_socket(node: ast.expr) -> bool:
    return any(word == "ws" or word.endswith("socket") for word in unqualified_name(node).lower().split("_"))


def _has_time_limit(node: ast.AST, context: PythonFileContext, *, whole_connection: bool = False) -> bool:
    parent = context.parents.get(node)
    while parent is not None and not isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        if isinstance(parent, ast.With | ast.AsyncWith) and _limits_time(parent):
            return not whole_connection or _is_with_item(node, context)
        parent = context.parents.get(parent)
    return False


def _limits_time(block: ast.With | ast.AsyncWith) -> bool:
    return any(
        isinstance(item.context_expr, ast.Call) and unqualified_name(item.context_expr.func) in _TIME_LIMITS
        for item in block.items
    )


def _is_with_item(node: ast.AST, context: PythonFileContext) -> bool:
    return isinstance(context.parents.get(node), ast.withitem)
