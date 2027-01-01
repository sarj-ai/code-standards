from typing import TYPE_CHECKING

import pytest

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


_PARENT = (
    "from pydantic import BaseModel, ConfigDict, RootModel\n"
    "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
    "from shared.models import StrictModel\n"
    "_VALUE = ConfigDict(frozen=True, extra='forbid')\n\n"
    "class Order(BaseModel):\n"
    "    model_config = ConfigDict(frozen=True, extra='forbid')\n"
    "    order_id: str\n\n"
)


@pytest.mark.parametrize(
    ("source", "parent"),
    [
        ("class Paid(Order):\n    model_config = ConfigDict(extra='forbid', frozen=True)\n", "Order"),
        (
            (
                "class Paid(Order):\n    model_config = _VALUE\n\n"
                "    class Line(BaseModel):\n        model_config = ConfigDict(frozen=True, extra='allow')\n"
            ),
            "Order",
        ),
        ("class Paid(Order):\n    model_config = ConfigDict(frozen=True)\n    cents: int\n", "Order"),
        ("class Paid(Order):\n    model_config: ClassVar[ConfigDict] = _VALUE\n    cents: int\n", "Order"),
        ("class PaidSettings(Order):\n    model_config = _VALUE\n    cents: int\n", "Order"),
        (
            "class Middle(Order):\n    cents: int\n\nclass Paid(Middle):\n    model_config = _VALUE\n    note: str\n",
            "Middle",
        ),
        (
            (
                "class Box[T](BaseModel):\n    model_config = _VALUE\n    value: T\n\n"
                "class Text(Box[str]):\n    model_config = _VALUE\n"
            ),
            "Box",
        ),
        (
            (
                "class Tags(RootModel[list[str]]):\n    model_config = ConfigDict(frozen=True)\n\n"
                "class Labels(Tags):\n    model_config = ConfigDict(frozen=True)\n"
            ),
            "Tags",
        ),
        (
            (
                "class Runtime(BaseSettings):\n    model_config = SettingsConfigDict(frozen=True, extra='ignore')\n\n"
                "class Worker(Runtime):\n    model_config = SettingsConfigDict(frozen=True)\n"
            ),
            "Runtime",
        ),
    ],
    ids=[
        "same",
        "nested-class",
        "part",
        "constant",
        "settings-name",
        "grandparent",
        "generic",
        "root-model",
        "settings",
    ],
)
def test_warns_when_a_subclass_repeats_inherited_config(module: Path, source: str, parent: str) -> None:
    module.write_text(_PARENT + source, encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert finding.code == "SARJ715"
    assert finding.severity == Severity.WARNING
    assert f"already inherits from `{parent}`" in finding.message
    assert "model_config" in module.read_text(encoding="utf-8").splitlines()[finding.line - 1]


@pytest.mark.parametrize(
    "source",
    [
        "class Paid(Order):\n    cents: int\n",
        "class Paid(Order):\n    model_config = ConfigDict(frozen=False, extra='forbid')\n",
        "class Paid(Order):\n    model_config = ConfigDict(frozen=True, extra='forbid', strict=True)\n",
        "class Paid(Order):\n    model_config = ConfigDict(frozen=1, extra='forbid')\n",
        "class Paid(Order):\n    model_config = ConfigDict(**_VALUE)\n",
        "class Paid(Order):\n    model_config = ConfigDict(frozen=choose(), extra='forbid')\n",
        "class Paid(Order, strict=True):\n    model_config = _VALUE\n",
        "class Paid(Order, Audited):\n    model_config = _VALUE\n",
        "class Paid(Order):\n    model_config = _VALUE\n    model_config = ConfigDict(frozen=True, extra='forbid')\n",
        "class Paid(StrictModel):\n    model_config = _VALUE\n",
        "class Paid(Order):\n    model_config = _VALUE  # sarj-noqa: SARJ715 -- shown in the public example\n",
        (
            "class Middle(Order):\n    model_config = ConfigDict(frozen=False)\n    note: str\n\n"
            "class Paid(Middle):\n    model_config = _VALUE\n"
        ),
        ("class Middle(Order, Audited):\n    note: str\n\nclass Paid(Middle):\n    model_config = _VALUE\n"),
        ("class Middle(Order, extra='allow'):\n    note: str\n\nclass Paid(Middle):\n    model_config = _VALUE\n"),
        (
            "class Middle(Order):\n    model_config = ConfigDict(**load_config())\n\n"
            "class Paid(Middle):\n    model_config = _VALUE\n"
        ),
        (
            "class Middle(Order):\n    if DEBUG:\n        model_config = ConfigDict(extra='allow')\n\n"
            "class Paid(Middle):\n    model_config = _VALUE\n"
        ),
    ],
    ids=[
        "inherits",
        "other-value",
        "adds-a-setting",
        "equal-but-not-the-same-constant",
        "unpacking",
        "computed-value",
        "class-keyword",
        "two-bases",
        "assigned-twice",
        "imported-parent",
        "suppressed",
        "parent-changes-it",
        "parent-with-two-bases",
        "parent-with-keyword",
        "parent-computes-it",
        "parent-sets-it-conditionally",
    ],
)
def test_accepts_config_that_is_inherited_or_differs(module: Path, source: str) -> None:
    module.write_text(_PARENT + source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


def test_a_subclass_of_a_model_without_config_gets_only_the_error(module: Path) -> None:
    module.write_text(
        (
            "from pydantic import BaseModel, ConfigDict\n\n"
            "class Order(BaseModel):\n    order_id: str\n\n"
            "class Paid(Order):\n    model_config = ConfigDict(frozen=True, extra='forbid')\n"
        ),
        encoding="utf-8",
    )
    (finding,) = analyze([_RULE], [module])
    assert finding.severity == Severity.ERROR
    assert finding.message.startswith("`Order` leaves")


_DOUBLED = (
    "from pydantic import BaseModel, ConfigDict\n"
    "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
    "_VALUE = ConfigDict(frozen=True, extra='forbid')\n\n"
)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "class Order(BaseModel, frozen=True):\n    model_config = ConfigDict(frozen=True, extra='forbid')\n",
            "Keep `frozen` in the class line",
        ),
        (
            "class Order(BaseModel, extra='forbid'):\n    model_config = ConfigDict(frozen=True, extra='forbid')\n",
            "Set it in one of them",
        ),
        (
            "class Order(BaseModel, extra='forbid', frozen=True):\n    model_config = _VALUE\n",
            "sets `extra` and `frozen` in its class line and again",
        ),
        (
            "class Order(BaseModel, frozen=True):\n    model_config: ClassVar[ConfigDict] = _VALUE\n",
            "sets `frozen` in its class line and again",
        ),
        (
            "class Order(BaseModel, frozen=True):\n    model_config = ConfigDict(frozen=False, extra='forbid')\n",
            "sets `frozen` to one value in its class line and another",
        ),
        (
            "class Runtime(BaseSettings, frozen=True):\n    model_config = SettingsConfigDict(frozen=True)\n",
            "sets `frozen` in its class line and again",
        ),
    ],
    ids=["same", "same-extra", "shared-constant", "annotated", "different", "settings"],
)
def test_warns_when_a_setting_is_written_twice(module: Path, source: str, message: str) -> None:
    module.write_text(_DOUBLED + source, encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert finding.severity == Severity.WARNING
    assert message in finding.message
    assert "model_config" in module.read_text(encoding="utf-8").splitlines()[finding.line - 1]


@pytest.mark.parametrize(
    "source",
    [
        "class Order(BaseModel, frozen=True):\n    model_config = ConfigDict(extra='forbid')\n",
        "class Order(BaseModel, frozen=True, extra='forbid'):\n    order_id: str\n",
        "class Order(BaseModel, frozen=False):\n    model_config = _VALUE\n",
        "class Order(BaseModel, frozen=is_frozen()):\n    model_config = _VALUE\n",
        "class Order(BaseModel, frozen=True):\n    model_config = ConfigDict(**_VALUE)\n",
        "class Order(BaseModel):\n    model_config = _VALUE\n\n\nclass Paid(Order, frozen=True):\n    cents: int\n",
        "class Order(BaseModel, frozen=True):\n    model_config = _VALUE  # sarj-noqa: SARJ715 -- public example\n",
        "class Order(Plain, frozen=True):\n    model_config = _VALUE\n",
    ],
    ids=[
        "split",
        "class-line-only",
        "overrides-shared-constant",
        "computed-keyword",
        "unpacking",
        "inherited",
        "suppressed",
        "not-a-model",
    ],
)
def test_accepts_a_setting_written_once(module: Path, source: str) -> None:
    module.write_text(_DOUBLED + source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


@pytest.mark.parametrize(
    "source",
    [
        "class Order(BaseModel):\n    order_id: str\n\n\nclass Order(Order):\n    cents: int\n",
        (
            "class Order(BaseModel):\n    order_id: str\n\n\n"
            "class Paid(Order):\n    cents: int\n\n\n"
            "class Order(Paid):\n    refunded: bool\n"
        ),
    ],
    ids=["own-name", "through-a-subclass"],
)
def test_accepts_a_model_that_extends_an_earlier_class_of_its_name(module: Path, source: str) -> None:
    module.write_text(_DOUBLED + source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


_FROZEN = 'model_config = ConfigDict(frozen=True, extra="forbid")'


def _models(*configs: str, base: str = "BaseModel", header: str = "") -> str:
    classes = (f"class Event{index}({base}):\n    {config}\n    name: str\n" for index, config in enumerate(configs))
    return "\n\n".join(
        (f"from typing import Generic\n\nfrom pydantic import BaseModel, ConfigDict\n{header}", *classes)
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_models(*[_FROZEN] * 5), id="same-text"),
        pytest.param(
            _models(*[_FROZEN] * 4, 'model_config = ConfigDict(extra="forbid", frozen=True)'), id="other-order"
        ),
        pytest.param(
            _models(*[_FROZEN] * 2, 'model_config = ConfigDict(frozen=False, extra="ignore")', *[_FROZEN] * 3),
            id="one-model-differs",
        ),
        pytest.param(_models(*[_FROZEN] * 5, base="pydantic.BaseModel", header="import pydantic\n"), id="qualified"),
    ],
)
def test_warns_once_when_five_models_write_the_same_config(module: Path, source: str) -> None:
    module.write_text(source, encoding="utf-8")

    (finding,) = analyze([_RULE], [module])

    assert finding.severity is Severity.WARNING
    assert "repeat the `model_config` of `Event0`" in finding.message
    assert source.splitlines()[finding.line - 1].strip() == _FROZEN


def test_warns_once_for_each_repeated_config(module: Path) -> None:
    other = 'model_config = ConfigDict(frozen=False, extra="ignore")'
    module.write_text(_models(*[_FROZEN] * 5, *[other] * 5), encoding="utf-8")

    first, second = analyze([_RULE], [module])

    assert "of `Event0`" in first.message
    assert "of `Event5`" in second.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_models(*[_FROZEN] * 4), id="four-models"),
        pytest.param(
            _models(*[_FROZEN] * 4, 'model_config = ConfigDict(frozen=True, extra="forbid", strict=True)'),
            id="fifth-differs",
        ),
        pytest.param(
            _models(*["model_config = _EVENT"] * 5, header='\n_EVENT = ConfigDict(frozen=True, extra="forbid")\n'),
            id="shared-constant",
        ),
        pytest.param(
            _models(*["model_config = ConfigDict(frozen=True, extra='forbid', title=_title())"] * 5),
            id="computed-setting",
        ),
        pytest.param(_models(*[_FROZEN] * 5, base="BaseModel, Generic[T]"), id="generic-base"),
        pytest.param(
            _models(*[_FROZEN] * 5, base="BaseModel, frozen=True").replace("frozen=True, extra", "extra"),
            id="class-keyword",
        ),
        pytest.param(
            _models(*[_FROZEN] * 5, base="Imported", header="from app.models import Imported\n"), id="imported-base"
        ),
        pytest.param(
            _models(*[_FROZEN] * 5).replace(
                _FROZEN, f"{_FROZEN}  # sarj-noqa: SARJ715 -- fixture keeps its own copy", 1
            ),
            id="suppressed",
        ),
    ],
)
def test_accepts_models_without_a_config_to_share(module: Path, source: str) -> None:
    module.write_text(source, encoding="utf-8")

    assert analyze([_RULE], [module]) == []
