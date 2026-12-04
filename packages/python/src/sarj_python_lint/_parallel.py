from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
import multiprocessing
from multiprocessing.queues import Queue
from pathlib import Path
import sys
from typing import TYPE_CHECKING, final

from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._collector import retained_allocations
from sarj_python_lint._prepared_sources import NeedsSerialSourceError, PreparedSourceInputs, PreparedSourceSnapshot
from sarj_python_lint.rule_base import Diagnostic, ProjectRule, Rule
from sarj_python_lint.rules._first_party import FirstPartyFacts
from sarj_python_lint.rules._local_source import LOCAL_SOURCE_CACHE_LIMIT, ObservedResolutions, resolved_module
from sarj_python_lint.rules._paths import clear_path_caches
from sarj_python_lint.rules._project_index import ProjectIndexSet


_BUFFERED_ITEMS_PER_WORKER = 4
_WINDOWS_PROCESS_POOL_LIMIT = 61


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from sarj_python_lint.rules._literal_domains import LiteralDomainIndex
    from sarj_python_lint.rules._local_source import ResolverCall
    from sarj_python_lint.rules._project_index import ProjectSourceSnapshot


type _ResolutionKey = tuple[Path, str | None, int]


@dataclass
class _WorkerState:
    rules: list[Rule]
    session: AnalysisSession
    resolutions: frozenset[_ResolutionKey] = frozenset()
    modules: frozenset[Path] = frozenset()
    needs_serial: bool = False
    unprepared: bool = False
    payloads: Queue[_FrozenPayload] | None = None
    adopted: bool = False


@dataclass(frozen=True, slots=True)
class FrozenResolutions:
    resolutions: tuple[tuple[_ResolutionKey, Path | None], ...]
    modules: frozenset[Path]


@dataclass(frozen=True, slots=True)
class CheckedPrefix:
    diagnostics: list[Diagnostic]
    files: int


@dataclass(frozen=True, slots=True)
class _Speculation:
    payloads: Queue[_FrozenPayload]


@dataclass(frozen=True, slots=True)
class _FrozenPayload:
    frozen: FrozenResolutions
    sources: PreparedSourceSnapshot | None


@dataclass(frozen=True, slots=True)
class _FileResult:
    diagnostics: list[Diagnostic]
    resolutions: tuple[tuple[_ResolutionKey, Path | None], ...]
    modules: frozenset[Path]
    needs_serial: bool = False
    scoped: ObservedResolutions = field(default_factory=ObservedResolutions)


_state: _WorkerState | None = None


def _initialize(
    rule_types: list[type[Rule]],
    snapshot: ProjectSourceSnapshot | None,
    source_snapshot: PreparedSourceSnapshot | None = None,
    literal_dependencies: dict[Path, LiteralDomainIndex | None] | None = None,
    mode: FrozenResolutions | _Speculation | None = None,
) -> None:
    global _state  # ruff: ignore[global-statement] -- each spawned process owns one initialized session.
    rules = [rule_type() for rule_type in rule_types]
    frozen = mode if isinstance(mode, FrozenResolutions) else None
    source_inputs = (
        None
        if source_snapshot is None
        else PreparedSourceInputs.from_source_snapshot(source_snapshot, resolves_unrecorded=mode is not None)
    )
    session = AnalysisSession() if source_inputs is None else AnalysisSession(source_inputs=source_inputs)
    if literal_dependencies is not None:
        session.nominal_project.restore_literal_dependencies(literal_dependencies)
    if frozen is not None:
        session.local_source.restore_resolutions(frozen.resolutions)
    session.local_source.observe_scoped()
    _state = _WorkerState(
        rules,
        session,
        resolutions=session.local_source.cache_keys().resolutions,
        payloads=mode.payloads if isinstance(mode, _Speculation) else None,
    )
    try:
        with retained_allocations():
            _prepare_worker(_state, snapshot, source_inputs=source_inputs)
    except NeedsSerialSourceError:
        _state.needs_serial = _state.unprepared = True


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
        project = (
            ProjectIndexSet.from_source_snapshot(snapshot)
            if source_inputs is None
            else ProjectIndexSet.from_source_snapshot(snapshot, sealed=True)
        )
    _prepare_project_rules(state, project)


def _prepare_project_rules(state: _WorkerState, project: ProjectIndexSet | None) -> None:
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
        return _FileResult([], (), frozenset(), needs_serial=True)
    try:
        if source is None:
            source = _selected_worker_source(_state.session, path)
        diagnostics = check_source(_state.rules, path, source, session=_state.session)
    except NeedsSerialSourceError:
        _state.needs_serial = True
        return _FileResult([], (), frozenset(), needs_serial=True)
    project = _state.session.project
    if project is not None and not project.value_origins_complete:
        _state.needs_serial = True
        return _FileResult([], (), frozenset(), needs_serial=True)
    local_source = _state.session.local_source
    keys = local_source.cache_keys()
    resolved = local_source.resolutions()
    result = _FileResult(
        diagnostics,
        tuple((key, resolved[key]) for key in keys.resolutions - _state.resolutions),
        keys.modules - _state.modules,
        scoped=local_source.take_scoped_resolutions(),
    )
    _state.resolutions, _state.modules = keys.resolutions, keys.modules
    return result


def _check_frozen_file(item: tuple[Path, str | None]) -> _FileResult:
    if _state is None or _state.payloads is None:
        msg = "Python analysis worker was not initialized"
        raise RuntimeError(msg)
    if not _state.adopted:
        _adopt_frozen(_state, _state.payloads.get())
        _state.adopted = True
    return _check_file(item)


def _adopt_frozen(state: _WorkerState, payload: _FrozenPayload) -> None:
    session = state.session
    session.local_source.restore_resolutions(payload.frozen.resolutions)
    session.local_source.clear_scoped()
    if session.source_inputs is not None and payload.sources is not None:
        session.source_inputs.adopt(payload.sources)
    state.resolutions = session.local_source.cache_keys().resolutions
    state.modules = frozenset()
    project = session.project
    state.needs_serial = state.unprepared or (project is not None and not project.value_origins_complete)
    if not state.needs_serial:
        _reset_rules(state, project)


def _reset_rules(state: _WorkerState, project: ProjectIndexSet | None) -> None:
    state.session.project = None
    state.rules = [type(rule)() for rule in state.rules]
    for rule in state.rules:
        rule.prepare_session(state.session)
    clear_path_caches()
    _prepare_project_rules(state, project)


def _selected_worker_source(session: AnalysisSession, path: Path) -> str:
    if session.source_inputs is None:
        raise NeedsSerialSourceError
    return session.source_inputs.selected_text(path)


@final
class SpeculativePool:
    def __init__(
        self,
        rule_types: list[type[Rule]],
        loaded: dict[Path, str],
        session: AnalysisSession,
        *,
        jobs: int,
    ) -> None:
        context = multiprocessing.get_context("spawn")
        self._session = session
        self._workers = pool_workers(jobs, len(loaded))
        self._sources = None if session.source_inputs is None else session.source_inputs.source_snapshot()
        self._payloads: Queue[_FrozenPayload] = context.Queue()
        self._reproducer = _Reproducer(session.first_party)
        self._pool = ProcessPoolExecutor(
            max_workers=self._workers,
            mp_context=context,
            initializer=_initialize,
            initargs=(
                rule_types,
                None if session.project is None else session.project.source_snapshot(),
                self._sources,
                _literal_dependency_snapshot(rule_types, loaded, session.project, session),
                _Speculation(self._payloads),
            ),
        )

    def prefix(self, loaded: dict[Path, str]) -> CheckedPrefix:
        diagnostics: list[Diagnostic] = []
        files = 0
        for result in self._map(_check_file, _worker_items(loaded, self._session.source_inputs)):
            if not self._adopt(result):
                break
            diagnostics.extend(result.diagnostics)
            files += 1
            if len(self._session.local_source.resolutions()) == LOCAL_SOURCE_CACHE_LIMIT:
                break
        return CheckedPrefix(diagnostics, files)

    def _adopt(self, result: _FileResult) -> bool:
        local_source = self._session.local_source
        known = local_source.resolutions()
        fresh = [(key, value) for key, value in result.resolutions if key not in known]
        modules = local_source.cache_keys().modules
        if (
            result.needs_serial
            or len(known) + len(fresh) > LOCAL_SOURCE_CACHE_LIMIT
            or len(modules | result.modules) > LOCAL_SOURCE_CACHE_LIMIT
            or any(known[key] != value for key, value in result.resolutions if key in known)
            or not self._reproducer.reproduces((*fresh, *result.scoped.modules), result.scoped.calls)
        ):
            return False
        for key, value in fresh:
            local_source.adopt_resolution(key, value)
        if (source_inputs := self._session.source_inputs) is not None:
            for key, value in result.scoped.modules:
                source_inputs.record_resolution(key, value)
        for path in result.modules - modules:
            local_source.read_module(path)
        return True

    def frozen(self, remaining: dict[Path, str], frozen: FrozenResolutions) -> list[Diagnostic] | None:
        source_inputs = self._session.source_inputs
        sources = None if source_inputs is None else source_inputs.source_snapshot()
        payload = _FrozenPayload(frozen, None if sources == self._sources else sources)
        for _ in range(self._workers):
            self._payloads.put(payload)
        return _frozen_results(
            self._map(_check_frozen_file, _worker_items(remaining, source_inputs)),
            set(frozen.modules),
            self._reproducer,
        )

    def close(self) -> None:
        try:
            self._pool.shutdown(wait=True, cancel_futures=True)
        finally:
            self._payloads.cancel_join_thread()
            self._payloads.close()

    def _map[ItemT](self, check: Callable[[ItemT], _FileResult], items: Iterable[ItemT]) -> Iterator[_FileResult]:
        return self._pool.map(check, items, chunksize=1, buffersize=self._workers * _BUFFERED_ITEMS_PER_WORKER)


def _worker_items(
    loaded: dict[Path, str], source_inputs: PreparedSourceInputs | None
) -> Iterator[tuple[Path, str | None]]:
    return (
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


def check_parallel(
    rule_types: list[type[Rule]],
    loaded: dict[Path, str],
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
    workers = pool_workers(jobs if frozen is not None else min(jobs, 2), len(loaded))
    literal_dependencies = _literal_dependency_snapshot(rule_types, loaded, project, session)
    pool = ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_initialize,
        initargs=(
            rule_types,
            project.source_snapshot(with_facts=frozen is not None) if project is not None else None,
            source_snapshot,
            literal_dependencies,
            frozen,
        ),
    )
    try:
        items = _worker_items(loaded, source_inputs)
        results = pool.map(_check_file, items, chunksize=1, buffersize=workers * _BUFFERED_ITEMS_PER_WORKER)
        reproducer = _Reproducer(FirstPartyFacts() if session is None else session.first_party)
        return _frozen_results(results, set() if frozen is None else set(frozen.modules), reproducer)
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def pool_workers(jobs: int, items: int, *, platform: str = sys.platform) -> int:
    workers = min(jobs, items)
    return min(workers, _WINDOWS_PROCESS_POOL_LIMIT) if platform == "win32" else workers


@final
class _Reproducer:
    def __init__(self, first_party: FirstPartyFacts) -> None:
        self._first_party = first_party
        self._reproduced: dict[_ResolutionKey, Path | None] = {}
        self._calls: dict[ResolverCall, Path | None] = {}

    def reproduces(
        self,
        resolutions: Iterable[tuple[_ResolutionKey, Path | None]],
        calls: Iterable[tuple[ResolverCall, Path | None]] = (),
    ) -> bool:
        for key, value in resolutions:
            if key not in self._reproduced:
                if resolved_module(key, facts=self._first_party) != value:
                    return False
                self._reproduced[key] = value
            elif self._reproduced[key] != value:
                return False
        for call, value in calls:
            if call not in self._calls:
                resolver, args = call
                if resolver(*args) != value:
                    return False
                self._calls[call] = value
            elif self._calls[call] != value:
                return False
        return True


def _frozen_results(
    results: Iterable[_FileResult], modules: set[Path], reproducer: _Reproducer
) -> list[Diagnostic] | None:
    diagnostics: list[Diagnostic] = []
    resolutions: set[_ResolutionKey] = set()
    needs_serial = False
    for result in results:
        if needs_serial:
            continue
        resolutions.update(key for key, _ in result.resolutions)
        modules.update(result.modules)
        if (
            result.needs_serial
            or not reproducer.reproduces((*result.resolutions, *result.scoped.modules), result.scoped.calls)
            or len(resolutions) >= LOCAL_SOURCE_CACHE_LIMIT
            or len(modules) >= LOCAL_SOURCE_CACHE_LIMIT
        ):
            needs_serial = True
            diagnostics.clear()
            continue
        diagnostics.extend(result.diagnostics)
    return None if needs_serial else diagnostics


def _literal_dependency_snapshot(
    rule_types: list[type[Rule]],
    loaded: dict[Path, str],
    project: ProjectIndexSet | None,
    session: AnalysisSession | None,
) -> dict[Path, LiteralDomainIndex | None] | None:
    if not any(rule.code == "SARJ586" for rule in rule_types):
        return None
    scan = session if session is not None else AnalysisSession()
    return scan.nominal_project.snapshot_literal_dependencies(
        (path for path, source in loaded.items() if "Literal" in source), scan.first_party, project=project
    )
