from dataclasses import replace
from pathlib import Path

import pytest

from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy
from sarj_python_lint.rules.require_explicit_frozen_settings_model import RequireExplicitFrozenSettingsModel
from sarj_python_lint.rules.require_explicit_pydantic_model_config import RequireExplicitPydanticModelConfig


_RULES = (RequireExplicitPydanticModelConfig.id, RequireExplicitFrozenSettingsModel.id)
_IMPORT = "from pydantic import BaseModel, ConfigDict\n\n\n"
_RECORD = _IMPORT + 'class _Record(BaseModel):\n    model_config = ConfigDict(extra="forbid")\n    amount: int\n'
_USES = """

class Page(BaseModel):
    records: tuple[_Record, ...]
    last: _Record | None


def load(raw: str, rows: Rows) -> dict[str, _Record]:
    rows.read(_Record, item=_Record)
    return {raw: _Record.model_validate_json(raw), "": _Record(amount=1)}
"""
_CONFIG = "from collections.abc import Sequence\nfrom pydantic import BaseModel, Field\n\n\nclass _RetryConfig(BaseModel):\n    attempts: int = Field(gt=0)\n"


def _fix(source: str) -> str:
    path = Path("app/models.py")
    assert fix_source(path, source, rule_ids=_RULES) == source
    fixed = source
    while suggestions := [
        fix
        for rule in (RequireExplicitPydanticModelConfig(), RequireExplicitFrozenSettingsModel())
        for finding in rule.check(path, fixed)
        for fix in finding.fixes
    ]:
        assert {fix.safety for fix in suggestions} == {AutofixPolicy.SUGGESTION}
        fixed = apply_fixes(fixed, [replace(suggestions[0], safety=AutofixPolicy.SAFE)])
    return fixed


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(_RECORD, _RECORD.replace("(extra", "(frozen=True, extra"), id="existing-config"),
        pytest.param(
            _CONFIG,
            _CONFIG.replace("BaseModel, Field\n", "BaseModel, ConfigDict, Field\n").replace(
                "    attempts", "    model_config = ConfigDict(frozen=True)\n    attempts"
            ),
            id="new-config-and-import",
        ),
        pytest.param(
            _CONFIG.replace("    attempts", '    """Retry policy."""\n\n    attempts'),
            _CONFIG.replace("BaseModel, Field\n", "BaseModel, ConfigDict, Field\n").replace(
                "    attempts",
                '    """Retry policy."""\n\n    model_config = ConfigDict(frozen=True)\n    attempts',
            ),
            id="after-docstring",
        ),
        pytest.param(
            "from pydantic import RootModel\n\n\nclass _Name(RootModel[str]):\n    pass\n\n\nclass _Tag(RootModel[str]):\n    pass\n",
            "from pydantic import ConfigDict, RootModel\n\n\nclass _Name(RootModel[str]):\n    model_config = ConfigDict(frozen=True)\n\n\nclass _Tag(RootModel[str]):\n    model_config = ConfigDict(frozen=True)\n",
            id="root-models-share-one-import",
        ),
        pytest.param(
            "from pydantic_settings import BaseSettings\n\n\nclass _Settings(BaseSettings):\n    host: str\n",
            "from pydantic_settings import BaseSettings, SettingsConfigDict\n\n\nclass _Settings(BaseSettings):\n    model_config = SettingsConfigDict(frozen=True)\n    host: str\n",
            id="settings",
        ),
        pytest.param(
            _RECORD + "\n\nclass Service:\n    def __init__(self) -> None:\n        self.amount = 1\n",
            _RECORD.replace("(extra", "(frozen=True, extra")
            + "\n\nclass Service:\n    def __init__(self) -> None:\n        self.amount = 1\n",
            id="write-in-another-class",
        ),
        pytest.param(
            _CONFIG.replace("    attempts: int = Field(gt=0)", "    hosts: Sequence[str] = []"),
            _CONFIG.replace("BaseModel, Field\n", "BaseModel, ConfigDict, Field\n").replace(
                "    attempts: int = Field(gt=0)",
                "    model_config = ConfigDict(frozen=True)\n    hosts: Sequence[str] = []",
            ),
            id="list-default-of-read-only-field",
        ),
        pytest.param(
            _RECORD + _USES,
            _RECORD.replace("(extra", "(frozen=True, extra") + _USES,
            id="ordinary-uses",
        ),
    ],
)
def test_freezes_private_models(source: str, expected: str) -> None:
    fixed = _fix(source)
    assert fixed == expected
    assert _fix(fixed) == expected


def test_leaves_unproven_models(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("public", _RECORD.replace("_Record", "Record")),
        ("field-write", _RECORD + "\ndef f(r):\n    r.amount = 1\n"),
        ("augmented-write", _RECORD + "\ndef f(r):\n    r.amount += 1\n"),
        ("field-delete", _RECORD + "\ndef f(r):\n    del r.amount\n"),
        ("reflective-write", _RECORD + "\ndef f(r, name):\n    setattr(r, name, 1)\n"),
        ("namespace-write", _RECORD + "\ndef f(r):\n    r.__dict__['amount'] = 1\n"),
        ("subclass", _RECORD + "\nclass Child(_Record):\n    note: str\n"),
        ("nested-subclass", _RECORD + "\ndef f():\n    class Child(_Record):\n        note: str\n"),
        ("public-alias", _RECORD + "\nRecord = _Record\n"),
        ("open-extra-write", _RECORD.replace('extra="forbid"', 'extra="allow"') + "\ndef f(r):\n    r.note = 1\n"),
        (
            "property-setter",
            _RECORD
            + "\n    @property\n    def cents(self): return 1\n    @cents.setter\n    def cents(self, value): ...\n"
            "\ndef f(r):\n    r.cents = 1\n",
        ),
        ("custom-setattr", _RECORD + "\n    def __setattr__(self, name, value): ...\n"),
        ("mutable-field", _RECORD.replace("amount: int", "amounts: list[int]")),
        ("nested-mutable-field", _RECORD.replace("amount: int", "amounts: tuple[dict[str, int], ...]")),
        (
            "inherited-field-write",
            _IMPORT + "class _Parent(BaseModel):\n    amount: int\nclass _Record(_Parent):\n"
            '    model_config = ConfigDict(extra="forbid")\ndef f(r):\n    r.amount = 1\n',
        ),
        ("dict-literal", _RECORD.replace('ConfigDict(extra="forbid")', "{'extra': 'forbid'}")),
        ("class-keyword", _IMPORT + 'class _Record(BaseModel, extra="forbid"):\n    amount: int\n'),
        ("extra-is-a-decision", _IMPORT + "class _Record(BaseModel):\n    amount: int\n"),
        ("shadowed-config-name", _CONFIG.replace("Field\n", "Field\n\nConfigDict = dict\n", 1)),
        ("leading-comment", _CONFIG.replace("    attempts", "    # The gateway limit.\n    attempts")),
        ("windows-newlines", _RECORD.replace("\n", "\r\n")),
        (
            "root-write",
            "from pydantic import RootModel\nclass _Name(RootModel[str]):\n    pass\ndef f(n):\n    n.root = 'b'\n",
        ),
        ("field-default", _RECORD + "class Outer(BaseModel):\n    record: _Record = _Record(amount=1)\n"),
        ("module-instance", _RECORD + "_DEFAULT = _Record(amount=1)\n"),
        ("config-reuse", _RECORD + "class Order(BaseModel):\n    model_config = _Record.model_config\n"),
        ("config-read", _RECORD + "def f():\n    return _Record.model_config\n"),
        (
            "config-reuse-through-cls",
            _RECORD + "\n    @classmethod\n    def other(cls):\n        class Other(BaseModel):\n"
            "            model_config = cls.model_config\n        return Other\n",
        ),
        (
            "class-factory",
            _RECORD + "def patch_of(base):\n    class Patch(base):\n        note: str\n    return Patch\n"
            "Patch = patch_of(_Record)\n",
        ),
        (
            "annotated-alias-base",
            "from typing import Annotated\n"
            + _RECORD
            + "Rec = Annotated[_Record, 'x']\nclass Child(Rec):\n    note: str\n",
        ),
        ("type-alias-base", _RECORD + "type A = _Record\nclass Child(A.__value__):\n    note: str\n"),
        ("type-factory", _RECORD + "def child(base):\n    return type('Child', (base,), {})\nChild = child(_Record)\n"),
        ("reflective-config-read", _RECORD + "def f():\n    return getattr(_Record, 'model_config')\n"),
        ("unknown-receiver-write", _RECORD + "def f(other):\n    other.total = 1\n"),
        ("undeclared-delete", _RECORD + "def f(r):\n    del r.cache\n"),
        ("rebound-self", _RECORD + "class Service:\n    def f(self, r):\n        self = r\n        self.amount = 1\n"),
        ("static-self", _RECORD + "class Service:\n    @staticmethod\n    def f(self):\n        self.amount = 1\n"),
        (
            "annotated-base",
            "from typing import Annotated as Marked\n"
            + _RECORD
            + "class Child(Marked[_Record, 'x']):\n    note: int = 0\n",
        ),
        (
            "local-config-function",
            _IMPORT.replace(", ConfigDict", "") + "def ConfigDict(extra):\n    return {'extra': extra}\n"
            "class _Record(BaseModel):\n    model_config = ConfigDict(extra='forbid')\n",
        ),
        ("parameter-default", _RECORD + "def f(r=_Record(amount=1)):\n    return r\n"),
        ("decorator-argument", _RECORD + "@register(_Record(amount=1))\ndef f(): ...\n"),
        ("config-read-in-body", _RECORD + "    keys = tuple(model_config)\n"),
        ("config-reuse-in-body", _RECORD + "    @dataclass(config=model_config)\n    class Cursor:\n        n: int\n"),
        (
            "config-read-by-pattern",
            _RECORD + "def f(r):\n    match r:\n        case _Record(model_config=c):\n            return c\n",
        ),
        (
            "config-read-by-base-pattern",
            _RECORD + "def f(r):\n    match r:\n        case BaseModel(model_config=c):\n            return c\n",
        ),
        (
            "self-rebound-in-class-body",
            _RECORD + "class Service:\n    def f(self, r):\n        class Local:\n            self = r\n"
            "            self.amount = 5\n",
        ),
        (
            "self-rebound-by-pattern",
            _RECORD + "class Service:\n    def f(self, r):\n        match r:\n            case self:\n"
            "                self.amount = 5\n",
        ),
        (
            "inherited-identity-hash",
            _IMPORT + "class Node(BaseModel):\n    model_config = ConfigDict(extra='forbid')\n"
            "    __hash__ = object.__hash__\nclass _Leaf(Node):\n    amount: int\n",
        ),
        (
            "local-base-with-a-pydantic-name",
            (
                "import pydantic\nfrom pydantic import ConfigDict\nclass BaseModel:\n    def touch(self): self.amount = 9\n"
                "class _Record(pydantic.BaseModel, BaseModel):\n    model_config = ConfigDict(extra='forbid')\n"
            ),
        ),
        (
            "nonlocal-self",
            _RECORD + "class Service:\n    def f(self, r):\n        def swap():\n            nonlocal self\n"
            "            self = r\n        swap()\n        self.amount = 5\n",
        ),
        ("private-attribute", _RECORD + "    _seen: list[str] = PrivateAttr(default_factory=list)\n"),
        ("tuple-alias", _RECORD + "_Base, _N = _Record, 1\n"),
        ("conditional-alias", _RECORD + "_Base = _Record if __debug__ else BaseModel\n"),
        ("dynamic-subclass", _RECORD + "Child = type('Child', (_Record,), {})\n"),
        (
            "unpacked-config",
            _IMPORT + "_BASE = dict(strict=True)\nclass _Record(BaseModel):\n"
            "    model_config = ConfigDict(**_BASE, extra='forbid')\n",
        ),
        (
            "several-model-bases",
            _IMPORT + "class A(BaseModel):\n    model_config = ConfigDict(extra='forbid')\n"
            "class B(BaseModel):\n    model_config = ConfigDict(extra='allow')\nclass _Record(A, B):\n    amount: int\n",
        ),
        ("continued-class-header", _IMPORT + "class _RetryConfig(BaseModel): \\\n    attempts: int = 1\n"),
        ("repeated-config", _RECORD + "    model_config = ConfigDict(extra='ignore')\n"),
        ("docstring-only", 'from pydantic import RootModel\nclass _Name(RootModel[str]):\n    """A name."""\n'),
        (
            "method-first",
            "from pydantic import RootModel\nclass _Name(RootModel[str]):\n    @property\n    def size(self): return 1\n",
        ),
        ("one-line-body", "from pydantic import RootModel\nclass _Name(RootModel[str]): pass\n"),
    ]:
        with subtests.test(case):
            assert _fix(source) == source


@pytest.mark.parametrize(
    "imported",
    [
        pytest.param("import app.models as me\n{}class K(me._Record):\n    note: int\n", id="module-attribute"),
        pytest.param("from app.models import _Record as R\n{}class K(R):\n    note: int\n", id="imported-alias"),
    ],
)
def test_leaves_model_reached_through_its_own_module(imported: str) -> None:
    source = imported.format(_RECORD)
    assert _fix(source) == source


def test_deep_annotation_does_not_stop_linting() -> None:
    source = _RECORD + "    total: " + " | ".join(["int"] * 5_000) + "\n"
    findings = RequireExplicitPydanticModelConfig().check(Path("app/models.py"), source)
    assert [finding.code for finding in findings] == ["SARJ715"]


def test_deep_expression_does_not_stop_linting() -> None:
    source = _RECORD + "def total(a): return " + "+".join(["a"] * 28_000) + "\n"
    (finding,) = RequireExplicitPydanticModelConfig().check(Path("app/models.py"), source)
    assert finding.code == "SARJ715"
