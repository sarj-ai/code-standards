from dataclasses import replace
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.prefer_aware_datetime_input import PreferAwareDatetimeInput


def _analyze(tmp_path: Path, files: dict[str, str]) -> list[str]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    diagnostics = analyze([PreferAwareDatetimeInput.id], paths)
    assert all(diagnostic.severity is Severity.ERROR for diagnostic in diagnostics)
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


def test_reports_route_module_that_never_names_datetime(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/requests.py": (
            "from datetime import datetime\n\n"
            "from pydantic import BaseModel\n\n"
            "type Since = datetime | None\n\n\n"
            "class ListCallsRequest(BaseModel):\n"
            "    date_from: datetime | None = None\n"
        ),
        "app/routes.py": (
            "from typing import Annotated\n\n"
            "from fastapi import APIRouter, Body, Query\n\n"
            "from app.requests import ListCallsRequest, Since\n\n"
            "router = APIRouter()\n\n\n"
            '@router.post("/calls/list")\n'
            "async def list_calls(args: Annotated[ListCallsRequest, Body()]) -> None: ...\n\n\n"
            '@router.get("/calls")\n'
            "async def calls(since: Annotated[Since, Query()] = None) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:11", "routes.py:15"]


def test_skips_fields_rewritten_before_parsing(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/webhooks.py": (
            "from datetime import datetime\n"
            "from zoneinfo import ZoneInfo\n\n"
            "import pydantic\n"
            "from pydantic import BaseModel, field_validator\n\n\n"
            "class VendorEvent(BaseModel):\n"
            "    created_at: datetime\n"
            "    sent_at: datetime\n"
            "    seen_at: datetime\n\n"
            '    @pydantic.field_validator("created_at", mode="before")\n'
            "    @classmethod\n"
            "    def attach_zone(cls, value: str) -> datetime:\n"
            '        return datetime.fromisoformat(value).replace(tzinfo=ZoneInfo("Asia/Riyadh"))\n\n'
            '    @field_validator("sent_at", mode="wrap")\n'
            "    @classmethod\n"
            "    def wrap(cls, value: object, handler: object) -> datetime: ...\n\n"
            '    @field_validator("seen_at")\n'
            "    @classmethod\n"
            "    def after(cls, value: datetime) -> datetime:\n"
            "        return value\n"
        ),
        "app/routes.py": (
            "from fastapi import APIRouter\n\n"
            "from app.webhooks import VendorEvent\n\n"
            "router = APIRouter()\n\n\n"
            '@router.post("/webhooks/vendor")\n'
            "async def vendor_webhook(event: VendorEvent) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:9"]
    diagnostics = analyze(
        [PreferAwareDatetimeInput.id], [tmp_path / "app" / "routes.py", tmp_path / "app" / "webhooks.py"]
    )
    assert [diagnostic.message.split(" accepts")[0] for diagnostic in diagnostics] == [
        "Request field `VendorEvent.seen_at`"
    ]


def test_skips_aliased_injected_datetimes_and_wildcard_before_validators(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/routes.py": (
            "from datetime import datetime\n"
            "from typing import Annotated, Optional\n\n"
            "from fastapi import APIRouter, Depends as Dep\n"
            "from pydantic import BaseModel, field_validator\n\n"
            "router = APIRouter()\n\n\n"
            "class WildcardEvent(BaseModel):\n"
            "    created_at: datetime\n"
            "    sent_at: datetime\n\n"
            '    @field_validator("*", mode="before")\n'
            "    @classmethod\n"
            "    def attach_zone(cls, value: object) -> object:\n"
            "        return value\n\n\n"
            '@router.post("/events")\n'
            "async def handle(\n"
            "    event: WildcardEvent,\n"
            '    quoted_now: "Annotated[datetime, Dep(get_now)]" = None,\n'
            "    opt_now: Optional[Annotated[datetime, Dep(get_now)]] = None,\n"
            "    union_now: Annotated[datetime, Dep(get_now)] | None = None,\n"
            "    default_now: datetime = Dep(get_now),\n"
            ") -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == []


def test_reports_nested_request_models_with_path_depth_bound_and_cycles(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/requests.py": (
            "from datetime import datetime\n"
            "from typing import Annotated\n\n"
            "from pydantic import BaseModel, BeforeValidator\n\n\n"
            "def _require_offset(value: object) -> object:\n"
            "    return value\n\n\n"
            "_OffsetTimestamp = Annotated[datetime, BeforeValidator(_require_offset)]\n\n\n"
            "class TicketCursor(BaseModel):\n"
            "    created_at: datetime\n\n\n"
            "class PageCursor(BaseModel):\n"
            "    created_at: _OffsetTimestamp\n\n\n"
            "class TicketListParams(BaseModel):\n"
            "    cursor: TicketCursor | None = None\n"
            "    page: PageCursor | None = None\n"
        ),
        "app/routes.py": (
            "from datetime import datetime\n"
            "from typing import Optional\n\n"
            "from fastapi import APIRouter\n"
            "from pydantic import AwareDatetime, BaseModel\n\n"
            "from app.requests import TicketListParams\n\n"
            "router = APIRouter()\n\n\n"
            "class Level4(BaseModel):\n"
            "    at: datetime\n\n\n"
            "class Level3(BaseModel):\n"
            "    at: datetime\n"
            "    deeper: Level4\n\n\n"
            "class Level2(BaseModel):\n"
            "    deeper: tuple[Level3, ...]\n\n\n"
            "class Level1(BaseModel):\n"
            "    inner: Level2\n\n\n"
            "class Thread(BaseModel):\n"
            "    parent: Optional[Thread] = None\n"
            "    seen_at: AwareDatetime\n\n\n"
            "class BatchRequest(BaseModel):\n"
            "    items: list[Level1]\n"
            "    thread: Thread\n\n\n"
            '@router.post("/batches")\n'
            "async def create_batch(body: BatchRequest) -> None: ...\n\n\n"
            '@router.post("/tickets/list")\n'
            "async def list_tickets(body: TicketListParams) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:17", "routes.py:44"]
    diagnostics = analyze(
        [PreferAwareDatetimeInput.id], [tmp_path / "app" / "routes.py", tmp_path / "app" / "requests.py"]
    )
    assert [diagnostic.message.split(" accepts")[0] for diagnostic in diagnostics] == [
        "Request field `BatchRequest.items.inner.deeper.at`",
        "Request field `TicketListParams.cursor.created_at`",
    ]


def test_reports_datetimes_and_models_inside_collections_and_aliases(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/routes.py": (
            "from collections.abc import Mapping\n"
            "from datetime import datetime\n"
            "from typing import Annotated\n\n"
            "from fastapi import APIRouter, Query\n"
            "from pydantic import AwareDatetime, BaseModel, BeforeValidator\n\n"
            "router = APIRouter()\n\n\n"
            "class Slot(BaseModel):\n"
            "    starts_at: datetime\n\n\n"
            "class Visit(BaseModel):\n"
            "    seen_at: datetime\n\n\n"
            "class Parsed(BaseModel):\n"
            "    at: datetime\n\n\n"
            "type Slots = list[Slot]\n\n\n"
            "class Calendar(BaseModel):\n"
            "    holidays: list[datetime]\n"
            "    reminders: dict[str, datetime | None]\n"
            "    slots: Slots\n"
            "    aware: Mapping[str, list[AwareDatetime]]\n"
            "    parsed: list[Annotated[Parsed, BeforeValidator(dict)]]\n"
            "    either: Annotated[datetime, BeforeValidator(str)] | datetime\n\n\n"
            '@router.put("/calendar")\n'
            "async def put_calendar(body: dict[str, Calendar]) -> None: ...\n\n\n"
            '@router.post("/visits")\n'
            "async def add_visits(body: list[Visit]) -> None: ...\n\n\n"
            '@router.get("/slots")\n'
            "async def slots(at: Annotated[list[datetime], Query()]) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == [
        "routes.py:12",
        "routes.py:16",
        "routes.py:20",
        "routes.py:27",
        "routes.py:28",
        "routes.py:32",
        "routes.py:44",
    ]


def test_skips_after_validators_that_attach_a_zone(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/clock.py": (
            "from datetime import UTC, datetime\n\n\n"
            "def anchored(value: datetime) -> datetime:\n"
            "    return value if value.tzinfo else value.replace(tzinfo=UTC)\n\n\n"
            "def stripped(value: datetime) -> datetime:\n"
            "    return value.replace(tzinfo=None)\n"
        ),
        "app/routes.py": (
            "from datetime import UTC, datetime\n"
            "from typing import Annotated\n\n"
            "from fastapi import APIRouter\n"
            "from pydantic import AfterValidator, BaseModel, field_validator\n\n"
            "from app.clock import anchored, stripped\n\n"
            "router = APIRouter()\n\n\n"
            "def local(value: datetime) -> datetime:\n"
            "    return value.replace(tzinfo=UTC)\n\n\n"
            "class Period(BaseModel):\n"
            "    start: Annotated[datetime, AfterValidator(anchored)]\n"
            "    end: Annotated[datetime, AfterValidator(local)]\n"
            "    seen_at: datetime\n"
            "    naive: Annotated[datetime, AfterValidator(stripped)]\n"
            "    unknown: Annotated[datetime, AfterValidator(lambda value: value)]\n\n"
            '    @field_validator("seen_at")\n'
            "    @classmethod\n"
            "    def attach(cls, value: datetime) -> datetime:\n"
            "        return value.replace(tzinfo=UTC)\n\n\n"
            '@router.post("/periods")\n'
            "async def periods(body: Period) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:20", "routes.py:21"]


def test_skips_openapi_webhooks_and_names_each_union_field_once(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/events.py": (
            "from datetime import datetime\n\n"
            "from pydantic import BaseModel\n\n\n"
            "class Failed(BaseModel):\n"
            "    retry_at: datetime\n\n\n"
            "class Delayed(BaseModel):\n"
            "    retry_at: datetime\n\n\n"
            "class Event(BaseModel):\n"
            "    payload: Failed | Delayed\n"
        ),
        "app/routes.py": (
            "from fastapi import APIRouter\n\n"
            "from app.events import Event\n\n"
            "router = APIRouter()\n\n\n"
            '@router.post("callEnded")\n'
            "def call_ended(event: Event) -> None: ...\n\n\n"
            '@router.post("")\n'
            "async def receive(event: Event) -> None: ...\n\n\n"
            '@router.post(":batch")\n'
            "async def batch(event: Event) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:13", "routes.py:17"]
    diagnostics = analyze(
        [PreferAwareDatetimeInput.id], [tmp_path / "app" / "routes.py", tmp_path / "app" / "events.py"]
    )
    assert diagnostics[0].message.startswith("Request field `Event.payload.retry_at` accepts")


def test_skips_dependencies_declared_through_aliases_and_ends_on_recursive_ones(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/deps.py": (
            "from datetime import datetime\n"
            "from typing import Annotated\n\n"
            "from fastapi import Depends\n"
            "from pydantic import BaseModel\n\n\n"
            "class User(BaseModel):\n"
            "    created_at: datetime\n\n\n"
            "CurrentUser = Annotated[User, Depends(object)]\n"
            "type Users = Annotated[list[User], Depends(object)]\n"
            "Now = Annotated[datetime, Depends(object)]\n"
        ),
        "app/routes.py": (
            "from datetime import datetime\n"
            "from typing import Annotated\n\n"
            "from fastapi import APIRouter, Security\n\n"
            "from app.deps import CurrentUser, Now, User, Users\n\n"
            "router = APIRouter()\n"
            "Admin = Annotated[User, Security(object)]\n"
            "type Tree = list[Tree] | dict[str, Tree] | tuple[Tree, Tree] | set[Tree] | str\n"
            'type Quoted = "list[Quoted] | datetime"\n\n\n'
            '@router.get("/me")\n'
            "async def me(user: CurrentUser, users: Users, now: Now, admin: Admin) -> None: ...\n\n\n"
            '@router.post("/tree")\n'
            "async def tree(body: Tree, quoted: Quoted) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:19"]


def test_reports_endpoints_registered_with_add_api_route(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/routes.py": (
            "from datetime import datetime\n\n"
            "from fastapi import APIRouter\n\n\n"
            "class Calls:\n"
            "    def __init__(self) -> None:\n"
            "        self.router = APIRouter()\n"
            '        self.router.add_api_route("/calls", self.list_calls, methods=["GET"])\n'
            '        self.router.add_api_route("/old", endpoint=old_calls)\n\n'
            "    async def list_calls(self, since: datetime) -> None: ...\n\n"
            "    async def window(self, since: datetime) -> None: ...\n\n\n"
            "async def old_calls(until: datetime) -> None: ...\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["routes.py:12", "routes.py:17"]


_ROUTE = '\nrouter = APIRouter()\n\n\n@router.get("/jobs")\nasync def jobs(at: {annotation}) -> None: ...\n'


@pytest.mark.parametrize(
    ("imports", "fixed_imports", "annotation", "fixed"),
    [
        (
            "from pydantic import BaseModel",
            "from pydantic import AwareDatetime, BaseModel",
            "datetime | None",
            "AwareDatetime | None",
        ),
        (
            "from pydantic import AwareDatetime as Instant",
            "from pydantic import AwareDatetime as Instant",
            "list[datetime]",
            "list[Instant]",
        ),
        (
            "import pydantic",
            "import pydantic",
            "Annotated[datetime, Query()]",
            "Annotated[pydantic.AwareDatetime, Query()]",
        ),
    ],
)
def test_suggests_the_aware_type_once(
    tmp_path: Path, imports: str, fixed_imports: str, annotation: str, fixed: str
) -> None:
    header = "from datetime import datetime\nfrom typing import Annotated\nfrom fastapi import APIRouter, Query\n"
    source = f"{header}{imports}\n{_ROUTE.format(annotation=annotation)}"
    path = tmp_path / "routes.py"
    path.write_text(source)
    [diagnostic] = analyze([PreferAwareDatetimeInput.id], [path])
    [fix] = diagnostic.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    repaired = apply_fixes(source, (replace(fix, safety=AutofixPolicy.SAFE),))
    assert repaired == f"{header}{fixed_imports}\n{_ROUTE.format(annotation=fixed)}"
    path.write_text(repaired)
    assert analyze([PreferAwareDatetimeInput.id], [path]) == []
    assert fix_source(path, source, rule_ids=[PreferAwareDatetimeInput.id]) == source


@pytest.mark.parametrize(
    ("imports", "annotation"),
    [
        ("", "datetime"),
        ("from pydantic import AfterValidator", "Annotated[datetime, AfterValidator(abs)]"),
        ("from pydantic import BaseModel", "dict[datetime, datetime]"),
        ("from pydantic import BaseModel", "'datetime'"),
        ("from pydantic import BaseModel\nAwareDatetime = str", "datetime"),
        ("from pydantic import BaseModel\ntype Moment = datetime", "Moment"),
    ],
    ids=["no-pydantic-import", "validator", "two-datetimes", "quoted", "name-taken", "alias"],
)
def test_reports_without_a_suggestion_when_the_rewrite_is_unclear(
    tmp_path: Path, imports: str, annotation: str
) -> None:
    header = "from datetime import datetime\nfrom typing import Annotated\nfrom fastapi import APIRouter\n"
    path = tmp_path / "routes.py"
    path.write_text(f"{header}{imports}\n{_ROUTE.format(annotation=annotation)}")
    [diagnostic] = analyze([PreferAwareDatetimeInput.id], [path])
    assert diagnostic.fixes == ()
