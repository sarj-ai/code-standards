from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_request_model_length_bounds import RequireRequestModelLengthBounds


_PATH = Path("app/reports.py")
_HEADER = (
    "from enum import StrEnum\n"
    "from typing import Annotated, Literal, Optional, Tuple\n"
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
    "field",
    [
        pytest.param("name: str", id="bare-string"),
        pytest.param("tags: list[str]", id="bare-list"),
        pytest.param("name: str = Field(min_length=1)", id="min-only"),
        pytest.param("name: str = ''", id="empty-default"),
        pytest.param("ids: set[int] = Field(default_factory=set)", id="empty-factory"),
        pytest.param("name: Annotated[str, StringConstraints(min_length=1)] | None = None", id="annotated-union"),
        pytest.param("name: 'str | None' = None", id="string-annotation"),
        pytest.param("name: constr(min_length=1)", id="constr-min-only"),
        pytest.param("ids: Annotated[list[int], annotated_types.Len(1)]", id="len-min-only"),
        pytest.param("ids: Sequence[int]", id="sequence"),
        pytest.param("ids: tuple[int, ...]", id="variadic-tuple"),
        pytest.param("ids: Tuple[str, ...] | None = None", id="optional-typing-variadic-tuple"),
        pytest.param("ids: Annotated[tuple[int, ...], annotated_types.Len(1)]", id="variadic-tuple-len-min-only"),
        pytest.param("tags: list[Annotated[str, Field(max_length=100)]]", id="element-bound-does-not-bound-list"),
        pytest.param(
            "queries: tuple[Annotated[str, Field(min_length=1, max_length=100)], ...] = Field(default_factory=tuple)",
            id="element-bound-does-not-bound-tuple",
        ),
        pytest.param("tags: conlist(Annotated[str, Field(max_length=100)])", id="element-bound-does-not-bound-conlist"),
        pytest.param("ids: frozenset[int]", id="frozenset"),
        pytest.param("ids: list[UUID]", id="identifier-list"),
        pytest.param("names: list[Language]", id="unresolved-element"),
        pytest.param("name: str = Field(pattern=r'^[^\\x00]*$')", id="unbounded-pattern"),
        pytest.param("name: str = Field(pattern=NO_NUL)", id="pattern-by-name"),
    ],
)
def test_reports_fields_without_upper_bound(field: str) -> None:
    messages = _check(f"class Payload(BaseModel):\n    {field}\n")

    assert len(messages) == 1
    assert "without max_length," in messages[0]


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
        "    items: list[Item] = Field(max_length=10)\n"
    )
    diagnostics = RequireRequestModelLengthBounds().check(_PATH, _HEADER + model + _ROUTE)

    assert sorted(issue.line for issue in diagnostics) == [9, 11]
    assert all(issue.severity is Severity.ERROR and not issue.fixes for issue in diagnostics)


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("class Payload(BaseModel):\n    name: str = Field(max_length=9)\n", id="field"),
        pytest.param("class Payload(BaseModel):\n    name: Optional[str] = Field(None, max_length=9)\n", id="max-only"),
        pytest.param(
            "class Payload(BaseModel):\n    name: Annotated[str, StringConstraints(min_length=1, max_length=9)]\n",
            id="string-constraints",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    ids: Annotated[list[int], annotated_types.Len(1, 50)]\n", id="len"
        ),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    tags: Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=20)]\n",
            id="outer-and-element-bound-list",
        ),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    queries: tuple[Annotated[str, Field(max_length=100)], ...] = Field(default_factory=tuple, max_length=20)\n",
            id="outer-and-element-bound-tuple",
        ),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    ids: Annotated[list[int], annotated_types.MinLen(1), annotated_types.MaxLen(5)]\n",
            id="min-max-len",
        ),
        pytest.param("class Payload(BaseModel):\n    tags: pydantic.conlist(str, max_length=5)\n", id="conlist"),
        pytest.param(
            "class Payload(BaseModel):\n    ids: tuple[int, ...] = Field(max_length=50)\n",
            id="bounded-variadic-tuple",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    pair: tuple[str, int]\n    single: tuple[int]\n    empty: tuple[()]\n",
            id="fixed-length-tuples",
        ),
        pytest.param(
            "class Color(StrEnum):\n    RED = 'red'\n    BLUE = 'blue'\nclass Payload(BaseModel):\n    colors: tuple[Color, ...] = ()\n",
            id="enum-variadic-tuple",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    kinds: frozenset[Literal['a', 'b']] = frozenset()\n", id="literal-elements"
        ),
        pytest.param(
            "class Color(StrEnum):\n"
            "    RED = 'red'\n"
            "    BLUE = 'blue'\n"
            "class Payload(BaseModel):\n"
            "    colors: list[Color] | None = None\n",
            id="enum-elements",
        ),
        pytest.param("class Payload(BaseModel):\n    name: str = Field('', max_length=9)\n", id="empty-default"),
        pytest.param(
            "class Payload(BaseModel):\n    model_config = pydantic.ConfigDict(str_max_length=99)\n    name: str\n",
            id="model-config",
        ),
        pytest.param(
            "class Payload(BaseModel):\n"
            "    model_config: ClassVar[ConfigDict] = ConfigDict(str_max_length=99)\n"
            "    name: str\n",
            id="annotated-model-config",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    model_config = {'str_max_length': 99}\n    name: str\n",
            id="dict-model-config",
        ),
        pytest.param(
            "class Base(BaseModel):\n"
            "    model_config = ConfigDict(str_max_length=99)\n"
            "class Payload(Base):\n"
            "    name: str\n",
            id="inherited-model-config",
        ),
        pytest.param(
            "class Payload(BaseModel, str_max_length=99):\n    name: str\n",
            id="class-keyword-config",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    _cache: list[str] = PrivateAttr(default_factory=list)\n",
            id="private-attribute",
        ),
        pytest.param(
            "class Payload(BaseModel):\n    currency: str = Field(pattern=r'^[A-Z]{3}$')\n", id="pattern-bounded"
        ),
        pytest.param("class Payload(BaseModel):\n    name: constr(max_length=9)\n", id="constr-bounded"),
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


@pytest.mark.parametrize(
    ("base", "expected"), [pytest.param("enum.StrEnum", 0, id="enum"), pytest.param("object", 1, id="plain-class")]
)
def test_resolves_imported_element_classes(tmp_path: Path, base: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app/kinds.py").write_text(f"import enum\nclass Color({base}):\n    RED = 'red'\n", encoding="utf-8")
    route = tmp_path / "app/reports.py"
    model = "from app.kinds import Color\nclass Payload(BaseModel):\n    colors: frozenset[Color]\n"
    route.write_text(_HEADER + model + _ROUTE, encoding="utf-8")

    assert len(analyze([RequireRequestModelLengthBounds.id], [route, tmp_path / "app/kinds.py"])) == expected


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_reports.py", ""), ("app/reports.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + _HEADER + "class Payload(BaseModel):\n    name: str\n" + _ROUTE

    assert not RequireRequestModelLengthBounds().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(RequireRequestModelLengthBounds, analyze)


def test_handles_generic_bases_union_none_annotated_enums_and_quoted_injectors(tmp_path: Path) -> None:
    source = (
        "from enum import StrEnum\n"
        "from typing import Annotated, ClassVar, Generic, TypeVar, Union\n"
        "from fastapi import APIRouter, Depends\n"
        "from pydantic import BaseModel, Field\n"
        "router = APIRouter()\n"
        "T = TypeVar('T')\n"
        "class Status(StrEnum):\n"
        "    ACTIVE = 'active'\n"
        "class Envelope(BaseModel, Generic[T]):\n"
        "    pass\n"
        "class InjectedCtx(BaseModel):\n"
        "    raw: str\n"
        "class CreateReq(Envelope[str]):\n"
        "    kind: 'ClassVar[str]' = 'req'\n"
        "    statuses: list[Annotated[Status, Field(strict=False)]]\n"
        "    title: Union[str, None] = None\n"
        "@router.post('/items')\n"
        "def create(body: CreateReq, ctx: 'Annotated[InjectedCtx, Depends(get_ctx)]') -> None: ...\n"
    )
    path = tmp_path / "routes.py"
    path.write_text(source, encoding="utf-8")
    findings = analyze([RequireRequestModelLengthBounds.id], [path])
    assert [(f.line, f.code) for f in findings] == [(16, "SARJ642")]
