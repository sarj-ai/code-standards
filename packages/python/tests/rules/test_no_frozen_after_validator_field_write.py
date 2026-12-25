from __future__ import annotations

from pathlib import Path
from textwrap import dedent, indent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_frozen_after_validator_field_write import NoFrozenAfterValidatorFieldWrite


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


_PYDANTIC_IMPORTS = "from pydantic import BaseModel, ConfigDict, model_validator\n"


def _check(source: str, path: str = "models.py"):
    return NoFrozenAfterValidatorFieldWrite().check(Path(path), dedent(source))


def _model_source(
    body: str = "self.value = 1",
    *,
    config: str = "model_config = ConfigDict(frozen=True)",
    preamble: str = "",
    imports: str = _PYDANTIC_IMPORTS,
) -> str:
    header = f"{imports}{preamble}\n" if preamble else imports
    config_line = f"    {config}\n" if config else ""
    body_block = indent(dedent(body).strip(), "        ")
    return (
        f"{header}class Model(BaseModel):\n"
        f"{config_line}    value: int\n"
        '    @model_validator(mode="after")\n'
        "    def normalize(self):\n"
        f"{body_block}\n"
        "        return self\n"
    )


def _class_source(
    class_body: str,
    *,
    header: str = "class Model(BaseModel):",
    imports: str = _PYDANTIC_IMPORTS,
) -> str:
    return f"{imports}{header}\n{indent(dedent(class_body).strip(), '    ')}\n"


_PUBLIC_EXAMPLES = NoFrozenAfterValidatorFieldWrite.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(NoFrozenAfterValidatorFieldWrite().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    ("source", "field", "count"),
    [
        pytest.param(_model_source("self.value = abs(self.value)"), "value", 1, id="direct-assignment"),
        pytest.param(
            _class_source(
                'model_config = pd.ConfigDict(extra="forbid", frozen=True)\ncount: int\n'
                '@pd.model_validator(mode="after")\ndef increment(model):\n    model.count += 1\n    return model',
                header="class Model(pd.BaseModel):",
                imports="import pydantic as pd\n",
            ),
            "count",
            1,
            id="module-alias-augassign-custom-receiver",
        ),
        pytest.param(
            _class_source(
                "model_config = ModelConfig(frozen=True)\nfirst: int\nsecond: int\n"
                '@validate_model(mode="after")\ndef normalize(self):\n'
                "    self.first, self.second = self.second, self.first\n    return self",
                header="class Model(PydanticModel):",
                imports=(
                    "from pydantic import BaseModel as PydanticModel\n"
                    "from pydantic.config import ConfigDict as ModelConfig\n"
                    "from pydantic import model_validator as validate_model\n"
                ),
            ),
            "first",
            2,
            id="aliased-imports-destructuring",
        ),
        pytest.param(
            _class_source(
                "model_config = ConfigDict(frozen=True)\nvalue: int\n"
                '@model_validator(mode="after")\nasync def normalize(self):\n'
                "    if self.value < 0:\n        self.value = 0\n    return self",
            ),
            "value",
            1,
            id="nested-control-flow-async-validator",
        ),
        pytest.param(
            _model_source(
                "self.value = abs(self.value)",
                config='model_config = {"frozen": True, "extra": "forbid"}',
                imports="from pydantic import BaseModel, model_validator\n",
            ),
            "value",
            1,
            id="literal-model-config-dictionary",
        ),
        pytest.param(
            _class_source(
                'value: int\n@model_validator(mode="after")\ndef normalize(self):\n'
                "    self.value = abs(self.value)\n    return self",
                header="class Model(BaseModel, frozen=True):",
                imports="from pydantic import BaseModel, model_validator\n",
            ),
            "value",
            1,
            id="frozen-class-argument",
        ),
        pytest.param(
            _class_source(
                "model_config = SettingsConfigDict(frozen=True)\nvalue: int\n"
                '@model_validator(mode="after")\ndef normalize(self):\n'
                "    self.value = abs(self.value)\n    return self",
                header="class Settings(BaseSettings):",
                imports="from pydantic import model_validator\nfrom pydantic_settings import BaseSettings, SettingsConfigDict\n",
            ),
            "value",
            1,
            id="base-settings-frozen",
        ),
        pytest.param(
            _model_source(
                "self.value = abs(self.value)",
                config="model_config = _FROZEN",
                preamble="_FROZEN = ConfigDict(frozen=True)",
                imports="from pydantic import BaseModel, ConfigDict\nfrom pydantic.functional_validators import model_validator\n",
            ),
            "value",
            1,
            id="module-config-constant-and-functional-validators-import",
        ),
        pytest.param(
            _model_source(
                "del self.value",
                config='model_config = _BASE | {"frozen": True}',
                preamble='_BASE = ConfigDict(extra="forbid")',
            ),
            "value",
            1,
            id="dict-union-config-and-delete-target",
        ),
        pytest.param(
            _model_source("for self.value in (1, 2):\n    pass"),
            "value",
            1,
            id="for-loop-target-assignment",
        ),
        pytest.param(
            _model_source("with open_ctx() as self.value:\n    pass"),
            "value",
            1,
            id="with-statement-target-assignment",
        ),
    ],
)
def test_reports_declared_field_writes_in_frozen_after_validators(source: str, field: str, count: int) -> None:
    findings = _check(source)

    assert len(findings) == count
    assert all(finding.code == "SARJ401" for finding in findings)
    assert any(f"`{field}`" in finding.message for finding in findings)


def test_ignores_writes_that_are_not_proven_frozen_field_mutations(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("frozen-false", _model_source(config="model_config = ConfigDict(frozen=False)")),
        (
            "dynamic-frozen-flag",
            _model_source(config="model_config = ConfigDict(frozen=FROZEN)", preamble="FROZEN = True"),
        ),
        (
            "before-mode-validator",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nvalue: int\n@model_validator(mode="before")\n'
                '@classmethod\ndef normalize(cls, values):\n    values["value"] = 1\n    return values',
            ),
        ),
        (
            "dynamic-validation-mode",
            _class_source(
                "model_config = ConfigDict(frozen=True)\nvalue: int\n@model_validator(mode=validation_mode)\n"
                "def normalize(self):\n    self.value = 1\n    return self",
            ),
        ),
        (
            "classmethod-after-validator",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nvalue: int\n@model_validator(mode="after")\n'
                "@classmethod\ndef normalize(cls, value):\n    cls.value = 1\n    return value",
            ),
        ),
        (
            "non-declared-and-private-writes",
            _model_source("local = self.value\nself._cache = local\nself.other = local"),
        ),
        (
            "classvar-and-final-writes",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nversion: ClassVar[int] = 1\nlabel: Final[str] = "model"\n'
                '@model_validator(mode="after")\ndef validate(self):\n'
                '    self.version = 2\n    self.label = "next"\n    return self',
                imports=f"{_PYDANTIC_IMPORTS}from typing import ClassVar, Final\n",
            ),
        ),
        (
            "in-place-mutation-and-setattr",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nitems: list[int]\n@model_validator(mode="after")\n'
                'def validate(self):\n    self.items.append(1)\n    object.__setattr__(self, "items", [])\n'
                '    setattr(self, "items", [])\n    return self',
            ),
        ),
        ("nested-deferred-function-write", _model_source("def deferred():\n    self.value = 1")),
        (
            "inherited-child-validator",
            """
            from pydantic import BaseModel, ConfigDict, model_validator
            class Parent(BaseModel):
                model_config = ConfigDict(frozen=True)
                value: int
            class Child(Parent):
                @model_validator(mode="after")
                def validate(self):
                    self.value = 1
                    return self
            """,
        ),
        (
            "mixin-multiple-inheritance",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nvalue: int\n@model_validator(mode="after")\n'
                "def validate(self):\n    self.value = 1\n    return self",
                header="class Mixin: pass\nclass Model(Mixin, BaseModel):",
            ),
        ),
        (
            "class-arg-frozen-false",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nvalue: int\n@model_validator(mode="after")\n'
                "def validate(self):\n    self.value = 1\n    return self",
                header="class Model(BaseModel, frozen=False):",
            ),
        ),
        (
            "non-pydantic-base-model",
            _model_source(imports="from not_pydantic import BaseModel, ConfigDict, model_validator\n"),
        ),
        (
            "shadowed-model-validator",
            _model_source(preamble="def model_validator(*args, **kwargs): return lambda value: value"),
        ),
        (
            "dict-union-overrides-frozen-false",
            _model_source(
                config='model_config = _FROZEN | {"frozen": False}',
                preamble="_FROZEN = ConfigDict(frozen=True)",
            ),
        ),
        (
            "mutated-module-config-dict",
            _model_source(
                config="model_config = _FROZEN",
                preamble='_FROZEN = ConfigDict(frozen=True)\n_FROZEN["frozen"] = False',
            ),
        ),
    ]:
        with subtests.test(case):
            assert _check(source) == []


def test_skips_tests_generated_files_and_malformed_source() -> None:
    source = _model_source()
    assert _check(source, "tests/test_models.py") == []
    assert _check("# generated by schema compiler\n" + source) == []
    assert _check("class Broken(") == []


def test_starred_generic_spread_and_quoted_class_only_fields(subtests: pytest.Subtests) -> None:
    for case, source, expected in [
        (
            "starred-destructuring-write",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nrest: list[int]\n@model_validator(mode="after")\n'
                "def normalize(self):\n    _, *self.rest = [1, 2, 3]\n    return self",
            ),
            1,
        ),
        (
            "generic-base-model-write",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nvalue: T\n@model_validator(mode="after")\n'
                "def normalize(self):\n    self.value = self.value\n    return self",
                header='T = TypeVar("T")\nclass Box(BaseModel, Generic[T]):',
                imports=f"from typing import Generic, TypeVar\n{_PYDANTIC_IMPORTS}",
            ),
            1,
        ),
        (
            "dict-spread-overridden-by-frozen-true",
            _model_source(
                "self.value = abs(self.value)",
                config='model_config = {**BASE, "frozen": True}',
                preamble='BASE = {"extra": "forbid"}',
                imports="from pydantic import BaseModel, model_validator\n",
            ),
            1,
        ),
        (
            "dict-spread-after-frozen-true-abstains",
            _model_source(
                "self.value = abs(self.value)",
                config='model_config = {"frozen": True, **BASE}',
                preamble='BASE = {"frozen": False}',
                imports="from pydantic import BaseModel, model_validator\n",
            ),
            0,
        ),
        (
            "dict-spread-inherits-frozen-true",
            _model_source(
                "self.value = abs(self.value)",
                config='model_config = {**BASE, "extra": "forbid"}',
                preamble="BASE = ConfigDict(frozen=True)",
            ),
            1,
        ),
        (
            "config-dict-spread-inherits-frozen-true",
            _model_source(
                "self.value = abs(self.value)",
                config='model_config = ConfigDict(**BASE, extra="forbid")',
                preamble="BASE = ConfigDict(frozen=True)",
            ),
            1,
        ),
        (
            "dict-spread-without-frozen-preserves-frozen-true",
            _model_source(
                "self.value = abs(self.value)",
                config='model_config = {"frozen": True, **BASE}',
                preamble='BASE = ConfigDict(extra="forbid")',
            ),
            1,
        ),
        (
            "dict-spread-overridden-by-frozen-false",
            _model_source(
                "self.value = abs(self.value)",
                config='model_config = {**BASE, "frozen": False}',
                preamble="BASE = ConfigDict(frozen=True)",
            ),
            0,
        ),
        (
            "quoted-and-annotated-classvar-final-ignored",
            _class_source(
                'model_config = ConfigDict(frozen=True)\nversion: "ClassVar[int]" = 1\n'
                'label: "Final[str]" = "v1"\ntag: Annotated[ClassVar[str], "meta"] = "t"\n'
                '@model_validator(mode="after")\ndef validate(self):\n'
                '    self.version = 2\n    self.label = "v2"\n    self.tag = "u"\n    return self',
                imports=f"from __future__ import annotations\nfrom typing import Annotated, ClassVar, Final\n{_PYDANTIC_IMPORTS}",
            ),
            0,
        ),
    ]:
        with subtests.test(case):
            assert len(_check(source)) == expected
