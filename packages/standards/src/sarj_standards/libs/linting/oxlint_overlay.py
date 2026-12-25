from contextlib import contextmanager, suppress
import json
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
_SELECTED_CONFIG: Final = Path(__file__).parents[2] / "configs" / "oxlint-selected-config.mts"
_GENERATED: Final = re.compile(
    r'import \{ createSelectedConfig \} from "file:[^"\n]*/oxlint-selected-config\.mts";\n'
    r"const config = await createSelectedConfig\((?P<payload>\{[^\n]*\})\);\n"
    r"export default (?:config|\{ \.\.\.config, ignorePatterns: \[\] \});\n"
)
_GIT_TIMEOUT_SECONDS: Final = 5


@contextmanager
def generated_config(directory: Path, payload: Mapping[str, object], *, discover_ignored: bool) -> Generator[Path]:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix=_PREFIX, suffix=_SUFFIX, dir=directory) as overlay:
        _hold(overlay)
        export = "{ ...config, ignorePatterns: [] }" if discover_ignored else "config"
        overlay.write(
            f"import {{ createSelectedConfig }} from {json.dumps(_SELECTED_CONFIG.as_uri())};\n"
            f"const config = await createSelectedConfig({json.dumps(payload)});\n"
            f"export default {export};\n"
        )
        overlay.flush()
        yield Path(overlay.name)


def is_generated_config(path: Path) -> bool:
    return path.name.startswith(_PREFIX) and path.suffix == _SUFFIX


def remove_configs_of_killed_checks(directories: Iterable[Path], *, root: Path) -> None:
    for directory in set(directories):
        for path in directory.glob(f"{_PREFIX}*{_SUFFIX}"):
            with suppress(OSError, UnicodeError):
                if not path.is_symlink() and _belongs_to_a_killed_check(path) and _is_untracked(path, root):
                    path.unlink()


def _belongs_to_a_killed_check(path: Path) -> bool:
    with path.open("r+", encoding="utf-8", newline="") as leftover:
        return _is_generated(leftover.read()) and _hold(leftover)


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
