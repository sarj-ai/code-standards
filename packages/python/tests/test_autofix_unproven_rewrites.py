from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules import REGISTRY


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_rule_contracts import RuleId

_MODEL = (
    "from typing import Annotated\nfrom pydantic import BaseModel, Field, StringConstraints\n"
    "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"
)
_KEEPS_FIELD = "class _Other(BaseModel):\n    size: int = Field(description='size')\n"
_ALIAS = "from typing import Literal\ntype Unit = Literal['metre', 'foot']\n"
_LAZY_IMPORT = (
    "import typing\nfrom pydantic import BaseModel\nif typing.TYPE_CHECKING:\n    from decimal import Decimal\n"
    "class Invoice(BaseModel):\n    total: Decimal\n"
)
_TYPE_CHECKING_ONLY = (
    "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\nif TYPE_CHECKING:\n"
    "    from decimal import Decimal\nclass Invoice(BaseModel):\n    total: Decimal\n"
)
_SEARCH = "def find(rows, name):\n    for row in rows:\n        if row == name:\n            return {found}\n    return None\n"
_FUTURE = "from __future__ import annotations\nfrom dataclasses import dataclass\n@dataclass\nclass Node:\n"
_LOGURU = "from loguru import logger\ntry:\n    action()\nexcept ValueError:\n"


@pytest.fixture
def module(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    return tmp_path / "service.py"


@pytest.mark.parametrize(
    ("rule_id", "source"),
    [
        pytest.param(
            "prefer-shared-nonempty-str",
            f"{_MODEL}{_KEEPS_FIELD}class Lead(BaseModel):\n    name: str = Field(\n        # CRM export\n        min_length=1,\n    )\n",
            id="comment-in-field",
        ),
        pytest.param(
            "prefer-shared-nonempty-str",
            f"{_MODEL}{_KEEPS_FIELD}class Lead(BaseModel):\n    register: str = Field(min_length=1)\n",
            id="name-inherited-from-base-model",
        ),
        pytest.param(
            "prefer-shared-nonempty-str",
            f"{_MODEL}{_KEEPS_FIELD}class _Labelled:\n    label = 'none'\nclass Lead(_Labelled, BaseModel):\n    label: str = Field(min_length=1)\n",
            id="name-inherited-from-mixin",
        ),
        pytest.param(
            "prefer-shared-nonempty-str",
            f"{_MODEL}{_KEEPS_FIELD}class Lead(BaseModel):\n    name: str = (Field(min_length=1))\n",
            id="parenthesized-field",
        ),
        pytest.param(
            "no-future-annotations-py314",
            f"{_FUTURE}    value: int\n    parent: 'Node' | None = None\n",
            id="quoted-type-joined-with-none",
        ),
        pytest.param(
            "prefer-named-literal-alias",
            f"{_ALIAS}def convert(unit: Literal['metre', 'foot']) -> None:\n    pass\nagent = Agent(tools=[convert])\n",
            id="function-handed-to-a-framework",
        ),
        pytest.param(
            "prefer-named-literal-alias",
            f"{_ALIAS.replace('type Unit', 'Unit')}def convert(unit: Literal['foot', 'metre']) -> None:\n    pass\nagent = Agent(tools=[convert])\n",
            id="members-in-another-order",
        ),
        pytest.param(
            "prefer-named-literal-alias",
            "from __future__ import annotations\nfrom typing import Literal\ndef convert(unit: Literal['metre', 'foot']) -> None:\n    pass\nADAPTER = TypeAdapter(convert)\nUnit = Literal['metre', 'foot']\n",
            id="alias-declared-after-a-function-handed-out",
        ),
        pytest.param(
            "prefer-walrus-comprehension-filter",
            "def names(items: list[str]) -> str:\n    return ', '.join(sorted(item.lower() for item in items if item.lower() != 'all'))\n",
            id="compared-call-below-nested-calls",
        ),
        pytest.param(
            "prefer-next-over-search-loop", _SEARCH.format(found="lambda value: value == row"), id="returned-lambda"
        ),
        pytest.param(
            "prefer-collection-comprehension",
            "def rates() -> list[tuple[str, float]]:\n    found = []\n    for name, rate in [('a', 1), ('b', 2)]:\n        found.append((name, rate))\n    return found\n",
            id="declared-return-of-a-bare-collection",
        ),
        pytest.param(
            "prefer-collection-comprehension",
            "def limits():\n    found = []\n    for name, limit in [('a', 10_000), ('b', 2)]:\n        found.append((name, limit))\n    return found\n",
            id="grouped-digits",
        ),
        pytest.param(
            "no-loguru-exc-info",
            f"{_LOGURU}    logger.error('bad {{{{}}}} payload', exc_info=True)\n",
            id="braces-formatted-only-with-the-keyword",
        ),
    ],
)
def test_reports_without_rewriting_when_the_rewrite_changes_meaning(module: Path, rule_id: RuleId, source: str) -> None:
    assert REGISTRY[rule_id]().check(module, source)
    assert fix_source(module, source, rule_ids=[rule_id]) == source


@pytest.mark.parametrize(
    ("rule_id", "source", "expected"),
    [
        (
            "prefer-shared-nonempty-str",
            f"{_MODEL}{_KEEPS_FIELD}class Lead(BaseModel):\n    name: str = Field(min_length=1)\n",
            f"{_MODEL}{_KEEPS_FIELD}class Lead(BaseModel):\n    name: NonEmptyStr\n",
        ),
        (
            "no-future-annotations-py314",
            f"{_FUTURE}    value: int\n    names: list['str'] | None = None\n",
            f"{_FUTURE}    value: int\n    names: list['str'] | None = None\n".partition("\n")[2],
        ),
        (
            "prefer-named-literal-alias",
            f"{_ALIAS}def convert(unit: Literal['metre', 'foot']) -> None:\n    pass\nconvert('foot')\n",
            f"{_ALIAS}def convert(unit: Unit) -> None:\n    pass\nconvert('foot')\n",
        ),
        (
            "prefer-walrus-comprehension-filter",
            "def names(items: list[str]) -> str:\n    return ', '.join(item.lower() for item in items if item.lower() != 'all')\n",
            "def names(items: list[str]) -> str:\n    return ', '.join(lowered_item for item in items if (lowered_item := item.lower()) != 'all')\n",
        ),
        (
            "no-loguru-exc-info",
            f"{_LOGURU}    logger.error('bad {{}} payload', 3, exc_info=True)\n",
            f"{_LOGURU}    logger.opt(exception=True).error('bad {{}} payload', 3)\n",
        ),
    ],
)
def test_still_rewrites_the_proven_shape(module: Path, rule_id: RuleId, source: str, expected: str) -> None:
    assert fix_source(module, source, rule_ids=[rule_id]) == expected


@pytest.mark.parametrize(
    ("source", "kept"),
    [
        (f"{_LAZY_IMPORT}def read(value: 'typing.Any') -> None:\n    pass\n", "import typing\n"),
        (f"{_TYPE_CHECKING_ONLY}FLAG = 'TYPE_CHECKING'\n", "from typing import TYPE_CHECKING\n"),
    ],
)
def test_model_import_fix_keeps_a_typing_import_named_in_quotes(module: Path, source: str, kept: str) -> None:
    fixed = fix_source(module, source, rule_ids=["no-type-checking-only-model-annotation"])
    assert fixed != source
    assert kept in fixed


_LOADER = "from typing import Protocol\nclass _Loader(Protocol):\n    def load(self, name: str) -> str:\n        raise NotImplementedError\n"
_RETAINED = "from collections.abc import Sequence\n\n_TYPES = (Sequence,)\n\n\ndef read(rows: Sequence[str]) -> int:\n    return len(rows)\n"
_ROUTES = (
    "from collections.abc import Mapping\nclass Router:\n    def __init__(self, routes: Mapping[str, str]) -> None:\n"
    "        self._routes: dict[str, str] = dict(routes)\n    def target(self, path: str | None) -> str | None:\n        {read}\n"
)
_CARRIER = (
    "from typing import NewType\nfrom pydantic import BaseModel\nCarrierId = NewType('CarrierId', str)\n"
    "class Shipment(BaseModel):\n    carrier_id: CarrierId\ndef carrier_of(shipment: Shipment) -> str:\n    return shipment.carrier_id\n"
)
_ROUTE = (
    "from typing import Annotated, NewType\nfrom fastapi import APIRouter, Path\nShipmentId = NewType('ShipmentId', str)\n"
    "router = APIRouter()\n@router.get('/{shipment_id}')\nasync def show_shipment(shipment_id: Annotated[str, Path()]) -> None:\n"
    "    await load(ShipmentId(shipment_id))\n"
)


@pytest.mark.parametrize(
    ("rule_id", "source", "user"),
    [
        pytest.param(
            "no-raising-protocol-method",
            _LOADER,
            "from service import _Loader\nclass Files(_Loader):\n    pass\n",
            id="inherited-protocol-method",
        ),
        pytest.param(
            "no-import-retention-constant", _RETAINED, "from service import _TYPES\n", id="constant-imported-elsewhere"
        ),
        pytest.param(
            "prefer-read-only-container-attribute",
            _ROUTES.format(read="return self._routes.get(path or '')"),
            "from service import Router as Base\nclass Editable(Base):\n    def add(self) -> None:\n        self._routes['a'] = 'b'\n",
            id="attribute-written-by-a-subclass",
        ),
        pytest.param(
            "no-erased-nominal-return",
            _CARRIER,
            "import service\nnames: list[str] = [service.carrier_of(s) for s in shipments]\n",
            id="result-collected-elsewhere",
        ),
        pytest.param(
            "no-erased-nominal-return",
            _CARRIER.replace(
                "def carrier_of(shipment: Shipment) -> str:\n    return",
                "class _Lookup:\n    def carrier_of(self, shipment: Shipment) -> str:\n        return",
            ),
            "from service import _Lookup\nclass Cached(_Lookup):\n    pass\n",
            id="method-of-a-private-class-subclassed-elsewhere",
        ),
        pytest.param(
            "prefer-nominal-route-parameter",
            _ROUTE,
            "from service import show_shipment\nasync def test_show() -> None:\n    await show_shipment('abc')\n",
            id="route-called-directly",
        ),
    ],
)
def test_rewrites_only_while_no_other_file_depends_on_the_old_shape(
    module: Path, rule_id: RuleId, source: str, user: str
) -> None:
    module.write_text(source, encoding="utf-8")
    assert fix_source(module, source, rule_ids=[rule_id]) != source
    (module.parent / "user.py").write_text(user, encoding="utf-8")
    assert fix_source(module, source, rule_ids=[rule_id]) == source


@pytest.mark.parametrize(
    "read",
    [
        "return path.upper() if path in self._routes else None",
        "return 'same' if self._routes.keys() == {'a'} else None",
        "return next(iter(reversed(self._routes.values())), None)",
        "return max([path or ''], self._routes)[0]",
        "return next((path for path in [None, 'a'] if path in self._routes), None)",
    ],
)
def test_keeps_an_attribute_type_that_a_reader_relies_on(module: Path, read: str) -> None:
    source = _ROUTES.format(read=read)
    assert fix_source(module, source, rule_ids=["prefer-read-only-container-attribute"]) == source


def test_keeps_a_nominal_return_out_of_invariant_collections(module: Path) -> None:
    source = f"{_CARRIER}def names(shipments: list[Shipment]) -> list[str]:\n    found = [carrier_of(item) for item in shipments]\n    return found\n"
    assert fix_source(module, source, rule_ids=["no-erased-nominal-return"]) == source


@pytest.mark.parametrize(
    ("rule_id", "source"),
    [
        (
            "no-raising-protocol-method",
            _LOADER.replace("NotImplementedError\n", "NotImplementedError(MISSING)\n").replace(
                "class", "from texts import MISSING\nclass", 1
            ),
        ),
        (
            "no-import-retention-constant",
            "import xml.dom.minidom\nimport xml.etree.ElementTree\n\n_KEPT = (xml.etree.ElementTree.Element,)\n\n\ndef read(text: str) -> xml.dom.minidom.Document:\n    return xml.dom.minidom.parseString(text)\n",
        ),
    ],
)
def test_keeps_the_only_use_of_an_import(module: Path, rule_id: RuleId, source: str) -> None:
    assert REGISTRY[rule_id]().check(module, source)
    assert fix_source(module, source, rule_ids=[rule_id]) == source


@pytest.mark.parametrize(
    ("rule_id", "source", "user"),
    [
        (
            "no-raising-protocol-method",
            _LOADER,
            "import service\nBase = service._Loader\nclass Files(Base):\n    pass\n",
        ),
        ("no-import-retention-constant", _RETAINED, "replace = patch('service._TYPES', ())\n"),
    ],
)
def test_follows_indirect_uses_in_other_files(module: Path, rule_id: RuleId, source: str, user: str) -> None:
    (module.parent / "user.py").write_text(user, encoding="utf-8")
    assert fix_source(module, source, rule_ids=[rule_id]) == source


@pytest.mark.parametrize(
    "body",
    [
        "return list(carrier_of(item) for item in shipments)",
        "return list(map(carrier_of, shipments))",
        "first = carrier_of(shipments[0])\n    return [first]",
        "for first in (carrier_of(shipments[0]),):\n        return [first]\n    return []",
    ],
)
def test_keeps_a_nominal_return_that_reaches_a_collection(module: Path, body: str) -> None:
    source = f"{_CARRIER}def names(shipments: list[Shipment]) -> list[str]:\n    {body}\n"
    assert fix_source(module, source, rule_ids=["no-erased-nominal-return"]) == source


@pytest.mark.parametrize(
    ("rule_id", "source"),
    [
        pytest.param(
            "prefer-read-only-container-attribute",
            _ROUTES.replace("str | None", "str").format(read="return path if path in self._routes else ''"),
            id="membership-of-the-key-type",
        ),
        pytest.param(
            "prefer-next-over-search-loop",
            _SEARCH.format(found="row").replace("row == name", "max(row, key=lambda item: -item) == name"),
            id="lambda-in-the-condition",
        ),
        pytest.param(
            "prefer-shared-nonempty-str",
            f"{_MODEL}{_KEEPS_FIELD}class Lead(BaseModel):\n    name: str = Field(min_length=1)  # CRM name\n",
            id="comment-after-the-field",
        ),
        pytest.param(
            "no-future-annotations-py314",
            "from __future__ import annotations\ndef read() -> None:\n    found: 'int' | None = None\n    print(found)\n",
            id="quoted-type-on-a-local",
        ),
        pytest.param(
            "prefer-walrus-comprehension-filter",
            "def show(items: list[str]) -> None:\n    print(sorted(item.lower() for item in items if item.lower() != 'all'))\n",
            id="nested-call-without-a-join",
        ),
        pytest.param(
            "prefer-named-literal-alias",
            f"{_ALIAS.replace('type Unit', 'Unit')}def convert(unit: Literal['metre', 'foot']) -> None:\n    pass\nagent = Agent(tools=[convert])\n",
            id="schema-stays-the-same",
        ),
    ],
)
def test_rewrites_shapes_close_to_a_refused_one(module: Path, rule_id: RuleId, source: str) -> None:
    fixed = fix_source(module, source, rule_ids=[rule_id])
    assert fixed != source
    assert fix_source(module, fixed, rule_ids=[rule_id]) == fixed
    assert fixed.count("# CRM name") == source.count("# CRM name")


@pytest.mark.parametrize("text", ['"""Explicit typing only."""', "HINT = 'stop typing now'"])
def test_prose_does_not_keep_a_typing_import(module: Path, text: str) -> None:
    fixed = fix_source(module, f"{text}\n{_LAZY_IMPORT}", rule_ids=["no-type-checking-only-model-annotation"])
    assert "import typing" not in fixed
