from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_empty_string_default import NoEmptyStringDefault


_PATH = Path("app/models.py")
_HEAD = "from pydantic import BaseModel, Field\nfrom pydantic_settings import BaseSettings\nfrom dataclasses import dataclass\n"


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoEmptyStringDefault().check(path, source)]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("class A(BaseModel):\n    name: str = ''\n", id="model-field"),
        pytest.param("class A(BaseSettings):\n    name: str = ''\n", id="settings-field"),
        pytest.param("class A(BaseModel):\n    name: str = Field(default='')\n", id="field-default"),
        pytest.param("class A(BaseModel):\n    name: str = Field('', max_length=3)\n", id="field-positional"),
        pytest.param("class A(BaseModel):\n    api_key: str = ''\n", id="compound-name"),
        pytest.param("class A(BaseModel):\n    name: str = Field(default_factory=str)\n", id="default-factory-str"),
        pytest.param("class A(BaseModel):\n    name: Annotated[str, Field(max_length=3)] = ''\n", id="annotated"),
        pytest.param("class A(BaseModel):\n    name: 'str' = ''\n", id="quoted"),
        pytest.param("class Base(BaseModel):\n    pass\nclass A(Base):\n    name: str = ''\n", id="same-file-base"),
        pytest.param("@dataclass\nclass A:\n    name: str = ''\n", id="dataclass"),
        pytest.param("@dataclass(frozen=True)\nclass A:\n    name: str = ''\n", id="dataclass-call"),
    ],
)
def test_reports(body: str) -> None:
    source = _HEAD + body
    found = NoEmptyStringDefault().check(_PATH, source)
    assert len(found) == 1
    assert found[0].severity is Severity.ERROR
    assert not found[0].fixes


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("class A(BaseModel):\n    name: str | None = None\n", id="optional-none"),
        pytest.param("class A(BaseModel):\n    name: str = 'x'\n", id="real-default"),
        pytest.param("class A(BaseModel):\n    name: str\n", id="required"),
        pytest.param("class A(BaseModel):\n    name: str | None = ''\n", id="optional-empty"),
        pytest.param("class A(BaseModel):\n    _name: str = ''\n", id="private"),
        pytest.param("class A(BaseModel):\n    name: ClassVar[str] = ''\n", id="classvar"),
        pytest.param("class A(BaseModel):\n    names: list[str] = Field(default_factory=list)\n", id="list-factory"),
        pytest.param("class A:\n    name: str = ''\n", id="plain-class"),
        pytest.param("class A(BaseModel):\n    description: str = ''\n", id="text-name"),
        pytest.param("class A(BaseModel):\n    line: str = ''\n", id="unlisted-name"),
        pytest.param("class A(BaseModel):\n    identifier: str = ''\n", id="token-is-whole-word"),
        pytest.param("def f(name: str = '') -> str:\n    return name or 'x'\n", id="param-emptiness-test"),
        pytest.param("def f(prefix: str = '') -> str:\n    return prefix + 'x'\n", id="param-prefix-flow"),
        pytest.param("def f(name: str | None = '') -> str:\n    return name or 'x'\n", id="param-optional"),
        pytest.param("def f(name: int = 0) -> int:\n    return name or 1\n", id="param-int"),
        pytest.param("def f(name: str = 'a') -> str:\n    return name or 'x'\n", id="param-real-default"),
        pytest.param("class A(BaseModel):\n    name: str = ''  # sarj-noqa: SARJ681 -- wire format\n", id="suppressed"),
    ],
)
def test_near_misses(body: str) -> None:
    assert not _lines(_HEAD + body)


def test_tests_are_excluded() -> None:
    assert not _lines(_HEAD + "class A(BaseModel):\n    name: str = ''\n", Path("tests/test_models.py"))


def test_documented_examples() -> None:
    verify_native_rule(NoEmptyStringDefault, analyze)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("@dataclass\nclass A:\n    name: str = field(default='')\n", id="dataclass-field-default"),
        pytest.param("@dataclass\nclass A:\n    name: str = field(default_factory=str)\n", id="dataclass-factory-str"),
        pytest.param(
            "@dataclass\nclass A:\n    name: str = dataclasses.field(default='')\n", id="dataclass-qualified-field"
        ),
        pytest.param("class A(BaseModel):\n    name: str = str()\n", id="str-call-default"),
        pytest.param("class A(BaseModel):\n    name: str = f''\n", id="empty-fstring-default"),
        pytest.param(
            "class A(BaseModel):\n    name: str = Field(default_factory=lambda: '')\n", id="lambda-empty-factory"
        ),
    ],
)
def test_reports_dataclass_field_calls(body: str) -> None:
    assert _lines("import dataclasses\nfrom dataclasses import field\n" + _HEAD + body)
