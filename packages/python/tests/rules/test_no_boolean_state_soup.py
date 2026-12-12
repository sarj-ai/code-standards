from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_boolean_state_soup import NoBooleanStateSoup


def test_documented_examples() -> None:
    verify_native_rule(NoBooleanStateSoup, analyze)


def _lines(root: Path, body: str, *, name: str = "app/monitor.py") -> list[int]:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return [item.line for item in analyze([NoBooleanStateSoup.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        (
            "class Playback:\n"
            "    def __init__(self) -> None:\n"
            "        self.started = False\n"
            "        self.cancelled = False\n"
            "        self.released = False\n"
            "    def start(self) -> None:\n"
            "        if not self.started and not self.cancelled:\n"
            "            self.started = True\n"
            "    def release(self) -> None:\n"
            "        if not self.started and not self.released:\n"
            "            self.released = True\n"
            "    def stop(self) -> None:\n"
            "        self.cancelled = True\n"
        ),
        (
            "class Monitor:\n"
            "    def __init__(self) -> None:\n"
            "        self._ending = False\n"
            "        self._stopped = False\n"
            "        self._heard = False\n"
            "    def on_turn(self) -> None:\n"
            "        if self._stopped:\n"
            "            return\n"
            "        if self._ending:\n"
            "            return\n"
            "        self._heard = True\n"
            "    def finish(self) -> None:\n"
            "        if self._heard:\n"
            "            self._ending = True\n"
            "        if not self._stopped:\n"
            "            self._stopped = True\n"
        ),
        (
            "class Gate:\n"
            "    def __init__(self) -> None:\n"
            "        self._committed = False\n"
            "        self._handed_off = False\n"
            "        self._tearing_down = False\n"
            "    def phase(self) -> str:\n"
            "        if self._tearing_down:\n"
            "            return 'closed'\n"
            "        return 'handed' if self._handed_off else 'open'\n"
            "    def abort(self) -> bool:\n"
            "        return not (self._committed and self._tearing_down)\n"
            "    def mutate(self) -> None:\n"
            "        self._committed = True\n"
            "        self._handed_off = True\n"
            "        self._tearing_down = True\n"
        ),
    ],
    ids=["boolop-guards", "sequential-if-guards", "ifexp-and-boolop"],
)
def test_reports_boolean_state_soup(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        (
            "class FeatureFlags:\n"
            "    def __init__(self) -> None:\n"
            "        self.a = False\n"
            "        self.b = True\n"
            "        self.c = False\n"
            "    def one(self) -> bool:\n"
            "        return self.a and self.b\n"
            "    def two(self) -> bool:\n"
            "        return self.b or self.c\n"
        ),
        (
            "class TwoBoolsOnly:\n"
            "    def __init__(self) -> None:\n"
            "        self._a = False\n"
            "        self._b = False\n"
            "    def step(self) -> None:\n"
            "        if self._a and self._b:\n"
            "            return\n"
            "        self._a = True\n"
            "        self._b = True\n"
            "    def check(self) -> bool:\n"
            "        return self._a or self._b\n"
        ),
        (
            "class SingleGuardingMethod:\n"
            "    def __init__(self) -> None:\n"
            "        self._a = False\n"
            "        self._b = False\n"
            "        self._c = False\n"
            "    def set_all(self) -> None:\n"
            "        self._a = True\n"
            "        self._b = True\n"
            "        self._c = True\n"
            "    def only_guard(self) -> bool:\n"
            "        return self._a and self._b and self._c\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass(frozen=True)\n"
            "class FrozenStateRecord:\n"
            "    a: bool = False\n"
            "    b: bool = False\n"
            "    c: bool = False\n"
            "    def m1(self) -> bool:\n"
            "        return self.a and self.b\n"
            "    def m2(self) -> bool:\n"
            "        return self.b and self.c\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass\n"
            "class MethodlessFlags:\n"
            "    a: bool = False\n"
            "    b: bool = False\n"
            "    c: bool = False\n"
        ),
    ],
    ids=[
        "immutable-feature-flags",
        "only-two-bools",
        "single-guarding-method",
        "frozen-dataclass-skipped",
        "methodless-dataclass-skipped",
    ],
)
def test_skips_non_soup_classes(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_skips_tests(tmp_path: Path) -> None:
    body = (
        "class Fake:\n"
        "    def __init__(self) -> None:\n"
        "        self._a = False\n"
        "        self._b = False\n"
        "        self._c = False\n"
        "    def m1(self) -> bool:\n"
        "        self._a = True\n"
        "        return self._a and self._b\n"
        "    def m2(self) -> bool:\n"
        "        self._b = True\n"
        "        self._c = True\n"
        "        return self._b and self._c\n"
    )
    assert _lines(tmp_path, body, name="tests/test_monitor.py") == []


def test_flags_boolean_state_soup_mutated_via_tuple_unpacking(tmp_path: Path) -> None:
    body = (
        "class Monitor:\n"
        "    def __init__(self) -> None:\n"
        "        self._a = False\n"
        "        self._b = False\n"
        "        self._c = False\n"
        "    def reset(self) -> None:\n"
        "        self._a, self._b, self._c = True, True, True\n"
        "    def first(self) -> bool:\n"
        "        return self._a and self._b\n"
        "    def second(self) -> bool:\n"
        "        return self._b and self._c\n"
    )
    assert _lines(tmp_path, body) == [1]


def test_flags_mutable_dataclass_boolean_state_soup(tmp_path: Path) -> None:
    body = (
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class Playback:\n"
        "    started: bool = False\n"
        "    cancelled: bool = False\n"
        "    released: bool = False\n"
        "    def start(self) -> None:\n"
        "        if not self.started and not self.cancelled:\n"
        "            self.started = True\n"
        "    def release(self) -> None:\n"
        "        if not self.started and not self.released:\n"
        "            self.released = True\n"
        "    def stop(self) -> None:\n"
        "        self.cancelled = True\n"
    )
    assert _lines(tmp_path, body) == [4]
