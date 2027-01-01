#!/usr/bin/env python3
from pathlib import Path
import sys

from sarj_standards.libs.release.process import ProcessFailureError, run_process
from sarj_standards.libs.repository.commit_index import commit_names_paths, git, git_path, partly_staged


__run_by__ = "lefthook.yml"

_FIX = ("code-standards", "fix", "--staged")
_FINDINGS_WITHOUT_A_FIX = 1


def main() -> int:
    staged = _names("--cached", "--diff-filter=d")
    if not staged or not _fixes_can_join_the_commit(staged):
        return 0
    try:
        run_process(_FIX, cwd=Path.cwd())
    except ProcessFailureError as error:
        if error.returncode != _FINDINGS_WITHOUT_A_FIX:
            return _after_a_failed_fix(_changed(staged), error)
    if changed := _changed(staged):
        git("--literal-pathspecs", "add", "--", *changed)
        sys.stderr.write(f"Staged safe fixes in {', '.join(changed)}.\n")
        if not _names("--cached"):
            sys.stderr.write("error: The fixes undo every staged change, so nothing is left to commit.\n")
            return 1
    return 0


def _fixes_can_join_the_commit(staged: tuple[str, ...]) -> bool:
    return not (commit_names_paths() or git_path("MERGE_HEAD").exists() or _changed(staged) or partly_staged(*staged))


def _after_a_failed_fix(changed: tuple[str, ...], error: ProcessFailureError) -> int:
    if not changed:
        return 0
    sys.stderr.write(f"error: {error}, after it changed {', '.join(changed)}. Review and stage them, then retry.\n")
    return 1


def _changed(staged: tuple[str, ...]) -> tuple[str, ...]:
    unstaged = frozenset(_names())
    return tuple(name for name in staged if name in unstaged)


def _names(*options: str) -> tuple[str, ...]:
    return tuple(filter(None, git("diff", "--name-only", "--no-renames", "-z", *options).split("\0")))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, ProcessFailureError) as error:
        sys.exit(f"error: {error}")
