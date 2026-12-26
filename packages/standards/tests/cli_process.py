from __future__ import annotations

import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING

from sarj_standards.__main__ import main


if TYPE_CHECKING:
    from collections.abc import Mapping

_FORKSERVER = multiprocessing.get_context("forkserver")
_FORKSERVER.set_forkserver_preload(
    [
        "tests.cli_process",
        "sarj_standards.cli.main",
        "sarj_standards.libs.adoption.doctor",
        "sarj_standards.libs.adoption.service",
        "sarj_standards.libs.linting.embedded_shell",
        "sarj_standards.libs.linting.external",
        "sarj_standards.libs.linting.policy",
    ]
)


def run_forked_cli(
    *arguments: str, cwd: Path | None = None, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ if env is None else env)  # ruff: ignore[banned-api] -- a new process inherits the caller's environment.
    with tempfile.TemporaryDirectory() as directory:
        stdout, stderr = Path(directory, "stdout"), Path(directory, "stderr")
        stdout.touch()
        stderr.touch()
        process = _FORKSERVER.Process(
            target=_command, args=(list(arguments), cwd or Path.cwd(), environment, stdout, stderr)
        )
        process.start()
        process.join()
        assert process.exitcode is not None
        return subprocess.CompletedProcess(
            arguments, process.exitcode, stdout.read_text(encoding="utf-8"), stderr.read_text(encoding="utf-8")
        )


def _command(arguments: list[str], cwd: Path, environment: dict[str, str], stdout: Path, stderr: Path) -> None:
    for path, descriptor in ((Path(os.devnull), 0), (stdout, 1), (stderr, 2)):
        with path.open("r+b") as stream:
            os.dup2(stream.fileno(), descriptor)
    os.chdir(cwd)  # sarj-noqa: SARJ446 -- this process ends with the command.
    os.environ.clear()  # ruff: ignore[banned-api] -- give the command only the environment its caller chose.
    os.environ.update(environment)  # ruff: ignore[banned-api] -- give the command only the environment its caller chose.
    sys.argv = ["code-standards", *arguments]
    raise SystemExit(main())
