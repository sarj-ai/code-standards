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
