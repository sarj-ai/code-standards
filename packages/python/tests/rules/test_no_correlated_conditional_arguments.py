from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_correlated_conditional_arguments import NoCorrelatedConditionalArguments


_MODELS = (
    "from dataclasses import dataclass\n\n"
    "@dataclass(frozen=True)\n"
    "class RefundRequest:\n"
    "    order_id: str\n"
    "    reason: str | None\n"
    "    notify_customer: bool\n\n"
    "@dataclass(frozen=True)\n"
    "class ReceiptRequest:\n"
    "    order_id: str\n\n"
    "@dataclass(frozen=True)\n"
    "class Parcel:\n"
    "    id: str\n"
    "    weight: float\n"
    "    carrier: str\n"
)
_HEAD = (
    "from typing import TYPE_CHECKING\n\n"
    "from loguru import logger\n"
    "from shipping_sdk import types\n\n"
    "if TYPE_CHECKING:\n"
    "    import courier\n\n"
    "from app.models import Parcel, ReceiptRequest, RefundRequest\n"
    "from app.ledger import LedgerService, record_dispatch\n\n"
)


def test_documented_examples() -> None:
    verify_native_rule(NoCorrelatedConditionalArguments, analyze)


def _lines(root: Path, body: str, *, name: str = "app/planner.py", ledger: str = "", caller: str = "") -> list[int]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (root / "app").mkdir(exist_ok=True)
    (root / "app/__init__.py").write_text("", encoding="utf-8")
    (root / "app/models.py").write_text(_MODELS, encoding="utf-8")
    (root / "app/ledger.py").write_text(ledger, encoding="utf-8")
    (root / "app/caller.py").write_text(caller, encoding="utf-8")
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEAD + body, encoding="utf-8")
    return [item.line for item in analyze([NoCorrelatedConditionalArguments.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        (
            "class Executor:\n"
            "    async def run(self, request: RefundRequest | ReceiptRequest) -> None:\n"
            "        async with self.open(\n"
            "            order_id=request.order_id,\n"
            "            reason=request.reason if isinstance(request, RefundRequest) else None,\n"
            "            notify_customer=request.notify_customer if isinstance(request, RefundRequest) else True,\n"
            "        ):\n"
            "            pass\n"
        ),
        (
            "async def save(ledger: LedgerService, parcel: Parcel | None) -> None:\n"
            "    await ledger.save(\n"
            "        parcel_id=None if parcel is None else parcel.id,\n"
            "        carrier=None if parcel is None else parcel.carrier,\n"
            "    )\n"
        ),
        (
            "def dispatch(parcel: Parcel, by_carrier: bool) -> None:\n"
            "    record_dispatch(\n"
            "        carrier=parcel.carrier if by_carrier else None,\n"
            "        depot=None if not by_carrier else 'central',\n"
            "        label=parcel.id if not by_carrier else '',\n"
            "    )\n"
        ),
        (
            "import enum\n\n"
            "class Route(enum.StrEnum):\n"
            "    COURIER = 'courier'\n"
            "    PICKUP = 'pickup'\n\n"
            "def dispatch(parcel: Parcel | None) -> None:\n"
            "    record_dispatch(\n"
            "        route=Route.COURIER if parcel else Route.PICKUP,\n"
            "        carrier=parcel.carrier if parcel else None,\n"
            "    )\n"
        ),
        (
            "def dispatch(parcel: Parcel, lost: bool) -> None:\n"
            "    record_dispatch(outcome='lost' if lost else 'delivered', claim_id=parcel.id if lost else None)\n"
        ),
        (
            "def refresh(current: RefundRequest | None) -> Parcel:\n"
            "    return Parcel(\n"
            "        id='new' if current is None else current.order_id,\n"
            "        weight=1.0,\n"
            "        carrier='post' if current is None else current.reason,\n"
            "    )\n"
        ),
    ],
)
def test_reports_arguments_switched_on_one_condition(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        (
            "def save(ledger: LedgerService, parcel: Parcel | None) -> None:\n"
            "    ledger.save(parcel_id=None if parcel is None else parcel.id, weight=parcel.weight if parcel else 0.0)\n"
        ),
        (
            "def save(ledger: LedgerService, parcel: Parcel | None, late: bool) -> None:\n"
            "    ledger.save(parcel_id=None if parcel is None else parcel.id, carrier=None if late else 'post')\n"
        ),
        (
            "def save(ledger: LedgerService, parcel: Parcel | None) -> None:\n"
            "    ledger.save(count=0 if parcel is None else 1, total=0 if parcel is None else parcel.weight)\n"
        ),
        (
            "def save(ledger: LedgerService, express: bool) -> None:\n"
            "    ledger.save(tier='gold' if express else 'basic', lane='fast' if express else 'slow')\n"
        ),
        (
            "import enum\n\n"
            "class Route(enum.StrEnum):\n"
            "    COURIER = 'courier'\n"
            "    PICKUP = 'pickup'\n\n"
            "def dispatch(parcel: Parcel | None, late: bool) -> None:\n"
            "    record_dispatch(\n"
            "        route=Route.COURIER if parcel else Route.PICKUP,\n"
            "        carrier=parcel.carrier if late else None,\n"
            "        fragile=parcel is not None if parcel else False,\n"
            "    )\n"
        ),
        (
            "import enum\n\n"
            "class ParcelStatus(enum.StrEnum):\n"
            "    SENT = 'sent'\n"
            "    LOST = 'lost'\n\n"
            "def dispatch(parcel: Parcel, lost: bool) -> None:\n"
            "    record_dispatch(status=ParcelStatus.LOST if lost else ParcelStatus.SENT, claim_id=parcel.id if lost else None)\n"
        ),
        (
            "def dispatch(parcel: Parcel, local: bool) -> None:\n"
            "    record_dispatch(\n"
            "        depot='central' if local else 'regional',\n"
            "        tracking_url='https://post.example/track' if local else f'https://courier.example/{parcel.id}',\n"
            "    )\n"
        ),
        (
            "def dispatch(parcel: Parcel, primary: Parcel, express: bool) -> None:\n"
            "    record_dispatch(\n"
            "        carrier=primary.carrier if express else parcel.carrier,\n"
            "        depot=parcel.id if express else None,\n"
            "    )\n"
        ),
        (
            "def configure(schema: object | None) -> object:\n"
            "    return types.Config(\n"
            "        schema=schema if schema is not None else None,\n"
            "        mime=None if schema is None else 'application/json',\n"
            "    )\n"
        ),
        (
            "def flags(ledger: LedgerService, parcel: Parcel | None) -> None:\n"
            "    ledger.save(fragile=parcel.id == 'f' if parcel else False, insured=parcel.weight > 1 if parcel else False)\n"
        ),
        (
            "async def upload(client: courier.AsyncClient, audio: bytes | None) -> None:\n"
            "    await client.post(\n"
            "        files={'file': audio} if audio is not None else None,\n"
            "        data={'model': 'x'} if audio is not None else None,\n"
            "    )\n"
        ),
        (
            "def note(parcel: Parcel | None) -> None:\n"
            "    logger.info('saved', parcel_id=parcel.id if parcel else None, carrier=parcel.carrier if parcel else None)\n"
        ),
        (
            "from app.logs import log\n\n"
            "def note(parcel: Parcel | None) -> None:\n"
            "    log('saved', parcel_id=parcel.id if parcel else None, carrier=parcel.carrier if parcel else None)\n"
        ),
        (
            "def note(parcel: Parcel | None) -> dict[str, object]:\n"
            "    return dict(parcel_id=parcel.id if parcel else None, carrier=parcel.carrier if parcel else None)\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass(frozen=True)\n"
            "class Row:\n"
            "    parcel_id: str | None\n"
            "    parcel_carrier: str | None\n\n"
            "def row(parcel: Parcel | None) -> Row:\n"
            "    return Row(parcel_id=parcel.id if parcel else None, parcel_carrier=parcel.carrier if parcel else None)\n"
        ),
        (
            "def save(ledger: LedgerService, parcel: Parcel | None) -> None:\n"
            "    ledger.save(  # sarj-noqa: SARJ778\n"
            "        parcel_id=None if parcel is None else parcel.id,\n"
            "        carrier=None if parcel is None else parcel.carrier,\n"
            "    )\n"
        ),
    ],
)
def test_ignores_independent_or_owned_arguments(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_ignores_default_or_copy_of_the_tested_record(tmp_path: Path) -> None:
    body = (
        "def refresh(current: Parcel | None) -> Parcel:\n"
        "    return Parcel(\n"
        "        id='new' if current is None else current.id,\n"
        "        weight=1.0,\n"
        "        carrier='post' if current is None else current.carrier,\n"
        "    )\n"
    )
    assert _lines(tmp_path, body) == []


_DISPATCH = (
    "from app.models import Parcel\n\n\n"
    "def record_dispatch(*, carrier: str | None = None, depot: str | None = None) -> None:\n    del carrier, depot\n"
)
_CORRELATED_CALL = (
    "def dispatch(parcel: Parcel | None) -> None:\n"
    "    record_dispatch(carrier=parcel.carrier if parcel else None, depot=parcel.id if parcel else None)\n"
)


@pytest.mark.parametrize(
    ("caller", "expected"),
    [
        ("from app.ledger import record_dispatch\n\nrecord_dispatch(carrier='post')\n", 0),
        ("from app import ledger\n\nledger.record_dispatch(depot='central')\n", 0),
        ("from app.ledger import record_dispatch\n\nrecord_dispatch(carrier='post', depot='central')\n", 1),
        ("from app.models import Parcel\n\nParcel(id='p', weight=1.0, carrier='post')\n", 1),
    ],
)
def test_ignores_a_callee_that_other_calls_give_some_of_the_keywords(
    tmp_path: Path, caller: str, expected: int
) -> None:
    assert len(_lines(tmp_path, _CORRELATED_CALL, ledger=_DISPATCH, caller=caller)) == expected


def test_ignores_tests(tmp_path: Path) -> None:
    body = (
        "def save(ledger: LedgerService, parcel: Parcel | None) -> None:\n"
        "    ledger.save(parcel_id=parcel.id if parcel else None, carrier=parcel.carrier if parcel else None)\n"
    )
    assert _lines(tmp_path, body, name="tests/test_planner.py") == []
