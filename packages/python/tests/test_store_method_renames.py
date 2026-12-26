from dataclasses import dataclass
from pathlib import Path

import pytest

from sarj_python_lint.__main__ import main
from sarj_python_lint._store_method_renames import plan_renames


_STORE = """import abc

class OrderStore(abc.ABC):
    @abc.abstractmethod
    async def settle_order(self, key: str) -> None: ...

class PsqlOrderStore(OrderStore):
    async def settle_order(self, key: str) -> None:
        \"\"\"é: settle_order never settles twice.\"\"\"
"""
_CALLER = """from app.store import OrderStore

async def close(store: OrderStore) -> None:
    key = "é"; await store.settle_order(key)  # settle_order is final
"""


@dataclass(frozen=True, slots=True)
class _Outcome:
    renames: tuple[str, ...]
    reasons: tuple[str, ...]


def _plan(*extra: str, store: str = _STORE) -> _Outcome:
    sources = {Path("app/store.py"): store, Path("app/caller.py"): _CALLER}
    sources |= {Path(f"app/extra_{index}.py"): source for index, source in enumerate(extra)}
    plan = plan_renames(sources)
    return _Outcome(tuple(item.old for item in plan.renames), tuple(item.reason for item in plan.skipped))


def test_renames_every_definition_caller_and_note_then_has_nothing_left() -> None:
    fake = "from app.store import OrderStore as Base\nclass FakeOrders(Base):\n    async def settle_order(self, key: str) -> None:\n        await super().settle_order(key)\n"
    mock = "from unittest.mock import AsyncMock\ndef test_close(mock_store: AsyncMock) -> None:\n    mock_store.settle_order.return_value = None\n    mock_store.settle_order = None\n"
    sources = {
        Path("app/store.py"): _STORE,
        Path("app/caller.py"): _CALLER,
        Path("tests/fake.py"): fake,
        Path("tests/test_close.py"): mock,
    }
    plan = plan_renames(sources)
    assert plan.sources == {path: source.replace("settle_order", "settle") for path, source in sources.items()}
    assert [(item.places, item.files) for item in plan.renames] == [(9, 4)]
    assert plan_renames(plan.sources).renames == ()


def test_leaves_a_local_function_with_the_same_name() -> None:
    router = "from app.store import OrderStore\nclass Router:\n    def __init__(self, store: OrderStore) -> None:\n        self.store = store\n    def build(self) -> None:\n        @self.router.post('/')\n        async def settle_order(key: str) -> None:\n            await self.store.settle_order(key)\n"
    plan = plan_renames({Path("app/store.py"): _STORE, Path("app/router.py"): router})
    assert plan.sources[Path("app/router.py")] == router.replace("store.settle_order", "store.settle")


def test_line_breaks_and_form_feeds_do_not_move_an_edit() -> None:
    router = "\f# é\r\nfrom app.store import OrderStore\r\ndef build(store: OrderStore) -> None:\r\n    \f\r\n    def settle_order() -> None:\r\n        store.settle_order()\r\n"
    plan = plan_renames({Path("app/store.py"): _STORE, Path("app/router.py"): router})
    assert plan.sources[Path("app/router.py")] == router.replace("store.settle_order", "store.settle")


def test_keeps_a_name_used_as_anything_but_a_method(subtests: pytest.Subtests) -> None:
    for extra in [
        "NAME = 'settle_order'\n",
        "PATCH = 'app.store.OrderStore.settle_order'\n",
        "def go(name: str) -> str:\n    return f'{name}.settle_order()'\n",
        "HANDLERS = ['settleOrder']\n",
        "class SettleOrder: ...\n",
        "class Action(StrEnum):\n    SETTLE_ORDER = auto()\n",
        r"PATH = 'store\\settle_order'",
        r"PATH = r'rooms\settle_order'",
        r"NAMES = 'close\nsettle_order'.split()",
        "def go() -> None:\n    # settle_order is public\n    def settle_order() -> None: ...\n",
        'def go() -> None:\n    """>>> store.settle_order()"""\n',
        "double = dict(settle_order=1)\n",
        "def go(item: object) -> None:\n    match item:\n        case object(settle_order=1): ...\n",
        "class Row:\n    settle_order: int\n",
        "settle_order = print\n",
        "def settle_order() -> None: ...\n",
        "def go(run) -> None:\n    def settle_order() -> None: ...\n    run(settle_order)\n",
        "from app.jobs import settle_order\n",
        "class Fake:\n    if True:\n        def settle_order(self) -> None: ...\n",
        "class Fake:\n    def go(self) -> None:\n        global settle_order\n",
    ]:
        with subtests.test(extra=extra):
            outcome = _plan(extra)
            assert outcome.renames == ()
            assert outcome.reasons[0].startswith("it is also used as something other than a method")


@pytest.mark.parametrize(
    "extra",
    [
        "class Row:\n    settle: int\n",
        "def stop(item: object) -> bool:\n    return hasattr(item, 'settle')\n",
        "import contextlib\ndef stop(item: object) -> None:\n    with contextlib.suppress(AttributeError):\n        item.settle()\n",
        "# settle is reserved\n",
        r"WORD = re.compile(r'\bsettle\b')",
    ],
)
def test_keeps_a_name_whose_replacement_is_already_in_the_tree(extra: str) -> None:
    assert _plan(extra) == _Outcome((), ("`settle` already appears in the tree",))


def test_keeps_a_name_the_tree_does_not_prove(subtests: pytest.Subtests) -> None:
    for extra, reason in [
        ("class Ledger:\n    def settle_order(self) -> None: ...\n", "unrelated classes also define it"),
        (
            "import sdk\nclass Row(sdk.Base):\n    def go(self) -> None:\n        self.settle_order()\n",
            "a class outside the family reads it from itself",
        ),
        (
            "import sdk\nclass Row(sdk.Base):\n    def go(self) -> None:\n        super().settle_order()\n",
            "a class outside the family reads it from itself",
        ),
        (
            "from app.store import OrderStore\nfrom app.trace import register\n@register\nclass Fake(OrderStore): ...\n",
            "`Fake` has a base class or class option",
        ),
        (
            "import sdk\nfrom app.store import OrderStore\nclass Fake(OrderStore, sdk.Mixin): ...\n",
            "`Fake` has a base class",
        ),
        (
            "from app.store import OrderStore\nclass Fake(OrderStore, metaclass=type): ...\n",
            "`Fake` has a base class or class option",
        ),
        (
            "from app.store import OrderStore\nfrom app.trace import timed\nclass Fake(OrderStore):\n    @timed\n    def settle_order(self) -> None: ...\n",
            "a decorator could depend on its name",
        ),
        (
            "import sdk\nclass PsqlOrderStore(sdk.Client): ...\nPsqlOrderStore().settle_order()\n",
            "more than one class is named `PsqlOrderStore`",
        ),
        (
            "import sdk\nfrom app.store import OrderStore\nOrderStore.register(sdk.Client)\n",
            "nothing shows that a class registered in app/extra_0.py",
        ),
        ("class OrderStore: ...\n", "more than one class is named `OrderStore`"),
        (
            "from sdk.stores import OrderStore\nclass Fake(OrderStore):\n    def settle_order(self) -> None: ...\n",
            "`Fake` has a base class",
        ),
    ]:
        with subtests.test(extra=extra, reason=reason):
            outcome = _plan(extra)
            assert outcome.renames == ()
            assert outcome.reasons[0].startswith(reason)


def test_keeps_a_name_called_on_anything_not_shown_to_be_an_owner(subtests: pytest.Subtests) -> None:
    for extra in [
        "import app.jobs\napp.jobs.settle_order()\n",
        "from app import jobs\njobs.settle_order()\n",
        "def go(client) -> None:\n    client.settle_order()\n",
        "from sdk import Client\ndef go(client: Client) -> None:\n    client.settle_order()\n",
        "from sdk import Client\ndef go(client: 'Client | None') -> None:\n    client.settle_order()\n",
        "from sdk import Client\nclass Jobs:\n    def __init__(self, client: Client) -> None:\n        self._client = client\n    def go(self) -> None:\n        self._client.settle_order()\n",
        "from app.store import OrderStore\nfrom sdk import Client\ndef go(orders: OrderStore | Client) -> None:\n    orders.settle_order()\n",
        "from app.store import OrderStore\nfrom sdk import Client\ndef go(orders: tuple[OrderStore, Client]) -> None:\n    orders[1].settle_order()\n",
        "from unittest.mock import AsyncMock\nfrom sdk import Client\nclient = AsyncMock(spec=Client)\nclient.settle_order()\n",
        "from unittest.mock import create_autospec\nfrom sdk import Client\nclient = create_autospec(Client)\nclient.settle_order()\n",
        "from sdk import Context\ndef go(ctx: Context) -> None:\n    ctx.store.settle_order()\n",
        "from sdk import Context\ndef go(ctx: object) -> None:\n    ctx = Context()\n    ctx.store.settle_order()\n",
        "from sdk import Context\ndef go(ctx: Context) -> None:\n    ctx.repos[0].store().settle_order()\n",
        "from sdk import Client\ndef go(client: Client) -> None:\n    for store in client.stores():\n        store.settle_order()\n",
        "from sdk import Client\ndef go(client: Client) -> None:\n    [store.settle_order() for store in client.stores()]\n",
        "from sdk import open_all\nstore, user = open_all()\nstore.settle_order()\n",
        "from sdk import Client\nclass Jobs:\n    def __init__(self) -> None:\n        self.store, self.user = Client(), 1\n    def go(self) -> None:\n        self.store.settle_order()\n",
        "def go(item: object) -> None:\n    match item:\n        case [store]:\n            store.settle_order()\n",
        "from app.types import Remote\nfrom app.store import OrderStore\ndef go(orders: OrderStore | Remote) -> None:\n    orders.settle_order()\n",
        "from typing import Any\nfrom app.store import OrderStore\ndef go(orders: OrderStore | Any) -> None:\n    orders.settle_order()\n",
        "from sdk import *\nfrom app.store import OrderStore\norders = OrderStore() if OrderStore else Client()\norders.settle_order()\n",
        "from app.store import OrderStore\nclass Proxy:\n    def __getattr__(self, name: str) -> None: ...\ndef go(orders: OrderStore | Proxy) -> None:\n    orders.settle_order()\n",
        "def go(client: object) -> None:\n    client.settle_order()\n",
        "from sdk import Client\nclient = Client()\nclient.settle_order()\n",
        "from sdk import Client\nClient().settle_order()\n",
        "from sdk import Client\nClient.settle_order()\n",
        "import sdk\nsdk.Client().settle_order()\n",
        "from sdk import make_client\nmake_client().settle_order()\n",
        "from sdk import CLIENT\nCLIENT.settle_order()\n",
        "from sdk import OrderStore\ndef go(store: OrderStore) -> None:\n    store.settle_order()\n",
        "import sdk\nclass Client(sdk.Client): ...\ndef go(client: Client) -> None:\n    client.settle_order()\n",
        "from app.store import OrderStore\nfrom sdk import Client\ndef go(store: OrderStore) -> None: ...\ndef stop(store: Client) -> None:\n    store.settle_order()\n",
        "from app.store import OrderStore\nfrom sdk import Client\ndef go(store: OrderStore) -> None:\n    client = store or Client()\n    client.settle_order()\n",
    ]:
        with subtests.test(extra=extra):
            outcome = _plan(extra)
            assert outcome.renames == ()
            assert outcome.reasons[0].startswith("nothing shows that `")


def test_keeps_a_name_reached_through_a_library_object_from_another_file(subtests: pytest.Subtests) -> None:
    for owner, caller in [
        (
            "from sdk import Api\ndef get_api() -> Api: ...\n",
            "from app.extra_0 import get_api\nget_api().store.settle_order()\n",
        ),
        (
            "from sdk import Api\ndef get_api():\n    return Api()\n",
            "from app.extra_0 import get_api\nget_api().store.settle_order()\n",
        ),
        ("from sdk import Api\napi = Api()\n", "from app.extra_0 import api\napi.store.settle_order()\n"),
        ("from sdk import Api\napi = Api()\n", "from app import extra_0\nextra_0.api.store.settle_order()\n"),
        ("from sdk import store\n", "from app.extra_0 import store\nstore.settle_order()\n"),
        (
            "from sdk import Client\nclass Deps:\n    store: Client\n",
            "from app.extra_0 import Deps\nfrom app.store import OrderStore\ndef go(store: OrderStore, deps: Deps) -> None:\n    deps.store.settle_order()\n",
        ),
        (
            "from app.store import OrderStore\ndef go(store: OrderStore) -> None:\n    store.settle_order()\n",
            "from sdk import Api\nclass Jobs:\n    def __init__(self, api: Api) -> None:\n        self._api = api\n    def go(self) -> None:\n        self._api.store.settle_order()\n",
        ),
        (
            "from app.store import OrderStore\ndef go(store: OrderStore) -> None:\n    store.settle_order()\n",
            "from sdk import Api\nclass Jobs:\n    def __init__(self) -> None:\n        self._api = Api()\n    def go(self) -> None:\n        self._api.store.settle_order()\n",
        ),
    ]:
        with subtests.test(owner=owner, caller=caller):
            outcome = _plan(owner, caller)
            assert outcome.renames == ()
            assert outcome.reasons[0].startswith("nothing shows that `")


def test_a_file_named_like_a_library_is_not_that_library() -> None:
    sources = {
        Path("app/store.py"): _STORE,
        Path("app/caller.py"): _CALLER,
        Path("app/clerk.py"): "from clerk import store\nstore.settle_order()\n",
    }
    assert plan_renames(sources).renames == ()


def test_keeps_a_name_that_nothing_in_the_tree_calls() -> None:
    plan = plan_renames({Path("app/store.py"): _STORE})
    assert [item.reason for item in plan.skipped] == ["nothing in the tree calls it"]


@pytest.mark.parametrize("client", ["from sdk import Client\n", "import sdk\nclass Client(sdk.Client): ...\n"])
def test_keeps_a_name_when_another_file_ties_the_receiver_to_a_library(client: str) -> None:
    base = f"{client}class Job:\n    def __init__(self, store: Client) -> None:\n        self.store = store\n"
    report = "from app.extra_0 import Job\nclass Report(Job):\n    def go(self) -> None:\n        self.store.settle_order()\n"
    assert _plan(base, report).reasons == ("nothing shows that `self.store` in app/extra_1.py is one of its owners",)


def test_follows_a_call_back_to_its_owner(subtests: pytest.Subtests) -> None:
    for extra in [
        "from app.store import OrderStore as Base\ndef go(store: 'Base | None') -> None:\n    store.settle_order()\n",
        "from unittest import mock\nfrom app import store\norders = mock.AsyncMock(spec=store.OrderStore)\norders.settle_order()\n",
        "from collections.abc import Sequence\nfrom typing import Optional\nfrom app import store\ndef go(orders: Sequence[Optional[store.OrderStore]]) -> None:\n    orders[0].settle_order()\n",
        "from app import store\nstore.PsqlOrderStore().settle_order()\n",
        "from app.store import PsqlOrderStore\norders = PsqlOrderStore()\norders.settle_order()\n",
        "from app.store import OrderStore\ndef orders() -> OrderStore: ...\norders().settle_order()\n",
        "from app.store import OrderStore\ndef go(stores: list[OrderStore]) -> None:\n    for each, _ in zip(stores, stores): ...\n    for store in stores:\n        store.settle_order()\n",
        "from app.store import PsqlOrderStore\norders, count = PsqlOrderStore(), 1\norders.settle_order()\n",
        "from typing import NamedTuple\nfrom app.store import OrderStore\nclass Stores(NamedTuple):\n    orders: OrderStore\ndef go(stores: Stores) -> None:\n    stores.orders.settle_order()\n",
        "from sdk import connect\nfrom app.store import OrderStore\nclass Stores:\n    orders: OrderStore\ndef run() -> None:\n    conn, stores = connect()\ndef go(stores: Stores) -> None:\n    stores.orders.settle_order()\n",
        "from app.store import OrderStore\nclass Deps:\n    store: OrderStore\nclass Tools:\n    deps: Deps\n    def go(self) -> None:\n        self.deps.store.settle_order()\n",
        "from typing import cast\nfrom app.store import OrderStore\ndef go(item: object) -> None:\n    cast('OrderStore', item).settle_order()\n",
        "def go(deps) -> None:\n    deps.store.settle_order()\n",
        "from app.store import OrderStore\ndef go(stores: dict[str, OrderStore]) -> None:\n    stores['a'].settle_order()\n",
    ]:
        with subtests.test(extra=extra):
            assert _plan(extra).renames == ("settle_order",)


def test_keeps_a_name_with_no_safe_replacement(subtests: pytest.Subtests) -> None:
    for store, reason in [
        (
            "class OrderStore:\n    def get_order(self) -> None: ...\n    close = get_order\n",
            "it is also used as something other than a method",
        ),
        (
            "class OrderStore:\n    def close_order(self) -> None: ...  # sarj-noqa: SARJ730 -- public contract\n",
            "a suppression keeps this name",
        ),
        (
            "class OrderStore:\n    \f\n    def close_order(self) -> None: ...  # sarj-noqa: SARJ730 -- public contract\n",
            "a suppression keeps this name",
        ),
        (
            "class OrderStore:\n    def next_order_to_ship(self) -> None: ...\nparser.add_argument('--next-order-to-ship')\n",
            "it is also used as something other than a method",
        ),
        (
            "from app.trace import timed\nclass OrderStore:\n    @timed\n    def drop_order(self) -> None: ...\n    def drop_order(self) -> None: ...\ndef go(store: OrderStore) -> None:\n    store.drop_order()\n",
            "a decorator could depend on its name",
        ),
        (
            "class OnCallStore:\n    def notify_on_call(self) -> None: ...\nclass UserStore:\n    def notify_users_on_call(self) -> None: ...\n",
            "another method would take this name",
        ),
        (
            "class OnCallStore:\n    def notify_call_on_call(self) -> None: ...\n",
            "`notify_on_call` would still repeat the entity",
        ),
        (
            "from typing import Protocol\nclass BlobStore(Protocol):\n    def put_blob(self) -> None: ...\ndef go(store: BlobStore) -> None:\n    store.put_blob()\n",
            "`BlobStore` has a base class or class option",
        ),
        ("class HookStore:\n    def register_hook(self) -> None: ...\n", "`register` is a Python name"),
        ("class OrderStore:\n    def list_orders(self) -> None: ...\n", "`list` is a Python name"),
        (
            "class OrderStore:\n    def get_order(self) -> None: ...\n    def get_orders(self) -> None: ...\n",
            "`get_orders` would also become `get`",
        ),
        (
            "class OrderStore:\n    def get_order(self) -> None: ...\nclass NoteStore:\n    def get_note(self) -> None: ...\n",
            "`get_order` would also become `get`",
        ),
    ]:
        with subtests.test(store=store, reason=reason):
            outcome = _plan(store=store)
            assert outcome.renames == ()
            assert outcome.reasons[0].startswith(reason)


_ORDERS = """from app.store import OrderStore
class CountedOrderStore(OrderStore):
    count: int
    def drop_order(self) -> None: ...
def go(store: CountedOrderStore) -> None:
    store.drop_order()
"""


def test_a_chosen_name_may_be_used_elsewhere_but_not_on_the_store(subtests: pytest.Subtests) -> None:
    sources = {
        Path("app/store.py"): _STORE,
        Path("app/caller.py"): _CALLER,
        Path("app/orders.py"): _ORDERS,
        Path("app/other.py"): "class Door:\n    def close(self) -> None: ...\n",
    }
    for chosen, renamed in [
        ({"settle_order": "close"}, ["settle_order"]),
        ({"settle_order": "list"}, ["settle_order"]),
        ({"settle_order": "close", "drop_order": "discard"}, ["drop_order", "settle_order"]),
        ({"settle_order": "close", "drop_order": "close"}, []),
        ({"settle_order": "count"}, []),
        ({"settle_order": "drop_order"}, []),
        ({"settle_order": "drop_order", "drop_order": "discard"}, []),
        ({"settle_order": "close_order"}, []),
    ]:
        with subtests.test(chosen=chosen):
            plan = plan_renames(sources, chosen=chosen)
            assert [item.old for item in plan.renames] == renamed
            assert not any(old in source for source in {**sources, **plan.sources}.values() for old in renamed)


def test_an_unchosen_rename_does_not_take_a_chosen_name() -> None:
    sources = {Path("app/store.py"): _STORE, Path("app/caller.py"): _CALLER, Path("app/orders.py"): _ORDERS}
    plan = plan_renames(sources, methods=["settle_order"], chosen={"drop_order": "settle"})
    assert [item.old for item in plan.renames] == ["drop_order"]


def test_command_writes_only_when_asked(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "app").mkdir()
    store, caller = tmp_path / "app" / "store.py", tmp_path / "caller.py"
    store.write_text(_STORE, encoding="utf-8")
    caller.write_text(_CALLER, encoding="utf-8")
    assert main(["rename-store-methods", str(tmp_path)]) == 0
    assert store.read_text(encoding="utf-8") == _STORE
    assert main(["rename-store-methods", str(tmp_path), "--method", "settle_order", "--write"]) == 0
    assert "settle_order" not in store.read_text(encoding="utf-8")
    assert "store.settle(key)" in caller.read_text(encoding="utf-8")
    assert capsys.readouterr().out.splitlines() == [
        f"{verb} settle_order -> settle (5 places in 2 files): OrderStore.settle_order, PsqlOrderStore.settle_order"
        for verb in ("would rename", "renamed")
    ]


def test_command_rejects_an_empty_tree_an_unreported_name_and_unreadable_source(tmp_path: Path) -> None:
    assert main(["rename-store-methods", str(tmp_path)]) == 2
    (tmp_path / "store.py").write_text(_STORE, encoding="utf-8")
    assert main(["rename-store-methods", str(tmp_path), "--method", "close"]) == 2
    assert main(["rename-store-methods", str(tmp_path), "--method", "settle_order="]) == 2
    (tmp_path / "broken.py").write_text("def (", encoding="utf-8")
    assert main(["rename-store-methods", str(tmp_path), "--write"]) == 2
    assert (tmp_path / "store.py").read_text(encoding="utf-8") == _STORE


def test_command_reads_a_package_named_like_an_output_folder(tmp_path: Path) -> None:
    (tmp_path / "app" / "coverage").mkdir(parents=True)
    (tmp_path / "app" / "store.py").write_text(_STORE, encoding="utf-8")
    caller = tmp_path / "app" / "coverage" / "caller.py"
    caller.write_text(_CALLER, encoding="utf-8")
    assert main(["rename-store-methods", str(tmp_path), "--write"]) == 0
    assert caller.read_text(encoding="utf-8") == _CALLER.replace("settle_order", "settle")


def test_failed_write_restores_every_file(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    store, caller, link = tmp_path / "app" / "store.py", tmp_path / "z_caller.py", tmp_path / "b_link.py"
    store.write_text(_STORE, encoding="utf-8")
    caller.write_text(_CALLER, encoding="utf-8")
    link.symlink_to(caller)
    assert main(["rename-store-methods", str(tmp_path), "--write"]) == 2
    assert store.read_text(encoding="utf-8") == _STORE
    assert caller.read_text(encoding="utf-8") == _CALLER
