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
        (
            "class HedgedStream:\n"
            "    def __init__(self) -> None:\n"
            "        self._main: object | None = None\n"
            "        self._answered = False\n"
            "    def start(self, stream: object) -> None:\n"
            "        self._main = stream\n"
            "    def mark_answered(self) -> None:\n"
            "        self._answered = True\n"
            "    def needs_hedge(self) -> bool:\n"
            "        return self._main is not None and not self._answered\n"
        ),
        (
            "class ModelRunner:\n"
            "    def __init__(self) -> None:\n"
            "        self._loaded: object | None = None\n"
            "        self._closed = False\n"
            "    def load(self, model: object) -> None:\n"
            "        self._loaded = model\n"
            "    def close(self) -> None:\n"
            "        self._closed = True\n"
            "    def run(self) -> object | None:\n"
            "        if self._closed or (loaded := self._loaded) is None:\n"
            "            return None\n"
            "        return loaded\n"
        ),
        (
            "class CuePlayback:\n"
            "    def __init__(self) -> None:\n"
            "        self.handle: object | None = None\n"
            "        self.started = False\n"
            "    def start(self, handle: object) -> None:\n"
            "        self.handle = handle\n"
            "        self.started = True\n"
            "    def is_idle(self) -> bool:\n"
            "        return not self.started or self.handle is None\n"
        ),
        (
            "class ActiveChannel:\n"
            "    def __init__(self) -> None:\n"
            "        self._active = True\n"
            "        self._closed_at: float | None = None\n"
            "    def close(self, when: float) -> None:\n"
            "        self._active = False\n"
            "        self._closed_at = when\n"
            "    def reopen(self) -> None:\n"
            "        self._active = True\n"
            "        self._closed_at = None\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass\n"
            "class MutableState:\n"
            "    closed: bool = False\n"
            "    session: object | None = None\n"
            "    def open(self, s: object) -> None:\n"
            "        self.session = s\n"
            "    def close(self) -> None:\n"
            "        self.closed = True\n"
            "        self.session = None\n"
        ),
        (
            "class ConnectionPool:\n"
            "    def __init__(self) -> None:\n"
            "        self._ready = False\n"
            "        self._conn: object | None = None\n"
            "    def connect(self, conn: object) -> None:\n"
            "        self._conn = conn\n"
            "        self._ready = True\n"
            "    def send(self) -> object | None:\n"
            "        if not self._ready:\n"
            "            return None\n"
            "        assert self._conn is not None\n"
            "        return self._conn\n"
        ),
        (
            "class Closer:\n"
            "    def __init__(self) -> None:\n"
            "        self._closed = False\n"
            "        self._closing_task: object | None = None\n"
            "    def close(self, task: object) -> object:\n"
            "        if self._closing_task is None:\n"
            "            self._closed = True\n"
            "            self._closing_task = task\n"
            "        return self._closing_task\n"
        ),
        (
            "class Starter:\n"
            "    def __init__(self) -> None:\n"
            "        self._started = False\n"
            "        self._worker: object | None = None\n"
            "    def start(self, worker: object) -> None:\n"
            "        if not self._started:\n"
            "            self._started = True\n"
            "            self._worker = worker\n"
        ),
        (
            "class Finalizer:\n"
            "    def __init__(self) -> None:\n"
            "        self._finalized = False\n"
            "        self._result: object | None = None\n"
            "    def finalize(self, summary: object) -> object | None:\n"
            "        if self._finalized:\n"
            "            return self._result\n"
            "        self._finalized = True\n"
            "        self._result = summary\n"
            "        return summary\n"
        ),
        (
            "class Cache:\n"
            "    def __init__(self) -> None:\n"
            "        self._loaded = False\n"
            "        self._value: object | None = None\n"
            "    def load(self, value: object) -> object:\n"
            "        if self._value is not None:\n"
            "            return self._value\n"
            "        self._loaded = True\n"
            "        self._value = value\n"
            "        return value\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._is_fake = False\n"
            "        self._client: object | None = None\n"
            "    def connect(self, host: str | None) -> object:\n"
            "        if self._client is None:\n"
            "            if host is None:\n"
            "                self._client = object()\n"
            "                self._is_fake = True\n"
            "            else:\n"
            "                self._client = host\n"
            "        return self._client\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._done = False\n"
            "        self._error: object | None = None\n"
            "    def finish(self) -> None:\n"
            "        if self._done:\n"
            "            return\n"
            "        try:\n"
            "            print()\n"
            "        except OSError as error:\n"
            "            self._done = True\n"
            "            self._error = error\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._open = False\n"
            "        self._session: object | None = None\n"
            "    def start(self, session: object) -> None:\n"
            "        self._session = session\n"
            "        self._open = True\n"
            "    def usable(self) -> bool:\n"
            "        return bool(self._open and self._session)\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._closed = False\n"
            "        self._session: object | None = None\n"
            "    def start(self, session: object) -> None:\n"
            "        self._session = session\n"
            "    def close(self) -> None:\n"
            "        self._closed = True\n"
            "    def current(self) -> object | None:\n"
            "        if self._closed or not (session := self._session):\n"
            "            return None\n"
            "        return session\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._started = False\n"
            "        self._worker: object | None = None\n"
            "    def start(self, worker: object) -> None:\n"
            "        if not self._worker:\n"
            "            self._started = True\n"
            "            self._worker = worker\n"
        ),
    ],
    ids=[
        "true-clears-nullable",
        "paired-toggle",
        "coupled-guard",
        "commit-clears-deadline",
        "negated-flag-and-guard",
        "de-morgan-or-guard-walrus",
        "negated-flag-or-guard",
        "true-initialized-flag-paired-toggle",
        "mutable-dataclass-with-mutating-methods",
        "sequential-early-return-guard-assert",
        "nested-payload-none-latch",
        "nested-flag-latch",
        "early-exit-flag-latch",
        "early-exit-payload-latch",
        "nested-block-payload-none-latch",
        "nested-block-early-exit-flag-latch",
        "truthy-slot-and-guard",
        "falsy-slot-or-guard-walrus",
        "falsy-slot-latch",
    ],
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
            "@dataclass(frozen=True)\n"
            "class FrozenRecord:\n"
            "    closed: bool = False\n"
            "    session: object | None = None\n"
            "    def is_idle(self) -> bool:\n"
            "        return self.closed or self.session is None\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass\n"
            "class MethodlessRecord:\n"
            "    closed: bool = False\n"
            "    session: object | None = None\n"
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
        (
            "class UnrelatedOrNotNone:\n"
            "    def __init__(self) -> None:\n"
            "        self._fallback = False\n"
            "        self._override: object | None = None\n"
            "    def configure(self, override: object) -> None:\n"
            "        self._fallback = True\n"
            "        self._override = override\n"
            "    def active(self) -> bool:\n"
            "        return self._fallback or self._override is not None\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._failed = False\n"
            "        self._client: object | None = None\n"
            "    def connect(self, host: str | None) -> None:\n"
            "        if self._client is None:\n"
            "            if host is None:\n"
            "                self._failed = True\n"
            "            else:\n"
            "                self._client = host\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._ready = False\n"
            "        self._error: object | None = None\n"
            "    def update(self, error: object) -> None:\n"
            "        self._ready = True\n"
            "        self._error = error\n"
            "    def healthy(self) -> bool:\n"
            "        return self._ready and not self._error\n"
        ),
        (
            "class Machine:\n"
            "    def __init__(self) -> None:\n"
            "        self._fallback = False\n"
            "        self._override: object | None = None\n"
            "    def configure(self, override: object) -> None:\n"
            "        self._fallback = True\n"
            "        self._override = override\n"
            "    def active(self) -> bool:\n"
            "        return bool(self._fallback or self._override)\n"
        ),
        (
            "class Lazy:\n"
            "    def __init__(self, *, lazy: bool) -> None:\n"
            "        if lazy:\n"
            "            self._ok = None\n"
            "        else:\n"
            "            self._ok = False\n"
            "    def accept(self) -> None:\n"
            "        self._ok = True\n"
            "    def update(self, value: object) -> None:\n"
            "        self._ok = value\n"
            "    def usable(self, other: object) -> bool:\n"
            "        return bool(self._ok and other)\n"
        ),
    ],
    ids=[
        "independent-flag-and-cache",
        "immutable-flag",
        "never-populated-slot",
        "frozen-dataclass-skipped",
        "methodless-dataclass-skipped",
        "one-way-populate-without-clear",
        "unrelated-or-with-is-not-none",
        "flag-and-slot-written-in-sibling-branches",
        "falsy-slot-joined-with-and",
        "truthy-slot-joined-with-or",
        "one-attribute-as-both-flag-and-slot",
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


def test_flags_tuple_unpacking_bool_and_slot_reset(tmp_path: Path) -> None:
    body = (
        "class Stream:\n"
        "    def __init__(self) -> None:\n"
        "        self._session: object | None = None\n"
        "        self._closed = False\n"
        "    def open(self, s: object) -> None:\n"
        "        self._session = s\n"
        "    def close(self) -> None:\n"
        "        self._closed, self._session = True, None\n"
    )
    assert _lines(tmp_path, body) == [8]


def test_flags_dataclass_field_defaults_and_reversed_none_guard(tmp_path: Path) -> None:
    body = (
        "from dataclasses import dataclass, field\n\n"
        "@dataclass\n"
        "class Ownership:\n"
        "    _owner: str | None = field(default=None, init=False)\n"
        "    _committed: bool = field(default=False, init=False)\n\n"
        "    def reserve(self, owner: str) -> None:\n"
        "        self._owner = owner\n\n"
        "    def commit(self) -> None:\n"
        "        if None is not self._owner and not self._committed:\n"
        "            self._committed = True\n"
    )
    assert _lines(tmp_path, body) == [12]


def test_flags_explicit_bool_identity_guards_and_latches(tmp_path: Path) -> None:
    body = (
        "class Latch:\n"
        "    def __init__(self) -> None:\n"
        "        self._ready = False\n"
        "        self._value: str | None = None\n"
        "    def initialize(self, value: str) -> None:\n"
        "        if self._ready is False:\n"
        "            self._ready = True\n"
        "            self._value = value\n"
    )
    assert _lines(tmp_path, body) == [6]
    early_exit = (
        "class Guarded:\n"
        "    def __init__(self) -> None:\n"
        "        self._ready = False\n"
        "        self._value: str | None = None\n"
        "    def initialize(self, value: str) -> None:\n"
        "        if True is self._ready:\n"
        "            return\n"
        "        self._ready = True\n"
        "        self._value = value\n"
    )
    assert _lines(tmp_path, early_exit, name="app/guarded.py") == [6]
