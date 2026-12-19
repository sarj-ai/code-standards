from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_explicit_frozen_settings_model import RequireExplicitFrozenSettingsModel


_PATH = Path("app/config.py")
_HEAD = (
    "import pydantic\nfrom pydantic import BaseModel as Model, ConfigDict\n"
    "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in RequireExplicitFrozenSettingsModel().check(path, source)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("class RetryConfig(Model):\n    a: int\n", id="model-config-name"),
        pytest.param("class AppSettings(BaseSettings):\n    a: int\n", id="settings-name"),
        pytest.param("class RetryConfig(pydantic.main.BaseModel):\n    a: int\n", id="module-path-base"),
        pytest.param("class RetryConfig(pydantic.BaseModel):\n    a: int\n", id="qualified-base"),
        pytest.param(
            "class RetryConfig(Model):\n    model_config = ConfigDict(extra='forbid')\n", id="config-without-frozen"
        ),
        pytest.param(
            "class AppSettings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='A_')\n",
            id="settings-config-without-frozen",
        ),
        pytest.param(
            "class RetryConfig(Model):\n    model_config = {'extra': 'forbid'}\n", id="dict-config-without-frozen"
        ),
        pytest.param("class Base(Model):\n    pass\nclass RetryConfig(Base):\n    a: int\n", id="same-file-base"),
        pytest.param(
            "class Base(Model):\n    model_config = ConfigDict(extra='forbid')\nclass RetryConfig(Base):\n    a: int\n",
            id="base-config-without-frozen",
        ),
        pytest.param(
            "class RuntimeOptions(BaseSettings):\n    model_config = SettingsConfigDict(extra='ignore')\n    host: str\n",
            id="base-settings-non-suffix-name",
        ),
        pytest.param(
            "class RuntimeOptions(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='A_') | {'extra': 'ignore'}\n    host: str\n",
            id="dict-union-config-without-frozen",
        ),
        pytest.param(
            "class RetryConfig(Model):\n    model_config = ConfigDict(validate_assignment=False)\n    a: int\n",
            id="validate-assignment-false-does-not-exempt",
        ),
    ],
)
def test_reports(source: str) -> None:
    found = RequireExplicitFrozenSettingsModel().check(_PATH, _HEAD + source)
    assert len(found) >= 1
    assert found[-1].severity is Severity.ERROR
    assert not found[-1].fixes


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("class RetryConfig(Model):\n    model_config = ConfigDict(frozen=True)\n", id="frozen-true"),
        pytest.param("class RetryConfig(Model):\n    model_config = ConfigDict(frozen=False)\n", id="frozen-false"),
        pytest.param(
            "class RetryConfig(Model):\n    model_config: ConfigDict = ConfigDict(frozen=True)\n", id="annotated-config"
        ),
        pytest.param("class RetryConfig(Model):\n    model_config = {'frozen': True}\n", id="dict-config"),
        pytest.param("class RetryConfig(Model, frozen=True):\n    a: int\n", id="class-keyword"),
        pytest.param(
            "class AppSettings(BaseSettings):\n    model_config = SettingsConfigDict(frozen=True)\n",
            id="settings-frozen",
        ),
        pytest.param(
            "class RuntimeOptions(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='A_') | {'frozen': True}\n",
            id="dict-union-with-frozen",
        ),
        pytest.param(
            "class Base(Model):\n    model_config = ConfigDict(frozen=True)\nclass RetryConfig(Base):\n    a: int\n",
            id="inherited-frozen",
        ),
        pytest.param(
            "class RetryConfig(Model):\n    model_config = ConfigDict(**BASE, extra='forbid')\n", id="spread-keywords"
        ),
        pytest.param("class RetryConfig(Model):\n    model_config = {**BASE}\n", id="spread-dict"),
        pytest.param("class RetryConfig(Model):\n    model_config = make_config()\n", id="computed-config"),
        pytest.param(
            "class RetryConfig(Model):\n    a: int\n    def bump(self) -> None:\n        self.a += 1\n",
            id="mutating-method",
        ),
        pytest.param(
            "class RetryConfig(Model):\n    a: int\n    def bump(self) -> None:\n        self.a = 2\n",
            id="assigning-method",
        ),
        pytest.param(
            "class RetryConfig(Model):\n    model_config = ConfigDict(validate_assignment=True)\n",
            id="validate-assignment",
        ),
        pytest.param("class BaseRetryConfig(Model):\n    a: int\n", id="base-prefix"),
        pytest.param("class _ConfigBase(Model):\n    a: int\n", id="base-suffix"),
        pytest.param("class RetryPolicy(Model):\n    a: int\n", id="other-name"),
        pytest.param("class RetryConfig:\n    a: int\n", id="plain-class"),
        pytest.param("class RetryConfig(Unknown):\n    a: int\n", id="unknown-base"),
        pytest.param(
            "class RetryConfig(Model):  # sarj-noqa: SARJ684 -- mutable by design\n    a: int\n", id="suppressed"
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _lines(_HEAD + source)


def test_reports_only_the_derived_class() -> None:
    source = (
        _HEAD + "class Base(Model):\n    model_config = ConfigDict(frozen=True)\nclass AConfig(Base):\n    a: int\n"
    )
    assert not _lines(source)


def test_tests_are_excluded() -> None:
    assert not _lines(_HEAD + "class RetryConfig(Model):\n    a: int\n", Path("tests/test_config.py"))


def test_documented_examples() -> None:
    verify_native_rule(RequireExplicitFrozenSettingsModel, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("class RetryConfig(Model):\n    class Config:\n        frozen = True\n", id="inner-config-true"),
        pytest.param("class RetryConfig(Model):\n    class Config:\n        frozen = False\n", id="inner-config-false"),
        pytest.param("class RetryConfig(Model):\n    model_config = dict(frozen=False)\n", id="dict-call-false"),
        pytest.param("class RetryConfig(Model):\n    model_config = dict(frozen=True)\n", id="dict-call-true"),
    ],
)
def test_frozen_through_other_config_forms_is_accepted(source: str) -> None:
    assert _lines(_HEAD + source) == []


def test_root_model_is_inspected() -> None:
    assert _lines("from pydantic import RootModel\nclass RetryConfig(RootModel[int]):\n    pass\n")


def test_module_level_config_constants_are_resolved() -> None:
    missing_frozen = (
        _HEAD
        + "_SHARED = ConfigDict(extra='forbid')\n"
        + "class RetryConfig(Model):\n"
        + "    model_config = _SHARED\n"
        + "    a: int\n"
    )
    assert len(_lines(missing_frozen)) == 1

    explicit_frozen = (
        _HEAD
        + "_SHARED = ConfigDict(frozen=True, extra='forbid')\n"
        + "class RetryConfig(Model):\n"
        + "    model_config = _SHARED\n"
        + "    a: int\n"
    )
    assert _lines(explicit_frozen) == []
