from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from sarj_standards import api
from sarj_standards.__main__ import main
from sarj_standards.libs.adoption import doctor, manifest
from sarj_standards.libs.diagnostics import TrustMode
from sarj_standards.libs.linting import external, oxlint_overlay
from sarj_standards.libs.linting.oxlint_overlay import generated_config, remove_configs_of_killed_checks
from sarj_standards.libs.linting.process import ProcessOutput, ProcessRequest


if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX file locks")

_KILLED_WHILE_OXLINT_RUNS = """
import os, pathlib, signal, sys
from sarj_standards.libs.linting.oxlint_overlay import generated_config
with generated_config(pathlib.Path(sys.argv[1]), {"rules": None}, discover_ignored=sys.argv[2] == "True"):
    os.kill(os.getpid(), signal.SIGKILL)
"""
_KILLED_WITH_REQUIRED_RULES = """
import os, pathlib, signal, sys
from sarj_standards.libs.adoption.lifecycle import Command
from sarj_standards.libs.linting.oxlint import OxlintRequest, selected_config
with selected_config(Command("oxlint", ("oxlint", "--"), pathlib.Path(sys.argv[1])), OxlintRequest()):
    os.kill(os.getpid(), signal.SIGKILL)
"""


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(("git", *arguments), cwd=root, check=True, capture_output=True)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    return tmp_path


def _leftover(directory: Path, *, discover_ignored: bool = False) -> Path:
    killed = subprocess.run(
        (sys.executable, "-c", _KILLED_WHILE_OXLINT_RUNS, str(directory), str(discover_ignored)), check=False
    )
    assert killed.returncode == -9
    (path,) = directory.glob(".sarj-oxlint-*")
    return path


@pytest.mark.parametrize("discover_ignored", [False, True])
def test_the_config_of_a_killed_check_is_removed(repository: Path, *, discover_ignored: bool) -> None:
    leftover = _leftover(repository, discover_ignored=discover_ignored)

    remove_configs_of_killed_checks([repository], root=repository)
    assert not leftover.exists()


def test_the_config_of_a_running_check_stays(repository: Path) -> None:
    with generated_config(repository, {"rules": None}, discover_ignored=False) as running:
        remove_configs_of_killed_checks([repository], root=repository)
        assert running.exists()

    assert not running.exists()


def test_a_config_that_git_knows_stays_and_is_still_checked(repository: Path) -> None:
    leftover = _leftover(repository)
    _git(repository, "add", leftover.name)

    remove_configs_of_killed_checks([repository], root=repository)
    assert leftover.exists()


def test_a_config_that_is_still_empty_is_never_locked_by_another_check(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    being_created = repository / ".sarj-oxlint-held-abcdefgh.mts"
    being_created.touch()
    locked: list[int] = []

    def record_lock(descriptor: int, _operation: int) -> None:
        locked.append(descriptor)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts the system call itself
        "fcntl.flock", record_lock
    )

    remove_configs_of_killed_checks([repository], root=repository)
    assert locked == []


def test_a_config_that_git_knows_stays_when_a_hook_checks_a_subfolder(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    web = repository / "web"
    web.mkdir()
    leftover = _leftover(web)
    _git(repository, "add", "web")
    monkeypatch.setenv("GIT_DIR", str(repository / ".git"))

    remove_configs_of_killed_checks([web], root=web)
    assert leftover.exists()


def test_a_config_staged_only_outside_the_commits_own_index_stays(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    _git(repository, "commit", "-q", "--allow-empty", "-m", "start")
    _git(repository, "read-tree", "--index-output=.git/next-index-1.lock", "HEAD")
    leftover = _leftover(repository)
    _git(repository, "add", leftover.name)
    monkeypatch.setenv("GIT_INDEX_FILE", ".git/next-index-1.lock")

    remove_configs_of_killed_checks([repository], root=repository)
    assert leftover.exists()


def test_a_config_outside_a_git_repository_stays(tmp_path: Path) -> None:
    leftover = _leftover(tmp_path)

    remove_configs_of_killed_checks([tmp_path], root=tmp_path)
    assert leftover.exists()


@pytest.mark.parametrize("extra", ["export const mine = 1;\n", " "])
def test_a_file_with_anything_else_in_it_stays(repository: Path, extra: str) -> None:
    edited = _leftover(repository)
    edited.write_text(edited.read_text(encoding="utf-8") + extra, encoding="utf-8")

    remove_configs_of_killed_checks([repository], root=repository)
    assert edited.exists()


def test_a_tagged_config_edited_inside_the_payload_stays(monkeypatch: pytest.MonkeyPatch, repository: Path) -> None:
    previous_run = "0123456789abcdef"
    monkeypatch.setenv("SARJ_STANDARDS_RUN", previous_run)
    edited = _leftover(repository)
    original = edited.read_text(encoding="utf-8")
    modified = original.replace('"rules": null', '"rules": []')
    assert original != modified
    edited.write_text(modified, encoding="utf-8")

    monkeypatch.setenv("SARJ_STANDARDS_RUN", "fedcba9876543210")
    oxlint_overlay.remove_configs_of_retried_check(repository, previous_run)
    remove_configs_of_killed_checks([repository], root=repository)

    assert edited.read_text(encoding="utf-8") == modified


def test_cleanup_keeps_a_config_an_editor_replaces_during_the_git_check(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    leftover = _leftover(repository)
    edited = repository / "editor-save"
    edited.write_text("export const mine = 1;\n", encoding="utf-8")
    binaries = repository / "bin"
    binaries.mkdir()
    git = binaries / "git"
    git.write_text(
        f"#!/bin/sh\n[ ! -e {shlex.quote(str(edited))} ] || mv {shlex.quote(str(edited))} {shlex.quote(str(leftover))}\n"
        'printf "%s\\0" "$6"\n',
        encoding="utf-8",
    )
    git.chmod(0o755)
    monkeypatch.setenv("PATH", str(binaries), prepend=os.pathsep)
    remove_configs_of_killed_checks([repository], root=repository)

    assert leftover.read_text(encoding="utf-8") == "export const mine = 1;\n"


@pytest.fixture
def retired_overlay(monkeypatch: pytest.MonkeyPatch, repository: Path) -> Path:
    previous_run = "0123456789abcdef"
    monkeypatch.setenv("SARJ_STANDARDS_RUN", previous_run)
    killed = subprocess.run((sys.executable, "-c", _KILLED_WITH_REQUIRED_RULES, str(repository)), check=False)
    assert killed.returncode == -9
    (leftover,) = repository.glob(".sarj-oxlint-*.mts")
    authored = repository / "oxlint.config.mts"
    authored.write_bytes(leftover.read_bytes())
    _git(repository, "add", authored.name)
    adopted = manifest.Manifest(
        version=manifest.adopted_version(), configs=(), python_dest=".", typescript_dest=".", hook_manager="none"
    )
    (repository / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")

    monkeypatch.setenv("SARJ_STANDARDS_RETRY_OF", previous_run)
    monkeypatch.setenv("SARJ_STANDARDS_RUN", "fedcba9876543210")
    return leftover


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(("doctor",), id="read-only-doctor"),
        pytest.param(("check", "--output", "--trust-repository-code"), id="trust-spelling-used-as-option-value"),
    ],
)
def test_untrusted_invocations_leave_the_orphan(retired_overlay: Path, command: tuple[str, ...]) -> None:
    main(["--root", str(retired_overlay.parent), *command])

    assert retired_overlay.exists()


def test_the_trusted_retry_cleans_its_leftover_before_checking_retired_rules(
    capsys: pytest.CaptureFixture[str], retired_overlay: Path
) -> None:
    repository = retired_overlay.parent
    root = ["--root", str(repository)]
    before = [finding for finding in doctor.diagnose(repository) if finding.id == "doctor.rule.retired"]
    genuine = [finding for finding in before if finding.where.startswith("oxlint.config.mts:")]
    assert (len(before), len(genuine)) == (6, 3)

    assert main([*root, "check", ".", "--trust-repository-code", "--skip-python-type-check", "--jobs", "1"]) != 0

    output = capsys.readouterr().out
    assert retired_overlay.name not in output
    assert output.count("doctor.rule.retired oxlint.config.mts:") == 3
    after = [finding for finding in doctor.diagnose(repository) if finding.id == "doctor.rule.retired"]
    assert after == genuine
    assert not retired_overlay.exists()


def test_an_interrupt_during_retry_cleanup_stops_the_check(monkeypatch: pytest.MonkeyPatch, repository: Path) -> None:
    (repository / manifest.MANIFEST_NAME).touch()
    binaries = repository / "bin"
    binaries.mkdir()
    git = binaries / "git"
    interrupted = shlex.quote(str(repository / "interrupted"))
    git.write_text(
        f'#!/bin/sh\n[ ! -e {interrupted} ] || exit 1\ntouch {interrupted}\nkill -INT "$PPID"\n',
        encoding="utf-8",
    )
    git.chmod(0o755)
    monkeypatch.setenv("PATH", str(binaries), prepend=os.pathsep)
    monkeypatch.setenv("SARJ_STANDARDS_RETRY_OF", "0123456789abcdef")
    monkeypatch.setenv("SARJ_STANDARDS_RUN", "fedcba9876543210")

    result = subprocess.run(
        (sys.executable, "-m", "sarj_standards", "--root", str(repository), "check", "--trust-repository-code"),
        check=False,
        capture_output=True,
        timeout=15,
    )

    assert result.returncode == 130
    assert b"error: interrupted" in result.stderr


def _web_project(root: Path) -> Path:
    web = root / "web"
    binaries = web / "node_modules" / ".bin"
    binaries.mkdir(parents=True)
    for tool in ("oxlint", "tsgolint"):
        (binaries / tool).touch()
    (web / "oxlint.config.mts").write_text("export default {};\n", encoding="utf-8")
    (web / "app.ts").write_text("export const value = 1;\n", encoding="utf-8")
    return web


@pytest.mark.parametrize(
    ("trust", "expected"), [(TrustMode.TRUSTED, ["app.ts"]), (TrustMode.SAFE, [])], ids=["trusted", "safe"]
)
def test_the_next_check_reads_the_authors_files_only(
    monkeypatch: pytest.MonkeyPatch, repository: Path, trust: TrustMode, expected: Sequence[str]
) -> None:
    web = _web_project(repository)
    leftover = _leftover(web)
    checked: list[str] = []

    def run_oxlint(request: ProcessRequest) -> ProcessOutput:
        checked.extend(request.argv[request.argv.index("--") + 1 :])
        return ProcessOutput(0, '{"diagnostics": [], "number_of_files": 1}', "")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch
        external.DEFAULT_EXECUTOR, "run", run_oxlint
    )

    api.Standards(repository).analyze(
        ["web"],
        external=True,
        trust=trust,
        mode=api.AnalysisMode.RAW,
        rules=["oxlint:prefer-ecmascript-private-members"],
    )

    assert checked == expected
    assert leftover.exists() is (trust is TrustMode.SAFE)


def test_a_config_that_another_check_removes_first_is_not_missed(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    web = _web_project(repository)
    leftover = _leftover(web)
    checked: list[str] = []

    def run_oxlint(request: ProcessRequest) -> ProcessOutput:
        checked.extend(request.argv[request.argv.index("--") + 1 :])
        return ProcessOutput(0, '{"diagnostics": [], "number_of_files": 1}', "")

    def other_check_was_faster(_directories: Iterable[Path], *, root: Path) -> None:
        assert root == repository
        leftover.unlink()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts analyzer dispatch
        external.DEFAULT_EXECUTOR, "run", run_oxlint
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- puts the other check between selection and cleanup
        oxlint_overlay, "remove_configs_of_killed_checks", other_check_was_faster
    )

    report = api.Standards(repository).analyze(
        ["web"],
        external=True,
        trust=TrustMode.TRUSTED,
        mode=api.AnalysisMode.RAW,
        rules=["oxlint:prefer-ecmascript-private-members"],
    )

    assert checked == ["app.ts"]
    assert report.issues == ()
