from __future__ import annotations

from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_pydantic_validation_opt_out import NoPydanticValidationOptOut


_IMPORTS = "from pydantic import BaseModel, ConfigDict\n"
_MODEL_PATH = Path("app/models.py")


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        pytest.param(
            "from pydantic import Field as F\nclass Model(BaseModel, strict=True):\n    value: int = F(strict=False)\n",
            [4],
            id="field-default",
        ),
        pytest.param(
            "from typing import Annotated as A\nfrom pydantic.fields import Field\n"
            "class Model(BaseModel, strict=True):\n    value: A[int, Field(strict=False)]\n",
            [5],
            id="field-annotation",
        ),
        pytest.param(
            "from typing import Annotated as A\nfrom pydantic.types import Strict as Mode\n"
            "class Model(BaseModel, strict=True):\n"
            "    first: list[A[int, Mode(False)]]\n    second: A[int, Mode(strict=False)]\n",
            [5, 6],
            id="lax-annotation",
        ),
        pytest.param(
            "class Parent(BaseModel, strict=True):\n    pass\n"
            "class Child(Parent):\n    model_config = ConfigDict(strict=False)\n"
            "class Other(Parent):\n    model_config = {'strict': False}\n"
            "class Strict(Parent, strict=True):\n    model_config = ConfigDict(strict=False)\n"
            "class OptOut(Parent, strict=False):\n    model_config = ConfigDict(strict=False)\n",
            [5, 7, 10],
            id="subclass-override-with-precedence",
        ),
        pytest.param(
            "from pydantic.config import ConfigDict as Config\nconfig = Config(strict=False)\n",
            [3],
            id="standalone-config",
        ),
        pytest.param(
            "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
            "class LaxSettings(BaseSettings):\n    model_config = SettingsConfigDict(strict=False)\n"
            "class KwargLaxSettings(BaseSettings, strict=False):\n    value: int\n"
            "class DictLaxSettings(BaseSettings):\n    model_config = {'strict': False}\n"
            "class StrictSettings(BaseSettings, strict=True):\n    model_config = SettingsConfigDict(strict=False)\n"
            "KwargLaxSettings.model_validate({'value': '1'}, strict=False)\n",
            [4, 5, 8, 11],
            id="settings-validation-opt-outs",
        ),
        pytest.param(
            "from pydantic import TypeAdapter, validate_call\n"
            "_LAX_DICT = {'strict': False}\n"
            "_FROZEN_DICT = {'frozen': True}\n"
            "_STRICT_DICT = {'strict': True}\n"
            "class DictRefModel(BaseModel):\n    model_config = _LAX_DICT\n"
            "class StrictRefModel(BaseModel, strict=True):\n    model_config = _LAX_DICT\n"
            "class LegacyConfigModel(BaseModel):\n    class Config:\n        strict = False\n"
            "adapter = TypeAdapter(int, config=_FROZEN_DICT)\n"
            "strict_adapter = TypeAdapter(int, config=_STRICT_DICT)\n"
            "@validate_call(config=_FROZEN_DICT)\n"
            "def parse(value: int) -> int:\n    return value\n",
            [7, 12, 13, 15],
            id="module-config-constants-and-inner-config",
        ),
        pytest.param(
            "from pydantic import validate_call as checked\n"
            "@checked\ndef first(value: int) -> int:\n    return value\n"
            "@checked()\ndef second(value: int) -> int:\n    return value\n"
            "@checked(config=ConfigDict(strict=False))\n"
            "async def third(value: int) -> int:\n    return value\n"
            "@checked(config={'strict': True})\ndef fourth(value: int) -> int:\n    return value\n",
            [3, 6, 9],
            id="validate-call-config",
        ),
        pytest.param(
            "import pydantic as p\n"
            "plain = p.TypeAdapter(int)\n"
            "frozen = p.TypeAdapter(list[int], config={'frozen': True})\n"
            "lax = p.TypeAdapter(int, config=p.ConfigDict(strict=False))\n"
            "safe = p.TypeAdapter(int, config=p.ConfigDict(strict=True))\n"
            "nullable = p.TypeAdapter(int | None)\n",
            [3, 4, 5, 7],
            id="adapter-config",
        ),
        pytest.param(
            "from pydantic.type_adapter import TypeAdapter as Adapter\n"
            "checked = Adapter(int, config=ConfigDict(strict=True))\n"
            "checked.validate_python('1', strict=False)\n"
            """Adapter(int, config=ConfigDict(strict=True)).validate_json('"1"', strict=False)\n"""
            "checked.validate_strings('1', strict=False)\n",
            [4, 5, 6],
            id="adapter-call-overrides",
        ),
        pytest.param(
            "from pydantic import TypeAdapter\n"
            "TypeAdapter(dict[str, str]).validate_python(mapping)\n"
            """TypeAdapter(dict[str, float]).validate_json('{"key":"1"}')\n"""
            """TypeAdapter(str, config=ConfigDict(coerce_numbers_to_str=True)).validate_json('1')\n""",
            [3, 4, 5],
            id="adapter-mode-can-coerce",
        ),
        pytest.param(
            "class Model(BaseModel, strict=True):\n    value: int\n"
            "Model.model_validate({'value': '1'}, strict=False)\n"
            """Model.model_validate_json('{"value": "1"}', strict=False)\n"""
            "Model(value=1).model_validate({'value': '1'}, strict=False)\n"
            "Model.model_validate_strings({'value': '1'}, strict=False)\n",
            [4, 5, 6, 7],
            id="model-call-overrides",
        ),
        pytest.param(
            "from pydantic.root_model import RootModel as Root\n"
            "class Rows(Root[list[int]], strict=True):\n    pass\n"
            "Rows.model_validate(['1'], strict=False)\n",
            [5],
            id="root-model-call-override",
        ),
        pytest.param(
            "import functools as ft\nfrom functools import partial as bind\n"
            "class Row(BaseModel, strict=True):\n    count: int\n"
            "read = bind(Row.model_validate, strict=False)\n"
            "load = ft.partial(Row.model_validate_json, strict=False)\n",
            [6, 7],
            id="lax-bound-validators",
        ),
        pytest.param(
            "class Model(BaseModel):\n    model_config = build_config()\nModel.model_validate({}, strict=False)\n",
            [4],
            id="native-validator-with-dynamic-model-config",
        ),
        pytest.param(
            "from pydantic import Field, TypeAdapter\n"
            "class Model(BaseModel, strict=True):\n"
            f"    value: int = Field(strict=False)  # sarj-noqa: {NoPydanticValidationOptOut.code} -- compatibility boundary\n"
            "TypeAdapter(int).validate_python('1')\n",
            [5],
            id="exact-use-site-suppression",
        ),
    ],
)
def test_validation_opt_outs(source: str, lines: list[int]) -> None:
    diagnostics = NoPydanticValidationOptOut().check(_MODEL_PATH, _IMPORTS + source)

    assert [issue.line for issue in diagnostics] == lines
    assert all(issue.severity is Severity.ERROR and not issue.fixes for issue in diagnostics)


def test_validation_near_misses(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "default-model-validation-is-a-model-choice",
            "class Model(BaseModel):\n    count: int\nclass Child(Model):\n    model_config = {'strict': True}\n",
        ),
        (
            "no-lax-annotated-metadata",
            (
                "from typing import Annotated\nfrom pydantic import Strict\n"
                "class Model(BaseModel, strict=True):\n    value: Annotated[int, Strict(True)]\n"
                "unused_metadata = Strict(False)\n"
            ),
        ),
        (
            "strict-metadata-wins",
            (
                "from typing import Annotated\nfrom pydantic import Field, Strict, StrictInt\n"
                "class Model(BaseModel, strict=True):\n"
                "    first: StrictInt = Field(strict=False)\n"
                "    second: Annotated[int, Strict(False), Strict(True)]\n"
                "    third: Annotated[int, Field(strict=False), Strict()]\n"
            ),
        ),
        (
            "schemas-without-coercive-defaults",
            (
                "from pydantic import TypeAdapter, StrictInt\n"
                "class Model(BaseModel, strict=True):\n    value: int\n"
                "model = TypeAdapter(Model)\nstrict_int = TypeAdapter(StrictInt)\n"
                "untyped = TypeAdapter(object)\n"
            ),
        ),
        (
            "strict-or-nonvalidating-adapter-uses",
            (
                "from pydantic import TypeAdapter\n"
                "inline = TypeAdapter(int).validate_python(1, strict=True)\n"
                "adapter = TypeAdapter(int)\nadapter.validate_json('1', strict=True)\nadapter.dump_python(1)\n"
                "schema = TypeAdapter(list[int]).json_schema()\n"
            ),
        ),
        (
            "json-only-adapter-with-no-coercion",
            (
                "from pydantic import TypeAdapter\n"
                """inline = TypeAdapter(dict[str, str]).validate_json('{"key":"value"}')\n"""
                "adapter = TypeAdapter(list[dict[str, object]])\n"
                """adapter.validate_json('[{"key":"value"}]')\n"""
                """adapter.validate_json('[{"key":"value"}]', strict=False)\n"""
            ),
        ),
        (
            "dynamic-configuration",
            (
                "from pydantic import TypeAdapter, validate_call\n"
                "adapter = TypeAdapter(int, config=options)\n"
                "@validate_call(**options)\ndef parse(value: int) -> int:\n    return value\n"
            ),
        ),
        (
            "strict-module-constant-and-non-model-inner-config",
            (
                "from pydantic import TypeAdapter, validate_call\n"
                "_STRICT_CONFIG = ConfigDict(strict=True)\n"
                "adapter = TypeAdapter(int, config=_STRICT_CONFIG)\n"
                "@validate_call(config=_STRICT_CONFIG)\ndef parse(value: int) -> int:\n    return value\n"
                "class Plain:\n    class Config:\n        strict = False\n"
            ),
        ),
        (
            "strict-dict-union-overrides-lax",
            (
                "from pydantic import TypeAdapter, validate_call\n"
                "_BASE = {'frozen': True}\n"
                "_STRICT_UNION = _BASE | {'strict': True}\n"
                "adapter = TypeAdapter(int, config=_STRICT_UNION)\n"
                "@validate_call(config=_BASE | {'strict': True})\ndef parse(value: int) -> int:\n    return value\n"
                "class Model(BaseModel):\n    model_config = {'strict': False} | {'strict': True}\n    count: int\n"
            ),
        ),
        (
            "shadowed-names-and-unknown-receiver",
            (
                "from pydantic import TypeAdapter, Field, validate_call\n"
                "def run(TypeAdapter, Field, validate_call, receiver):\n"
                "    TypeAdapter(int)\n    Field(strict=False)\n    validate_call()\n"
                "    receiver.model_validate({}, strict=False)\n    receiver.validate_python(1, strict=False)\n"
            ),
        ),
        (
            "custom-model-validator",
            (
                "class Parent(BaseModel, strict=True):\n"
                "    @classmethod\n    def model_validate(cls, value, *, strict):\n        return value\n"
                "class Child(Parent):\n    pass\nChild.model_validate(1, strict=False)\n"
            ),
        ),
        (
            "partial-needs-a-native-validator-and-a-lax-default",
            (
                "from functools import partial\nfrom pydantic import RootModel\n"
                "class Rows(RootModel[list[int]], strict=True):\n    pass\n"
                "class Custom(Rows):\n"
                "    @classmethod\n    def model_validate(cls, value, *, strict):\n        return value\n"
                "a = partial(Rows.model_validate, strict=True)\n"
                "b = partial(Custom.model_validate, strict=False)\n"
                "c = other(Rows.model_validate, strict=False)\n"
                "def wrap(partial):\n    return partial(Rows.model_validate, strict=False)\n"
            ),
        ),
        (
            "construction-and-copy-bypasses",
            (
                "class Model(BaseModel, strict=True):\n    value: int\n"
                "model = Model.model_construct(value='1')\nmodel.model_copy(update={'value': '2'})\n"
            ),
        ),
    ]:
        with subtests.test(case):
            assert not NoPydanticValidationOptOut().check(_MODEL_PATH, _IMPORTS + source)


@pytest.mark.parametrize(
    ("path", "prefix"),
    [
        ("tests/models.py", ""),
        ("app/test_models.py", ""),
        ("app/generated/models.py", ""),
        ("app/models.py", "# @generated\n"),
    ],
)
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + "from pydantic import Field\nfield = Field(strict=False)\n"
    assert not NoPydanticValidationOptOut().check(Path(path), source)


def test_imported_validation_method(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\n", encoding="utf-8")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "models.py").write_text(
        "from pydantic import BaseModel\n"
        "class Native(BaseModel, strict=True):\n    count: int\n"
        "class Override(Native):\n"
        "    @classmethod\n    def model_validate(cls, value, *, strict):\n        return value\n",
        encoding="utf-8",
    )
    boundary = package / "boundary.py"
    boundary.write_text(
        "from .models import Native as Model, Override\n"
        "Model.model_validate({'count': '1'}, strict=False)\n"
        "Override.model_validate({'count': '1'}, strict=False)\n"
        "def load(rows):\n"
        "    return [Model.model_validate(row, strict=False) for row in rows]\n"
        "def unrelated(receivers, row):\n"
        "    return [Model.model_validate(row, strict=False) for Model in receivers]\n"
        "class Child(Model):\n    model_config = {'strict': False}\n",
        encoding="utf-8",
    )

    findings = analyze([NoPydanticValidationOptOut.id], [boundary])

    assert [finding.line for finding in findings] == [2, 5, 9]


def test_wire_form_fields(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\n", encoding="utf-8")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "types.py").write_text(
        "import enum\nfrom typing import NewType\nfrom uuid import UUID\n"
        "class Status(enum.StrEnum):\n    ACTIVE = 'active'\n"
        "class Capability(str, enum.Enum):\n    READ = 'read'\n"
        "class Level(enum.IntEnum):\n    LOW = 1\n"
        "RunId = NewType('RunId', UUID)\nUserId = NewType('UserId', str)\n",
        encoding="utf-8",
    )
    rows = package / "rows.py"
    rows.write_text(
        "from datetime import datetime\nfrom decimal import Decimal\nfrom typing import Annotated, Optional\n"
        "import uuid\nfrom pydantic import BaseModel, ConfigDict, Field, TypeAdapter\n"
        "from .types import Capability, Level, RunId, Status, UserId\n"
        "Key = Annotated[Status, Field(strict=False)]\n"
        "class Row(BaseModel, strict=True):\n"
        "    status: Annotated[Status, Field(strict=False)]\n"
        "    run_id: Annotated[RunId, Field(strict=False)]\n"
        "    caps: Annotated[frozenset[Capability], Field(strict=False)]\n"
        "    users: tuple[UserId, ...] = Field(strict=False)\n"
        "    previous: Optional[Status] = Field(default=None, strict=False)\n"
        "    request_id: uuid.UUID | None = Field(default=None, strict=False)\n"
        "    count: Annotated[int, Field(strict=False)]\n"
        "    flag: bool = Field(strict=False)\n"
        "    amount: Annotated[Decimal, Field(strict=False)]\n"
        "    level: Annotated[Level, Field(strict=False)]\n"
        "    seen: Annotated[datetime, Field(strict=False)]\n"
        "    names: list[str] = Field(strict=False)\n"
        "    mixed: frozenset[Status | int] = Field(strict=False)\n"
        "class Lax(BaseModel):\n    model_config = ConfigDict(strict=False)\n"
        "TypeAdapter(int).validate_python('1', strict=False)\n",
        encoding="utf-8",
    )

    findings = analyze([NoPydanticValidationOptOut.id], [rows])

    assert [finding.line for finding in findings] == [15, 16, 17, 18, 19, 20, 21, 23, 24, 24]


def test_wire_form_and_validator_from_a_declared_dependency(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    files = {
        "common/pyproject.toml": '[project]\nname = "common"\n',
        "app/pyproject.toml": '[project]\nname = "app"\ndependencies = ["common"]\n',
        "common/src/shared/types.py": "from enum import StrEnum\nfrom pydantic import BaseModel\n"
        "class Status(StrEnum):\n    ACTIVE = 'active'\n"
        "class Response(BaseModel, strict=True):\n    count: int\n",
        "app/src/app/requests.py": "from typing import Annotated\nfrom pydantic import BaseModel, Field\n"
        "from shared.types import Status, Response\n"
        "class Request(BaseModel, strict=True):\n    status: Annotated[Status, Field(strict=False)]\n"
        "Response.model_validate({'count': '1'}, strict=False)\n",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")

    findings = analyze([NoPydanticValidationOptOut.id], [tmp_path / "app/src/app/requests.py"])
    assert [finding.line for finding in findings] == [6]


def test_dict_union_config_opt_outs() -> None:
    source = (
        _IMPORTS
        + "from pydantic import TypeAdapter, validate_call\n"
        + "_STRICT = ConfigDict(frozen=True, strict=True)\n"
        + "_LAX_UNION = _STRICT | {'strict': False}\n"
        + "class InlineUnion(BaseModel):\n"
        + "    model_config = _STRICT | {'strict': False}\n"
        + "    count: int\n"
        + "class NamedUnion(BaseModel):\n"
        + "    model_config = _LAX_UNION\n"
        + "    count: int\n"
        + "adapter = TypeAdapter(int, config=_STRICT | {'strict': False})\n"
        + "@validate_call(config=_LAX_UNION)\n"
        + "def parse(value: int) -> int:\n"
        + "    return value\n"
    )
    findings = NoPydanticValidationOptOut().check(_MODEL_PATH, source)
    assert [finding.line for finding in findings] == [6, 9, 11, 12]


def test_dict_spread_generic_models_and_wrapped_adapter_schemas() -> None:
    source = (
        _IMPORTS
        + "from typing import Annotated, Generic, Optional, TypeVar, Union\n"
        + "from pydantic import Field, Strict, TypeAdapter, validate_call\n"
        + "T = TypeVar('T')\n"
        + "_LAX_DICT = {'strict': False}\n"
        + "_FROZEN_DICT = {'frozen': True}\n"
        + "_STRICT_DICT = {'strict': True}\n"
        + "class SpreadModel(BaseModel):\n"
        + "    model_config = {**_LAX_DICT, 'frozen': True}\n"
        + "class OverriddenSpread(BaseModel):\n"
        + "    model_config = {**_LAX_DICT, **_STRICT_DICT}\n"
        + "class Box(BaseModel, Generic[T]):\n"
        + "    model_config = {'strict': False}\n"
        + "    item: T\n"
        + "Box[int].model_validate({'item': '1'}, strict=False)\n"
        + "opt_adapter = TypeAdapter(Optional[int])\n"
        + "union_adapter = TypeAdapter(Union[int, None])\n"
        + "ann_adapter = TypeAdapter(Annotated[int, Field(gt=0)])\n"
        + "strict_ann_adapter = TypeAdapter(Annotated[int, Strict()])\n"
        + "spread_adapter = TypeAdapter(int, config={**_FROZEN_DICT, 'extra': 'forbid'})\n"
        + "strict_spread_adapter = TypeAdapter(int, config={**_LAX_DICT, **_STRICT_DICT})\n"
        + "opt_str_json = TypeAdapter(Optional[str]).validate_json('\"ok\"')\n"
        + "@validate_call(config={**_FROZEN_DICT, 'extra': 'forbid'})\n"
        + "def parse(value: int) -> int:\n"
        + "    return value\n"
    )
    findings = NoPydanticValidationOptOut().check(_MODEL_PATH, source)
    assert [finding.line for finding in findings] == [9, 13, 15, 16, 17, 18, 20, 23]


def test_subscripted_adapters() -> None:
    source = (
        "import pydantic as p\n"
        "adapter = p.TypeAdapter[int](int)\n"
        "checked = p.TypeAdapter[int](int, config=p.ConfigDict(strict=True))\n"
        "checked.validate_python('1', strict=False)\n"
        "lax = p.TypeAdapter[int](int, config=p.ConfigDict(strict=False))\n"
        "union = p.TypeAdapter[int | str](int | str, config=p.ConfigDict(strict=False))\n"
        "plain_union = p.TypeAdapter(int | str, config=p.ConfigDict(strict=False))\n"
    )
    findings = NoPydanticValidationOptOut().check(_MODEL_PATH, source)
    assert [finding.line for finding in findings] == [2, 4, 5, 6, 7]


def test_json_value_adapters() -> None:
    source = (
        "import pydantic as p\n"
        "rows = p.TypeAdapter(list[p.JsonValue])\n"
        "rows.validate_json(payload)\n"
        "quiet = p.TypeAdapter(dict[str, p.JsonValue], config=p.ConfigDict(hide_input_in_errors=True))\n"
        "quiet.validate_json(payload)\n"
        "p.TypeAdapter(list[p.JsonValue]).validate_python(payload)\n"
        "p.TypeAdapter(list[p.JsonValue], config=p.ConfigDict(coerce_numbers_to_str=True)).validate_json(payload)\n"
        "p.TypeAdapter(list[p.JsonValue], config=p.ConfigDict(strict=False)).validate_json(payload)\n"
    )
    findings = NoPydanticValidationOptOut().check(_MODEL_PATH, source)
    assert [finding.line for finding in findings] == [6, 7, 8]
