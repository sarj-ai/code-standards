from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_literal_argument_domain import PreferLiteralArgumentDomain


_RULE = "prefer-literal-argument-domain"
_SEND = "def _send(route_id: str, source: str) -> None:\n    emit(route_id, source)\n\n\n"


def _diagnostics(tmp_path: Path, source: str, name: str) -> list[Diagnostic]:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return analyze([_RULE], [path])


def _check(tmp_path: Path, source: str, name: str = "app/handoff.py") -> list[str]:
    return [finding.message for finding in _diagnostics(tmp_path, source, name)]


def test_documented_examples() -> None:
    verify_native_rule(PreferLiteralArgumentDomain, analyze)


@pytest.mark.parametrize(
    "calls",
    [
        "    _send(r, 'keypad')\n    _send(r, source='model')\n",
        "    _send(r, 'keypad' if keyed else 'model')\n",
        "    if r:\n        selected = 'keypad' if keyed else 'model'\n        _send(r, source=selected)\n",
        "    selected: str = 'keypad' if keyed else 'model'\n    return _send(r, selected)\n",
        "    _send(r, 'keypad')\n    _send(r, 'model')\n    _send(r, None)\n",
    ],
)
def test_reports_parameter_fed_only_fixed_values(tmp_path: Path, calls: str) -> None:
    [message] = _check(tmp_path, f"{_SEND}def route(r: str, keyed: bool) -> None:\n{calls}")
    assert '`source` to `_send` as one of 2 fixed values ("keypad", "model")' in message


@pytest.mark.parametrize(
    "calls",
    [
        "    _send(r, source)\n",
        "    _send(r, 'keypad')\n    _send(r, source)\n",
        "    _send(r, 'keypad')\n    _send(r, 'keypad')\n",
        "    _send(r, 'Caller left muted')\n    _send(r, 'Caller hung up')\n",
        "    _send(r, 'keypad')\n    _send(r, *rest)\n",
        "    _send(r, 'keypad')\n    _send(r, 'model')\n    handlers.append(_send)\n",
    ],
)
def test_ignores_open_or_unproven_arguments(tmp_path: Path, calls: str) -> None:
    source = f"{_SEND}def route(r: str, source: str, rest: list[str], handlers: list[object]) -> None:\n{calls}"
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize(
    "body",
    [
        "    selected = 'keypad' if keyed else 'model'\n    selected = open_source\n    _send(r, selected)\n",
        "    if r:\n        selected = 'keypad' if keyed else 'model'\n    else:\n        _send(r, selected)\n",
        "    selected = 'keypad' if keyed else 'model'\n    if r:\n        _send(r, selected)\n",
        "    _send(r, selected)\n    selected = 'keypad' if keyed else 'model'\n",
        "    selected = 'keypad' if keyed else 'model'\n    def later():\n        _send(r, selected)\n",
        (
            "    selected = 'keypad' if keyed else 'model'\n"
            "    def update():\n        nonlocal selected\n        selected = open_source\n"
            "    update()\n    _send(r, selected)\n"
        ),
        (
            "    selected = 'keypad' if keyed else 'model'\n"
            "    match r:\n        case selected: pass\n"
            "    _send(r, selected)\n"
        ),
        "    selected = alias = 'keypad' if keyed else 'model'\n    _send(r, selected)\n",
        "    selected = 'keypad' if keyed else open_source\n    _send(r, selected)\n",
        "    selected = 'keypad' if keyed else None\n    _send(r, selected)\n",
    ],
)
def test_ignores_unproven_local_conditionals(tmp_path: Path, body: str) -> None:
    source = f"{_SEND}def route(r: str, keyed: bool, open_source: str) -> None:\n{body}"
    assert _check(tmp_path, source) == []


def test_follows_forwarded_private_parameters_and_literal_callers(tmp_path: Path) -> None:
    source = (
        "from typing import Literal\n\n"
        "type Source = Literal['keypad', 'model']\n\n\n"
        f"{_SEND}"
        "def _wrap(route_id: str, source: str) -> None:\n    _send(route_id, source)\n\n\n"
        "def route(r: str, typed: Source) -> None:\n    _wrap(r, 'keypad')\n    _send(r, typed)\n"
    )
    [message] = _check(tmp_path, source)
    assert '`source` to `_send` as one of 2 fixed values ("keypad", "model")' in message


def test_warns_for_closed_http_methods_through_a_private_forwarder(tmp_path: Path) -> None:
    source = """\
class Client:
    def get(self):
        self._request("GET", "/resource")

    def post(self):
        self._request(method="POST", path="/resource")

    def _request(self, method: str, path: str):
        self._send(http_method=method, path=path)

    def _send(self, *, http_method: str, path: str):
        self._http.request(http_method, path)
"""
    request, send = _diagnostics(tmp_path, source, "app/client.py")
    assert request.severity is send.severity is Severity.WARNING
    assert '`method` to `_request` as one of 2 fixed values ("GET", "POST")' in request.message
    assert '`http_method` to `_send` as one of 2 fixed values ("GET", "POST")' in send.message


@pytest.mark.parametrize(
    "calls",
    [
        '_request("GET")\n_request("GET")\n',
        '_request("GET")\n_request("POST")\n_request(method)\n',
        '_request("GET")\n_request("POST")\n_request(None)\n',
        '_request("GET")\n_request("POST")\n_request("PROPFIND")\n',
        '_request("fetch")\n_request("mutate")\n',
    ],
)
def test_requires_every_http_method_to_be_known_and_standard(tmp_path: Path, calls: str) -> None:
    source = (
        "def _request(method: str | None) -> None:\n    _send(method)\n\n\n"
        "def _send(action: str | None) -> None:\n    emit(action)\n\n\n"
        f"method = load_method()\n{calls}"
    )
    assert _check(tmp_path, source) == []


def test_skips_http_method_on_an_escaped_or_public_helper(tmp_path: Path) -> None:
    source = """\
class Client:
    def _send(self, method: str):
        self._http.request(method)

    def request(self, method: str):
        self._http.request(method)

    def demo(self):
        self.request("GET")
        self.request("POST")
        self._send("GET")
        self._send("POST")
        return retrying.wraps(self._send)
"""
    assert _check(tmp_path, source) == []


def test_skips_http_method_after_forwarded_parameter_is_rebound(tmp_path: Path) -> None:
    source = """\
def _request(method: str) -> None:
    method = load_method()
    _send(method)


def _send(method: str) -> None:
    emit(method)


_request("GET")
_request("POST")
"""
    [message] = _check(tmp_path, source)
    assert '`method` to `_request` as one of 2 fixed values ("GET", "POST")' in message


def test_reads_keys_of_literal_keyed_self_collections(tmp_path: Path) -> None:
    source = (
        "from collections import Counter\nfrom typing import Literal\n\n"
        "type Reason = Literal['overloaded', 'late']\n\n\n"
        "class Shadow:\n"
        "    def __init__(self) -> None:\n        self._skips: Counter[Reason] = Counter()\n\n"
        "    def flush(self) -> None:\n"
        "        for reason in self._skips:\n            self._skip(reason)\n\n"
        "    def _skip(self, reason: str) -> None:\n        print(reason)\n"
    )
    [message] = _check(tmp_path, source)
    assert '("late", "overloaded")' in message


@pytest.mark.parametrize(
    "body",
    [
        "    for room, source in [(a, 'keypad'), (b, 'model')]:\n        _send(room, source)\n",
        "    for source in ('keypad', 'model'):\n        _send(r, source)\n",
        (
            "    sides: list[tuple[str, str]] = []\n"
            "    if keyed:\n        sides = [(a, 'keypad')]\n    else:\n        sides = [(b, 'model')]\n"
            "    sides.append((a, 'retry'))\n"
            "    for room, source in sides:\n        _send(room, source)\n"
        ),
    ],
)
def test_reads_elements_of_literal_loop_rows(tmp_path: Path, body: str) -> None:
    [message] = _check(tmp_path, f"{_SEND}def route(r: str, a: str, b: str, keyed: bool) -> None:\n{body}")
    assert "`source` to `_send` as one of" in message


@pytest.mark.parametrize(
    "body",
    [
        "    for room, source in [(a, 'keypad'), (b, a)]:\n        _send(room, source)\n",
        "    for room, source in rows:\n        _send(room, source)\n",
        "    sides = [(a, 'keypad'), (b, 'model')]\n    extend(sides)\n    for room, source in sides:\n        _send(room, source)\n",
        "    sides = [(a, 'keypad'), (b, 'model')]\n    sides.append(rows[0])\n    for room, source in sides:\n        _send(room, source)\n",
        "    for source in ('keypad', 'model'):\n        source = source.upper()\n        _send(r, source)\n",
    ],
)
def test_ignores_loop_rows_with_open_values(tmp_path: Path, body: str) -> None:
    source = f"{_SEND}def route(r: str, a: str, b: str, rows: list[tuple[str, str]]) -> None:\n{body}"
    assert _check(tmp_path, source) == []


def test_uses_string_default_for_omitted_arguments(tmp_path: Path) -> None:
    source = (
        "def _send(source: str = 'model') -> None:\n    emit(source)\n\n\n"
        "def route() -> None:\n    _send()\n    _send('keypad')\n"
    )
    assert len(_check(tmp_path, source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "def send(source: str) -> None:\n    emit(source)\n\n\ndef a() -> None:\n    send('x')\n    send('y')\n",
        "def _send(message: str) -> None:\n    emit(message)\n\n\ndef a() -> None:\n    _send('x')\n    _send('y')\n",
        (
            "from typing import Literal\n\n\ndef _send(source: Literal['x', 'y']) -> None:\n    emit(source)\n\n\n"
            "def a() -> None:\n    _send('x')\n    _send('y')\n"
        ),
        "def _send(source: str) -> None:\n    emit(source)\n\n\ndef a() -> None:\n    _send(_send.__name__)\n",
    ],
)
def test_ignores_public_open_named_and_typed_parameters(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, source) == []


def test_ignores_tests(tmp_path: Path) -> None:
    source = f"{_SEND}def test_route() -> None:\n    _send('r', 'keypad')\n    _send('r', 'model')\n"
    assert _check(tmp_path, source, "tests/test_handoff.py") == []


def test_respects_suppression(tmp_path: Path) -> None:
    source = (
        "def _send(source: str) -> None:  # sarj-noqa: SARJ627 -- vendor label set\n    emit(source)\n\n\n"
        "def route() -> None:\n    _send('keypad')\n    _send('model')\n"
    )
    assert _check(tmp_path, source) == []
