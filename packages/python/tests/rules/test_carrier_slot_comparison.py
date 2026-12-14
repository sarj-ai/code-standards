from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.carrier_slot_comparison import NoCarrierSlotComparedToNominal


_RECORDS = """\
from typing import NewType, Protocol, override
from uuid import UUID

from pydantic import BaseModel

DockId = NewType("DockId", str)
BayId = NewType("BayId", int)
VisitId = NewType("VisitId", UUID)


class Visit(BaseModel):
    id: VisitId
    dock_id: DockId
    bay_id: BayId | None = None
    label: str


class Reservation(BaseModel):
    dock_pin: str
    bay_pin: int | None = None
    visit_key: UUID
    note: str = ""
"""


def _check(body: str, path: str = "app/docks.py") -> list[str]:
    return [item.message for item in NoCarrierSlotComparedToNominal().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoCarrierSlotComparedToNominal, analyze) == 3


@pytest.mark.parametrize(
    ("body", "count"),
    [
        pytest.param("def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id == dock\n", 1, id="param"),
        pytest.param(
            "def other(visit: Visit, dock: str | None) -> bool:\n    return dock != visit.dock_id\n",
            1,
            id="optional-param-left",
        ),
        pytest.param(
            "def held(visit: Visit, reservation: Reservation) -> bool:\n"
            "    return visit.dock_id == reservation.dock_pin\n",
            1,
            id="raw-field",
        ),
        pytest.param(
            "def held(visit: Visit, reservation: Reservation) -> bool:\n"
            "    return visit.bay_id == reservation.bay_pin and visit.id == reservation.visit_key\n",
            2,
            id="int-and-uuid-fields",
        ),
        pytest.param(
            "class Gate(BaseModel):\n"
            "    visit: Visit\n\n"
            "    def admits(self, dock: str) -> bool:\n"
            "        current = self.visit.dock_id\n"
            "        return dock == current\n",
            1,
            id="method-param-vs-local",
        ),
    ],
)
def test_reports_carrier_slot_compared_with_nominal_id(body: str, count: int) -> None:
    messages = _check(body)
    assert len(messages) == count
    assert all("declares the bare carrier" in message for message in messages)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def same(visit: Visit, dock: DockId) -> bool:\n    return visit.dock_id == dock\n", id="typed"),
        pytest.param("def named(visit: Visit, label: str) -> bool:\n    return visit.label == label\n", id="raw-pair"),
        pytest.param(
            "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id == dock.strip()\n",
            id="converted",
        ),
        pytest.param(
            "def same(visit: Visit, dock: str) -> bool:\n    dock = dock.strip()\n    return visit.dock_id == dock\n",
            id="reassigned",
        ),
        pytest.param(
            "def same(visit: Visit, dock: str) -> bool:\n    return str(visit.dock_id) == dock\n",
            id="stringified",
        ),
        pytest.param("def same(visit: Visit, bay: str) -> bool:\n    return visit.bay_id == bay\n", id="other-carrier"),
        pytest.param(
            "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id in {dock}\n", id="membership"
        ),
        pytest.param(
            "def same(visit: Visit, reservation: Reservation) -> bool:\n"
            "    return visit.dock_id == reservation.note.strip()\n",
            id="field-call",
        ),
        pytest.param(
            "class Base:\n    def same(self, visit: Visit, dock: str) -> bool:\n        raise NotImplementedError\n\n\n"
            "class Exact(Base):\n"
            "    @override\n"
            "    def same(self, visit: Visit, dock: str) -> bool:\n"
            "        return visit.dock_id == dock\n",
            id="override",
        ),
        pytest.param(
            "class Docked(Protocol):\n    @property\n    def dock_id(self) -> DockId: ...\n\n\n"
            "def same(docked: Docked, dock: object) -> bool:\n    return docked.dock_id == dock\n",
            id="not-a-carrier",
        ),
    ],
)
def test_ignores_typed_converted_or_raw_comparisons(body: str) -> None:
    assert _check(body) == []


def test_ignores_test_modules() -> None:
    body = "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id == dock\n"
    assert _check(body, "tests/test_docks.py") == []


def test_finding_names_the_slot_and_type_as_a_warning() -> None:
    [finding] = NoCarrierSlotComparedToNominal().check(
        Path("app/docks.py"),
        _RECORDS + "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id == dock\n",
    )
    assert finding.severity is Severity.WARNING
    assert finding.message == "`dock` is compared with a `DockId` but declares the bare carrier; annotate it `DockId`."
