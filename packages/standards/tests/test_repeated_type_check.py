from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Final

import pytest

from sarj_standards.libs.diagnostics import Completion, TrustMode
from sarj_standards.libs.linting.external import analyze_external
from sarj_standards.libs.linting.process import ProcessCapabilities, ProcessOutput, ProcessRequest, ToolResolution


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_standards.libs.diagnostics import ToolReport


_KILLED: Final = ProcessOutput(247, "", "")
_CLEAN: Final = ProcessOutput(0, '{"generalDiagnostics": []}', "")


class _Machine:
    capabilities = ProcessCapabilities(ToolResolution.PROVIDED)

    def __init__(self, **answers: list[ProcessOutput]) -> None:
        self._answers = answers
        self.runs: list[str] = []
        self.type_check_was_killed = threading.Event()

    def run(self, request: ProcessRequest) -> ProcessOutput:
        if "basedpyright" not in request.argv[0]:
            assert self.type_check_was_killed.wait(timeout=30)
            self.runs.append("other tool")
            return ProcessOutput(0, "[]", "")
        project = request.cwd.name
        self.runs.append(project)
        answer = self._answers[project].pop(0)
        if answer.returncode not in {0, 1}:
            self.type_check_was_killed.set()
        return answer


def _violation(path: Path) -> ProcessOutput:
    position = {"line": 0, "character": 0}
    finding = {
        "file": str(path),
        "severity": "error",
        "message": 'Type "str" is not assignable to "int"',
        "rule": "reportAssignmentType",
        "range": {"start": position, "end": position},
    }
    return ProcessOutput(1, json.dumps({"generalDiagnostics": [finding]}), "")


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    for name in ("first", "second"):
        project = tmp_path / name
        project.mkdir()
        (project / "pyrightconfig.json").write_text("{}", encoding="utf-8")
        (project / "app.py").write_text("VALUE: int = 'x'\n", encoding="utf-8")
    return tmp_path


def _type_checks(repository: Path, machine: _Machine, *, parallel: bool = False) -> dict[str, ToolReport]:
    capabilities = frozenset({"pyright", "ruff"}) if parallel else frozenset({"pyright"})
    reports = analyze_external(
        [str(repository / name / "app.py") for name in ("first", "second")],
        root=repository,
        trust=TrustMode.TRUSTED,
        capabilities=capabilities,
        runner=machine,
        parallel=parallel,
    )
    return {str(report.invocation_id): report for report in reports if report.name == "basedpyright"}


@pytest.mark.parametrize("exit_code", [247, 137, -9])
def test_a_killed_type_check_runs_once_more_and_still_reports_the_violation(repository: Path, exit_code: int) -> None:
    violation = _violation(repository / "first/app.py")
    machine = _Machine(first=[ProcessOutput(exit_code, "", ""), violation], second=[_CLEAN])

    reports = _type_checks(repository, machine)

    first = reports["basedpyright:first"]
    assert (first.completion, first.issues) == (Completion.COMPLETE, ())
    assert [item.rule_id for item in first.diagnostics] == ["reportAssignmentType"]
    assert reports["basedpyright:second"].completion is Completion.COMPLETE
    assert machine.runs == ["first", "second", "first"]


def test_a_type_check_killed_twice_stays_unfinished_and_says_why(repository: Path) -> None:
    machine = _Machine(first=[_KILLED, _KILLED], second=[_CLEAN])

    report = _type_checks(repository, machine)["basedpyright:first"]

    [issue] = report.issues
    assert (report.completion, issue.kind, issue.exit_code) == (Completion.FAILED, "killed", 247)
    assert "were not judged" in issue.message
    assert machine.runs == ["first", "second", "first"]


def test_a_repeat_that_fails_otherwise_names_both_causes(repository: Path) -> None:
    machine = _Machine(first=[_KILLED, ProcessOutput(3, "", "bad settings")], second=[_CLEAN])

    report = _type_checks(repository, machine)["basedpyright:first"]

    assert report.completion is Completion.FAILED
    assert [issue.kind for issue in report.issues] == ["killed", "tool-failure"]


@pytest.mark.parametrize("exit_code", [2, 3, -6, 250])
def test_a_type_checker_that_fails_by_itself_is_not_run_again(repository: Path, exit_code: int) -> None:
    machine = _Machine(first=[ProcessOutput(exit_code, "", "")], second=[_CLEAN])

    report = _type_checks(repository, machine)["basedpyright:first"]

    assert (report.completion, [issue.kind for issue in report.issues]) == (Completion.FAILED, ["tool-failure"])
    assert machine.runs == ["first", "second"]


def test_the_repeat_waits_until_the_other_tools_are_done(repository: Path) -> None:
    machine = _Machine(first=[_KILLED, _CLEAN], second=[_KILLED, _CLEAN])

    reports = _type_checks(repository, machine, parallel=True)

    assert {report.completion for report in reports.values()} == {Completion.COMPLETE}
    assert "other tool" in machine.runs
    assert machine.runs[-2:] == ["first", "second"]
