from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- one fixed read-only Git query.
import sys
import tempfile
from typing import IO, TYPE_CHECKING, Final

from sarj_standards.libs.staged_git import isolated_environment, staged_environment


if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping


_PREFIX: Final = ".sarj-oxlint-held-"
_SUFFIX: Final = ".mts"
_RUN_ID: Final = re.compile(r"[0-9a-f]{16}")
_TAGGED_NAME: Final = re.compile(rf"{_PREFIX}[0-9a-f]{{16}}-(?P<digest>[0-9a-f]{{64}})-")
_SELECTED_CONFIG: Final = Path(__file__).parents[2] / "configs" / "oxlint-selected-config.mts"
_GENERATED: Final = re.compile(
    r'import \{ createSelectedConfig \} from "file:[^"\n]*/oxlint-selected-config\.mts";\n'
    r"const config = await createSelectedConfig\((?P<payload>\{[^\n]*\})\);\n"
    r"export default (?:config|\{ \.\.\.config, ignorePatterns: \[\] \});\n"
)
_GIT_TIMEOUT_SECONDS: Final = 5


@dataclass(slots=True)
class WatchedFolder:
    path: Path
    status: str
    changed_by_others: bool = False

    def compare(self) -> None:
        self.changed_by_others = self.changed_by_others or file_status(self.path) != self.status


_WATCHED: Final[ContextVar[WatchedFolder | None]] = ContextVar("watched_folder", default=None)


@contextmanager
def watched_folder(path: Path) -> Generator[WatchedFolder]:
    folder = WatchedFolder(path.resolve(), file_status(path))
    with _WATCHED.set(folder):
        yield folder


@contextmanager
def _own_edit(directory: Path) -> Generator[None]:
    folder = _WATCHED.get()
    if folder is None or folder.path != directory.resolve():
        yield
        return
    folder.compare()
    try:
        yield
    finally:
        folder.status = file_status(folder.path)


def file_status(path: Path) -> str:
    status = path.stat()
    return f"{status.st_size}:{status.st_mtime_ns}:{status.st_ctime_ns}:{status.st_ino}"


@contextmanager
def generated_config(directory: Path, payload: Mapping[str, object], *, discover_ignored: bool) -> Generator[Path]:
    run = os.environ.get("SARJ_STANDARDS_RUN", "")  # ruff: ignore[banned-api] -- Bootstrap identifies its supervised attempt.
    export = "{ ...config, ignorePatterns: [] }" if discover_ignored else "config"
    contents = (
        f"import {{ createSelectedConfig }} from {json.dumps(_SELECTED_CONFIG.as_uri())};\n"
        f"const config = await createSelectedConfig({json.dumps(payload)});\n"
        f"export default {export};\n"
    )
    prefix = f"{_PREFIX}{run}-{_config_digest(contents)}-" if _RUN_ID.fullmatch(run) else _PREFIX
    with _own_edit(directory):
        overlay = tempfile.NamedTemporaryFile(  # ruff: ignore[open-file-without-context-manager] -- closing it is an edit of the folder too.
            "w", encoding="utf-8", prefix=prefix, suffix=_SUFFIX, dir=directory
        )
    try:
        _hold(overlay)
        overlay.write(contents)
        overlay.flush()
        yield Path(overlay.name)
    finally:
        with _own_edit(directory):
            overlay.close()


def is_generated_config(path: Path) -> bool:
    return path.name.startswith(_PREFIX) and path.suffix == _SUFFIX


def remove_configs_of_killed_checks(directories: Iterable[Path], *, root: Path) -> None:
    for directory in set(directories):
        for path in directory.glob(f"{_PREFIX}*{_SUFFIX}"):
            _remove_orphaned_config(path, root)


def remove_configs_of_retried_check(root: Path, run: str) -> None:
    active_run = os.environ.get("SARJ_STANDARDS_RUN", "")  # ruff: ignore[banned-api] -- Bootstrap identifies its supervised attempt.
    if run == active_run or not all(map(_RUN_ID.fullmatch, (run, active_run))):
        return
    from sarj_standards.libs.adoption.doctor import authored_files  # ruff: ignore[import-outside-top-level] -- only an OOM retry needs discovery here.

    prefix = f"{_PREFIX}{run}-"
    for path in authored_files(root):
        if path.name.startswith(prefix) and path.suffix == _SUFFIX and _TAGGED_NAME.match(path.name):
            _remove_orphaned_config(path, root)


def _remove_orphaned_config(path: Path, root: Path) -> None:
    with suppress(OSError, UnicodeError):
        if path.is_symlink() or not path.is_file():
            return
        with path.open("r+", encoding="utf-8", newline="") as leftover:
            opened = os.fstat(leftover.fileno())
            if _is_unmodified_config(path, leftover.read()) and _hold(leftover) and _is_untracked(path, root):
                current = path.lstat()
                if (
                    os.path.samestat(opened, current)
                    and opened.st_size == current.st_size
                    and opened.st_mtime_ns == current.st_mtime_ns
                    and opened.st_ctime_ns == current.st_ctime_ns
                ):
                    path.unlink()


def _config_digest(contents: str) -> str:
    return sha256(contents.encode("utf-8")).hexdigest()


def _is_unmodified_config(path: Path, contents: str) -> bool:
    tagged = _TAGGED_NAME.match(path.name)
    return _is_generated(contents) and (tagged is None or tagged["digest"] == _config_digest(contents))


def _is_generated(text: str) -> bool:
    if (generated := _GENERATED.fullmatch(text)) is None:
        return False
    try:
        json.loads(generated["payload"])
    except ValueError:
        return False
    return True


def _hold(handle: IO[str]) -> bool:
    if sys.platform == "win32":
        return False
    import fcntl  # ruff: ignore[import-outside-top-level] -- fcntl is POSIX-only and unavailable on win32.

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _is_untracked(path: Path, root: Path) -> bool:
    if (git := shutil.which("git")) is None:
        return False
    argv = (git, "--literal-pathspecs", "ls-files", "--others", "-z", "--", str(path))
    try:
        listings = [
            subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
                argv, cwd=root, env=environment, check=False, capture_output=True, timeout=_GIT_TIMEOUT_SECONDS
            )
            for environment in (isolated_environment(), staged_environment(root))
        ]
    except OSError, ValueError, subprocess.TimeoutExpired:
        return False
    return all(listed.returncode == 0 and listed.stdout for listed in listings)
