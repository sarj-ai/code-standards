from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_callback_protocol import PreferCallbackProtocol


_HEADER = """\
from __future__ import annotations
import typing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol
if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine, Mapping
"""


def _init(annotation: str) -> str:
    return f"{_HEADER}class Service:\n    def __init__(self, pool: Pool, lookup: {annotation}) -> None:\n        self._lookup = lookup\n"


@pytest.mark.parametrize(
    "annotation",
    [
        "Callable[[OrganizationId], Awaitable[bool]]",
        "Callable[[OrganizationId], Awaitable[bool | None]] | None",
        "Callable[[str], Coroutine[None, None, Prompt]]",
        "Callable[[bytes, str], Awaitable[Outcome]]",
        "typing.Callable[[CallId], typing.Awaitable[Snapshot | None]]",
    ],
)
def test_reports_an_injected_async_lookup(annotation: str) -> None:
    [finding] = PreferCallbackProtocol().check(Path("app/service.py"), _init(annotation))
    assert (finding.line, finding.col, finding.severity) == (8, 36, Severity.WARNING)
    assert "`lookup`" in finding.message


_NOTHING_TO_NAME = (
    "Lookup",
    "Callable[[float], Awaitable[None]]",
    "Callable[[Event], Coroutine[None, None, None]]",
    "Callable[[Progress], Awaitable[object]]",
    "Callable[[], Awaitable[bool]]",
    "Callable[[str], bool]",
    "Callable[[object], Awaitable[bool]]",
    "Callable[[typing.Any], Awaitable[bool]]",
    "Callable[..., Awaitable[bool]]",
    "Callable[P, Awaitable[bool]]",
    "Mapping[str, Callable[[str], Awaitable[bool]]]",
    "vendor.Callable[[str], Awaitable[bool]]",
    "Callable[[str], vendor.Awaitable[bool]]",
)
_POSITIONS: dict[str, list[int]] = {
    "@dataclass(frozen=True)\nclass Steps:\n    speak: Callable[[Session], Awaitable[Outcome]] = speak\n": [9],
    "class Steps:\n    speak: Callable[[Session], Awaitable[Outcome]]\n": [],
    "class Once[T, R]:\n    def __init__(self, load: Callable[[T], Awaitable[R]]) -> None: ...\n": [],
    "class Once[T]:\n    def __init__(self, load: Callable[[T, str], Awaitable[int]]) -> None: ...\n": [8],
    "type Lookup = Callable[[Session], Awaitable[Outcome]]\n": [],
    "async def retry(run: Callable[[int], Awaitable[Outcome]]) -> Outcome:\n    return await run(1)\n": [],
    "class Job:\n    def run(self, step: Callable[[int], Awaitable[Outcome]]) -> None: ...\n": [],
    "class Lookup(Protocol):\n    async def __call__(self, organization_id: str, /) -> Outcome: ...\n": [],
}


def test_accepts_signatures_with_nothing_to_name(subtests: pytest.Subtests) -> None:
    for annotation in _NOTHING_TO_NAME:
        with subtests.test(annotation=annotation):
            assert not PreferCallbackProtocol().check(Path("app/service.py"), _init(annotation))


def test_only_checks_stored_dependencies(subtests: pytest.Subtests) -> None:
    for body, lines in _POSITIONS.items():
        with subtests.test(body=body):
            findings = PreferCallbackProtocol().check(Path("app/service.py"), _HEADER + body)
            assert [finding.line for finding in findings] == lines


@pytest.mark.parametrize(("result", "expected"), [("bool | None", True), ("None | bool", True), ("str | None", False)])
def test_asks_for_an_enum_only_when_none_is_a_third_boolean_state(result: str, expected: bool) -> None:
    [finding] = PreferCallbackProtocol().check(
        Path("app/service.py"), _init(f"Callable[[OrganizationId], Awaitable[{result}]]")
    )
    assert ("return an enum" in finding.message) is expected


@pytest.mark.parametrize("path", ["tests/test_service.py", "app/tests/fakes/service.py"])
def test_skips_tests_and_support(path: str) -> None:
    assert not PreferCallbackProtocol().check(Path(path), _init("Callable[[str], Awaitable[bool]]"))


@pytest.mark.parametrize("prefix", ["# @generated\n", "if (\n"])
def test_skips_generated_and_malformed_source(prefix: str) -> None:
    assert not PreferCallbackProtocol().check(
        Path("app/service.py"), prefix + _init("Callable[[str], Awaitable[bool]]")
    )


def test_respects_suppression() -> None:
    source = _init("Callable[[str], Awaitable[bool]]").replace(
        ") -> None:", ") -> None:  # sarj-noqa: SARJ827 -- signature is owned by a vendor"
    )
    assert not PreferCallbackProtocol().check(Path("app/service.py"), source)
