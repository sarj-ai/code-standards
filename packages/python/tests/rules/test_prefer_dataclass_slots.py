from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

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
    [finding] = analyze([_RULE], [module])
    assert finding.severity == Severity.ERROR
    assert finding.code == "SARJ712"
    assert len(finding.fixes) == 1
    fixed = fix_source(module, source, rule_ids=[_RULE])
    assert fixed == expected_fixed
    module.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "class Positive:\n    def __get__(self, item, owner):\n        return 1\n\n"
            "@dataclass\nclass _Item:\n    count: int = Positive()\n",
            id="descriptor-default",
        ),
        pytest.param(
            "POSITIVE = make()\n\n@dataclass\nclass _Item:\n    count: int = POSITIVE\n", id="named-descriptor"
        ),
        pytest.param(
            "from dataclasses import field\n\n@dataclass\nclass _Item:\n    count: int = field(default=make())\n",
            id="descriptor-in-field",
        ),
        pytest.param("@dataclass(init=False)\nclass _Item:\n    count: int = 0\n", id="no-generated-init"),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\n    @property\n    def name(self) -> str:\n        return 'x'\n",
            id="property-named-like-a-field",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n    count: int = 0\n\n"
            "    def __init__(self, name: str) -> None:\n        self.name = name\n",
            id="own-init-relies-on-a-class-default",
        ),
        pytest.param(
            "from functools import update_wrapper\n\n@dataclass\nclass _Item:\n    call: object\n\n"
            "    def __post_init__(self) -> None:\n        update_wrapper(self, self.call)\n",
            id="update-wrapper",
        ),
        pytest.param(
            "from app.memo import memoized\n\n@dataclass\nclass _Item:\n    name: str\n\n"
            "    @memoized\n    def size(self) -> int:\n        return 1\n",
            id="unknown-method-decorator",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str = 'x'\n\nDEFAULT = _Item.name\n", id="default-read-on-the-class"
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str = 'x'\n\n    @classmethod\n    def default(cls) -> str:\n"
            "        return cls.name\n",
            id="default-read-in-a-classmethod",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str = 'x'\n\n"
            "def default(item: _Item) -> str:\n    return type(item).name\n",
            id="default-read-through-type",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str = 'x'\n\nprint(getattr(_Item, 'name', None))\n",
            id="default-read-with-getattr",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\ndef tag(item: _Item) -> None:\n    item.extra = 1\n",
            id="undeclared-attribute-from-outside",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\n    def __post_init__(self) -> None:\n"
            "        item = self\n        item.extra = 1\n",
            id="undeclared-attribute-through-another-name",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\ndef build() -> _Item:\n    return _Item('x')\n\n"
            "def tag():\n    item = build()\n    item.extra = 1\n",
            id="undeclared-attribute-on-a-call-result",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\nclass Box:\n    item: _Item\n\n"
            "def tag(box: Box) -> None:\n    box.item.extra = 1\n",
            id="undeclared-attribute-on-a-field",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\ndef tag(self):\n    self.extra = 1\n",
            id="undeclared-attribute-on-self-outside-a-class",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str = 'x'\n\nKINDS = {'a': _Item}\n",
            id="default-read-through-a-collection",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str = 'x'\n\ndef show(kind):\n    print(kind.name)\n\nshow(_Item)\n",
            id="default-read-through-an-argument",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str = 'x'\n\ndef show(kind=_Item):\n    print(kind.name)\n",
            id="default-read-through-a-parameter-default",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\nITEMS = [_Item('x')]\n\ndef tag() -> None:\n"
            "    for item in ITEMS:\n        item.extra = 1\n",
            id="undeclared-attribute-through-a-module-variable",
        ),
        pytest.param(
            "@dataclass\nclass _Item:\n    name: str\n\ndef tag(items):\n    for item in items:\n        item.extra = 1\n",
            id="undeclared-attribute-through-an-untyped-parameter",
        ),
        pytest.param(
            "from typing import final\n\n@final\n@dataclass(frozen=True)\nclass Policy:\n    attempts: int = 3\n",
            id="public-default-another-file-may-read",
        ),
        pytest.param(
            "from dataclasses import field\nfrom typing import final\n\n@final\n@dataclass\nclass Policy:\n"
            "    attempts: int = field(default=3, repr=False)\n",
            id="public-field-default-another-file-may-read",
        ),
    ],
)
def test_reports_without_autofix_when_slots_change_the_class(module: Path, source: str) -> None:
    module.write_text(_IMPORT + "\n" + source, encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert finding.fixes == ()
    assert fix_source(module, _IMPORT + "\n" + source, rule_ids=[_RULE]) == _IMPORT + "\n" + source


def test_keeps_a_class_whose_default_is_read_through_another_name(module: Path) -> None:
    source = f"{_IMPORT}\n@dataclass\nclass _Item:\n    name: str = 'x'\n\nDefaults = _Item\nprint(Defaults.name)\n"
    assert fix_source(module, source, rule_ids=[_RULE]) == source


def test_fixes_harmless_defaults_and_method_decorators(module: Path) -> None:
    source = (
        "from dataclasses import dataclass, field\nfrom typing import ClassVar, override\n\nLIMIT = 3\n\n"
        "@dataclass\nclass _Item:\n    kind: ClassVar[object] = object()\n    names: list[str] = field(default_factory=list)\n"
        "    limit: int = LIMIT\n    first_id: int = field(default=LIMIT, init=False)\n    size: float = float('inf')\n\n"
        "    @property\n    def first(self) -> str:\n        return self.names[0]\n\n"
        "    @classmethod\n    def empty(cls) -> object:\n        return cls.kind, cls()\n\n"
        "    @override\n    def __str__(self) -> str:\n        return ''\n"
    )
    assert fix_source(module, source, rule_ids=[_RULE]) == source.replace("@dataclass\n", "@dataclass(slots=True)\n")


def test_fixes_beside_an_attribute_stored_on_another_object(module: Path) -> None:
    source = (
        f"{_IMPORT}import logging\nfrom app import Span, run\n\nlogger = logging.getLogger()\nlogger.propagate = False\n\n@dataclass\nclass _Item:\n    name: str\n\n"
        "def build(span: Span) -> _Item:\n    span.score = 1\n    return _Item('x')\n\n"
        "def finish() -> None:\n    result = run()\n    result.total = 2\n"
    )
    assert fix_source(module, source, rule_ids=[_RULE]) == source.replace("@dataclass\n", "@dataclass(slots=True)\n")


def test_fixes_a_public_final_dataclass_without_class_defaults(module: Path) -> None:
    source = (
        "from dataclasses import dataclass, field\nfrom typing import final\n\n@final\n@dataclass\nclass Policy:\n"
        "    attempts: int\n    names: list[str] = field(default_factory=list)\n"
    )
    assert fix_source(module, source, rule_ids=[_RULE]) == source.replace("@dataclass\n", "@dataclass(slots=True)\n")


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


def test_reports_generic_dataclass_without_autofix(module: Path) -> None:
    module.write_text(
        "from typing import Generic, TypeVar\n"
        + _IMPORT
        + "\nT = TypeVar('T')\n\n@dataclass(frozen=True)\nclass _Box(Generic[T]):\n    value: T\n",
        encoding="utf-8",
    )
    (finding,) = analyze([_RULE], [module])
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
