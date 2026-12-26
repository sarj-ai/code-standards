from collections.abc import Mapping
import json
from pathlib import Path
import shutil
import subprocess
from typing import Final, Literal

import pytest

from sarj_standards import api
from sarj_standards.cli.main import main
from sarj_standards.libs.adoption import manifest as adoption_manifest
from sarj_standards.libs.linting.outdated_git import find_outdated_git


_MISSING_TOOLS_EXIT: Final = 69
_NOT_FINISHED: Final = 2
_VERSION: Final = "git version 2.43.0"
_FINDING: Final = "import os\n"
_OLD_GIT: Final = f"""\
for option in "$@"; do
  case "$option" in
    --no-lazy-fetch) echo "unknown option: --no-lazy-fetch" >&2; echo "usage: git [-v | --version]" >&2; exit 129 ;;
    -*) ;;
    *) break ;;
  esac
done
[ "$1" = --version ] && {{ echo "{_VERSION}"; exit 0; }}
"""
type _Kind = Literal["always", "without PATH", "without PATH, version only"]
_WHEN: Final[Mapping[_Kind, str]] = {
    "always": "true",
    "without PATH": '! env | grep -q "^PATH="',
    "without PATH, version only": '! env | grep -q "^PATH=" && [ "$2" = --version ]',
}


def _git(root: Path, *arguments: str) -> None:
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.hooksPath=/dev/null")
    subprocess.run(("git", *identity, *arguments), cwd=root, check=True, capture_output=True)


def _use_old_git(folder: Path, kind: _Kind, monkeypatch: pytest.MonkeyPatch) -> Path:
    real = shutil.which("git")
    assert real is not None
    folder.mkdir()
    wrapper = folder / "git"
    wrapper.write_text(f'#!/bin/sh\nif {_WHEN[kind]}; then\n{_OLD_GIT}fi\nexec "{real}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=":")
    return wrapper


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repository"
    (root / "src/app").mkdir(parents=True)
    disabled = json.dumps([name for name in adoption_manifest.ALL_CAPABILITIES if name != "ruff"])
    (root / ".sarj-standards.toml").write_text(
        f'schema = 4\nbundle = "{api.__version__}"\n[capabilities]\ndisable = {disabled}\n[hooks]\nmanager = "none"\n',
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    (root / "src/app/__init__.py").touch()
    assert main(["--root", str(root), "setup", "--no-install"]) == 0
    _git(root, "init", "--quiet")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "test: start")
    (root / "src/app/used.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    _git(root, "add", ".")
    return root


def _check(root: Path, *options: str) -> int:
    return main(["--root", str(root), "check", *options])


@pytest.mark.parametrize("kind", ["always", "without PATH"])
def test_the_tool_check_names_an_old_git(
    repository: Path,
    tmp_path: Path,
    kind: _Kind,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    wrapper = _use_old_git(tmp_path / "bin", kind, monkeypatch)
    assert _check(repository, "--tools-only") == _MISSING_TOOLS_EXIT
    capsys.readouterr()

    assert _check(repository, "--tools-only", "--staged") == _MISSING_TOOLS_EXIT

    error = capsys.readouterr().err
    assert error.startswith("Not checked: your code was not judged.")
    assert str(wrapper) in error
    assert _VERSION in error
    assert ("when PATH is not set" in error) is (kind == "without PATH")


@pytest.mark.parametrize("kind", ["always", "without PATH"])
def test_the_full_check_keeps_its_findings_and_names_an_old_git(
    repository: Path,
    tmp_path: Path,
    kind: _Kind,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (repository / "src/app/used.py").write_text(_FINDING, encoding="utf-8")
    _git(repository, "add", ".")
    wrapper = _use_old_git(tmp_path / "bin", kind, monkeypatch)
    capsys.readouterr()

    assert _check(repository, "--staged") == _NOT_FINISHED

    output = capsys.readouterr().out
    assert "F401" in output
    assert "no complete result from" in output
    assert f"code-standards: {wrapper} " in output
    assert _VERSION in output


def test_a_current_git_is_not_named(repository: Path) -> None:
    assert find_outdated_git(repository) is None
    assert _check(repository, "--tools-only", "--staged") == 0


def test_named_files_stop_only_for_a_check_that_reads_the_repository(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_old_git(tmp_path / "bin", "without PATH", monkeypatch)
    named = str(repository / "src/app/used.py")

    assert _check(repository, named) == _NOT_FINISHED
    assert _check(repository, "--tools-only", named) == _MISSING_TOOLS_EXIT
    assert main(["--root", str(repository), "analyze", named]) == 0


def test_repository_checks_that_can_read_the_index_are_not_stopped(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_old_git(tmp_path / "bin", "without PATH, version only", monkeypatch)

    assert find_outdated_git(repository) is not None
    assert _check(repository, "--tools-only", "--staged") == 0


def test_a_repository_without_standards_is_not_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / "used.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    _git(root, "init", "--quiet")
    _git(root, "add", ".")
    _use_old_git(tmp_path / "bin", "always", monkeypatch)

    assert _check(root, "--tools-only", "--staged") == 0


def test_a_git_that_does_not_answer_is_not_called_old(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    broken = folder / "git"
    broken.write_text("#!/bin/sh\necho 'fatal: broken' >&2\nexit 129\n", encoding="utf-8")
    broken.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=":")

    assert find_outdated_git(repository) is None
