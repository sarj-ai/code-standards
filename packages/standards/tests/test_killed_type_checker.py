from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from sarj_standards.libs.diagnostics import Completion, TrustMode
from sarj_standards.libs.linting import oxlint
from sarj_standards.libs.linting.external import analyze_external
from sarj_standards.libs.linting.process import ProcessOutput
from tests.oxlint_project import MODULES, project


if TYPE_CHECKING:
    from sarj_standards.libs.diagnostics import ToolReport


_NODE_STACK: Final = (
    "Error: Command failed: tsgolint headless\n    at execFileSync {\n  status: null,\n  signal: 'SIGKILL',\n}\n"
)
_VIOLATIONS: Final = {"src/a.ts": "export const n: number = 'x';\nPromise.resolve(1);\ndebugger;\n"}
_VIOLATED: Final = {"tsc/TS2322", "typescript/no-floating-promises", "no-debugger"}


def _with_type_checker(root: Path, script: str) -> None:
    binaries = root / "node_modules/.bin"
    linked = tuple(binaries.iterdir())
    binaries.unlink()
    binaries.mkdir()
    for entry in linked:
        if entry.name != "tsgolint":
            (binaries / entry.name).symlink_to(MODULES / ".bin" / entry.name)
    wrapper = binaries / "tsgolint"
    wrapper.write_text(f"#!/bin/sh\necho run >> '{root / 'runs'}'\n{script}\n", encoding="utf-8")
    wrapper.chmod(0o755)


def _oxlint_report(root: Path) -> ToolReport:
    reports = analyze_external(
        [str(root / "src/a.ts")], root=root, trust=TrustMode.TRUSTED, capabilities=frozenset({"typescript"})
    )
    [report] = [item for item in reports if item.name == "oxlint"]
    return report


def _runs(root: Path) -> int:
    return len((root / "runs").read_text(encoding="utf-8").splitlines())


@pytest.mark.skipif(os.name == "nt", reason="needs SIGKILL and a shell script")
def test_a_type_checker_killed_once_runs_again_and_still_reports_every_violation(tmp_path: Path) -> None:
    root = project(tmp_path / "repo", _VIOLATIONS)
    real = MODULES / ".bin/tsgolint"
    _with_type_checker(root, f"[ \"$(wc -l < '{root / 'runs'}')\" -gt 1 ] || kill -9 $$\nexec '{real}' \"$@\"")

    report = _oxlint_report(root)

    assert (report.completion, report.issues, _runs(root)) == (Completion.COMPLETE, (), 2)
    assert {item.rule_id for item in report.diagnostics} == _VIOLATED


@pytest.mark.skipif(os.name == "nt", reason="needs SIGKILL and a shell script")
def test_a_type_checker_killed_twice_stays_unfinished_and_says_why(tmp_path: Path) -> None:
    root = project(tmp_path / "repo", _VIOLATIONS)
    _with_type_checker(root, "kill -9 $$")

    report = _oxlint_report(root)

    [issue] = report.issues
    assert (report.completion, issue.kind, _runs(root)) == (Completion.FAILED, "killed", 2)
    assert "type checker (tsgolint) was killed by SIGKILL" in issue.message
    assert "were not judged" in issue.message


@pytest.mark.skipif(os.name == "nt", reason="needs a shell script")
def test_a_type_checker_that_crashes_is_not_run_again(tmp_path: Path) -> None:
    root = project(tmp_path / "repo", _VIOLATIONS)
    _with_type_checker(root, "exit 2")

    report = _oxlint_report(root)

    assert (report.completion, _runs(root)) == (Completion.FAILED, 1)
    assert [issue.kind for issue in report.issues] == ["protocol-mismatch"]


@pytest.mark.parametrize(
    "output",
    [
        ProcessOutput(1, 'Error running tsgolint: "exit status: exit status: 1"\n', _NODE_STACK),
        ProcessOutput(1, 'Error running type-aware linter: "exit status: exit status: 1"\n', _NODE_STACK),
        ProcessOutput(1, 'Error running type-aware linter: "exit status: signal: 9 (SIGKILL)"\n', ""),
        ProcessOutput(-9, "", ""),
        ProcessOutput(137, "", ""),
    ],
)
def test_every_known_form_of_a_kill_is_recognised(tmp_path: Path, output: ProcessOutput) -> None:
    result = oxlint.read_oxlint(output, root=tmp_path, cwd=tmp_path, selected=False)

    assert [issue.kind for issue in result.issues] == ["killed"]


@pytest.mark.parametrize(
    "output",
    [
        ProcessOutput(1, 'Error running tsgolint: "exit status: exit status: 1, unknown rule: x"\n', ""),
        ProcessOutput(1, "unexpected banner\n", _NODE_STACK),
        ProcessOutput(2, "", _NODE_STACK),
    ],
)
def test_other_failures_are_not_called_a_kill(tmp_path: Path, output: ProcessOutput) -> None:
    result = oxlint.read_oxlint(output, root=tmp_path, cwd=tmp_path, selected=False)

    assert result.issues
    assert "killed" not in {issue.kind for issue in result.issues}
