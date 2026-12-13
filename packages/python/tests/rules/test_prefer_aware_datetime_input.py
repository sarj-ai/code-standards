from pathlib import Path

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_aware_datetime_input import PreferAwareDatetimeInput


def _analyze(tmp_path: Path, files: dict[str, str]) -> list[str]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    diagnostics = analyze([PreferAwareDatetimeInput.id], paths)
    assert all(diagnostic.severity is Severity.WARNING for diagnostic in diagnostics)
    return sorted(f"{diagnostic.path.name}:{diagnostic.line}" for diagnostic in diagnostics)


def test_documented_examples() -> None:
    verify_native_rule(PreferAwareDatetimeInput, analyze)


def test_reports_validated_alias_inherited_field_and_imported_model(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/requests.py": (
            "import datetime as dt\n"
            "from pydantic import BaseModel\n\n\n"
            "class SaveDraftRequest(BaseModel):\n"
            "    text: str\n"
            "    expected_updated_at: dt.datetime\n"
        ),
        "app/routes.py": (
            "from datetime import datetime\n"
            "from typing import Annotated\n\n"
            "from fastapi import APIRouter, Body\n"
            "from pydantic import AfterValidator, BaseModel\n\n"
            "from app.requests import SaveDraftRequest\n\n"
            "router = APIRouter()\n\n\n"
            "def _future(value: datetime | None) -> datetime | None:\n"
            "    return value\n\n\n"
            "StartAt = Annotated[datetime | None, AfterValidator(_future)]\n\n\n"
            "class _Paged(BaseModel):\n"
            "    cursor: datetime | None = None\n\n\n"
            "class ListShipmentsRequest(_Paged):\n"
            "    start_at: StartAt = None\n\n\n"
            '@router.post("/shipments/list")\n'
            "async def list_shipments(body: ListShipmentsRequest) -> None: ...\n\n\n"
            '@router.put(path="/drafts")\n'
            "async def save_draft(body: Annotated[SaveDraftRequest, Body()]) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:20", "routes.py:24", "routes.py:32"]


def test_silent_on_responses_helpers_injections_and_explicit_kinds(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/routes.py": (
            "from datetime import date, datetime\n"
            "from typing import Annotated\n\n"
            "from fastapi import APIRouter, Depends, Query\n"
            "from pydantic import AwareDatetime, BaseModel, NaiveDatetime\n\n"
            "router = APIRouter()\n\n\n"
            "def request_time() -> datetime:\n"
            "    return datetime.now()\n\n\n"
            "class ShipmentView(BaseModel):\n"
            "    created_at: datetime\n\n\n"
            "class LocalSlotRequest(BaseModel):\n"
            "    local_start: NaiveDatetime\n"
            "    time_zone: str\n\n\n"
            '@router.get("/shipments")\n'
            "async def list_shipments(\n"
            "    created_from: Annotated[AwareDatetime | None, Query()] = None,\n"
            "    day: date | None = None,\n"
            "    now: Annotated[datetime, Depends(request_time)] = None,\n"
            "    later: datetime = Depends(request_time),\n"
            ") -> list[ShipmentView]: ...\n\n\n"
            '@router.post("/slots")\n'
            "async def book_slot(body: LocalSlotRequest) -> ShipmentView: ...\n\n\n"
            "def window(start: datetime, end: datetime) -> None: ...\n\n\n"
            "cache: dict[str, str] = {}\n\n\n"
            "@cache.get\n"
            "def lookup(at: datetime) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == []
