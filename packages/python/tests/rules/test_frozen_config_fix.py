from pathlib import Path

import pytest

from sarj_python_lint.autofix import fix_source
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
_CONFIG = "from pydantic import BaseModel, Field\n\n\nclass _RetryConfig(BaseModel):\n    attempts: int = Field(gt=0)\n"


def _fix(source: str) -> str:
    return fix_source(Path("app/models.py"), source, rule_ids=_RULES)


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


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_RECORD.replace("_Record", "Record"), id="public"),
        pytest.param(_RECORD + "\ndef f(r):\n    r.amount = 1\n", id="field-write"),
        pytest.param(_RECORD + "\ndef f(r):\n    r.amount += 1\n", id="augmented-write"),
        pytest.param(_RECORD + "\ndef f(r):\n    del r.amount\n", id="field-delete"),
        pytest.param(_RECORD + "\ndef f(r, name):\n    setattr(r, name, 1)\n", id="reflective-write"),
        pytest.param(_RECORD + "\ndef f(r):\n    r.__dict__['amount'] = 1\n", id="namespace-write"),
        pytest.param(_RECORD + "\nclass Child(_Record):\n    note: str\n", id="subclass"),
        pytest.param(_RECORD + "\ndef f():\n    class Child(_Record):\n        note: str\n", id="nested-subclass"),
        pytest.param(_RECORD + "\nRecord = _Record\n", id="public-alias"),
        pytest.param(
            _RECORD.replace('extra="forbid"', 'extra="allow"') + "\ndef f(r):\n    r.note = 1\n", id="open-extra-write"
        ),
        pytest.param(
            _RECORD
            + "\n    @property\n    def cents(self): return 1\n    @cents.setter\n    def cents(self, value): ...\n"
            "\ndef f(r):\n    r.cents = 1\n",
            id="property-setter",
        ),
        pytest.param(_RECORD + "\n    def __setattr__(self, name, value): ...\n", id="custom-setattr"),
        pytest.param(_RECORD.replace("amount: int", "amounts: list[int]"), id="mutable-field"),
        pytest.param(_RECORD.replace("amount: int", "amounts: tuple[dict[str, int], ...]"), id="nested-mutable-field"),
        pytest.param(
            _IMPORT + "class _Parent(BaseModel):\n    amount: int\nclass _Record(_Parent):\n"
            '    model_config = ConfigDict(extra="forbid")\ndef f(r):\n    r.amount = 1\n',
            id="inherited-field-write",
        ),
        pytest.param(_RECORD.replace('ConfigDict(extra="forbid")', "{'extra': 'forbid'}"), id="dict-literal"),
        pytest.param(_IMPORT + 'class _Record(BaseModel, extra="forbid"):\n    amount: int\n', id="class-keyword"),
        pytest.param(_IMPORT + "class _Record(BaseModel):\n    amount: int\n", id="extra-is-a-decision"),
        pytest.param(_CONFIG.replace("Field\n", "Field\n\nConfigDict = dict\n", 1), id="shadowed-config-name"),
        pytest.param(_CONFIG.replace("    attempts", "    # The gateway limit.\n    attempts"), id="leading-comment"),
        pytest.param(_RECORD.replace("\n", "\r\n"), id="windows-newlines"),
        pytest.param(
            "from pydantic import RootModel\nclass _Name(RootModel[str]):\n    pass\ndef f(n):\n    n.root = 'b'\n",
            id="root-write",
        ),
        pytest.param(
            _RECORD + "class Outer(BaseModel):\n    record: _Record = _Record(amount=1)\n", id="field-default"
        ),
        pytest.param(_RECORD + "_DEFAULT = _Record(amount=1)\n", id="module-instance"),
        pytest.param(_RECORD + "class Order(BaseModel):\n    model_config = _Record.model_config\n", id="config-reuse"),
        pytest.param(_RECORD + "def f():\n    return _Record.model_config\n", id="config-read"),
        pytest.param(
            _RECORD + "\n    @classmethod\n    def other(cls):\n        class Other(BaseModel):\n"
            "            model_config = cls.model_config\n        return Other\n",
            id="config-reuse-through-cls",
        ),
        pytest.param(
            _RECORD + "def patch_of(base):\n    class Patch(base):\n        note: str\n    return Patch\n"
            "Patch = patch_of(_Record)\n",
            id="class-factory",
        ),
        pytest.param(
            "from typing import Annotated\n"
            + _RECORD
            + "Rec = Annotated[_Record, 'x']\nclass Child(Rec):\n    note: str\n",
            id="annotated-alias-base",
        ),
        pytest.param(_RECORD + "type A = _Record\nclass Child(A.__value__):\n    note: str\n", id="type-alias-base"),
        pytest.param(
            _RECORD + "def child(base):\n    return type('Child', (base,), {})\nChild = child(_Record)\n",
            id="type-factory",
        ),
        pytest.param(_RECORD + "def f():\n    return getattr(_Record, 'model_config')\n", id="reflective-config-read"),
        pytest.param(_RECORD + "def f(other):\n    other.total = 1\n", id="unknown-receiver-write"),
        pytest.param(_RECORD + "def f(r):\n    del r.cache\n", id="undeclared-delete"),
        pytest.param(
            _RECORD + "class Service:\n    def f(self, r):\n        self = r\n        self.amount = 1\n",
            id="rebound-self",
        ),
        pytest.param(
            _RECORD + "class Service:\n    @staticmethod\n    def f(self):\n        self.amount = 1\n", id="static-self"
        ),
        pytest.param(
            "from typing import Annotated as Marked\n"
            + _RECORD
            + "class Child(Marked[_Record, 'x']):\n    note: int = 0\n",
            id="annotated-base",
        ),
        pytest.param(
            _IMPORT.replace(", ConfigDict", "") + "def ConfigDict(extra):\n    return {'extra': extra}\n"
            "class _Record(BaseModel):\n    model_config = ConfigDict(extra='forbid')\n",
            id="local-config-function",
        ),
        pytest.param(_RECORD + "def f(r=_Record(amount=1)):\n    return r\n", id="parameter-default"),
        pytest.param(_RECORD + "@register(_Record(amount=1))\ndef f(): ...\n", id="decorator-argument"),
        pytest.param(_RECORD + "    keys = tuple(model_config)\n", id="config-read-in-body"),
        pytest.param(
            _RECORD + "    @dataclass(config=model_config)\n    class Cursor:\n        n: int\n",
            id="config-reuse-in-body",
        ),
        pytest.param(
            _RECORD + "def f(r):\n    match r:\n        case _Record(model_config=c):\n            return c\n",
            id="config-read-by-pattern",
        ),
        pytest.param(
            _RECORD + "def f(r):\n    match r:\n        case BaseModel(model_config=c):\n            return c\n",
            id="config-read-by-base-pattern",
        ),
        pytest.param(
            _RECORD + "class Service:\n    def f(self, r):\n        class Local:\n            self = r\n"
            "            self.amount = 5\n",
            id="self-rebound-in-class-body",
        ),
        pytest.param(
            _RECORD + "class Service:\n    def f(self, r):\n        match r:\n            case self:\n"
            "                self.amount = 5\n",
            id="self-rebound-by-pattern",
        ),
        pytest.param(
            _IMPORT + "class Node(BaseModel):\n    model_config = ConfigDict(extra='forbid')\n"
            "    __hash__ = object.__hash__\nclass _Leaf(Node):\n    amount: int\n",
            id="inherited-identity-hash",
        ),
        pytest.param(
            "import pydantic\nfrom pydantic import ConfigDict\nclass BaseModel:\n    def touch(self): self.amount = 9\n"
            "class _Record(pydantic.BaseModel, BaseModel):\n    model_config = ConfigDict(extra='forbid')\n",
            id="local-base-with-a-pydantic-name",
        ),
        pytest.param(
            _RECORD + "class Service:\n    def f(self, r):\n        def swap():\n            nonlocal self\n"
            "            self = r\n        swap()\n        self.amount = 5\n",
            id="nonlocal-self",
        ),
        pytest.param(_RECORD + "    _seen: list[str] = PrivateAttr(default_factory=list)\n", id="private-attribute"),
        pytest.param(_RECORD + "_Base, _N = _Record, 1\n", id="tuple-alias"),
        pytest.param(_RECORD + "_Base = _Record if __debug__ else BaseModel\n", id="conditional-alias"),
        pytest.param(_RECORD + "Child = type('Child', (_Record,), {})\n", id="dynamic-subclass"),
        pytest.param(
            _IMPORT + "_BASE = dict(strict=True)\nclass _Record(BaseModel):\n"
            "    model_config = ConfigDict(**_BASE, extra='forbid')\n",
            id="unpacked-config",
        ),
        pytest.param(
            _IMPORT + "class A(BaseModel):\n    model_config = ConfigDict(extra='forbid')\n"
            "class B(BaseModel):\n    model_config = ConfigDict(extra='allow')\nclass _Record(A, B):\n    amount: int\n",
            id="several-model-bases",
        ),
        pytest.param(
            _IMPORT + "class _RetryConfig(BaseModel): \\\n    attempts: int = 1\n", id="continued-class-header"
        ),
        pytest.param(_RECORD + "    model_config = ConfigDict(extra='ignore')\n", id="repeated-config"),
        pytest.param(
            'from pydantic import RootModel\nclass _Name(RootModel[str]):\n    """A name."""\n', id="docstring-only"
        ),
        pytest.param(
            "from pydantic import RootModel\nclass _Name(RootModel[str]):\n    @property\n    def size(self): return 1\n",
            id="method-first",
        ),
        pytest.param("from pydantic import RootModel\nclass _Name(RootModel[str]): pass\n", id="one-line-body"),
    ],
)
def test_leaves_unproven_models(source: str) -> None:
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
