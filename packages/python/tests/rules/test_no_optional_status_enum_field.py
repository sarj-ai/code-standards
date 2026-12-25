from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_optional_status_enum_field import NoOptionalStatusEnumField


_PATH = Path("app/models.py")
_HEAD = (
    "from dataclasses import dataclass\nfrom enum import Enum, StrEnum\nfrom typing import Annotated, NamedTuple, Optional\n"
    "from pydantic import BaseModel, Field\nfrom pydantic_settings import BaseSettings\nfrom app.kinds import RunStatus\n"
    "class Phase(StrEnum):\n    A = 'a'\nclass Mode(Enum):\n    A = 1\nclass Sub(Phase):\n    pass\n"
)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoOptionalStatusEnumField().check(path, source)]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("class A(BaseModel):\n    status: Phase | None = None\n", id="pipe-none"),
        pytest.param("class A(BaseModel):\n    status: Optional[Phase]\n", id="optional-required"),
        pytest.param("class A(BaseModel):\n    status: Phase = None\n", id="default-none"),
        pytest.param("class A(BaseModel):\n    state: Mode | None = None\n", id="state-name"),
        pytest.param("class A(BaseModel):\n    status: 'Phase | None' = None\n", id="quoted"),
        pytest.param("class A(BaseModel):\n    status: Annotated[Phase | None, Field()] = None\n", id="annotated"),
        pytest.param("class A(BaseModel):\n    status: Phase | None = Field(default=None)\n", id="field-default"),
        pytest.param("class A(BaseModel):\n    status: Sub | None = None\n", id="enum-subclass"),
        pytest.param("class A(BaseModel):\n    status: RunStatus | None = None\n", id="imported-status-type"),
        pytest.param("class A(BaseModel):\n    status: Optional[app.kinds.RunStatus] = None\n", id="attribute-type"),
        pytest.param("@dataclass\nclass A:\n    status: Phase | None = None\n", id="dataclass"),
        pytest.param("class A(BaseSettings):\n    status: Phase | None = None\n", id="settings"),
        pytest.param("class A(NamedTuple):\n    status: Phase | None\n", id="named-tuple"),
    ],
)
def test_reports(body: str) -> None:
    found = NoOptionalStatusEnumField().check(_PATH, _HEAD + body)
    assert len(found) == 1
    assert found[0].severity is Severity.ERROR
    assert not found[0].fixes


def test_near_misses(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("required", "class A(BaseModel):\n    status: Phase\n"),
        ("member-default", "class A(BaseModel):\n    status: Phase = Phase.A\n"),
        ("plain-string", "class A(BaseModel):\n    status: str | None = None\n"),
        ("unknown-type", "class A(BaseModel):\n    status: Other | None = None\n"),
        ("other-name", "class A(BaseModel):\n    kind: Phase | None = None\n"),
        ("prefixed-name", "class A(BaseModel):\n    call_status: Phase | None = None\n"),
        ("evidence-model", "class RetryEvidence(BaseModel):\n    status: Phase | None = None\n"),
        ("plural-name", "class A(BaseModel):\n    statuses: Phase | None = None\n"),
        ("private", "class A(BaseModel):\n    _status: Phase | None = None\n"),
        ("plain-class", "class A:\n    status: Phase | None = None\n"),
        ("required-named-tuple", "class A(NamedTuple):\n    status: Phase\n"),
        ("partial-named-tuple", "class CallQuery(NamedTuple):\n    status: Phase | None\n"),
        ("local-non-enum", "class RunStatus:\n    pass\nclass A(BaseModel):\n    status: RunStatus | None = None\n"),
        ("update-model", "class UpdateA(BaseModel):\n    status: Phase | None = None\n"),
        ("filter-model", "class CallFilter(BaseModel):\n    status: Phase | None = None\n"),
        ("suppressed", "class A(BaseModel):\n    status: Phase | None = None  # sarj-noqa: SARJ682 -- wire contract\n"),
    ]:
        with subtests.test(case):
            assert not _lines(_HEAD + body)


def test_deep_union_does_not_recurse() -> None:
    members = " | ".join(["int"] * 3000)
    assert not _lines(_HEAD + f"class A(BaseModel):\n    status: Phase | {members} | None = None\n")


def test_tests_are_excluded() -> None:
    assert not _lines(_HEAD + "class A(BaseModel):\n    status: Phase | None = None\n", Path("tests/test_models.py"))


def test_documented_examples() -> None:
    verify_native_rule(NoOptionalStatusEnumField, analyze)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "from app.kinds import AgentState\nclass A(BaseModel):\n    state: AgentState | None = None\n",
            id="imported-state",
        ),
        pytest.param(
            "FlowState = dict[str, int]\nclass A(BaseModel):\n    state: FlowState | None = None\n", id="dict-alias"
        ),
        pytest.param(
            "FlowStatus = Literal['a']\nclass A(BaseModel):\n    status: FlowStatus | None = None\n", id="literal-alias"
        ),
        pytest.param("class PlayList(BaseModel):\n    status: Phase | None = None\n", id="list-word-is-partial"),
    ],
)
def test_non_enum_names_and_list_models(body: str) -> None:
    assert _lines("from typing import Literal\n" + _HEAD + body) == []


@pytest.mark.parametrize("name", ["Playlist", "Listener", "Checklist"])
def test_names_containing_list_letters_are_inspected(name: str) -> None:
    assert _lines(_HEAD + f"class {name}(BaseModel):\n    status: Phase | None = None\n")


def test_reports_aliased_imported_status_enum() -> None:
    source = (
        "from pydantic import BaseModel\n"
        "from app.kinds import RunStatus as _Current\n"
        "class Job(BaseModel):\n"
        "    status: _Current | None = None\n"
    )
    assert _lines(source) == [4]


def test_reports_enum_subclass_declared_before_base() -> None:
    source = (
        "from __future__ import annotations\n"
        "from enum import StrEnum\n"
        "from pydantic import BaseModel\n"
        "class Sub(Phase):\n"
        "    pass\n"
        "class Phase(StrEnum):\n"
        "    A = 'a'\n"
        "class Job(BaseModel):\n"
        "    status: Sub | None = None\n"
    )
    assert _lines(source) == [9]
