from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity


_RULE = "prefer-literal-argument-domain"
_SEND = "def _send(route_id: str, source: str) -> None:\n    emit(route_id, source)\n\n\n"


def _diagnostics(tmp_path: Path, source: str, name: str) -> list[Diagnostic]:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return analyze([_RULE], [path])


def _check(tmp_path: Path, source: str, name: str = "app/handoff.py") -> list[str]:
    return [finding.message for finding in _diagnostics(tmp_path, source, name)]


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


def test_warns_for_dotted_event_kinds_on_the_same_receiver(tmp_path: Path) -> None:
    source = """\
from typing import final

__all__ = ["Channel", "_emit_all"]

@final
class Channel:
    async def _emit(self, kind: str):
        await publish({"type": kind})

    async def connect(self):
        await self._emit("channel.opened")

    async def disconnect(self):
        await self._emit(kind="channel.closed")

def _emit_all(event):
    publish(event)
"""
    [finding] = _diagnostics(tmp_path, source, "app/channel.py")
    assert finding.severity is Severity.WARNING
    assert '`kind` to `_emit` as one of 2 fixed values ("channel.closed", "channel.opened")' in finding.message


@pytest.mark.parametrize(
    "dispatch",
    [
        'methodcaller("_emit", name)(channel)',
        "match channel:\n        case Channel(_emit=send):\n            return send(name)",
    ],
)
def test_skips_kind_methods_used_by_name(tmp_path: Path, dispatch: str) -> None:
    source = f"""\
from operator import methodcaller

class Channel:
    def _emit(self, kind: str):
        publish(kind)

    def cycle(self):
        self._emit("channel.opened")
        self._emit("channel.closed")

def notify(channel, name):
    {dispatch}
"""
    assert _check(tmp_path, source) == []


def test_warns_only_on_direct_calls_with_hyphenated_kinds(tmp_path: Path) -> None:
    source = """\
def _key(kind: str, scope: str):
    return build_key(kind, scope)

async def _store(kind: str, scope: str):
    await save(_key(kind, scope))

def _load(*, kind: str, scope: str):
    return read(_key(kind, scope))

async def remember(scope: str):
    await _store("worker-slot", scope)
    await _store("worker-lease", scope)
    _load(kind="worker-slot", scope=scope)
    _load(kind="worker-lease", scope=scope)
"""
    store, load = _diagnostics(tmp_path, source, "app/cache.py")
    assert store.severity is load.severity is Severity.WARNING
    assert '`kind` to `_store` as one of 2 fixed values ("worker-lease", "worker-slot")' in store.message
    assert '`kind` to `_load` as one of 2 fixed values ("worker-lease", "worker-slot")' in load.message


@pytest.mark.parametrize(
    ("parameter", "first", "second"),
    [
        ("kind", "input.csv", "output.csv"),
        ("kind", "https://app.one", "https://app.two"),
        ("kind", "channel.opened", "opened"),
        ("kind", "worker-slot", "worker"),
        ("kind", "worker-slot", "worker--lease"),
        ("kind", "channel.opened", "channel.Closed"),
        ("kind", "channel.opened", "channel.opened"),
    ],
)
def test_skips_open_or_inconsistent_segmented_values(tmp_path: Path, parameter: str, first: str, second: str) -> None:
    source = f"def _emit({parameter}: str):\n    emit({parameter})\n\n_emit({first!r})\n_emit({second!r})\n"
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize(
    "extra",
    [
        "_emit(None)",
        "_emit(kind)",
        "_emit(*data)",
        "_emit('channel.opened' if ready else 'channel.closed')",
        "callback = _emit",
        "__all__ = ['_emit']",
        "register('app.channel._emit')",
        "register('app.channel: _emit')",
        "register('app.channel:_emit [events]')",
        "import pkgutil\ndef extension(name):\n    return pkgutil.resolve_name('app.handoff:_emit')(name)",
        "def extension(name):\n    from app.handoff import _emit as dispatch\n    return dispatch(name)",
        "def unrelated(_emit):\n    _emit('channel.closed')",
    ],
)
def test_requires_direct_unambiguous_literal_kind_calls(tmp_path: Path, extra: str) -> None:
    source = f"def _emit(kind: str):\n    emit(kind)\n\n_emit('channel.opened')\n_emit('channel.closed')\n{extra}\n"
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize(
    "helper",
    [
        "def _emit(kind: str):\n    kind = read()\n    emit(kind)",
        "def _emit(kind: str | None):\n    emit(kind)",
        "def _emit(kind: str = 'other'):\n    emit(kind)",
    ],
)
def test_skips_ambiguous_kind_parameters(tmp_path: Path, helper: str) -> None:
    source = f"{helper}\n\n_emit(kind='channel.opened')\n_emit(kind='channel.closed')\n"
    assert _check(tmp_path, source) == []


def test_skips_positional_kind_shadowed_by_keyword_metadata(tmp_path: Path) -> None:
    source = """\
def _emit(kind: str, /, **kwargs):
    emit(kind)

_emit(value, kind="channel.opened")
_emit(value, kind="channel.closed")
"""
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize(("owner", "caller"), [("class Channel(Parent):", ""), ("class Channel:", "class Unrelated:")])
def test_skips_inherited_or_unrelated_kind_calls(tmp_path: Path, owner: str, caller: str) -> None:
    source = f"""\
{owner}
    def _emit(self, kind: str):
        emit(kind)

{caller}
    def notify(self):
        self._emit("channel.opened")
        self._emit("channel.closed")
"""
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize(
    ("parameter", "first", "second"),
    [
        ("frame_type", "tool-output", "tool-request"),
        ("scenario", "new-user", "returning"),
        ("source", "channel.opened", "channel.closed"),
        ("setting", "models.speech.speed", "preset.speech"),
        ("code", "invalid_grant", "expired"),
        ("error_code", "max_age", "max_attempts"),
        ("sync_error_code", "max_age", "timed_out"),
        ("err_code", "max_age", "timed_out"),
        ("failure_code", "max_age", "timed_out"),
        ("reason_code", "max_age", "timed_out"),
        ("refusal_code", "max_age", "timed_out"),
        ("rejection_code", "max_age", "timed_out"),
    ],
)
def test_warns_for_closed_codes_and_segmented_words(tmp_path: Path, parameter: str, first: str, second: str) -> None:
    source = f"def _emit({parameter}: str):\n    emit({parameter})\n\n_emit('{first}')\n_emit('{second}')\n"
    [finding] = _diagnostics(tmp_path, source, "app/events.py")
    assert finding.severity == Severity.WARNING
    assert f"`{parameter}` to `_emit` as one of 2 fixed values" in finding.message


@pytest.mark.parametrize(
    ("parameter", "first", "second"),
    [
        ("code", "en", "ar"),
        ("code", "en", "zh_hans"),
        ("code", "sale", "gift"),
        ("code", "not-found", "bad-input"),
        ("language_code", "modern_standard", "gulf_arabic"),
        ("promo_code", "summer_sale", "winter_sale"),
        ("host", "api.internal", "db.internal"),
        ("asset", "input.csv", "output.csv"),
        ("asset", "input.csv", "output-table"),
        ("ticket", "OPS-12", "OPS-13"),
        ("engine", "speech-1", "speech-2"),
        ("setting", "models.speech", "preset"),
        ("model", "primary-voice", "backup-voice"),
        ("block_id", "text-body", "text-code"),
        ("stage", "worker--slot", "worker-lease"),
    ],
)
def test_skips_open_codes_and_identifiers(tmp_path: Path, parameter: str, first: str, second: str) -> None:
    source = f"def _emit({parameter}: str):\n    emit({parameter})\n\n_emit('{first}')\n_emit('{second}')\n"
    assert _check(tmp_path, source) == []


def test_skips_a_code_reassigned_in_the_helper(tmp_path: Path) -> None:
    source = (
        "def _fail(code: str):\n    code = code.upper()\n    emit(code)\n\n_fail('not_found')\n_fail('too_large')\n"
    )
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize("change", ["", "    code = prefix + code\n"])
def test_reports_a_forwarded_code_only_where_it_enters(tmp_path: Path, change: str) -> None:
    source = (
        "def _emit(reason: str):\n    emit(reason)\n\n"
        f"def _fail(code: str):\n{change}    _emit(code)\n\n_fail('not_found')\n_fail('too_large')\n"
    )
    messages = _check(tmp_path, source)
    assert ["`code` to `_fail`" in message for message in messages] == ([] if change else [True])


def test_does_not_forward_locale_codes(tmp_path: Path) -> None:
    source = (
        "def _speak(tongue: str):\n    speak(tongue)\n\n"
        "def _start(code: str):\n    _speak(code)\n\n_start('en')\n_start('ar')\n"
    )
    assert _check(tmp_path, source) == []


def test_unsegmented_kind_still_reports_an_error(tmp_path: Path) -> None:
    source = "def _emit(kind: str):\n    emit(kind)\n\n_emit('opened')\n_emit('closed')\n"
    [finding] = _diagnostics(tmp_path, source, "app/channel.py")
    assert finding.severity is Severity.ERROR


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


def test_warns_for_module_final_strings_forwarded_to_an_async_method(tmp_path: Path) -> None:
    source = """\
from typing import Final as Fixed
import typing as types

KEYPAD: Fixed = "keypad"
MODEL: types.Final[str] = "model"


class Handoff:
    async def route(self, r: str) -> None:
        await self._record(r, KEYPAD)
        await self._record(r, source=MODEL)

    async def _record(self, r: str, source: str) -> None:
        await self._send(r, source)

    async def _send(self, r: str, source: str) -> None:
        emit(r, source)
"""
    record, send = _diagnostics(tmp_path, source, "app/handoff.py")
    assert record.severity is send.severity is Severity.WARNING
    assert '`source` to `_record` as one of 2 fixed values ("keypad", "model")' in record.message
    assert '`source` to `_send` as one of 2 fixed values ("keypad", "model")' in send.message


def test_stops_forwarding_module_final_values_after_rebinding(tmp_path: Path) -> None:
    source = """\
from typing import Final

KEYPAD: Final = "keypad"
MODEL: Final = "model"


class Handoff:
    async def route(self, r: str) -> None:
        await self._record(r, KEYPAD)
        await self._record(r, MODEL)

    async def _record(self, r: str, source: str) -> None:
        source = lookup()
        await self._send(r, source)

    async def _send(self, r: str, source: str) -> None:
        emit(r, source)
"""
    [record] = _diagnostics(tmp_path, source, "app/handoff.py")
    assert '`source` to `_record` as one of 2 fixed values ("keypad", "model")' in record.message


@pytest.mark.parametrize(
    ("declaration", "body"),
    [
        ("KEYPAD = 'keypad'", "    _send(r, KEYPAD)\n"),
        ("from other import KEYPAD", "    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = 'keypad' if toggled() else 'retry'", "    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = lookup()", "    _send(r, KEYPAD)\n"),
        ("if toggled():\n    KEYPAD: Final = 'keypad'", "    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = 'keypad'\nKEYPAD = lookup()", "    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = 'keypad'", "    KEYPAD = lookup()\n    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = 'keypad'", "    global KEYPAD\n    KEYPAD = lookup()\n    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = 'keypad'", "    _send(r, KEYPAD)\n    _send(r, *extra)\n"),
        ("KEYPAD: Final = 'keypad'", "    _send(r, KEYPAD)\n    registry.append(_send)\n"),
        ("KEYPAD: Final = 'keypad'", "    _send(r, KEYPAD)\n    globals()['KEYPAD'] = lookup()\n"),
        ("from other import Final\nKEYPAD: Final = 'keypad'", "    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = 'model'", "    _send(r, KEYPAD)\n"),
        ("KEYPAD: Final = 'press any key'", "    _send(r, KEYPAD)\n"),
    ],
)
def test_ignores_unproven_or_open_module_final_domains(tmp_path: Path, declaration: str, body: str) -> None:
    source = (
        f"from typing import Final\n{declaration}\n{_SEND}def route(r: str) -> None:\n    _send(r, 'model')\n{body}"
    )
    assert _check(tmp_path, source) == []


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


def test_warns_only_at_the_rpc_envelope_with_closed_forwarded_methods(tmp_path: Path) -> None:
    source = """\
class Client:
    async def initialize(self):
        await self._send("initialize")

    async def list_tools(self):
        await self._request("tools/list")
        self._headers("tools/list")

    async def call_tool(self):
        await self._request("tools/call")
        self._headers("tools/call")

    def _headers(self, method: str):
        return {"mcp-method": method}

    async def _request(self, method: str):
        return await self._send(method)

    async def _send(self, method: str):
        await self.transport({"jsonrpc": "2.0", "id": 1, "method": method})
"""
    [finding] = _diagnostics(tmp_path, source, "app/client.py")
    assert finding.severity is Severity.WARNING
    assert '`method` to `_send` as one of 3 fixed values ("initialize", "tools/call", "tools/list")' in finding.message


_RPC_ENVELOPE = '{"jsonrpc": "2.0", "id": 1, "method": method}'


@pytest.mark.parametrize(
    "envelope",
    [
        pytest.param('{"jsonrpc": "1.0", "id": 1, "method": method}', id="version"),
        pytest.param('{"jsonrpc": "2.0", "method": method}', id="notification"),
        pytest.param('{"jsonrpc": "2.0", "id": 1, "method": method, "method": other}', id="duplicate"),
        pytest.param('{"jsonrpc": "2.0", "id": 1, "method": method, **extra}', id="spread"),
        pytest.param('{"jsonrpc": "2.0", "id": 1, "method": method, key: other}', id="dynamic-key"),
        pytest.param('{"jsonrpc": "2.0", "id": 1, "method": method.lower()}', id="transformed"),
    ],
)
def test_does_not_infer_rpc_from_an_unproven_envelope(tmp_path: Path, envelope: str) -> None:
    source = f"def _send(method: str):\n    emit({envelope})\n\n_send('tools/list')\n_send('initialize')\n"
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param("_send(user_method)", id="unknown"),
        pytest.param("_send(*methods)", id="unpacked-call"),
        pytest.param("_send(None)", id="none"),
        pytest.param("_send('https://example.com/api')", id="url"),
        pytest.param("_send('/v1/tools')", id="path"),
        pytest.param("register(_send)", id="escaped"),
    ],
)
def test_requires_every_rpc_argument_to_be_a_known_method(tmp_path: Path, extra: str) -> None:
    source = (
        f"def _send(method: str):\n    emit({_RPC_ENVELOPE})\n\n_send('tools/list')\n_send('initialize')\n{extra}\n"
    )
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize("rebound", ["_request", "_send"])
def test_skips_rebound_rpc_parameters(tmp_path: Path, rebound: str) -> None:
    source = f"""\
def _request(method: str):
    _send(method)

def _send(method: str):
    emit({_RPC_ENVELOPE})

_request("tools/list")
_request("initialize")
"""
    declaration = f"def {rebound}(method: str):\n"
    assert _check(tmp_path, source.replace(declaration, declaration + "    method = lookup()\n")) == []


def test_does_not_use_rpc_calls_from_an_unrelated_receiver(tmp_path: Path) -> None:
    source = f"""\
class Client:
    def _send(self, method: str):
        emit({_RPC_ENVELOPE})

class Other:
    def invoke(self):
        self._send("tools/list")
        self._send("initialize")
"""
    assert _check(tmp_path, source) == []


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


_TOGGLE_CALLS = "def build() -> None:\n    _toggle('dark_mode', 'T-1')\n    _toggle('beta_search', 'T-2')\n"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("    return Toggle(key=f'live_{feature}', env=f'LIVE_{feature.upper()}_ON', ticket=ticket)\n", 0),
        ("    register(feature)\n    return Toggle(key=f'live_{feature}', ticket=ticket)\n", 1),
        ("    return Toggle(key=f'live_{lookup(feature)}', ticket=ticket)\n", 1),
    ],
    ids=("interpolated-only", "also-passed-on", "interpolated-call-argument"),
)
def test_skips_parameters_read_only_as_f_string_fragments(tmp_path: Path, body: str, expected: int) -> None:
    source = f"def _toggle(feature: str, ticket: str) -> Toggle:\n{body}\n\n{_TOGGLE_CALLS}"
    assert len(_check(tmp_path, source)) == expected
