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
        pytest.param(
            'def run(visit: Visit) -> None:\n    reserve(visit.dock_id)\n    reserve("dock-7")\n',
            id="slot-also-receives-a-literal",
        ),
        pytest.param(
            "def run(visit: Visit, adoption: Adoption) -> None:\n"
            "    reserve(visit.dock_id)\n"
            "    reserve(str(adoption.crane_id))\n",
            id="slot-also-receives-another-id-converted",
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


_QUEUE = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": "",
    "app/ids.py": (
        "from typing import NewType\nfrom uuid import UUID\n\n"
        'RunId = NewType("RunId", str)\nSweepId = NewType("SweepId", str)\nProbeId = NewType("ProbeId", UUID)\n'
    ),
    "app/queue.py": (
        "from dataclasses import dataclass\nfrom uuid import UUID\n\n\n"
        "@dataclass\nclass QueueItem:\n    job_id: str\n\n\n"
        "class JobMissingError(Exception):\n"
        "    def __init__(self, job_id: UUID) -> None:\n"
        "        super().__init__(job_id)\n"
        "        self.job_id = job_id\n"
    ),
    "app/runs.py": (
        "from app.ids import ProbeId, RunId\nfrom app.queue import JobMissingError, QueueItem\n\n\n"
        "def enqueue(run_id: RunId) -> QueueItem:\n    return QueueItem(job_id=run_id)\n\n\n"
        "def missing(probe_id: ProbeId) -> JobMissingError:\n    return JobMissingError(probe_id)\n"
    ),
}


_TEST_WRITER = (
    "from uuid import uuid4\n\nfrom app.queue import JobMissingError, QueueItem\n\n\n"
    'def test_item() -> None:\n    assert QueueItem(job_id="raw") and JobMissingError(uuid4())\n'
)


def _analyze(tmp_path: Path, files: dict[str, str]) -> list[str]:
    paths: list[Path] = []
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    return sorted(f"{item.path.name}:{item.line}" for item in analyze([NoErasedNominalArgument.id], paths))


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        pytest.param("", [], id="single-writer"),
        pytest.param(
            "from app.ids import ProbeId, RunId\nfrom app.queue import JobMissingError, QueueItem as Item\n\n\n"
            "def retry(run_id: RunId, probe_id: ProbeId) -> None:\n"
            "    print(Item(job_id=run_id), JobMissingError(probe_id))\n",
            ["retry.py:6", "retry.py:6"],
            id="same-id-from-another-module",
        ),
        pytest.param(
            "from app.ids import ProbeId\nfrom app.queue import JobMissingError, QueueItem\n\n\n"
            "def retry(probe_id: ProbeId) -> None:\n    print(QueueItem(job_id=lookup()), JobMissingError(probe_id))\n",
            ["retry.py:6"],
            id="unresolved-writer",
        ),
    ],
)
def test_reports_slot_every_writer_feeds_one_id(tmp_path: Path, other: str, expected: list[str]) -> None:
    files = {**_QUEUE, "app/retry.py": other, "tests/test_queue.py": _TEST_WRITER}
    assert _analyze(tmp_path, files) == sorted([*expected, "runs.py:6", "runs.py:10"])


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(
            "from app.ids import SweepId\nfrom app.queue import QueueItem\n\n\n"
            "def sweep(sweep_id: SweepId) -> QueueItem:\n    return QueueItem(job_id=sweep_id)\n",
            id="another-id-type",
        ),
        pytest.param(
            "from app.ids import SweepId\nfrom app.queue import QueueItem\n\n\n"
            "def sweep(sweep_id: SweepId) -> QueueItem:\n    return QueueItem(job_id=str(sweep_id))\n",
            id="converted-value",
        ),
        pytest.param(
            "from app.queue import QueueItem\n\n\ndef sweep(job_id: str) -> QueueItem:\n    return QueueItem(job_id=job_id)\n",
            id="carrier-parameter",
        ),
        pytest.param(
            "from app.queue import QueueItem\n\n\ndef sweep(item: QueueItem, raw: str) -> None:\n    item.job_id = raw\n",
            id="field-assignment",
        ),
    ],
)
def test_ignores_record_field_other_modules_feed_other_values(tmp_path: Path, other: str) -> None:
    assert _analyze(tmp_path, {**_QUEUE, "app/sweep.py": other}) == ["runs.py:10"]


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(
            "from uuid import UUID\n\nfrom app.queue import JobMissingError\n\n\n"
            "def load(job_id: UUID) -> None:\n    raise JobMissingError(job_id)\n",
            id="carrier-parameter",
        ),
        pytest.param(
            "from uuid import UUID\n\nfrom app.queue import JobMissingError\n\n\n"
            "def load(raw: str) -> None:\n    raise JobMissingError(UUID(raw))\n",
            id="uuid-constructor",
        ),
    ],
)
def test_ignores_constructor_parameter_other_modules_feed_plain_values(tmp_path: Path, other: str) -> None:
    assert _analyze(tmp_path, {**_QUEUE, "app/load.py": other}) == ["runs.py:6"]


def test_reports_slot_named_for_its_id_although_another_module_passes_raw_values(tmp_path: Path) -> None:
    files = {
        **_QUEUE,
        "app/publish.py": "def publish(run_id: str) -> None: ...\n",
        "app/start.py": (
            "from app.ids import RunId\nfrom app.publish import publish\n\n\n"
            "def start(run_id: RunId) -> None:\n    publish(run_id)\n"
        ),
        "app/load.py": "from app.publish import publish\n\n\ndef load(raw: str) -> None:\n    publish(raw)\n",
    }
    assert _analyze(tmp_path, files) == ["runs.py:10", "runs.py:6", "start.py:6"]
