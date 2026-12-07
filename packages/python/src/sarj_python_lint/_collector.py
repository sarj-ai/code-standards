from __future__ import annotations

from contextlib import contextmanager
import gc
import threading
from typing import TYPE_CHECKING, final


if TYPE_CHECKING:
    from collections.abc import Generator


@final
class _Collector:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._analyses = 0
        self._may_freeze = False
        self._froze = False
        self._loading = 0
        self._was_enabled = False

    @contextmanager
    def analysis(self) -> Generator[None]:
        with self._lock:
            if self._analyses == 0:
                self._may_freeze = gc.get_freeze_count() == 0
            self._analyses += 1
        try:
            yield
        finally:
            with self._lock:
                self._analyses -= 1
                if self._analyses == 0 and self._froze:
                    gc.unfreeze()
                    self._froze = False

    @contextmanager
    def retained_allocations(self) -> Generator[None]:
        with self._lock:
            if self._loading == 0:
                self._was_enabled = gc.isenabled()
                gc.disable()
            self._loading += 1
        try:
            yield
        finally:
            with self._lock:
                self._loading -= 1
                if self._analyses and self._may_freeze:
                    gc.freeze()
                    self._froze = True
                if self._loading == 0 and self._was_enabled:
                    gc.enable()


_COLLECTOR = _Collector()
analysis = _COLLECTOR.analysis
retained_allocations = _COLLECTOR.retained_allocations
