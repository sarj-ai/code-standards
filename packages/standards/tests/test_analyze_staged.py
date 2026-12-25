from __future__ import annotations

from dataclasses import dataclass, replace
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards import api
import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption.manifest import MANIFEST_NAME
from sarj_standards.libs.diagnostics import baseline
from tests.manifests import make_manifest


if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class _Repository:
    root: Path

    def stage(self, name: str, source: str) -> None:
        (self.root / name).write_text(source, encoding="utf-8")
        self.git("add", name)

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *arguments),
            cwd=self.root,
            check=True,
            env={},
        )

    def analyze(self, *arguments: str) -> int:
        return cli.main(["--root", str(self.root), "analyze", "--staged", *arguments])


@pytest.fixture
def repository(tmp_path: Path) -> _Repository:
    repository = _Repository(tmp_path)
    repository.git("init", "-q")
    repository.stage("app.py", "logger.info('accepted', token=token)\nvalue = 1\n")
    accepted = api.Standards(tmp_path).analyze(["app.py"], mode=api.AnalysisMode.RAW)
    document = baseline.render(
        accepted.diagnostics,
        bundle_version=api.__version__,
        consumer_base_sha="0" * 40,
        catalog_digest=baseline.bundled_catalog_digest(),
    )
    manifest = replace(
        make_manifest(api.__version__),
        hook_manager="none",
        configs=("typescript",),
        diagnostic_baseline="diagnostic-baseline.json",
    )
    repository.stage("diagnostic-baseline.json", document)
    repository.stage(MANIFEST_NAME, manifest.render())
    (tmp_path / ".repo-standards").mkdir()
    repository.stage(
        ".repo-standards/repository.toml", 'repository_id = "fixture"\ncomponents = []\nenabled_rules = []\n'
    )
    repository.git("commit", "-qm", "base")
    return repository


def test_accepts_a_recorded_finding_beside_the_staged_line(
    repository: _Repository, capsys: pytest.CaptureFixture[str]
) -> None:
    repository.stage("app.py", "logger.info('accepted', token=token)\nvalue = 2\n")

    assert repository.analyze("--trust-repository-code") == 0
    assert "SARJ012" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "source", "analyzer"),
    [
        pytest.param("app.ts", "export const value = 1;\n", "oxlint", id="typescript"),
        pytest.param("app.css", "a {\n  color: inherit;\n}\n", "stylelint", id="css"),
    ],
)
def test_leaves_web_files_to_the_full_check(
    repository: _Repository, capsys: pytest.CaptureFixture[str], name: str, source: str, analyzer: str
) -> None:
    repository.stage(name, source)

    assert repository.analyze() == 0
    assert analyzer in capsys.readouterr().out
    assert cli.main(["--root", str(repository.root), "analyze", name]) == 2


def test_reports_a_finding_on_a_staged_line_and_ignores_other_files(
    repository: _Repository, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository.root / "untracked.py").write_text("logger.info('other', token=token)\n", encoding="utf-8")
    repository.stage("app.py", "logger.info('changed', token=token)\nvalue = 1\n")

    assert repository.analyze() == 1
    output = capsys.readouterr().out
    assert "app.py:1:" in output
    assert "SARJ012" in output
    assert "untracked.py" not in output


def test_scans_no_source_when_nothing_is_staged(repository: _Repository, capsys: pytest.CaptureFixture[str]) -> None:
    (repository.root / "untracked.py").write_text("logger.info('other', token=token)\n", encoding="utf-8")

    assert repository.analyze() == 0
    assert "SARJ012" not in capsys.readouterr().out


def test_refuses_a_file_that_differs_from_its_staged_version(
    repository: _Repository, capsys: pytest.CaptureFixture[str]
) -> None:
    repository.stage("app.py", "value = 2\n")
    (repository.root / "app.py").write_text("value = 3\n", encoding="utf-8")

    assert repository.analyze() == 2
    assert "files with unstaged content" in capsys.readouterr().err


@pytest.mark.parametrize("option", [("--external",), ("--prepared-only",), ("--prepared-target", "image")])
def test_refuses_options_that_reach_beyond_the_built_in_rules(
    repository: _Repository, capsys: pytest.CaptureFixture[str], option: tuple[str, ...]
) -> None:
    assert repository.analyze(*option) == 2
    assert "--staged runs the built-in rules only" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param(("app.py",), False, id="named-file"),
        pytest.param((), True, id="whole-repository"),
        pytest.param((".",), True, id="folder"),
        pytest.param(("app.py", "folder"), True, id="file-and-folder"),
        pytest.param(("--staged",), True, id="staged"),
        pytest.param((".repo-standards/repository.toml",), True, id="policy-file"),
        pytest.param((".sarj-standards.toml",), True, id="standards-manifest"),
    ],
)
def test_reads_the_whole_repository_unless_only_files_are_named(
    repository: _Repository, capsys: pytest.CaptureFixture[str], arguments: tuple[str, ...], *, expected: bool
) -> None:
    (repository.root / "folder").mkdir()
    repository.stage(
        ".repo-standards/repository.toml", 'repository_id = "fixture"\ncomponents = []\nenabled_rules = ["unknown"]\n'
    )
    repository.git("commit", "-qm", "enable a rule that does not exist")

    cli.main(["--root", str(repository.root), "analyze", *arguments])

    output = capsys.readouterr().out
    assert ("integration-failure" in output or "unknown" in output) is expected
    assert ("repository policy was not checked" in output) is not expected


def test_named_file_keeps_its_own_findings(repository: _Repository, capsys: pytest.CaptureFixture[str]) -> None:
    repository.stage("app.py", "logger.info('accepted', token=token)\nlogger.info('new', token=token)\n")

    assert cli.main(["--root", str(repository.root), "analyze", "app.py"]) == 1
    assert "SARJ012" in capsys.readouterr().out


def test_says_that_policy_was_skipped_when_only_the_standards_manifest_exists(
    repository: _Repository, capsys: pytest.CaptureFixture[str]
) -> None:
    repository.git("rm", "-rqf", ".repo-standards")
    repository.stage("module.tftest.hcl", 'run "plan" {\n  command = plan\n}\n')
    repository.git("commit", "-qm", "keep only the standards manifest")

    cli.main(["--root", str(repository.root), "analyze", "app.py"])

    assert "repo-standards did not analyze 1 selected file(s)" in capsys.readouterr().out


def test_says_that_policy_was_skipped_when_git_cannot_read_the_commit(
    repository: _Repository, capsys: pytest.CaptureFixture[str]
) -> None:
    branch = (repository.root / ".git/HEAD").read_text(encoding="utf-8").removeprefix("ref: ").strip()
    (repository.root / ".git" / branch).write_text("1" * 40 + "\n", encoding="utf-8")

    cli.main(["--root", str(repository.root), "analyze", "app.py"])

    assert "repo-standards did not analyze 1 selected file(s)" in capsys.readouterr().out


def test_parallel_staged_external_analysis_honors_repository_wide_false(repository: _Repository) -> None:
    repository.stage(
        ".repo-standards/repository.toml", 'repository_id = "fixture"\ncomponents = []\nenabled_rules = ["unknown"]\n'
    )
    repository.git("commit", "-qm", "enable a rule that does not exist")

    report = api.Standards(repository.root).analyze(
        ["app.py"],
        external=True,
        staged=True,
        jobs=2,
        python_type_check=False,
        typescript=False,
        repository_wide=False,
    )

    assert "repo-standards" not in {tool.name for tool in report.tools}
    assert any(notice.source == "repo-standards" for notice in report.coverage)


@pytest.mark.parametrize(
    ("rules", "mode"),
    [
        pytest.param(("python:no-secret-in-log",), api.AnalysisMode.POLICY, id="selected-rules"),
        pytest.param(None, api.AnalysisMode.RAW, id="raw-mode"),
    ],
)
def test_omits_repository_policy_notice_when_policy_would_not_run(
    repository: _Repository, rules: tuple[str, ...] | None, mode: api.AnalysisMode
) -> None:
    report = api.Standards(repository.root).analyze(["app.py"], rules=rules, mode=mode, repository_wide=False)

    assert not report.issues
    assert not any(notice.source == "repo-standards" for notice in report.coverage)


def test_invalid_path_returns_structured_error_instead_of_crashing(
    repository: _Repository, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--root", str(repository.root), "analyze", "bad\x00path.py"]) == 2
    assert "invalid-input" in capsys.readouterr().out
