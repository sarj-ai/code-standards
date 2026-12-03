from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_schema_hidden_excluded_field import RequireSchemaHiddenExcludedField


_PATH = Path("app/models.py")
_HEADER = (
    "from typing import Annotated\n"
    "from pydantic import BaseModel, Field, PrivateAttr\n"
    "from pydantic.json_schema import SkipJsonSchema\n"
)


def _check(body: str, path: Path = _PATH, header: str = _HEADER) -> list[int]:
    return [issue.line for issue in RequireSchemaHiddenExcludedField().check(path, header + body)]


@pytest.mark.parametrize(
    "field",
    [
        pytest.param("note: str | None = Field(default=None, exclude=True)", id="field-default"),
        pytest.param("note: str = Field('x', exclude=True)", id="positional-default"),
        pytest.param("note: str = Field(exclude=True, description='d')", id="exclude-first"),
        pytest.param("note: Annotated[str, Field(exclude=True)] = 'x'", id="annotated-metadata"),
        pytest.param("note: Annotated[str | None, Field(exclude=True, default=None)]", id="annotated-only"),
        pytest.param("note: 'str' = Field('x', exclude=True)", id="quoted-annotation"),
        pytest.param("note: list[str] = Field(default_factory=list, exclude=True)", id="default-factory"),
    ],
)
def test_reports_excluded_fields(field: str) -> None:
    assert _check(f"class Ticket(BaseModel):\n    {field}\n") == [5]


def test_reports_through_module_alias_and_inherited_models() -> None:
    header = "import pydantic as pd\n"
    body = "class Base(pd.BaseModel): ...\nclass Ticket(Base):\n    note: str = pd.Field('x', exclude=True)\n"

    assert _check(body, header=header) == [4]


def test_reports_aliased_field_and_nested_models() -> None:
    header = "from pydantic import BaseModel, Field as F\n"
    body = (
        "class Outer(BaseModel):\n"
        "    a: str = F('x', exclude=True)\n"
        "    class Inner(BaseModel):\n"
        "        b: int = F(0, exclude=True)\n"
    )

    assert _check(body, header=header) == [3, 5]


def test_skip_json_schema_as_annotated_metadata_is_accepted() -> None:
    body = "class T(BaseModel):\n    n: Annotated[str, SkipJsonSchema(), Field(exclude=True)] = 'x'\n"

    assert not _check(body)


def test_diagnostic_metadata() -> None:
    diagnostics = RequireSchemaHiddenExcludedField().check(
        _PATH, _HEADER + "class T(BaseModel):\n    n: str = Field('x', exclude=True)\n"
    )

    assert diagnostics[0].severity is Severity.WARNING
    assert not diagnostics[0].fixes


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "class T(BaseModel):\n    n: SkipJsonSchema[str | None] = Field(default=None, exclude=True)\n",
            id="skip-json-schema",
        ),
        pytest.param(
            "class T(BaseModel):\n    n: Annotated[SkipJsonSchema[str], Field(exclude=True)] = 'x'\n",
            id="skip-inside-annotated",
        ),
        pytest.param(
            "class T(BaseModel):\n    n: SkipJsonSchema[str] = Field('x', exclude=True)\n", id="skip-with-default"
        ),
        pytest.param("class T(BaseModel):\n    _n: str = PrivateAttr(default='x')\n", id="private-attr"),
        pytest.param("class T(BaseModel):\n    n: str = Field('x', exclude=False)\n", id="exclude-false"),
        pytest.param("class T(BaseModel):\n    fn: Callable[..., int] = Field(exclude=True)\n", id="callable-field"),
        pytest.param("class T(BaseModel):\n    error: Exception = Field(..., exclude=True)\n", id="exception-field"),
        pytest.param(
            "class T(BaseModel):\n    error: ValidationError | None = Field(None, exclude=True)\n", id="error-union"
        ),
        pytest.param("class T(BaseModel):\n    kind: type[Base] = Field(exclude=True)\n", id="type-object"),
        pytest.param("class T(BaseModel):\n    n: str = Field('x', exclude=flag)\n", id="exclude-variable"),
        pytest.param("class T(BaseModel):\n    n: str = Field('x', description='d')\n", id="no-exclude"),
        pytest.param("class T(BaseModel):\n    n: str = Field('x', exclude_if=lambda v: v)\n", id="other-keyword"),
        pytest.param("def f():\n    n: str = Field('x', exclude=True)\n", id="not-a-class-field"),
        pytest.param("class T:\n    n: str = other.Field('x', exclude=True)\n", id="unresolved-field"),
        pytest.param(
            "class T(BaseModel):\n    n: str = Field('x', exclude=True)  # sarj-noqa: SARJ693 -- legacy\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(body: str) -> None:
    assert not _check(body)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_models.py", ""), ("app/models.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    body = "class T(BaseModel):\n    n: str = Field('x', exclude=True)\n"

    assert not _check(body, Path(path), prefix + _HEADER)


def test_documented_examples() -> None:
    verify_native_rule(RequireSchemaHiddenExcludedField, analyze)
