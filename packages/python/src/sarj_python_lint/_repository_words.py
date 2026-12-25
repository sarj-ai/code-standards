import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed local Git search.
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Sequence


_WORD: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_TIMEOUT_SECONDS: Final = 30
_NO_MATCH: Final = 1
_SCOPES: Final = (("--untracked",), ("--cached",))
_UNMANAGED_SCOPE: Final = ("--no-index",)


def files_with_any_word(path: Path, words: Sequence[str]) -> frozenset[Path] | None:
    if not words or not all(map(_WORD.match, words)) or (git := shutil.which("git")) is None:
        return None
    root = next((parent for parent in path.absolute().parents if (parent / ".git").exists()), None)
    if root is None:
        return None
    marker = root / ".git"
    scopes = (_UNMANAGED_SCOPE,) if marker.is_dir() and not (marker / "HEAD").exists() else _SCOPES
    try:
        return frozenset(root / name for scope in scopes for name in _search(git, root, scope, words))
    except OSError, subprocess.SubprocessError:
        return None


def _search(git: str, root: Path, scope: Sequence[str], words: Sequence[str]) -> Sequence[str]:
    patterns = [argument for word in words for argument in ("-e", word)]
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}  # ruff: ignore[banned-api] -- a hook's Git variables would redirect the search to another index.
    command = [
        str(Path(git).resolve()),
        *("-c", "core.fsmonitor=false", "-c", "submodule.recurse=false"),
        *("grep", "-l", "-z", "-w", "-F", "--no-color", "--full-name", *scope, *patterns, "--", "."),
    ]
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed arguments search the enclosing repository.
        command,
        cwd=root,
        env=environment,
        capture_output=True,
        check=False,
        shell=False,
        timeout=_TIMEOUT_SECONDS,
    )
    if completed.returncode not in {0, _NO_MATCH} or completed.stderr:
        raise subprocess.CalledProcessError(completed.returncode, command, stderr=completed.stderr)
    return os.fsdecode(completed.stdout).split("\0")[:-1]
