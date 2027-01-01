import os
from pathlib import Path
import subprocess
import sys
from typing import Final

import pytest

from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.yaml_boundary import parse_yaml


_ROOT: Final = Path(__file__).resolve().parents[3]
_SCRIPT: Final = ".github/scripts/stage-safe-fixes.py"
_WRITTEN: Final = "import json\n\nvalue=1\n"
_FIXED: Final = "value = 1\n"
_NAMES: Final = ("staged.py", "*.py", "café.py")
_DRIVER: Final = """\
import runpy
import sys
from pathlib import Path
from sarj_standards.libs.linting import autofix

fixers = autofix.run
def run(root, paths, **options):
    {before}
    result = fixers(root, paths, **options)
    {after}
    return result
autofix.run = run
runpy.run_path(sys.argv[1], run_name="__main__")
"""


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ("git", "-C", str(root), *arguments), capture_output=True, check=True, text=True, timeout=30
    ).stdout


def _commit(root: Path) -> None:
    _git(root, "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "--quiet", "--message", "work")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    _git(tmp_path, "init", "--quiet", "--template=", str(root))
    (root / "first.py").write_text("first = 1\n", encoding="utf-8")
    _git(root, "add", "first.py")
    _commit(root)
    for name in (*_NAMES, "other.py"):
        (root / name).write_text(_WRITTEN, encoding="utf-8")
    _git(root, "--literal-pathspecs", "add", "--", *_NAMES)
    return root


def _run(
    root: Path, *, before: str = "pass", after: str = "pass", index: str = "index"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        (sys.executable, "-c", _DRIVER.format(before=before, after=after), str(_ROOT / _SCRIPT)),
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        env={**os.environ, "GIT_INDEX_FILE": str(root / ".git" / index)},  # ruff: ignore[banned-api] -- as Git starts a hook.
    )


def _staged(root: Path, name: str) -> str:
    return _git(root, "show", f":{name}")


def _assert_nothing_happened(root: Path, result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr
    assert "Staged safe fixes" not in result.stderr
    assert [_staged(root, name) for name in _NAMES] == [_WRITTEN] * len(_NAMES)
    assert len(_git(root, "worktree", "list").splitlines()) == 1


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
    assert "Staged safe fixes in *.py, café.py, staged.py." in result.stderr
    for name in _NAMES:
        assert _staged(checkout, name) == _FIXED
        assert (checkout / name).read_text(encoding="utf-8") == _FIXED
    assert "other.py" not in _git(checkout, "ls-files")
    assert len(_git(checkout, "worktree", "list").splitlines()) == 1


def test_the_fixes_join_the_index_that_git_gave_the_hook(checkout: Path) -> None:
    (checkout / ".git/index.lock").write_bytes((checkout / ".git/index").read_bytes())

    result = _run(checkout, index="index.lock")
    (checkout / ".git/index.lock").replace(checkout / ".git/index")

    assert result.returncode == 0, result.stderr
    assert _staged(checkout, "staged.py") == _FIXED


def test_findings_without_a_fix_are_left_to_the_check(checkout: Path) -> None:
    (checkout / "staged.py").write_text("value=undefined\n", encoding="utf-8")
    _git(checkout, "add", "staged.py")

    result = _run(checkout)

    assert result.returncode == 0, result.stderr
    assert _staged(checkout, "staged.py") == "value = undefined\n"


def test_an_unstaged_edit_keeps_the_fixers_away(checkout: Path) -> None:
    (checkout / "staged.py").write_text("unstaged edit\n", encoding="utf-8")

    _assert_nothing_happened(checkout, _run(checkout))


@pytest.mark.parametrize(
    ("patch", "name"),
    [
        (patch, name)
        for patch in ["lefthook-unstaged.patch", "lefthook-unstaged.linked-worktree.patch"]
        for name in ["staged.py", "café.py"]
    ],
)
def test_an_edit_that_lefthook_hid_keeps_the_fixers_away(checkout: Path, patch: str, name: str) -> None:
    (checkout / name).write_text("hidden edit\n", encoding="utf-8")
    hidden = checkout / ".git/info" / patch
    hidden.parent.mkdir(exist_ok=True)
    hidden.write_text(_git(checkout, "diff"), encoding="utf-8")
    (checkout / name).write_text(_WRITTEN, encoding="utf-8")

    _assert_nothing_happened(checkout, _run(checkout))


@pytest.mark.parametrize("head", ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"])
def test_a_commit_of_other_work_keeps_the_fixers_away(checkout: Path, head: str) -> None:
    (checkout / ".git" / head).write_text(_git(checkout, "rev-parse", "HEAD"), encoding="utf-8")

    _assert_nothing_happened(checkout, _run(checkout))


def test_a_commit_that_names_paths_keeps_the_fixers_away(checkout: Path) -> None:
    (checkout / ".git/next-index-1.lock").write_bytes((checkout / ".git/index").read_bytes())

    _assert_nothing_happened(checkout, _run(checkout, index="next-index-1.lock"))


def test_an_edit_saved_while_the_fixers_run_is_not_staged(checkout: Path) -> None:
    edited = checkout / "staged.py"

    result = _run(checkout, before=f"Path({str(edited)!r}).write_text('live edit')")

    _assert_nothing_happened(checkout, result)
    assert "No safe fix was staged" in result.stderr
    assert edited.read_text(encoding="utf-8") == "live edit"


@pytest.mark.parametrize(
    "ending", ["raise RuntimeError('crash')", "return autofix.FixResult(2, ())"], ids=["crash", "status"]
)
def test_fixers_that_end_halfway_change_nothing(checkout: Path, ending: str) -> None:
    result = _run(checkout, after=ending)

    _assert_nothing_happened(checkout, result)
    assert "No safe fix was staged" in result.stderr
    assert (checkout / "staged.py").read_text(encoding="utf-8") == _WRITTEN


def test_an_import_that_sorts_differently_beside_an_ignored_module_is_left_alone(checkout: Path) -> None:
    (checkout / "pyproject.toml").write_text("[tool.ruff.lint]\nselect = ['I']\n", encoding="utf-8")
    (checkout / ".gitignore").write_text("generated/\n", encoding="utf-8")
    (checkout / "generated").mkdir()
    (checkout / "generated/__init__.py").touch()
    source = "from typer import Typer\n\nfrom generated import VALUE\n\n\nprint(Typer, VALUE)\n"
    (checkout / "staged.py").write_text(source, encoding="utf-8")
    _git(checkout, "add", "pyproject.toml", ".gitignore", "staged.py")

    result = _run(checkout)

    assert result.returncode == 0, result.stderr
    assert "files outside Git change how imports sort" in result.stderr
    assert _staged(checkout, "staged.py") == source


def test_a_terminated_run_removes_its_copy(checkout: Path) -> None:
    result = _run(checkout, before="import os, signal; os.kill(os.getpid(), signal.SIGTERM)")

    assert result.returncode == 128 + 15
    assert len(_git(checkout, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize(("age", "left"), [(7200, 1), (0, 2)], ids=["abandoned", "in-use"])
def test_only_an_old_copy_of_another_run_is_removed(checkout: Path, tmp_path: Path, age: int, left: int) -> None:
    parent = tmp_path / "sarj-safe-fixes-killed"
    parent.mkdir()
    _git(checkout, "worktree", "add", "--quiet", "--detach", str(parent / "copy"))
    written = parent.stat().st_mtime - age
    os.utime(parent, (written, written))

    assert _run(checkout).returncode == 0
    assert len(_git(checkout, "worktree", "list").splitlines()) == left
    assert parent.exists() == (left == 2)


@pytest.mark.parametrize("broken", ["locked", "no-git-file"])
def test_a_broken_copy_of_a_killed_run_does_not_switch_the_step_off(
    checkout: Path, tmp_path: Path, broken: str
) -> None:
    parent = tmp_path / "sarj-safe-fixes-killed"
    parent.mkdir()
    _git(checkout, "worktree", "add", "--quiet", "--detach", str(parent / "copy"))
    os.utime(parent, (0, 0))
    if broken == "locked":
        _git(checkout, "worktree", "lock", str(parent / "copy"))
    else:
        (parent / "copy/.git").unlink()

    result = _run(checkout)

    assert result.returncode == 0, result.stderr
    assert _staged(checkout, "staged.py") == _FIXED
    assert len(_git(checkout, "worktree", "list").splitlines()) == 1


def test_an_edit_just_before_the_write_survives(checkout: Path) -> None:
    edited = checkout / "staged.py"

    result = _run(
        checkout,
        before=(
            "from sarj_standards.libs.adoption import transaction; write = transaction.atomic_write_bytes; "
            f"transaction.atomic_write_bytes = lambda *a, **k: (write(*a, **k), Path({str(edited)!r}).write_text('live'))"
        ),
    )

    assert result.returncode == 1
    assert edited.read_text(encoding="utf-8") == "live"
    assert _staged(checkout, "staged.py") == _WRITTEN


def test_a_new_reason_for_a_suppression_brings_no_other_change(checkout: Path) -> None:
    source = "import json\n\nvalue = 1  # type: ignore[assignment] -- {reason}\n"
    (checkout / "staged.py").write_text(source.format(reason="old"), encoding="utf-8")
    _git(checkout, "add", "staged.py")
    _commit(checkout)
    (checkout / "staged.py").write_text(source.format(reason="new"), encoding="utf-8")
    _git(checkout, "add", "staged.py")

    result = _run(checkout)

    assert result.returncode == 0, result.stderr
    assert _staged(checkout, "staged.py") == source.format(reason="new")


def test_fixes_that_undo_the_whole_change_make_no_empty_commit(checkout: Path) -> None:
    (checkout / "first.py").write_text("first=1\n", encoding="utf-8")
    _git(checkout, "reset", "--quiet")
    _git(checkout, "add", "first.py")

    result = _run(checkout)

    assert result.returncode == 1
    assert "nothing is left to commit" in result.stderr
