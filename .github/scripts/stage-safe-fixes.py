#!/usr/bin/env python3
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from functools import partial
import os
from pathlib import Path
import sys
import tempfile

from sarj_standards.libs.adoption import transaction
from sarj_standards.libs.linting import autofix, format_only
from sarj_standards.libs.release.process import run_process_environment
from sarj_standards.libs.repository.commit_index import commit_names_paths, git, git_path, partly_staged
from sarj_standards.libs.staged_git import isolated_environment


__run_by__ = "lefthook.yml"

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
    except (OSError, RuntimeError, SyntaxError, TypeError, ValueError) as error:
        sys.stderr.write(f"No safe fix was staged: {error}. The Standards step judges the files as they are.\n")
        return 0
    return _stage(root, fixes) if fixes else 0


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


@contextmanager
def _copy_of_the_index(root: Path) -> Generator[Path]:
    tree = git("write-tree").strip()
    index = os.environ.pop("GIT_INDEX_FILE", None)  # ruff: ignore[banned-api] -- the copy has an index of its own.
    try:
        with _worktree(root, tree) as copy:
            yield copy
    finally:
        if index is not None:
            os.environ["GIT_INDEX_FILE"] = index  # ruff: ignore[banned-api] -- the fixes join the index of the commit.


@contextmanager
def _worktree(root: Path, tree: str) -> Generator[Path]:
    with tempfile.TemporaryDirectory(prefix="sarj-safe-fixes-") as parent:
        copy = Path(parent).resolve() / "copy"
        _git_in(root, "worktree", "add", "--quiet", "--no-checkout", "--detach", str(copy), "HEAD")
        try:
            _git_in(copy, "read-tree", tree)
            _git_in(copy, "checkout-index", "--all", "--quiet")
            _git_in(copy, "update-index", "--refresh", "-q")
            yield copy
        finally:
            _git_in(root, "worktree", "remove", "--force", str(copy))


def _git_in(directory: Path, *arguments: str) -> None:
    run_process_environment(("git", *arguments), cwd=directory, environment=isolated_environment())


def _stage(root: Path, fixes: Mapping[str, tuple[bytes, bytes]]) -> int:
    for name, (_, fixed) in fixes.items():
        transaction.atomic_write_bytes(root, root / name, fixed)
    git("--literal-pathspecs", "add", "--", *fixes)
    sys.stderr.write(f"Staged safe fixes in {', '.join(fixes)}.\n")
    if _names("--cached"):
        return 0
    sys.stderr.write("error: The fixes undo every staged change, so nothing is left to commit.\n")
    return 1


def _names(*options: str) -> tuple[str, ...]:
    return tuple(filter(None, git("diff", "--name-only", "--no-renames", "-z", *options).split("\0")))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"error: {error}")
