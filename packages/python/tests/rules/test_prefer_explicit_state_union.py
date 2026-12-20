from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_explicit_state_union import PreferExplicitStateUnion


def test_documented_examples() -> None:
    verify_native_rule(PreferExplicitStateUnion, analyze)


def _lines(root: Path, body: str, *, name: str = "app/lifecycle.py") -> list[int]:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return [item.line for item in analyze([PreferExplicitStateUnion.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        (
            "class Playback:\n"
            "    def __init__(self) -> None:\n"
            "        self._playing_since: float | None = None\n"
            "        self._draining: object | None = None\n"
            "    def stop(self, stretch: object) -> None:\n"
            "        if self._playing_since is not None:\n"
            "            self._playing_since = None\n"
            "            self._draining = stretch\n"
        ),
        (
            "class Evaluator:\n"
            "    def __init__(self) -> None:\n"
            "        self._scheduled: object | None = None\n"
            "        self._running: object | None = None\n"
            "    def schedule(self, handle: object) -> None:\n"
            "        if self._scheduled is not None or self._running is not None:\n"
            "            return\n"
            "        self._scheduled = handle\n"
            "    def start(self, task: object) -> None:\n"
            "        self._scheduled = None\n"
            "        self._running = task\n"
            "    def done(self) -> None:\n"
            "        self._running = None\n"
        ),
        (
            "class Controller:\n"
            "    def __init__(self) -> None:\n"
            "        self._timer: object | None = None\n"
            "        self._task: object | None = None\n"
            "    def arm(self, timer: object) -> None:\n"
            "        self._timer = timer\n"
            "    def run(self, task: object) -> None:\n"
            "        self._task = task\n"
            "    def cancel(self) -> None:\n"
            "        if self._timer is not None:\n"
            "            self._timer = None\n"
            "        elif self._task is not None:\n"
            "            self._task = None\n"
        ),
        (
            "class Stream:\n"
            "    def __init__(self) -> None:\n"
            "        self._stream: object | None = None\n"
            "        self._close_task: object | None = None\n"
            "    def close(self, task: object) -> None:\n"
            "        if self._close_task is None:\n"
            "            self._stream = None\n"
            "            self._close_task = task\n"
        ),
    ],
    ids=["transition-swap", "or-guard", "elif-dispatch", "teardown-swap"],
)
def test_reports_mutually_exclusive_nullable_slots(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        (
            "class IndependentCaches:\n"
            "    def __init__(self) -> None:\n"
            "        self._users: list[str] | None = None\n"
            "        self._roles: list[str] | None = None\n"
            "    def load(self, users: list[str], roles: list[str]) -> None:\n"
            "        self._users = users\n"
            "        self._roles = roles\n"
            "    def clear(self) -> None:\n"
            "        self._users = None\n"
            "        self._roles = None\n"
        ),
        (
            "class SingleSlot:\n"
            "    def __init__(self) -> None:\n"
            "        self._task: object | None = None\n"
            "    def start(self, task: object) -> None:\n"
            "        self._task = task\n"
            "    def stop(self) -> None:\n"
            "        self._task = None\n"
        ),
        (
            "class NeverClearedOrGuard:\n"
            "    def __init__(self) -> None:\n"
            "        self._first: object | None = None\n"
            "        self._second: object | None = None\n"
            "    def set_both(self, a: object, b: object) -> None:\n"
            "        self._first = a\n"
            "        self._second = b\n"
            "    def has_any(self) -> bool:\n"
            "        return self._first is not None or self._second is not None\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass(frozen=True)\n"
            "class FrozenHolder:\n"
            "    _a: object | None = None\n"
            "    _b: object | None = None\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass\n"
            "class MethodlessHolder:\n"
            "    _a: object | None = None\n"
            "    _b: object | None = None\n"
        ),
        (
            "class ExplicitState:\n"
            "    def __init__(self) -> None:\n"
            "        self._state: object = object()\n"
            "    def transition(self, next_state: object) -> None:\n"
            "        self._state = next_state\n"
        ),
    ],
    ids=[
        "independent-caches",
        "single-slot",
        "never-cleared-or-guard",
        "frozen-dataclass-skipped",
        "methodless-dataclass-skipped",
        "single-state-attr",
    ],
)
def test_skips_non_exclusive_or_excluded_classes(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_skips_tests(tmp_path: Path) -> None:
    body = (
        "class Fake:\n"
        "    def __init__(self) -> None:\n"
        "        self._a: object | None = None\n"
        "        self._b: object | None = None\n"
        "    def flip(self, val: object) -> None:\n"
        "        self._a = None\n"
        "        self._b = val\n"
    )
    assert _lines(tmp_path, body, name="tests/test_lifecycle.py") == []


def test_flags_tuple_unpacking_slot_transition(tmp_path: Path) -> None:
    body = (
        "class Handoff:\n"
        "    def __init__(self) -> None:\n"
        "        self._mode: str | None = None\n"
        "        self._route: str | None = None\n"
        "        self._source: str | None = None\n"
        "    def start(self, route: str, source: str) -> None:\n"
        "        self._mode = None\n"
        "        self._route, self._source = route, source\n"
        "    def set_mode(self, mode: str) -> None:\n"
        "        self._mode = mode\n"
    )
    assert _lines(tmp_path, body) == [7]


def test_flags_single_statement_tuple_swap_transition(tmp_path: Path) -> None:
    body = (
        "class Runner:\n"
        "    def __init__(self) -> None:\n"
        "        self._queued: object | None = None\n"
        "        self._running: object | None = None\n"
        "    def queue(self, handle: object) -> None:\n"
        "        self._queued = handle\n"
        "    def start(self, task: object) -> None:\n"
        "        self._queued, self._running = None, task\n"
    )
    assert _lines(tmp_path, body) == [8]


def test_ignores_starred_tuple_unpacking_without_raising(tmp_path: Path) -> None:
    body = (
        "class Runner:\n"
        "    def __init__(self) -> None:\n"
        "        self._a: object | None = None\n"
        "        self._b: object | None = None\n"
        "    def load(self, items: list[object]) -> None:\n"
        "        self._a, *rest = items\n"
    )
    assert _lines(tmp_path, body) == []


def test_flags_mutable_dataclass_mutually_exclusive_slots(tmp_path: Path) -> None:
    body = (
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class Playback:\n"
        "    timer: object | None = None\n"
        "    handle: object | None = None\n"
        "    def schedule(self, timer: object) -> None:\n"
        "        self.timer = timer\n"
        "    def start(self, handle: object) -> None:\n"
        "        self.timer = None\n"
        "        self.handle = handle\n"
    )
    assert _lines(tmp_path, body) == [10]


def test_flags_multi_branch_elif_chain_with_intervening_guard(tmp_path: Path) -> None:
    body = (
        "class Controller:\n"
        "    def __init__(self) -> None:\n"
        "        self._timer: object | None = None\n"
        "        self._task: object | None = None\n"
        "    def arm(self, timer: object) -> None:\n"
        "        self._timer = timer\n"
        "    def run(self, task: object) -> None:\n"
        "        self._task = task\n"
        "    def cancel(self, skip: bool) -> None:\n"
        "        if self._timer is not None:\n"
        "            self._timer = None\n"
        "        elif skip:\n"
        "            return\n"
        "        elif self._task is not None:\n"
        "            self._task = None\n"
    )
    assert _lines(tmp_path, body) == [10]
