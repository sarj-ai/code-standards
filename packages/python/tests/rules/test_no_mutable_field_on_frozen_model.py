from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_mutable_field_on_frozen_model import NoMutableFieldOnFrozenModel


def _check(source: str, path: str = "app/models.py"):
    return NoMutableFieldOnFrozenModel().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoMutableFieldOnFrozenModel, analyze)


@pytest.mark.parametrize(
    ("field_annotation", "expected_snippet"),
    [
        ("list[str]", "tuple[T, ...]"),
        ("list[str] | None", "tuple[T, ...]"),
        ("Optional[list[int]]", "tuple[T, ...]"),
        ("dict[str, int]", "Mapping[K, V]"),
        ("dict[str, int] | None", "Mapping[K, V]"),
        ("set[str]", "frozenset[T]"),
        ("Annotated[list[str], 'meta']", "tuple[T, ...]"),
        ("defaultdict[str, int]", "Mapping[K, V]"),
        ("deque[int]", "tuple[T, ...]"),
    ],
)
def test_flags_mutable_fields_on_frozen_dataclass(field_annotation: str, expected_snippet: str) -> None:
    source = f"""\
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Annotated, Optional


@dataclass(frozen=True)
class Snapshot:
    items: {field_annotation}
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ728"
    assert findings[0].severity is Severity.WARNING
    assert expected_snippet in findings[0].message


@pytest.mark.parametrize(
    "config_line",
    [
        "model_config = ConfigDict(frozen=True)",
        "model_config = {'frozen': True}",
        "class Config:\n        frozen = True",
    ],
)
def test_flags_mutable_fields_on_frozen_pydantic_model(config_line: str) -> None:
    source = f"""\
from pydantic import BaseModel, ConfigDict


class ApiPayload(BaseModel):
    {config_line}
    tags: list[str]
    metadata: dict[str, str]
    scopes: set[str]
"""
    findings = _check(source)
    assert len(findings) == 3
    assert all(f.code == "SARJ728" and f.severity is Severity.WARNING for f in findings)
    assert "Pydantic v2" in findings[0].message
    assert "Mapping[K, V]" in findings[1].message
    assert "frozenset[T]" in findings[2].message


def test_flags_inherited_frozen_pydantic_and_dataclass_models() -> None:
    source = """\
from dataclasses import dataclass
from pydantic import BaseModel, ConfigDict


class FrozenBase(BaseModel):
    model_config = ConfigDict(frozen=True)


class ChildModel(FrozenBase):
    entries: list[str]


@dataclass(frozen=True)
class FrozenRecord:
    name: str


@dataclass
class ChildRecord(FrozenRecord):
    labels: set[str]
"""
    findings = _check(source)
    assert len(findings) == 2
    assert {f.line for f in findings} == {10, 20}


def test_flags_pydantic_dataclass_and_type_alias() -> None:
    source = """\
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

type StringList = list[str]


@dataclass(config=ConfigDict(frozen=True))
class WireEnvelope:
    headers: StringList
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 9


@pytest.mark.parametrize(
    "source",
    [
        """\
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class ImmutableRecord:
    tags: tuple[str, ...]
    flags: frozenset[str]
    attrs: Mapping[str, str]
    seq: Sequence[int]
    proxy: MappingProxyType[str, int]
""",
        """\
from dataclasses import dataclass


@dataclass
class MutableRecord:
    tags: list[str]
    attrs: dict[str, str]
""",
        """\
from pydantic import BaseModel, ConfigDict


class MutableModel(BaseModel):
    model_config = ConfigDict(frozen=False)
    tags: list[str]
""",
        """\
from dataclasses import InitVar, dataclass
from typing import ClassVar


@dataclass(frozen=True)
class WithNonFields:
    shared: ClassVar[list[str]] = []
    seed: InitVar[list[str]]
    name: str
""",
        """\
from pydantic import BaseModel, ConfigDict, PrivateAttr


class WithPrivateAttr(BaseModel):
    model_config = ConfigDict(frozen=True)
    _cache: dict[str, str] = PrivateAttr(default_factory=dict)
    name: str
""",
        """\
from dataclasses import dataclass


@dataclass(frozen=True)
class Suppressed:
    tags: list[str]  # sarj-noqa: SARJ728 -- external framework requires list
""",
        "# @generated\nfrom dataclasses import dataclass\n@dataclass(frozen=True)\nclass Gen:\n    tags: list[str]\n",
        "def broken(:\n",
    ],
)
def test_accepts_immutable_non_frozen_non_field_and_excluded_cases(source: str) -> None:
    assert _check(source) == []


def test_skips_test_files() -> None:
    source = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class Fixture:
    tags: list[str]
"""
    assert _check(source, path="tests/test_models.py") == []


def test_flags_bytearray_on_frozen_dataclass_and_pydantic_model() -> None:
    source = """\
from dataclasses import dataclass
from pydantic import BaseModel, ConfigDict


@dataclass(frozen=True)
class BufferRecord:
    payload: bytearray


class ApiPayload(BaseModel):
    model_config = ConfigDict(frozen=True)
    raw: bytearray | None = None
"""
    findings = _check(source)
    assert len(findings) == 2
    assert {f.line for f in findings} == {7, 12}
    assert all(
        f.code == "SARJ728"
        and f.severity is Severity.WARNING
        and "mutable byte sequence" in f.message
        and "`bytes`" in f.message
        for f in findings
    )


@pytest.mark.parametrize(
    "source",
    [
        """\
from pydantic import BaseModel, ConfigDict

_FROZEN_CONFIG = ConfigDict(frozen=True)


class OrderRecord(BaseModel):
    model_config = _FROZEN_CONFIG
    items: list[str]
""",
        """\
from typing import ClassVar
from pydantic import BaseModel, ConfigDict

_FROZEN_CONFIG = ConfigDict(frozen=True)


class OrderRecord(BaseModel):
    model_config: ClassVar[ConfigDict] = _FROZEN_CONFIG
    items: list[str]
""",
        """\
from pydantic import BaseModel, ConfigDict

_FROZEN_CONFIG = ConfigDict(frozen=True)


class OrderRecord(BaseModel):
    model_config = ConfigDict(**_FROZEN_CONFIG, extra="forbid")
    items: list[str]
""",
        """\
from pydantic import BaseModel

_FROZEN_DICT = {"frozen": True}


class OrderRecord(BaseModel):
    model_config = {**_FROZEN_DICT, "extra": "forbid"}
    items: list[str]
""",
        """\
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

_FROZEN_CONFIG = ConfigDict(frozen=True)


@dataclass(config=_FROZEN_CONFIG)
class ConfigWrapper:
    items: list[str]
""",
    ],
)
def test_flags_module_level_frozen_config_constants(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ728"
    assert "items" in findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        """\
from pydantic import BaseModel, ConfigDict

_FROZEN_CONFIG = ConfigDict(frozen=True)


class MutableOverride(BaseModel):
    model_config = ConfigDict(**_FROZEN_CONFIG, frozen=False)
    items: list[str]
""",
        """\
from pydantic import BaseModel, ConfigDict


class FrozenBase(BaseModel):
    model_config = ConfigDict(frozen=True)


class MutableChild(FrozenBase):
    model_config = ConfigDict(frozen=False)
    items: list[str]
""",
    ],
)
def test_accepts_explicit_unfrozen_override(source: str) -> None:
    assert _check(source) == []


def test_flags_frozen_root_models_with_mutable_containers() -> None:
    source = """\
from pydantic import ConfigDict, RootModel

_FROZEN_CONFIG = ConfigDict(frozen=True)


class ItemBatch(RootModel[list[str]]):
    model_config = ConfigDict(frozen=True)


class ConfigMap(RootModel[dict[str, int]]):
    model_config = _FROZEN_CONFIG
"""
    findings = _check(source)
    assert len(findings) == 2
    assert [(f.line, f.col) for f in findings] == [(6, 1), (10, 1)]
    assert "`ItemBatch`" in findings[0].message
    assert "`root`" in findings[0].message
    assert "`ConfigMap`" in findings[1].message
    assert "`root`" in findings[1].message


@pytest.mark.parametrize(
    "source",
    [
        """\
from pydantic import ConfigDict, RootModel


class FrozenRootTuple(RootModel[tuple[str, ...]]):
    model_config = ConfigDict(frozen=True)
""",
        """\
from pydantic import RootModel


class MutableRootList(RootModel[list[str]]):
    pass
""",
        """\
from pydantic import ConfigDict, RootModel


class ItemBatch(RootModel[list[str]]):  # sarj-noqa: SARJ728 -- external contract
    model_config = ConfigDict(frozen=True)
""",
    ],
)
def test_accepts_immutable_mutable_and_suppressed_root_models(source: str) -> None:
    assert _check(source) == []


def test_explicit_root_field_on_frozen_root_model_reports_once() -> None:
    source = """\
from pydantic import ConfigDict, RootModel


class ItemBatch(RootModel[list[str]]):
    model_config = ConfigDict(frozen=True)
    root: list[str]
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 6
    assert "`root`" in findings[0].message


def test_generic_pep695_type_aliases_and_cycle_guard() -> None:
    source = """\
from pydantic import BaseModel, ConfigDict

type Localized[T] = dict[str, T]
type Loop[T] = Loop[T]


class ApiPayload(BaseModel):
    model_config = ConfigDict(frozen=True)
    labels: Localized[str]
    cycle: Loop[int]
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 9
    assert "`labels`" in findings[0].message
    assert "Mapping[K, V]" in findings[0].message


def test_dataclass_private_init_and_stringified_non_field_precision() -> None:
    source = """\
from dataclasses import InitVar, KW_ONLY, dataclass, field


@dataclass(frozen=True)
class ConfigWrapper:
    _cache: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    seed: "InitVar[list[str]]"
    _: "KW_ONLY"
    _items: list[str]
    items: list[str] = field(default_factory=list, init=False)
"""
    findings = _check(source)
    assert [(f.line, f.code) for f in findings] == [(9, "SARJ728"), (10, "SARJ728")]


def test_nested_class_sharing_frozen_model_name_and_generic_frozen_bases() -> None:
    source = """\
from dataclasses import dataclass
from typing import Generic, TypeVar
from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class OrderSummary(BaseModel):
    model_config = ConfigDict(frozen=True)
    order_id: str


def build_helper() -> type:
    class OrderSummary:
        items: list[str]

    return OrderSummary


class FrozenBase(BaseModel, Generic[T]):
    model_config = ConfigDict(frozen=True)
    value: T


class GenericChild(FrozenBase[str]):
    items: list[str]


@dataclass(frozen=True)
class FrozenRecord(Generic[T]):
    value: T


@dataclass
class GenericRecordChild(FrozenRecord[str]):
    tags: set[str]
"""
    findings = _check(source)
    assert [f.line for f in findings] == [26, 36]


def test_frozenset_without_frozen_keyword_returns_empty() -> None:
    source = """\
from dataclasses import dataclass


@dataclass
class FeatureFlags:
    enabled: frozenset[str]
    items: list[str]
"""
    assert _check(source) == []
