from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_explicit_state_union import PreferExplicitStateUnion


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


_BOUNDS = """\
class Bounds:
    def __init__(self) -> None:
        self._low: int | None = None
        self._high: int | None = None
        self._label: str | None = None
    def lower(self, value: int) -> None:
        if value >= 0:
            self._low = value
    def upper(self, value: int) -> None:
        self._high = value
    def reset(self) -> None:
        self._low = self._high = self._label = None
"""


@pytest.mark.parametrize(
    "reader",
    [
        """\
    def constrained(self) -> bool:
        return self._low is not None or self._high is not None
""",
        """\
    def fallback(self, value: int | None) -> int | None:
        if value is None or self._low is not None or self._high is not None:
            return None
        return value
""",
        """\
    def show(self, enabled: bool) -> None:
        if (self._low is not None or self._high is not None) and enabled:
            self._description = f"{self._low}..{self._high}"
""",
        """\
    def constrained(self) -> bool:
        return self._low is not None or self._high is not None
    def label(self, name: str) -> None:
        if self.constrained():
            self._label = name
    def visible(self) -> bool:
        return self._label is not None or self._low is not None
""",
        """\
    def clear(self) -> None:
        if self._low is not None or self._high is not None:
            self._low = self._high = None
""",
        """\
    def clear_low(self) -> None:
        if self._low is not None or self._high is not None:
            self._low = None
""",
        """\
    def update(self, value: int) -> None:
        self._low = value
        if self._low is not None or self._high is not None:
            self.notify()
""",
        """\
    def notify(self) -> None:
        if self._low is not None or self._high is not None:
            self._changes += 1
    def update(self, value: int) -> None:
        self.notify()
        self._low = value
""",
        """\
    def constrained(self) -> bool:
        return self._low is not None or self._high is not None
    def update(self, value: int) -> bool:
        self.constrained()
        self.lower(value)
        return self.constrained()
""",
        """\
    def configure(self, low: int, high: int) -> None:
        if self._low is not None or self._high is not None:
            return
        self._low = low
        self._high = high
""",
        """\
    def set_low(self, value: int) -> None:
        self._low = value
    def default(self, value: int) -> None:
        if self._low is not None or self._high is not None:
            return
        self._low = value
""",
        """\
    def update(self, value: int, *, strict: bool) -> None:
        if strict and (self._low is not None or self._high is not None):
            raise ValueError
        self._low = value
""",
    ],
    ids=[
        "query",
        "early-return",
        "nested-query",
        "helper-unrelated-write",
        "cleanup",
        "partial-cleanup",
        "after-write",
        "observer",
        "siblings",
        "joint",
        "setters",
        "optional",
    ],
)
def test_skips_presence_checks_on_independent_live_slots(tmp_path: Path, reader: str) -> None:
    assert _lines(tmp_path, _BOUNDS + reader) == []


_RUNNER = """\
class Runner:
    def __init__(self) -> None:
        self._queued: int | None = None
        self._running: int | None = None
    def run(self, pid: int) -> None:
        if self._queued is None:
            self._running = pid
    def reset(self) -> None:
        self._queued = self._running = None
"""


@pytest.mark.parametrize(
    ("entry", "line"),
    [
        (
            """\
    def queue(self, job: int) -> None:
        if self._queued is not None or self._running is not None:
            return
        self._queued = job
    def swap(self) -> None:
        self._queued, self._running = self._running, self._queued
""",
            11,
        ),
        (
            """\
    async def queue(self, job: int) -> None:
        while self._queued is not None or self._running is not None:
            await self.wait()
        self._queued = job
""",
            11,
        ),
        (
            """\
    def available(self) -> bool:
        if self._queued is not None or self._running is not None:
            return False
        return True
    def queue(self, job: int) -> None:
        if job and self.available():
            self._queued = job
""",
            11,
        ),
        (
            """\
    @property
    def busy(self) -> bool:
        return self._queued is not None or self._running is not None
    def queue(self, job: int) -> None:
        if self.busy:
            return
        self._queued = job
""",
            12,
        ),
        (
            """\
    async def require_idle(self) -> None:
        if self._queued is not None or self._running is not None:
            raise RuntimeError
    async def queue(self, job: int) -> None:
        await self.require_idle()
        self._queued = job
""",
            11,
        ),
        (
            """\
    def queue(self, job: int) -> None:
        busy = self._queued is not None or self._running is not None
        available = job and not busy
        if available:
            self._queued = job
""",
            11,
        ),
        (
            """\
    def queue(self, job: int) -> None:
        if self._queued is not None or self._running is not None:
            return
        self.install(job)
    def install(self, job: int) -> None:
        self.add(job)
    def add(self, job: int) -> None:
        self._queued = job
""",
            11,
        ),
        (
            """\
    @property
    def busy(self) -> bool:
        return self._queued is not None or self._running is not None
    def require_idle(self) -> None:
        if self.busy:
            raise RuntimeError
    def queue(self, job: int) -> None:
        self.require_idle()
        self._queued = job
""",
            12,
        ),
        (
            """\
    def queue(self, job: int) -> None:
        if self._queued is not None or self._running is not None:
            return
        self.job = job
    @property
    def job(self) -> int | None:
        return self._queued
    @job.setter
    def job(self, job: int) -> None:
        self._queued = job
""",
            11,
        ),
        (
            """\
    def queue(self, job: int) -> None:
        match job:
            case _ if self._queued is not None or self._running is not None:
                return
            case _:
                self._queued = job
""",
            12,
        ),
        (
            """\
    def queue(self, job: int) -> None:
        self._queued = self._queued if self._queued is not None or self._running is not None else job
""",
            11,
        ),
        (
            """\
    def queue(self, job: int) -> bool:
        return not (self._queued is not None or self._running is not None) and self.add(job)
    def add(self, job: int) -> bool:
        self._queued = job
        return True
""",
            11,
        ),
        (
            """\
    def queue(self, job: int) -> None:
        match self._queued is not None or self._running is not None:
            case False:
                self._queued = job
""",
            11,
        ),
        (
            """\
    def busy(self) -> bool:
        return self._queued is not None or self._running is not None
    def available(self) -> bool:
        return not self.busy()
    def queue(self, jobs: list[int]) -> None:
        while jobs and self.available():
            self._queued = jobs.pop()
""",
            11,
        ),
        (
            """\
    def checked(self, job: int) -> int:
        if not (self._queued is not None or self._running is not None):
            return job
        raise RuntimeError
    def queue(self, job: int) -> None:
        self.add(self.checked(job))
    def add(self, job: int) -> None:
        self._queued = job
""",
            11,
        ),
        (
            """\
    def idle(self) -> bool:
        return not (self._queued is not None or self._running is not None)
    async def queue(self, job: int) -> None:
        await self.condition.wait_for(self.idle)
        self._queued = job
""",
            11,
        ),
        (
            """\
    def queue(self, job: int) -> None:
        if self._queued is not None or self._running is not None:
            if job:
                return
            else:
                raise ValueError
        self._queued = job
""",
            11,
        ),
        (
            """\
    def checked(self, job: int) -> int:
        if self._queued is not None or self._running is not None:
            raise ValueError
        return job
    def queue(self, job: int) -> None:
        value = self.checked(job)
        self._queued = value
""",
            11,
        ),
    ],
    ids=[
        "exit",
        "wait",
        "predicate",
        "property",
        "raising-helper",
        "local",
        "writer-helper",
        "property-in-helper",
        "setter",
        "match",
        "conditional",
        "short-circuit",
        "subject",
        "predicate-chain",
        "checked",
        "callback",
        "nested-exit",
        "checked-local",
    ],
)
def test_reports_occupancy_guards_without_swap_or_elif(tmp_path: Path, entry: str, line: int) -> None:
    assert _lines(tmp_path, _RUNNER + entry) == [line]


def test_conditional_assignments_are_not_independent_setters(tmp_path: Path) -> None:
    body = """\
class Runner:
    def __init__(self) -> None:
        self._queued = self._running = None
    def queue(self, job: int) -> None:
        self._queued = self._queued if self._queued is not None or self._running is not None else job
    def start(self, pid: int) -> None:
        self._running = self._running if self._queued is not None or self._running is not None else pid
    def reset(self) -> None:
        self._queued = self._running = None
"""
    assert _lines(tmp_path, body) == [5]


def test_reports_guard_for_a_third_slot(tmp_path: Path) -> None:
    body = """\
class Runner:
    def __init__(self) -> None:
        self._queued = self._running = self._paused = None
    def queue(self, job: int) -> None:
        if self._running is None and self._paused is None:
            self._queued = job
    def run(self, job: int) -> None:
        if self._queued is None and self._paused is None:
            self._running = job
    def pause(self, job: int) -> None:
        if self._queued is not None or self._running is not None or self._paused is not None:
            return
        self._paused = job
    def reset(self) -> None:
        self._queued = self._running = self._paused = None
"""
    assert _lines(tmp_path, body) == [11]


def test_preserves_first_read_and_order_only_for_the_confirmed_pair(tmp_path: Path) -> None:
    path = tmp_path / "lifecycle.py"
    path.write_text(
        """\
class Runner:
    def __init__(self) -> None:
        self._low = self._high = self._queued = self._running = None
    def set_bounds(self, low: int, high: int) -> None:
        self._low, self._high = low, high
    def reset(self) -> None:
        self._low = self._high = self._queued = self._running = None
    def constrained(self) -> bool:
        return self._low is not None or self._high is not None
    def busy(self) -> bool:
        return self._running is not None or self._queued is not None
    def queue(self, job: int) -> None:
        if self._running is None:
            self._queued = job
    def start(self, pid: int) -> None:
        self._queued = None
        self._running = pid
""",
        encoding="utf-8",
    )
    (finding,) = analyze([PreferExplicitStateUnion.id], [path])
    assert finding.line == 11
    assert "(`self._running`, `self._queued`)" in finding.message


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
