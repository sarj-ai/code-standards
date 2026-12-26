from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, get_ident
from typing import TYPE_CHECKING, override

import pytest

from sarj_standards import api
from sarj_standards.libs.diagnostics import (
    Completion,
    Diagnostic,
    ExecutionIssue,
    InvocationId,
    Location,
    Severity,
    ToolReport,
)
from sarj_standards.libs.linting import external as external_module, scheduling
from sarj_standards.libs.linting.analysis import report_from_tools
from sarj_standards.libs.linting.embedded_sql import EmbeddedSQLPass
from sarj_standards.libs.linting.external import analyze_external
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.linting.process import (
    OverlapCancellation,
    ProcessCancelledError,
    ProcessCapabilities,
    ProcessOutput,
    ProcessRequest,
    RequestExecutor,
    ToolResolution,
    current_cancellation,
    initialize_process_cancellation,
)
from sarj_standards.libs.linting.scheduling import analyze_groups


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from sarj_standards.libs.adoption.manifest import Manifest
    from sarj_standards.libs.linting.scheduling import AnalyzeGroup


def _consumer_group(report: ToolReport) -> AnalyzeGroup:
    return lambda: (report,)


def test_two_jobs_overlap_groups_without_reordering_results(tmp_path: Path) -> None:
    started = Barrier(2, timeout=5)
    external_finished = Event()

    def native() -> tuple[ToolReport, ...]:
        started.wait()
        assert external_finished.wait(timeout=5)
        return (ToolReport("native", Completion.COMPLETE),)

    def external() -> tuple[ToolReport, ...]:
        started.wait()
        external_finished.set()
        return (ToolReport("external", Completion.COMPLETE),)

    reports = analyze_groups(tmp_path, native, external, jobs=2)
    assert [report.name for report in reports] == ["native", "external"]


def _analyze_beside_fixes(
    cancellation: OverlapCancellation, root: Path, native: AnalyzeGroup, external: AnalyzeGroup
) -> tuple[ToolReport, ...]:
    initialize_process_cancellation(cancellation)
    return analyze_groups(root, native, external, jobs=2)


def test_native_rules_wait_for_the_safe_fixes_while_tools_run(tmp_path: Path) -> None:
    cancellation = OverlapCancellation()
    tool_finished = Event()
    native_after_fixes: list[bool] = []

    def native() -> tuple[ToolReport, ...]:
        native_after_fixes.append(cancellation.fixes_applied.is_set())
        return (ToolReport("native", Completion.COMPLETE),)

    def external() -> tuple[ToolReport, ...]:
        tool_finished.set()
        return (ToolReport("external", Completion.COMPLETE),)

    with ThreadPoolExecutor(max_workers=1) as worker:
        analysis = worker.submit(_analyze_beside_fixes, cancellation, tmp_path, native, external)
        assert tool_finished.wait(timeout=30)
        assert native_after_fixes == []
        cancellation.fixes_applied.set()

        assert [report.name for report in analysis.result(timeout=30)] == ["native", "external"]
    assert native_after_fixes == [True]


def test_a_superseded_analysis_stops_waiting_for_the_safe_fixes(tmp_path: Path) -> None:
    cancellation = OverlapCancellation()
    analyzed: list[str] = []

    def native() -> tuple[ToolReport, ...]:
        analyzed.append("native")
        return ()

    with ThreadPoolExecutor(max_workers=1) as worker:
        analysis = worker.submit(_analyze_beside_fixes, cancellation, tmp_path, native, lambda: ())
        cancellation.set()

        with pytest.raises(ProcessCancelledError):
            analysis.result(timeout=30)
    assert analyzed == []


class _RecordedWaits(Event):
    def __init__(self) -> None:
        super().__init__()
        self.threads: set[int] = set()

    @override
    def wait(self, timeout: float | None = None) -> bool:
        self.threads.add(get_ident())
        return True


def test_ruff_waits_for_safe_fixes_while_basedpyright_and_typescript_start_early(tmp_path: Path) -> None:
    outputs = _typed_project(tmp_path)
    cancellation = OverlapCancellation()
    cancellation.fixes_applied = waits = _RecordedWaits()
    waited: dict[str, bool] = {}

    def execute(request: ProcessRequest) -> ProcessOutput:
        tool = _tool(request, outputs)
        waited[tool or "ruff"] = get_ident() in waits.threads
        return ProcessOutput(0, "[]" if tool is None else outputs[tool], "")

    def analyze() -> None:
        initialize_process_cancellation(cancellation)
        _typed_reports(tmp_path, execute, parallel=True)

    with ThreadPoolExecutor(max_workers=1) as worker:
        worker.submit(analyze).result(timeout=30)

    assert waited == {"ruff": True, "basedpyright": False, "oxlint": False, "oxfmt": False}


def _unused_helper_pyright_outputs(tmp_path: Path, test_file: Path) -> dict[str, str]:
    outputs = _typed_project(tmp_path)
    test_file.write_text("def _unused() -> int:\n    return 1\n", encoding="utf-8")
    outputs["basedpyright"] = (
        '{"generalDiagnostics": [{"file": '
        f'"{test_file.as_posix()}", "severity": "error", "message": "unused", '
        '"rule": "reportUnusedFunction", '
        '"range": {"start": {"line": 0, "character": 4}, "end": {"line": 0, "character": 11}}}], '
        '"summary": {"filesAnalyzed": 1}}'
    )
    return outputs


def test_basedpyright_helper_ast_parse_waits_for_safe_fixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    test_file = tmp_path / "test_helper.py"
    outputs = _unused_helper_pyright_outputs(tmp_path, test_file)
    cancellation, pyright_started, parsed_after_fixes = OverlapCancellation(), Event(), list[bool]()
    original_lines = external_module._private_helper_lines  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- observe the exact in-process AST parse boundary.

    def observed_lines(path: Path) -> frozenset[int] | None:
        parsed_after_fixes.append(cancellation.fixes_applied.is_set())
        return original_lines(path)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe when Python AST helper parsing runs relative to fixes_applied.
        external_module, "_private_helper_lines", observed_lines
    )

    def execute(request: ProcessRequest) -> ProcessOutput:
        tool = _tool(request, outputs)
        if tool == "basedpyright":
            pyright_started.set()
        return ProcessOutput(0, "[]" if tool is None else outputs[tool], "")

    def analyze() -> tuple[ToolReport, ...]:
        initialize_process_cancellation(cancellation)
        return analyze_external(
            (str(test_file),),
            root=tmp_path,
            trust="trusted",
            runner=RequestExecutor(execute, ProcessCapabilities(ToolResolution.PROVIDED)),
            capabilities=frozenset({"pyright"}),
            parallel=True,
        )

    with ThreadPoolExecutor(max_workers=1) as worker:
        future = worker.submit(analyze)
        assert pyright_started.wait(timeout=10)
        assert parsed_after_fixes == []
        cancellation.fixes_applied.set()
        reports = future.result(timeout=30)

    assert parsed_after_fixes == [True]
    assert [d.severity for r in reports for d in r.diagnostics] == [Severity.WARNING]


def test_oxfmt_overlaps_oxlint_without_reordering_reports(tmp_path: Path) -> None:
    outputs = _typed_project(tmp_path)
    started = Barrier(2, timeout=5)

    def execute(request: ProcessRequest) -> ProcessOutput:
        tool = _tool(request, outputs)
        if tool in {"oxlint", "oxfmt"}:
            started.wait()
        return ProcessOutput(0, "[]" if tool is None else outputs[tool], "")

    reports = analyze_external(
        (str(tmp_path / "app.ts"),),
        root=tmp_path,
        trust="trusted",
        runner=RequestExecutor(execute, ProcessCapabilities(ToolResolution.PROVIDED)),
        capabilities=frozenset({"typescript"}),
        parallel=True,
    )
    assert [report.name for report in reports] == ["oxlint", "oxfmt"]


def test_embedded_sql_waits_for_the_safe_fixes(tmp_path: Path) -> None:
    cancellation = OverlapCancellation()
    cancellation.fixes_applied = waits = _RecordedWaits()
    analyzed = Event()
    waited: list[bool] = []

    def analyze_sql(_root: Path, _files: Sequence[str], _adopted: Manifest | None) -> None:
        waited.append(get_ident() in waits.threads)
        analyzed.set()

    def native() -> tuple[ToolReport, ...]:
        assert analyzed.wait(timeout=30)
        return ()

    def analyze() -> None:
        initialize_process_cancellation(cancellation)
        api._grouped_analysis(  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- the SQL pass starts inside this private step.
            tmp_path,
            native,
            lambda: (),
            jobs=2,
            sql_pass=EmbeddedSQLPass(tmp_path, files=(), adopted=None, enabled=True, analyze=analyze_sql),
            policy=Policy.from_manifest(tmp_path, None),
            repository=None,
        )

    with ThreadPoolExecutor(max_workers=1) as worker:
        worker.submit(analyze).result(timeout=30)

    assert waited == [True]


def test_repository_group_overlaps_both_groups_and_reports_last(tmp_path: Path) -> None:
    started = Barrier(3, timeout=5)

    def group(name: str) -> AnalyzeGroup:
        def analyze() -> tuple[ToolReport, ...]:
            started.wait()
            return (ToolReport(name, Completion.COMPLETE),)

        return analyze

    reports = analyze_groups(tmp_path, group("native"), group("external"), jobs=2, repository=group("repo-standards"))
    assert [report.name for report in reports] == ["native", "external", "repo-standards"]


def test_fatal_group_failure_cancels_repository_group(tmp_path: Path) -> None:
    started = Barrier(3, timeout=5)
    stopped: list[bool] = []

    def native() -> tuple[ToolReport, ...]:
        started.wait()
        message = "native analysis stopped"
        raise LookupError(message)

    def cancelled() -> tuple[ToolReport, ...]:
        started.wait()
        cancellation = current_cancellation()
        assert cancellation is not None
        stopped.append(cancellation.wait(timeout=5))
        return ()

    with pytest.raises(LookupError, match="native analysis stopped"):
        analyze_groups(tmp_path, native, cancelled, jobs=2, repository=cancelled)

    assert stopped == [True, True]


def test_react_doctor_overlaps_source_tools_and_reports_last(tmp_path: Path) -> None:
    source = tmp_path / "fixture.sh"
    source.write_text("#!/bin/sh\nprintf fixture\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"dependencies": {"react": "19.2.8"}}', encoding="utf-8")
    started = Barrier(2, timeout=5)

    def execute(request: ProcessRequest) -> ProcessOutput:
        assert request.cancellation is not None
        if request.argv[1:] == ("--version",):
            started.wait()
            return ProcessOutput(0, "version: 0.12.0\n", "")
        if request.argv[0] == "shellcheck":
            return ProcessOutput(0, '{"comments": []}', "")
        started.wait()
        return ProcessOutput(0, '{"complete": true, "diagnostics": []}', "")

    def external() -> tuple[ToolReport, ...]:
        return analyze_external(
            (str(source),),
            root=tmp_path,
            trust="trusted",
            runner=RequestExecutor(execute, ProcessCapabilities()),
            capabilities=frozenset({"shellcheck", "react-doctor"}),
            include_react_doctor=True,
            force_react_doctor=True,
            parallel=True,
        )

    reports = analyze_groups(tmp_path, tuple, external, jobs=2)
    assert [(report.name, report.completion) for report in reports] == [
        ("shellcheck", Completion.COMPLETE),
        ("react-doctor", Completion.COMPLETE),
    ]


def _typed_project(root: Path) -> dict[str, str]:
    for name, text in {
        "app.ts": "export const value = 1;\n",
        "app.py": "value = 1\n",
        "tsconfig.json": "{}",
        "oxlint.config.mts": "export default {};\n",
        "oxfmt.config.mts": "export default {};\n",
        "pyproject.toml": "[tool.basedpyright]\n",
    }.items():
        (root / name).write_text(text, encoding="utf-8")
    (root / "node_modules/.bin").mkdir(parents=True)
    (root / "node_modules/.bin/tsgolint").touch(mode=0o755)
    return {
        "oxlint": '{"diagnostics": [], "number_of_files": 1}',
        "oxfmt": "",
        "basedpyright": '{"generalDiagnostics": [], "summary": {"filesAnalyzed": 1}}',
    }


def _tool(request: ProcessRequest, outputs: Mapping[str, str]) -> str | None:
    return next((name for part in request.argv if (name := Path(part).name) in outputs), None)


def _typed_reports(
    root: Path, execute: Callable[[ProcessRequest], ProcessOutput], *extra: str, parallel: bool
) -> tuple[ToolReport, ...]:
    reports = analyze_external(
        (str(root / "app.py"), str(root / "app.ts")),
        root=root,
        trust="trusted",
        runner=RequestExecutor(execute, ProcessCapabilities(ToolResolution.PROVIDED)),
        capabilities=frozenset({"typescript", "ruff", "pyright", *extra}),
        parallel=parallel,
    )
    return tuple(replace(report, duration_ms=None) for report in reports)


def test_python_tools_overlap_typescript_tools_without_reordering_reports(tmp_path: Path) -> None:
    outputs = _typed_project(tmp_path)
    started = Barrier(2, timeout=5)

    def execute(request: ProcessRequest) -> ProcessOutput:
        return ProcessOutput(0, "[]" if (tool := _tool(request, outputs)) is None else outputs[tool], "")

    def overlapping(request: ProcessRequest) -> ProcessOutput:
        if _tool(request, outputs) in {"oxlint", "basedpyright"}:
            started.wait()
        return execute(request)

    serial = _typed_reports(tmp_path, execute, parallel=False)
    assert {report.name for report in serial} >= set(outputs)
    assert all(report.completion is Completion.COMPLETE for report in serial), serial
    assert _typed_reports(tmp_path, overlapping, parallel=True) == serial


def test_whole_tree_tools_start_after_the_typescript_tools_removed_their_config(tmp_path: Path) -> None:
    outputs = _typed_project(tmp_path)
    quality_started = Event()
    overlapped: list[bool] = []

    def slow_typescript(request: ProcessRequest) -> ProcessOutput:
        tool = _tool(request, outputs)
        if tool == "oxfmt":
            overlapped.append(quality_started.wait(timeout=0.2))
        elif any("jscpd" in part for part in request.argv):
            quality_started.set()
        return ProcessOutput(0, "[]" if tool is None else outputs[tool], "")

    _typed_reports(tmp_path, slow_typescript, "jscpd", parallel=True)
    assert quality_started.is_set()
    assert overlapped == [False]


def test_one_job_completes_native_before_starting_external(tmp_path: Path) -> None:
    calls: list[str] = []

    def native() -> tuple[ToolReport, ...]:
        calls.append("native")
        return ()

    def external() -> tuple[ToolReport, ...]:
        assert calls == ["native"]
        calls.append("external")
        return ()

    assert analyze_groups(tmp_path, native, external, jobs=1) == ()
    assert calls == ["native", "external"]


@pytest.mark.parametrize("jobs", [1, 2])
def test_failed_group_preserves_completed_group_and_redacts_root(tmp_path: Path, jobs: int) -> None:
    successful = ToolReport("native", Completion.COMPLETE)

    def external() -> tuple[ToolReport, ...]:
        message = f"analyzer failed in {tmp_path}"
        raise RuntimeError(message)

    reports = analyze_groups(tmp_path, lambda: (successful,), external, jobs=jobs)
    report = report_from_tools(tmp_path, reports)
    assert report.completion is Completion.PARTIAL
    assert successful in report.tools
    assert str(tmp_path) not in report.issues[0].message


def test_same_analyzer_invocations_have_deterministic_report_order(tmp_path: Path) -> None:
    first = ToolReport("eslint", Completion.COMPLETE, invocation_id=InvocationId("a"))
    second = ToolReport("eslint", Completion.COMPLETE, invocation_id=InvocationId("b"))
    assert report_from_tools(tmp_path, [second, first]) == report_from_tools(tmp_path, [first, second])


@pytest.mark.parametrize(
    "jobs",
    [0, 3, True, False, 1.0, 2.0, "1", None, pytest.param([1], id="mutable-list")],
)
def test_invalid_worker_count_never_starts_analysis(tmp_path: Path, jobs: int) -> None:
    def unexpected() -> tuple[ToolReport, ...]:
        pytest.fail("invalid worker limit must be rejected before starting")

    with pytest.raises(ValueError, match="1 or 2"):
        analyze_groups(tmp_path, unexpected, unexpected, jobs=jobs)


@pytest.mark.parametrize("jobs", [1, 2])
def test_typed_groups_preserve_entire_reports_in_native_first_order(tmp_path: Path, jobs: int) -> None:
    native = ToolReport(
        "sarj-python-lint",
        Completion.COMPLETE,
        diagnostics=(Diagnostic("SARJ001", "native finding", Severity.ERROR, "python", Location("app.py")),),
        duration_ms=7,
        file_count=1,
    )
    external = ToolReport(
        "ruff",
        Completion.PARTIAL,
        diagnostics=(Diagnostic("F401", "external finding", Severity.ERROR, "ruff", Location("app.py")),),
        issues=(ExecutionIssue("ruff", "coverage-missing", "one input unavailable"),),
        invocation_id=InvocationId("ruff:project"),
        duration_ms=11,
        file_count=2,
    )

    actual = analyze_groups(tmp_path, _consumer_group(native), _consumer_group(external), jobs=jobs)

    assert actual == (native, external)
    assert report_from_tools(tmp_path, actual) == report_from_tools(tmp_path, (native, external))


@pytest.mark.parametrize("jobs", [1, 2])
@pytest.mark.parametrize("error", [OSError, TypeError, ValueError, RuntimeError])
def test_typed_native_failure_preserves_external_report(tmp_path: Path, jobs: int, error: type[Exception]) -> None:
    successful = ToolReport("ruff", Completion.COMPLETE, file_count=1)

    def native() -> tuple[ToolReport, ...]:
        message = f"failed in {tmp_path}"
        raise error(message)

    reports = analyze_groups(tmp_path, native, lambda: (successful,), jobs=jobs)

    assert reports == (
        ToolReport(
            "native",
            Completion.FAILED,
            issues=(ExecutionIssue("native", "execution-failure", f"{error.__name__}: failed in ."),),
        ),
        successful,
    )
    assert type(reports[0].name) is str


@pytest.mark.parametrize("jobs", [1, 2])
def test_cancelled_nested_analysis_never_dispatches_callbacks_and_does_not_leak(tmp_path: Path, jobs: int) -> None:
    cancellation = Event()
    cancellation.set()

    def unexpected() -> tuple[ToolReport, ...]:
        pytest.fail("cancelled analysis must not enter a new adapter")

    with ThreadPoolExecutor(
        max_workers=1,
        initializer=initialize_process_cancellation,
        initargs=(cancellation,),
    ) as workers:
        result = workers.submit(analyze_groups, tmp_path, unexpected, unexpected, jobs=jobs)
        with pytest.raises(ProcessCancelledError):
            result.result(timeout=5)
    successful = ToolReport("native", Completion.COMPLETE)
    assert analyze_groups(tmp_path, _consumer_group(successful), lambda: (), jobs=jobs) == (successful,)


@pytest.mark.parametrize("failure_kind", ["native", "external"])
@pytest.mark.parametrize("failure_type", [LookupError, AssertionError])
@pytest.mark.parametrize("cleanup_type", [ProcessCancelledError, LookupError, RuntimeError])
def test_unexpected_worker_failure_cancels_peer_and_retains_cleanup_details(
    tmp_path: Path, failure_kind: str, failure_type: type[Exception], cleanup_type: type[BaseException]
) -> None:
    peer_started = Event()
    peer_finished = Event()
    original = failure_type("unexpected analyzer failure")
    original.add_note("original worker note")

    def failing() -> tuple[ToolReport, ...]:
        assert peer_started.wait(timeout=5)
        raise original

    def peer() -> tuple[ToolReport, ...]:
        cancellation = current_cancellation()
        assert cancellation is not None
        peer_started.set()
        assert cancellation.wait(timeout=5)
        failure = cleanup_type("cancelled peer cleanup")
        failure.add_note("owned peer cleanup witness")
        peer_finished.set()
        raise failure

    native, external = (failing, peer) if failure_kind == "native" else (peer, failing)
    with pytest.raises(failure_type) as observed:
        analyze_groups(tmp_path, native, external, jobs=2)
    assert observed.value is original
    assert peer_finished.is_set()
    assert original.__notes__[0] == "original worker note"
    peer_kind = "external" if failure_kind == "native" else "native"
    assert f"{peer_kind} worker: owned peer cleanup witness" in original.__notes__
    if cleanup_type is not ProcessCancelledError:
        assert f"{peer_kind} worker: {cleanup_type.__name__}: cancelled peer cleanup" in original.__notes__
    assert original.__cause__ is None
    successful = ToolReport("native", Completion.COMPLETE)
    assert analyze_groups(tmp_path, _consumer_group(successful), lambda: (), jobs=2) == (successful,)


@pytest.mark.parametrize("interruption_type", [KeyboardInterrupt, SystemExit])
def test_caller_interruption_retains_actual_worker_cleanup_notes(
    tmp_path: Path, interruption_type: type[BaseException]
) -> None:
    worker_started = Event()
    original = interruption_type("caller interruption")
    original.add_note("original caller note")

    def native() -> tuple[ToolReport, ...]:
        assert worker_started.wait(timeout=5)
        raise original

    def external() -> tuple[ToolReport, ...]:
        worker_started.set()
        cancellation = current_cancellation()
        assert cancellation is not None
        assert cancellation.wait(timeout=5)
        failure = ProcessCancelledError("analysis process cancelled")
        failure.add_note("analyzer process cleanup failed: owned wait failure")
        raise failure

    with pytest.raises(interruption_type) as observed:
        analyze_groups(tmp_path, native, external, jobs=2)
    assert observed.value is original
    assert original.__notes__ == [
        "original caller note",
        "external worker: analyzer process cleanup failed: owned wait failure",
    ]
    assert original.__cause__ is None


@pytest.mark.parametrize("interruption_type", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("replacement_type", [RuntimeError, LookupError])
def test_caller_interruption_retains_replacement_worker_failure_and_its_cause(
    tmp_path: Path, interruption_type: type[BaseException], replacement_type: type[Exception]
) -> None:
    worker_started = Event()
    original = interruption_type("caller interruption")

    def native() -> tuple[ToolReport, ...]:
        assert worker_started.wait(timeout=5)
        raise original

    def external() -> tuple[ToolReport, ...]:
        worker_started.set()
        cancellation = current_cancellation()
        assert cancellation is not None
        assert cancellation.wait(timeout=5)
        cancelled = ProcessCancelledError("analysis process cancelled")
        cancelled.add_note("analyzer stream cleanup failed: owned drain failure")
        message = "replacement cleanup failure"
        raise replacement_type(message) from cancelled

    with pytest.raises(interruption_type) as observed:
        analyze_groups(tmp_path, native, external, jobs=2)
    assert observed.value is original
    assert any(f"{replacement_type.__name__}: replacement cleanup failure" in note for note in original.__notes__)
    assert any("owned drain failure" in note for note in original.__notes__)
    assert original.__cause__ is None


@pytest.mark.parametrize("interruption_type", [KeyboardInterrupt, SystemExit])
def test_unformattable_worker_failure_cannot_replace_caller_interruption(
    tmp_path: Path, interruption_type: type[BaseException]
) -> None:
    class UnformattableWorkerError(LookupError):
        @override
        def __str__(self) -> str:
            message = "worker detail formatting failed"
            raise RuntimeError(message)

    worker_started = Event()
    original = interruption_type("caller interruption")

    def native() -> tuple[ToolReport, ...]:
        assert worker_started.wait(timeout=5)
        raise original

    def external() -> tuple[ToolReport, ...]:
        worker_started.set()
        cancellation = current_cancellation()
        assert cancellation is not None
        assert cancellation.wait(timeout=5)
        raise UnformattableWorkerError

    with pytest.raises(interruption_type) as observed:
        analyze_groups(tmp_path, native, external, jobs=2)
    assert observed.value is original
    assert any("cleanup remains unconfirmed" in note for note in original.__notes__)
    assert original.__cause__ is None


@pytest.mark.parametrize("interruption_type", [KeyboardInterrupt, SystemExit])
def test_first_caller_interrupt_during_failure_join_cancels_the_running_peer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interruption_type: type[BaseException]
) -> None:
    original = interruption_type("caller interrupted the failure join")
    worker_started = Event()
    native_failure = LookupError("native failed before caller interruption")

    class InterruptedFirstJoin(ThreadPoolExecutor):
        interrupted: bool = False

        @override
        def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
            if not self.interrupted:
                self.interrupted = True
                raise original
            super().shutdown(wait=wait, cancel_futures=cancel_futures)

    def native() -> tuple[ToolReport, ...]:
        assert worker_started.wait(timeout=5)
        raise native_failure

    def external() -> tuple[ToolReport, ...]:
        worker_started.set()
        cancellation = current_cancellation()
        assert cancellation is not None
        assert cancellation.wait(timeout=5)
        failure = ProcessCancelledError("analysis process cancelled")
        failure.add_note("analyzer stream cleanup failed: first-join interruption witness")
        raise failure

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- interrupt the first real executor shutdown; preserve actual workers and subsequent join.
        scheduling, "ThreadPoolExecutor", InterruptedFirstJoin
    )
    with pytest.raises(interruption_type) as observed:
        analyze_groups(tmp_path, native, external, jobs=2)
    assert observed.value is original
    assert original.__context__ is native_failure
    assert any("LookupError: native failed before caller interruption" in note for note in original.__notes__)
    assert any("first-join interruption witness" in note for note in original.__notes__)
