from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_erased_nominal_argument import NoErasedNominalArgument


_RECORDS = """\
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

DockId = NewType("DockId", str)
BayId = NewType("BayId", int)
VisitId = NewType("VisitId", UUID)
CraneId = NewType("CraneId", str)


class Adoption(BaseModel):
    dock_id: DockId | None = None
    bay_id: BayId | None = None
    crane_id: CraneId
    label: str


class Visit(BaseModel):
    id: VisitId
    dock_id: DockId


class DockConfig(BaseModel):
    dock_id: str | None = None
    note: str = ""


def reserve(dock_id: str) -> None: ...


def open_bay(bay_id: int) -> None: ...


def track(visit_id: UUID) -> None: ...


def report(resource_id: str) -> None: ...
"""


def _check(body: str, path: str = "app/docks.py") -> list[str]:
    return [item.message for item in NoErasedNominalArgument().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoErasedNominalArgument, analyze) == 2


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n", id="module-function-str"),
        pytest.param("def run(visit: Visit) -> None:\n    track(visit.id)\n", id="uuid-carrier"),
        pytest.param(
            "def run(adoption: Adoption) -> None:\n    if adoption.bay_id is not None:\n        open_bay(adoption.bay_id)\n",
            id="guarded-optional-int",
        ),
        pytest.param(
            "def run(adoption: Adoption) -> DockConfig:\n    return DockConfig(dock_id=adoption.dock_id)\n",
            id="optional-into-optional-field",
        ),
        pytest.param(
            "class Yard:\n"
            "    def run(self, adoption: Adoption) -> None:\n"
            "        if adoption.dock_id is not None:\n"
            "            self._require(adoption.dock_id, known=set())\n\n"
            "    @staticmethod\n"
            "    def _require(dock_id: str, *, known: set[str]) -> None: ...\n",
            id="own-static-method",
        ),
        pytest.param(
            "class Yard:\n"
            "    async def run(self, visit: Visit) -> None:\n"
            "        await self._require(visit.dock_id)\n\n"
            "    async def _require(self, dock_id: str) -> None: ...\n",
            id="own-instance-method",
        ),
        pytest.param(
            "def run(dock_id: DockId) -> None:\n    current = dock_id\n    reserve(current)\n", id="local-of-param"
        ),
    ],
)
def test_reports_nominal_id_passed_to_bare_slot(body: str) -> None:
    [message] = _check(body)
    assert "annotate it" in message


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(visit: Visit) -> None:\n    reserve(str(visit.dock_id))\n", id="stringified-left-to-775"),
        pytest.param(
            "def run(visit: Visit) -> DockConfig:\n    return DockConfig(note=visit.dock_id)\n", id="not-an-id-slot"
        ),
        pytest.param("def run(adoption: Adoption) -> None:\n    reserve(adoption.label)\n", id="raw-source"),
        pytest.param(
            "def run(visit: Visit, adoption: Adoption) -> None:\n"
            "    report(visit.dock_id)\n"
            "    report(adoption.crane_id)\n",
            id="slot-receives-two-id-types",
        ),
        pytest.param(
            "def run(visit: Visit, adoption: Adoption) -> None:\n"
            "    reserve(visit.dock_id)\n"
            "    reserve(adoption.label)\n",
            id="slot-also-receives-raw-text",
        ),
        pytest.param("def run(adoption: Adoption) -> None:\n    reserve(adoption.dock_id)\n", id="unguarded-optional"),
        pytest.param("def run(visit: Visit) -> None:\n    reserve(visit.id)\n", id="other-carrier"),
        pytest.param(
            "def keep(dock_id: DockId) -> None: ...\n\n\ndef run(visit: Visit) -> None:\n    keep(visit.dock_id)\n",
            id="already-nominal-slot",
        ),
        pytest.param(
            "class Yard:\n"
            "    def run(self, visit: Visit) -> None:\n"
            "        self._require(visit.dock_id)\n\n"
            "    @property\n"
            "    def _require(self) -> object: ...\n",
            id="decorated-method",
        ),
    ],
)
def test_ignores_typed_converted_or_shared_slots(body: str) -> None:
    assert _check(body) == []


def test_ignores_test_modules() -> None:
    assert _check("def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n", "tests/test_docks.py") == []


def test_finding_names_the_slot_and_type_as_a_warning() -> None:
    [finding] = NoErasedNominalArgument().check(
        Path("app/docks.py"), _RECORDS + "def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n"
    )
    assert finding.severity is Severity.WARNING
    assert "`reserve` parameter `dock_id` is `str`" in finding.message
    assert "`DockId`" in finding.message
