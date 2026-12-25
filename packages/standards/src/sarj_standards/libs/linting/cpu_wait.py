from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- callers pass a fixed argv and environment.
import sys
from time import monotonic
from typing import TYPE_CHECKING, Final, NamedTuple, Self

from pydantic import NonNegativeInt


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import timedelta


_PROC: Final = Path("/proc")
_NANOSECONDS: Final = 1_000_000_000
_IDLE_FIELDS: Final = slice(3, 5)
_TIME_FIELDS: Final = 8
_RUNNABLE: Final = "R"
_SAMPLES_PER_LIMIT: Final = 20
_COLLECT_SECONDS: Final = 1.0


class _ThreadTime(NamedTuple):
    running: int
    waiting: int
    runnable: bool = False
    still_queued: NonNegativeInt = 0

    def since(self, before: _ThreadTime, elapsed: float) -> _ThreadTime:
        if self.runnable and (self.running, self.waiting) == (before.running, before.waiting):
            return self._replace(still_queued=before.still_queued + int(elapsed * _NANOSECONDS))
        return self


@dataclass(slots=True)
class CpuWaitClock:
    pid: int
    sample_seconds: float
    proc: Path
    cpus: frozenset[int]
    _sampled_at: float
    _busy: float | None
    _threads: Mapping[str, _ThreadTime] = field(default_factory=dict[str, _ThreadTime])
    waited_seconds: float = 0.0

    @classmethod
    def start(
        cls, pid: int, sample_seconds: float, now: float, *, proc: Path = _PROC, cpus: frozenset[int] | None = None
    ) -> Self:
        allowed = _allowed_cpus() if cpus is None else cpus
        return cls(pid, sample_seconds, proc, allowed, now, _busy_seconds(proc, allowed))

    def refresh(self, now: float) -> float:
        elapsed = now - self._sampled_at
        if elapsed < self.sample_seconds or elapsed <= 0:
            return self.waited_seconds
        busy = _busy_seconds(self.proc, self.cpus)
        running = waiting = 0
        threads: dict[str, _ThreadTime] = {}
        for thread, sampled in _thread_times(self.proc, self.pid).items():
            before = self._threads.get(thread, _ThreadTime(0, 0))
            current = threads[thread] = sampled.since(before, elapsed)
            running += max(0, current.running - before.running)
            waiting += max(0, current.waiting + current.still_queued - before.waiting - before.still_queued)
        if busy is not None and self._busy is not None:
            used = running / _NANOSECONDS / elapsed
            wanted = min(len(self.cpus), used + waiting / _NANOSECONDS / elapsed)
            missed = (wanted - used) / max(1.0, wanted)
            taken_by_others = ((busy - self._busy) / elapsed - used) / len(self.cpus)
            self.waited_seconds += elapsed * min(1.0, max(0.0, min(missed, taken_by_others)))
        self._sampled_at = now
        self._threads = threads
        self._busy = busy
        return self.waited_seconds


def run_without_counting_cpu_wait(
    argv: Sequence[str],
    *,
    environment: Mapping[str, str],
    stdin: bytes | None,
    limit: timedelta,
    wall_limit: timedelta,
) -> subprocess.CompletedProcess[bytes]:
    with subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv from the caller and shell stays disabled.
        argv,
        env=environment,
        stdin=None if stdin is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            return _collect(process, stdin, limit, wall_limit)
        except BaseException:
            process.kill()
            raise


def _collect(
    process: subprocess.Popen[bytes], stdin: bytes | None, limit: timedelta, wall_limit: timedelta
) -> subprocess.CompletedProcess[bytes]:
    started = monotonic()
    clock = CpuWaitClock.start(process.pid, limit.total_seconds() / _SAMPLES_PER_LIMIT, started)
    allowed = min(limit, wall_limit).total_seconds()
    pending = stdin
    while (left := started + allowed - monotonic()) > 0:
        try:
            stdout, stderr = process.communicate(pending, timeout=min(clock.sample_seconds, left))
        except subprocess.TimeoutExpired:
            pending = None
            allowed = min(limit.total_seconds() + clock.refresh(monotonic()), wall_limit.total_seconds())
        else:
            return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
    if process.poll() is None:
        raise subprocess.TimeoutExpired(process.args, round(monotonic() - started, 1))
    stdout, stderr = process.communicate(timeout=_COLLECT_SECONDS)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def _allowed_cpus() -> frozenset[int]:
    if sys.platform == "linux":
        return frozenset(os.sched_getaffinity(0))
    return frozenset(range(os.cpu_count() or 1))


def _busy_seconds(proc: Path, cpus: frozenset[int]) -> float | None:
    names = {f"cpu{cpu}" for cpu in cpus}
    ticks = 0
    try:
        for line in (proc / "stat").read_text(encoding="ascii").splitlines():
            name, *fields = line.split()
            if name in names:
                times = [int(value) for value in fields[:_TIME_FIELDS]]
                ticks += sum(times) - sum(times[_IDLE_FIELDS])
        return ticks / os.sysconf("SC_CLK_TCK")
    except AttributeError, OSError, ValueError:
        return None


def _thread_times(proc: Path, pid: int) -> dict[str, _ThreadTime]:
    found: dict[str, _ThreadTime] = {}
    pending = [str(pid)]
    seen: set[str] = set()
    while pending:
        process = pending.pop()
        if process in seen:
            continue
        seen.add(process)
        try:
            threads = sorted((proc / process / "task").iterdir())
        except OSError:
            continue
        for thread in threads:
            try:
                running, waiting, _slices = (thread / "schedstat").read_text(encoding="ascii").split()
                children = (thread / "children").read_text(encoding="ascii").split()
                state = (thread / "stat").read_text(encoding="utf-8", errors="replace").rpartition(")")[2].split()[0]
                times = _ThreadTime(int(running), int(waiting), state == _RUNNABLE)
            except OSError, ValueError, IndexError:
                continue
            pending.extend(children)
            found[thread.name] = times
    return found
