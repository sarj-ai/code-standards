from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_mutable_field_on_frozen_model import NoMutableFieldOnFrozenModel


def _check(source: str, path: str = "app/models.py"):
    return NoMutableFieldOnFrozenModel().check(Path(path), source)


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
    assert findings[0].severity is Severity.ERROR
    assert expected_snippet in findings[0].message


def test_flags_dict_default_factories_on_mapping_fields_of_frozen_dataclasses() -> None:
    source = """\
import builtins as bi
import collections.abc as abc
from dataclasses import dataclass as record, field as entry
from typing import Mapping as Map


@record(frozen=True, slots=True)
class Snapshot:
    simple: Map[str, int] = entry(default_factory=dict)
    parameterized: abc.Mapping[str, int] = entry(default_factory=dict[str, int])
    qualified: "Map[str, int]" = entry(default_factory=bi.dict[str, int])
"""
    findings = _check(source)
    assert [(finding.line, finding.code, finding.severity) for finding in findings] == [
        (9, "SARJ728", Severity.WARNING),
        (10, "SARJ728", Severity.WARNING),
        (11, "SARJ728", Severity.WARNING),
    ]
    assert all("MappingProxyType(dict(value))" in finding.message for finding in findings)


@pytest.mark.parametrize(
    ("header", "decorators"),
    [
        ("from typing import final", "@final\n@dataclass(frozen=True)"),
        ("from typing import final", "@dataclass(frozen=True)\n@final"),
        ("from typing_extensions import final as sealed", "@sealed\n@dataclass(frozen=True)"),
        ("import typing as t", "@t.final\n@dataclass(frozen=True)"),
    ],
)
def test_final_does_not_hide_mutable_default_factories(header: str, decorators: str) -> None:
    source = f"""\
from collections.abc import Mapping
from dataclasses import dataclass, field
{header}
from app.types import Items


{decorators}
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=dict)
    items: Items = field(default_factory=list)
"""
    assert [(finding.line, finding.severity) for finding in _check(source)] == [
        (10, Severity.WARNING),
        (11, Severity.WARNING),
    ]


@pytest.mark.parametrize(
    ("header", "decorators"),
    [
        ("from app.decorators import final", "@final\n@dataclass(frozen=True)"),
        ("def final(cls): return freeze_defaults(cls)", "@final\n@dataclass(frozen=True)"),
        (
            "from typing import final\nif FREEZE:\n    from app.decorators import final",
            "@final\n@dataclass(frozen=True)",
        ),
        ("from typing import final", "@final\n@freeze_defaults\n@dataclass(frozen=True)"),
        ("from typing import final", "@dataclass(frozen=True)\n@freeze_defaults\n@final"),
        ("from typing import runtime_checkable", "@runtime_checkable\n@dataclass(frozen=True)"),
        ("from typing import final", "@final"),
    ],
)
def test_unknown_decorators_keep_default_factories_quiet(header: str, decorators: str) -> None:
    source = f"""\
from collections.abc import Mapping
from dataclasses import dataclass, field
from app.decorators import FREEZE, freeze_defaults
{header}


{decorators}
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=dict)
"""
    assert _check(source) == []


@pytest.mark.parametrize("bases", ["Base", "metaclass=Meta"])
def test_final_class_with_a_base_or_metaclass_keeps_default_factories_quiet(bases: str) -> None:
    source = f"""\
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import final
from app.bases import Base, Meta


@final
@dataclass(frozen=True)
class Snapshot({bases}):
    entries: Mapping[str, int] = field(default_factory=dict)
"""
    assert _check(source) == []


def test_final_shadowed_by_a_parameter_keeps_default_factories_quiet() -> None:
    source = """\
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import final


def build(final):
    @final
    @dataclass(frozen=True)
    class Snapshot:
        entries: Mapping[str, int] = field(default_factory=dict)

    return Snapshot
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    ("annotation", "factory", "kind"),
    [
        ("Properties", "dict[str, int]", "dict"),
        ("Mapping[str, int]", "dict", "dict"),
        ("models.Items[str]", "list[str]", "list"),
        ('"Names | None"', "set", "set"),
        ("Properties", "bi.dict", "dict"),
        ("aliases.Items", "list", "list"),
        ("RelativeItems", "list", "list"),
        ("GenericItems[str]", "list", "list"),
    ],
)
def test_warns_without_suggesting_a_replacement_for_imported_types(annotation: str, factory: str, kind: str) -> None:
    source = f"""\
import builtins as bi
import app.models as models
from dataclasses import dataclass as record, field as entry
from app.types import Mapping, Properties, Tags as Names
from app import aliases
from .types import RelativeItems

type GenericItems[T] = models.Items[T]

@record(frozen=True, slots=True)
class Snapshot:
    data: {annotation} = entry(default_factory={factory})
"""
    (finding,) = _check(source)
    assert (finding.line, finding.code, finding.severity) == (12, "SARJ728", Severity.WARNING)
    assert f"field `data` a mutable `{kind}` default" in finding.message
    assert "Mapping" not in finding.message
    assert finding.fixes == ()


def test_skips_private_non_init_and_unproven_factories_for_imported_types() -> None:
    source = """\
from dataclasses import dataclass, field as entry
from app.types import Items
from app.factories import set
from typing import Final

INCLUDE: Final = False
OPTIONS = {"init": False}

@dataclass(frozen=True)
class Snapshot:
    _cache: Items = entry(default_factory=dict, init=False)
    _hidden: Items = entry(default_factory=dict, init=INCLUDE)
    _options: Items = entry(default_factory=dict, **OPTIONS)
    frozen: Items = entry(default_factory=tuple)
    custom: Items = entry(default_factory=set)
    list = tuple
    shadowed: Items = entry(default_factory=list)
    ignored: Items = entry(default_factory=dict)  # sarj-noqa: SARJ728 -- fixture suppression
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "rebind",
    [
        "from builtins import tuple as empty",
        "from app.builders import field as entry",
        "from app.builders import dataclass as record",
    ],
)
def test_skips_factory_fallback_for_conditionally_rebound_imports(rebind: str) -> None:
    source = f"""\
from builtins import list as empty
from dataclasses import dataclass as record, field as entry
from app.types import Items
import sys

if sys.version_info >= (3, 12):
    {rebind}

@record(frozen=True)
class Snapshot:
    items: Items = entry(default_factory=empty[str])
"""
    assert _check(source) == []


def test_skips_factory_fallback_when_the_class_rebinds_the_field() -> None:
    source = """\
from dataclasses import dataclass, field
import sys
from app.types import Items

@dataclass(frozen=True)
class Snapshot:
    items: Items = field(default_factory=list[str])
    if sys.version_info >= (3, 12):
        items = field(default_factory=tuple[str, ...])
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    ("setup", "declaration", "override"),
    [
        ("", "items: Values[str] = field(default_factory=list)", "items.default_factory = tuple"),
        (
            "from builtins import list as __default\n_Snapshot__default = tuple",
            "items: Values[str] = field(default_factory=__default)",
            "",
        ),
        (
            "from builtins import list as _Snapshot__default",
            "__default = tuple",
            "items: Values[str] = field(default_factory=_Snapshot__default)",
        ),
        ("", "__items: Values[str] = field(default_factory=list)", "_Snapshot__items = field(default_factory=tuple)"),
        ("", "_Snapshot__items: Values[str] = field(default_factory=list)", "__items = field(default_factory=tuple)"),
    ],
)
def test_skips_mutated_or_mangled_factory_bindings(setup: str, declaration: str, override: str) -> None:
    source = f"""\
from collections.abc import Reversible as Values
from dataclasses import dataclass, field
{setup}

@dataclass(frozen=True)
class Snapshot:
    {declaration}
    {override}
"""
    assert _check(source) == []


def test_known_read_only_types_keep_their_warnings_and_suggestions_for_indirect_init() -> None:
    source = """\
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

INCLUDE: Final = True

@dataclass(frozen=True)
class Snapshot:
    _names: Sequence[str] = field(default_factory=list[str], init=INCLUDE)
    _tags: Sequence[str] = field(default_factory=list[str], **{"repr": False})
"""
    findings = _check(source)
    assert len(findings) == 2
    assert all(finding.severity is Severity.WARNING and finding.fixes for finding in findings)
    assert all("Use an empty tuple default" in finding.message for finding in findings)


def test_keeps_annotation_diagnostics_ahead_of_the_factory_fallback() -> None:
    source = """\
from collections.abc import Iterable
from dataclasses import dataclass, field
from app.types import Items

@dataclass(frozen=True)
class Snapshot:
    public: Items = field(default_factory=dict, init=False)
    _input: Items = field(default_factory=list, init=True)
    mutable: list[str] = field(default_factory=list)
    nested: Iterable[list[str]] = field(default_factory=dict)
"""
    public, private, mutable, nested = _check(source)
    assert "field `public` a mutable `dict` default" in public.message
    assert "field `_input` a mutable `list` default" in private.message
    assert mutable.severity is Severity.ERROR
    assert "nested mutable sequence" in nested.message


def test_skips_imported_type_when_initializer_freezes_the_default() -> None:
    source = """\
from dataclasses import dataclass, field
from app.types import Items

@dataclass(frozen=True)
class Snapshot:
    items: Items = field(default_factory=list)

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.factories import dict

@dataclass(frozen=True)
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=dict)
""",
        """\
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

@dataclass(frozen=True)
class Snapshot:
    dict = staticmethod(lambda: MappingProxyType({}))
    entries: Mapping[str, int] = field(default_factory=dict)
""",
        """\
from collections.abc import Mapping
from dataclasses import dataclass, field

def build_type(dict):
    @dataclass(frozen=True)
    class Snapshot:
        entries: Mapping[str, int] = field(default_factory=dict[str, int])
    return Snapshot
""",
        """\
from dataclasses import dataclass, field
from app.types import Mapping
from types import MappingProxyType

@dataclass(frozen=True)
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))
""",
        """\
from collections.abc import Mapping
from dataclasses import dataclass
from app.factories import field

@dataclass(frozen=True)
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=dict)
""",
        """\
from collections.abc import Mapping
from dataclasses import field
from pydantic.dataclasses import dataclass

@dataclass(frozen=True)
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=dict)
""",
        """\
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

@dataclass(frozen=True)
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=dict[str, int])

    def __post_init__(self) -> None:
        object.__setattr__(self, "entries", MappingProxyType(dict(self.entries)))
""",
        """\
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

@dataclass(frozen=True)
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))
""",
        """\
from collections.abc import Mapping
from dataclasses import InitVar, dataclass, field
from typing import ClassVar

@dataclass(frozen=True)
class Snapshot:
    seed: InitVar[Mapping[str, int] | None] = None
    shared: ClassVar[Mapping[str, int]] = {}
    entries: Mapping[str, int] = field(default_factory=dict)  # sarj-noqa: SARJ728 -- fixture suppression
""",
        """\
from collections.abc import Mapping
from dataclasses import dataclass, field

@dataclass(frozen=True, init=False)
class Snapshot:
    entries: Mapping[str, int] = field(default_factory=dict)
""",
    ],
)
def test_skips_unproven_or_normalized_mapping_defaults(source: str) -> None:
    assert _check(source) == []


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
    assert all(f.code == "SARJ728" and f.severity is Severity.ERROR for f in findings)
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
        and f.severity is Severity.ERROR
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


@pytest.mark.parametrize(
    ("header", "base"),
    [
        ("from typing import NamedTuple", "NamedTuple"),
        ("import typing", "typing.NamedTuple"),
        ("from typing_extensions import NamedTuple", "NamedTuple"),
    ],
)
def test_flags_mutable_fields_on_named_tuple(header: str, base: str) -> None:
    source = f"""\
{header}


class RecoveryPlan({base}):
    values: dict[str, str]
    unresolved: list[str]
    note: str
"""
    findings = _check(source)
    assert [(f.line, f.code) for f in findings] == [(5, "SARJ728"), (6, "SARJ728")]
    assert "NamedTuple `RecoveryPlan`" in findings[0].message
    assert "Mapping[K, V]" in findings[0].message
    assert "tuple[T, ...]" in findings[1].message


def test_flags_generic_named_tuple_without_frozen_word() -> None:
    source = """\
from typing import NamedTuple


class SectionRead[T](NamedTuple):
    available: bool
    items: list[T]
"""
    assert [f.line for f in _check(source)] == [6]


def test_named_tuple_with_read_only_fields_returns_empty() -> None:
    source = """\
from collections.abc import Mapping, Sequence
from typing import NamedTuple


class EndpointShape(NamedTuple):
    username: str | None
    addresses: Sequence[str]
    sets_by_id: Mapping[int, str]
    tags: frozenset[str]
    ids: tuple[int, ...]
"""
    assert _check(source) == []


def test_ignores_classes_named_like_named_tuple_from_other_modules() -> None:
    source = """\
from app.records import NamedTuple


class Accumulator(NamedTuple):
    items: list[str]


class Plain:
    items: list[str]
"""
    assert _check(source) == []


def test_ignores_named_tuple_in_tests() -> None:
    source = """\
from typing import NamedTuple


class Seeded(NamedTuple):
    calls: list[str]
"""
    assert _check(source, path="tests/test_calls.py") == []


def test_skips_named_tuple_accumulator_fields_mutated_in_the_module() -> None:
    source = """\
from typing import NamedTuple


class Bundle(NamedTuple):
    tools: list[str]
    widths: list[int]
    labels: dict[str, str]
    names: list[str]


def fill(bundle: Bundle) -> None:
    bundle.tools.append("search")
    bundle.widths[0] += 1
    bundle.labels["a"] = "b"
"""
    assert [f.line for f in _check(source)] == [8]


def test_warns_when_only_an_unrelated_instance_mutates_the_same_field_name() -> None:
    source = """\
from dataclasses import dataclass, field
from typing import NamedTuple, final


class Snapshot(NamedTuple):
    messages: list[str]
    counts: dict[str, int]
    tags: set[str]
    names: tuple[str, ...]
    pending: list[str]
    ignored: list[str]  # sarj-noqa: SARJ728 -- external contract
"""
    findings = _check(
        source
        + """

@final
@dataclass(slots=True)
class Builder:
    key: int
    messages: list[str] = field(default_factory=list[str])
    counts: dict[str, int] = field(default_factory=dict)
    tags: set[str] = field(default_factory=set)
    names: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)

    async def record(self, /, value: str) -> None:
        self.key = 2
        self.messages = [old for old in self.messages if old != value]
        self.messages.append(value)
        self.messages.clear()
        self.counts[value] = 1
        self.tags |= {value}
        self.names.append(value)
        self.ignored.append(value)


builder = Builder(1)
"""
    )
    assert [(f.line, f.severity) for f in findings] == [
        (6, Severity.WARNING),
        (7, Severity.WARNING),
        (8, Severity.WARNING),
        (10, Severity.ERROR),
    ]
    assert [f.message for f in findings] == [f.message for f in _check(source)]
    assert all(not f.fixes for f in findings)


def test_warns_on_directly_returned_snapshots_with_read_only_uses() -> None:
    source = """\
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import NamedTuple


class Snapshot(NamedTuple):
    items: list[int]
    counts: dict[int, int]


@dataclass
class Builder:
    items: list[int] = field(default_factory=list)
    counts: dict[int, int] = field(default_factory=dict)

    def record(self, batch):
        self.items.extend(batch.items)
        self.counts.setdefault(1, 0)

    def build(self) -> Snapshot:
        return Snapshot(self.items, dict(self.counts.items()))


def total(items: Sequence[int]) -> int:
    return sum(items)


def render(row: Snapshot):
    if row.items:
        return total(row.items), len(row.items)
    return None
"""
    assert [f.severity for f in _check(source)] == [Severity.WARNING, Severity.WARNING]


def test_preserves_possible_accumulators_alongside_unrelated_mutations(subtests: pytest.Subtests) -> None:
    for other_use in [
        "row = Snapshot([])",
        "alias = Snapshot",
        "def record(row: Snapshot): return len(row.items)",
        "def record(self): self.items.clear()",
        "def record(row): row.items.clear()",
        "def record(row): row.items[0] = 1",
        "def record(row): row.items += [1]",
        "def record(row): alias = row.items; alias.clear()",
        "def record(row): alias: list[int] = row.items; alias.clear()",
        "def record(row): (alias := row.items).clear()",
        "def clear(values): values.clear()\ndef record(row): clear(row.items)",
        "class Child(Snapshot):\n    def record(self): self.items.clear()",
        "class Child(Builder, Snapshot): pass",
        "Builder.record(Snapshot([]))",
        "register(Builder)",
        "Builder('key', snapshot.items)",
        "Builder('key', items=snapshot.items)",
        "Builder(key='key')",
        "Builder(*args)",
        "Builder(**options)",
        "replace(Builder('key'), items=snapshot.items)",
        "replace(Builder('key'), **snapshot._asdict())",
        "setattr(builder, 'items', snapshot.items)",
        "object.__setattr__(builder, 'items', snapshot.items)",
        "builder.items = snapshot[0]",
        "builder.items = shared = []",
        "builder.items, = snapshot",
        "del builder.items",
    ]:
        with subtests.test(other_use=other_use):
            source = f"""\
from dataclasses import dataclass, field
from typing import NamedTuple


class Snapshot(NamedTuple):
    items: list[int]


@dataclass
class Builder:
    key: str
    items: list[int] = field(default_factory=list)

    def record(self):
        self.items.append(1)


{other_use}
"""
            assert _check(source) == []


def test_preserves_possible_mutations_of_directly_returned_records(subtests: pytest.Subtests) -> None:
    for use in [
        "items, = row; items.clear()",
        "row[0].clear()",
        "write = row.items.add; write(1)",
        "row.items.difference_update({1})",
        "set.add(row.items, 1)",
        "store(row.items)",
        "writer.store(row.items)",
        "Writer(row.items).record(1)",
        "Writer(shared).record(1)",
        "row = Snapshot(set())",
    ]:
        with subtests.test(use=use):
            source = f"""\
from dataclasses import dataclass, field
from typing import ClassVar as Shared, NamedTuple


class Snapshot(NamedTuple):
    items: set[int]


@dataclass
class Writer:
    label: Shared[str]
    items: set[int] = field(default_factory=set)

    def record(self, value):
        self.items.add(value)

    def build(self) -> Snapshot:
        return Snapshot(self.items)


def store(items: set[int]) -> None:
    items |= {{1}}


def update(row: Snapshot):
    {use}
"""
            assert _check(source) == []


def test_preserves_ambiguous_self_mutations(subtests: pytest.Subtests) -> None:
    for member in [
        "@staticmethod\n    def record(self): self.items.clear()",
        "def record(self: Snapshot): self.items.clear()",
        "def record(obj, self): self.items.clear()",
        "def record(self, row): self = row; self.items.clear()",
        "def record(self): self.child.items.clear()",
        "def record(*, self): self.items.clear()",
        "def record(self):\n        def reset(row):\n            nonlocal self\n            self = row\n        reset(Snapshot([]))\n        self.items.clear()",
        "def __post_init__(self): self.items.clear()",
        "items = property(lambda self: row.items)\n    def record(self): self.items.clear()",
        "@dataclass\n    class Inner:\n        items: list[int] = field(default_factory=list)\n        def fill(self): self.items.append(1)",
    ]:
        with subtests.test(member=member):
            source = f"""\
from dataclasses import dataclass, field
from typing import NamedTuple


class Snapshot(NamedTuple):
    items: list[int]


@dataclass
class Builder:
    items: list[int] = field(default_factory=list)
    {member}
"""
            assert _check(source) == []


def test_requires_an_independent_dataclass_factory(subtests: pytest.Subtests) -> None:
    for owner in [
        "@dataclass\nclass Builder:\n    items: list[int]",
        "@dataclass\nclass Builder:\n    @property\n    def items(self): return row.items",
        "class Builder:\n    def __init__(self, row): self.items, = row",
        "class Builder:\n    items: list[int] = field(default_factory=list)",
        "@wrap\n@dataclass\nclass Builder:\n    items: list[int] = field(default_factory=list)",
        "@dataclass\nclass Builder(Base):\n    items: list[int] = field(default_factory=list)",
        "@dataclass\nclass Builder(metaclass=Meta):\n    items: list[int] = field(default_factory=list)",
        "@dataclass(kw_only=True)\nclass Builder:\n    key: str\n    items: list[int] = field(default_factory=list, kw_only=False)",
        "@dataclass\nclass Builder:\n    _: KW_ONLY\n    key: str\n    items: list[int] = field(default_factory=list, kw_only=False)",
    ]:
        with subtests.test(owner=owner):
            source = f"""\
from dataclasses import KW_ONLY, dataclass, field
from typing import NamedTuple


class Snapshot(NamedTuple):
    items: list[int]


{owner}

    def record(self):
        self.items.append(1)
"""
            assert _check(source) == []


def test_accumulator_skip_does_not_change_frozen_dataclasses() -> None:
    source = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class Bundle:
    tools: list[str]


def fill(bundle: Bundle) -> None:
    bundle.tools.append("search")
"""
    assert [f.line for f in _check(source)] == [6]


def test_skips_named_tuple_handles_passed_to_mutating_module_functions() -> None:
    source = """\
from typing import NamedTuple


class Site(NamedTuple):
    node: dict[str, object]
    owner: dict[str, object] | None
    labels: list[str]
    tags: list[str]
    notes: list[str]


def _relabel(node: dict[str, object], labels: list[str]) -> None:
    node.pop("enum", None)
    node["description"] = ", ".join(labels)


def _release(*, owner: dict[str, object], tags: list[str]) -> None:
    owner["required"] = []
    tags = sorted(tags)
    tags.append("x")


def _copy(notes: list[str]) -> None:
    notes = list(notes)
    notes.append("x")


def fold(site: Site) -> None:
    _relabel(site.node, site.labels)
    if site.owner is not None:
        _release(owner=site.owner, tags=site.tags)
    _copy(site.notes)
"""
    assert [f.line for f in _check(source)] == [7, 8, 9]


def test_mutating_function_skip_does_not_change_frozen_dataclasses() -> None:
    source = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class Site:
    node: dict[str, object]


def _relabel(node: dict[str, object]) -> None:
    node["description"] = "x"


def fold(site: Site) -> None:
    _relabel(site.node)
"""
    assert [f.line for f in _check(source)] == [6]


@pytest.mark.parametrize(
    "root",
    ["dict[str, JsonValue]", "list[object]", "dict[str, Any]", "list[Schema]"],
)
def test_leaves_open_json_root_parsers_to_sarj552(root: str) -> None:
    source = f"""\
from collections.abc import Mapping
from typing import Any

from pydantic import ConfigDict, JsonValue, RootModel

type Schema = Mapping[str, object]


class Payload(RootModel[{root}]):
    model_config = ConfigDict(frozen=True)
"""
    assert _check(source) == []


def test_strict_model_sequence_advice_names_sequence() -> None:
    source = """\
from pydantic import BaseModel, ConfigDict


class SelectionRequest(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    words: list[str]
"""
    findings = _check(source)
    assert len(findings) == 1
    assert "use `Sequence[T]`" in findings[0].message
    assert "strict mode rejects a list for `tuple[T, ...]`" in findings[0].message


@pytest.mark.parametrize(
    ("annotation", "expected_fragment"),
    [
        ("tuple[dict[str, str], ...]", "nested mutable mapping"),
        ("Mapping[str, list[str]]", "nested mutable sequence"),
        ("Sequence[set[int]]", "nested mutable set"),
        ("tuple[Mapping[str, list[str]], ...]", "nested mutable sequence"),
        ("Mapping[str, bytearray] | None", "nested mutable byte sequence"),
    ],
)
def test_warns_on_nested_mutable_containers_in_frozen_model(annotation: str, expected_fragment: str) -> None:
    source = f"""\
from collections.abc import Mapping, Sequence
from pydantic import BaseModel, ConfigDict


class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    data: {annotation}
"""
    findings = _check(source)
    assert [(f.line, f.severity) for f in findings] == [(7, Severity.WARNING)]
    assert expected_fragment in findings[0].message


@pytest.mark.parametrize(
    "annotation",
    [
        "tuple[Mapping[str, str], ...]",
        "Mapping[str, tuple[str, ...]]",
        "Sequence[Mapping[str, Sequence[int]]]",
        "frozenset[tuple[str, int]]",
        "Mapping[str, bytes]",
    ],
)
def test_allows_nested_immutable_containers_in_frozen_model(annotation: str) -> None:
    source = f"""\
from collections.abc import Mapping, Sequence
from pydantic import BaseModel, ConfigDict


class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    data: {annotation}
"""
    assert _check(source) == []


@pytest.mark.parametrize("default", ["", " = []", " = Field(default_factory=list)"])
def test_list_default_keeps_the_nested_container_warning(default: str) -> None:
    source = (
        "from collections.abc import Sequence\n"
        "from pydantic import BaseModel, ConfigDict, Field\n\n"
        "class Snapshot(BaseModel):\n"
        "    model_config = ConfigDict(frozen=True)\n"
        f"    rows: Sequence[list[str]]{default}\n"
    )
    [finding] = _check(source)
    assert finding.severity is Severity.WARNING
    assert "nested mutable sequence" in finding.message


def test_warns_on_mutable_items_inside_an_abstract_set() -> None:
    [finding] = _check(
        "from collections.abc import Set as AbstractSet\n"
        "from typing import NamedTuple\n\n"
        "class Groups(NamedTuple):\n"
        "    members: AbstractSet[tuple[list[str], ...]]\n"
    )
    assert finding.severity is Severity.WARNING
    assert "nested mutable sequence" in finding.message


def test_warns_on_nested_mutable_container_in_frozen_dataclass_and_named_tuple() -> None:
    source = """\
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple


@dataclass(frozen=True, slots=True)
class Config:
    nested: Mapping[str, list[str]]


class View(NamedTuple):
    items: Sequence[dict[str, int]]
"""
    findings = _check(source)
    assert [(f.line, f.severity) for f in findings] == [(8, Severity.WARNING), (12, Severity.WARNING)]
    assert "nested mutable sequence" in findings[0].message
    assert "NamedTuple `View`" in findings[1].message


def test_respects_suppression_on_nested_mutable_container() -> None:
    source = """\
from collections.abc import Mapping
from pydantic import BaseModel, ConfigDict


class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    data: Mapping[str, list[str]]  # sarj-noqa: SARJ728 -- external cache shape
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    ("declaration", "expected_fragment"),
    [
        ("items: Sequence[str] = field(default_factory=list)", "Use an empty tuple default `()` instead."),
        ("items: Collection[str] = field(default_factory=list)", "Use an empty tuple default `()` instead."),
        ("items: Iterable[str] = field(default_factory=list)", "Use an empty tuple default `()` instead."),
        ("items: Sequence[str] | None = field(default_factory=list)", "Use an empty tuple default `()` instead."),
        ("tags: AbstractSet[str] = field(default_factory=set)", "Use `frozenset()` instead."),
        ("tags: Collection[str] = field(default_factory=set)", "Use `frozenset()` instead."),
        ("tags: Iterable[str] = field(default_factory=set)", "Use `frozenset()` instead."),
    ],
)
def test_warns_on_list_and_set_default_factories_on_frozen_dataclasses(
    declaration: str, expected_fragment: str
) -> None:
    source = (
        "from collections.abc import Collection, Iterable, Sequence, Set as AbstractSet\n"
        "from dataclasses import dataclass, field\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        f"class Snapshot:\n    {declaration}\n"
    )
    findings = _check(source)
    assert [(f.line, f.severity) for f in findings] == [(6, Severity.WARNING)]
    assert expected_fragment in findings[0].message


@pytest.mark.parametrize(
    ("declaration", "expected_fragment"),
    [
        ("tags: AbstractSet[str] = Field(default_factory=set)", "Use `frozenset()` instead."),
        ("tags: AbstractSet[str] = Field(default=set())", "Use `frozenset()` instead."),
        ("tags: AbstractSet[str] = set()", "Use `frozenset()` instead."),
    ],
)
def test_warns_on_mutable_set_defaults_on_frozen_pydantic_models(declaration: str, expected_fragment: str) -> None:
    source = (
        "from collections.abc import Set as AbstractSet\n"
        "from pydantic import BaseModel, ConfigDict, Field\n\n"
        "class Snapshot(BaseModel):\n"
        "    model_config = ConfigDict(frozen=True)\n"
        f"    {declaration}\n"
    )
    findings = _check(source)
    assert [(f.line, f.severity) for f in findings] == [(6, Severity.WARNING)]
    assert expected_fragment in findings[0].message


@pytest.mark.parametrize(
    "declaration",
    [
        "items: Sequence[str] = Field(default_factory=list)",
        "items: Sequence[str] = Field(default_factory=list[str])",
        "items: Sequence[str] = Field(default=[])",
        "items: Sequence[str] = Field([])",
        "items: Sequence[str] = []",
        "items: Sequence[str] = list()",
        "items: Sequence[str] | None = Field(default_factory=list)",
    ],
)
def test_allows_list_defaults_that_match_validated_sequences(declaration: str) -> None:
    source = (
        "from collections.abc import Sequence\n"
        "from pydantic import BaseModel, ConfigDict, Field\n\n"
        "class Snapshot(BaseModel):\n"
        "    model_config = ConfigDict(frozen=True, strict=True)\n"
        f"    {declaration}\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
from collections.abc import Mapping, Sequence, Set as AbstractSet
from pydantic import BaseModel, ConfigDict, Field

class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: Sequence[str] = ()
    tags: AbstractSet[str] = frozenset()
    meta: Mapping[str, str] = Field(default_factory=dict)
""",
        """\
from collections.abc import Sequence
from pydantic import BaseModel, ConfigDict, Field, field_validator

class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: Sequence[str] = Field(default_factory=list)

    @field_validator("items")
    @classmethod
    def _freeze(cls, value: Sequence[str]) -> tuple[str, ...]:
        return tuple(value)
""",
        """\
from collections.abc import Sequence
from dataclasses import dataclass, field

@dataclass(frozen=True)
class Snapshot:
    items: Sequence[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
""",
    ],
)
def test_skips_immutable_or_normalized_read_only_defaults(source: str) -> None:
    assert _check(source) == []


def test_flags_mutable_field_with_dict_union_model_config() -> None:
    source = """\
from pydantic import BaseModel, ConfigDict

_BASE = ConfigDict(extra="forbid")
_FROZEN_BASE = ConfigDict(frozen=True)


class FrozenViaUnion(BaseModel):
    model_config = _BASE | {"frozen": True}
    items: list[str]


class MutableOverrideViaUnion(BaseModel):
    model_config = _FROZEN_BASE | {"frozen": False}
    items: list[str]
"""
    findings = _check(source)
    assert [(finding.line, finding.code, finding.severity) for finding in findings] == [
        (9, "SARJ728", Severity.ERROR),
    ]
