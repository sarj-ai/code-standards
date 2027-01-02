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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SERVERS: Final = frozenset({"fastmcp.FastMCP", "fastmcp.server.FastMCP", "fastmcp.server.server.FastMCP"})
_FACTORIES: Final = frozenset(f"{server}.from_fastapi" for server in _SERVERS)
_SERVES_HTTP: Final = frozenset({"http_app", "run_http_async"})
_RUNS: Final = frozenset({"run", "run_async"})
_HTTP_TRANSPORTS: Final = frozenset({"http", "sse", "streamable-http"})
_COMPONENTS: Final = frozenset({"tool", "resource", "prompt", "add_tool", "add_resource", "add_prompt"})
_OPTION: Final = "mask_error_details"
_MESSAGE: Final = (
    "This MCP server sends the text of every unexpected exception to its client, such as a database error with table "
    "names and values. Pass `mask_error_details=True` and raise `ToolError` for text that the client should read."
)
_PATH: Final = "app/orders_mcp.py"
_BODY: Final = """\
from fastmcp import FastMCP


def orders_app(orders):
    mcp = FastMCP("Orders"{option})

    @mcp.tool
    async def list_orders() -> list[str]:
        return await orders.list_numbers()

    return mcp.http_app()
"""


@final
class RequireMaskedMcpErrors(Rule):
    id = "require-masked-mcp-errors"
    code = "SARJ883"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="An MCP server on HTTP must not send the text of unexpected exceptions to clients.",
        rationale=(
            "FastMCP answers a failed tool call with `Error calling tool 'x': ` and the text of the exception, unless "
            "`mask_error_details` is on, and it is off by default. A database or network error then shows table names, "
            "hosts or values to whoever calls the tool. A server made by `from_fastapi` does the same: its client gets "
            "the exception itself, also when the app answers a plain 500 to everyone else."
        ),
        remediation=(
            "Pass `mask_error_details=True`. The full error stays in the server log. `ToolError`, `ResourceError` and "
            "`PromptError` keep their text, so raise one of them for what the client should read. With `from_fastapi`, "
            "masking also hides the answers of the routes, such as the reason for a refused request. To keep those, "
            'add a response hook in `httpx_client_kwargs={"event_hooks": ...}` that raises `ToolError` with the body '
            "of an error response."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `FastMCP(...)` with a tool, resource or prompt registered on it, and `FastMCP.from_fastapi(...)`, "
                "when the same file serves that server over HTTP: `http_app()`, `run_http_async()`, or `run()` and "
                "`run_async()` with a literal HTTP transport."
            ),
            (
                "Silent for stdio servers, for any given `mask_error_details`, for unpacked options, and in a file that "
                "sets `fastmcp.settings.mask_error_details`. The environment variable `FASTMCP_MASK_ERROR_DETAILS` is not "
                "visible in source, so a server that relies on it is reported."
            ),
            (
                "A server that is returned to or filled by another module, mounted in a parent, or assigned more than "
                "once is not followed. Servers built from `from_openapi` or an `OpenAPIProvider` are not checked, because "
                "their errors can be answers of the API. Tests, test support code and generated files are excluded."
            ),
        ),
        examples={
            "exception-text-sent": RuleExample(
                title="A failed query reaches the client as its own error text",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(option="")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "exception-text-masked": RuleExample(
                title="The client only learns which tool failed",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(option=", mask_error_details=True")},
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
            or _masks_every_server(context)
        ):
            return []
        reported = _http_servers_with_exception_text(context)
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for node in sorted(reported, key=lambda node: (node.lineno, node.col_offset))
        ]


def _masks_every_server(context: PythonFileContext) -> bool:
    return any(node.attr == _OPTION and isinstance(node.ctx, ast.Store) for node in context.nodes(ast.Attribute))


def _http_servers_with_exception_text(context: PythonFileContext) -> set[ast.Call]:
    names = RuntimeNames(context)
    served: set[ast.Call] = set()
    runs_own_code: set[ast.Call] = set()
    for method in context.nodes(ast.Attribute):
        serves = _serves_http(method, context.parents.get(method))
        if not serves and method.attr not in _COMPONENTS:
            continue
        server = names.assigned_value(method.value) if isinstance(method.value, ast.Name) else method.value
        if not isinstance(server, ast.Call) or any(keyword.arg in {None, _OPTION} for keyword in server.keywords):
            continue
        constructor = names.qualified(server.func)
        if serves and constructor in _SERVERS | _FACTORIES:
            served.add(server)
        if constructor in _FACTORIES or (constructor in _SERVERS and not serves):
            runs_own_code.add(server)
    return served & runs_own_code


def _serves_http(method: ast.Attribute, parent: ast.AST | None) -> bool:
    if not isinstance(parent, ast.Call) or parent.func is not method:
        return False
    if method.attr in _SERVES_HTTP:
        return True
    transport = next((keyword.value for keyword in parent.keywords if keyword.arg == "transport"), None)
    if transport is None and parent.args:
        transport = parent.args[0]
    return method.attr in _RUNS and isinstance(transport, ast.Constant) and transport.value in _HTTP_TRANSPORTS
