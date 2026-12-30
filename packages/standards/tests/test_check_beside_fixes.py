from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from sarj_standards.api import Standards
import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption import lifecycle
from sarj_standards.libs.diagnostics import AnalysisReport, Completion, ExecutionIssue, ToolReport
from sarj_standards.libs.linting import autofix, repository_process
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.staged_git import index_after_staging, staged_environment


_LINTER = "Oxlint (fixture: .)"
_WRITE_SAME_BYTES = "from pathlib import Path; p = Path('module.py'); s = p.read_bytes(); p.write_bytes(s)"
_WRITE_NEW_BYTES = "from pathlib import Path; Path('module.py').write_text('value = 2\\n')"


@dataclass(frozen=True, slots=True)
class _Planned:
    label: str
    script: str


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True, env={})
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n'
    )
    assert cli.main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    subprocess.run(("git", "add", "--all"), cwd=tmp_path, check=True, env={})
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
    subprocess.run(("git", *identity, "commit", "-qm", "fixture"), cwd=tmp_path, check=True, env={})
    (tmp_path / "requirements-pending.in").write_text("pytz==2026.1\n")
    (tmp_path / "module.py").write_text("value = 1\n")
    subprocess.run(("git", "add", "--all"), cwd=tmp_path, check=True, env={})
    return tmp_path


def _plan_commands(monkeypatch: pytest.MonkeyPatch, *planned: _Planned) -> None:
    def commands(root: Path, _paths: Iterable[str], **_options: bool | frozenset[str]) -> list[lifecycle.Command]:
        return [lifecycle.Command(item.label, (sys.executable, "-c", item.script), root) for item in planned]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- plan real child processes in place of the repository's fixers.
        lifecycle, "selected_format_commands", commands
    )


def _record_analysis(
    monkeypatch: pytest.MonkeyPatch,
    *,
    crash: bool = False,
    only_beside: bool = False,
    oxlint: ToolReport | None = None,
) -> list[bool]:
    beside_fixes: list[bool] = []
    analyze = Standards.analyze

    def recorded(self: Standards, *arguments: Sequence[str], **options: bool) -> AnalysisReport:
        beside_fixes.append(threading.current_thread() is not threading.main_thread())
        if crash and (beside_fixes[-1] or not only_beside):
            message = "source changed while it was read"
            raise RuntimeError(message)
        report = analyze(self, *arguments, **options)
        if oxlint is None or not beside_fixes[-1]:
            return report
        return AnalysisReport.from_tools(report.root, (*report.tools, oxlint), coverage=report.coverage)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- record the real analyses of one staged check.
        Standards, "analyze", recorded
    )
    return beside_fixes


@pytest.mark.parametrize(
    ("planned", "analyses"),
    [
        pytest.param([_Planned(_LINTER, "")], [True], id="oxlint-writes-nothing"),
        pytest.param([_Planned(_LINTER, _WRITE_SAME_BYTES)], [True, False], id="oxlint-writes-the-same-bytes"),
        pytest.param([_Planned("Ruff format", "")], [True], id="ruff-writes-nothing"),
        pytest.param([_Planned("Ruff format", _WRITE_SAME_BYTES)], [True, False], id="ruff-writes-the-same-bytes"),
    ],
)
def test_staged_check_reuses_only_an_analysis_that_no_fix_disturbed(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    planned: list[_Planned],
    analyses: list[bool],
) -> None:
    _plan_commands(monkeypatch, *planned)
    recorded = _record_analysis(monkeypatch)
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    assert recorded == analyses
    assert capsys.readouterr().out.count("LIB008") == 1


@pytest.mark.parametrize(
    ("planned", "analyses"),
    [
        pytest.param([_Planned(_LINTER, _WRITE_NEW_BYTES)], [True, False], id="oxlint-changes-a-file"),
        pytest.param(
            [_Planned("Ruff format", _WRITE_NEW_BYTES), _Planned(_LINTER, "")], [True, False], id="ruff-changes-a-file"
        ),
    ],
)
def test_a_changed_file_needs_review_whatever_the_parallel_analysis_did(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    planned: list[_Planned],
    analyses: list[bool],
) -> None:
    _plan_commands(monkeypatch, *planned)
    recorded = _record_analysis(monkeypatch, crash=True, only_beside=True)
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    assert recorded == analyses
    output = capsys.readouterr()
    assert "Safe fixes applied." in output.err
    assert "module.py" in output.err
    assert output.out.count("LIB008") == 1


def test_the_check_starts_after_the_native_fixes_when_terraform_is_staged(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repository / "main.tf").write_text("locals {\n  value = 1\n}\n")
    _write_oxlint_project(repository, suppressed="module.ts", staged=("module.ts",))
    _plan_commands(monkeypatch)
    recorded = _record_analysis(monkeypatch)
    before_native_fixes: list[int] = []
    apply = autofix.apply_native_fixes

    def observed(
        root: Path, paths: Sequence[str], *, policy: Policy | None = None, staged: bool = False, terraform: bool = False
    ) -> autofix.NativeFixes:
        before_native_fixes.append(len(recorded))
        return apply(root, paths, policy=policy, staged=staged, terraform=terraform)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe the real fixers' order against the analysis.
        autofix, "apply_native_fixes", observed
    )

    cli.main(["--root", str(repository), "check", "--staged", "--fix", "--trust-repository-code"])

    assert before_native_fixes == [0]
    assert recorded[0]


def test_a_native_fix_discards_the_analysis_that_started_before_it(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "module.py").write_text("from __future__ import annotations\n\n\nvalue = 1\n")
    _write_oxlint_project(repository, suppressed="module.ts", staged=("module.ts",))
    _plan_commands(monkeypatch)
    recorded = _record_analysis(monkeypatch)
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix", "--trust-repository-code"]) == 1

    assert recorded == [True, False]
    output = capsys.readouterr()
    assert _git(repository, "diff", "--name-only") == "module.py\n"
    assert "Safe fixes applied." in output.err
    assert output.out.count("LIB008") == 1


@pytest.mark.parametrize(
    ("label", "analyses"),
    [pytest.param(_LINTER, [True, False], id="oxlint-fix-ran"), pytest.param("oxfmt", [True], id="no-oxlint-fix")],
)
def test_an_oxlint_failure_is_checked_again_only_after_an_oxlint_fix(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    label: str,
    analyses: list[bool],
) -> None:
    issue = ExecutionIssue("oxlint", "tool-failure", "half-written ledger")
    _plan_commands(monkeypatch, _Planned(label, ""))
    recorded = _record_analysis(monkeypatch, oxlint=ToolReport("oxlint", Completion.FAILED, issues=(issue,)))
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) != 0

    assert recorded == analyses
    assert ("half-written ledger" in capsys.readouterr().out) is (label != _LINTER)


@pytest.mark.parametrize(
    ("suppressed", "staged", "analyses"),
    [
        pytest.param("module.ts", ("module.ts", "clean.ts"), [False], id="oxlint-fixes-another-staged-file"),
        pytest.param("module.ts", ("module.ts",), [True], id="oxlint-fixes-nothing"),
        pytest.param("other.ts", ("module.ts",), [True], id="other-file"),
    ],
)
def test_a_staged_file_in_the_oxlint_ledger_is_not_checked_while_oxlint_writes_the_ledger(
    repository: Path, monkeypatch: pytest.MonkeyPatch, suppressed: str, staged: tuple[str, ...], analyses: list[bool]
) -> None:
    _write_oxlint_project(repository, suppressed=suppressed, staged=staged)
    _plan_commands(monkeypatch, _Planned(_LINTER, ""))
    recorded = _record_analysis(monkeypatch)

    cli.main(["--root", str(repository), "check", "--staged", "--fix", "--trust-repository-code"])

    assert recorded == analyses


def test_a_crash_of_an_undisturbed_analysis_is_not_hidden(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _plan_commands(monkeypatch, _Planned(_LINTER, ""))
    recorded = _record_analysis(monkeypatch, crash=True)

    with pytest.raises(RuntimeError, match="source changed while it was read"):
        cli.main(["--root", str(repository), "check", "--staged", "--fix"])

    assert recorded == [True, False]


def _write_oxlint_project(root: Path, *, suppressed: str, staged: Iterable[str]) -> None:
    (root / "package.json").write_text('{"name": "fixture", "private": true}')
    (root / ".oxlintrc.json").write_text("{}")
    for name in staged:
        (root / name).write_text("export const value = 1;\n")
    (root / "oxlint-suppressions.json").write_text(json.dumps({suppressed: {"no-debugger": {"count": 1}}}))
    _git(root, "add", "--all")


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(("git", *arguments), cwd=root, check=True, capture_output=True, text=True, env={}).stdout


@pytest.mark.parametrize("hook_index", [False, True])
def test_findings_after_a_fix_are_reported_without_staging_the_fix(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, hook_index: bool
) -> None:
    if hook_index:
        monkeypatch.setenv("GIT_INDEX_FILE", str(repository / ".git/index"))
    selected = staged_environment(repository)
    staged = _git(repository, "ls-files", "--stage")
    _plan_commands(monkeypatch, _Planned("Ruff format", _WRITE_NEW_BYTES))
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    output = capsys.readouterr()
    assert output.out.count("LIB008") == 1
    assert "the fixes left the findings above" in output.out
    assert "Safe fixes applied." in output.err
    assert _git(repository, "ls-files", "--stage") == staged
    assert staged_environment(repository) == selected
    assert not list((repository / ".git").glob("index-*"))


def test_a_fix_that_moves_an_accepted_finding_does_not_bring_it_back(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    accepted = "def read(items: list[int] = []) -> list[int]:\n    return items\n"
    (repository / "requirements-pending.in").unlink()
    (repository / "module.py").write_text(accepted)
    with (repository / ".sarj-standards.toml").open("a") as adopted:
        adopted.write('\n[baseline]\ndiagnostics = "diagnostic-baseline.json"\n')
    assert cli.main(["--root", str(repository), "baseline", "update"]) == 0
    _git(repository, "add", "--all")
    _git(repository, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "accepted")
    (repository / "module.py").write_text(f"import json\nimport re\n\n{accepted}")
    _git(repository, "add", "--all")
    _plan_commands(
        monkeypatch,
        _Planned(
            "Ruff format",
            f"from pathlib import Path; Path('module.py').write_text({accepted + chr(10) * 2 + 'LIMIT = 1' + chr(10)!r})",
        ),
    )
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    assert ": error " not in capsys.readouterr().out


def test_a_file_another_hook_rewrites_during_the_check_is_not_judged(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _plan_commands(monkeypatch, _Planned("Ruff format", _WRITE_NEW_BYTES))
    analyze = Standards.analyze

    def rewritten(self: Standards, *arguments: Sequence[str], **options: bool) -> AnalysisReport:
        report = analyze(self, *arguments, **options)
        (repository / "module.py").write_text("value = 1\n")
        return report

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- another hook rewrites the fixed file while the real analysis runs.
        Standards, "analyze", rewritten
    )
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    output = capsys.readouterr()
    assert "LIB008" not in output.out
    assert "the fixed files were not checked" in output.err
    assert "Safe fixes applied." in output.err


def test_the_copied_index_holds_a_fix_of_the_same_size_and_second(repository: Path) -> None:
    module = repository / "module.py"
    second = 1_700_000_000
    os.utime(module, (second, second))
    _git(repository, "update-index", "--refresh")
    module.write_text("value = 2\n")
    os.utime(module, (second, second))
    os.utime(repository / ".git/index", (second, second))

    with index_after_staging(repository.resolve(), [module.resolve()]):
        copy = staged_environment(repository)["GIT_INDEX_FILE"]
        staged = subprocess.run(
            ("git", "show", ":module.py"), cwd=repository, check=True, capture_output=True, env={"GIT_INDEX_FILE": copy}
        ).stdout

    assert staged == b"value = 2\n"


@pytest.mark.parametrize(("age_limit", "kept"), [(-60, False), (86_400, True)])
def test_only_an_old_index_copy_of_a_killed_check_is_removed(repository: Path, *, age_limit: int, kept: bool) -> None:
    abandoned = repository / ".git/index-after-fixes-killed"
    abandoned.write_bytes(b"")

    with index_after_staging(
        repository.resolve(), [(repository / "module.py").resolve()], abandoned_after_seconds=age_limit
    ):
        assert abandoned.exists() is kept


def test_a_serial_check_after_fixes_starts_no_second_process(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(_root: Path) -> None:
        pytest.fail("a serial check started a process")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- fail if the serial check starts the parallel repository process.
        repository_process, "started", refuse
    )
    _plan_commands(monkeypatch, _Planned("Ruff format", _WRITE_NEW_BYTES))
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix", "--jobs", "1"]) == 1
    assert capsys.readouterr().out.count("LIB008") == 1


def test_python_only_staged_check_starts_analysis_before_native_fixes(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _plan_commands(monkeypatch)
    analysis_started = threading.Event()
    recorded: list[bool] = []
    analyze = Standards.analyze

    def observed_analyze(self: Standards, *arguments: Sequence[str], **options: bool) -> AnalysisReport:
        recorded.append(threading.current_thread() is not threading.main_thread())
        analysis_started.set()
        return analyze(self, *arguments, **options)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- signal when background analysis enters alongside native fixes.
        Standards, "analyze", observed_analyze
    )
    started_before_native_fixes: list[bool] = []
    apply = autofix.apply_native_fixes

    def observed(
        root: Path, paths: Sequence[str], *, policy: Policy | None = None, staged: bool = False, terraform: bool = False
    ) -> autofix.NativeFixes:
        started_before_native_fixes.append(analysis_started.wait(timeout=10))
        return apply(root, paths, policy=policy, staged=staged, terraform=terraform)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe the real fixers' order against early Python overlap.
        autofix, "apply_native_fixes", observed
    )

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    assert started_before_native_fixes == [True]
    assert recorded == [True]


def test_native_fix_cancels_early_analysis_before_external_formatters(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repository / "module.py").write_text("from __future__ import annotations\n\n\nvalue = 1\n")
    _git(repository, "add", "module.py")
    cancelled_before_format: list[bool] = []
    observed_cancel: list[object] = []

    class _RecordingOverlap(cli._CheckBesideFixes):  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify cancellation happens before _execute_all runs.
        def cancel(self) -> None:
            observed_cancel.append(True)
            super().cancel()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- wrap the real overlap controller to observe early cancel timing.
        cli, "_CheckBesideFixes", _RecordingOverlap
    )
    execute_all = autofix._execute_all  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- verify cancel precedes external formatters.

    def observed_execute(
        commands: Sequence[lifecycle.Command], *, machine_output: bool, past_missing_tools: bool
    ) -> autofix.FixResult:
        cancelled_before_format.append(bool(observed_cancel))
        return execute_all(commands, machine_output=machine_output, past_missing_tools=past_missing_tools)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- record whether cancel ran before external formatters started.
        autofix, "_execute_all", observed_execute
    )
    _plan_commands(monkeypatch)

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    assert cancelled_before_format == [True]
