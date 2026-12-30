from __future__ import annotations

from contextlib import contextmanager
import gc
import threading
from typing import TYPE_CHECKING, Final, final
from weakref import ReferenceType, ref


if TYPE_CHECKING:
    from collections.abc import Generator

    from sarj_python_lint.rules._project_index import ProjectIndexSet


_WORKER_THRESHOLD: Final = 200_000
_MAX_KEPT_FILES: Final = 32


@final
class _Collector:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._analyses = 0
        self._may_freeze = False
        self._froze = False
        self._loading = 0
        self._was_enabled = False
        self._project: ReferenceType[ProjectIndexSet] | None = None
        self._kept_files = 0

    def watch_project(self, project: ProjectIndexSet) -> None:
        self._kept_files += self._files_still_alive()
        self._project = ref(project)

    def _free_finished_project(self) -> None:
        self._kept_files += self._files_still_alive()
        self._project = None
        if self._kept_files > _MAX_KEPT_FILES:
            gc.collect()
            self._kept_files = 0

    def _files_still_alive(self) -> int:
        project = None if self._project is None else self._project()
        return 0 if project is None else len(project.source_units)

    def start_worker(self) -> None:
        with self._lock:
            self._analyses += 1
            self._may_freeze = True
        gc.set_threshold(_WORKER_THRESHOLD, *gc.get_threshold()[1:])

    @contextmanager
    def analysis(self) -> Generator[None]:
        with self._lock:
            if self._analyses == 0:
                self._free_finished_project()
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
start_worker = _COLLECTOR.start_worker
retained_allocations = _COLLECTOR.retained_allocations
watch_project = _COLLECTOR.watch_project
