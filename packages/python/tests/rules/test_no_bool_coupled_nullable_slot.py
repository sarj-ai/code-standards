from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_bool_coupled_nullable_slot import NoBoolCoupledNullableSlot


def test_documented_examples() -> None:
    verify_native_rule(NoBoolCoupledNullableSlot, analyze)


def _lines(root: Path, body: str, *, name: str = "app/state.py") -> list[int]:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return [item.line for item in analyze([NoBoolCoupledNullableSlot.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        (
            "class Predictor:\n"
            "    def __init__(self) -> None:\n"
            "        self._session: object | None = None\n"
            "        self._closed = False\n"
            "    def open(self, session: object) -> None:\n"
            "        self._session = session\n"
            "    def close(self) -> None:\n"
            "        self._closed = True\n"
            "        self._session = None\n"
        ),
        (
            "class Runner:\n"
            "    def __init__(self) -> None:\n"
            "        self._running = False\n"
            "        self._task: object | None = None\n"
            "    def start(self, task: object) -> None:\n"
            "        self._running = True\n"
            "        self._task = task\n"
            "    def stop(self) -> None:\n"
            "        self._running = False\n"
            "        self._task = None\n"
        ),
        (
            "class Stream:\n"
            "    def __init__(self) -> None:\n"
            "        self._speaking = False\n"
            "        self._pending: object | None = None\n"
            "    def start(self, pending: object) -> None:\n"
            "        self._speaking = True\n"
            "        self._pending = pending\n"
            "    def check(self) -> bool:\n"
            "        return self._speaking and self._pending is not None\n"
        ),
        (
            "class Ownership:\n"
            "    def __init__(self) -> None:\n"
            "        self._owner: str | None = None\n"
            "        self._deadline: float | None = None\n"
            "        self._committed = False\n"
            "    def reserve(self, owner: str, deadline: float) -> None:\n"
            "        self._owner = owner\n"
            "        self._deadline = deadline\n"
            "    def commit(self) -> None:\n"
            "        self._committed = True\n"
            "        self._deadline = None\n"
        ),
    ],
    ids=["true-clears-nullable", "paired-toggle", "coupled-guard", "commit-clears-deadline"],
)
def test_reports_bool_coupled_nullable_slot(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        (
            "class Independent:\n"
            "    def __init__(self) -> None:\n"
            "        self._verbose = False\n"
            "        self._cache: dict[str, str] | None = None\n"
            "    def enable_verbose(self) -> None:\n"
            "        self._verbose = True\n"
            "    def load(self, data: dict[str, str]) -> None:\n"
            "        self._cache = data\n"
        ),
        (
            "class NeverMutatedFlag:\n"
            "    def __init__(self) -> None:\n"
            "        self._enabled = False\n"
            "        self._client: object | None = None\n"
            "    def connect(self, client: object) -> None:\n"
            "        self._client = client\n"
            "    def ready(self) -> bool:\n"
            "        return self._enabled and self._client is not None\n"
        ),
        (
            "class UnpopulatedSlot:\n"
            "    def __init__(self) -> None:\n"
            "        self._closed = False\n"
            "        self._unused: object | None = None\n"
            "    def close(self) -> None:\n"
            "        self._closed = True\n"
            "        self._unused = None\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass\n"
            "class Record:\n"
            "    closed: bool = False\n"
            "    session: object | None = None\n"
            "    def __init__(self) -> None:\n"
            "        self.closed = False\n"
            "        self.session = None\n"
            "    def open(self, s: object) -> None:\n"
            "        self.session = s\n"
            "    def close(self) -> None:\n"
            "        self.closed = True\n"
            "        self.session = None\n"
        ),
        (
            "class OneWayPopulateOnly:\n"
            "    def __init__(self) -> None:\n"
            "        self._started = False\n"
            "        self._last_event: object | None = None\n"
            "    def on_event(self, event: object) -> None:\n"
            "        self._started = True\n"
            "        self._last_event = event\n"
        ),
    ],
    ids=[
        "independent-flag-and-cache",
        "immutable-flag",
        "never-populated-slot",
        "dataclass-skipped",
        "one-way-populate-without-clear",
    ],
)
def test_skips_non_coupled_or_excluded_classes(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_skips_tests(tmp_path: Path) -> None:
    body = (
        "class Fake:\n"
        "    def __init__(self) -> None:\n"
        "        self._session: object | None = None\n"
        "        self._closed = False\n"
        "    def open(self, s: object) -> None:\n"
        "        self._session = s\n"
        "    def close(self) -> None:\n"
        "        self._closed = True\n"
        "        self._session = None\n"
    )
    assert _lines(tmp_path, body, name="tests/test_state.py") == []
