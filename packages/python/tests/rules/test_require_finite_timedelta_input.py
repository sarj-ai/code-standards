from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_finite_timedelta_input import RequireFiniteTimedeltaInput


_HEADER = """from datetime import timedelta
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, NegativeFloat, NonNegativeFloat, field_validator
from typing import Annotated

class Policy(BaseModel):
"""
_BODY = "\ndef duration(policy: Policy) -> timedelta:\n    return timedelta(seconds=policy.value)\n"


def test_documented_examples() -> None:
    verify_native_rule(RequireFiniteTimedeltaInput, analyze)


@pytest.mark.parametrize(
    "annotation",
    [
        "NonNegativeFloat",
        "NonNegativeFloat = Field(ge=0)",
        "NegativeFloat = Field(le=-1)",
        "Annotated[NonNegativeFloat, Field(description='shutdown delay')]",
        "Annotated[NonNegativeFloat, Field(ge=0.0)] = 1.0",
        "Annotated[NegativeFloat, Field(allow_inf_nan=True)]",
    ],
)
def test_warns_when_a_field_admits_infinity(annotation: str) -> None:
    source = _HEADER + f"    value: {annotation}\n" + _BODY
    findings = RequireFiniteTimedeltaInput().check(Path("app/timeouts.py"), source)
    assert [(finding.line, finding.severity) for finding in findings] == [(9, Severity.ERROR)]


@pytest.mark.parametrize(
    "annotation",
    [
        "int",
        "FiniteFloat",
        "float",
        "float | None",
        "NonNegativeFloat = Field(allow_inf_nan=False)",
        "NonNegativeFloat = Field(le=10)",
        "NegativeFloat = Field(ge=-5)",
        "Annotated[NonNegativeFloat, Field(allow_inf_nan=False)]",
        "Annotated[NonNegativeFloat, Field(le=10)]",
        "Annotated[NonNegativeFloat, Field(description='delay'), CustomValidator()]",
        "NonNegativeFloat = Field(allow_inf_nan=unknown)",
        "NonNegativeFloat = Field(**constraints)",
        "NonNegativeFloat = finite_default",
        "NonNegativeFloat\n    value = Field(allow_inf_nan=False)",
    ],
)
def test_skips_finite_or_unknown_numeric_fields(annotation: str) -> None:
    source = _HEADER + f"    value: {annotation}\n" + _BODY
    assert RequireFiniteTimedeltaInput().check(Path("app/timeouts.py"), source) == []


@pytest.mark.parametrize(
    "body",
    [
        "    model_config = ConfigDict(allow_inf_nan=False)\n",
        "    model_config = ConfigDict(**load_config())\n",
        "    model_config = get_model_config()\n",
        "    @field_validator('value')\n    @classmethod\n    def validate(cls, value): return value\n",
    ],
)
def test_skips_validated_or_unknown_models(body: str) -> None:
    source = _HEADER + "    value: NonNegativeFloat\n" + body + _BODY
    assert RequireFiniteTimedeltaInput().check(Path("app/timeouts.py"), source) == []


@pytest.mark.parametrize(
    "body",
    [
        "    timedelta = custom_timedelta\n    return timedelta(seconds=policy.value)\n",
        "    try:\n        return timedelta(seconds=policy.value)\n    except OverflowError:\n        return timedelta()\n",
        "    if not math.isfinite(policy.value):\n        raise ValueError\n    return timedelta(seconds=policy.value)\n",
        "    assert math.isfinite(policy.value)\n    return timedelta(seconds=policy.value)\n",
        "    return timedelta(seconds=policy.value if math.isfinite(policy.value) else 0)\n",
        "    return [timedelta(seconds=policy.value) for _ in items if math.isfinite(policy.value)]\n",
        "    policy.value = 1.0\n    return timedelta(seconds=policy.value)\n",
        "    return timedelta(seconds=policy.value)  # sarj-noqa: SARJ792 -- External validation checks this value.\n",
    ],
)
def test_skips_shadowed_guarded_or_suppressed_conversion(body: str) -> None:
    source = _HEADER + "    value: NonNegativeFloat\n\ndef duration(policy: Policy):\n" + body
    assert RequireFiniteTimedeltaInput().check(Path("app/timeouts.py"), source) == []


def test_resolves_imported_factory_and_nested_settings_field(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "intervals"\nversion = "0"\n')
    settings = tmp_path / "settings.py"
    settings.write_text(
        """from pydantic import NonNegativeFloat as Seconds, Field
from pydantic_settings import BaseSettings as Settings, SettingsConfigDict

class Common(Settings):
    model_config = SettingsConfigDict(extra="ignore")

class Service(Common):
    delay: Seconds = Field(alias="SHUTDOWN_DELAY", default=2.5)

class Instrumentation(Common):
    service: Service = Field(default_factory=Service)

def load_settings() -> Instrumentation:
    return Instrumentation()
"""
    )
    caller = tmp_path / "shutdown.py"
    caller.write_text(
        """import datetime as dt
from settings import load_settings as load

def interval() -> dt.timedelta:
    settings = load()
    return dt.timedelta(seconds=settings.service.delay)
"""
    )
    findings = analyze(
        [RequireFiniteTimedeltaInput.id, "prefer-typed-settings-field", "prefer-semantic-temporal-types"],
        [settings, caller],
        root=tmp_path,
    )
    assert [(item.path, item.line, item.code) for item in findings] == [(caller, 6, RequireFiniteTimedeltaInput.code)]


def test_resolves_aliased_positional_timedelta() -> None:
    source = (
        _HEADER.replace("import timedelta", "import timedelta as delta")
        + "    value: NonNegativeFloat\n"
        + "\ndef duration(policy: Policy):\n    return delta(policy.value)\n"
    )
    findings = RequireFiniteTimedeltaInput().check(Path("app/timeouts.py"), source)
    assert len(findings) == 1


def test_skips_model_constructed_with_a_finite_value() -> None:
    source = (
        _HEADER
        + "    value: NonNegativeFloat\n"
        + "\ndef duration():\n    policy = Policy(value=1.0)\n    return timedelta(policy.value)\n"
    )
    assert RequireFiniteTimedeltaInput().check(Path("app/timeouts.py"), source) == []


@pytest.mark.parametrize(
    ("prefix", "header", "body", "expected"),
    [
        (
            "BASE_CONFIG = ConfigDict(frozen=True)\n",
            "class Policy(BaseModel):\n",
            "    model_config = BASE_CONFIG | {'extra': 'forbid'}\n    value: NonNegativeFloat\n",
            1,
        ),
        (
            "BASE_CONFIG = ConfigDict(allow_inf_nan=False)\n",
            "class Policy(BaseModel):\n",
            "    model_config = BASE_CONFIG | {'frozen': True}\n    value: NonNegativeFloat\n",
            0,
        ),
        (
            "BASE_CONFIG = ConfigDict(allow_inf_nan=False)\n",
            "class Policy(BaseModel):\n",
            "    model_config = {**BASE_CONFIG, 'allow_inf_nan': True}\n    value: NonNegativeFloat\n",
            1,
        ),
        (
            "from typing import Generic, TypeVar\nT = TypeVar('T')\n",
            "class Policy(BaseModel, Generic[T], frozen=True):\n",
            "    value: NonNegativeFloat\n",
            1,
        ),
        (
            "",
            "class Policy(BaseModel, allow_inf_nan=False):\n",
            "    value: NonNegativeFloat\n",
            0,
        ),
    ],
    ids=[
        "merged-passive-config",
        "merged-finite-config",
        "spread-overrides-allow-inf-nan-true",
        "generic-and-class-keyword-frozen",
        "class-keyword-allow-inf-nan-false",
    ],
)
def test_handles_merged_configs_generic_models_and_class_keywords(
    prefix: str, header: str, body: str, expected: int
) -> None:
    source = (
        "from datetime import timedelta\n"
        "from pydantic import BaseModel, ConfigDict, NonNegativeFloat\n" + prefix + header + body + _BODY
    )
    findings = RequireFiniteTimedeltaInput().check(Path("app/timeouts.py"), source)
    assert len(findings) == expected
