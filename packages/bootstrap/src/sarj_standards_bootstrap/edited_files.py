from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git argv.
import tempfile
import time
from typing import IO, TYPE_CHECKING, Final, Self


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


QUERY_INTERVAL_SECONDS: Final = 30.0
SETTLED_SECONDS: Final = 60.0
_CONFIRM_SECONDS: Final = 10
_STOP_SECONDS: Final = 2
_SHOWN_FILES: Final = 10
_ORDINARY_ENTRY_FIELDS: Final = 9
_STATUS: Final = (
    "status",
    "--porcelain=v2",
    "-z",
    "--untracked-files=no",
    "--no-renames",
    "--ignore-submodules=all",
)
_CONTENT_CHANGES: Final = (
    "--literal-pathspecs",
    "-c",
    "diff.autoRefreshIndex=false",
    "diff",
    "--no-ext-diff",
    "--no-textconv",
    "--numstat",
    "-z",
    "--no-renames",
)
_BINARY: Final = "-"
_NOT_EDITED: Final = frozenset({".", "A"})


class EditedFilesError(Exception):  # sarj-noqa: SARJ542 -- Leaves the queue wait from inside its polling callback.
    pass


@dataclass(frozen=True, slots=True)
class _Query:
    asked_at: float
    output: IO[bytes]
    process: subprocess.Popen[bytes]

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=_STOP_SECONDS)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.output.close()


class EditedFilesCheck:
    def __init__(
        self,
        root: Path,
        environment: Mapping[str, str],
        *,
        interval: float = QUERY_INTERVAL_SECONDS,
        settled: float = SETTLED_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._root = root
        self._environment = _git_environment(environment)
        self._interval = interval
        self._settled = settled
        self._clock = clock
        self._git = shutil.which("git", path=environment.get("PATH")) if (root / ".git").exists() else None
        self._query: _Query | None = None
        self._next_query_at = clock()
        self._edited_since: dict[str, float] = {}

    @property
    def asking(self) -> bool:
        return self._query is not None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_error: object) -> None:
        self.stop()

    def stop(self) -> None:
        self._git = None
        if self._query is not None:
            self._query.stop()
            self._query = None

    def __call__(self) -> None:
        if self._git is None:
            return
        try:
            self._poll(self._git)
        except OSError, ValueError, subprocess.SubprocessError:
            self.stop()

    def _poll(self, git: str) -> None:
        if self._query is None:
            if (now := self._clock()) >= self._next_query_at:
                self._next_query_at = now + self._interval
                self._query = self._ask(git, now)
            return
        query = self._query
        if query.process.poll() is None:
            return
        if query.process.returncode != 0:
            self.stop()
            return
        query.output.seek(0)
        edited = edited_after_staging(query.output.read())
        query.stop()
        self._query = None
        self._edited_since = {path: self._edited_since.get(path, query.asked_at) for path in edited}
        settled = [path for path, since in self._edited_since.items() if query.asked_at - since >= self._settled]
        if settled and not self._merging(git) and (refused := self._refused_by_the_check(git, settled)):
            raise EditedFilesError(_message(refused))

    def _ask(self, git: str, now: float) -> _Query:
        output = tempfile.TemporaryFile()  # ruff: ignore[open-file-without-context-manager] -- a later poll reads it and _Query.stop closes it.
        process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
            (git, *_STATUS),
            cwd=self._root,
            env=self._environment,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.DEVNULL,
        )
        return _Query(now, output, process)

    def _merging(self, git: str) -> bool:
        answer = self._answer((git, "rev-parse", "--git-path", "MERGE_HEAD"))
        return (self._root / os.fsdecode(answer.removesuffix(b"\n"))).exists()

    def _refused_by_the_check(self, git: str, paths: Sequence[str]) -> tuple[str, ...]:
        rows = self._answer((git, *_CONTENT_CHANGES, "--", *paths)).decode("utf-8", errors="surrogateescape")
        changes = (row.split("\t", 2) for row in rows.split("\0") if row)
        return tuple(path for added, _, path in changes if added != _BINARY)

    def _answer(self, command: Sequence[str]) -> bytes:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
            command,
            cwd=self._root,
            env=self._environment,
            check=True,
            capture_output=True,
            timeout=_CONFIRM_SECONDS,
        ).stdout


def _git_environment(environment: Mapping[str, str]) -> dict[str, str]:
    kept = {
        name: value for name, value in environment.items() if name == "GIT_INDEX_FILE" or not name.startswith("GIT_")
    }
    return {**kept, "GIT_OPTIONAL_LOCKS": "0"}


def edited_after_staging(status: bytes) -> tuple[str, ...]:
    entries = (
        entry.split(" ", _ORDINARY_ENTRY_FIELDS - 1)
        for entry in status.decode("utf-8", errors="surrogateescape").split("\0")
    )
    return tuple(
        entry[-1]
        for entry in entries
        if len(entry) == _ORDINARY_ENTRY_FIELDS
        and entry[0] == "1"
        and entry[1][0] != "."
        and entry[1][1] not in _NOT_EDITED
    )


def _message(paths: Sequence[str]) -> str:
    shown = ", ".join(paths[:_SHOWN_FILES]).encode("utf-8", errors="replace").decode("utf-8")
    more = f" and {len(paths) - _SHOWN_FILES} more" if len(paths) > _SHOWN_FILES else ""
    return (
        "Not checked: these staged files also have changes that are not staged. The check refuses that, so it stopped "
        f"waiting for a slot and your code was not judged: {shown}{more}. Stage the versions "
        "you want with `git add`, run the same command again, and leave staged files alone until it ends.\n"
    )
