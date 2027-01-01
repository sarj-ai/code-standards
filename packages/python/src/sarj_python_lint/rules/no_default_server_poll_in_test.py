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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SERVERS: Final = frozenset(
    {
        "http.server.HTTPServer",
        "http.server.ThreadingHTTPServer",
        "socketserver.TCPServer",
        "socketserver.ThreadingTCPServer",
        "socketserver.ThreadingUDPServer",
        "socketserver.ThreadingUnixDatagramServer",
        "socketserver.ThreadingUnixStreamServer",
        "socketserver.UDPServer",
        "socketserver.UnixDatagramServer",
        "socketserver.UnixStreamServer",
        "wsgiref.simple_server.WSGIServer",
    }
)
_THREADING_MIXIN: Final = "socketserver.ThreadingMixIn"
_POLLING_HOOKS: Final = frozenset({"serve_forever", "service_actions", "shutdown"})
_MESSAGE: Final = (
    "This server looks for a shutdown only every 0.5 s, so `shutdown()` keeps the test waiting for up to that long. "
    'Pass `kwargs={"poll_interval": 0.01}` to the thread.'
)
_PATH: Final = "tests/test_client.py"
_TEST: Final = """\
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest


@pytest.fixture
def server_url():
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        Thread({arguments}).start()
        yield f"http://127.0.0.1:{{server.server_port}}"
        server.shutdown()
"""


@final
class NoDefaultServerPollInTest(Rule):
    id = "no-default-server-poll-in-test"
    code = "SARJ856"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Set a short poll_interval on a server thread that a test shuts down.",
        rationale=(
            "`serve_forever()` in the standard library checks for a shutdown once per `poll_interval`, 0.5 seconds by "
            "default, and `shutdown()` blocks until it does. Every test that starts and stops such a server therefore "
            "waits for up to half a second with nothing to do, and a parametrized test or a fixture repeats the wait "
            "for each case."
        ),
        remediation='Start the thread with `Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})`.',
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `threading.Thread(target=server.serve_forever)` without `args` or `kwargs`, if `server` is "
                "assigned once, by `=` or `with`, and its `shutdown` is used in the same file. Only tests, "
                "conftest.py and test support code are checked."
            ),
            (
                "The server must be created by a server class of `http.server`, `socketserver` or `wsgiref`, or by a "
                "subclass of one in the same file. Subclasses that fork, use another base class or define "
                "`serve_forever`, `service_actions` or `shutdown` are silent."
            ),
            (
                "A server kept in an attribute, returned by a helper or passed as a parameter is silent. So are "
                "executors, a lambda as the target, and an interval that is set but long."
            ),
        ),
        examples={
            "default-interval": RuleExample(
                title="Each test waits for the default interval",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _TEST.format(arguments="target=server.serve_forever")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "short-interval": RuleExample(
                title="The server notices the shutdown at once",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _TEST.format(arguments='target=server.serve_forever, kwargs={"poll_interval": 0.01}')},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            "serve_forever" not in context.symbol_source
            or not (is_test_path(path) or is_test_support_path(path))
            or context.generated
            or context.tree is None
        ):
            return []
        servers = _Servers(context)
        return [
            Diagnostic(path, call.lineno, call.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for call in context.nodes(ast.Call)
            if servers.waits_for_default_poll(call)
        ]


@final
class _Servers:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._names = RuntimeNames(context)

    def waits_for_default_poll(self, call: ast.Call) -> bool:
        if call.args or any(keyword.arg in {None, "args", "kwargs"} for keyword in call.keywords):
            return False
        for keyword in call.keywords:
            match keyword:
                case ast.keyword(arg="target", value=ast.Attribute(value=ast.Name() as server, attr="serve_forever")):
                    return (
                        self._names.qualified(call.func) == "threading.Thread"
                        and self._is_polling_server(server)
                        and self._is_shut_down(server)
                    )
                case _:
                    pass
        return False

    def _is_polling_server(self, server: ast.Name) -> bool:
        match self._names.declarations(server):
            case (ast.Name() as target,):
                match self._context.parents.get(target):
                    case (
                        ast.withitem(context_expr=ast.Call(func=factory))
                        | ast.Assign(targets=[ast.Name()], value=ast.Call(func=factory))
                    ):
                        return self._is_server_class(factory, frozenset())
                    case _:
                        return False
            case _:
                return False

    def _is_server_class(self, expression: ast.expr, seen: frozenset[ast.AST]) -> bool:
        if self._names.qualified(expression) in _SERVERS:
            return True
        if not isinstance(expression, ast.Name):
            return False
        match self._names.declarations(expression):
            case (ast.ClassDef() as definition,) if definition not in seen and not _changes_polling(definition):
                bases = [base for base in definition.bases if self._names.qualified(base) != _THREADING_MIXIN]
                return bool(bases) and all(self._is_server_class(base, seen | {definition}) for base in bases)
            case _:
                return False

    def _is_shut_down(self, server: ast.Name) -> bool:
        declarations = self._names.declarations(server)
        return any(
            node.attr == "shutdown"
            and isinstance(node.value, ast.Name)
            and node.value.id == server.id
            and self._names.declarations(node.value) == declarations
            for node in self._context.nodes(ast.Attribute)
        )


def _changes_polling(definition: ast.ClassDef) -> bool:
    return any(
        (isinstance(node, ast.FunctionDef) and node.name in _POLLING_HOOKS)
        or (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id in _POLLING_HOOKS)
        for statement in definition.body
        for node in walk(statement)
    )
