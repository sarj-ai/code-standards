from __future__ import annotations

from dataclasses import dataclass
import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards_bootstrap.admission import check_slot
from sarj_standards_bootstrap.stopped_commit import STOPPED_MARKER, tell_the_other_hook_jobs


if TYPE_CHECKING:
    from pathlib import Path


pytestmark = pytest.mark.skipif(os.name != "posix", reason="Windows never waits in the check queue")

_COMMIT_HOOK = """\
#!{python}
import functools, os
import sarj_standards_bootstrap as bootstrap
from sarj_standards_bootstrap import cli
cli.EditedFilesCheck = functools.partial(cli.EditedFilesCheck, interval=0.1, settled=0.3)
raise SystemExit(bootstrap.main(("check", *os.environ["CHECK_OPTIONS"].split())))
"""
_PINNED_CHECK = """\
#!{python}
import os, sys
raise SystemExit(int(os.environ["TOOLS_ANSWER"]) if "--tools-only" in sys.argv else int(os.environ["CHECK_ANSWER"]))
"""
_HOOK_OPTIONS = "--staged --fix --trust-repository-code"


def _write_script(path: Path, text: str) -> None:
    path.write_text(text.format(python=sys.executable), encoding="utf-8")
    path.chmod(0o755)


@dataclass(slots=True)
class _Commit:
    folder: Path
    environment: dict[str, str]

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=self.folder, env=self.environment, check=True, capture_output=True, text=True
        ).stdout

    @property
    def marker(self) -> Path:
        return self.folder / self.git("rev-parse", "--git-path", STOPPED_MARKER).strip()

    def stage(self) -> None:
        (self.folder / "staged.py").write_text("two\n", encoding="utf-8")
        self.git("add", "staged.py")

    def edit_after_staging(self) -> None:
        (self.folder / "staged.py").write_text("three\n", encoding="utf-8")

    def run(self, *, queue_is_full: bool, options: str = _HOOK_OPTIONS, **answers: int) -> str:
        environment = {
            **self.environment,
            "CHECK_OPTIONS": options,
            "TOOLS_ANSWER": str(answers.get("tools", 0)),
            "CHECK_ANSWER": str(answers.get("check", 1)),
        }

        def commit() -> str:
            attempt = subprocess.run(
                ["git", "commit", "-qm", "change"],
                cwd=self.folder, env=environment, capture_output=True, text=True, check=False, timeout=30,
            )  # fmt: skip
            assert attempt.returncode != 0, attempt.stderr
            return attempt.stderr

        if not queue_is_full:
            return commit()
        with check_slot(self.environment.copy()):
            return commit()


@pytest.fixture
def commit(tmp_path: Path) -> _Commit:
    tools, clone = tmp_path / "tools", tmp_path / "clone"
    tools.mkdir()
    clone.mkdir()
    _write_script(tools / "uvx", _PINNED_CHECK)
    inherited = {
        name: value
        for name, value in os.environ.items()  # ruff: ignore[banned-api] -- keep PATH, drop the hook's own context.
        if not name.startswith(("GIT_", "SARJ_LOCAL_CHECK_"))
    }
    environment = {
        **inherited,
        **{
            f"GIT_{role}_{key}": value
            for role in ("AUTHOR", "COMMITTER")
            for key, value in (("NAME", "Test"), ("EMAIL", "test@example.com"))
        },
        "GIT_CONFIG_GLOBAL": os.devnull,
        "CI": "false",
        "PATH": f"{tools}{os.pathsep}{inherited['PATH']}",
        "SARJ_LOCAL_CHECK_JOBS": "1",
        "SARJ_LOCAL_CHECK_STATE_DIR": str(tmp_path / "state"),
        "SARJ_LOCAL_CHECK_WAIT_SECONDS": "3",
    }
    created = _Commit(clone, environment)
    created.git("init", "-q", "-b", "main")
    (clone / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.8.7"\n', encoding="utf-8")
    (clone / "staged.py").write_text("one\n", encoding="utf-8")
    created.git("add", ".")
    created.git("commit", "-qm", "base")
    _write_script(clone / ".git" / "hooks" / "pre-commit", _COMMIT_HOOK)
    created.stage()
    return created


def test_a_commit_that_can_no_longer_pass_tells_its_other_jobs(commit: _Commit) -> None:
    commit.edit_after_staging()
    assert "not judged: staged.py." in commit.run(queue_is_full=True)
    assert commit.marker.is_file()


def test_a_missing_tool_tells_the_other_jobs(commit: _Commit) -> None:
    commit.run(queue_is_full=True, tools=69)
    assert commit.marker.is_file()


def test_a_linked_worktree_has_its_own_marker(commit: _Commit, tmp_path: Path) -> None:
    commit.git("worktree", "add", "-q", str(tmp_path / "linked"))
    linked = _Commit(tmp_path / "linked", commit.environment)
    linked.stage()
    linked.run(queue_is_full=True, tools=69)
    assert linked.marker.is_file()
    assert not commit.marker.exists()


def test_each_stop_gives_the_marker_a_new_time(commit: _Commit) -> None:
    commit.marker.touch()
    os.utime(commit.marker, (1, 1))
    started = time.time()
    commit.run(queue_is_full=True, tools=69)
    assert commit.marker.stat().st_mtime >= started - 1


def test_a_judged_commit_lets_the_other_jobs_report_too(commit: _Commit) -> None:
    commit.run(queue_is_full=False, check=1)
    assert not commit.marker.exists()


def test_a_full_queue_says_nothing_about_a_newer_commit_in_the_same_checkout(commit: _Commit) -> None:
    assert "the check queue was full" in commit.run(queue_is_full=True)
    assert not commit.marker.exists()


def test_a_hook_that_checks_the_whole_tree_leaves_the_commit_alone(commit: _Commit) -> None:
    commit.run(queue_is_full=True, options="--trust-repository-code", tools=69)
    assert not commit.marker.exists()


def test_a_check_outside_a_commit_leaves_waiting_commits_alone(commit: _Commit) -> None:
    tell_the_other_hook_jobs(commit.folder, commit.environment)
    assert not commit.marker.exists()


@pytest.mark.parametrize("path", ["", "/nonexistent"])
def test_a_folder_without_git_still_ends_with_the_checks_own_message(tmp_path: Path, path: str) -> None:
    tell_the_other_hook_jobs(tmp_path, {"GIT_INDEX_FILE": "index", "PATH": path})
    assert not list(tmp_path.iterdir())
