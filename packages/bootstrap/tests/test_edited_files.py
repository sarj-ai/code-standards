from __future__ import annotations

from dataclasses import dataclass, field
import os
import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards_bootstrap.edited_files import EditedFilesCheck, EditedFilesError


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


pytestmark = pytest.mark.skipif(os.name != "posix", reason="Windows never waits in the check queue")


@dataclass(slots=True)
class _Repository:
    root: Path
    environment: dict[str, str] = field(default_factory=dict)

    def git(self, *arguments: str, environment: Mapping[str, str] | None = None) -> str:
        return subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *arguments],
            cwd=self.root,
            env={**self.environment, **(environment or {})},
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def write(self, name: str, text: str) -> None:
        (self.root / name).write_text(text, encoding="utf-8")


@dataclass(slots=True)
class _Queue:
    check: EditedFilesCheck
    now: list[float]

    def wait(self, seconds: float) -> None:
        end = self.now[0] + seconds
        while self.now[0] < end:
            self.now[0] += 1
            self.check()
            while self.check.asking:
                time.sleep(0.002)
                self.check()


def _queue(repository: _Repository, **environment: str) -> _Queue:
    now = [0.0]
    check = EditedFilesCheck(repository.root, {**repository.environment, **environment}, clock=lambda: now[0])
    return _Queue(check, now)


@pytest.fixture
def repository(tmp_path: Path) -> _Repository:
    environment = {
        name: value
        for name, value in os.environ.items()  # ruff: ignore[banned-api] -- keep PATH, drop the hook's own Git context.
        if not name.startswith("GIT_")
    }
    identity = {
        f"GIT_{role}_{key}": value
        for role in ("AUTHOR", "COMMITTER")
        for key, value in (("NAME", "Test"), ("EMAIL", "test@example.com"))
    }
    root = tmp_path / "work"
    root.mkdir()
    created = _Repository(root, {**environment, **identity})
    created.git("init", "-q", "-b", "main")
    created.write("staged.py", "one\n")
    created.write("other.py", "one\n")
    created.git("add", ".")
    created.git("commit", "-qm", "base")
    created.write("staged.py", "two\n")
    created.git("add", "staged.py")
    return created


def test_a_staged_file_edited_during_the_wait_ends_it(repository: _Repository) -> None:
    queue = _queue(repository)
    queue.wait(45)
    repository.write("staged.py", "three\n")
    with pytest.raises(EditedFilesError, match=r"^Not checked: .* not judged: staged\.py\. .*`git add`"):
        queue.wait(130)
    assert queue.now[0] >= 45 + 60


def test_the_advised_command_lets_the_wait_go_on(repository: _Repository) -> None:
    repository.write("staged.py", "three\n")
    repository.git("add", "staged.py")
    _queue(repository).wait(300)


def test_an_edit_that_is_staged_within_a_minute_keeps_the_place_in_the_queue(repository: _Repository) -> None:
    queue = _queue(repository)
    for text in ("three\n", "four\n", "five\n"):
        repository.write("staged.py", text)
        queue.wait(45)
        repository.git("add", "staged.py")
        queue.wait(45)


def test_changes_the_check_accepts_keep_the_place_in_the_queue(repository: _Repository) -> None:
    repository.write("other.py", "edited, not staged\n")
    repository.write("untracked.py", "new\n")
    os.utime(repository.root / "staged.py", (1, 1))
    _queue(repository).wait(300)


@pytest.mark.parametrize("change", ["added-then-deleted", "file-mode", "name-with-spaces"])
def test_other_kinds_of_edits_end_the_wait_too(repository: _Repository, change: str) -> None:
    name = "a new  file.bin"
    path = repository.root / name
    path.write_bytes(b"one\n")
    repository.git("add", name)
    match change:
        case "added-then-deleted":
            path.unlink()
        case "file-mode":
            path.chmod(0o755)
        case _:
            path.write_bytes(b"two\n")
    with pytest.raises(EditedFilesError, match=r"not judged: a new  file\.bin\."):
        _queue(repository).wait(300)


def test_new_line_endings_that_git_ignores_keep_the_place_in_the_queue(repository: _Repository) -> None:
    repository.write(".gitattributes", "* text=auto\n")
    (repository.root / "staged.py").write_bytes(b"two\r\n")
    queue = _queue(repository)
    queue.wait(300)
    (repository.root / "staged.py").write_bytes(b"three\r\n")
    with pytest.raises(EditedFilesError, match=r"staged\.py"):
        queue.wait(130)


def test_a_binary_edit_is_left_to_the_check(repository: _Repository) -> None:
    (repository.root / "image.bin").write_bytes(b"\0one")
    repository.git("add", "image.bin")
    (repository.root / "image.bin").write_bytes(b"\0two")
    _queue(repository).wait(300)


def test_a_moved_files_old_name_can_be_announced_again(repository: _Repository) -> None:
    repository.git("commit", "-qm", "ours")
    repository.git("mv", "staged.py", "moved.py")
    repository.write("staged.py", "new\n")
    repository.git("add", "-N", "staged.py")
    _queue(repository).wait(300)


def test_a_merge_keeps_waiting_because_the_check_ignores_the_other_branchs_files(repository: _Repository) -> None:
    repository.git("commit", "-qm", "ours")
    repository.git("checkout", "-qb", "side", "HEAD~1")
    repository.write("other.py", "theirs\n")
    repository.git("commit", "-qam", "theirs")
    repository.git("checkout", "-q", "main")
    repository.git("merge", "-q", "--no-commit", "side")
    repository.write("other.py", "edited after the merge\n")
    _queue(repository).wait(300)


def test_a_commit_of_named_files_is_read_from_its_own_index(repository: _Repository) -> None:
    index = repository.root / ".git" / "next-index.lock"
    index.write_bytes((repository.root / ".git" / "index").read_bytes())
    repository.write("staged.py", "three\n")
    repository.git("add", "staged.py", environment={"GIT_INDEX_FILE": str(index)})
    _queue(repository, GIT_INDEX_FILE=str(index)).wait(300)
    with pytest.raises(EditedFilesError):
        _queue(repository).wait(300)


def test_a_failing_git_keeps_the_check_in_the_queue(repository: _Repository) -> None:
    repository.write("staged.py", "three\n")
    (repository.root / ".git" / "HEAD").write_text("broken", encoding="utf-8")
    _queue(repository).wait(300)


def test_a_long_list_is_cut(repository: _Repository) -> None:
    names = [f"file-{number:02}.py" for number in range(12)]
    for name in names:
        repository.write(name, "one\n")
    repository.git("add", ".")
    for name in names:
        repository.write(name, "two\n")
    with pytest.raises(EditedFilesError, match=r"file-09\.py and 2 more\. Stage"):
        _queue(repository).wait(300)


def test_a_query_never_takes_the_index_lock(repository: _Repository) -> None:
    os.utime(repository.root / "staged.py", (1, 1))
    before = (repository.root / ".git" / "index").stat().st_mtime_ns
    _queue(repository).wait(5)
    assert (repository.root / ".git" / "index").stat().st_mtime_ns == before


def test_leaving_the_wait_stops_a_running_query(repository: _Repository, tmp_path: Path) -> None:
    slow, pid = tmp_path / "git", tmp_path / "pid"
    slow.write_text(f"#!/bin/sh\necho $$ > {pid}.new; mv {pid}.new {pid}; exec sleep 60\n", encoding="utf-8")
    slow.chmod(0o755)
    path = f"{tmp_path}{os.pathsep}{repository.environment['PATH']}"
    deadline = time.monotonic() + 10
    with EditedFilesCheck(repository.root, {**repository.environment, "PATH": path}) as check:
        check()
        while not pid.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert check.asking
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text(encoding="utf-8")), 0)
    assert time.monotonic() < deadline
