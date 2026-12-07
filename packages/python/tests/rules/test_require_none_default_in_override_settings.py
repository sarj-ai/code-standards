from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_none_default_in_override_settings import RequireNoneDefaultInOverrideSettings


_PATH = Path("app/models.py")
_HEAD = "from pydantic import BaseModel, ConfigDict, Field\nfrom pydantic_settings import BaseSettings\n"


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in RequireNoneDefaultInOverrideSettings().check(path, source)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("class RetryOverride(BaseModel):\n    attempts: int = 3\n", id="int-default"),
        pytest.param("class RetryOverrides(BaseModel):\n    enabled: bool = False\n", id="plural-bool-false"),
        pytest.param("class RetrySettingsOverride(BaseModel):\n    attempts: int | None = 3\n", id="optional-concrete"),
        pytest.param("class RetryOverrideSettings(BaseSettings):\n    name: str = ''\n", id="settings-class"),
        pytest.param(
            "class RetryOverride(BaseModel):\n    attempts: int = Field(default=3, ge=1)\n", id="field-default"
        ),
        pytest.param("class RetryOverride(BaseModel):\n    attempts: int = Field(3)\n", id="field-positional"),
        pytest.param(
            "class RetryOverride(BaseModel):\n    tags: list[str] = Field(default_factory=list)\n", id="factory"
        ),
        pytest.param(
            "class Base(BaseModel):\n    pass\nclass RetryOverride(Base):\n    attempts: int = 3\n", id="inherited"
        ),
    ],
)
def test_reports(source: str) -> None:
    found = RequireNoneDefaultInOverrideSettings().check(_PATH, _HEAD + source)
    assert len(found) == 1
    assert found[0].severity is Severity.WARNING
    assert not found[0].fixes


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("class RetryOverride(BaseModel):\n    attempts: int | None = None\n", id="none-default"),
        pytest.param(
            "class RetryOverride(BaseModel):\n    attempts: int | None = Field(default=None, ge=1)\n", id="field-none"
        ),
        pytest.param(
            "class RetryOverride(BaseModel):\n    attempts: int | None = Field(None)\n", id="field-positional-none"
        ),
        pytest.param("class RetryOverride(BaseModel):\n    key: str\n", id="required-key"),
        pytest.param("class RetryOverride(BaseModel):\n    key: int = Field(...)\n", id="ellipsis-required"),
        pytest.param("class RetryOverride(BaseModel):\n    _cache: int = 3\n", id="private"),
        pytest.param("class RetryOverride(BaseModel):\n    kind: ClassVar[str] = 'x'\n", id="classvar"),
        pytest.param(
            "class RetryOverride(BaseModel):\n    model_config = ConfigDict(frozen=True)\n", id="config-assignment"
        ),
        pytest.param("class RetryConfig(BaseModel):\n    attempts: int = 3\n", id="not-override-name"),
        pytest.param("class OverrideHelper:\n    attempts: int = 3\n", id="plain-class"),
        pytest.param("class Overridden(BaseModel):\n    attempts: int = 3\n", id="similar-name"),
        pytest.param(
            "class RetryOverride(BaseModel):\n    attempts: int = 3  # sarj-noqa: SARJ683 -- full replacement layer\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _lines(_HEAD + source)


def test_tests_are_excluded() -> None:
    assert not _lines(_HEAD + "class RetryOverride(BaseModel):\n    attempts: int = 3\n", Path("tests/test_models.py"))


def test_documented_examples() -> None:
    verify_native_rule(RequireNoneDefaultInOverrideSettings, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "class RetryOverride(BaseModel):\n    kind: Literal['retry'] = 'retry'\n", id="literal-discriminator"
        ),
        pytest.param(
            "class RetryOverride(BaseModel):\n    kind: Annotated[Literal['retry'], Field()] = 'retry'\n",
            id="annotated-literal",
        ),
        pytest.param("class OverrideRequest(BaseModel):\n    a: int = 3\n", id="override-prefix-name"),
    ],
)
def test_discriminators_and_prefix_names_are_skipped(source: str) -> None:
    head = "from typing import Annotated, Literal\n" + _HEAD
    assert _lines(head + source) == []
