from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.carrier_slot_comparison import NoCarrierSlotComparedToNominal


_RECORDS = """\
import re
from collections.abc import Collection, Mapping, Sequence
from typing import Annotated, NewType, Protocol, TypeGuard, TypeIs, cast, override
from uuid import UUID

from pydantic import BaseModel

NORTH = re.compile("north")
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


def test_reports_carrier_slot_compared_with_nominal_id(subtests: pytest.Subtests) -> None:
    for case, body, count in [
        ("param", "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id == dock\n", 1),
        (
            "optional-param-left",
            "def other(visit: Visit, dock: str | None) -> bool:\n    return dock != visit.dock_id\n",
            1,
        ),
        (
            "raw-field",
            (
                "def held(visit: Visit, reservation: Reservation) -> bool:\n"
                "    return visit.dock_id == reservation.dock_pin\n"
            ),
            1,
        ),
        (
            "int-and-uuid-fields",
            (
                "def held(visit: Visit, reservation: Reservation) -> bool:\n"
                "    return visit.bay_id == reservation.bay_pin and visit.id == reservation.visit_key\n"
            ),
            2,
        ),
        (
            "method-param-vs-local",
            (
                "class Gate(BaseModel):\n"
                "    visit: Visit\n\n"
                "    def admits(self, dock: str) -> bool:\n"
                "        current = self.visit.dock_id\n"
                "        return dock == current\n"
            ),
            1,
        ),
        (
            "param-inside-comprehension",
            (
                "def held(visits: list[Visit], dock: str) -> list[Visit]:\n"
                "    return [visit for visit in visits if visit.dock_id == dock]\n"
            ),
            1,
        ),
        (
            "param-inside-generator-over-sequence",
            (
                "def first(visits: Sequence[Visit], dock: str) -> Visit | None:\n"
                "    return next((visit for visit in visits if visit.dock_id == dock), None)\n"
            ),
            1,
        ),
        (
            "tuple-loop",
            (
                "def last(visits: tuple[Visit, ...], dock: str) -> None:\n"
                "    for visit in visits:\n"
                "        if visit.dock_id == dock:\n"
                "            print(visit)\n"
            ),
            1,
        ),
        ("param-in-ids", "def known(docks: set[DockId], dock: str) -> bool:\n    return dock in docks\n", 1),
        (
            "param-not-in-optional-ids",
            (
                "def known(docks: Collection[DockId] | None, dock: str) -> bool:\n"
                "    return docks is not None and dock not in docks\n"
            ),
            1,
        ),
        (
            "param-in-mapping-keys",
            "def known(names: Mapping[DockId, str], dock: str) -> bool:\n    return dock in names\n",
            1,
        ),
        (
            "annotated-rows",
            (
                "def last(visits: Annotated[list[Visit], 'open'], dock: str) -> None:\n"
                "    for visit in visits:\n"
                "        if visit.dock_id == dock:\n"
                "            print(visit)\n"
            ),
            1,
        ),
        (
            "param-in-annotated-ids",
            "def known(docks: Annotated[set[DockId], 'open'], dock: str) -> bool:\n    return dock in docks\n",
            1,
        ),
        (
            "own-field-inside-comprehension",
            (
                "class Gate(BaseModel):\n"
                "    pin: str\n\n"
                "    def held(self, visits: list[Visit]) -> list[Visit]:\n"
                "        return [visit for visit in visits if visit.dock_id == self.pin]\n"
            ),
            1,
        ),
        (
            "param-passed-to-plain-helper",
            (
                "def label(text: str) -> str:\n    return text.title()\n\n\n"
                "def held(visit: Visit, dock: str) -> str | None:\n"
                "    return label(dock) if visit.dock_id == dock else None\n"
            ),
            1,
        ),
        ("display-item", "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id in {dock}\n", 1),
        (
            "param-in-display-once",
            (
                "def same(visit: Visit, other: Visit, dock: str) -> bool:\n"
                "    return dock in (visit.dock_id, other.dock_id)\n"
            ),
            1,
        ),
        (
            "param-in-display-with-none",
            "def same(visit: Visit, dock: str | None) -> bool:\n    return dock in (visit.dock_id, None)\n",
            1,
        ),
    ]:
        with subtests.test(case):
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
            "def known(visits: list[Visit], label: str) -> bool:\n"
            "    return any(visit.dock_id == label for visit, label in zip(visits, 'ab'))\n",
            id="unpacked-comprehension-target",
        ),
        pytest.param("def named(visit: Visit, dock: str) -> bool:\n    return dock in visit.dock_id\n", id="substring"),
        pytest.param(
            "def same(visit: Visit, dock: str) -> list[str]:\n"
            "    return [dock for dock in ('north', 'south') if visit.dock_id == dock]\n",
            id="shadowed-by-comprehension",
        ),
        pytest.param(
            "def known(docks: Mapping[str, DockId], dock: str) -> bool:\n    return dock in docks\n",
            id="nominal-mapping-values",
        ),
        pytest.param(
            "def known(pair: tuple[DockId, str], dock: str) -> bool:\n    return dock in pair\n",
            id="mixed-tuple",
        ),
        pytest.param(
            "PierId = NewType('PierId', str)\n\n\n"
            "def known(dock: DockId, pier: PierId, place: str) -> bool:\n    return place in {dock, pier}\n",
            id="display-of-different-ids",
        ),
        pytest.param(
            "PierId = NewType('PierId', str)\n\n\n"
            "def anywhere(docks: list[DockId], piers: list[PierId], place: str) -> bool:\n"
            "    return any(dock == place for dock in docks) or any(pier == place for pier in piers)\n",
            id="slot-shared-by-different-ids",
        ),
        *(
            pytest.param(
                "def named(visit: Visit, place: str, names: list[str]) -> bool:\n"
                f"    return place in (visit.dock_id, {item})\n",
                id=f"display-with-{name}",
            )
            for name, item in (
                ("raw-field", "visit.label"),
                ("starred", "*names"),
                ("literal", "'north'"),
                ("conversion", "str(visit.bay_id)"),
                ("fstring", "f'{visit.label}'"),
            )
        ),
        pytest.param(
            "def parse(raw: str, first: DockId, last: DockId) -> DockId | None:\n"
            "    return DockId(raw.strip()) if raw in (first, last) else None\n",
            id="display-searched-before-wrapping",
        ),
        pytest.param(
            "def find(visits: list[Visit], said: str) -> Visit | None:\n"
            "    if NORTH.search(said):\n"
            "        return visits[0]\n"
            "    return next((visit for visit in visits if visit.dock_id == said), None)\n",
            id="free-text-matched-by-pattern",
        ),
        pytest.param(
            "def north(visits: list[Visit], text: str) -> Visit | None:\n"
            "    return visits[0] if NORTH.search(text) else None\n\n\n"
            "def find(visits: list[Visit], said: str) -> Visit | None:\n"
            "    return north(visits, said) or next((visit for visit in visits if visit.dock_id == said), None)\n",
            id="free-text-matched-by-helper",
        ),
        pytest.param(
            "def parse(raw: str, docks: frozenset[DockId]) -> DockId | None:\n"
            "    return DockId(raw) if raw in docks else None\n",
            id="looked-up-before-wrapping",
        ),
        pytest.param(
            "def held(visits: list[Visit], places: frozenset[str]) -> list[Visit]:\n"
            "    return [visit for visit in visits if visit.dock_id in places]\n",
            id="raw-collection-may-hold-other-ids",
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


def test_ignores_text_matched_by_a_pattern_however_it_is_passed(subtests: pytest.Subtests) -> None:
    find = "[visit for visit in visits if visit.dock_id == said]\n"
    helper = "def north(text: str) -> object:\n    return NORTH.search(text)\n\n\n"
    for case, body in [
        ("keyword", f"def find(visits: list[Visit], said: str):\n    return re.search('n', string=said) or {find}"),
        ("helper-keyword", f"{helper}def find(visits: list[Visit], said: str):\n    return north(text=said) or {find}"),
        (
            "own-method",
            (
                "class Finder:\n"
                "    def north(self, text: str) -> object:\n"
                "        return NORTH.search(text)\n\n"
                "    def find(self, visits: list[Visit], said: str):\n"
                f"        return self.north(said) or {find}"
            ),
        ),
    ]:
        with subtests.test(case):
            assert _check(body) == []


def test_ignores_text_matched_by_an_imported_function(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '1'\n", encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "text.py").write_text(
        "import re\n\n\ndef north(value: str) -> object:\n    return re.search('north', value)\n", encoding="utf-8"
    )
    docks = package / "docks.py"
    docks.write_text(
        f"from app.text import north\n{_RECORDS}\n\n"
        "def find(docks: set[DockId], said: str) -> bool:\n    return bool(north(said)) or said in docks\n\n\n"
        "def known(docks: set[DockId], dock: str) -> bool:\n    return dock in docks\n",
        encoding="utf-8",
    )
    findings = analyze(["no-carrier-slot-compared-to-nominal"], [docks], root=tmp_path)
    assert [finding.message.split("`")[1] for finding in findings] == ["dock"]


def test_ignores_membership_that_validates_raw_text(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("guard", "def known(raw: str, docks: set[DockId]) -> TypeGuard[DockId]:\n    return raw in docks\n"),
        ("quoted-guard", "def known(raw: str, docks: set[DockId]) -> 'TypeIs[DockId]':\n    return raw in docks\n"),
        (
            "guard-by-equality",
            (
                "def known(raw: str, docks: list[DockId]) -> TypeGuard[DockId]:\n"
                "    return any(dock == raw for dock in docks)\n"
            ),
        ),
        (
            "other-id-excluded-first",
            (
                "PierId = NewType('PierId', str)\n\n\n"
                "def parse(raw: str, docks: set[DockId], piers: set[PierId]) -> DockId | None:\n"
                "    if raw in piers:\n"
                "        raise ValueError(raw)\n"
                "    return DockId(raw) if raw in docks else None\n"
            ),
        ),
        ("cast", "def parse(raw: str, docks: set[DockId]):\n    return cast(DockId, raw) if raw in docks else None\n"),
        (
            "quoted-cast",
            "def parse(raw: str, docks: set[DockId]):\n    return cast('DockId', raw) if raw in docks else None\n",
        ),
    ]:
        with subtests.test(case):
            assert _check(body) == []


def test_reports_membership_beside_a_cast_to_another_type() -> None:
    assert _check(
        "def parse(raw: str, docks: set[DockId]):\n    return cast('object', raw) if raw in docks else None\n"
    )


def test_a_search_by_number_is_not_free_text() -> None:
    assert _check(
        "def held(visit: Visit, bay: int, bays: Reservation) -> bool:\n"
        "    return bays.search(bay) or visit.bay_id == bay\n"
    )


def test_ignores_test_modules() -> None:
    body = "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id == dock\n"
    assert _check(body, "tests/test_docks.py") == []


def test_finding_names_the_slot_and_type_as_an_error() -> None:
    [finding] = NoCarrierSlotComparedToNominal().check(
        Path("app/docks.py"),
        _RECORDS + "def same(visit: Visit, dock: str) -> bool:\n    return visit.dock_id == dock\n",
    )
    assert finding.severity is Severity.ERROR
    assert finding.message == "`dock` is compared with a `DockId` but declares the bare carrier; annotate it `DockId`."
