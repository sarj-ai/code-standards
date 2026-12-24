from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_erased_enum_argument import NoErasedEnumArgument


_KINDS = """\
from enum import Enum, IntEnum, StrEnum

from pydantic import BaseModel


class ReportKind(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"


class Channel(str, Enum):
    MAIL = "mail"
    CHAT = "chat"


class Priority(IntEnum):
    LOW = 1
    HIGH = 2


class Report(BaseModel):
    id: str
    kind: ReportKind
    priority: Priority
"""


def _analyze(tmp_path: Path, files: dict[str, str]) -> list[str]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    diagnostics = analyze([NoErasedEnumArgument.id], paths)
    assert all(diagnostic.severity is Severity.ERROR for diagnostic in diagnostics)
    return [f"{diagnostic.path.name}:{diagnostic.line}" for diagnostic in diagnostics]


def test_documented_examples() -> None:
    verify_native_rule(NoErasedEnumArgument, analyze)


def test_reports_imported_function_and_exception_receivers(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/kinds.py": _KINDS,
        "app/events.py": "import logging\n\n\ndef emit_report_sent(*, report_id: str, report_kind: str) -> None:\n    logging.info(report_id, report_kind)\n",
        "app/errors.py": (
            "class ReportBusy(Exception):\n"
            "    def __init__(self, kind: str | None) -> None:\n"
            "        super().__init__(kind)\n"
        ),
        "app/service.py": (
            "from app import errors\n"
            "from app.events import emit_report_sent\n"
            "from app.kinds import Report\n\n\n"
            "def send(report: Report) -> None:\n"
            "    emit_report_sent(report_id=report.id, report_kind=report.kind.value)\n\n\n"
            "def refuse(report: Report | None) -> None:\n"
            "    raise errors.ReportBusy(str(report.kind) if report else None)\n"
        ),
    }
    assert _analyze(tmp_path, files) == ["service.py:7", "service.py:11"]


def test_resolves_members_self_attributes_and_awaited_method_results(tmp_path: Path) -> None:
    source = _KINDS + (
        "\n\nimport abc\n\n\nclass Notice(BaseModel):\n    channel: str\n    kind: str | None = None\n\n\n"
        "class ReportStore(abc.ABC):\n"
        "    @abc.abstractmethod\n"
        "    async def get(self, report_id: str) -> Report | None: ...\n\n\n"
        "class ReportRouter:\n"
        "    def __init__(self, store: ReportStore) -> None:\n"
        "        self.store = store\n\n"
        "    async def notice(self, report_id: str) -> Notice | None:\n"
        "        report = await self.store.get(report_id)\n"
        "        if report is None:\n"
        "            return None\n"
        "        return Notice(channel=Channel.MAIL, kind=report.kind)\n"
    )
    assert _analyze(tmp_path, {"app/router.py": source}) == ["router.py:48", "router.py:48"]


def test_narrows_a_match_class_pattern(tmp_path: Path) -> None:
    source = _KINDS + (
        "\n\nclass Sent(BaseModel):\n    id: str\n\n\n"
        "class Refusal(Exception):\n    def __init__(self, kind: str) -> None:\n        super().__init__(kind)\n\n\n"
        "def deliver(outcome: Sent | Report) -> str:\n"
        "    match outcome:\n"
        "        case Sent():\n"
        "            return outcome.id\n"
        "        case Report():\n"
        "            raise Refusal(outcome.kind.value)\n"
    )
    assert _analyze(tmp_path, {"app/deliver.py": source}) == ["deliver.py:41"]


@pytest.mark.parametrize(
    "call",
    [
        pytest.param("Notice(message=report.kind.value)", id="open-text-parameter"),
        pytest.param("Notice(kind=report.priority.value)", id="int-enum"),
        pytest.param("Notice(kind=report.id)", id="plain-string-source"),
        pytest.param("Notice(kind=report.kind if report.id else report.id)", id="mixed-conditional"),
        pytest.param("Notice(kind=Only.ONE.value)", id="single-member-enum"),
        pytest.param("Notice(code=report.kind.value)", id="open-code-parameter"),
        pytest.param("Notice(typed=report.kind)", id="enum-receiver"),
        pytest.param("Notice(alias=report.kind.value)", id="alias-receiver"),
        pytest.param("record(report.kind.value)", id="decorated-function"),
        pytest.param("report.describe(report.kind.value)", id="instance-method"),
    ],
)
def test_ignores_open_typed_and_unresolved_receivers(tmp_path: Path, call: str) -> None:
    source = _KINDS + (
        "\n\nimport functools\nfrom typing import Literal\n\n"
        'type KindName = Literal["daily", "weekly"]\n\n\n'
        'class Only(StrEnum):\n    ONE = "one"\n\n\n'
        "class Notice(BaseModel):\n"
        "    message: str | None = None\n    kind: str | None = None\n    code: str | None = None\n"
        "    typed: ReportKind | None = None\n    alias: KindName | None = None\n\n\n"
        "@functools.cache\ndef record(kind: str) -> str:\n    return kind\n\n\n"
        f"def build(report: Report) -> object:\n    return {call}\n"
    )
    assert _analyze(tmp_path, {"app/build.py": source}) == []


_ROUTES = _KINDS + (
    "\n\nclass Route(BaseModel):\n    kind: str\n\n\n"
    "class Planner:\n"
    "    def plan(self, report: Report | None) -> list[Route]:\n"
    "        if report is None:\n"
    "            return [self._route(EMPTY)]\n"
    "        return [self._route(report.kind.value), self._route(OTHER)]\n\n"
    "    def _route(self, kind: str) -> Route:\n"
    "        return Route(kind=kind)\n"
)


def test_reports_own_method_parameter_fed_only_enum_members(tmp_path: Path) -> None:
    source = _ROUTES.replace("EMPTY", '"weekly"').replace("OTHER", "ReportKind.DAILY")
    assert _analyze(tmp_path, {"app/plan.py": source}) == ["plan.py:35", "plan.py:35"]


@pytest.mark.parametrize(
    "other",
    [
        pytest.param('f"{report.id}-kind"', id="formatted-text"),
        pytest.param('"free text kind"', id="sentence"),
        pytest.param('"unassigned"', id="literal-outside-the-enum"),
        pytest.param("Channel.MAIL.value", id="other-enum"),
    ],
)
def test_ignores_parameter_another_call_feeds_text(tmp_path: Path, other: str) -> None:
    source = _ROUTES.replace("EMPTY", '"daily"').replace("OTHER", other)
    assert _analyze(tmp_path, {"app/plan.py": source}) == []


_SHARED = {
    "app/__init__.py": "",
    "app/kinds.py": _KINDS,
    "app/body.py": ("import logging\n\n\ndef channel_body(*, channel: str) -> None:\n    logging.info(channel)\n"),
    "app/send.py": (
        "from app.body import channel_body\n"
        "from app.kinds import Channel\n\n\n"
        "def send(channel: Channel) -> None:\n"
        "    channel_body(channel=channel.value)\n"
    ),
}
_RELAY = "from app.body import channel_body as body\nfrom app.kinds import Channel, ReportKind\n\n\n"


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        pytest.param('"mail"', ["send.py:6"], id="member-value"),
        pytest.param("Channel.CHAT", ["relay.py:5", "send.py:6"], id="member"),
        pytest.param("str(Channel.CHAT)", ["relay.py:5", "send.py:6"], id="stringified-member"),
        pytest.param("str(next_channel())", ["send.py:6"], id="stringified-unknown-call"),
    ],
)
def test_reports_shared_receiver_every_caller_feeds_members(tmp_path: Path, other: str, expected: list[str]) -> None:
    files = {
        **_SHARED,
        "app/relay.py": f"{_RELAY}body(channel={other})\n",
        "tests/test_body.py": "from app.body import channel_body\n\n\nchannel_body(channel='free text')\n",
    }
    assert sorted(_analyze(tmp_path, files)) == expected


@pytest.mark.parametrize(
    "relay",
    [
        pytest.param("body(channel='voice')\n", id="literal-outside-the-enum"),
        pytest.param("body(channel=f'{Channel.MAIL}-copy')\n", id="formatted-text"),
        pytest.param("body(channel=ReportKind.DAILY.value)\n", id="other-enum"),
        pytest.param("def relay(target: str) -> None:\n    body(channel=target)\n", id="str-parameter"),
        pytest.param("from app.names import FALLBACK\n\nbody(channel=FALLBACK)\n", id="imported-constant"),
        pytest.param("from app.public import FALLBACK\n\nbody(channel=FALLBACK)\n", id="re-exported-constant"),
        pytest.param("from typing import Final\n\nVOICE: Final = 'voice'\nbody(channel=VOICE)\n", id="final-constant"),
        pytest.param("import uuid\n\nbody(channel=str(uuid.uuid4()))\n", id="stringified-new-uuid"),
        pytest.param(
            "from uuid import uuid4\n\n\ndef relay() -> None:\n    new = uuid4()\n    body(channel=str(new))\n",
            id="stringified-local-uuid",
        ),
        pytest.param(
            "from uuid import UUID\n\n\ndef relay(row: UUID | None) -> None:\n    body(channel=str(row))\n",
            id="stringified-uuid-parameter",
        ),
        pytest.param("def relay(row: int) -> None:\n    body(channel=str(row))\n", id="stringified-int-parameter"),
        pytest.param(
            "class Transport:\n"
            "    def __init__(self, *, channel: str) -> None:\n"
            "        self.channel = channel\n\n"
            "    @property\n"
            "    def payload(self) -> None:\n"
            "        body(channel=self.channel)\n",
            id="str-self-attribute",
        ),
    ],
)
def test_ignores_shared_receiver_another_module_feeds_outside_values(tmp_path: Path, relay: str) -> None:
    files = {
        **_SHARED,
        "app/public.py": "from app.names import FALLBACK\n",
        "app/names.py": "from typing import Final\n\nFALLBACK: Final = 'voice'\n",
        "app/relay.py": _RELAY + relay,
    }
    assert _analyze(tmp_path, files) == []


@pytest.mark.parametrize(
    ("receiver", "expected"),
    [
        pytest.param("def _open(kind: str = 'daily') -> None:\n    print(kind)\n", 1, id="member-default"),
        pytest.param("def _open(kind: str = 'other') -> None:\n    print(kind)\n", 0, id="outside-default"),
        pytest.param("def _open(*, id: str = '', kind: str = '0') -> None:\n    print(kind)\n", 0, id="keyword-only"),
        pytest.param("class _open(BaseModel):\n    kind: str = 'other'\n", 0, id="field-default"),
    ],
)
def test_counts_the_default_of_the_receiver_as_a_producer(tmp_path: Path, receiver: str, expected: int) -> None:
    source = f"{_KINDS}\n\n{receiver}\n\ndef send(report: Report) -> None:\n    _open(kind=report.kind.value)\n"
    assert len(_analyze(tmp_path, {"app/open.py": source})) == expected


@pytest.mark.parametrize(
    ("store", "expected"),
    [
        pytest.param("event.kind = text", [], id="text"),
        pytest.param("event.kind = ReportKind.DAILY", ["emit.py:6"], id="member"),
        pytest.param("report.kind = text", ["emit.py:6"], id="other-record"),
        pytest.param("span.kind = text", ["emit.py:6"], id="external-type"),
        pytest.param("self.kind = text", ["emit.py:6"], id="other-class"),
        pytest.param("self._event.kind = text", [], id="unannotated-attribute"),
    ],
)
def test_counts_assignments_to_a_record_field_as_a_producer(tmp_path: Path, store: str, expected: list[str]) -> None:
    files = {
        "app/__init__.py": "",
        "app/kinds.py": _KINDS,
        "app/event.py": "from pydantic import BaseModel\n\n\nclass Event(BaseModel):\n    kind: str\n",
        "app/emit.py": (
            "from app.event import Event\nfrom app.kinds import Report\n\n\n"
            "def emit(report: Report) -> Event:\n    return Event(kind=report.kind.value)\n"
        ),
        "app/change.py": (
            "from typing import override\n\nfrom opentelemetry.trace import Span\n\n"
            "from app.event import Event\nfrom app.kinds import Report, ReportKind\n\n\n"
            "class Holder:\n    def __init__(self, event: Event | None = None) -> None:\n"
            "        self._event = event or Event(kind='daily')\n\n    @override\n"
            "    def change(self, event: Event, report: Report, span: Span, text: str) -> None:\n"
            f"        {store}\n"
        ),
    }
    assert _analyze(tmp_path, files) == expected


def test_ignores_method_fed_by_a_str_parameter(tmp_path: Path) -> None:
    source = _KINDS + (
        "\n\nclass Speaker:\n"
        "    def apologise(self, report: Report, detail: str | None) -> None:\n"
        "        self._explain(report.kind)\n"
        "        if detail is not None:\n"
        "            self._explain(detail)\n\n"
        "    def _explain(self, instructions: str) -> None:\n"
        "        print(instructions)\n"
    )
    assert _analyze(tmp_path, {"app/speaker.py": source}) == []


def test_ignores_parameter_fed_an_unannotated_local_holding_text(tmp_path: Path) -> None:
    source = _KINDS + (
        "\n\ndef _url(kind: str) -> str:\n    return kind\n\n\n"
        "def open_report(report: Report) -> str:\n    return _url(report.kind.value)\n\n\n"
        "def reopen(report: Report, override: str | None) -> str:\n"
        "    kind = override if override else report.kind.value\n"
        "    return _url(kind)\n"
    )
    assert _analyze(tmp_path, {"app/urls.py": source}) == []


_TICKETS = {
    "app/__init__.py": "",
    "app/kinds.py": _KINDS,
    "app/tickets.py": (
        "from pydantic import BaseModel\n\n\nclass BaseTicket(BaseModel):\n    kind: str\n\n\n"
        "class NewTicket(BaseTicket):\n    contact: str\n"
    ),
    "app/agent.py": (
        "from app.kinds import Report\nfrom app.tickets import NewTicket\n\n\n"
        "def file(report: Report) -> NewTicket:\n    return NewTicket(kind=report.kind.value, contact=report.id)\n"
    ),
}


@pytest.mark.parametrize(
    ("web", "expected"),
    [
        pytest.param("", ["agent.py:6"], id="only-enum-callers"),
        pytest.param(
            "from typing import Annotated\n\nfrom pydantic import BaseModel\n\nfrom app.tickets import NewTicket\n\n\n"
            'class TicketRequest(BaseModel):\n    kind: str = "Daily report"\n\n\n'
            'def create(request: Annotated[TicketRequest, "body"]) -> NewTicket:\n'
            '    return NewTicket(kind=request.kind, contact="web")\n\n\n'
            "def remember(request: TicketRequest) -> None:\n    request.kind = request.kind.strip()\n",
            [],
            id="subclass-caller-feeds-text",
        ),
    ],
)
def test_checks_inherited_field_callers_of_subclasses(tmp_path: Path, web: str, expected: list[str]) -> None:
    assert _analyze(tmp_path, {**_TICKETS, "app/web.py": web}) == expected


def test_skips_tests(tmp_path: Path) -> None:
    source = (
        _KINDS
        + "\n\nclass Notice(BaseModel):\n    kind: str\n\n\ndef test_notice(report: Report) -> None:\n    Notice(kind=report.kind.value)\n"
    )
    assert _analyze(tmp_path, {"tests/test_notice.py": source}) == []


_BUNDLE = """\
import logging
from enum import StrEnum


class Stage(StrEnum):
    DEV = "dev"
    PROD = "prod"


def read_sources(stage: str) -> None:
    logging.info(stage)


def render(stage: Stage) -> None:
    read_sources(stage.value)
"""


@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        pytest.param('"prod"', ["render.py:15"], id="member-value"),
        pytest.param('"template"', [], id="literal-outside-the-enum"),
    ],
)
def test_resolves_sibling_script_imports(tmp_path: Path, argument: str, expected: list[str]) -> None:
    files = {
        "scripts/bundle/render.py": _BUNDLE,
        "scripts/site/render.py": "def read_sources(stage: str) -> str:\n    return stage\n",
        "scripts/bundle/overlay.py": f"from render import read_sources\n\n\nread_sources({argument})\n",
    }
    assert _analyze(tmp_path, files) == expected


def test_resolves_posonly_init_parameter_and_final_method(tmp_path: Path) -> None:
    source = (
        "from typing import final\n"
        + _KINDS
        + "\n\nclass Speaker:\n"
        + "    def __init__(self, kind: ReportKind, /) -> None:\n"
        + "        self.kind = kind\n\n"
        + "    def announce(self) -> None:\n"
        + "        self._send(self.kind.value)\n\n"
        + "    @final\n"
        + "    def _send(self, kind: str) -> None:\n"
        + "        print(kind)\n"
    )
    assert _analyze(tmp_path, {"app/speaker.py": source}) == ["speaker.py:33"]


@pytest.mark.parametrize(
    "relay",
    [pytest.param(_RELAY, id="module"), pytest.param(_RELAY.replace("app.body", "app"), id="package-re-export")],
)
@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        pytest.param('"mail"', ["send.py:6"], id="member-value"),
        pytest.param("str(uuid4())", [], id="new-uuid"),
    ],
)
def test_resolves_imports_into_a_project_directory_that_is_also_a_package(
    tmp_path: Path, argument: str, expected: list[str], relay: str
) -> None:
    names = {name: name.replace("app/", "libs/common/app/") for name in _SHARED}
    files = {
        "libs/common/__init__.py": "",
        "libs/common/pyproject.toml": '[project]\nname = "common"\n',
        **{names[name]: source for name, source in _SHARED.items()},
        "libs/common/app/__init__.py": "from app.body import channel_body\n",
        "libs/common/app/relay.py": f"from uuid import uuid4\n\n{relay}body(channel={argument})\n",
    }
    assert _analyze(tmp_path, files) == expected


def test_keeps_an_ambiguous_import_unresolved(tmp_path: Path) -> None:
    typed = "from app.kinds import Channel\n\n\ndef channel_body(*, channel: Channel) -> None:\n    print(channel)\n"
    files = {
        "libs/common/__init__.py": "",
        "libs/common/pyproject.toml": '[project]\nname = "common"\n',
        "libs/common/app/__init__.py": "",
        "libs/common/app/kinds.py": _KINDS,
        "libs/common/app/body.py": _SHARED["app/body.py"],
    }
    for service in ("services/a", "services/b"):
        files[f"{service}/pyproject.toml"] = '[project]\nname = "service"\n'
        files.update({f"{service}/{name}": source for name, source in {**_SHARED, "app/body.py": typed}.items()})
    assert _analyze(tmp_path, files) == []
