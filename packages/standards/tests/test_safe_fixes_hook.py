import os
from pathlib import Path
import subprocess
import sys
from typing import Final

import pytest

from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.yaml_boundary import parse_yaml


pytestmark = pytest.mark.skipif(os.name != "posix", reason="the fake fixer is a shell script")

_ROOT: Final = Path(__file__).resolve().parents[3]
_SCRIPT: Final = ".github/scripts/stage-safe-fixes.py"
_FIXER: Final = '#!/bin/sh\necho "$*" >> "$FIXER_CALLS"\n'
_FIXES_EVERY_FILE: Final = 'for name in *.py; do echo fixed > "$name"; done\n'


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ("git", "-C", str(root), *arguments), capture_output=True, check=True, text=True, timeout=30
    ).stdout


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    _git(tmp_path, "init", "--quiet", "--template=", str(root))
    for name in ("staged.py", "*.py", "other.py"):
        (root / name).write_text("written\n", encoding="utf-8")
    _git(root, "add", "--", "staged.py", ":(literal)*.py")
    return root


def _run(root: Path, fixer: str = _FIXES_EVERY_FILE, *, index: str = "index") -> subprocess.CompletedProcess[str]:
    command = root.parent / "bin/code-standards"
    command.parent.mkdir(exist_ok=True)
    command.write_text(f"{_FIXER}{fixer}", encoding="utf-8")
    command.chmod(0o755)
    return subprocess.run(
        (sys.executable, str(_ROOT / _SCRIPT)),
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={
            **os.environ,  # ruff: ignore[banned-api] -- the hook runs git and a fake fixer from PATH.
            "PATH": f"{command.parent}{os.pathsep}{os.environ['PATH']}",  # ruff: ignore[banned-api] -- as above.
            "FIXER_CALLS": str(root.parent / "calls"),
            "GIT_INDEX_FILE": str(root / ".git" / index),
        },
    )


def _fixer_calls(root: Path) -> list[str]:
    calls = root.parent / "calls"
    return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def _staged(root: Path, name: str) -> str:
    return _git(root, "show", f":{name}")


def test_the_fixes_come_before_every_check_of_the_commit() -> None:
    document = manifest.as_table(parse_yaml((_ROOT / "lefthook.yml").read_text(encoding="utf-8")))
    commands = manifest.table_field(manifest.table_field(document, "pre-commit"), "commands")
    priorities = {name: manifest.as_table(command)["priority"] for name, command in commands.items()}

    assert min(priorities, key=lambda name: str(priorities[name])) == "safe-fixes"
    assert len(set(priorities.values())) == len(priorities)
    assert manifest.text_field(manifest.table_field(commands, "safe-fixes"), "run") == (
        f"uv run --no-config --project packages/standards --frozen python {_SCRIPT}"
    )


def test_fixes_of_staged_files_join_the_commit(checkout: Path) -> None:
    result = _run(checkout)

    assert result.returncode == 0, result.stderr
    assert "Staged safe fixes in *.py, staged.py." in result.stderr
    assert _fixer_calls(checkout) == ["fix --staged"]
    assert (_staged(checkout, "staged.py"), _staged(checkout, "*.py")) == ("fixed\n", "fixed\n")
    assert "other.py" not in _git(checkout, "ls-files")


def test_findings_without_a_fix_are_left_to_the_check(checkout: Path) -> None:
    result = _run(checkout, f"{_FIXES_EVERY_FILE}exit 1\n")

    assert result.returncode == 0, result.stderr
    assert "error" not in result.stderr
    assert _staged(checkout, "staged.py") == "fixed\n"


def test_nothing_to_fix_leaves_the_index_alone(checkout: Path) -> None:
    before = (checkout / ".git/index").read_bytes()

    result = _run(checkout, "")

    assert (result.returncode, result.stderr) == (0, "")
    assert (checkout / ".git/index").read_bytes() == before


def test_an_unstaged_edit_is_never_staged(checkout: Path) -> None:
    (checkout / "staged.py").write_text("unstaged edit\n", encoding="utf-8")

    result = _run(checkout)

    assert result.returncode == 0
    assert not _fixer_calls(checkout)
    assert _staged(checkout, "staged.py") == "written\n"


@pytest.mark.parametrize("patch", ["lefthook-unstaged.patch", "lefthook-unstaged.linked-worktree.patch"])
def test_an_edit_that_lefthook_hid_keeps_the_fixers_away(checkout: Path, patch: str) -> None:
    hidden = checkout / ".git/info" / patch
    hidden.parent.mkdir(exist_ok=True)
    hidden.write_text("diff --git a/staged.py b/staged.py\n", encoding="utf-8")

    assert _run(checkout).returncode == 0
    assert not _fixer_calls(checkout)


def test_a_merge_keeps_the_fixers_away(checkout: Path) -> None:
    (checkout / ".git/MERGE_HEAD").touch()

    assert _run(checkout).returncode == 0
    assert not _fixer_calls(checkout)


def test_a_commit_that_names_paths_keeps_the_fixers_away(checkout: Path) -> None:
    (checkout / ".git/next-index-1.lock").write_bytes((checkout / ".git/index").read_bytes())

    assert _run(checkout, index="next-index-1.lock").returncode == 0
    assert not _fixer_calls(checkout)


def test_a_commit_without_staged_content_starts_no_fixer(checkout: Path) -> None:
    _git(checkout, "rm", "--quiet", "--cached", "-r", ".")

    assert _run(checkout).returncode == 0
    assert not _fixer_calls(checkout)


@pytest.mark.parametrize("ending", ["exit 2", "kill -9 $$"])
def test_a_fixer_that_fails_halfway_stops_the_commit(checkout: Path, ending: str) -> None:
    result = _run(checkout, f"{_FIXES_EVERY_FILE}{ending}\n")

    assert result.returncode == 1
    assert "after it changed *.py, staged.py. Review and stage them" in result.stderr
    assert _staged(checkout, "staged.py") == "written\n"


def test_a_fixer_that_cannot_start_leaves_the_verdict_to_the_check(checkout: Path) -> None:
    result = _run(checkout, "exit 2\n")

    assert (result.returncode, result.stderr) == (0, "")
    assert _staged(checkout, "staged.py") == "written\n"


def test_fixes_that_undo_the_whole_change_make_no_empty_commit(checkout: Path) -> None:
    (checkout / "staged.py").write_text("fixed\n", encoding="utf-8")
    _git(checkout, "rm", "--quiet", "--cached", "--", ":(literal)*.py")
    _git(checkout, "add", "--", "staged.py")
    _git(checkout, "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "--quiet", "--message", "fixed")
    (checkout / "staged.py").write_text("written\n", encoding="utf-8")
    _git(checkout, "add", "--", "staged.py")

    result = _run(checkout)

    assert result.returncode == 1
    assert "nothing is left to commit" in result.stderr
