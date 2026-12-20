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


_LATCHED_UPLOAD = (
    "from dataclasses import dataclass\n\n"
    "@dataclass(slots=True)\n"
    "class _UploadProgress:\n"
    "    sink: object\n"
    "    opened: bool = False\n"
    "    finished: bool = False\n"
    "    def __call__(self, chunk: dict[str, object]) -> None:\n"
    "        if chunk['kind'] == 'open':\n"
    "            self.opened = True\n"
    "        if chunk['kind'] == 'last':\n"
    "            self.finished = True\n\n"
    "def upload(sink: object) -> str:\n"
    "    progress = _UploadProgress(sink)\n"
    "    if progress.finished:\n"
    "        return 'done'\n"
    "    return 'partial' if progress.opened else 'retry'\n"
)


def test_reports_event_latches_read_through_an_instance_at_warning(tmp_path: Path) -> None:
    path = tmp_path / "app/upload.py"
    path.parent.mkdir(parents=True)
    path.write_text(_LATCHED_UPLOAD, encoding="utf-8")
    [diagnostic] = analyze([NoBooleanStateSoup.id], [path])
    assert (diagnostic.line, diagnostic.severity) == (4, "warning")
    assert "`self.finished`, `self.opened`" in diagnostic.message
    assert "`upload`" in diagnostic.message


def test_reports_event_latches_guarded_inside_the_class(tmp_path: Path) -> None:
    body = (
        "class Handshake:\n"
        "    def __init__(self) -> None:\n"
        "        self._greeted = False\n"
        "        self._acked = False\n"
        "    def on_message(self, kind: str) -> None:\n"
        "        match kind:\n"
        "            case 'hello':\n"
        "                self._greeted = True\n"
        "            case _:\n"
        "                self._acked = True\n"
        "    def ready(self) -> bool:\n"
        "        return self._greeted and not self._acked\n"
    )
    assert _lines(tmp_path, body) == [1]


_PAIRED_AUDIO = """\
class Audio:
    def __init__(self) -> None:
        self._ended: bool = False
        self._failed: bool = False

    async def finish(self, *, failed: bool = False) -> None:
        async with self._changed:
            self._ended = True
            self._failed = failed
            self._changed.notify_all()

    async def playable(self) -> bool:
        async with self._changed:
            await self._changed.wait_for(lambda: self._frames or self._ended)
            return bool(self._frames) and not self._failed
"""


def test_reports_paired_transition_read_by_a_waiting_consumer(tmp_path: Path) -> None:
    path = tmp_path / "audio.py"
    path.write_text(_PAIRED_AUDIO, encoding="utf-8")

    [diagnostic] = analyze([NoBooleanStateSoup.id], [path])

    assert (diagnostic.line, diagnostic.severity) == (1, "warning")
    assert "`self._ended`, `self._failed`" in diagnostic.message
    assert "`finish`" in diagnostic.message
    assert "`playable`" in diagnostic.message


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("failed: bool = False", "failed = False"),
        ("self._ended = True", "failed = None\n            self._ended = True"),
        ("self._ended = True", "self._ended = False\n            self._ended = True"),
        ("self._failed = failed", "self._failed = failed\n            del self._ended"),
        ("self._failed = failed", "self._failed = failed\n            self._ended |= True"),
        ("self._failed = failed", "self._failed = failed\n            alias = self\n            alias._ended = False"),
        ("self._failed = failed", "self._failed = failed\n            self.__dict__['_ended'] = False"),
        ("self._failed = failed", "self._failed = failed\n            self._ended, _ = values()"),
        ("self._failed = failed", "self._failed = failed\n            if failed:\n                self._ended = False"),
        ("self._failed = failed", "self._changed.notify_all()\n            self._failed = failed"),
        ("or self._ended", ""),
        ("and not self._failed", ""),
        ("class Audio:", "class Audio(Parent):"),
    ],
    ids=[
        "untyped-parameter",
        "rebound-parameter",
        "reset",
        "deleted-flag",
        "augmented-write",
        "alias-write",
        "dynamic-write",
        "unknown-unpacking",
        "independent-write",
        "nonconsecutive-writes",
        "unread-first-flag",
        "unread-second-flag",
        "inherited-layout",
    ],
)
def test_skips_unproven_paired_transitions(tmp_path: Path, old: str, new: str) -> None:
    assert _lines(tmp_path, _PAIRED_AUDIO.replace(old, new)) == []


def test_existing_latch_diagnostic_takes_precedence_over_paired_transition(tmp_path: Path) -> None:
    body = (
        _PAIRED_AUDIO.replace(
            "        self._ended: bool = False",
            "        self._started = False\n        self._heard = False\n        self._ended: bool = False",
        )
        + """
    def record(self, started: bool, heard: bool) -> None:
        if started:
            self._started = True
        if heard:
            self._heard = True

    def active(self) -> bool:
        return self._started and not self._heard
"""
    )
    path = tmp_path / "audio.py"
    path.write_text(body, encoding="utf-8")

    [diagnostic] = analyze([NoBooleanStateSoup.id], [path])

    assert diagnostic.severity == "warning"
    assert "latches 3 boolean flags" in diagnostic.message
    assert "`active`" in diagnostic.message


@pytest.mark.parametrize(
    "body",
    [
        (
            "from dataclasses import dataclass\n"
            "from typing import Literal\n\n"
            "@dataclass(slots=True)\n"
            "class _UploadProgress:\n"
            "    sink: object\n"
            "    phase: Literal['waiting', 'opened', 'finished'] = 'waiting'\n"
            "    def __call__(self, chunk: dict[str, object]) -> None:\n"
            "        if chunk['kind'] == 'open':\n"
            "            self.phase = 'opened'\n"
            "        if chunk['kind'] == 'last':\n"
            "            self.phase = 'finished'\n\n"
            "def upload(sink: object) -> str:\n"
            "    progress = _UploadProgress(sink)\n"
            "    match progress.phase:\n"
            "        case 'finished':\n"
            "            return 'done'\n"
            "        case 'opened':\n"
            "            return 'partial'\n"
            "        case 'waiting':\n"
            "            return 'retry'\n"
        ),
        (
            "class Cursor:\n"
            "    def __init__(self) -> None:\n"
            "        self.dirty = False\n"
            "        self.seen = False\n"
            "    def write(self, flush: bool) -> None:\n"
            "        if flush:\n"
            "            self.dirty = False\n"
            "        else:\n"
            "            self.dirty = True\n"
            "        if not flush:\n"
            "            self.seen = True\n"
            "    def pending(self) -> bool:\n"
            "        return self.dirty and self.seen\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass\n"
            "class Probe:\n"
            "    opened: bool = False\n"
            "    finished: bool = False\n"
            "    def __call__(self, kind: str) -> None:\n"
            "        if kind == 'open':\n"
            "            self.opened = True\n"
            "        if kind == 'last':\n"
            "            self.finished = True\n\n"
            "def opened(kind: str) -> bool:\n"
            "    probe = Probe()\n"
            "    probe(kind)\n"
            "    return probe.opened\n\n"
            "def finished(kind: str) -> str:\n"
            "    probe = Probe()\n"
            "    probe(kind)\n"
            "    return 'yes' if probe.finished else 'no'\n"
        ),
        (
            "from pydantic import BaseModel\n\n"
            "class Session(BaseModel):\n"
            "    mfa_required: bool = False\n"
            "    second_factor_verified: bool = False\n"
            "    def blocked(self) -> bool:\n"
            "        return self.mfa_required and not self.second_factor_verified\n"
        ),
        (
            "import ast\n\n"
            "class _Calls(ast.NodeVisitor):\n"
            "    def __init__(self) -> None:\n"
            "        self.found = False\n"
            "        self.rebound = False\n"
            "    def visit_Name(self, node: ast.Name) -> None:\n"
            "        if isinstance(node.ctx, ast.Store):\n"
            "            self.rebound = True\n"
            "    def visit_Call(self, node: ast.Call) -> None:\n"
            "        if isinstance(node.func, ast.Attribute):\n"
            "            self.found = True\n\n"
            "def reaches(body: list[ast.stmt]) -> bool:\n"
            "    calls = _Calls()\n"
            "    for statement in body:\n"
            "        calls.visit(statement)\n"
            "    return calls.found and not calls.rebound\n"
        ),
        (
            "class Gate:\n"
            "    def __init__(self) -> None:\n"
            "        self._opened = False\n"
            "        self._used = False\n"
            "    def open(self) -> None:\n"
            "        if not self._opened:\n"
            "            self._opened = True\n"
            "    def use(self) -> None:\n"
            "        if not self._used:\n"
            "            self._used = True\n"
        ),
    ],
    ids=[
        "single-phase-field",
        "flag-reset-to-false",
        "latches-read-in-separate-functions",
        "pydantic-model-skipped",
        "ast-visitor-facts",
        "latches-never-read-together",
    ],
)
def test_skips_independent_or_explicit_progress(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_flags_mutable_dataclass_using_field_defaults(tmp_path: Path) -> None:
    body = (
        "from dataclasses import dataclass, field\n\n"
        "@dataclass\n"
        "class CuePlayback:\n"
        "    _started: bool = field(default=False, init=False)\n"
        "    _cancelled: bool = field(default=False, init=False)\n"
        "    _released: bool = field(default=False, init=False)\n\n"
        "    def mark_started(self) -> None:\n"
        "        if not self._started and not self._cancelled:\n"
        "            self._started = True\n\n"
        "    def release(self) -> None:\n"
        "        if not self._started and not self._released:\n"
        "            self._released = True\n\n"
        "    def stop(self) -> None:\n"
        "        self._cancelled = True\n"
        "        self.release()\n"
    )
    assert _lines(tmp_path, body) == [4]
