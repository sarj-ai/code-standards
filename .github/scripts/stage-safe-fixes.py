#!/usr/bin/env python3
from collections.abc import Generator, Mapping
from contextlib import contextmanager, suppress
from functools import partial
import os
from pathlib import Path
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- one fixed Ruff command reads a fixed file from standard input.
import sys
import tempfile
import time

from sarj_standards.libs.adoption import transaction
from sarj_standards.libs.linting import autofix, external, format_only
from sarj_standards.libs.release.process import ProcessFailureError, run_process_environment
from sarj_standards.libs.repository.commit_index import commit_names_paths, git, git_path, partly_staged
from sarj_standards.libs.staged_git import isolated_environment


__run_by__ = "lefthook.yml"

_COPY_PREFIX = "sarj-safe-fixes-"
_ABANDONED_AFTER_SECONDS = 3600
_COMMITS_OF_OTHER_WORK = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")


def main() -> int:
    root = Path.cwd().resolve()
    staged = tuple(
        name
        for name in _names("--cached", "--diff-filter=d")
        if (root / name).is_file() and not (root / name).is_symlink()
    )
    if not staged or not _fixes_can_join_the_commit(staged):
        return 0
    try:
        fixes = _fixes_of_a_copy(root, staged)
        for name, (original, _) in fixes.items():
            transaction.assert_expected(root, root / name, original)
        if not fixes or not _imports_stay_sorted_here(root, fixes):
            return 0
    except (OSError, RuntimeError, subprocess.SubprocessError, SyntaxError, TypeError, ValueError) as error:
        sys.stderr.write(f"No safe fix was staged: {error}. The Standards step judges the files as they are.\n")
        return 0
    return _stage(root, fixes)


def _fixes_can_join_the_commit(staged: tuple[str, ...]) -> bool:
    return not (
        commit_names_paths()
        or any(git_path(head).exists() for head in _COMMITS_OF_OTHER_WORK)
        or set(staged) & set(_names())
        or partly_staged(*staged)
    )


def _fixes_of_a_copy(root: Path, staged: tuple[str, ...]) -> Mapping[str, tuple[bytes, bytes]]:
    with _copy_of_the_index(root) as copy:
        originals = {name: (copy / name).read_bytes() for name in staged}
        paths = [str(copy / name) for name in staged]
        result = autofix.run(
            copy,
            paths,
            trusted=True,
            typescript=False,
            staged=True,
            past_missing_tools=True,
            prove_layout=partial(format_only.equivalent_paths, copy, paths, staged=True),
        )
        if result.status > 1 and not result.only_missing_tools:
            sys.stderr.write(f"No safe fix was staged: the fixers ended with status {result.status}.\n")
            return {}
        fixed = {name: (copy / name).read_bytes() for name in staged}
    return {name: (originals[name], fixed[name]) for name in staged if fixed[name] != originals[name]}


def _imports_stay_sorted_here(root: Path, fixes: Mapping[str, tuple[bytes, bytes]]) -> bool:
    sources = [str(root / name) for name in fixes if name.endswith((".py", ".pyi"))]
    for project, config, paths in external.ruff_project_groups(sources, root):
        arguments = ("check", "--no-fix", "--quiet", "--select=I", *external.ruff_config_arguments(config))
        for path in paths:
            sorted_here = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv of the locked Ruff.
                (str(Path(sys.executable).with_name("ruff")), *arguments, "--stdin-filename", str(path), "-"),
                cwd=project,
                input=fixes[Path(path).relative_to(root).as_posix()][1],
                stdout=subprocess.DEVNULL,
                check=False,
                timeout=60,
            )
            if sorted_here.returncode:
                sys.stderr.write(f"No safe fix was staged: files outside Git change how imports sort in {path}.\n")
                return False
    return True


@contextmanager
def _copy_of_the_index(root: Path) -> Generator[Path]:
    tree = git("write-tree").strip()
    _remove_abandoned_copies()
    index = os.environ.pop("GIT_INDEX_FILE", None)  # ruff: ignore[banned-api] -- the copy has an index of its own.
    try:
        with _worktree(root, tree) as copy:
            yield copy
    finally:
        if index is not None:
            os.environ["GIT_INDEX_FILE"] = index  # ruff: ignore[banned-api] -- the fixes join the index of the commit.


@contextmanager
def _worktree(root: Path, tree: str) -> Generator[Path]:
    with tempfile.TemporaryDirectory(prefix=_COPY_PREFIX) as parent:
        copy = Path(parent).resolve() / "copy"
        _git_in(root, "worktree", "add", "--quiet", "--no-checkout", "--detach", str(copy), "HEAD")
        try:
            _git_in(copy, "read-tree", tree)
            _git_in(copy, "checkout-index", "--all", "--quiet")
            _git_in(copy, "update-index", "--refresh", "-q")
            yield copy
        finally:
            _git_in(root, "worktree", "remove", "--force", str(copy))


def _remove_abandoned_copies() -> None:
    for line in git("worktree", "list", "--porcelain").splitlines():
        copy = Path(line.removeprefix("worktree "))
        parent = copy.parent
        if not (line.startswith("worktree ") and parent.name.startswith(_COPY_PREFIX)):
            continue
        if not parent.exists() or parent.stat().st_mtime < time.time() - _ABANDONED_AFTER_SECONDS:
            shutil.rmtree(parent, ignore_errors=True)
            with suppress(ProcessFailureError):
                _git_in(Path.cwd(), "worktree", "remove", "--force", "--force", str(copy))


def _git_in(directory: Path, *arguments: str) -> None:
    run_process_environment(("git", *arguments), cwd=directory, environment=isolated_environment())


def _stage(root: Path, fixes: Mapping[str, tuple[bytes, bytes]]) -> int:
    for name, (original, fixed) in fixes.items():
        transaction.assert_expected(root, root / name, original)
        transaction.atomic_write_bytes(root, root / name, fixed)
    git("--literal-pathspecs", "add", "--", *fixes)
    sys.stderr.write(f"Staged safe fixes in {', '.join(fixes)}.\n")
    if _names("--cached"):
        return 0
    sys.stderr.write("error: The fixes undo every staged change, so nothing is left to commit.\n")
    return 1


def _names(*options: str) -> tuple[str, ...]:
    return tuple(filter(None, git("diff", "--name-only", "--no-renames", "-z", *options).split("\0")))


def _end_with_cleanup(number: int, _frame: object) -> None:
    sys.exit(128 + number)


if __name__ == "__main__":
    for ending in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(ending, _end_with_cleanup)
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"error: {error}")
