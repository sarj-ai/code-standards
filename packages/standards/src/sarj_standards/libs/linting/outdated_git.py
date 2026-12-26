from dataclasses import dataclass
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git version queries.
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.staged_git import isolated_environment


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


_REQUIRED_OPTION: Final = "--no-lazy-fetch"
_FIRST_VERSION: Final = "2.45"
_USAGE_EXIT: Final = 129
_LIMIT_SECONDS: Final = 5


@dataclass(frozen=True, slots=True)
class OutdatedGit:
    executable: str
    version: str
    only_without_path: bool

    @property
    def explanation(self) -> str:
        if self.only_without_path:
            return (
                f"{self.executable} runs {self.version} when PATH is not set, and the repository checks start it that "
                f"way. They need Git {_FIRST_VERSION} or newer ({_REQUIRED_OPTION}), so they cannot finish and a repeat "
                f"does not help. Make {self.executable} start the newer Git by its full path"
            )
        return (
            f"{self.executable} is {self.version}. The checks need Git {_FIRST_VERSION} or newer "
            f"({_REQUIRED_OPTION}), so they cannot finish and a repeat does not help. "
            "Install a newer Git, or put one first in PATH"
        )


def find_outdated_git(root: Path) -> OutdatedGit | None:
    if (git := shutil.which("git")) is None:
        return None
    environment = isolated_environment()
    without_path = {name: value for name, value in environment.items() if name != "PATH"}
    for candidate in (environment, without_path):
        try:
            if _rejects_required_option(git, root, candidate):
                version = _run(git, root, candidate, "--version").stdout.strip() or "an old Git"
                return OutdatedGit(git, version, only_without_path=candidate is without_path)
        except OSError, UnicodeError, subprocess.SubprocessError:
            continue
    return None


def _rejects_required_option(git: str, root: Path, environment: Mapping[str, str]) -> bool:
    result = _run(git, root, environment, _REQUIRED_OPTION, "--version")
    return result.returncode == _USAGE_EXIT and f"unknown option: {_REQUIRED_OPTION}" in result.stderr


def _run(git: str, root: Path, environment: Mapping[str, str], *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
        (git, *arguments),
        cwd=root,
        env=dict(environment),
        check=False,
        capture_output=True,
        text=True,
        timeout=_LIMIT_SECONDS,
    )
