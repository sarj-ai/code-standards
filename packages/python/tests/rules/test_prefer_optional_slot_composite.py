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


def test_reports_slots_set_and_cleared_together_without_a_joint_check() -> None:
    release = (
        "        if self._pool is not None:\n            await self._pool.close()\n"
        "        self._pool = None\n        self._registry = None\n"
    )
    assert _lines(_SESSION.format(take=_TAKE_BOTH, release=release)) == [7]


def test_reports_three_slots_reset_with_an_unrelated_slot() -> None:
    source = (
        "class Turn:\n"
        "    def __init__(self) -> None:\n"
        "        self._gap: float | None = None\n"
        "        self._raw_gap: float | None = None\n"
        "        self._held: float | None = None\n"
        "        self._first_token: float | None = None\n\n"
        "    def set_gap(self, raw: float, held: float) -> None:\n"
        "        self._raw_gap = raw\n"
        "        self._held = held\n"
        "        self._gap = raw - held\n\n"
        "    def set_first_token(self, value: float) -> None:\n"
        "        self._first_token = value\n\n"
        "    def take(self) -> float | None:\n"
        "        if self._gap is None or self._first_token is None:\n"
        "            return None\n"
        "        total = self._gap + self._first_token\n"
        "        self._gap = None\n"
        "        self._raw_gap = None\n"
        "        self._held = None\n"
        "        self._first_token = None\n"
        "        return total\n"
    )
    assert _lines(source) == [9]


@pytest.mark.parametrize(
    "release",
    [
        pytest.param("        self._pool = None\n", id="one-cleared"),
        pytest.param(
            "        self._pool = None\n    def drop(self) -> None:\n        self._registry = None\n",
            id="cleared-in-different-methods",
        ),
    ],
)
def test_ignores_slots_not_cleared_as_a_unit(release: str) -> None:
    assert _lines(_SESSION.format(take=_TAKE_BOTH, release=release)) == []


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


_BUFFER = (
    "class Buffer:\n"
    "    def __init__(self) -> None:\n"
    "        self._items: list[str] = []\n"
    "        self._spilled = False\n"
    "        self._spilled_count = 0\n\n"
    "    def spill(self) -> None:\n"
    "{spill}"
    "    def reset(self) -> None:\n"
    "{reset}"
    "    def size(self) -> int:\n"
    "{size}"
)
_SPILL = "        self._spilled_count = len(self._items)\n        self._items.clear()\n        self._spilled = True\n\n"
_RESET = "        self._spilled = False\n        self._spilled_count = 0\n\n"
_GUARDED_SIZE = "        return self._spilled_count if self._spilled else len(self._items)\n"


def test_reports_a_flag_set_and_cleared_with_its_payload() -> None:
    assert _lines(_BUFFER.format(spill=_SPILL, reset=_RESET, size=_GUARDED_SIZE)) == [17]


@pytest.mark.parametrize(
    "size",
    [
        pytest.param("        if self._spilled:\n            return self._spilled_count\n        return 0\n", id="if"),
        pytest.param("        return int(not self._spilled or self._spilled_count > 0)\n", id="bool-chain"),
    ],
)
def test_reports_other_guarded_reads(size: str) -> None:
    assert _lines(_BUFFER.format(spill=_SPILL, reset=_RESET, size=size)) == [17]


def test_reports_a_flag_beside_an_optional_dependency_with_augmented_updates() -> None:
    source = (
        "class Denoiser:\n"
        "    def __init__(self) -> None:\n"
        "        self._engine: Engine | None = None\n"
        "        self._ready = False\n"
        "        self._frames = 0\n\n"
        "    def start(self) -> None:\n"
        "        self._engine = Engine()\n"
        "        self._ready = True\n\n"
        "    def push(self, frame: bytes) -> bytes:\n"
        "        self._frames += 1\n"
        "        if not self._ready or self._engine is None:\n"
        "            return frame\n"
        "        return self._engine.run(frame)\n\n"
        "    def stop(self) -> None:\n"
        "        self._engine = None\n"
        "        self._ready = False\n"
    )
    assert _lines(source) == [13]


@pytest.mark.parametrize(
    ("spill", "reset", "size"),
    [
        pytest.param(_SPILL, "        self._spilled = False\n\n", _GUARDED_SIZE, id="flag-cleared-alone"),
        pytest.param(
            _SPILL + "    def note(self) -> None:\n        self._spilled = True\n\n",
            _RESET,
            _GUARDED_SIZE,
            id="flag-set-alone",
        ),
        pytest.param(
            "        self._spilled_count = len(self._items)\n        self._spilled = len(self._items) > 9\n\n",
            _RESET,
            _GUARDED_SIZE,
            id="flag-computed",
        ),
        pytest.param(
            "        self._spilled_count = 0\n        self._spilled = True\n\n",
            _RESET,
            _GUARDED_SIZE,
            id="set-to-placeholder",
        ),
        pytest.param(_SPILL, _RESET, "        return len(self._items)\n", id="no-guarded-read"),
    ],
)
def test_ignores_a_flag_that_is_not_its_payload_presence(spill: str, reset: str, size: str) -> None:
    assert _lines(_BUFFER.format(spill=spill, reset=reset, size=size)) == []


@pytest.mark.parametrize(
    ("value", "returns", "lines"),
    [
        pytest.param("self._load()", "Model | None", [], id="optional-method"),
        pytest.param("await self._load()", "Optional[Model]", [], id="awaited-optional-method"),
        pytest.param("self._load() if self._path else None", "Model", [], id="none-branch"),
        pytest.param("self._load()", "Model", [10], id="required-method"),
    ],
)
def test_keeps_a_loaded_flag_whose_value_may_be_none(value: str, returns: str, lines: list[int]) -> None:
    source = (
        "from typing import Optional\n\n"
        "class Detector:\n"
        "    def __init__(self, path: str) -> None:\n"
        "        self._path = path\n"
        "        self._model: Model | None = None\n"
        "        self._loaded = False\n\n"
        "    async def get(self) -> Model | None:\n"
        "        if self._loaded:\n"
        "            return self._model\n"
        f"        self._model = {value}\n"
        "        self._loaded = True\n"
        "        return self._model\n\n"
        f"    def _load(self) -> {returns}:\n"
        "        return load(self._path)\n"
    )
    assert _lines(source) == lines


@pytest.mark.parametrize(
    ("annotation", "guard", "lines"),
    [
        pytest.param("float | None", "", [], id="nullable"),
        pytest.param("float | None", "        if at is None:\n            return\n", [14], id="nullable-but-checked"),
        pytest.param("float", "", [12], id="required"),
    ],
)
def test_keeps_a_flag_beside_an_unchecked_nullable_parameter(annotation: str, guard: str, lines: list[int]) -> None:
    source = (
        "class Turn:\n"
        "    def __init__(self) -> None:\n"
        "        self._speaking = False\n"
        "        self._started_at: float | None = None\n\n"
        f"    def open(self, at: {annotation}) -> None:\n"
        f"{guard}"
        "        self._speaking = True\n"
        "        self._started_at = at\n\n"
        "    def close(self) -> float | None:\n"
        "        self.log()\n"
        "        started = self._started_at if self._speaking else None\n"
        "        self._speaking = False\n"
        "        self._started_at = None\n"
        "        return started\n"
    )
    assert _lines(source) == lines


def test_ignores_a_queued_flag_reset_before_its_handle() -> None:
    source = (
        "class Player:\n"
        "    def __init__(self) -> None:\n"
        "        self._handle: Handle | None = None\n"
        "        self._queued = False\n\n"
        "    def play(self, handle: Handle) -> None:\n"
        "        self._queued = False\n"
        "        if handle.ready:\n"
        "            self._handle = handle\n"
        "            self._queued = True\n\n"
        "    def done(self, handle: Handle) -> None:\n"
        "        if self._handle is handle:\n"
        "            self._handle = None\n\n"
        "    def stop(self) -> None:\n"
        "        if self._queued and self._handle is not None:\n"
        "            self._handle.interrupt()\n"
    )
    assert _lines(source) == []


_PAGES = (
    "async def walk(store: Store) -> list[Row]:\n"
    "    after_at: datetime | None = None\n"
    "    after_id: str | None = None\n"
    "    rows: list[Row] = []\n"
    "    while True:\n"
    "        if {check}:\n"
    "            page = await store.page(after=(after_at, after_id))\n"
    "        else:\n"
    "            page = await store.page()\n"
    "        if not page:\n"
    "            return rows\n"
    "        rows.extend(page)\n"
    "{advance}"
)
_ADVANCE = "        after_at = page[-1].created_at\n        after_id = page[-1].id\n"


@pytest.mark.parametrize(
    "check",
    [
        pytest.param("after_at is not None and after_id is not None", id="and-chain"),
        pytest.param("not (after_at is None or after_id is None)", id="or-chain"),
        pytest.param("after_at is None or (after_id is not None and after_id < limit)", id="nested-and-chain"),
        pytest.param("after_at is not None and (after_id is None or after_id < limit)", id="nested-or-chain"),
    ],
)
def test_reports_locals_assigned_together_and_checked_together(check: str) -> None:
    assert _lines(_PAGES.format(check=check, advance=_ADVANCE)) == [6]


def test_reports_a_value_and_its_companion_set_in_one_branch() -> None:
    source = (
        "def switch(self, language: str) -> None:\n"
        "    dropped: Held | None = None\n"
        "    dropped_active: bool | None = None\n"
        "    if self.holds():\n"
        "        dropped = self.held\n"
        "        dropped_active = self.active()\n"
        "    self.use(language)\n"
        "    if dropped is not None and dropped_active is not None:\n"
        "        self.log(dropped, active=dropped_active)\n"
    )
    assert _lines(source) == [8]


@pytest.mark.parametrize(
    ("returns", "lines"), [pytest.param("bool | None", [], id="optional"), pytest.param("bool", [8], id="required")]
)
def test_ignores_a_local_whose_value_may_be_none(returns: str, lines: list[int]) -> None:
    source = (
        "class Holder:\n"
        "    def switch(self) -> None:\n"
        "        dropped: Held | None = None\n"
        "        active: bool | None = None\n"
        "        if self.holds():\n"
        "            dropped = self.held\n"
        "            active = self._active()\n"
        "        if dropped is not None and active is not None:\n"
        "            self.log(dropped, active=active)\n"
        "        if dropped is not None:\n"
        "            self.restore(dropped)\n\n"
        f"    def _active(self) -> {returns}:\n"
        "        return self.flags.active\n"
    )
    assert _lines(source) == lines


@pytest.mark.parametrize(
    ("check", "advance"),
    [
        pytest.param(
            "after_at is not None and after_id is not None",
            "        after_at = page[-1].created_at\n        if page[-1].id:\n            after_id = page[-1].id\n",
            id="assigned-in-different-blocks",
        ),
        pytest.param(
            "after_at is not None and after_id is not None",
            "        after_at, after_id = page[-1].created_at, page[-1].id\n",
            id="tuple-unpacking",
        ),
        pytest.param(
            "after_at is not None and after_id is not None",
            _ADVANCE + "        after_id = None\n",
            id="cleared-alone",
        ),
        pytest.param("after_at is not None", _ADVANCE, id="no-joint-check"),
        pytest.param("after_at is not None or after_id is not None", _ADVANCE, id="or-chain-of-present-checks"),
        pytest.param(
            "(after_at is not None and fresh) or (after_id is not None and stale)", _ADVANCE, id="separate-alternatives"
        ),
        pytest.param(
            "after_at is not None and after_id is not None",
            "        after_at = page[-1].created_at\n",
            id="one-assigned",
        ),
    ],
)
def test_ignores_locals_that_are_not_one_value(check: str, advance: str) -> None:
    assert _lines(_PAGES.format(check=check, advance=advance)) == []


def test_ignores_parameters_and_loop_bound_locals() -> None:
    source = (
        "def first(rows: list[Row], start: int | None = None, end: int | None = None) -> Row | None:\n"
        "    start = None\n"
        "    end = None\n"
        "    found: Row | None = None\n"
        "    index: int | None = None\n"
        "    for index, row in enumerate(rows):\n"
        "        found = row\n"
        "    if start is not None and end is not None:\n"
        "        return None\n"
        "    return found if found is not None and index is not None else None\n"
    )
    assert _lines(source) == []


def test_ignores_locals_in_tests_and_suppressed_functions() -> None:
    source = _PAGES.format(check="after_at is not None and after_id is not None", advance=_ADVANCE)
    assert _lines(source, Path("tests/test_walk.py")) == []
    suppressed = source.replace(
        "after_id is not None:\n", "after_id is not None:  # sarj-noqa: SARJ626 -- the API takes both\n"
    )
    assert _lines(suppressed) == []
