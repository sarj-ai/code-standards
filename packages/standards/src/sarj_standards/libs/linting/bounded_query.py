from contextlib import nullcontext
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- callers pass a fixed argv and environment.
from tempfile import TemporaryFile
from time import monotonic
from typing import TYPE_CHECKING, Final, Self

from pydantic import NonNegativeInt


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


_PROC: Final = Path("/proc")
_NANOSECONDS: Final = 1_000_000_000
_RUNNABLE: Final = "R"
_BLOCKED: Final = "D"
_ASLEEP: Final = "S"
_SAMPLE: Final = timedelta(milliseconds=100)


@dataclass(frozen=True, slots=True)
class _Schedule:
    running: NonNegativeInt = 0
    waiting: NonNegativeInt = 0
    state: str = ""


@dataclass(slots=True)
class QueueClock:
    leader: Path
    _started: float
    _changed_at: float
    _sampled_at: float
    _last: _Schedule = _Schedule()
    _seen_blocked: float = 0.0
    _seen_asleep: float = 0.0

    @classmethod
    def start(cls, pid: int, now: float, *, proc: Path = _PROC) -> Self:
        return cls(proc / str(pid) / "task" / str(pid), now, now, now)

    def waited(self, now: float) -> timedelta:
        current = _schedule(self.leader)
        if current.state == _BLOCKED:
            self._seen_blocked += now - self._sampled_at
        elif current.state == _ASLEEP:
            self._seen_asleep += now - self._sampled_at
        self._sampled_at = now
        if current != self._last:
            self._last, self._changed_at = current, now
        still_queued = now - self._changed_at if current.state == _RUNNABLE else 0.0
        queued = current.waiting / _NANOSECONDS + still_queued
        off_cpu = max(0.0, now - self._started - current.running / _NANOSECONDS - queued)
        return timedelta(seconds=queued + off_cpu * self._blocked_share())

    def _blocked_share(self) -> float:
        seen = self._seen_blocked + self._seen_asleep
        return self._seen_blocked / seen if seen else 0.0


def run_bounded_query(
    argv: Sequence[str],
    *,
    environment: Mapping[str, str],
    stdin: bytes | None,
    limit: timedelta,
    wall_limit: timedelta,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[bytes]:
    with nullcontext() if stdin is None else TemporaryFile() as source:
        if source is not None and stdin is not None:
            source.write(stdin)
            source.seek(0)
        with subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv from the caller and shell stays disabled.
            argv,
            cwd=cwd,
            env=environment,
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as process:
            try:
                return _collect(process, limit, wall_limit)
            except BaseException:
                process.kill()
                raise


def _collect(
    process: subprocess.Popen[bytes], limit: timedelta, wall_limit: timedelta
) -> subprocess.CompletedProcess[bytes]:
    started = monotonic()
    clock = QueueClock.start(process.pid, started)
    while True:
        try:
            stdout, stderr = process.communicate(timeout=min(_SAMPLE, limit).total_seconds())
        except subprocess.TimeoutExpired:
            now = monotonic()
            elapsed = timedelta(seconds=now - started)
            if elapsed >= min(limit + clock.waited(now), wall_limit):
                raise subprocess.TimeoutExpired(process.args, round(elapsed.total_seconds(), 1)) from None
        else:
            return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def _schedule(thread: Path) -> _Schedule:
    try:
        running, waiting, _slices = (thread / "schedstat").read_text(encoding="ascii").split()
        state = (thread / "stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()[0]
        return _Schedule(int(running), int(waiting), state)
    except OSError, ValueError, IndexError:
        return _Schedule()
