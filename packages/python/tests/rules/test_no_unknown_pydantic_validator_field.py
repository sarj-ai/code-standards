from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_unknown_pydantic_validator_field import NoUnknownPydanticValidatorField


_PREFIX = "from pydantic import BaseModel, field_validator, field_serializer, computed_field\n"


@pytest.mark.parametrize("decorator", ["field_validator", "field_serializer"], ids=["validator", "serializer"])
@pytest.mark.parametrize(
    ("arguments", "count"),
    [
        pytest.param('"missing"', 1, id="missing"),
        pytest.param('"value", "missing"', 1, id="mixed"),
        pytest.param('"missing", "other"', 1, id="one-diagnostic"),
        pytest.param('"value"', 0, id="present"),
        pytest.param('"*"', 0, id="wildcard"),
        pytest.param('"missing", check_fields=False', 0, id="deferred"),
        pytest.param('"missing", check_fields=flag', 0, id="unknown-check"),
        pytest.param('"missing", **options', 0, id="unknown-options"),
        pytest.param("*fields", 0, id="unpacked"),
        pytest.param("field_name", 0, id="dynamic"),
    ],
)
def test_field_targets(decorator: str, arguments: str, count: int) -> None:
    source = _PREFIX + (
        "class Model(BaseModel):\n    value: int\n"
        f"    @{decorator}({arguments})\n    @classmethod\n    def check(cls, value: int) -> int:\n        return value\n"
    )
    assert len(NoUnknownPydanticValidatorField().check(Path("app/models.py"), source)) == count


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "class Model(Parent):\n    @field_validator('missing')\n    def check(cls, value): return value",
            id="unknown-parent",
        ),
        pytest.param(
            "@adapt\nclass Model(BaseModel):\n    @field_validator('missing')\n    def check(cls, value): return value",
            id="class-wrapper",
        ),
        pytest.param(
            "class Model(BaseModel):\n    @field_validator('missing')\n    @adapt\n    def check(cls, value): return value",
            id="method-wrapper",
        ),
        pytest.param(
            "class Model(BaseModel):\n    if flag:\n        missing: int\n    @field_validator('missing')\n    def check(cls, value): return value",
            id="conditional-field",
        ),
        pytest.param(
            "class Model(BaseModel):\n    @field_validator('missing')\n    def check(cls, value): return value\n    def check(cls, value): return value",
            id="overwritten-method",
        ),
        pytest.param(
            "class Model(BaseModel):\n    @field_validator('missing')  # sarj-noqa: SARJ492 -- invalid schema fixture\n    def check(cls, value): return value",
            id="suppression",
        ),
        pytest.param(
            "class Model(BaseModel):\n    @field_serializer('doubled')\n    def check(self, value): return value\n    @computed_field\n    @property\n    def doubled(self) -> int: return 2",
            id="computed-field",
        ),
        pytest.param(
            "# @generated\nclass Model(BaseModel):\n    @field_validator('missing')\n    def check(cls, value): return value",
            id="generated",
        ),
        pytest.param(
            "class Model(BaseModel):\n    __annotations__ = {'missing': int}\n    @field_validator('missing')\n    def check(cls, value): return value",
            id="dynamic-annotations",
        ),
        pytest.param(
            "import pydantic as p\np.field_validator = lambda *args, **kwargs: lambda function: function\nclass Model(p.BaseModel):\n    @p.field_validator('missing')\n    def check(cls, value): return value",
            id="mutated-import-attribute",
        ),
    ],
)
def test_uncertain_contracts(body: str) -> None:
    assert not NoUnknownPydanticValidatorField().check(
        Path("app/models.py"),
        ("# @generated\n" + _PREFIX + body.removeprefix("# @generated\n"))
        if body.startswith("# @generated")
        else _PREFIX + body,
    )


def test_documented_examples() -> None:
    verify_native_rule(NoUnknownPydanticValidatorField, analyze)


@pytest.mark.parametrize(
    "decorators",
    [
        pytest.param("@classmethod\n    @field_validator('missing')", id="outer-classmethod"),
        pytest.param("@staticmethod\n    @field_validator('missing')", id="outer-staticmethod"),
        pytest.param("@field_serializer('value')\n    @field_serializer('missing')", id="nested-field-decorators"),
    ],
)
def test_hidden_decorator_proxy(decorators: str) -> None:
    source = (
        _PREFIX
        + f"class Model(BaseModel):\n    value: int\n    {decorators}\n    def check(cls, value): return value\n"
    )
    assert not NoUnknownPydanticValidatorField().check(Path("app/models.py"), source)


@pytest.mark.parametrize("annotation", ["declare_missing()", "'declare_missing()'"], ids=["evaluated", "quoted"])
def test_annotation_effects_are_not_inferred(annotation: str) -> None:
    source = (
        _PREFIX
        + f"class Model(BaseModel):\n    value: int\n    @field_validator('missing')\n    def check(cls, value: {annotation}): return value\n"
    )
    assert not NoUnknownPydanticValidatorField().check(Path("app/models.py"), source)


@pytest.mark.parametrize(
    "replacement",
    [
        pytest.param("from .helpers import field_validator", id="relative"),
        pytest.param("if flag:\n    from helpers import field_validator", id="conditional"),
        pytest.param("from .helpers import classmethod", id="relative-descriptor"),
        pytest.param(
            "import pydantic as p\nalias = p.field_validator\nalias.__code__ = replacement.__code__",
            id="module-member-escape",
        ),
    ],
)
def test_uncertain_decorator_imports(replacement: str) -> None:
    source = (
        _PREFIX
        + replacement
        + "\nclass Model(BaseModel):\n    value: int\n    @field_validator('missing')\n    def check(cls, value): return value\n"
    )
    assert not NoUnknownPydanticValidatorField().check(Path("app/models.py"), source)


def test_passive_methods_computed_fields_and_classvars() -> None:
    source = (
        "from typing import ClassVar\n"
        "from pydantic import BaseModel, ConfigDict, computed_field, field_validator, model_validator\n"
        "class Model(BaseModel):\n"
        "    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)\n"
        "    value: int\n"
        "    @property\n"
        "    def doubled(self) -> int:\n"
        "        return self.value * 2\n"
        "    @computed_field\n"
        "    @property\n"
        "    def tripled(self) -> int:\n"
        "        return self.value * 3\n"
        "    @model_validator(mode='after')\n"
        "    def check_model(self) -> 'Model':\n"
        "        return self\n"
        "    @field_validator('missing')\n"
        "    @classmethod\n"
        "    def bad_missing(cls, value: int) -> int:\n"
        "        return value\n"
        "    @field_validator('model_config')\n"
        "    @classmethod\n"
        "    def bad_classvar(cls, value: object) -> object:\n"
        "        return value\n"
    )
    findings = NoUnknownPydanticValidatorField().check(Path("app/models.py"), source)
    assert [(f.line, f.code) for f in findings] == [(16, "SARJ492"), (20, "SARJ492")]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from pydantic import field_validator\n"
            "from pydantic_settings import BaseSettings\n"
            "class Settings(BaseSettings):\n"
            "    host: str\n"
            "    @field_validator('missing')\n"
            "    @classmethod\n"
            "    def check(cls, value: str) -> str:\n"
            "        return value\n",
            1,
            id="settings-missing-validator",
        ),
        pytest.param(
            "from pydantic import field_serializer\n"
            "from pydantic_settings import BaseSettings\n"
            "class Settings(BaseSettings):\n"
            "    host: str\n"
            "    @field_serializer('host')\n"
            "    def fmt(self, value: str) -> str:\n"
            "        return value\n",
            0,
            id="settings-valid-serializer",
        ),
        pytest.param(
            _PREFIX
            + "class Model(BaseModel):\n"
            + "    value: int\n"
            + "    @computed_field\n"
            + "    @property\n"
            + "    def doubled(self) -> int:\n"
            + "        return self.value * 2\n"
            + "    @field_serializer('missing')\n"
            + "    def fmt(self, value: object) -> object:\n"
            + "        return value\n",
            1,
            id="serializer-typo-with-computed-field",
        ),
        pytest.param(
            _PREFIX
            + "class Model(BaseModel):\n"
            + "    value: int\n"
            + "    @computed_field\n"
            + "    @property\n"
            + "    def doubled(self) -> int:\n"
            + "        return self.value * 2\n"
            + "    @field_serializer('doubled')\n"
            + "    def fmt(self, value: int) -> int:\n"
            + "        return value\n",
            0,
            id="serializer-targeting-computed-field",
        ),
    ],
)
def test_base_settings_and_computed_field_serializers(source: str, expected: int) -> None:
    assert len(NoUnknownPydanticValidatorField().check(Path("app/models.py"), source)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from pydantic import BaseModel, field_validator\n"
            "class Model(BaseModel):\n"
            "    value: int\n"
            "    _cache: int = 0\n"
            "    @field_validator('_cache')\n"
            "    @classmethod\n"
            "    def check(cls, value: int) -> int:\n"
            "        return value\n",
            1,
            id="validator-targeting-private-attr",
        ),
        pytest.param(
            "from pydantic import BaseModel, ConfigDict, field_validator\n"
            "class Model(BaseModel):\n"
            "    model_config: ConfigDict = ConfigDict(frozen=True)\n"
            "    value: int\n"
            "    @field_validator('model_config')\n"
            "    @classmethod\n"
            "    def check(cls, value: object) -> object:\n"
            "        return value\n",
            1,
            id="validator-targeting-plain-annotated-model-config",
        ),
    ],
)
def test_private_attr_and_model_config_are_not_fields(source: str, expected: int) -> None:
    assert len(NoUnknownPydanticValidatorField().check(Path("app/models.py"), source)) == expected
