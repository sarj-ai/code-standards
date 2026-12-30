from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards import api
from sarj_standards.libs.diagnostics import Completion, TrustMode
from sarj_standards.libs.linting import embedded_sql, external
from sarj_standards.libs.linting.cpu_wait import CpuWaitClock
from sarj_standards.libs.linting.external import DEFAULT_EXECUTOR
from sarj_standards.libs.linting.process import ProcessCapabilities, ProcessOutput, ProcessRequest, RequestExecutor
from sarj_standards.libs.linting.sqlfluff_protocol import SQLFLUFF_VERSION, SQLResponse, SQLResult


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_standards.libs.diagnostics import AnalysisReport


_SECOND = 1_000_000_000
_CPUS = 8
_BURN_TWO_CPU_SECONDS = "import time\nwhile time.process_time() < 2: pass\nprint('finished')"
_BURN_FOREVER = "while True: pass"


def _thread(proc: Path, pid: int, *, running: float, waiting: float, children: str = "") -> None:
    task = proc / str(pid) / "task" / str(pid)
    task.mkdir(parents=True, exist_ok=True)
    (task / "schedstat").write_text(f"{int(running * _SECOND)} {int(waiting * _SECOND)} 1\n", encoding="ascii")
    (task / "children").write_text(children, encoding="ascii")


def _ticks_per_second() -> int:
    if sys.platform == "win32":
        pytest.skip("needs the Unix clock tick")
    return os.sysconf("SC_CLK_TCK")


def _machine(proc: Path, *, busy: float) -> None:
    ticks = int(busy * _ticks_per_second() / _CPUS)
    lines = [f"cpu{cpu} {ticks} 0 0 999 999 0 0 0 0 0\n" for cpu in range(_CPUS)]
    (proc / "stat").write_text("cpu 1 1 1 1 1 1 1 1 1 1\n" + "".join(lines), encoding="ascii")


def _clock(proc: Path) -> CpuWaitClock:
    _machine(proc, busy=0)
    return CpuWaitClock.start(7, 5, 100.0, proc=proc, cpus=frozenset(range(_CPUS)))


@pytest.mark.parametrize(
    ("running", "waiting", "busy", "expected"),
    [
        pytest.param(2, 8, 80, 8, id="one thread mostly waiting for a CPU"),
        pytest.param(20, 200, 80, 7.5, id="many threads sharing a crowded machine"),
        pytest.param(10, 0, 80, 0, id="never waiting"),
        pytest.param(0, 0, 80, 0, id="sleeping or hung"),
        pytest.param(0.0002, 0.008, 80, 0.008, id="hung with a timer on a crowded machine"),
        pytest.param(80, 300, 80, 0, id="using every CPU itself"),
        pytest.param(8, 40, 8, 0, id="bursts of its own threads on a quiet machine"),
        pytest.param(20, 60, 20, 0, id="held back by a CPU quota on a quiet machine"),
    ],
)
def test_only_time_lost_to_other_programs_is_counted(
    tmp_path: Path, running: float, waiting: float, busy: float, expected: float
) -> None:
    clock = _clock(tmp_path)
    _thread(tmp_path, 7, running=running, waiting=waiting)
    _machine(tmp_path, busy=busy)

    assert clock.refresh(110.0) == pytest.approx(expected, abs=0.02)


def test_each_sample_counts_only_what_happened_since_the_last_one(tmp_path: Path) -> None:
    clock = _clock(tmp_path)
    _thread(tmp_path, 7, running=5, waiting=5)
    _machine(tmp_path, busy=80)
    assert clock.refresh(110.0) == pytest.approx(5)

    assert clock.refresh(112.0) == pytest.approx(5)
    assert clock.refresh(120.0) == pytest.approx(5)


def test_a_waiting_child_counts_while_its_parent_sleeps(tmp_path: Path) -> None:
    clock = _clock(tmp_path)
    _thread(tmp_path, 7, running=0, waiting=0, children="8 9 ")
    _thread(tmp_path, 8, running=1, waiting=6)
    _machine(tmp_path, busy=80)

    assert clock.refresh(110.0) == pytest.approx(6)


def test_a_system_without_scheduler_statistics_reports_no_waiting(tmp_path: Path) -> None:
    clock = CpuWaitClock.start(7, 5, 100.0, proc=tmp_path, cpus=frozenset({0}))
    assert clock.refresh(110.0) == 0


def test_a_hung_process_is_stopped_at_its_normal_limit(tmp_path: Path) -> None:
    request = ProcessRequest(
        (sys.executable, "-c", "import time; time.sleep(30)"), tmp_path, {}, timeout_seconds=0.5, max_wall_seconds=30
    )
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        DEFAULT_EXECUTOR.run(request)

    assert time.monotonic() - started < 10


@pytest.fixture
def crowded_cpu() -> Iterator[None]:
    if sys.platform != "linux":
        pytest.skip("needs Linux scheduler statistics and CPU affinity")
    allowed = os.sched_getaffinity(0)
    os.sched_setaffinity(0, {min(allowed)})
    rivals = [subprocess.Popen((sys.executable, "-c", _BURN_FOREVER), start_new_session=True) for _ in range(5)]
    try:
        yield
    finally:
        os.sched_setaffinity(0, allowed)
        for rival in rivals:
            rival.kill()
            rival.wait()


@pytest.mark.usefixtures("crowded_cpu")
def test_a_starved_process_finishes_when_waiting_is_not_counted(tmp_path: Path) -> None:
    starved = ProcessRequest((sys.executable, "-c", _BURN_TWO_CPU_SECONDS), tmp_path, {}, timeout_seconds=6)
    with pytest.raises(subprocess.TimeoutExpired):
        DEFAULT_EXECUTOR.run(starved)

    output = DEFAULT_EXECUTOR.run(replace(starved, max_wall_seconds=60))

    assert output.stdout == "finished\n"
    assert output.cpu_wait_seconds > 1


@pytest.mark.usefixtures("crowded_cpu")
def test_a_starved_endless_process_is_stopped_at_the_wall_limit(tmp_path: Path) -> None:
    endless = ProcessRequest((sys.executable, "-c", _BURN_FOREVER), tmp_path, {}, timeout_seconds=2, max_wall_seconds=4)

    with pytest.raises(subprocess.TimeoutExpired) as stopped:
        DEFAULT_EXECUTOR.run(endless)

    assert 2 <= round(stopped.value.timeout, 6) <= 4


def _sql_check_with_a_slow_worker(monkeypatch: pytest.MonkeyPatch, root: Path, worker: str) -> AnalysisReport:
    source = root / "store.py"
    source.write_text(
        "from psycopg import Connection\ndef query(conn: Connection):\n    return conn.execute('SELECT a')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(embedded_sql, "_TIMEOUT_SECONDS", 6)  # sarj-noqa: SARJ445 -- shortens the real limit

    def run_slow_worker(request: ProcessRequest) -> ProcessOutput:
        return DEFAULT_EXECUTOR.run(replace(request, argv=(sys.executable, "-c", worker)))

    runner = RequestExecutor(run_slow_worker, ProcessCapabilities())
    return embedded_sql.analyze_sources((str(source),), root=root, runner=runner)


@pytest.mark.usefixtures("crowded_cpu")
def test_a_starved_sql_parser_finishes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    answer = SQLResponse(version=SQLFLUFF_VERSION, results=(SQLResult(),)).model_dump_json()
    worker = f"import time\nwhile time.process_time() < 2: pass\nprint({answer!r})"

    report = _sql_check_with_a_slow_worker(monkeypatch, tmp_path, worker)

    assert report.issues == ()
    assert report.completion is Completion.COMPLETE


def test_a_hung_sql_parser_is_stopped_and_never_looks_finished(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    started = time.monotonic()

    report = _sql_check_with_a_slow_worker(monkeypatch, tmp_path, "import time; time.sleep(60)")

    assert time.monotonic() - started < 30
    assert [issue.kind for issue in report.issues] == ["tool-failure"]
    assert report.completion is not Completion.COMPLETE


@pytest.fixture
def two_projects(tmp_path: Path) -> list[str]:
    sources: list[str] = []
    for name in ("one", "two"):
        binaries = tmp_path / name / "node_modules" / ".bin"
        binaries.mkdir(parents=True)
        for tool in ("oxlint", "tsgolint"):
            (binaries / tool).touch()
        (tmp_path / name / "oxlint.config.mts").write_text("export default {};\n", encoding="utf-8")
        source = tmp_path / name / "app.ts"
        source.write_text("export const value = 1;\n", encoding="utf-8")
        sources.append(str(source))
    return sources


@pytest.mark.parametrize(("waited", "expected"), [(0, 300), (400, 700), (5_000, 900)])
def test_projects_share_one_limit_that_excludes_waiting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, two_projects: list[str], waited: float, expected: float
) -> None:
    requests: list[ProcessRequest] = []

    def run_oxlint(request: ProcessRequest) -> ProcessOutput:
        requests.append(request)
        return ProcessOutput(0, '{"diagnostics": [], "number_of_files": 1}', "", waited)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch
        external.DEFAULT_EXECUTOR, "run", run_oxlint
    )

    report = api.Standards(tmp_path).analyze(
        two_projects,
        external=True,
        trust=TrustMode.TRUSTED,
        mode=api.AnalysisMode.RAW,
        rules=["oxlint:prefer-ecmascript-private-members"],
    )

    assert report.issues == ()
    assert [request.timeout_seconds for request in requests] == pytest.approx([300, expected], abs=5)
    assert [request.max_wall_seconds for request in requests] == pytest.approx([900, 900], abs=5)


def test_oxlint_coverage_discovery_keeps_the_full_allowance(
    monkeypatch: pytest.MonkeyPatch, two_projects: list[str]
) -> None:
    allowances: list[float] = []

    def run_oxlint(request: ProcessRequest) -> ProcessOutput:
        allowances.append(request.timeout_seconds)
        time.sleep(0.05)
        return ProcessOutput(0, '{"diagnostics": [], "number_of_files": 0}', "")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch
        external.DEFAULT_EXECUTOR, "run", run_oxlint
    )

    source = Path(two_projects[0])
    api.Standards(source.parent).analyze(
        [str(source)],
        external=True,
        trust=TrustMode.TRUSTED,
        mode=api.AnalysisMode.RAW,
        rules=["oxlint:prefer-ecmascript-private-members"],
    )

    assert len(allowances) > 1
    assert len(set(allowances)) == 1
