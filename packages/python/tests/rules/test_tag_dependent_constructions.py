from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_state_dependent_nullable import NoStateDependentNullable


_HEADER = """\
import enum
from dataclasses import dataclass, field
from typing import NamedTuple

from pydantic import BaseModel


class Step(enum.StrEnum):
    ADD = "add"
    KEEP = "keep"
    REFUSE = "refuse"


class Other(enum.StrEnum):
    ONE = "one"

"""


def _check(body: str, path: str = "app/routing.py") -> list[str]:
    diagnostics = NoStateDependentNullable().check(Path(path), _HEADER + body)
    assert all(item.severity is Severity.WARNING for item in diagnostics)
    return [item.message for item in diagnostics]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Plan:\n"
            "    route: str\n"
            "    step: Step\n"
            "    added: dict[str, str]\n"
            "    blocker: str | None = None\n"
            "def plan(route: str, blocker: str | None) -> Plan:\n"
            "    if blocker is not None:\n"
            "        return _refuse(route, blocker)\n"
            "    if not route:\n"
            "        return Plan(route, Step.KEEP, {})\n"
            "    return Plan(route, Step.ADD, {route: route})\n"
            "def _refuse(route: str, blocker: str) -> Plan:\n"
            "    return Plan(route, Step.REFUSE, {}, blocker)\n",
            id="state-with-nullable-payload",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Clash:\n"
            "    kind: Step\n"
            "    header: str = ''\n"
            "    names: tuple[str, ...] = ()\n"
            "def clash(header: str, names: tuple[str, ...]) -> Clash:\n"
            "    if not header:\n"
            "        return Clash(Step.REFUSE)\n"
            "    return Clash(Step.ADD, header, names)\n",
            id="kind-with-placeholder-defaults",
        ),
        pytest.param(
            "class Window(NamedTuple):\n"
            "    step: Step\n"
            "    opens_at: int | None\n"
            "def window(now: int, zone: str | None) -> Window:\n"
            "    if zone is None:\n"
            "        return Window(Step.REFUSE, None)\n"
            "    return Window(Step.ADD, now)\n",
            id="named-tuple-required-optional",
        ),
        pytest.param(
            "class Joined(BaseModel):\n"
            "    step: Step\n"
            "    member_id: str | None = None\n"
            "def join(member_id: str, known: bool) -> Joined:\n"
            "    if known:\n"
            "        return Joined(step=Step.KEEP)\n"
            "    return Joined(step=Step.ADD, member_id=member_id)\n",
            id="pydantic-keywords",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Ticket:\n"
            "    step: Step\n"
            "    note: str = field(default='')\n"
            "    @classmethod\n"
            "    def refused(cls, note: str) -> 'Ticket':\n"
            "        return cls(Step.REFUSE, note)\n"
            "    @classmethod\n"
            "    def kept(cls) -> 'Ticket':\n"
            "        return cls(Step.KEEP)\n",
            id="cls-constructions",
        ),
    ],
)
def test_reports_a_field_set_only_for_some_tag_members(body: str) -> None:
    messages = _check(body)

    assert len(messages) == 1
    assert "per tag value" in messages[0]


def test_message_names_the_field_and_its_members() -> None:
    body = (
        "@dataclass(frozen=True)\n"
        "class Result:\n"
        "    step: Step\n"
        "    reason: str | None = None\n"
        "def run(ok: bool) -> Result:\n"
        "    return Result(Step.ADD) if ok else Result(Step.REFUSE, 'no')\n"
    )

    assert _check(body) == [
        (
            "The constructions of `Result` in this module set `reason` only for Step.REFUSE (tag `step`), so the "
            "other tag/field combinations stay representable. Split it into one frozen record per tag value with "
            "that state's fields required, joined by a union."
        )
    ]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Sent:\n"
            "    step: Step\n"
            "    code: int | None = None\n"
            "def send(code: int | None) -> Sent:\n"
            "    if code is None:\n"
            "        return Sent(Step.REFUSE)\n"
            "    if code >= 400:\n"
            "        return Sent(Step.REFUSE, code)\n"
            "    return Sent(Step.ADD, code)\n",
            id="field-passed-and-omitted-for-one-member",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Mapping:\n"
            "    step: Step\n"
            "    code: str | None = None\n"
            "TABLE = {\n"
            "    'a': Mapping(Step.ADD, 'dup'),\n"
            "    'b': Mapping(Step.REFUSE),\n"
            "}\n",
            id="module-level-table",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Result:\n"
            "    step: Step\n"
            "    reason: str | None = None\n"
            "def run(ok: bool, step: Step) -> Result:\n"
            "    return Result(step) if ok else Result(Step.REFUSE, 'no')\n",
            id="tag-not-a-literal-member",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Result:\n"
            "    step: Step | Other\n"
            "    reason: str | None = None\n"
            "def run(ok: bool) -> Result:\n"
            "    return Result(Other.ONE) if ok else Result(Step.REFUSE, 'no')\n",
            id="members-of-two-enums",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Result:\n"
            "    step: Step\n"
            "    reason: str | None = None\n"
            "def run() -> Result:\n"
            "    return Result(Step.REFUSE, 'no')\n",
            id="one-construction",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Result:\n"
            "    step: Step\n"
            "    reason: str | None = None\n"
            "def run(ok: bool, extra: dict[str, str]) -> Result:\n"
            "    return Result(Step.ADD, **extra) if ok else Result(Step.REFUSE, 'no')\n",
            id="unpacked-keywords",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Base:\n"
            "    origin: str = ''\n"
            "@dataclass(frozen=True)\n"
            "class Result(Base):\n"
            "    step: Step = Step.ADD\n"
            "    reason: str | None = None\n"
            "def run(ok: bool) -> Result:\n"
            "    return Result('x', Step.ADD) if ok else Result('y', Step.REFUSE, 'no')\n",
            id="positional-with-inherited-fields",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Added:\n"
            "    route: str\n"
            "@dataclass(frozen=True)\n"
            "class Refused:\n"
            "    reason: str\n"
            "def run(ok: bool) -> Added | Refused:\n"
            "    return Added('r') if ok else Refused('no')\n",
            id="record-per-state",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Result:  # sarj-noqa: SARJ796 -- legacy\n"
            "    step: Step\n"
            "    reason: str | None = None\n"
            "def run(ok: bool) -> Result:\n"
            "    return Result(Step.ADD) if ok else Result(Step.REFUSE, 'no')\n",
            id="suppressed",
        ),
        pytest.param(
            "class Plain:\n"
            "    def __init__(self, step: Step, reason: str | None = None) -> None:\n"
            "        self.step, self.reason = step, reason\n"
            "def run(ok: bool) -> Plain:\n"
            "    return Plain(Step.ADD) if ok else Plain(Step.REFUSE, 'no')\n",
            id="not-a-record",
        ),
    ],
)
def test_stays_silent(body: str) -> None:
    assert _check(body) == []


def test_skips_tests() -> None:
    body = (
        "@dataclass(frozen=True)\n"
        "class Result:\n"
        "    step: Step\n"
        "    reason: str | None = None\n"
        "def run(ok: bool) -> Result:\n"
        "    return Result(Step.ADD) if ok else Result(Step.REFUSE, 'no')\n"
    )

    assert _check(body, path="tests/test_routing.py") == []
