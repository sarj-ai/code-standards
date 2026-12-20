from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_stringified_nominal_id import NoStringifiedNominalId


_RECORDS = """\
from dataclasses import dataclass
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

JobId = NewType("JobId", UUID)
QueueId = NewType("QueueId", str)
RouteId = NewType("RouteId", str)


class JobMessage(BaseModel):
    job_id: str


class JobUpdate(BaseModel):
    job_id: str | None = None
    note: str | None = None


class RouteSnapshot(BaseModel):
    queue_id: str
    route_id: str
    id: str = ""


class TypedMessage(BaseModel):
    job_id: JobId


@dataclass(frozen=True)
class PendingJob:
    job_id: JobId
    queue_id: QueueId


class Route(BaseModel):
    id: RouteId
    queue_id: QueueId


def emit_created(*, queue_id: QueueId, agent_id: str | None) -> None: ...


def digest(value: str) -> str:
    return value


class Publisher:
    def publish(self, job_id: str) -> None: ...
"""


def _check(body: str, path: str = "app/jobs.py") -> list[str]:
    return [item.message for item in NoStringifiedNominalId().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoStringifiedNominalId, analyze) == 2


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def run(pending: PendingJob) -> JobMessage:\n    return JobMessage(job_id=str(pending.job_id))\n",
            id="uuid-field-into-message",
        ),
        pytest.param(
            "def run(route: Route) -> RouteSnapshot:\n"
            "    return RouteSnapshot(queue_id=str(route.queue_id), route_id=route.id)\n",
            id="str-carrier-field",
        ),
        pytest.param(
            "def run(job_id: JobId | None, stored: JobUpdate) -> None:\n"
            "    if job_id and not stored.job_id:\n"
            "        JobUpdate(job_id=str(job_id))\n",
            id="truthiness-guarded-optional",
        ),
        pytest.param(
            "def run(job_id: JobId | None) -> None:\n"
            "    if job_id is not None:\n"
            "        JobUpdate(job_id=str(job_id))\n",
            id="none-guarded-optional",
        ),
        pytest.param(
            "def run(route: Route, job_id: JobId | None) -> None:\n"
            "    emit_created(queue_id=route.queue_id, agent_id=str(job_id) if job_id else None)\n",
            id="conditional-function-keyword",
        ),
        pytest.param(
            "def run(route: Route) -> RouteSnapshot:\n"
            "    route_id = route.id\n"
            "    return RouteSnapshot(queue_id=route.queue_id, route_id=str(route_id))\n",
            id="annotated-local",
        ),
        pytest.param(
            "def run(pending: PendingJob) -> JobMessage:\n    return JobMessage(job_id=f'{pending.job_id}')\n",
            id="fstring-uuid-field-into-message",
        ),
        pytest.param(
            "def run(route: Route, job_id: JobId | None) -> None:\n"
            "    emit_created(queue_id=route.queue_id, agent_id=f'{job_id}' if job_id is not None else None)\n",
            id="fstring-conditional-optional",
        ),
    ],
)
def test_reports_stringified_nominal_id(body: str) -> None:
    [message] = _check(body)
    assert "pass the ID unchanged" in message


def test_finding_names_the_slot_and_type_as_an_error() -> None:
    [finding] = NoStringifiedNominalId().check(
        Path("app/jobs.py"),
        _RECORDS + "def run(pending: PendingJob) -> JobMessage:\n    return JobMessage(job_id=str(pending.job_id))\n",
    )
    assert finding.severity is Severity.ERROR
    assert "`JobMessage` parameter `job_id`" in finding.message
    assert "`JobId`" in finding.message


def test_reports_imported_receiver(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text('from typing import NewType\n\nJobId = NewType("JobId", str)\n')
    (tmp_path / "messages.py").write_text(
        "from pydantic import BaseModel\n\n\nclass JobMessage(BaseModel):\n    job_id: str\n"
    )
    consumer = tmp_path / "dispatch.py"
    consumer.write_text(
        "from ids import JobId\nfrom messages import JobMessage\n\n\n"
        "def dispatch(job_id: JobId) -> JobMessage:\n    return JobMessage(job_id=str(job_id))\n"
    )
    diagnostics = analyze([NoStringifiedNominalId.id], [consumer])
    assert [(item.path.name, item.line, item.code) for item in diagnostics] == [("dispatch.py", 6, "SARJ775")]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def run(pending: PendingJob) -> TypedMessage:\n    return TypedMessage(job_id=pending.job_id)\n",
            id="typed-receiver",
        ),
        pytest.param(
            "def run(pending: PendingJob) -> JobUpdate:\n    return JobUpdate(note=str(pending.job_id))\n",
            id="non-id-slot",
        ),
        pytest.param("def run(route: Route) -> str:\n    return digest(str(route.id))\n", id="hash-input"),
        pytest.param(
            "def run(publisher: Publisher, pending: PendingJob) -> None:\n    publisher.publish(str(pending.job_id))\n",
            id="instance-method",
        ),
        pytest.param(
            "def run(job_id: JobId | None) -> None:\n    JobUpdate(job_id=str(job_id))\n", id="unguarded-optional"
        ),
        pytest.param(
            "def run(job_id: JobId | None) -> None:\n    if job_id is None:\n        JobUpdate(job_id=str(job_id))\n",
            id="inverted-guard",
        ),
        pytest.param("def run(raw: str) -> JobMessage:\n    return JobMessage(job_id=str(raw))\n", id="raw-value"),
        pytest.param(
            "def run(payload) -> JobMessage:\n    return JobMessage(job_id=str(payload.id))\n", id="unannotated"
        ),
        pytest.param(
            "def run(route: Route) -> RouteSnapshot:\n"
            "    return RouteSnapshot(queue_id=route.queue_id, route_id=route.id, id=str(len(route.id)))\n",
            id="computed-value",
        ),
    ],
)
def test_skips_typed_open_and_unresolved_slots(body: str) -> None:
    assert _check(body) == []


def test_skips_tests() -> None:
    body = "def run(pending: PendingJob) -> JobMessage:\n    return JobMessage(job_id=str(pending.job_id))\n"
    assert _check(body, "tests/test_jobs.py") == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def run(pending: PendingJob) -> JobMessage:\n    return JobMessage(job_id=f'{pending.job_id!s}')\n",
            id="fstring-str-conversion",
        ),
        pytest.param(
            "def run(pending: PendingJob) -> JobMessage:\n    return JobMessage(job_id=str(object=pending.job_id))\n",
            id="keyword-object-str-call",
        ),
        pytest.param(
            "def run(job_id: JobId | None) -> JobUpdate | None:\n"
            "    if job_id is None:\n        return None\n"
            "    return JobUpdate(job_id=str(job_id))\n",
            id="early-return-none-guard",
        ),
        pytest.param(
            "def run(job_id: JobId | None) -> JobUpdate | None:\n"
            "    if job_id is None:\n        return None\n"
            "    else:\n        return JobUpdate(job_id=str(job_id))\n",
            id="else-branch-after-is-none",
        ),
        pytest.param(
            "def run(job_id: JobId | None) -> JobUpdate:\n"
            "    assert job_id is not None\n"
            "    return JobUpdate(job_id=str(job_id))\n",
            id="assert-present-guard",
        ),
    ],
)
def test_detects_conversion_keyword_and_control_flow_guards(body: str) -> None:
    assert len(_check(body)) == 1


def test_detects_qualified_builtins_str_call(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    models = tmp_path / "app" / "models.py"
    models.write_text(
        "from typing import NewType\nfrom uuid import UUID\nfrom pydantic import BaseModel\n"
        "JobId = NewType('JobId', UUID)\n"
        "class JobMessage(BaseModel):\n    job_id: str\n",
        encoding="utf-8",
    )
    jobs = tmp_path / "app" / "jobs.py"
    jobs.write_text(
        "import builtins\nfrom app.models import JobId, JobMessage\n"
        "def run(job_id: JobId) -> JobMessage:\n    return JobMessage(job_id=builtins.str(job_id))\n",
        encoding="utf-8",
    )
    assert len(analyze([NoStringifiedNominalId.id], [models, jobs])) == 1
