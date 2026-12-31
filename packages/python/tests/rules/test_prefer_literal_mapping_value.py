from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze


_RULE = "prefer-literal-mapping-value"
_HEADER = "from typing import Final\n\nfrom pydantic import BaseModel\n\n"
_MODES = '_MODES: Final[dict[int, str]] = {1: "auto", 2: "udp", 3: "tls"}\n\n\n'
_RECORD = "class Route(BaseModel):\n    address: str\n    mode: str | None = None\n\n\n"


def _check(tmp_path: Path, source: str, name: str = "app/routes.py") -> list[str]:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [finding.message for finding in analyze([_RULE], [path])]


@pytest.mark.parametrize(
    "body",
    [
        f"{_RECORD}def route(code: int) -> Route:\n    return Route(address='a', mode=_MODES.get(code))\n",
        f"{_RECORD}def route(code: int) -> Route:\n    return Route(address='a', mode=_MODES[code])\n",
        f"{_RECORD}def route(code: int) -> Route:\n    return Route(address='a', mode=_MODES.get(code, 'auto'))\n",
        (
            "def _send(address: str, mode: str) -> None:\n    emit(address, mode)\n\n\n"
            "def route(code: int) -> None:\n    _send('a', _MODES[code])\n    _send('b', mode='udp')\n"
        ),
        (
            "def mode_of(code: int, secure: bool) -> str | None:\n"
            "    if secure:\n        return 'tls'\n    if code < 0:\n        return None\n    return _MODES.get(code)\n"
        ),
    ],
)
def test_reports_token_mapping_feeding_str_slot(tmp_path: Path, body: str) -> None:
    [message] = _check(tmp_path, f"{_HEADER}{_MODES}{body}")
    assert message.startswith('`_MODES` maps to 3 fixed tokens ("auto", "tls", "udp") typed `str`')


def test_reports_proxy_mapping_and_dashed_tokens(tmp_path: Path) -> None:
    source = (
        "from types import MappingProxyType\nfrom typing import Final, Mapping\n\nfrom pydantic import BaseModel\n\n"
        "_ACR: Final[Mapping[str, str]] = MappingProxyType({'pay': 'otp:sms-code', 'card': 'otp:ivr-code'})\n\n\n"
        "class Challenge(BaseModel):\n    acr: str\n\n\n"
        "def challenge(kind: str) -> Challenge:\n    return Challenge(acr=_ACR[kind])\n"
    )
    [message] = _check(tmp_path, source)
    assert "feeds `Challenge.acr`" in message


@pytest.mark.parametrize(
    ("mapping", "body"),
    [
        ('_MODES: Final[dict[int, str]] = {1: "Automatic choice", 2: "Plain UDP"}\n\n\n', ""),
        ('_MODES: Final = {1: "auto", 2: "udp"}\n\n\n', ""),
        ('_MODES: Final[dict[int, str]] = {1: "auto", 2: "auto"}\n\n\n', ""),
        ('_MODES: Final[dict[int, str]] = {1: "auto", 2: "udp", **_MORE}\n\n\n', ""),
        ("_MODES: Final[dict[int, int]] = {1: 5, 2: 6}\n\n\n", ""),
        (_MODES, "_MODES = {}\n\n\n"),
    ],
)
def test_ignores_open_or_untyped_mappings(tmp_path: Path, mapping: str, body: str) -> None:
    source = f"{_HEADER}{mapping}{body}{_RECORD}def route(code: int) -> Route:\n    return Route(address='a', mode=_MODES[code])\n"
    assert _check(tmp_path, source) == []


@pytest.mark.parametrize(
    "body",
    [
        f"{_RECORD}def route(code: int) -> Route:\n    return Route(address='a', mode=_MODES.get(code, str(code)))\n",
        (
            f"{_RECORD}def route(code: int, raw: str) -> list[Route]:\n"
            "    return [Route(address='a', mode=_MODES[code]), Route(address='b', mode=raw)]\n"
        ),
        (
            "class Route(BaseModel):\n    mode: str = 'Automatic choice'\n\n\n"
            "def route(code: int) -> Route:\n    return Route(mode=_MODES[code])\n"
        ),
        (
            "class Route(BaseModel):\n    label: str\n\n\n"
            "def route(code: int) -> Route:\n    return Route(label=_MODES[code])\n"
        ),
        "def mode_of(code: int, raw: str) -> str:\n    if code < 0:\n        return raw\n    return _MODES[code]\n",
        "def route(code: int) -> None:\n    labels.inc(outcome=_MODES[code])\n",
        "def route(code: int) -> None:\n    name = _MODES[code]\n    emit(name)\n",
        (
            "def _send(mode: str) -> None:\n    emit(mode)\n\n\n"
            "def route(code: int, raw: str) -> None:\n    _send(_MODES[code])\n    _send(raw)\n"
        ),
        "def known(code: int) -> bool:\n    return code in _MODES\n",
    ],
)
def test_ignores_open_slots_and_foreign_sinks(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, f"{_HEADER}{_MODES}{body}") == []


_LEVELS = '_LEVELS: Final[dict[int, str]] = {1: "INFO", 2: "ERROR"}\n\n\n'


@pytest.mark.parametrize(
    ("body", "target"),
    [
        ("def record(code: int) -> dict[str, str]:\n    return {'mode': _MODES[code]}\n", 'the "mode" value of a dict'),
        (
            (
                "def record(code: int) -> dict[str, str] | None:\n    mode = _MODES.get(code)\n"
                "    if mode is None:\n        return None\n    return {'mode': mode}\n"
            ),
            'the "mode" value of a dict',
        ),
        (
            (
                "def record(code: int) -> str | None:\n    if (mode := _MODES.get(code)) is None:\n"
                "        return None\n    return dumps({'mode': mode})\n"
            ),
            'the "mode" value of a dict',
        ),
        (
            (
                "def record(code: int) -> dict[str, str]:\n    if code not in _MODES:\n        return {}\n"
                "    for other in _MODES:\n        emit(other)\n    return {'mode': _MODES[code]}\n"
            ),
            'the "mode" value of a dict',
        ),
        ("def record(code: int) -> None:\n    logger.log(_LEVELS[code], 'Finished')\n", "a `log` call's level"),
        (
            "def record(code: int) -> None:\n    logger.opt(lazy=True).log(_LEVELS.get(code, 'WARNING'), 'Finished')\n",
            "a `log` call's level",
        ),
        (
            "def record(code: int) -> None:\n    level = _LEVELS[code]\n    self.logger.log(level, 'Finished')\n",
            "a `log` call's level",
        ),
    ],
)
def test_warns_for_sinks_that_accept_any_string(tmp_path: Path, body: str, target: str) -> None:
    path = tmp_path / "routes.py"
    path.write_text(f"{_HEADER}{_MODES}{_LEVELS}{body}", encoding="utf-8")
    [finding] = analyze([_RULE], [path])
    assert finding.severity == "warning"
    assert f"feeds {target}, which accepts any string" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "def record(code: int) -> dict[str, str]:\n    return {'label': _MODES[code]}\n",
        "def record(code: int) -> dict[str, str]:\n    return {'voice_id': _MODES[code]}\n",
        "def record(code: int) -> dict[str, str]:\n    return {'currency': _MODES[code]}\n",
        "def record(code: int) -> dict[str, str]:\n    return {'Content-Type': _MODES[code]}\n",
        "def record(code: int) -> dict[str, str]:\n    publish(_MODES.copy())\n    return {'mode': _MODES[code]}\n",
        "def record(code: int) -> dict[str, str]:\n    publish(_MODES)\n    return {'mode': _MODES[code]}\n",
        "def record(code: int, key: str) -> dict[str, str]:\n    return {key: _MODES[code]}\n",
        "def record(code: int) -> dict[str, int]:\n    return {_MODES[code]: 1}\n",
        "def record(code: int) -> dict[str, str]:\n    return {**_MODES, 'mode': str(code)}\n",
        "def record(code: int) -> dict[str, str]:\n    return {'mode': _MODES.get(code, str(code))}\n",
        "def record(code: int) -> dict[str, str]:\n    return {'mode': _MODES[code].upper()}\n",
        (
            "def record(code: int, raw: str) -> dict[str, str]:\n    mode = _MODES[code]\n"
            "    if raw:\n        mode = raw\n    return {'mode': mode}\n"
        ),
        (
            "def record(code: int) -> None:\n    mode = _MODES[code]\n    emit(mode)\n\n\n"
            "def other(mode: str) -> dict[str, str]:\n    return {'mode': mode}\n"
        ),
        "def record(code: int) -> None:\n    logger.log(_MODES[code], 'Finished')\n",
        "def record(code: int) -> None:\n    logger.log(_LEVELS.get(code, 'loud'), 'Finished')\n",
        "def record(code: int) -> None:\n    logger.log('INFO', _LEVELS[code])\n",
        "def record(code: int) -> None:\n    logger.info(_LEVELS[code])\n",
    ],
)
def test_ignores_open_keys_changed_locals_and_other_calls(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, f"{_HEADER}{_MODES}{_LEVELS}{body}") == []


@pytest.mark.parametrize(("size", "reports"), [(20, True), (21, False)])
def test_leaves_large_tables_open(tmp_path: Path, size: int, *, reports: bool) -> None:
    entries = ", ".join(f'{index}: "mode{index}"' for index in range(size))
    body = "def record(code: int) -> dict[str, str]:\n    return {'mode': _MODES[code]}\n"
    source = f"{_HEADER}_MODES: Final[dict[int, str]] = {{{entries}}}\n\n\n{body}"
    assert bool(_check(tmp_path, source)) is reports


def test_typed_slot_outranks_an_earlier_record(tmp_path: Path) -> None:
    body = (
        "class Route(BaseModel):\n    mode: str\n\n\n"
        "def route(code: int) -> tuple[dict[str, str], Route]:\n"
        "    return {'mode': _MODES[code]}, Route(mode=_MODES[code])\n"
    )
    path = tmp_path / "routes.py"
    path.write_text(f"{_HEADER}{_MODES}{body}", encoding="utf-8")
    [finding] = analyze([_RULE], [path])
    assert finding.severity == "error"
    assert "feeds `Route.mode`" in finding.message


def test_skips_tests(tmp_path: Path) -> None:
    source = (
        f"{_HEADER}{_MODES}{_RECORD}def route(code: int) -> Route:\n    return Route(address='a', mode=_MODES[code])\n"
    )
    assert _check(tmp_path, source, "tests/test_routes.py") == []


@pytest.mark.parametrize(
    ("parameters", "calls", "reports"),
    [
        pytest.param(
            'mode: str = "Any transport"', "_send(_MODES[code]), _send()", False, id="open_positional_default"
        ),
        pytest.param(
            'prefix: str, mode: str = "Any transport", /',
            '_send("", _MODES[code]), _send("")',
            False,
            id="open_positional_only_default",
        ),
        pytest.param(
            '*, mode: str = "Any transport"', "_send(mode=_MODES[code]), _send()", False, id="open_keyword_only_default"
        ),
        pytest.param(
            'mode: str = getenv("DEFAULT_TRANSPORT", "Any transport")',
            "_send(_MODES[code]), _send()",
            False,
            id="open_default_expression",
        ),
        pytest.param(
            '*pieces: str, mode: str = "Any transport"',
            '_send("udp", mode=_MODES[code]), _send("udp")',
            False,
            id="keyword_only_open_vararg",
        ),
        pytest.param(
            '*pieces: str, mode: str = "udp"',
            "_send(raw, mode=_MODES[code]), _send(raw)",
            True,
            id="keyword_only_closed_vararg",
        ),
        pytest.param(
            'mode: str = "udp", /, **options: str',
            "_send(_MODES[code]), _send(mode=raw)",
            True,
            id="positional_only_closed_duplicate_keyword",
        ),
        pytest.param(
            'mode: str = "Any transport", /, **options: str',
            '_send(_MODES[code]), _send(mode="udp")',
            False,
            id="positional_only_open_duplicate_keyword",
        ),
        pytest.param(
            'mode: str = "udp", /, **options: str',
            "_send(mode=_MODES[code])",
            False,
            id="positional_only_keyword_lookup",
        ),
        pytest.param('mode: str = "udp"', "_send(_MODES[code]), _send()", True, id="closed_token_default"),
        pytest.param(
            "*, mode: str | None = None", "_send(mode=_MODES.get(code)), _send()", True, id="closed_none_default"
        ),
        pytest.param("mode: str = _MODES[1]", "_send(_MODES[code]), _send()", True, id="closed_lookup_default"),
        pytest.param(
            'prefix: str, /, mode: str = "udp"',
            "_send(raw, _MODES[code]), _send(raw)",
            True,
            id="closed_position_alignment",
        ),
        pytest.param(
            '*, prefix: str = "Any transport", mode: str = "udp"',
            "_send(mode=_MODES[code]), _send()",
            True,
            id="closed_keyword_alignment",
        ),
        pytest.param(
            'mode: str = "Any transport"',
            '_send(mode=_MODES[code]), _send(mode="udp")',
            True,
            id="explicit_keyword_supersedes_default",
        ),
        pytest.param(
            'mode: str = "Any transport"',
            '_send(_MODES[code]), _send("udp")',
            True,
            id="explicit_position_supersedes_default",
        ),
        pytest.param('mode: str = "udp"', "_send(_MODES[code]), _send(raw)", False, id="explicit_open_argument"),
        pytest.param('mode: str = "udp"', '_send(_MODES[code]), _send(*("udp",))', False, id="positional_unpack"),
        pytest.param('mode: str = "udp"', '_send(_MODES[code]), _send(**{"mode": "udp"})', False, id="keyword_unpack"),
    ],
)
def test_parameter_binding(tmp_path: Path, parameters: str, calls: str, *, reports: bool) -> None:
    path = tmp_path / "routes.py"
    path.write_text(
        "from os import getenv\nfrom typing import Final\n\n"
        '_MODES: Final[dict[int, str]] = {1: "udp", 2: "tls"}\n\n\n'
        f"def _send({parameters}) -> str | None:\n"
        "    return mode\n\n\n"
        "def route(code: int, raw: str) -> object:\n"
        f"    return {calls}\n",
        encoding="utf-8",
    )
    findings = analyze([_RULE], [path])
    assert [(item.code, item.line, item.col, item.severity, item.fixes) for item in findings] == (
        [("SARJ747", 4, 1, "error", ())] if reports else []
    )


@pytest.mark.parametrize(
    "body",
    [
        "def route(code: int, _MODES: dict[int, str]) -> str:\n    return _MODES[code]\n",
        (
            "def _send(mode: str = _MODES[1]) -> str:\n    return mode\n\n\n"
            "def route(code: int, _MODES: dict[int, str]) -> tuple[str, str]:\n"
            "    return _send(_MODES[code]), _send()\n"
        ),
        (
            "def _send(mode: str) -> str:\n    return mode\n\n\n"
            "def route(code: int, _MODES: dict[int, str]) -> str:\n    return _send(_MODES.get(code, 'udp'))\n\n\n"
            "def fallback(code: int) -> str:\n    return _send(_MODES[code])\n"
        ),
        "def route(code: int, raw: str) -> str:\n    _MODES[code] = raw\n    return _MODES[code]\n",
        "def route(code: int, raw: str) -> str:\n    _MODES.update({code: raw})\n    return _MODES[code]\n",
        "def route(code: int, raw: str) -> str:\n    _MODES |= {code: raw}\n    return _MODES[code]\n",
        "def route(code: int) -> str:\n    del _MODES[code]\n    return _MODES[code]\n",
        "def route(code: int) -> str:\n    _MODES.pop(code, None)\n    return _MODES[code]\n",
    ],
    ids=[
        "shadowed_subscript",
        "shadowed_with_lookup_default",
        "shadowed_get_at_shared_sink",
        "item_write",
        "update",
        "ior_write",
        "del_item",
        "pop_write",
    ],
)
def test_ignores_shadowed_and_written_mappings(tmp_path: Path, body: str) -> None:
    assert _check(tmp_path, f"{_HEADER}{_MODES}{body}") == []


def test_reports_module_mapping_with_shadowed_write(tmp_path: Path) -> None:
    body = (
        "def overwrite(_MODES: dict[int, str], code: int, raw: str) -> None:\n"
        "    _MODES[code] = raw\n\n\n"
        "def route(code: int) -> str:\n    return _MODES[code]\n"
    )
    [message] = _check(tmp_path, f"{_HEADER}{_MODES}{body}")
    assert "feeds the return of `route`" in message


def test_reports_annotated_union_and_field_default_sinks(tmp_path: Path) -> None:
    source = (
        "from typing import Annotated, Final, Union\nfrom pydantic import BaseModel, Field\n\n"
        '_MODES: Final[dict[int, str]] = {1: "udp", 2: "tls"}\n\n\n'
        "class Delivery(BaseModel):\n"
        "    mode: Annotated[Union[str, None], Field(description='transport')] = Field(default=None)\n\n\n"
        "def make(code: int) -> Delivery:\n"
        "    return Delivery(mode=_MODES.get(code))\n"
    )
    [message] = _check(tmp_path, source)
    assert "feeds `Delivery.mode`" in message
