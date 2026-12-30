from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

from tests.cli_process import run_forked_cli


if TYPE_CHECKING:
    from pathlib import Path


def _start(root: Path, *arguments: str, hash_seed: str = "0") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "sarj_standards", *arguments],
        cwd=root,
        env=_environment(root) | {"PYTHONHASHSEED": hash_seed},
        check=False,
        capture_output=True,
        text=True,
    )


def _environment(root: Path) -> dict[str, str]:
    return {"PATH": os.defpath, "HOME": str(root.parent)}


def _project(root: Path) -> Path:
    root.mkdir(parents=True)
    (root / "package.json").write_text('{"name": "web", "private": true}\n', encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    return root


def _files(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_a_forked_command_answers_like_a_new_interpreter(tmp_path: Path) -> None:
    root = _project(tmp_path / "web")

    forked = run_forked_cli("doctor", cwd=root, env=_environment(root))
    started = _start(root, "doctor")

    assert forked.returncode == 1
    assert (forked.returncode, forked.stdout, forked.stderr) == (started.returncode, started.stdout, started.stderr)


def test_new_interpreters_set_up_and_update_alike_whatever_their_hash_seed(tmp_path: Path) -> None:
    first, second = _project(tmp_path / "first/web"), _project(tmp_path / "second/web")

    for root, seed in ((first, "1"), (second, "2")):
        setup = _start(root, "setup", "--no-install", hash_seed=seed)
        assert setup.returncode == 0, setup.stderr
    written = _files(first)
    assert ".sarj-standards.toml" in written
    assert _files(second) == written

    update = _start(first, "update", "--offline", hash_seed="2")
    assert update.returncode == 0, update.stderr
    assert _files(first) == written
