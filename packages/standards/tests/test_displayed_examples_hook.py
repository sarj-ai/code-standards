import os
from pathlib import Path
import subprocess
import sys

import pytest

from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.yaml_boundary import parse_yaml


_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT = _ROOT / ".github/scripts/sync-displayed-examples.py"
_CATALOG = "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json"
_CLI = "packages/standards/src/sarj_standards/configs/cli-reference.v1.json"
_DISPLAYED = "apps/docs/src/generated/formatted-code.v1.json"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ("git", "-C", str(root), *arguments), capture_output=True, check=True, text=True, timeout=30
    ).stdout


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    for name in (_CATALOG, _CLI, _DISPLAYED):
        (root / name).parent.mkdir(parents=True)
        (root / name).write_bytes((_ROOT / name).read_bytes())
    _git(tmp_path, "init", "--quiet", "--template=", str(root))
    _git(root, "add", "--all")
    npm = tmp_path / "bin/npm"
    npm.parent.mkdir()
    npm.write_text(
        '#!/bin/sh\necho "$*" >> "$NPM_CALLS"\n'
        f'case "$*" in *code-examples:sync) printf %s "$NPM_WRITES" >> {_DISPLAYED}; exit "$NPM_EXIT";; esac\n'
    )
    npm.chmod(0o755)
    return root


def _run(root: Path, *, npm_exit: int = 0, npm_writes: str = "\n") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        (sys.executable, str(_SCRIPT)),
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={
            **os.environ,  # ruff: ignore[banned-api] -- the hook runs git and a fake npm from PATH.
            "PATH": f"{root.parent / 'bin'}{os.pathsep}{os.environ['PATH']}",  # ruff: ignore[banned-api] -- as above.
            "NPM_CALLS": str(root.parent / "npm-calls"),
            "NPM_WRITES": npm_writes,
            "NPM_EXIT": str(npm_exit),
        },
    )


def _npm_calls(root: Path) -> list[str]:
    calls = root.parent / "npm-calls"
    return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def _edit(root: Path, name: str, old: str, new: str) -> None:
    path = root / name
    source = path.read_text(encoding="utf-8")
    assert old in source
    path.write_text(source.replace(old, new, 1), encoding="utf-8")
    _git(root, "add", "--", name)


def test_lefthook_runs_the_displayed_examples_hook() -> None:
    document = manifest.as_table(parse_yaml((_ROOT / "lefthook.yml").read_text(encoding="utf-8")))
    commands = manifest.table_field(manifest.table_field(document, "pre-commit"), "commands")
    entry = manifest.text_field(manifest.table_field(commands, "displayed-examples"), "run")

    assert (
        entry
        == "uv run --no-config --project packages/standards --frozen python .github/scripts/sync-displayed-examples.py"
    )


def test_the_committed_files_agree(checkout: Path) -> None:
    result = _run(checkout)

    assert result.returncode == 0, result.stderr
    assert not result.stderr
    assert not _npm_calls(checkout)


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        pytest.param(_CATALOG, '"summary":"', '"summary":"Edited. ', id="rule"),
        pytest.param(_CATALOG, '\n],"schemaVersion"', ',\n{"key":"added"}\n],"schemaVersion"', id="added-rule"),
        pytest.param(_CLI, '"summary": "', '"summary": "Edited. ', id="cli"),
        pytest.param(_DISPLAYED, "{", "<<<<<<< conflict\n{", id="broken-projection"),
    ],
)
def test_a_stale_projection_is_regenerated_and_left_for_staging(checkout: Path, name: str, old: str, new: str) -> None:
    _edit(checkout, name, old, new)
    staged = _git(checkout, "ls-files", "--stage")

    result = _run(checkout)

    assert result.returncode == 1
    assert "git add " in result.stderr
    assert _npm_calls(checkout) == [
        "--prefix apps/docs ci --ignore-scripts --no-audit --no-fund",
        "--prefix apps/docs run code-examples:sync",
    ]
    assert _git(checkout, "ls-files", "--stage") == staged


def test_only_the_staged_files_count(checkout: Path) -> None:
    _edit(checkout, _CATALOG, '"summary":"', '"summary":"Edited. ')
    (checkout / _CATALOG).write_bytes((_ROOT / _CATALOG).read_bytes())

    result = _run(checkout, npm_writes="")

    assert result.returncode == 1
    assert "git add " in result.stderr


def test_a_regeneration_that_changes_nothing_lets_the_commit_go_on(checkout: Path) -> None:
    _edit(checkout, _CATALOG, '"summary":"', '"summary":"Edited. ')

    result = _run(checkout, npm_writes="")

    assert result.returncode == 0, result.stderr


def test_a_failed_regeneration_stops_the_commit(checkout: Path) -> None:
    (checkout / "apps/docs/node_modules/prettier").mkdir(parents=True)
    _edit(checkout, _CATALOG, '"summary":"', '"summary":"Edited. ')

    result = _run(checkout, npm_exit=3)

    assert result.returncode == 1
    assert "exit code 3" in result.stderr
    assert _npm_calls(checkout) == ["--prefix apps/docs run code-examples:sync"]
