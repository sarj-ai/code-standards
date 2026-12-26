from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import TYPE_CHECKING

import pytest
from repo_standards.core.engine import baseline_from_report
from repo_standards.core.render import baseline_dict
from repo_standards.repository import RepositoryAnalysisRequest, analyze_repository, parse_baseline_bytes

from sarj_standards import api
from sarj_standards.cli.main import main
from sarj_standards.libs.adoption import manifest as adoption_manifest


if TYPE_CHECKING:
    from sarj_standards.libs.diagnostics import AnalysisReport


_RULE = "repository/artifacts/operational-script-tests"
_BASELINE = ".repo-standards/baseline.json"
_NEXT = ".repo-standards/next-baseline.json"
_MANIFEST = ".repo-standards/repository.toml"
_ACCEPTED = ".github/scripts/accepted.test.mts"
_ALSO_ACCEPTED = ".github/scripts/also.test.mts"
_NEW = ".github/scripts/new.test.mts"
_ARTIFACT = '\n[[javascript.artifacts]]\npath = "{path}"\nkind = "vendor"\nreason = "Reviewed release"\n'
_OUTDATED = "outdated-repository-baseline"
_MISSING_TOOLS_EXIT = 69


def _git(root: Path, *arguments: str) -> None:
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.hooksPath=/dev/null")
    subprocess.run(("git", *identity, *arguments), cwd=root, check=True, capture_output=True)


def _write(root: Path, name: str, content: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _manifest(artifact: str) -> str:
    return f'repository_id = "fixture"\ncomponents = []\nenabled_rules = ["{_RULE}"]\n' + _ARTIFACT.format(
        path=artifact
    )


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    disabled = json.dumps([name for name in adoption_manifest.ALL_CAPABILITIES if name != "taplo"])
    _write(
        tmp_path,
        ".sarj-standards.toml",
        f'schema = 4\nbundle = "{api.__version__}"\n[capabilities]\ndisable = {disabled}\n[hooks]\nmanager = "none"\n',
    )
    _write(tmp_path, _MANIFEST, _manifest("vendor/tool-1.cjs"))
    _write(tmp_path, "vendor/tool-1.cjs", "module.exports = 1;\n")
    for name in (_ACCEPTED, _ALSO_ACCEPTED):
        _write(tmp_path, name, "export {};\n")
    assert main(["--root", str(tmp_path), "setup", "--no-install"]) == 0
    _git(tmp_path, "init", "--quiet")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "test: start")
    found = analyze_repository(RepositoryAnalysisRequest(root=tmp_path))
    recorded = json.dumps(baseline_dict(baseline_from_report(found, include_warnings=True)), indent=2) + "\n"
    assert len(parse_baseline_bytes(recorded.encode()).fingerprints) == 2
    _write(tmp_path, _BASELINE, recorded)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "test: accept findings")
    assert _check(tmp_path).exit_code == 0
    return tmp_path


def _check(root: Path) -> AnalysisReport:
    return api.Standards(root).analyze((), staged=True)


def _change_scope(root: Path) -> None:
    _git(root, "mv", "vendor/tool-1.cjs", "vendor/tool-2.cjs")
    _write(root, _MANIFEST, _manifest("vendor/tool-2.cjs"))
    _git(root, "add", ".")


def _fix_accepted_finding(root: Path) -> None:
    _git(root, "rm", "--quiet", _ACCEPTED)


def _add_new_violation(root: Path) -> None:
    _write(root, _NEW, "export {};\n")
    _git(root, "add", ".")


def _new_findings(report: AnalysisReport) -> set[str]:
    return {item.location.path for item in report.diagnostics if item.severity.value != "info"}


def _repair(root: Path) -> int:
    return main(["--root", str(root), "baseline", "repository"])


def _fingerprints(root: Path) -> set[str]:
    return set(parse_baseline_bytes((root / _BASELINE).read_bytes()).fingerprints)


def test_a_changed_manifest_names_the_baseline_and_a_command_that_repairs_it(repository: Path) -> None:
    accepted = _fingerprints(repository)
    _change_scope(repository)

    report = _check(repository)

    assert report.exit_code == 2
    assert [issue.kind for issue in report.issues] == [_OUTDATED]
    assert f"{_MANIFEST} declares other" in report.issues[0].message
    assert "`code-standards baseline repository`" in report.issues[0].message
    assert not _new_findings(report)
    assert _repair(repository) == 0
    assert _fingerprints(repository) == accepted
    _git(repository, "add", ".repo-standards")
    assert _check(repository).exit_code == 0


def test_a_fixed_accepted_finding_is_named_and_its_row_removed(repository: Path) -> None:
    accepted = _fingerprints(repository)
    _fix_accepted_finding(repository)

    report = _check(repository)

    assert report.exit_code == 2
    assert [issue.kind for issue in report.issues] == [_OUTDATED]
    assert f"1 accepted finding(s) no longer occur: {_RULE} in {_ACCEPTED}" in report.issues[0].message
    assert _repair(repository) == 0
    assert len(_fingerprints(repository)) == 1
    assert _fingerprints(repository) < accepted
    _git(repository, "add", ".repo-standards")
    assert _check(repository).exit_code == 0


@pytest.mark.parametrize("make_outdated", [_change_scope, _fix_accepted_finding])
def test_a_new_violation_beside_an_outdated_baseline_is_reported_and_never_accepted(
    repository: Path, make_outdated: object
) -> None:
    assert callable(make_outdated)
    make_outdated(repository)
    _add_new_violation(repository)

    report = _check(repository)

    assert report.exit_code == 2
    assert _new_findings(report) == {_NEW}
    assert _repair(repository) == 0
    _git(repository, "add", ".repo-standards")
    repaired = _check(repository)
    assert repaired.exit_code == 1
    assert not repaired.issues
    assert _new_findings(repaired) == {_NEW}


def test_the_committed_check_reports_an_outdated_baseline_too(repository: Path) -> None:
    _change_scope(repository)
    _fix_accepted_finding(repository)
    _git(repository, "commit", "-m", "test: forget the baseline")

    report = api.Standards(repository).analyze(())

    assert report.exit_code == 2
    assert [issue.kind for issue in report.issues] == [_OUTDATED]


def test_the_early_check_stops_only_for_a_changed_manifest(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["--root", str(repository), "check", "--staged", "--tools-only"]
    assert main(arguments) == 0
    _change_scope(repository)
    capsys.readouterr()

    assert main(arguments) == _MISSING_TOOLS_EXIT

    assert "`code-standards baseline repository`" in capsys.readouterr().err
    assert _repair(repository) == 0
    _git(repository, "add", ".repo-standards")
    assert main(arguments) == 0


@pytest.mark.parametrize("change", ['"policy_version": 1,', '"policy_version": 9999,'])
def test_a_baseline_of_another_policy_version_is_not_repaired(
    repository: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    _change_scope(repository)
    content = (repository / _BASELINE).read_text(encoding="utf-8")
    version = parse_baseline_bytes(content.encode()).policy_version
    _write(repository, _BASELINE, content.replace(f'"policy_version": {version},', change))
    _git(repository, "add", ".")
    recorded = (repository / _BASELINE).read_bytes()
    capsys.readouterr()

    assert main(["--root", str(repository), "check", "--staged", "--tools-only"]) == 0
    assert _repair(repository) == 2

    assert "code-standards update" in capsys.readouterr().err
    assert (repository / _BASELINE).read_bytes() == recorded
    report = _check(repository)
    assert report.exit_code == 2
    assert [issue.kind for issue in report.issues] == ["analysis.configuration"]


@pytest.mark.parametrize("name", [_MANIFEST, _BASELINE])
def test_the_repair_refuses_files_with_unstaged_changes(
    repository: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    _change_scope(repository)
    path = repository / name
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    written = path.read_bytes()
    capsys.readouterr()

    assert _repair(repository) == 2

    assert f"{name} has changes that are not staged" in capsys.readouterr().err
    assert path.read_bytes() == written


def test_the_baseline_for_the_next_upgrade_gets_the_new_scope_and_keeps_its_rows(repository: Path) -> None:
    recorded = (repository / _BASELINE).read_bytes()
    version = parse_baseline_bytes(recorded).policy_version
    upcoming = recorded.replace(f'"policy_version": {version}'.encode(), f'"policy_version": {version + 1}'.encode())
    (repository / _NEXT).write_bytes(upcoming)
    _change_scope(repository)
    _fix_accepted_finding(repository)

    assert _repair(repository) == 0

    repaired = parse_baseline_bytes((repository / _NEXT).read_bytes())
    assert repaired.scope_digest == parse_baseline_bytes((repository / _BASELINE).read_bytes()).scope_digest
    assert repaired.fingerprints == parse_baseline_bytes(upcoming).fingerprints


def test_an_up_to_date_baseline_stays_as_it_is(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    recorded = (repository / _BASELINE).read_bytes()

    assert _repair(repository) == 0

    assert "up to date" in capsys.readouterr().out
    assert (repository / _BASELINE).read_bytes() == recorded


def test_the_repair_asks_to_stage_a_fix_that_only_commit_all_would_include(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorded = (repository / _BASELINE).read_bytes()
    (repository / _ACCEPTED).unlink()
    capsys.readouterr()

    assert _repair(repository) == 2

    assert "stage it and run this again" in capsys.readouterr().err
    assert (repository / _BASELINE).read_bytes() == recorded
    _git(repository, "add", "--all")
    assert _repair(repository) == 0
    assert len(_fingerprints(repository)) == 1


def test_a_deleted_baseline_file_is_named_as_an_unstaged_change(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / _BASELINE).unlink()
    capsys.readouterr()

    assert _repair(repository) == 2

    assert f"{_BASELINE} has changes that are not staged" in capsys.readouterr().err


@pytest.mark.parametrize("commits_since", [0, 1])
def test_a_row_that_the_pull_request_may_still_need_is_kept(repository: Path, commits_since: int) -> None:
    rule = "repository/artifacts/migration-consolidation"
    manifest = _manifest("vendor/tool-1.cjs").replace(f'["{_RULE}"]', f'["{_RULE}", "{rule}"]')
    _write(repository, _MANIFEST, manifest)
    _write(repository, "db/migrations/0001_a.sql", "SELECT 1;\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: start migrations")
    for name in ("0002_b", "0003_c"):
        _write(repository, f"db/migrations/{name}.sql", "SELECT 1;\n")
    _git(repository, "add", ".")
    found = analyze_repository(RepositoryAnalysisRequest(root=repository, staged=True))
    assert rule in {str(item.rule_id) for item in found.diagnostics}
    accepted = json.dumps(baseline_dict(baseline_from_report(found, include_warnings=True)), indent=2) + "\n"
    _write(repository, _BASELINE, accepted)
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: accept migrations")
    kept = _fingerprints(repository)
    for number in range(commits_since):
        _write(repository, f"between-{number}.txt", "between\n")
        _git(repository, "add", ".")
        _git(repository, "commit", "-m", "test: continue")
    _write(repository, "note.txt", "later\n")
    _git(repository, "add", ".")

    report = _check(repository)

    assert report.exit_code == 2
    assert [issue.kind for issue in report.issues] == [_OUTDATED]
    assert "may still be needed for the whole pull request" in report.issues[0].message
    assert "baseline repository`" not in report.issues[0].message
    assert _repair(repository) == 2
    assert _fingerprints(repository) == kept


def test_a_fixed_broken_link_is_removed_although_its_rule_also_compares(repository: Path) -> None:
    rule = "repository/documentation/local-links"
    _write(repository, _MANIFEST, _manifest("vendor/tool-1.cjs").replace(f'["{_RULE}"]', f'["{_RULE}", "{rule}"]'))
    _write(repository, "guide.md", "# Guide\n\n[gone](missing.md)\n")
    _git(repository, "add", ".")
    found = analyze_repository(RepositoryAnalysisRequest(root=repository, staged=True))
    accepted = json.dumps(baseline_dict(baseline_from_report(found, include_warnings=True)), indent=2) + "\n"
    assert len(parse_baseline_bytes(accepted.encode()).fingerprints) == 3
    _write(repository, _BASELINE, accepted)
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: accept a broken link")
    _write(repository, "guide.md", "# Guide\n")
    _git(repository, "add", ".")

    assert f"{rule} in guide.md" in _check(repository).issues[0].message
    assert _repair(repository) == 0

    assert len(_fingerprints(repository)) == 2
    _git(repository, "add", ".")
    assert _check(repository).exit_code == 0
