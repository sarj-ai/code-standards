from contextlib import suppress
import os
from pathlib import Path
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git argv.
from typing import TYPE_CHECKING, Final

from sarj_standards_bootstrap.admission import running_commit


if TYPE_CHECKING:
    from collections.abc import Mapping


STOPPED_MARKER: Final = "standards-stopped"
_GIT_SECONDS: Final = 10


def tell_the_other_hook_jobs(root: Path, environment: Mapping[str, str]) -> None:
    git = shutil.which("git", path=environment.get("PATH"))
    if git is None or (commit := running_commit()) is None:
        return
    with suppress(OSError, ValueError, subprocess.SubprocessError):
        located = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
            (git, "rev-parse", "--git-path", STOPPED_MARKER),
            cwd=root,
            env={name: value for name, value in environment.items() if not name.startswith("GIT_")},
            check=True,
            capture_output=True,
            timeout=_GIT_SECONDS,
        )
        (root / os.fsdecode(located.stdout.removesuffix(b"\n"))).write_text(f"{commit}\n", encoding="ascii")
