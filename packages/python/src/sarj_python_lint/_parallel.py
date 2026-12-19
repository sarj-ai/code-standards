from __future__ import annotations

from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import gc
import multiprocessing
from pathlib import Path
from typing import TYPE_CHECKING

from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._collector import retained_allocations
from sarj_python_lint._prepared_sources import NeedsSerialSourceError, PreparedSourceInputs
from sarj_python_lint.rule_base import Diagnostic, ProjectRule, Rule
from sarj_python_lint.rules._local_source import LOCAL_SOURCE_CACHE_LIMIT
from sarj_python_lint.rules._paths import clear_path_caches
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from sarj_python_lint._prepared_sources import PreparedSourceSnapshot
    from sarj_python_lint.rules._literal_domains import LiteralDomainIndex
    from sarj_python_lint.rules._project_index import ProjectSourceSnapshot


type _ResolutionKey = tuple[Path, str | None, int]

_PROC = Path("/proc")
_CGROUP = Path("/sys/fs/cgroup")
_UNIFIED_CGROUP = "0::"
_BYTES_PER_KIB = 1024
_WORKER_PEAK_PER_PARENT_RESIDENT = 1.05
_PARENT_GROWTH_PER_RESIDENT = 0.15
_MEMORY_FLOOR_BYTES = 1 << 30
_MULTIPROCESSING_HELPERS = (b"multiprocessing.resource_tracker", b"multiprocessing.forkserver")


@dataclass(frozen=True, slots=True)
class MemoryReading:
    resident: int
    available: int
    external_processes: bool


def read_memory() -> MemoryReading | None:
    try:
        resident = _kib_field(_PROC / "self/status", "VmRSS:")
        available = _kib_field(_PROC / "meminfo", "MemAvailable:")
        headroom = _cgroup_headroom()
        external = _external_processes()
    except OSError, ValueError:
        return None
    if resident is None or available is None or headroom is None:
        return None
    return MemoryReading(resident, min([available, *headroom]), external)


def warm_handoff_fits(workers: int) -> bool:
    reading = read_memory()
    if reading is None or reading.external_processes:
        return False
    worker_peak = reading.resident * _WORKER_PEAK_PER_PARENT_RESIDENT
    parent_growth = reading.resident * _PARENT_GROWTH_PER_RESIDENT
    return workers * worker_peak + parent_growth + _MEMORY_FLOOR_BYTES <= reading.available


def _kib_field(path: Path, name: str) -> int | None:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(name) and (fields := line.removeprefix(name).split()):
            return int(fields[0]) * _BYTES_PER_KIB
    return None


def _cgroup_headroom() -> list[int] | None:
    lines = (_PROC / "self/cgroup").read_text(encoding="utf-8").splitlines()
    group = next((line.removeprefix(_UNIFIED_CGROUP) for line in lines if line.startswith(_UNIFIED_CGROUP)), None)
    if group is None:
        return None
    headroom: list[int] = []
    directory = _CGROUP / group.strip("/")
    while True:
        limit = _memory_limit(directory)
        if limit is not None:
            headroom.append(max(0, limit - int((directory / "memory.current").read_text(encoding="utf-8"))))
        if directory == _CGROUP:
            return headroom
        directory = directory.parent


def _memory_limit(directory: Path) -> int | None:
    host_root = directory == _CGROUP and not (directory / "memory.max").exists()
    if host_root or "memory" not in (directory / "cgroup.controllers").read_text(encoding="utf-8").split():
        return None
    limit = (directory / "memory.max").read_text(encoding="utf-8").strip()
    return None if limit == "max" else int(limit)


def _external_processes() -> bool:
    for task in (_PROC / "self/task").iterdir():
        for child in (task / "children").read_text(encoding="utf-8").split():
            try:
                command = (_PROC / child / "cmdline").read_bytes()
            except FileNotFoundError, ProcessLookupError:
                continue
            if command and not any(helper in command for helper in _MULTIPROCESSING_HELPERS):
                return True
    return False


@dataclass
class _WorkerState:
    rules: list[Rule]
    session: AnalysisSession
    needs_serial: bool = False


@dataclass(frozen=True, slots=True)
class FrozenResolutions:
    resolutions: tuple[tuple[_ResolutionKey, Path | None], ...]


@dataclass(frozen=True, slots=True)
class _FileResult:
    diagnostics: tuple[Diagnostic, ...]
    needs_serial: bool = False


_state: _WorkerState | None = None


def _initialize(  # ruff: ignore[too-many-positional-parameters] -- worker initializer carries serializable session state.
    rule_types: Sequence[type[Rule]],
    snapshot: ProjectSourceSnapshot | None,
    source_snapshot: PreparedSourceSnapshot | None = None,
    frozen: FrozenResolutions | None = None,
    literal_dependencies: dict[Path, LiteralDomainIndex | None] | None = None,
    judged_rule_codes: frozenset[str] = frozenset(),
) -> None:
    global _state  # ruff: ignore[global-statement] -- each spawned process owns one initialized session.
    rules = [rule_type() for rule_type in rule_types]
    source_inputs = (
        None
        if source_snapshot is None
        else PreparedSourceInputs.from_source_snapshot(source_snapshot, resolves_unrecorded=frozen is not None)
    )
    session = AnalysisSession() if source_inputs is None else AnalysisSession(source_inputs=source_inputs)
    session.judged_rule_codes = judged_rule_codes
    if literal_dependencies is not None:
        session.nominal_project.restore_literal_dependencies(literal_dependencies)
    if frozen is not None:
        session.local_source.restore_resolutions(frozen.resolutions)
    _state = _WorkerState(rules, session)
    try:
        with retained_allocations():
            _prepare_worker(_state, snapshot, source_inputs=source_inputs)
    except NeedsSerialSourceError:
        _state.needs_serial = True
    gc.freeze()


def _prepare_worker(
    state: _WorkerState,
    snapshot: ProjectSourceSnapshot | None,
    *,
    source_inputs: PreparedSourceInputs | None,
) -> None:
    for rule in state.rules:
        rule.prepare_session(state.session)
    clear_path_caches()
    project = None
    if snapshot is not None:
        project = ProjectIndexSet.from_source_snapshot(snapshot, sealed=source_inputs is not None)
    state.session.project = project
    for rule in state.rules:
        if isinstance(rule, ProjectRule) and project is not None:
            rule.prepare(project)


def _check_file(item: tuple[Path, str | None]) -> _FileResult:
    from sarj_python_lint.__main__ import check_source  # ruff: ignore[import-outside-top-level] -- keep spawn targets in an importable module.

    if _state is None:
        msg = "Python analysis worker was not initialized"
        raise RuntimeError(msg)
    path, source = item
    if _state.needs_serial:
        return _FileResult((), needs_serial=True)
    try:
        if source is None:
            source = _selected_worker_source(_state.session, path)
        diagnostics = check_source(_state.rules, path, source, session=_state.session)
    except NeedsSerialSourceError:
        _state.needs_serial = True
        return _FileResult((), needs_serial=True)
    project = _state.session.project
    if project is not None and not project.value_origins_complete:
        _state.needs_serial = True
        return _FileResult((), needs_serial=True)
    return _FileResult(tuple(diagnostics))


def _selected_worker_source(session: AnalysisSession, path: Path) -> str:
    if session.source_inputs is None:
        raise NeedsSerialSourceError
    return session.source_inputs.selected_text(path)


def check_parallel(
    rule_types: list[type[Rule]],
    loaded: Mapping[Path, str],
    project: ProjectIndexSet | None,
    *,
    jobs: int,
    source_inputs: PreparedSourceInputs | None = None,
    frozen: FrozenResolutions | None = None,
    session: AnalysisSession | None = None,
) -> list[Diagnostic] | None:
    if frozen is None and len(loaded) >= LOCAL_SOURCE_CACHE_LIMIT:
        return None
    source_snapshot = None if source_inputs is None else source_inputs.source_snapshot()
    if (
        frozen is None
        and source_snapshot is not None
        and source_snapshot.eligible_raw_count >= LOCAL_SOURCE_CACHE_LIMIT
    ):
        return None
    workers = min(jobs, len(loaded)) if frozen is not None else min(jobs, 2, len(loaded))
    literal_dependencies = _literal_dependency_snapshot(rule_types, loaded, project, session)
    pool = ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_initialize,
        initargs=(
            rule_types,
            project.source_snapshot(with_facts=frozen is not None) if project is not None else None,
            source_snapshot,
            frozen,
            literal_dependencies,
            session.judged_rule_codes if session is not None else frozenset(),
        ),
    )
    diagnostics: list[Diagnostic] = []
    needs_serial = False
    try:
        items = (
            (
                path,
                None
                if source_inputs is not None
                and (captured := source_inputs.selected_capture(path)) is not None
                and captured.snapshot is not None
                else source,
            )
            for path, source in loaded.items()
        )
        for result in pool.map(_check_file, items, chunksize=1):
            if needs_serial:
                continue
            if result.needs_serial:
                needs_serial = True
                diagnostics.clear()
                continue
            diagnostics.extend(result.diagnostics)
        return None if needs_serial else diagnostics
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def _literal_dependency_snapshot(
    rule_types: Sequence[type[Rule]],
    loaded: Mapping[Path, str],
    project: ProjectIndexSet | None,
    session: AnalysisSession | None,
) -> dict[Path, LiteralDomainIndex | None] | None:
    if not any(rule.code == "SARJ586" for rule in rule_types):
        return None
    scan = session if session is not None else AnalysisSession()
    return scan.nominal_project.snapshot_literal_dependencies(
        (path for path, source in loaded.items() if "Literal" in source), scan.first_party, project=project
    )
