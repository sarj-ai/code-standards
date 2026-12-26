from contextlib import suppress
import os
from pathlib import Path
import signal
import sys
import time
from typing import Final


_ADOPT_ORPHANED_DESCENDANTS: Final = 36
_END_THEMSELVES_SECONDS: Final = 2
_GIVE_UP_SECONDS: Final = 10
_POLL_SECONDS: Final = 0.05


def adopt_leftovers() -> None:
    if sys.platform != "linux":
        return
    with suppress(ImportError, OSError, AttributeError):
        import ctypes  # ruff: ignore[import-outside-top-level] -- a Python without ctypes must still check.

        ctypes.CDLL(None).prctl(_ADOPT_ORPHANED_DESCENDANTS, ctypes.c_ulong(1), 0, 0, 0)


def end_leftovers(*, poll_seconds: float = _POLL_SECONDS) -> None:
    started = time.monotonic()
    while (waited := time.monotonic() - started) < _GIVE_UP_SECONDS:
        try:
            ended, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if ended:
            continue
        if waited >= _END_THEMSELVES_SECONDS:
            for child in _children():
                with suppress(ProcessLookupError):
                    os.kill(child, signal.SIGKILL)
        time.sleep(poll_seconds)


def _children() -> tuple[int, ...]:
    children: list[int] = []
    for listing in Path("/proc/self/task").glob("*/children"):
        with suppress(OSError):
            children.extend(map(int, listing.read_text(encoding="ascii").split()))
    return tuple(children)
