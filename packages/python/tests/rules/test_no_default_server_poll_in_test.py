from pathlib import Path

import pytest

from sarj_python_lint.rules.no_default_server_poll_in_test import NoDefaultServerPollInTest


_IMPORTS = """\
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import socketserver
import threading
from threading import Thread
"""
_START = "Thread(target=server.serve_forever).start()"


def _in_with(server: str, start: str = _START, stop: str = "server.shutdown()") -> str:
    return f"{_IMPORTS}\ndef test_call():\n    with {server} as server:\n        {start}\n        {stop}\n"


def _with_class(definition: str) -> str:
    return _in_with("Recorder()").replace("\ndef test_call", f"\n{definition}\n\ndef test_call")


_WAITS = {
    "http": _in_with("HTTPServer(ADDRESS, BaseHTTPRequestHandler)"),
    "module-attribute": _in_with("socketserver.TCPServer(ADDRESS, Handler)"),
    "daemon": _in_with("HTTPServer(ADDRESS, Handler)", "threading.Thread(target=server.serve_forever, daemon=True)"),
    "assigned": f"""{_IMPORTS}
def test_call():
    server = HTTPServer(ADDRESS, Handler)
    thread = Thread(name="http", target=server.serve_forever)
    thread.start()
    try:
        call(server.server_port)
    finally:
        server.shutdown()
        thread.join()
""",
    "stopped-by-finalizer": _in_with("HTTPServer(ADDRESS, Handler)", stop="request.addfinalizer(server.shutdown)"),
    "stopped-by-closure": _in_with("HTTPServer(ADDRESS, Handler)", stop="stop = lambda: server.shutdown()"),
    "subclass": _with_class("class Recorder(ThreadingHTTPServer):\n    requests = []"),
    "subclass-of-subclass": _with_class("class Base(HTTPServer): ...\nclass Recorder(Base): ..."),
    "threading-mixin": _with_class("class Recorder(socketserver.ThreadingMixIn, HTTPServer): ..."),
}

_SILENT = {
    "short-interval": _in_with(
        "HTTPServer(ADDRESS, Handler)", 'Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}).start()'
    ),
    "positional-interval": _in_with(
        "HTTPServer(ADDRESS, Handler)", "Thread(target=server.serve_forever, args=(0.01,)).start()"
    ),
    "unknown-options": _in_with(
        "HTTPServer(ADDRESS, Handler)", "Thread(target=server.serve_forever, **options).start()"
    ),
    "never-shut-down": _in_with("HTTPServer(ADDRESS, Handler)", stop="call()"),
    "other-server-shut-down": _in_with("HTTPServer(ADDRESS, Handler)", stop="other.shutdown()"),
    "same-name-elsewhere": _in_with("HTTPServer(ADDRESS, Handler)", stop="call()")
    + "\ndef test_other(server):\n    server.shutdown()\n",
    "another-library": _in_with("serve(handler, '127.0.0.1', 0)"),
    "another-thread-class": _in_with("HTTPServer(ADDRESS, Handler)").replace("threading import", "workers import"),
    "reassigned": _in_with("HTTPServer(ADDRESS, Handler)", f"server = wrap(server)\n        {_START}"),
    "unpacked": f"{_IMPORTS}\ndef test_call():\n    server, _ = HTTPServer(A, B), 1\n    {_START}\n    server.shutdown()\n",
    "parameter": f"{_IMPORTS}\ndef stop(server):\n    {_START}\n    server.shutdown()\n",
    "own-loop": _with_class("class Recorder(HTTPServer):\n    def serve_forever(self, poll_interval=0.01): ..."),
    "own-loop-assigned": _with_class("class Recorder(HTTPServer):\n    serve_forever = serve_fast"),
    "own-loop-in-parent": _with_class(
        "class Base(HTTPServer):\n    def serve_forever(self): ...\nclass Recorder(Base): ..."
    ),
    "work-per-poll": _with_class("class Recorder(HTTPServer):\n    def service_actions(self): ..."),
    "forking": _with_class("class Recorder(socketserver.ForkingMixIn, HTTPServer): ..."),
    "unknown-base": _with_class("from fakes import Mixin\nclass Recorder(Mixin, HTTPServer): ..."),
    "no-base": _with_class("class Recorder: ..."),
    "own-base": _with_class("class Recorder(Recorder): ..."),
}


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _WAITS.items()])
def test_reports_a_server_that_waits_for_the_default_interval(source: str) -> None:
    findings = NoDefaultServerPollInTest().check(Path("tests/test_client.py"), source)

    assert [source.splitlines()[finding.line - 1].count("serve_forever") for finding in findings] == [1]


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _SILENT.items()])
def test_accepts_other_servers_and_intervals(source: str) -> None:
    assert NoDefaultServerPollInTest().check(Path("tests/test_client.py"), source) == []


@pytest.mark.parametrize(("path", "count"), [("tests/conftest.py", 1), ("tests/fakes/http.py", 1), ("app/main.py", 0)])
def test_checks_only_test_code(path: str, count: int) -> None:
    assert len(NoDefaultServerPollInTest().check(Path(path), _WAITS["http"])) == count
