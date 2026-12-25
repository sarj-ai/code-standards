from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
import json
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from sarj_standards.api import Standards
import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption import lifecycle
from sarj_standards.libs.diagnostics import AnalysisReport, Completion, ExecutionIssue, ToolReport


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
    monkeypatch: pytest.MonkeyPatch, *, crash: bool = False, oxlint: ToolReport | None = None
) -> list[bool]:
    beside_fixes: list[bool] = []
    analyze = Standards.analyze

    def recorded(self: Standards, *arguments: Sequence[str], **options: bool) -> AnalysisReport:
        beside_fixes.append(threading.current_thread() is not threading.main_thread())
        if crash:
            message = "source changed while it was read"
            raise RuntimeError(message)
        report = analyze(self, *arguments, **options)
        return replace(report, tools=(*report.tools, oxlint)) if oxlint is not None and beside_fixes[-1] else report

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- record the real analyses of one staged check.
        Standards, "analyze", recorded
    )
    return beside_fixes


@pytest.mark.parametrize(
    ("planned", "analyses"),
    [
        pytest.param([_Planned(_LINTER, "")], [True], id="oxlint-writes-nothing"),
        pytest.param([_Planned(_LINTER, _WRITE_SAME_BYTES)], [True, False], id="oxlint-writes-the-same-bytes"),
        pytest.param([_Planned("Ruff format", "")], [False], id="no-oxlint"),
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
        pytest.param([_Planned(_LINTER, _WRITE_NEW_BYTES)], [True], id="oxlint-changes-a-file"),
        pytest.param(
            [_Planned("Ruff format", _WRITE_NEW_BYTES), _Planned(_LINTER, "")], [], id="ruff-changed-a-file-before"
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
    recorded = _record_analysis(monkeypatch, crash=True)
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    assert recorded == analyses
    assert "Safe fixes applied." in capsys.readouterr().err


def test_an_oxlint_failure_from_beside_the_fix_is_checked_again(
    repository: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    issue = ExecutionIssue("oxlint", "tool-failure", "half-written ledger")
    _plan_commands(monkeypatch, _Planned(_LINTER, ""))
    recorded = _record_analysis(monkeypatch, oxlint=ToolReport("oxlint", Completion.FAILED, issues=(issue,)))
    capsys.readouterr()

    assert cli.main(["--root", str(repository), "check", "--staged", "--fix"]) == 1

    assert recorded == [True, False]
    assert "half-written ledger" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("suppressed", "analyses"),
    [
        pytest.param("module.ts", [False], id="staged-file"),
        pytest.param("other.ts", [True], id="other-file"),
    ],
)
def test_a_staged_file_in_the_oxlint_ledger_is_not_checked_while_oxlint_writes_the_ledger(
    repository: Path, monkeypatch: pytest.MonkeyPatch, suppressed: str, analyses: list[bool]
) -> None:
    (repository / "package.json").write_text('{"name": "fixture", "private": true}')
    (repository / ".oxlintrc.json").write_text("{}")
    (repository / "module.ts").write_text("export const value = 1;\n")
    (repository / "oxlint-suppressions.json").write_text(json.dumps({suppressed: {"no-debugger": {"count": 1}}}))
    subprocess.run(("git", "add", "--all"), cwd=repository, check=True, env={})
    _plan_commands(monkeypatch, _Planned(_LINTER, ""))
    recorded = _record_analysis(monkeypatch)

    cli.main(["--root", str(repository), "check", "--staged", "--fix"])

    assert recorded == analyses


def test_a_crash_of_an_undisturbed_analysis_is_not_hidden(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _plan_commands(monkeypatch, _Planned(_LINTER, ""))
    recorded = _record_analysis(monkeypatch, crash=True)

    with pytest.raises(RuntimeError, match="source changed while it was read"):
        cli.main(["--root", str(repository), "check", "--staged", "--fix"])

    assert recorded == [True, False]
