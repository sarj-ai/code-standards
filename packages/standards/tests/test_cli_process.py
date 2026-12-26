from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

from tests.cli_process import run_forked_cli


if TYPE_CHECKING:
    from pathlib import Path


def test_a_forked_command_answers_like_a_new_interpreter(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"name": "web", "private": true}\n', encoding="utf-8")
    environment = {"PATH": os.defpath, "HOME": str(tmp_path)}

    forked = run_forked_cli("doctor", cwd=tmp_path, env=environment)
    started = subprocess.run(
        [sys.executable, "-m", "sarj_standards", "doctor"],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert forked.returncode == 1
    assert (forked.returncode, forked.stdout, forked.stderr) == (started.returncode, started.stdout, started.stderr)
