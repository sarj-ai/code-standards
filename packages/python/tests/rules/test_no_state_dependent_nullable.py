from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_state_dependent_nullable import NoStateDependentNullable


_ENUM = "from enum import StrEnum\n\nclass Status(StrEnum):\n    QUEUED = 'queued'\n    DONE = 'done'\n    FAILED = 'failed'\n\n"
_HEAD = "from app.calls import Status\n\n"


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
        "def f(call):\n    if call.status is not Status.QUEUED or call.phone is None:\n        raise ValueError\n",
        "def f(call):\n    if call.status in {Status.DONE, Status.FAILED} and call.ended_at is None:\n        raise ValueError\n",
        "def f(call):\n    if call.status == Status.DONE:\n        if call.ended_at is None:\n            raise ValueError\n",
        "def f(call):\n    match call.status:\n        case Status.DONE | Status.FAILED:\n            assert call.ended_at is not None\n",
        "def f(self):\n    if self.run.status is Status.DONE:\n        log()\n        if self.run.result is None:\n            raise ValueError\n",
        "def f(call):\n    if (call.status != Status.QUEUED\n            or (phone := call.phone) is None):\n        raise ValueError\n",
    ],
    ids=["or-chain", "and-chain", "nested-if", "match-assert", "attribute-receiver", "walrus"],
)
def test_reports_a_presence_check_under_a_state_guard(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "def f(call):\n    if call.status is not Status.DONE or call.ended_at is None:\n        return None\n",
        "def f(call):\n    if call.status is Status.DONE:\n        if call.ended_at is None:\n            return\n",
        "def f(call):\n    if call.status is not Status.DONE or call.status is None:\n        raise ValueError\n",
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
