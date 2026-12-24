from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_dataclass_slots import PreferDataclassSlots


if TYPE_CHECKING:
    from pathlib import Path


_RULE = PreferDataclassSlots.id
_IMPORT = "from dataclasses import dataclass\n"


@pytest.fixture
def module(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    return tmp_path / "models.py"


def test_documented_examples() -> None:
    verify_native_rule(PreferDataclassSlots, analyze)


@pytest.mark.parametrize(
    ("source", "expected_fixed"),
    [
        (
            _IMPORT + "\n@dataclass\nclass _Item:\n    name: str\n",
            _IMPORT + "\n@dataclass(slots=True)\nclass _Item:\n    name: str\n",
        ),
        (
            _IMPORT + "\n@dataclass()\nclass _Item:\n    name: str\n",
            _IMPORT + "\n@dataclass(slots=True)\nclass _Item:\n    name: str\n",
        ),
        (
            _IMPORT + "\n@dataclass(frozen=True)\nclass _Item:\n    name: str\n",
            _IMPORT + "\n@dataclass(frozen=True, slots=True)\nclass _Item:\n    name: str\n",
        ),
        (
            (
                "from dataclasses import dataclass\nfrom typing import final\n\n"
                "@final\n@dataclass(frozen=True)\nclass Item:\n    name: str\n"
            ),
            (
                "from dataclasses import dataclass\nfrom typing import final\n\n"
                "@final\n@dataclass(frozen=True, slots=True)\nclass Item:\n    name: str\n"
            ),
        ),
        (
            "from typing import Generic, TypeVar\n"
            + _IMPORT
            + "\nT = TypeVar('T')\n\n@dataclass(frozen=True)\nclass _Box(Generic[T]):\n    value: T\n",
            "from typing import Generic, TypeVar\n"
            + _IMPORT
            + "\nT = TypeVar('T')\n\n@dataclass(frozen=True, slots=True)\nclass _Box(Generic[T]):\n    value: T\n",
        ),
        (
            _IMPORT + "\n@dataclass(frozen=True)\nclass _Idle:\n    pass\n",
            _IMPORT + "\n@dataclass(frozen=True, slots=True)\nclass _Idle:\n    pass\n",
        ),
        (
            _IMPORT
            + "\n@dataclass(\n    frozen=True,\n    kw_only=True,\n)\nclass _MultilineTrailing:\n    name: str\n",
            _IMPORT
            + "\n@dataclass(\n    frozen=True,\n    kw_only=True,\n    slots=True,\n)\nclass _MultilineTrailing:\n    name: str\n",
        ),
        (
            _IMPORT
            + "\n@dataclass(\n    frozen=True,\n    kw_only=True\n)\nclass _MultilineNoTrailing:\n    name: str\n",
            _IMPORT
            + "\n@dataclass(\n    frozen=True,\n    kw_only=True,\n    slots=True\n)\nclass _MultilineNoTrailing:\n    name: str\n",
        ),
    ],
)
def test_reports_and_safely_fixes_private_and_final_dataclasses(module: Path, source: str, expected_fixed: str) -> None:
    module.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [module])
    assert len(findings) == 1
    assert findings[0].severity == Severity.ERROR
    assert findings[0].code == "SARJ712"
    assert len(findings[0].fixes) == 1
    fixed = fix_source(module, source, rule_ids=[_RULE])
    assert fixed == expected_fixed
    module.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


def test_reports_public_dataclass_without_autofix(module: Path) -> None:
    module.write_text(_IMPORT + "\n@dataclass(frozen=True)\nclass Item:\n    name: str\n", encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert finding.severity == Severity.ERROR
    assert finding.fixes == ()


def test_reports_dataclass_in_weakref_module_without_autofix(module: Path) -> None:
    module.write_text(
        "from weakref import WeakKeyDictionary\n" + _IMPORT + "\n@dataclass\nclass _State:\n    ready: bool = False\n"
        "\n_STATES: WeakKeyDictionary[object, _State] = WeakKeyDictionary()\n",
        encoding="utf-8",
    )
    (finding,) = analyze([_RULE], [module])
    assert "weakref_slot=True" in finding.message
    assert finding.fixes == ()


def test_skips_autofix_when_multiline_decorator_tail_has_comment(module: Path) -> None:
    source = _IMPORT + "\n@dataclass(\n    frozen=True,  # keep frozen\n)\nclass _Commented:\n    name: str\n"
    module.write_text(source, encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert finding.severity == Severity.ERROR
    assert finding.fixes == ()


def test_allows_object_setattr_for_declared_field_in_post_init(module: Path) -> None:
    source = (
        _IMPORT
        + """
@dataclass(frozen=True)
class _Normalized:
    name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", self.name.strip())
"""
    )
    module.write_text(source, encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert finding.code == "SARJ712"
    assert finding.fixes == ()


def test_allows_declared_field_and_property_setter_writes(module: Path) -> None:
    source = (
        _IMPORT
        + """
@dataclass
class _Counter:
    _count: int = 0

    @property
    def count(self) -> int:
        return self._count

    @count.setter
    def count(self, value: int) -> None:
        self._count = value

    def bump(self) -> None:
        self.count = self._count + 1
"""
    )
    module.write_text(source, encoding="utf-8")
    assert len(analyze([_RULE], [module])) == 1


@pytest.mark.parametrize(
    "source",
    [
        _IMPORT + "\n@dataclass(slots=True)\nclass Item:\n    name: str\n",
        _IMPORT + "\n@dataclass(slots=False)\nclass Item:\n    name: str\n",
        _IMPORT + "\n@dataclass(weakref_slot=True)\nclass Item:\n    name: str\n",
        _IMPORT + "\n@dataclass\nclass Item:\n    __slots__ = ('name',)\n    name: str\n",
        _IMPORT + "\nclass Base:\n    pass\n\n@dataclass\nclass Child(Base):\n    name: str\n",
        (
            "from dataclasses import dataclass\nfrom functools import cached_property\n\n"
            "@dataclass\nclass Item:\n    name: str\n\n"
            "    @cached_property\n    def upper(self) -> str:\n        return self.name.upper()\n"
        ),
        (
            _IMPORT + "\n@dataclass\nclass Item:\n    name: str\n\n"
            "    def __post_init__(self) -> None:\n        self._cache = {}\n"
        ),
        (
            _IMPORT + "\n@dataclass\nclass Item:\n    name: str\n\n"
            "    def dump(self) -> dict[str, object]:\n        return dict(self.__dict__)\n"
        ),
        (
            _IMPORT + "\n@dataclass\nclass Item:\n    name: str\n\n"
            "    def __getattr__(self, key: str) -> object:\n        return key\n"
        ),
        (
            "from dataclasses import dataclass, InitVar\n\n"
            "@dataclass\nclass Item:\n    raw: InitVar[str]\n    name: str = ''\n\n"
            "    def __post_init__(self, raw: str) -> None:\n        self.raw = raw\n"
        ),
        (
            "from typing import Generic, TypeVar\n" + _IMPORT + "\nT = TypeVar('T')\n\n"
            "@dataclass\nclass Item(Generic[T]):\n    value: T\n\n"
            "    def kind(self) -> object:\n        return self.__orig_class__\n"
        ),
        (
            "from typing import Generic, TypeVar\n" + _IMPORT + "\nT = TypeVar('T')\n\nclass Base:\n    pass\n\n"
            "@dataclass\nclass Item(Base, Generic[T]):\n    value: T\n"
        ),
        "import weakref\n" + _IMPORT + "\n@dataclass(slots=True, weakref_slot=True)\nclass Item:\n    name: str\n",
        _IMPORT + "\n@dataclass\nclass Parent:\n    name: str\n\nclass Child(Parent):\n    pass\n",
        _IMPORT + "\n@dataclass\n@custom_decorator\nclass Item:\n    name: str\n",
        _IMPORT + "\n@dataclass(**opts)\nclass Item:\n    name: str\n",
        "from pydantic.dataclasses import dataclass\n\n@dataclass\nclass Item:\n    name: str\n",
        _IMPORT + "\n@dataclass  # sarj-noqa: SARJ712 -- requires dynamic dict\nclass Item:\n    name: str\n",
        "# Code generated by tool. Do not edit.\n" + _IMPORT + "\n@dataclass\nclass Item:\n    name: str\n",
    ],
)
def test_skips_incompatible_or_opted_out_dataclasses(module: Path, source: str) -> None:
    module.write_text(source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


def test_skips_dataclass_subclassed_in_another_module(module: Path) -> None:
    module.write_text(_IMPORT + "\n@dataclass\nclass BaseRecord:\n    name: str\n", encoding="utf-8")
    module.with_name("derived.py").write_text(
        "from models import BaseRecord\n\nclass DerivedRecord(BaseRecord):\n    pass\n",
        encoding="utf-8",
    )
    assert analyze([_RULE], [module]) == []
