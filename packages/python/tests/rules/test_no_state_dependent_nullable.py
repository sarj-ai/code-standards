from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_state_dependent_nullable import NoStateDependentNullable


_ENUM = "from enum import StrEnum\n\nclass Status(StrEnum):\n    QUEUED = 'queued'\n    DONE = 'done'\n    FAILED = 'failed'\n\n"
_HEAD = "from app.calls import Status\n\n"
_TIED = (
    "class Call:\n    def __post_init__(self):\n"
    "        if (self.status is Status.QUEUED) != (self.phone is not None):\n            raise ValueError\n\n"
)


def test_documented_examples() -> None:
    verify_native_rule(NoStateDependentNullable, analyze)


def _lines(root: Path, body: str, *, name: str = "app/store.py") -> list[int]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (root / "app").mkdir(exist_ok=True)
    (root / "app/calls.py").write_text(_ENUM, encoding="utf-8")
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEAD + body, encoding="utf-8")
    return [item.line for item in analyze([NoStateDependentNullable.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        _TIED
        + "def f(call: Call):\n    if call.status is not Status.QUEUED or call.phone is None:\n        raise ValueError\n",
        _TIED + "def f(x):\n    if not isinstance(x, Call) or x.status is not Status.QUEUED or x.phone is None:\n"
        "        raise ValueError\n",
        "def f(call):\n    if call.status in {Status.DONE, Status.FAILED} and call.ended_at is None:\n        raise ValueError\n",
        "def f(call):\n    if call.status == Status.DONE:\n        if call.ended_at is None:\n            raise ValueError\n",
        "def f(call):\n    match call.status:\n        case Status.DONE | Status.FAILED:\n            assert call.ended_at is not None\n",
        "def f(self):\n    if self.run.status is Status.DONE:\n        log()\n        if self.run.result is None:\n            raise ValueError\n",
        _TIED
        + "def f(call: Call):\n    if (call.status != Status.QUEUED\n            or (phone := call.phone) is None):\n"
        "        raise ValueError\n",
        _TIED
        + "def f(call: Call):\n    if Status.QUEUED is not call.status or None is call.phone:\n        raise ValueError\n",
        "def f(call):\n    if call.status in [Status.DONE, Status.FAILED] and None is call.ended_at:\n        raise ValueError\n",
        "def f(call):\n    if call.status in frozenset({Status.DONE, Status.FAILED}):\n        assert None is not call.ended_at\n",
        "def f(call):\n    if Status.DONE == call.status:\n        if None is call.ended_at:\n            raise ValueError\n",
    ],
    ids=[
        "or-chain",
        "or-chain-isinstance",
        "and-chain",
        "nested-if",
        "match-assert",
        "attribute-receiver",
        "walrus",
        "reversed-or-chain-and-none",
        "list-membership-reversed-none",
        "frozenset-membership-reversed-assert",
        "reversed-eq-and-none",
    ],
)
def test_reports_a_presence_check_under_a_state_guard(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "def f(call):\n    if call.status is not Status.DONE or call.ended_at is None:\n        return None\n",
        "def f(call):\n    if call.status is Status.DONE:\n        if call.ended_at is None:\n            return\n",
        "def f(call):\n    if call.status is not Status.DONE or call.status is None:\n        raise ValueError\n",
        "def f(call):\n    if call.status is not Status.QUEUED or call.phone is None:\n        raise ValueError\n",
        (
            "class Call:\n    pass\n\ndef f(call: Call):\n    if call.status is not Status.QUEUED or call.phone is None:\n"
            "        raise ValueError\n"
        ),
        "def f(call, other):\n    if call.status is not Status.DONE or other.ended_at is None:\n        raise ValueError\n",
        "def f(call):\n    if call.status != 'done' or call.ended_at is None:\n        raise ValueError\n",
        "def f(call):\n    if call.status is Status.DONE:\n        call = reload()\n        if call.ended_at is None:\n            raise ValueError\n",
        "def f(call):\n    if call.status is Status.DONE:\n        def g():\n            if call.ended_at is None:\n                raise ValueError\n",
        (
            "from pydantic import model_validator\n\nclass Call:\n    @model_validator(mode='after')\n    def check(self):\n"
            "        if self.status is Status.DONE and self.ended_at is None:\n            raise ValueError\n        return self\n"
        ),
    ],
    ids=[
        "filter",
        "nested-return",
        "same-field",
        "untyped-precondition",
        "untied-precondition",
        "other-receiver",
        "string-state",
        "rebound",
        "nested-scope",
        "validator",
    ],
)
def test_skips_unproven_dependencies(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_skips_tests(tmp_path: Path) -> None:
    body = (
        "def test_f(call):\n    if call.status is not Status.DONE or call.ended_at is None:\n        raise ValueError\n"
    )
    assert _lines(tmp_path, body, name="tests/test_store.py") == []


@pytest.mark.parametrize(
    "body",
    [
        (
            "class Collection:\n"
            "    def __init__(self):\n"
            "        self._phase = Status.QUEUED\n"
            "        self._handle: object | None = None\n"
            "    def confirm(self, handle):\n"
            "        self._phase = Status.DONE\n"
            "        self._handle = handle\n"
            "    @property\n"
            "    def ready(self) -> bool:\n"
            "        return self._phase is Status.DONE and self._handle is not None\n"
        ),
        (
            "from typing import Literal\n\n"
            "class Session:\n"
            "    def __init__(self):\n"
            "        self._phase: Literal['idle', 'active'] = 'idle'\n"
            "        self._token: str | None = None\n"
            "    def activate(self, token: str):\n"
            "        self._phase = 'active'\n"
            "        self._token = token\n"
            "    def use(self):\n"
            "        if self._phase == 'active' and self._token is not None:\n"
            "            return self._token\n"
            "        return None\n"
        ),
        (
            "class Worker:\n"
            "    def __init__(self):\n"
            "        self._phase = Status.QUEUED\n"
            "        self._job: object | None = None\n"
            "    def start(self, job):\n"
            "        self._phase = Status.DONE\n"
            "        self._job = job\n"
            "    def reset(self):\n"
            "        self._phase = Status.QUEUED\n"
            "        self._job = None\n"
        ),
        (
            "class Buffer:\n"
            "    def __init__(self):\n"
            "        self._phase = Status.QUEUED\n"
            "        self._value = ''\n"
            "    def capture(self, value: str):\n"
            "        self._phase = Status.DONE\n"
            "        self._value = value\n"
            "    def clear(self):\n"
            "        self._phase = Status.QUEUED\n"
            "        self._value = ''\n"
        ),
        (
            "from typing import Literal\n\n"
            "class Machine:\n"
            "    def __init__(self):\n"
            "        self._state: Literal['idle', 'running'] = 'idle'\n"
            "        self._handle: object | None = None\n"
            "    def transition(self, handle):\n"
            "        if handle is not None:\n"
            "            self._state = 'running'\n"
            "            self._handle = handle\n"
            "        else:\n"
            "            self._state = 'idle'\n"
            "            self._handle = None\n"
        ),
    ],
    ids=[
        "self-enum-conjunction",
        "self-literal-conjunction",
        "self-enum-transition-reset",
        "self-empty-str-transition-reset",
        "self-literal-transition-reset",
    ],
)
def test_reports_stateful_class_guards_and_resets(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        (
            "class Configurable:\n"
            "    def __init__(self, mode: Status):\n"
            "        self.mode = mode\n"
            "        self._playback: object | None = None\n"
            "    def check(self) -> bool:\n"
            "        return self.mode is Status.DONE and self._playback is not None\n"
        ),
        (
            "class CacheClearing:\n"
            "    def __init__(self):\n"
            "        self._phase = Status.QUEUED\n"
            "        self._cache: object | None = None\n"
            "    def advance(self):\n"
            "        self._phase = Status.DONE\n"
            "        self._cache = None\n"
            "    def fail(self):\n"
            "        self._phase = Status.FAILED\n"
            "        self._cache = None\n"
        ),
        (
            "class UnannotatedStrings:\n"
            "    def __init__(self):\n"
            "        self._reason = ''\n"
            "        self._detail: str | None = None\n"
            "    def set_a(self, detail: str):\n"
            "        self._reason = 'first failure'\n"
            "        self._detail = detail\n"
            "    def set_b(self):\n"
            "        self._reason = 'second failure'\n"
            "        self._detail = None\n"
        ),
        (
            "class SameStatePopulateAndReset:\n"
            "    def __init__(self):\n"
            "        self._phase = Status.QUEUED\n"
            "        self._payload: object | None = None\n"
            "    def fill(self, payload):\n"
            "        self._phase = Status.DONE\n"
            "        self._payload = payload\n"
            "    def wipe_same_state(self):\n"
            "        self._phase = Status.DONE\n"
            "        self._payload = None\n"
        ),
    ],
    ids=[
        "immutable-config-attr",
        "cache-reset-only",
        "unannotated-free-strings",
        "same-state-reset",
    ],
)
def test_skips_stateful_class_near_misses(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


@pytest.mark.parametrize(
    "body",
    [
        (
            "def f(call):\n"
            "    if call.status is not Status.DONE:\n"
            "        return None\n"
            "    if call.ended_at is None:\n"
            "        raise ValueError('missing')\n"
            "    return call.ended_at\n"
        ),
        ("def f(call):\n    if call.status != Status.DONE:\n        return\n    assert call.ended_at is not None\n"),
        (
            "from dataclasses import dataclass\n"
            "from typing import Literal\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class Job:\n"
            "    status: Literal['pending', 'ready']\n"
            "    url: str | None = None\n\n"
            "def link(job: Job) -> str:\n"
            "    if job.status != 'ready':\n"
            "        return ''\n"
            "    if job.url is None:\n"
            "        raise ValueError('missing')\n"
            "    return job.url\n"
        ),
        (
            "from typing import Literal\n"
            "from pydantic import BaseModel\n\n"
            "class Report(BaseModel):\n"
            "    status: Literal['pending', 'ready']\n"
            "    url: str | None = None\n\n"
            "def link(report: Report) -> str:\n"
            "    if report.status == 'ready':\n"
            "        if report.url is None:\n"
            "            raise ValueError('missing')\n"
            "        return report.url\n"
            "    return ''\n"
        ),
    ],
    ids=[
        "early-return-guard-if-raise",
        "early-return-guard-assert",
        "dataclass-literal-guard-clause",
        "pydantic-literal-nested-guard",
    ],
)
def test_reports_guard_clauses_and_literal_model_states(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


def test_skips_untied_sequential_raise_preconditions(tmp_path: Path) -> None:
    body = (
        "class Call:\n"
        "    pass\n\n"
        "def f(call: Call):\n"
        "    if call.status is not Status.QUEUED:\n"
        "        raise ValueError('wrong state')\n"
        "    if call.phone is None:\n"
        "        raise ValueError('missing phone')\n"
    )
    assert _lines(tmp_path, body) == []


@pytest.mark.parametrize(
    "body",
    [
        (
            "from dataclasses import dataclass\n"
            "from typing import Annotated, Literal, Optional\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class Job:\n"
            "    status: Literal['pending', 'ready']\n"
            "    url: Annotated[Optional[str], 'meta'] = None\n\n"
            "def link(job: Optional[Job]) -> str:\n"
            "    if job is None:\n"
            "        return ''\n"
            "    if 'ready' != job.status:\n"
            "        return ''\n"
            "    if None is job.url:\n"
            "        raise ValueError('missing')\n"
            "    return job.url\n"
        ),
        (
            "from typing import Annotated, Literal\n\n"
            "class Session:\n"
            "    def __init__(self):\n"
            "        self._phase: Literal['idle', 'active'] = 'idle'\n"
            "        self._token: Annotated[str | None, 'meta'] = None\n"
            "    def activate(self, token: str):\n"
            "        self._phase = 'active'\n"
            "        self._token = token\n"
            "    def use(self):\n"
            "        if 'active' == self._phase and None is not self._token:\n"
            "            return self._token\n"
            "        return None\n"
        ),
    ],
    ids=["optional-annotated-receiver-reversed-literal", "self-reversed-literal-annotated-nullable"],
)
def test_reports_optional_annotated_and_reversed_literal_guards(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1
