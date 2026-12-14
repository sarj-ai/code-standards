from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.nominal_return_erasure import NoErasedNominalReturn


_RECORDS = """\
from typing import NewType, override
from uuid import UUID

from pydantic import BaseModel

DockId = NewType("DockId", str)
BayId = NewType("BayId", int)
VisitId = NewType("VisitId", UUID)
CraneId = NewType("CraneId", str)


class Visit(BaseModel):
    id: VisitId
    dock_id: DockId
    crane_id: CraneId | None = None
    label: str


class Settings(BaseModel):
    north_dock_id: DockId
    south_dock_id: DockId
"""


def _check(body: str, path: str = "app/docks.py") -> list[str]:
    return [item.message for item in NoErasedNominalReturn().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoErasedNominalReturn, analyze) == 3


@pytest.mark.parametrize(
    ("body", "count"),
    [
        pytest.param("def dock(visit: Visit) -> str:\n    return visit.dock_id\n", 1, id="field-str"),
        pytest.param("def visit_key(visit: Visit) -> UUID:\n    return visit.id\n", 1, id="uuid-carrier"),
        pytest.param("def bay(raw: int) -> int:\n    return BayId(raw)\n", 1, id="wrapped-then-erased"),
        pytest.param(
            "def dock(settings: Settings, north: bool) -> str:\n"
            "    if north:\n"
            "        return settings.north_dock_id\n"
            "    return settings.south_dock_id\n",
            2,
            id="every-branch-same-id",
        ),
        pytest.param(
            "def crane(visit: Visit) -> str | None:\n    return visit.crane_id\n", 1, id="optional-into-optional"
        ),
        pytest.param(
            "def crane(visit: Visit) -> str | None:\n"
            "    if visit.crane_id is not None:\n"
            "        return visit.crane_id\n"
            "    return None\n",
            1,
            id="bare-none-return",
        ),
        pytest.param(
            "class Berth(BaseModel):\n"
            "    visit: Visit\n\n"
            "    @property\n"
            "    def dock(self) -> str:\n"
            "        return self.visit.dock_id\n",
            1,
            id="property",
        ),
        pytest.param(
            "async def dock(dock_id: DockId) -> str:\n    current = dock_id\n    return current\n",
            1,
            id="local-of-param",
        ),
    ],
)
def test_reports_nominal_id_returned_as_carrier(body: str, count: int) -> None:
    messages = _check(body)
    assert len(messages) == count
    assert all("annotate the return" in message for message in messages)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def dock(visit: Visit) -> DockId:\n    return visit.dock_id\n", id="already-nominal"),
        pytest.param("def dock(visit: Visit) -> str:\n    return str(visit.dock_id)\n", id="explicit-conversion"),
        pytest.param(
            "def dock(visit: Visit, north: bool) -> str:\n"
            "    if north:\n"
            "        return visit.dock_id\n"
            "    return visit.label\n",
            id="raw-branch",
        ),
        pytest.param(
            "def dock(visit: Visit, north: bool) -> str:\n"
            "    if north:\n"
            "        return visit.dock_id\n"
            "    return visit.crane_id or ''\n",
            id="unresolved-branch",
        ),
        pytest.param(
            "def dock(visit: Visit, north: bool) -> str | None:\n"
            "    if north:\n"
            "        return visit.dock_id\n"
            "    return visit.crane_id\n",
            id="two-id-types",
        ),
        pytest.param("def crane(visit: Visit) -> str:\n    return visit.crane_id or visit.label\n", id="fallback"),
        pytest.param("def crane(visit: Visit) -> str:\n    return visit.crane_id\n", id="unguarded-optional"),
        pytest.param("def dock(visit: Visit) -> object:\n    return visit.dock_id\n", id="not-a-carrier"),
        pytest.param("def dock(visit: Visit) -> int:\n    return visit.dock_id\n", id="other-carrier"),
        pytest.param(
            "def docks(visits: list[Visit]):\n    for visit in visits:\n        yield visit.dock_id\n",
            id="generator-unannotated",
        ),
        pytest.param(
            "def docks(visit: Visit) -> str:\n    yield visit.dock_id\n    return visit.dock_id\n",
            id="generator",
        ),
        pytest.param(
            "class Base:\n    def dock(self) -> str: ...\n\n\n"
            "class Berth(Base, BaseModel):\n"
            "    visit: Visit\n\n"
            "    @override\n"
            "    def dock(self) -> str:\n"
            "        return self.visit.dock_id\n",
            id="override",
        ),
    ],
)
def test_ignores_typed_converted_or_mixed_returns(body: str) -> None:
    assert _check(body) == []


def test_ignores_test_modules() -> None:
    assert _check("def dock(visit: Visit) -> str:\n    return visit.dock_id\n", "tests/test_docks.py") == []


def test_finding_names_the_function_and_type_as_a_warning() -> None:
    [finding] = NoErasedNominalReturn().check(
        Path("app/docks.py"), _RECORDS + "def dock(visit: Visit) -> str:\n    return visit.dock_id\n"
    )
    assert finding.severity is Severity.WARNING
    assert "`dock` returns `DockId`" in finding.message


@pytest.fixture
def declaration_project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").touch()
    declaration = 'from typing import NewType\n\nDockId = NewType("DockId", str)\n'
    for module in ("north", "south"):
        (app / f"{module}.py").write_text(declaration, encoding="utf-8")
    (app / "provider.py").write_text(
        "from app.north import DockId as North\n\nclass Record:\n    dock: North\n", encoding="utf-8"
    )
    return app / "access.py"


@pytest.mark.parametrize(
    ("parameters", "first", "second", "expected"),
    [
        pytest.param("first: North, second: South", "first", "second", [], id="different-annotations"),
        pytest.param("raw: str", "North(raw)", "South(raw)", [], id="different-constructors"),
        pytest.param("first: North, raw: str", "first", "North(raw)", [7, 8], id="same-origin"),
        pytest.param("record: Record, raw: str", "record.dock", "North(raw)", [7, 8], id="same-origin-field"),
    ],
)
def test_return_declaration_identity(
    declaration_project: Path, parameters: str, first: str, second: str, expected: list[int]
) -> None:
    target = declaration_project
    target.write_text(
        "from app.north import DockId as North\n"
        "from app.provider import Record\n"
        "from app.south import DockId as South\n\n"
        f"def carrier({parameters}, flag: bool) -> str:\n"
        f"    if flag:\n        return {first}\n"
        f"    return {second}\n",
        encoding="utf-8",
    )

    findings = analyze([NoErasedNominalReturn.id], [target])

    assert sorted(item.line for item in findings) == expected
    assert all(item.severity is Severity.WARNING for item in findings)


@pytest.mark.parametrize(
    ("annotation", "alternative", "expected"),
    [
        pytest.param("North", "second", [5], id="same-declaration"),
        pytest.param("North", "first if flag else " * 1100 + "second", [5], id="deep-same-declaration"),
        pytest.param("South", "first if flag else " * 1100 + "second", [], id="deep-different-declaration"),
        pytest.param("South", "second", [], id="different-declarations"),
        pytest.param("str", "second", [], id="raw"),
        pytest.param("North", "str(second)", [], id="conversion"),
        pytest.param("North | None", "second", [], id="uncertain-optional"),
    ],
)
def test_conditional_return(declaration_project: Path, annotation: str, alternative: str, expected: list[int]) -> None:
    target = declaration_project
    target.write_text(
        "from app.north import DockId as North\n"
        "from app.south import DockId as South\n\n"
        f"def carrier(first: North, second: {annotation}, flag: bool) -> str | None:\n"
        f"    return first if flag else {alternative}\n",
        encoding="utf-8",
    )

    findings = analyze([NoErasedNominalReturn.id], [target])

    assert [item.line for item in findings] == expected
    assert all(item.col == 12 and item.severity is Severity.WARNING for item in findings)
