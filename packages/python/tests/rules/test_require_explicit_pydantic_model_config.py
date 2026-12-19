from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_explicit_pydantic_model_config import RequireExplicitPydanticModelConfig


if TYPE_CHECKING:
    from pathlib import Path


_RULE = RequireExplicitPydanticModelConfig.id


@pytest.fixture
def module(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    return tmp_path / "models.py"


def test_documented_examples() -> None:
    verify_native_rule(RequireExplicitPydanticModelConfig, analyze)


@pytest.mark.parametrize(
    ("source", "expected_fragment"),
    [
        (
            "from pydantic import BaseModel\n\nclass Order(BaseModel):\n    order_id: str\n",
            "leaves `frozen` and `extra` implicit",
        ),
        (
            (
                "from pydantic import BaseModel, ConfigDict\n\n"
                "class Order(BaseModel):\n"
                "    model_config = ConfigDict(frozen=True)\n"
                "    order_id: str\n"
            ),
            "leaves `extra` implicit",
        ),
        (
            (
                "from pydantic import BaseModel, ConfigDict\n\n"
                "class Order(BaseModel):\n"
                '    model_config = ConfigDict(extra="forbid")\n'
                "    order_id: str\n"
            ),
            "leaves `frozen` implicit",
        ),
        (
            "from pydantic import RootModel\n\nclass TagList(RootModel[list[str]]):\n    pass\n",
            "leaves `frozen` implicit",
        ),
        (
            (
                "from pydantic import BaseModel\n\n"
                "class MutableState(BaseModel):\n"
                "    count: int = 0\n\n"
                "    def bump(self) -> None:\n"
                "        self.count += 1\n"
            ),
            "leaves `extra` implicit",
        ),
    ],
)
def test_reports_implicit_frozen_or_extra(module: Path, source: str, expected_fragment: str) -> None:
    module.write_text(source, encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert finding.code == "SARJ715"
    assert finding.severity == Severity.ERROR
    assert expected_fragment in finding.message


@pytest.mark.parametrize(
    "source",
    [
        (
            "from pydantic import BaseModel, ConfigDict\n\n"
            "class Order(BaseModel):\n"
            '    model_config = ConfigDict(frozen=True, extra="forbid")\n'
            "    order_id: str\n"
        ),
        (
            "from pydantic import BaseModel, ConfigDict\n\n"
            "class OpenEnvelope(BaseModel):\n"
            '    model_config = ConfigDict(frozen=False, extra="ignore")\n'
            "    payload: str\n"
        ),
        (
            "from pydantic import ConfigDict, RootModel\n\n"
            "class TagList(RootModel[list[str]]):\n"
            "    model_config = ConfigDict(frozen=True)\n"
        ),
        (
            "from pydantic import BaseModel, ConfigDict\n\n"
            "class BaseRecord(BaseModel):\n"
            '    model_config = ConfigDict(frozen=True, extra="forbid")\n\n'
            "class ChildRecord(BaseRecord):\n"
            "    name: str\n"
        ),
        (
            "from pydantic import BaseModel\n\n"
            "class RetryConfig(BaseModel):\n"
            "    attempts: int\n\n"
            "class AppSettings(BaseModel):\n"
            "    debug: bool = False\n"
        ),
        (
            "from pydantic_settings import BaseSettings\n\n"
            "class RuntimeOptions(BaseSettings):\n"
            "    host: str = 'localhost'\n"
        ),
        (
            "from pydantic import BaseModel\n"
            "from shared.models import StrictModel\n\n"
            "class DerivedOrder(StrictModel):\n"
            "    order_id: str\n"
        ),
        (
            "from pydantic import BaseModel, ConfigDict\n"
            "SHARED = ConfigDict(frozen=True, extra='forbid')\n\n"
            "class Order(BaseModel):\n"
            "    model_config = ConfigDict(**SHARED)\n"
            "    order_id: str\n"
        ),
        ("from pydantic import BaseModel\n\nclass Order(BaseModel):  # sarj-noqa: SARJ715\n    order_id: str\n"),
    ],
)
def test_skips_explicit_config_settings_bases_and_imported_parents(module: Path, source: str) -> None:
    module.write_text(source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


@pytest.mark.parametrize(
    ("source", "expected_fragment"),
    [
        (
            (
                "from pydantic import BaseModel, ConfigDict\n"
                "_FROZEN = ConfigDict(frozen=True)\n\n"
                "class Order(BaseModel):\n"
                "    model_config = _FROZEN\n"
                "    order_id: str\n"
            ),
            "leaves `extra` implicit",
        ),
        (
            (
                "from pydantic import BaseModel, ConfigDict\n"
                "_BASE = ConfigDict(strict=True)\n\n"
                "class Order(BaseModel):\n"
                "    model_config = ConfigDict(**_BASE, extra='forbid')\n"
                "    order_id: str\n"
            ),
            "leaves `frozen` implicit",
        ),
        (
            (
                "from pydantic import BaseModel, ConfigDict\n"
                "_REDACTED: ConfigDict = {'hide_input_in_errors': True}\n\n"
                "class Document(BaseModel):\n"
                "    model_config = _REDACTED\n"
                "    name: str\n"
            ),
            "leaves `frozen` and `extra` implicit",
        ),
        (
            (
                "from pydantic import BaseModel, ConfigDict\n"
                "_BASE = ConfigDict(frozen=True)\n\n"
                "class Document(BaseModel):\n"
                "    model_config = _BASE | {'strict': True}\n"
                "    name: str\n"
            ),
            "leaves `extra` implicit",
        ),
        (
            (
                "from pydantic import BaseModel, ConfigDict\n\n"
                "class Document(BaseModel):\n"
                "    model_config = ConfigDict(extra='forbid', validate_assignment=False)\n"
                "    name: str\n"
            ),
            "leaves `frozen` implicit",
        ),
    ],
    ids=[
        "constant-missing-extra",
        "spread-missing-frozen",
        "dict-constant-missing-both",
        "dict-union-missing-extra",
        "validate-assignment-false-missing-frozen",
    ],
)
def test_flags_incomplete_module_level_config_constants(module: Path, source: str, expected_fragment: str) -> None:
    module.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [module])
    assert len(findings) == 1
    assert expected_fragment in findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        (
            "from pydantic import BaseModel, ConfigDict\n"
            "_VALUE = ConfigDict(frozen=True, extra='forbid')\n\n"
            "class Order(BaseModel):\n"
            "    model_config = _VALUE\n"
            "    order_id: str\n"
        ),
        (
            "from pydantic import BaseModel, ConfigDict\n"
            "_REDACTED: ConfigDict = {'hide_input_in_errors': True}\n\n"
            "class Document(BaseModel):\n"
            "    model_config = ConfigDict(**_REDACTED, frozen=True, extra='forbid')\n"
            "    name: str\n"
        ),
        (
            "from pydantic import BaseModel, ConfigDict\n"
            "_DYNAMIC = ConfigDict(frozen=True)\n"
            "_DYNAMIC = ConfigDict(frozen=True, extra='forbid')\n\n"
            "class Order(BaseModel):\n"
            "    model_config = _DYNAMIC\n"
            "    order_id: str\n"
        ),
        (
            "from pydantic import BaseModel\n"
            "A = B\n"
            "B = A\n\n"
            "class Order(BaseModel):\n"
            "    model_config = A\n"
            "    order_id: str\n"
        ),
        (
            "from pydantic import BaseModel, ConfigDict\n"
            "_FROZEN = ConfigDict(frozen=True, extra='forbid')\n\n"
            "class Box[T](BaseModel):\n"
            "    model_config = _FROZEN\n"
            "    value: T\n\n"
            "class StringBox(Box[str]):\n"
            "    pass\n"
        ),
        (
            "from pydantic import BaseModel, ConfigDict\n"
            "_BASE = ConfigDict(frozen=True)\n"
            "_MERGED = _BASE | {'extra': 'forbid'}\n\n"
            "class Order(BaseModel):\n"
            "    model_config = _MERGED\n"
            "    order_id: str\n"
        ),
    ],
    ids=[
        "complete-constant",
        "complete-spread-override",
        "rebound-constant-abstains",
        "cyclic-constant-abstains",
        "generic-base-inherits-config",
        "complete-dict-union-constant",
    ],
)
def test_handles_complete_rebound_and_cyclic_module_config_constants(module: Path, source: str) -> None:
    module.write_text(source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []
