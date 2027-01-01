from collections.abc import Sequence
import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed local Git search.
from typing import Final


_WORD: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_TIMEOUT_SECONDS: Final = 30
_NO_MATCH: Final = 1
_QUALIFIED: Final = 2
_SCOPES: Final[Sequence[Sequence[str]]] = ((), ("--untracked",), ("--cached",))
_ESCAPES: Final = ("", "n", "r", "t")
_UNMANAGED_SCOPE: Final = ("--no-index",)


def module_file(path: Path, module: str) -> Path | None:
    parts = module.split(".")
    root = next((parent for parent in path.absolute().parents if (parent / ".git").exists()), None)
    if (
        root is None
        or len(parts) < _QUALIFIED
        or parts[0] not in path.absolute().relative_to(root).parts[:-1]
        or not all(map(_WORD.match, parts))
        or (git := shutil.which("git")) is None
    ):
        return None
    below = "/".join(parts)
    patterns = [f":(glob)**/{below}{ending}" for ending in (".py", "/__init__.py")]
    try:
        names = _git(git, root, ("ls-files", "-z", "--", *patterns), pathspecs="--no-literal-pathspecs")
    except OSError, subprocess.SubprocessError:
        return None
    match set(names):
        case found if len(found) == 1 and (file := root / found.pop()).is_file() and not file.is_symlink():
            return file
        case _:
            return None


def is_only_module(path: Path, module: str, found: Path) -> bool:
    parts = module.split(".")
    root = next((parent for parent in path.absolute().parents if (parent / ".git").exists()), None)
    if root is None or (git := shutil.which("git")) is None:
        return True
    try:
        patterns = [f":(glob)**/{'/'.join(parts)}{ending}" for ending in (".py", "/__init__.py")]
        names = _git(git, root, ("ls-files", "-z", "--", *patterns), pathspecs="--no-literal-pathspecs")
    except OSError, subprocess.SubprocessError:
        return False
    return all((root / name).resolve() == found.resolve() for name in names)


def checkout_files(root: Path) -> Sequence[Path]:
    if (git := shutil.which("git")) is None:
        return ()
    try:
        names = _git(git, root, ("ls-files", "-z", "--cached", "--others", "--exclude-standard"))
    except OSError, subprocess.SubprocessError:
        return ()
    return [root / name for name in names]


def has_unstaged_changes(root: Path, files: Sequence[Path]) -> bool:
    if not files or (git := shutil.which("git")) is None:
        return False
    names = [file.relative_to(root).as_posix() for file in files]
    try:
        return bool(_git(git, root, ("diff", "--name-only", "-z", "--no-ext-diff", "--", *names)))
    except OSError, subprocess.SubprocessError:
        return True


def is_in_a_repository(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in path.absolute().parents)


def files_with_any_word(path: Path, words: Sequence[str]) -> frozenset[Path] | None:
    if not words or not all(map(_WORD.match, words)) or (git := shutil.which("git")) is None:
        return None
    roots = [parent for parent in path.absolute().parents if (parent / ".git").exists()]
    if len(roots) != 1 or (roots[0] / ".gitmodules").exists():
        return None
    root = roots[0]
    marker = root / ".git"
    managed = not marker.is_dir() or (marker / "HEAD").exists()
    try:
        names = {
            name
            for scope in (_SCOPES if managed else (_UNMANAGED_SCOPE,))
            for name in _search(git, root, scope, words)
            if root / name != path.absolute()
        }
        if managed and names and _git(git, root, ("diff", "--name-only", "-z", "--no-ext-diff", "--", *sorted(names))):
            return None
    except OSError, subprocess.SubprocessError:
        return None
    return frozenset(root / name for name in names)


def _search(git: str, root: Path, scope: Sequence[str], words: Sequence[str]) -> Sequence[str]:
    patterns = [argument for word in words for escape in _ESCAPES for argument in ("-e", escape + word)]
    return _git(git, root, ("grep", "-l", "-z", "-w", "-F", "--no-color", "--full-name", *scope, *patterns, "--", "."))


def _git(git: str, root: Path, arguments: Sequence[str], *, pathspecs: str = "--literal-pathspecs") -> Sequence[str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}  # ruff: ignore[banned-api] -- a hook's Git variables would redirect the search to another index.
    command = [
        str(Path(git).resolve()),
        *(pathspecs, "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "submodule.recurse=false"),
        *arguments,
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
