from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_type_checking_only_model_annotation import NoTypeCheckingOnlyModelAnnotation


_PATH = Path("app/models.py")
_HEAD = "from typing import TYPE_CHECKING\nfrom fastapi import APIRouter\nfrom pydantic import BaseModel\n"
_LAZY = "if TYPE_CHECKING:\n    from decimal import Decimal\n    import uuid\n"


def _check(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoTypeCheckingOnlyModelAnnotation().check(path, source)]


@pytest.mark.parametrize(
    ("body", "line"),
    [
        pytest.param("class A(BaseModel):\n    total: Decimal\n", 8, id="plain-field"),
        pytest.param("class A(BaseModel):\n    total: Decimal | None = None\n", 8, id="optional-field"),
        pytest.param("class A(BaseModel):\n    total: list[Decimal]\n", 8, id="container-field"),
        pytest.param("class A(BaseModel):\n    key: uuid.UUID\n", 8, id="module-attribute"),
        pytest.param("class A(BaseModel):\n    total: Annotated[Decimal, 1]\n", 8, id="annotated"),
        pytest.param("class A(BaseModel):\n    total: dict[str, list[Decimal]]\n", 8, id="nested-container"),
        pytest.param("class A(BaseModel):\n    total: Decimal = Field(default=None)\n", 8, id="field-default"),
        pytest.param("class A(BaseModel):\n    pass\nclass B(A):\n    total: Decimal\n", 10, id="same-file-base"),
        pytest.param(
            "from pydantic.dataclasses import dataclass\n@dataclass\nclass A:\n    total: Decimal\n",
            10,
            id="pydantic-dataclass",
        ),
        pytest.param(
            "router = APIRouter()\n@router.get('/x')\ndef route(total: Decimal) -> None: ...\n", 9, id="route-parameter"
        ),
        pytest.param(
            "router = APIRouter()\n@router.get('/x')\nasync def route() -> list[Decimal]: ...\n", 9, id="route-return"
        ),
    ],
)
def test_reports_lazy_annotations(body: str, line: int) -> None:
    source = _HEAD + _LAZY + body
    assert _check(source) == [line]
    issue = NoTypeCheckingOnlyModelAnnotation().check(_PATH, source)[0]
    assert issue.severity is Severity.WARNING
    assert not issue.fixes


def test_quoted_names_count_only_with_deferred_annotations() -> None:
    body = "class A(BaseModel):\n    total: 'list[Decimal]'\n    other: Optional['Decimal'] = None\n"
    assert _check(_HEAD + _LAZY + body) == []
    deferred = "from __future__ import annotations\n" + _HEAD + _LAZY + body
    assert _check(deferred) == [9, 10]
    assert _check(
        "from __future__ import annotations\n" + _HEAD + _LAZY + "class A(BaseModel):\n    total: Decimal\n"
    ) == [9]


def test_reports_aliased_import_and_attribute_guard() -> None:
    source = (
        "import typing\nfrom pydantic import BaseModel\n"
        "if typing.TYPE_CHECKING:\n    from decimal import Decimal as Money\n"
        "class A(BaseModel):\n    total: Money\n"
    )
    assert _check(source) == [6]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _HEAD + "from decimal import Decimal\nclass A(BaseModel):\n    total: Decimal\n", id="runtime-import"
        ),
        pytest.param(
            _HEAD + _LAZY + "from decimal import Decimal\nclass A(BaseModel):\n    t: Decimal\n", id="also-runtime"
        ),
        pytest.param(
            _HEAD + "if TYPE_CHECKING:\n    from decimal import Decimal\nelse:\n    from decimal import Decimal\n"
            "class A(BaseModel):\n    total: Decimal\n",
            id="else-branch-runtime",
        ),
        pytest.param(
            _HEAD + _LAZY + "class A(BaseModel):\n    total: int\n    _private: Decimal\n", id="private-attribute"
        ),
        pytest.param(
            _HEAD + _LAZY + "from dataclasses import dataclass\n@dataclass\nclass A:\n    total: Decimal\n",
            id="stdlib-dataclass",
        ),
        pytest.param(_HEAD + _LAZY + "class A:\n    total: Decimal\n", id="plain-class"),
        pytest.param(
            _HEAD + _LAZY + "class A(BaseModel):\n    total: 'Decimal'\nA.model_rebuild(_types_namespace={})\n",
            id="model-rebuild",
        ),
        pytest.param(_HEAD + _LAZY + "class A(BaseModel):\n    total: 'Decimal'\n", id="explicit-forward-reference"),
        pytest.param(
            _HEAD + _LAZY + "class A(BaseModel):\n    total: 'Decimal'\nA.update_forward_refs()\n",
            id="update-forward-refs",
        ),
        pytest.param(_HEAD + _LAZY + "def helper(total: Decimal) -> Decimal: ...\n", id="plain-function"),
        pytest.param(
            _HEAD + _LAZY + "router = APIRouter()\ndef helper(total: Decimal) -> None: ...\n", id="undecorated-function"
        ),
        pytest.param(
            _HEAD
            + _LAZY
            + "class A(BaseModel):\n    total: Decimal  # sarj-noqa: SARJ680 -- runtime import is provided later\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _check(source)


@pytest.mark.parametrize("path", [Path("tests/test_models.py")])
def test_tests_are_excluded(path: Path) -> None:
    assert not _check(_HEAD + _LAZY + "class A(BaseModel):\n    total: Decimal\n", path)


def test_documented_examples() -> None:
    verify_native_rule(NoTypeCheckingOnlyModelAnnotation, analyze)


def test_route_return_is_skipped_when_response_model_is_passed() -> None:
    template = (
        _HEAD + _LAZY + "router = APIRouter()\n@router.get('/x'{extra})\nasync def route() -> Decimal:\n    return 1\n"
    )
    assert _check(template.format(extra="")) != []
    assert _check(template.format(extra=", response_model=None")) == []
    assert _check(template.format(extra=", response_model=int")) == []


def test_route_parameters_are_still_checked_with_response_model() -> None:
    source = (
        _HEAD
        + _LAZY
        + "router = APIRouter()\n@router.get('/x', response_model=int)\nasync def route(a: Decimal) -> int:\n    return 1\n"
    )
    assert _check(source) != []


def test_model_rebuild_in_a_comment_does_not_abstain() -> None:
    source = _HEAD + _LAZY + "# call model_rebuild later\nclass A(BaseModel):\n    t: Decimal\n"
    assert _check(source) != []


def test_model_rebuild_call_abstains() -> None:
    source = _HEAD + _LAZY + "class A(BaseModel):\n    t: Decimal\nA.model_rebuild()\n"
    assert _check(source) == []
