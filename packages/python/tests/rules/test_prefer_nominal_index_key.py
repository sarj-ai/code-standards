from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_nominal_index_key import PreferNominalIndexKey


_RECORDS = """\
from collections import OrderedDict, defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

OrderId = NewType("OrderId", UUID)
RuleCode = NewType("RuleCode", str)


class Order(BaseModel):
    id: OrderId
    label: str
    parent_id: UUID
    previous_id: OrderId | None = None


class Owner(BaseModel):
    order_id: OrderId


class Refusal(BaseModel):
    owner: Owner


@dataclass(frozen=True)
class Draft:
    rule_code: RuleCode
"""


def _check(body: str) -> list[str]:
    return [item.message for item in PreferNominalIndexKey().check(Path("app/orders.py"), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(PreferNominalIndexKey, analyze) == 2


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "async def load(rows: Sequence[Order]) -> list[Order]:\n"
            "    orders: dict[UUID, Order] = {order.id: order for order in rows}\n"
            "    return list(orders.values())\n",
            id="annotated-local-comprehension",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[UUID, Order]:\n    return {order.id: order for order in rows}\n",
            id="return-comprehension",
        ),
        pytest.param(
            "def first(refusals: list[Refusal]) -> list[Refusal]:\n"
            "    by_id: dict[UUID, Refusal] = {}\n"
            "    for refusal in refusals:\n"
            "        by_id.setdefault(refusal.owner.order_id, refusal)\n"
            "    return list(by_id.values())\n",
            id="setdefault-nested-field",
        ),
        pytest.param(
            "def latest(drafts: list[Draft]) -> list[Draft]:\n"
            "    kept: Mapping[str, Draft] = {}\n"
            "    for draft in drafts:\n"
            "        kept[draft.rule_code] = draft\n"
            "    return list(kept.values())\n",
            id="subscript-store-dataclass",
        ),
        pytest.param(
            "class Reader:\n"
            "    def __init__(self, rows: list[Order]) -> None:\n"
            "        self.orders: dict[UUID, Order] = {order.id: order for order in rows}\n",
            id="attribute-comprehension",
        ),
        pytest.param(
            "def index(pairs: list[tuple[int, Order]]) -> dict[UUID, Order]:\n"
            "    return {order.id: order for _, order in pairs}\n",
            id="unpacked-comprehension-target",
        ),
        pytest.param(
            "def index(groups: list[list[Order]]) -> dict[UUID, Order]:\n"
            "    return {order.id: order for group in groups for order in group}\n",
            id="multi-generator-comprehension",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[UUID, Order]:\n"
            "    return dict((order.id, order) for order in rows)\n",
            id="dict-generator-expression",
        ),
        pytest.param(
            "def merge(rows: list[Order]) -> list[Order]:\n"
            "    by_id: dict[UUID, Order] = {}\n"
            "    by_id.update({order.id: order for order in rows})\n"
            "    return list(by_id.values())\n",
            id="update-comprehension",
        ),
        pytest.param(
            "def merge(rows: list[Order]) -> list[Order]:\n"
            "    by_id: dict[UUID, Order] = {}\n"
            "    by_id |= {order.id: order for order in rows}\n"
            "    return list(by_id.values())\n",
            id="bitor-comprehension",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> OrderedDict[UUID, Order]:\n"
            "    by_id: OrderedDict[UUID, Order] = OrderedDict()\n"
            "    for order in rows:\n"
            "        by_id[order.id] = order\n"
            "    return by_id\n",
            id="ordered-dict",
        ),
        pytest.param(
            "def group(refusals: list[Refusal]) -> int:\n"
            "    by_order: dict[UUID, list[Refusal]] = {}\n"
            "    for refusal in refusals:\n"
            "        by_order.setdefault(refusal.owner.order_id, []).append(refusal)\n"
            "    return len(by_order)\n",
            id="setdefault-group",
        ),
        pytest.param(
            "def group(drafts: list[Draft]) -> int:\n"
            "    by_code: defaultdict[str, set[Draft]] = defaultdict(set)\n"
            "    for draft in drafts:\n"
            "        by_code[draft.rule_code].add(draft)\n"
            "    return len(by_code)\n",
            id="defaultdict-group",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> 'dict[UUID, Order]':\n    return {order.id: order for order in rows}\n",
            id="quoted-return",
        ),
        pytest.param(
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n",
            id="attribute-written-in-another-method",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> int:\n"
            "    by_id: dict[UUID, Order] = dict()\n"
            "    for order in rows:\n"
            "        by_id[order.id] = order\n"
            "    return len(by_id)\n",
            id="index-started-with-dict-call",
        ),
        pytest.param(
            "class Reader:\n"
            "    def __init__(self, first: Order) -> None:\n"
            "        self.orders: dict[UUID, Order] = {first.id: first}\n"
            "\n"
            "    def reload(self, rows: list[Order]) -> None:\n"
            "        self.orders = {order.id: order for order in rows}\n"
            "\n"
            "    def clear(self) -> None:\n"
            "        self.orders = {}\n",
            id="attribute-replaced-under-the-same-key",
        ),
        pytest.param(
            "def group(refusals: list[Refusal]) -> int:\n"
            "    by_order: dict[UUID, list[Refusal]] = {}\n"
            "    for refusal in refusals:\n"
            "        if refusal.owner.order_id not in by_order:\n"
            "            by_order[refusal.owner.order_id] = []\n"
            "        by_order[refusal.owner.order_id].append(refusal)\n"
            "    return len(by_order)\n",
            id="group-created-under-the-same-key",
        ),
        pytest.param(
            "class Queue:\n"
            "    def __init__(self, owners: list[Owner]) -> None:\n"
            '        self.pending: "dict[UUID, deque[Owner]]" = {}\n'
            "        for owner in owners:\n"
            "            self.pending[owner.order_id].appendleft(owner)\n",
            id="quoted-attribute-group",
        ),
    ],
)
def test_reports_index_that_erases_the_stored_value_key(body: str) -> None:
    [message] = _check(body)
    assert "declare the key as" in message


def test_finding_is_an_error_at_the_annotation() -> None:
    body = "def index(rows: list[Order]) -> dict[UUID, Order]:\n    return {order.id: order for order in rows}\n"
    [finding] = PreferNominalIndexKey().check(Path("app/orders.py"), _RECORDS + body)
    assert finding.severity is Severity.ERROR
    assert "`OrderId`" in finding.message
    assert "`order.id`" not in finding.message
    assert "`id`" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def index(rows: list[Order]) -> dict[OrderId, Order]:\n    return {order.id: order for order in rows}\n",
            id="nominal-key",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[str, Order]:\n    return {order.label: order for order in rows}\n",
            id="plain-field",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[UUID, Order]:\n"
            "    return {order.parent_id: order for order in rows}\n",
            id="raw-uuid-field",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[str, Order]:\n    return {str(order.id): order for order in rows}\n",
            id="derived-key",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[str, Order]:\n    return {order.id: order for order in rows}\n",
            id="other-carrier",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[UUID, Order]:\n"
            "    return {order.previous_id: order for order in rows if order.previous_id}\n",
            id="optional-field",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> dict[UUID, str]:\n    return {order.id: order.label for order in rows}\n",
            id="value-is-not-the-record",
        ),
        pytest.param(
            "def index(rows: list[Order], owners: list[Owner]) -> dict[UUID, Order]:\n"
            "    by_id: dict[UUID, Order] = {}\n"
            "    for order, owner in zip(rows, owners, strict=True):\n"
            "        by_id[owner.order_id] = order\n"
            "    return by_id\n",
            id="key-from-another-record",
        ),
        pytest.param(
            "def index(rows: list[Order | Owner]) -> dict[UUID, Order | Owner]:\n"
            "    return {row.id: row for row in rows}\n",
            id="union-value",
        ),
        pytest.param(
            "def group(owners: list[Owner]) -> int:\n"
            "    by_order: defaultdict[OrderId, list[Owner]] = defaultdict(list)\n"
            "    for owner in owners:\n"
            "        by_order[owner.order_id].append(owner)\n"
            "    return len(by_order)\n",
            id="nominal-group-key",
        ),
        pytest.param(
            "def group(rows: list[Order]) -> int:\n"
            "    by_parent: defaultdict[UUID, list[Order]] = defaultdict(list)\n"
            "    for order in rows:\n"
            "        by_parent[order.parent_id].append(order)\n"
            "    return len(by_parent)\n",
            id="raw-group-key",
        ),
        pytest.param(
            "def group(rows: list[Order], owners: list[Owner]) -> int:\n"
            "    by_order: defaultdict[UUID, list[Order]] = defaultdict(list)\n"
            "    for order, owner in zip(rows, owners, strict=True):\n"
            "        by_order[owner.order_id].append(order)\n"
            "    return len(by_order)\n",
            id="group-key-from-another-record",
        ),
        pytest.param(
            "def group(rows: list[Order]) -> int:\n"
            "    by_id: defaultdict[UUID, list[Order | Owner]] = defaultdict(list)\n"
            "    for order in rows:\n"
            "        by_id[order.id].append(order)\n"
            "    return len(by_id)\n",
            id="union-group-element",
        ),
        pytest.param(
            "def index(owners: list[Owner], fallback: UUID) -> int:\n"
            "    by_id: dict[UUID, Owner] = {}\n"
            "    for owner in owners:\n"
            "        by_id[owner.order_id] = owner\n"
            "        by_id[fallback] = owner\n"
            "    return len(by_id)\n",
            id="index-also-holds-a-raw-key",
        ),
        pytest.param(
            "def group(rows: list[Order]) -> int:\n"
            "    by_id: defaultdict[UUID, list[Order]] = defaultdict(list)\n"
            "    for order in rows:\n"
            "        by_id[order.id].append(order)\n"
            "        by_id[order.parent_id].append(order)\n"
            "    return len(by_id)\n",
            id="group-also-holds-a-raw-key",
        ),
        pytest.param(
            "def index(rows: list[Order], known: dict[UUID, Order]) -> int:\n"
            "    by_id: dict[UUID, Order] = {order.id: order for order in rows}\n"
            "    by_id.update(known)\n"
            "    return len(by_id)\n",
            id="merged-with-an-unproven-mapping",
        ),
        pytest.param(
            "class State(BaseModel):\n"
            "    groups: dict[UUID, list[Order]]\n\n\n"
            "def group(rows: list[Order]) -> int:\n"
            "    groups: dict[OrderId, list[Order]] = defaultdict(list)\n"
            "    for order in rows:\n"
            "        groups[order.id].append(order)\n"
            "    return len(groups)\n",
            id="class-field-shares-a-local-name",
        ),
        pytest.param(
            "def group(rows: list[Order]) -> int:\n"
            "    groups: dict[UUID, list[Order]] = {}\n\n"
            "    def fill(groups: dict[OrderId, list[Order]]) -> None:\n"
            "        for order in rows:\n"
            "            groups[order.id].append(order)\n\n"
            "    fill({})\n"
            "    return len(groups)\n",
            id="nested-parameter-shadows-the-name",
        ),
        pytest.param(
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n\n"
            "    def alias(self, key: UUID, order: Order) -> None:\n"
            "        self.orders[key] = order\n",
            id="attribute-with-a-raw-key-in-another-method",
        ),
        pytest.param(
            "def load() -> dict[UUID, Order]:\n"
            "    return {}\n"
            "\n"
            "\n"
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n"
            "\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n"
            "\n"
            "    def reload(self, seed: dict[UUID, Order]) -> None:\n"
            "        self.orders = load()\n",
            id="attribute-reloaded-by-a-call",
        ),
        pytest.param(
            "def load() -> dict[UUID, Order]:\n"
            "    return {}\n"
            "\n"
            "\n"
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n"
            "\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n"
            "\n"
            "    def reload(self, seed: dict[UUID, Order]) -> None:\n"
            "        self.orders = seed.copy()\n",
            id="attribute-copied-from-a-mapping",
        ),
        pytest.param(
            "def load() -> dict[UUID, Order]:\n"
            "    return {}\n"
            "\n"
            "\n"
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n"
            "\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n"
            "\n"
            "    def reload(self, seed: dict[UUID, Order]) -> None:\n"
            "        self.orders.update(load())\n",
            id="attribute-updated-from-a-call",
        ),
        pytest.param(
            "def load() -> dict[UUID, Order]:\n"
            "    return {}\n"
            "\n"
            "\n"
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n"
            "\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n"
            "\n"
            "    def reload(self, seed: dict[UUID, Order]) -> None:\n"
            "        self.orders.update(**seed)\n",
            id="attribute-updated-by-keywords",
        ),
        pytest.param(
            "def load() -> dict[UUID, list[Order]]:\n"
            "    return {}\n"
            "\n"
            "\n"
            "def group(rows: list[Order]) -> int:\n"
            "    groups: dict[UUID, list[Order]] = load()\n"
            "    for order in rows:\n"
            "        groups[order.id].append(order)\n"
            "    return len(groups)\n",
            id="group-loaded-by-a-call",
        ),
        pytest.param(
            "class Raw(BaseModel):\n"
            "    id: UUID\n"
            "\n"
            "\n"
            "def group(raws: list[Raw], rows: list[Order]) -> int:\n"
            "    groups: dict[UUID, list[Order]] = {}\n"
            "    for item in raws:\n"
            "        groups[item.id] = []\n"
            "    for item in rows:\n"
            "        groups[item.id].append(item)\n"
            "    return len(groups)\n",
            id="same-key-text-for-another-record",
        ),
        pytest.param(
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n"
            "\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n"
            "\n"
            "    def restore(self, snapshot: dict[UUID, Order]) -> None:\n"
            "        self.orders = snapshot\n",
            id="attribute-replaced-in-another-method",
        ),
        pytest.param(
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n"
            "\n"
            "    def add(self, order: Order) -> None:\n"
            "        self.orders[order.id] = order\n"
            "\n"
            "    def swap(self, other: dict[UUID, Order]) -> None:\n"
            "        self.orders, self.previous = other, self.orders\n",
            id="attribute-replaced-by-unpacking",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> int:\n"
            "    by_id: dict[UUID, Order] = {}\n"
            "    for order in rows:\n"
            "        by_id[order.id] = order\n"
            "    by_id = {order.parent_id: order for order in rows}\n"
            "    return len(by_id)\n",
            id="local-rebuilt-with-raw-keys",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> int:\n"
            "    by_id: dict[UUID, Order] = {}\n"
            "    for order in rows:\n"
            "        by_id[order.id] = order\n"
            "    for by_id[UUID(int=0)] in rows:\n"
            "        pass\n"
            "    return len(by_id)\n",
            id="loop-target-writes-a-raw-key",
        ),
        pytest.param(
            "def group(rows: list[Order], seeds: list[UUID]) -> int:\n"
            "    groups: dict[UUID, list[Order]]\n"
            "    groups = {seed: [] for seed in seeds}\n"
            "    for order in rows:\n"
            "        groups[order.id].append(order)\n"
            "    return len(groups)\n",
            id="group-seeded-with-raw-keys",
        ),
        pytest.param(
            "def index(rows: list[Order]) -> int:\n"
            "    by_id: dict[UUID, Order] = {}\n"
            "    for order in rows:\n"
            "        by_id[order.id] = order\n"
            "\n"
            "    def put(key: UUID, order: Order) -> None:\n"
            "        nonlocal by_id\n"
            "        by_id = {key: order}\n"
            "\n"
            "    put(UUID(int=0), rows[0])\n"
            "    return len(by_id)\n",
            id="nonlocal-rebinding",
        ),
        pytest.param(
            "class Reader:\n"
            "    def __init__(self) -> None:\n"
            "        self.orders: dict[UUID, Order] = {}\n"
            "\n"
            "    @staticmethod\n"
            "    def add(other: Holder, order: Order) -> None:\n"
            "        other.orders[order.id] = order\n",
            id="static-method-writes-another-object",
        ),
    ],
)
def test_skips_indexes_without_an_erased_own_key(body: str) -> None:
    assert _check(body) == []


def test_resolves_records_and_ids_from_other_modules(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text(
        'from typing import NewType\nfrom uuid import UUID\n\nOrderId = NewType("OrderId", UUID)\n', encoding="utf-8"
    )
    (tmp_path / "models.py").write_text(
        "from pydantic import BaseModel\n\nfrom ids import OrderId\n\n\nclass Order(BaseModel):\n    id: OrderId\n",
        encoding="utf-8",
    )
    consumer = tmp_path / "store.py"
    consumer.write_text(
        "from uuid import UUID\n\nfrom models import Order\n\n\n"
        "def index(rows: list[Order]) -> list[Order]:\n"
        "    orders: dict[UUID, Order] = {order.id: order for order in rows}\n"
        "    return list(orders.values())\n",
        encoding="utf-8",
    )
    diagnostics = analyze([PreferNominalIndexKey.id], [consumer])
    assert [(item.path.name, item.line, item.code) for item in diagnostics] == [("store.py", 7, "SARJ603")]


def test_reports_builtins_dict_annotation(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text(
        'from typing import NewType\nfrom uuid import UUID\n\nOrderId = NewType("OrderId", UUID)\n', encoding="utf-8"
    )
    (tmp_path / "models.py").write_text(
        "from pydantic import BaseModel\n\nfrom ids import OrderId\n\n\nclass Order(BaseModel):\n    id: OrderId\n",
        encoding="utf-8",
    )
    consumer = tmp_path / "store.py"
    consumer.write_text(
        "import builtins\nfrom uuid import UUID\n\nfrom models import Order\n\n\n"
        "def index(rows: list[Order]) -> builtins.dict[UUID, Order]:\n"
        "    return builtins.dict((order.id, order) for order in rows)\n",
        encoding="utf-8",
    )
    diagnostics = analyze([PreferNominalIndexKey.id], [consumer])
    assert [(item.path.name, item.line, item.code) for item in diagnostics] == [("store.py", 7, "SARJ603")]
