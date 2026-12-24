from dataclasses import dataclass, field
import os
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Final, NamedTuple


if TYPE_CHECKING:
    from collections.abc import Mapping


_PROC: Final = Path("/proc")
_NANOSECONDS: Final = 1_000_000_000


class _ThreadTime(NamedTuple):
    running: int
    waiting: int


@dataclass(slots=True)
class CpuWaitClock:
    pid: int
    sample_seconds: float
    proc: Path = _PROC
    cpus: int = field(default_factory=lambda: os.process_cpu_count() or 1)
    waited_seconds: float = 0.0
    _sampled_at: float = field(default_factory=monotonic)
    _threads: Mapping[str, _ThreadTime] = field(default_factory=dict[str, _ThreadTime])

    def refresh(self, now: float) -> float:
        elapsed = now - self._sampled_at
        if elapsed < self.sample_seconds or elapsed <= 0:
            return self.waited_seconds
        threads = _thread_times(self.proc, self.pid)
        running = waiting = 0
        for thread, current in threads.items():
            before = self._threads.get(thread, _ThreadTime(0, 0))
            running += max(0, current.running - before.running)
            waiting += max(0, current.waiting - before.waiting)
        self._sampled_at = now
        self._threads = threads
        if waiting:
            served = max(running / (running + waiting), running / (elapsed * _NANOSECONDS * self.cpus))
            self.waited_seconds += elapsed * (1 - min(1.0, served))
        return self.waited_seconds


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
                times = _ThreadTime(int(running), int(waiting))
            except OSError, ValueError:
                continue
            pending.extend(children)
            found[thread.name] = times
    return found
