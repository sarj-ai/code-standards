from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_optional_slot_composite import PreferOptionalSlotComposite


_PATH = Path("app/session.py")


def test_documented_examples() -> None:
    verify_native_rule(PreferOptionalSlotComposite, analyze)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in PreferOptionalSlotComposite().check(path, source)]


_SESSION = (
    "class Session:\n"
    "    def __init__(self) -> None:\n"
    "        self._pool: Pool | None = None\n"
    "        self._registry: Registry | None = None\n\n"
    "    def take(self, pool: Pool, registry: Registry) -> None:\n"
    "{take}"
    "    async def release(self) -> None:\n"
    "{release}"
)
_TAKE_BOTH = "        self._registry = registry\n        self._pool = pool\n\n"
_JOINT_RELEASE = "        if self._pool is not None and self._registry is not None:\n            await self._registry.close(self._pool)\n"


def test_reports_slots_set_together_and_checked_together() -> None:
    assert _lines(_SESSION.format(take=_TAKE_BOTH, release=_JOINT_RELEASE)) == [11]


def test_reports_an_or_chain_of_none_checks() -> None:
    release = "        if self._pool is None or self._registry is None:\n            return\n"
    assert _lines(_SESSION.format(take=_TAKE_BOTH, release=release)) == [11]


def test_reports_slots_cleared_together() -> None:
    release = _JOINT_RELEASE + "        self._pool = None\n        self._registry = None\n"
    assert _lines(_SESSION.format(take=_TAKE_BOTH, release=release)) == [11]


def test_reports_a_mutable_dataclass() -> None:
    source = (
        "from dataclasses import dataclass\n\n"
        "@dataclass(slots=True)\n"
        "class Timing:\n"
        "    cycle: tuple[int, ...] | None = None\n"
        "    at: float | None = None\n\n"
        "    def match(self, cycle: tuple[int, ...], now: float) -> None:\n"
        "        if self.cycle is None:\n"
        "            self.cycle = cycle\n"
        "            self.at = now\n\n"
        "    def finish(self, cycle: tuple[int, ...]) -> float | None:\n"
        "        return self.at if self.cycle == cycle and self.at is not None else None\n"
    )
    assert _lines(source) == [14]


@pytest.mark.parametrize(
    ("take", "release"),
    [
        pytest.param(
            "        self._pool = pool\n        if registry.ready:\n            self._registry = registry\n\n",
            _JOINT_RELEASE,
            id="set-in-different-blocks",
        ),
        pytest.param(
            _TAKE_BOTH + "    def swap(self, pool: Pool) -> None:\n        self._pool = pool\n\n",
            _JOINT_RELEASE,
            id="one-slot-set-alone",
        ),
        pytest.param(
            _TAKE_BOTH,
            _JOINT_RELEASE + "        self._pool = None\n",
            id="cleared-separately",
        ),
        pytest.param(
            _TAKE_BOTH,
            "        if self._pool is not None:\n            await self._pool.close()\n",
            id="no-joint-check",
        ),
        pytest.param(
            _TAKE_BOTH,
            "        if self._pool is not None or self._registry is not None:\n            await self.stop()\n",
            id="or-chain-of-present-checks",
        ),
    ],
)
def test_ignores_slots_that_are_not_one_value(take: str, release: str) -> None:
    assert _lines(_SESSION.format(take=take, release=release)) == []


def test_ignores_lazily_built_dependencies_without_a_joint_check() -> None:
    source = (
        "class Engine:\n"
        "    def __init__(self) -> None:\n"
        "        self._backend: Backend | None = None\n"
        "        self._encoder: Encoder | None = None\n\n"
        "    def load(self) -> None:\n"
        "        self._backend = Backend()\n"
        "        self._encoder = Encoder()\n\n"
        "    def backend(self) -> Backend:\n"
        "        if self._backend is None:\n"
        "            raise RuntimeError\n"
        "        return self._backend\n"
    )
    assert _lines(source) == []


def test_ignores_an_augmented_slot() -> None:
    source = (
        "class Counter:\n"
        "    def __init__(self) -> None:\n"
        "        self._start: float | None = None\n"
        "        self._total: float | None = None\n\n"
        "    def begin(self, now: float) -> None:\n"
        "        self._start = now\n"
        "        self._total = 0.0\n\n"
        "    def add(self, value: float) -> None:\n"
        "        self._total += value\n\n"
        "    def mean(self) -> float | None:\n"
        "        return self._total if self._start is not None and self._total is not None else None\n"
    )
    assert _lines(source) == []


@pytest.mark.parametrize(
    "decorator",
    [pytest.param("@dataclass(frozen=True)\n", id="frozen-dataclass")],
)
def test_ignores_records(decorator: str) -> None:
    source = (
        "from dataclasses import dataclass\n\n"
        f"{decorator}"
        "class Timing:\n"
        "    cycle: int | None = None\n"
        "    at: float | None = None\n\n"
        "    def matched(self) -> bool:\n"
        "        return self.cycle is not None and self.at is not None\n"
    )
    assert _lines(source) == []


def test_ignores_tests_and_suppressions() -> None:
    source = _SESSION.format(take=_TAKE_BOTH, release=_JOINT_RELEASE)
    assert _lines(source, Path("tests/test_session.py")) == []
    suppressed = source.replace(
        "self._registry is not None:\n", "self._registry is not None:  # sarj-noqa: SARJ626 -- one owner sets both\n"
    )
    assert _lines(suppressed) == []
