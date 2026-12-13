from pathlib import Path

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.route_nominal_parameter import PreferNominalRouteParameter


_IDS = (
    "from typing import NewType\n"
    "from uuid import UUID\n\n"
    'ShipmentId = NewType("ShipmentId", str)\n'
    'DepotId = NewType("DepotId", UUID)\n'
)
_VALIDATION = (
    "from typing import Annotated\n"
    "import uuid\n\n"
    "from pydantic import AfterValidator\n\n"
    "from app.ids import ShipmentId\n\n\n"
    "def _canonical(value: str) -> str:\n"
    "    return str(uuid.UUID(value))\n\n\n"
    "ValidatedUuidStr = Annotated[str, AfterValidator(_canonical)]\n"
    "ValidatedShipmentId = Annotated[ShipmentId, AfterValidator(_canonical)]\n"
)


def _analyze(tmp_path: Path, routes: str) -> list[str]:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    files = {"app/__init__.py": "", "app/ids.py": _IDS, "app/validation.py": _VALIDATION, "app/routes.py": routes}
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    diagnostics = analyze([PreferNominalRouteParameter.id], paths)
    assert all(diagnostic.severity is Severity.WARNING for diagnostic in diagnostics)
    return sorted(f"{diagnostic.path.name}:{diagnostic.line}" for diagnostic in diagnostics)


def test_documented_examples() -> None:
    verify_native_rule(PreferNominalRouteParameter, analyze)


def test_reports_imported_validated_alias_and_uuid_query(tmp_path: Path) -> None:
    routes = (
        "from typing import Annotated\n"
        "from uuid import UUID\n\n"
        "from fastapi import APIRouter, Path, Query\n\n"
        "from app.ids import DepotId, ShipmentId\n"
        "from app.validation import ValidatedUuidStr\n\n"
        "router = APIRouter()\n"
        'ShipmentIdPath = Annotated[ValidatedUuidStr, Path(description="Shipment id.")]\n\n\n'
        "def load(shipment_id: ShipmentId, depot_id: DepotId | None = None) -> None: ...\n\n\n"
        '@router.get("/shipments/{shipment_id}")\n'
        "async def show(shipment_id: ValidatedUuidStr) -> None:\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.delete(path="/shipments/{shipment_id}")\n'
        "async def remove(shipment_id: ShipmentIdPath, depot: Annotated[UUID, Query()]) -> None:\n"
        "    load(ShipmentId(shipment_id), DepotId(depot))\n"
    )
    assert _analyze(tmp_path, routes) == ["routes.py:17", "routes.py:22", "routes.py:22"]


def test_silent_on_nominal_optional_injected_reassigned_and_mismatched(tmp_path: Path) -> None:
    routes = (
        "from typing import Annotated\n\n"
        "from fastapi import APIRouter, Depends\n\n"
        "from app.ids import DepotId, ShipmentId\n"
        "from app.validation import ValidatedShipmentId\n\n"
        "router = APIRouter()\n\n\n"
        "def current_shipment() -> str:\n"
        '    return "s"\n\n\n'
        "def load(shipment_id: ShipmentId) -> None: ...\n\n\n"
        '@router.get("/a/{shipment_id}")\n'
        "async def nominal(shipment_id: ValidatedShipmentId) -> None:\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/b")\n'
        "async def optional(shipment_id: str | None = None) -> None:\n"
        "    if shipment_id is not None:\n"
        "        load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/c")\n'
        "async def injected(shipment_id: Annotated[str, Depends(current_shipment)]) -> None:\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/d/{shipment_id}")\n'
        "async def reassigned(shipment_id: str) -> None:\n"
        "    shipment_id = shipment_id.strip()\n"
        "    load(ShipmentId(shipment_id))\n\n\n"
        '@router.get("/e/{depot_id}")\n'
        "async def mismatched(depot_id: str) -> None:\n"
        "    print(DepotId(depot_id))\n\n\n"
        '@router.get("/f/{shipment_id}")\n'
        "async def shadowed(shipment_id: str) -> None:\n"
        "    load(ShipmentId(shipment_id))\n"
        "    print([shipment_id for shipment_id in ()])\n\n\n"
        '@router.get("/g/{shipment_id}")\n'
        "async def unused(shipment_id: str) -> None: ...\n"
    )
    assert _analyze(tmp_path, routes) == []
