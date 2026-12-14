from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_literal_mapping_value import PreferLiteralMappingValue


_RULE = "prefer-literal-mapping-value"
_HEADER = "from typing import Final\n\nfrom pydantic import BaseModel\n\n"
_MODES = '_MODES: Final[dict[int, str]] = {1: "auto", 2: "udp", 3: "tls"}\n\n\n'
_RECORD = "class Route(BaseModel):\n    address: str\n    mode: str | None = None\n\n\n"


def _check(tmp_path: Path, source: str, name: str = "app/routes.py") -> list[str]:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [finding.message for finding in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    verify_native_rule(PreferLiteralMappingValue, analyze)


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


def test_skips_tests(tmp_path: Path) -> None:
    source = (
        f"{_HEADER}{_MODES}{_RECORD}def route(code: int) -> Route:\n    return Route(address='a', mode=_MODES[code])\n"
    )
    assert _check(tmp_path, source, "tests/test_routes.py") == []
