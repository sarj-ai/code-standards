from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_request_model_length_bounds import RequireRequestModelLengthBounds


_PATH = Path("app/reports.py")
_HEADER = (
    "from typing import Annotated, Optional\n"
    "import annotated_types\n"
    "import pydantic\n"
    "from fastapi import APIRouter, Body, Depends, Header\n"
    "from pydantic import BaseModel, Field, StringConstraints\n"
    "router = APIRouter()\n"
)
_ROUTE = "@router.post('/reports')\ndef create(body: Payload) -> None: ...\n"


def _check(model: str, route: str = _ROUTE) -> list[str]:
    return [issue.message for issue in RequireRequestModelLengthBounds().check(_PATH, _HEADER + model + route)]


@pytest.mark.parametrize(
    ("field", "missing"),
    [
        pytest.param("name: str", "min_length or max_length", id="bare-string"),
        pytest.param("tags: list[str]", "min_length or max_length", id="bare-list"),
        pytest.param("name: str = Field(min_length=1)", "max_length", id="min-only"),
        pytest.param("name: Optional[str] = Field(None, max_length=9)", "min_length", id="optional-max-only"),
        pytest.param("name: str = ''", "max_length", id="empty-default-needs-max"),
        pytest.param("ids: set[int] = Field(default_factory=set)", "max_length", id="empty-factory-needs-max"),
        pytest.param(
            "name: Annotated[str, StringConstraints(min_length=1)] | None = None", "max_length", id="annotated-union"
        ),
        pytest.param("name: 'str | None' = None", "min_length or max_length", id="string-annotation"),
        pytest.param("name: constr(min_length=1)", "max_length", id="constr-min-only"),
        pytest.param("tags: pydantic.conlist(str, max_length=5)", "min_length", id="conlist-max-only"),
        pytest.param("ids: Sequence[int]", "min_length or max_length", id="sequence"),
        pytest.param("ids: frozenset[int]", "min_length or max_length", id="frozenset"),
        pytest.param("name: str = Field(pattern=r'^[^\\x00]*$')", "min_length or max_length", id="unbounded-pattern"),
        pytest.param("name: str = Field(pattern=NO_NUL)", "min_length or max_length", id="pattern-by-name"),
    ],
)
def test_reports_unbounded_fields(field: str, missing: str) -> None:
    messages = _check(f"class Payload(BaseModel):\n    {field}\n")

    assert len(messages) == 1
    assert f"without {missing}." in messages[0]


@pytest.mark.parametrize(
    "route",
    [
        pytest.param("@router.post('/r')\ndef create(body: Annotated[Payload, Body()]) -> None: ...\n", id="annotated"),
        pytest.param("@router.post('/r')\ndef create(body: Payload | None = None) -> None: ...\n", id="optional"),
        pytest.param("@router.post('/r')\ndef create(body: list[Payload]) -> None: ...\n", id="list-of-models"),
        pytest.param(
            "class Routes:\n"
            "    def build(self):\n"
            "        nested = APIRouter()\n"
            "        @nested.post('/r')\n"
            "        def create(body: Payload) -> None: ...\n"
            "        return nested\n",
            id="router-built-in-method",
        ),
    ],
)
def test_resolves_request_parameters(route: str) -> None:
    assert len(_check("class Payload(BaseModel):\n    name: str\n", route)) == 1


def test_follows_nested_and_base_models() -> None:
    model = (
        "class Base(pydantic.BaseModel):\n"
        "    note: str\n"
        "class Item(Base):\n"
        "    label: str\n"
        "class Payload(Base):\n"
        "    items: list[Item] = Field(min_length=1, max_length=10)\n"
    )
    diagnostics = RequireRequestModelLengthBounds().check(_PATH, _HEADER + model + _ROUTE)

    assert sorted(issue.line for issue in diagnostics) == [8, 10]
    assert all(issue.severity is Severity.WARNING and not issue.fixes for issue in diagnostics)


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("class Payload(BaseModel):\n    name: str = Field(min_length=1, max_length=9)\n", id="field"),
        pytest.param(
            "class Payload(BaseModel):\n    name: Annotated[str, StringConstraints(min_length=1, max_length=9)]\n",
            id="string-constraints",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    ids: Annotated[list[int], annotated_types.Len(1, 50)]\n", id="len"
        ),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    ids: Annotated[list[int], annotated_types.MinLen(1), annotated_types.MaxLen(5)]\n",
            id="min-max-len",
        ),
        pytest.param("class Payload(BaseModel):\n    name: str = Field('', max_length=9)\n", id="empty-default"),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    model_config = pydantic.ConfigDict(str_min_length=1, str_max_length=99)\n"
            "    name: str\n",
            id="model-config",
        ),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    model_config: ClassVar[ConfigDict] = ConfigDict(str_min_length=1, str_max_length=99)\n"
            "    name: str\n",
            id="annotated-model-config",
        ),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    model_config = {'str_min_length': 1, 'str_max_length': 99}\n"
            "    name: str\n",
            id="dict-model-config",
        ),
        pytest.param(
            "class Base(BaseModel):\n"
            "    model_config = ConfigDict(str_min_length=1, str_max_length=99)\n"
            "class Payload(Base):\n"
            "    name: str\n",
            id="inherited-model-config",
        ),
        pytest.param(
            "class Payload(BaseModel, str_min_length=1, str_max_length=99):\n    name: str\n",
            id="class-keyword-config",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    _cache: list[str] = PrivateAttr(default_factory=list)\n",
            id="private-attribute",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    currency: str = Field(pattern=r'^[A-Z]{3}$')\n", id="pattern-bounded"
        ),
        pytest.param("class Payload(BaseModel):\n    name: constr(min_length=1, max_length=9)\n", id="constr-bounded"),
        pytest.param(
            "class Payload(BaseModel):\n    count: int\n    flag: bool\n    data: dict[str, int]\n", id="unsized-types"
        ),
        pytest.param("class Payload(BaseModel):\n    name: Label\n", id="alias-not-expanded"),
        pytest.param(
            "class Payload(BaseModel):\n"
            f"    name: str  # sarj-noqa: {RequireRequestModelLengthBounds.code} -- bounded upstream\n",
            id="suppressed",
        ),
    ],
)
def test_bounded_or_out_of_scope_fields(model: str) -> None:
    assert not _check(model)


@pytest.mark.parametrize(
    "route",
    [
        pytest.param("@router.post('/r')\ndef create(body: Payload = Depends(read)) -> None: ...\n", id="depends"),
        pytest.param("@router.post('/r')\ndef create(h: Annotated[Payload, Header()]) -> None: ...\n", id="header"),
        pytest.param("def create(body: Payload) -> None: ...\n", id="not-a-route"),
        pytest.param("", id="unused-model"),
    ],
)
def test_non_request_models(route: str) -> None:
    assert not _check("class Payload(BaseModel):\n    name: str\n", route)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_reports.py", ""), ("app/reports.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + _HEADER + "class Payload(BaseModel):\n    name: str\n" + _ROUTE

    assert not RequireRequestModelLengthBounds().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(RequireRequestModelLengthBounds, analyze)
