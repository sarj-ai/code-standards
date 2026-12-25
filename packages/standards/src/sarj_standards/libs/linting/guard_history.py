from dataclasses import dataclass
import re
import shlex
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- read-only Git queries about objects this clone has not downloaded.
from typing import TYPE_CHECKING, Final, override

from pydantic import NonNegativeInt, PositiveInt

from sarj_standards.libs.staged_git import isolated_environment

from .iac_guard_contracts import CONTRACT_PATH, CoreIAC


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_standards.libs.adoption.manifest import Manifest


_PROMISOR: Final = re.compile(r"remote\.(?P<name>.+)\.promisor true")
_LOCAL_GIT: Final = ("--no-replace-objects", "--no-lazy-fetch")
_GIT_TIMEOUT_SECONDS: Final = 10


@dataclass(frozen=True, slots=True)
class UndownloadedHistory:
    count: PositiveInt
    download: str

    @property
    def explanation(self) -> str:
        return (
            f"the Terraform guards were not judged: this partial clone lacks at least {self.count} older "
            "file version(s) they are compared with. Download all older .tf versions once, then run the same command "
            f"again:\n  {self.download}"
        )


class _RecordingCoreIAC(CoreIAC):
    def __init__(self, root: Path, *, staged: bool, requested: dict[str, None]) -> None:
        super().__init__(root, staged=staged)
        self._requested = requested

    @override
    def _run(self, arguments: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        match tuple(arguments):
            case ("cat-file", *_) if stdin is not None:
                self._requested.update(dict.fromkeys(filter(None, stdin.decode().split("\0"))))
            case ("show", name) if ":" in name:
                self._requested[name] = None
            case _:
                pass
        return super()._run(arguments, stdin)


def undownloaded_history(root: Path, adopted: Manifest | None, *, staged: bool) -> UndownloadedHistory | None:
    root = root.resolve()
    if adopted is None or adopted.terraform_guard_contracts is None or (remote := _promisor_remote(root)) is None:
        return None
    requested: dict[str, None] = {}
    try:
        _RecordingCoreIAC(root, staged=staged, requested=requested).prepare()
    except OSError, TypeError, ValueError, subprocess.SubprocessError:
        count = _count_undownloaded(root, tuple(requested))
        return UndownloadedHistory(count, _download_command(remote)) if count else None
    return None


def _promisor_remote(root: Path) -> str | None:
    listed = _git(root, "config", "--type=bool", "--get-regexp", r"^remote\..*\.promisor$")
    names = [match["name"] for line in listed.splitlines() if (match := _PROMISOR.fullmatch(line))]
    return "origin" if "origin" in names else next(iter(names), None)


def _count_undownloaded(root: Path, names: Sequence[str]) -> NonNegativeInt:
    resolved = {oid for name in names if (oid := _git(root, "rev-parse", "--verify", "--quiet", name).strip())}
    return _git(root, "cat-file", "--batch-check", stdin="".join(f"{oid}\n" for oid in resolved)).count(" missing\n")


def _download_command(remote: str) -> str:
    return (
        "git -c log.showRoot=true log --full-history --diff-merges=separate --diff-filter=d --no-renames --format= --raw"
        f" --no-abbrev HEAD -- ':(top)*.tf' ':(top){CONTRACT_PATH}' | cut -d' ' -f4 | sort -u"
        " | git --no-lazy-fetch cat-file --batch-check | sed -n 's/ missing$//p'"
        f" | xargs -r -n 500 git fetch --quiet --no-tags --no-write-fetch-head {shlex.quote(remote)}"
    )


def _git(root: Path, *arguments: str, stdin: str = "") -> str:
    if (git := shutil.which("git")) is None:
        return ""
    try:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed Git argv and a sanitized environment.
            (git, *_LOCAL_GIT, *arguments),
            cwd=root,
            env=isolated_environment(),
            check=False,
            capture_output=True,
            text=True,
            input=stdin,
            timeout=_GIT_TIMEOUT_SECONDS,
        ).stdout
    except OSError, UnicodeError, subprocess.SubprocessError:
        return ""
