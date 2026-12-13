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
    assert all(diagnostic.severity is Severity.WARNING for diagnostic in diagnostics)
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
    '            return [self._route("unassigned")]\n'
    "        return [self._route(report.kind.value), self._route(OTHER)]\n\n"
    "    def _route(self, kind: str) -> Route:\n"
    "        return Route(kind=kind)\n"
)


def test_reports_own_method_parameter_fed_only_enum_values_and_tokens(tmp_path: Path) -> None:
    source = _ROUTES.replace("OTHER", "ReportKind.DAILY")
    assert _analyze(tmp_path, {"app/plan.py": source}) == ["plan.py:35", "plan.py:35"]


@pytest.mark.parametrize(
    "other",
    [
        pytest.param('f"{report.id}-kind"', id="formatted-text"),
        pytest.param('"free text kind"', id="sentence"),
    ],
)
def test_ignores_parameter_another_call_feeds_text(tmp_path: Path, other: str) -> None:
    assert _analyze(tmp_path, {"app/plan.py": _ROUTES.replace("OTHER", other)}) == []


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


def test_skips_tests(tmp_path: Path) -> None:
    source = (
        _KINDS
        + "\n\nclass Notice(BaseModel):\n    kind: str\n\n\ndef test_notice(report: Report) -> None:\n    Notice(kind=report.kind.value)\n"
    )
    assert _analyze(tmp_path, {"tests/test_notice.py": source}) == []
