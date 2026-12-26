from contextlib import suppress
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import sys
from typing import Final, Self


RUN_MARKER: Final = "SARJ_STANDARDS_RUN"
_PROCESSES: Final = Path("/proc")
_PYTHON_WORKER: Final = b"from multiprocessing.spawn import spawn_main"
_FIELDS_BETWEEN_PARENT_AND_START: Final = 17


@dataclass(frozen=True, slots=True)
class _Origin:
    parent: str
    started: int

    @classmethod
    def of(cls, process: str) -> Self:
        _, _, after_name = (_PROCESSES / process / "stat").read_text(encoding="utf-8", errors="replace").rpartition(")")
        _, parent, *others = after_name.split()
        started, *_ = others[_FIELDS_BETWEEN_PARENT_AND_START:]
        return cls(parent, int(started))


def end_workers_without_a_check(run: str) -> None:
    if sys.platform != "linux":
        return
    marker = f"{RUN_MARKER}={run}".encode()
    for process in _PROCESSES.glob("[0-9]*"):
        with suppress(AttributeError, OSError, ValueError):
            descriptor = os.pidfd_open(int(process.name))
            try:
                if _is_worker(process, marker) and _was_adopted_by_an_older_process(process.name):
                    signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            finally:
                os.close(descriptor)


def _is_worker(process: Path, marker: bytes) -> bool:
    return (
        marker in (process / "environ").read_bytes().split(b"\0")
        and _PYTHON_WORKER in (process / "cmdline").read_bytes()
    )


def _was_adopted_by_an_older_process(worker: str) -> bool:
    return _Origin.of(_Origin.of(worker).parent).started <= _Origin.of("self").started
