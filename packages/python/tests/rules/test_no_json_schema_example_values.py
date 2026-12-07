from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_json_schema_example_values import NoJsonSchemaExampleValues


_PATH = Path("app/models.py")
_HEAD = (
    "import pydantic\nfrom pydantic import BaseModel, ConfigDict, Field as F\n"
    "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoJsonSchemaExampleValues().check(path, source)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})\n", id="field-examples"
        ),
        pytest.param("class A(BaseModel):\n    t: str = F(json_schema_extra={'example': 'x'})\n", id="field-example"),
        pytest.param(
            "class A(BaseModel):\n    t: str = pydantic.Field(json_schema_extra=dict(examples=['x']))\n", id="dict-call"
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a', 'examples': ['x']})\n",
            id="mixed-keys",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']}, description='d')\n",
            id="other-arguments",
        ),
    ],
)
def test_reports(source: str) -> None:
    found = NoJsonSchemaExampleValues().check(_PATH, _HEAD + source)
    assert len(found) == 1
    assert found[0].severity is Severity.WARNING
    assert not found[0].fixes


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "class A(BaseModel):\n    model_config = ConfigDict(json_schema_extra={'examples': [{'t': 'x'}]})\n    t: str\n",
            id="model-level-config-call",
        ),
        pytest.param(
            "class A(BaseSettings):\n    model_config = SettingsConfigDict(json_schema_extra={'examples': []})\n",
            id="model-level-settings-config",
        ),
        pytest.param(
            "class A(BaseModel):\n    model_config = {'json_schema_extra': {'examples': []}}\n", id="model-level-dict"
        ),
        pytest.param("class A(BaseModel, json_schema_extra={'examples': []}):\n    t: str\n", id="model-level-keyword"),
        pytest.param(
            "class A(BaseModel):\n    class Config:\n        json_schema_extra = {'examples': []}\n",
            id="model-level-inner-config",
        ),
        pytest.param("class A(BaseModel):\n    t: str = F(examples=['x'])\n", id="field-examples-argument"),
        pytest.param("class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a'})\n", id="other-extra"),
        pytest.param("class A(BaseModel):\n    t: str = F(json_schema_extra=add_title)\n", id="callable-extra"),
        pytest.param("class A(BaseModel):\n    t: str = F(json_schema_extra=EXTRA)\n", id="named-extra"),
        pytest.param(
            "class A(BaseModel):\n    model_config = ConfigDict(json_schema_extra={'title': 'a'})\n",
            id="config-other-extra",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = other.Field(json_schema_extra={'examples': ['x']})\n",
            id="unresolved-field",
        ),
        pytest.param(
            "from dataclasses import field\ndef f():\n    return field(json_schema_extra={'examples': []})\n",
            id="not-pydantic",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})  # sarj-noqa: SARJ685 -- wire docs\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _lines(_HEAD + source)


def test_tests_are_excluded() -> None:
    assert not _lines(
        _HEAD + "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})\n",
        Path("tests/test_models.py"),
    )


def test_documented_examples() -> None:
    verify_native_rule(NoJsonSchemaExampleValues, analyze)
