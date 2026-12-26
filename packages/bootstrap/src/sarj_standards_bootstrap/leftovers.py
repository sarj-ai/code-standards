from contextlib import suppress
import os
from pathlib import Path
import signal
import sys
from typing import Final


RUN_MARKER: Final = "SARJ_STANDARDS_RUN"
_PYTHON_WORKER: Final = b"from multiprocessing.spawn import spawn_main"


def end_workers_without_a_check(run: str) -> None:
    if sys.platform != "linux":
        return
    marker = f"{RUN_MARKER}={run}".encode()
    for process in Path("/proc").glob("[0-9]*"):
        with suppress(OSError, ValueError):
            descriptor = os.pidfd_open(int(process.name))
            try:
                if _is_worker_without_a_check(process, marker):
                    signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            finally:
                os.close(descriptor)


def _is_worker_without_a_check(process: Path, marker: bytes) -> bool:
    if not _has_marker(process, marker) or _PYTHON_WORKER not in (process / "cmdline").read_bytes():
        return False
    _, _, after_name = (process / "stat").read_text(encoding="utf-8", errors="replace").rpartition(")")
    _, parent, *_ = after_name.split()
    return not _has_marker(process.with_name(parent), marker)


def _has_marker(process: Path, marker: bytes) -> bool:
    try:
        return marker in (process / "environ").read_bytes().split(b"\0")
    except OSError:
        return False
