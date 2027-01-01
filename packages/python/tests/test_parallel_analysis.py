from __future__ import annotations

import ast
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
import copy
import gc
import multiprocessing
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from types import MappingProxyType
from typing import TYPE_CHECKING, final, override

import pytest
from sarj_rule_contracts import SourceCatalog

from sarj_python_lint import __main__ as engine
from sarj_python_lint.__main__ import analyze, main
from sarj_python_lint._collector import analysis, start_worker
import sarj_python_lint._parallel as parallel_engine
from sarj_python_lint.rule_base import Diagnostic, ProjectRule, Rule
from sarj_python_lint.rules import REGISTRY
from sarj_python_lint.rules._local_source import LocalSourceFacts
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint._prepared_sources import PreparedSourceInputs


@final
class _RequestFacts(Rule):
    id = "parallel-quota-fixture"
    code = "TEST001"
    description = "Exercise native session quotas across real spawned workers."

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        mode, *names = (line.removeprefix("# ") for line in context.source.splitlines())
        findings: list[Diagnostic] = []
        for name in names:
            path = context.path.parent / name
            facts = (
                LocalSourceFacts(source_inputs=context.session.source_inputs)
                if mode == "fresh"
                else context.session.local_source
            )
            found = (
                facts.read_module(path)
                if mode == "modules"
                else facts.resolve_module(context.path, Path(name).stem, 0, facts=context.session.first_party)
            )
            if found is not None:
                findings.append(Diagnostic(context.path, 1, 1, self.code, name))
        return findings


@final
class _SnapshotObserver(ProjectRule):
    id = "parallel-snapshot-fixture"
    code = "TEST002"
    description = "Observe an unselected dependency in the complete frozen graph."

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        assert context.session.project is not None
        unit = context.session.project.unit(context.path.with_name("models.py"))
        assert unit is not None
        return [Diagnostic(context.path, 1, 1, self.code, unit.source)]


@final
class _KilledOnce(Rule):
    id = "parallel-killed-fixture"
    code = "TEST007"
    description = "Lose one worker, as when the machine runs out of memory."

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        killed = context.path.with_name("killed")
        if not killed.exists():
            killed.touch()
            os._exit(1)
        return [Diagnostic(context.path, 1, 1, self.code, "checked")]


@final
class _HeldWorker(Rule):
    id = "parallel-held-fixture"
    code = "TEST008"
    description = "Keep one worker busy and one idle, and lock a file for as long as each lives."

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX locks only.

        descriptor = os.open(context.path.with_suffix(".alive"), os.O_CREAT | os.O_RDWR)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        context.path.with_suffix(".started").touch()
        while context.path.name == "busy.py" or not context.path.with_name("busy.started").exists():
            time.sleep(0.05)
        return []


@final
class _BrokenInitializer(Rule):
    id = "parallel-initialization-fixture"
    code = "TEST003"
    description = "Fail native worker initialization."

    @override
    def prepare_session(self, session: AnalysisSession) -> None:
        super().prepare_session(session)
        msg = "fixture initialization failed"
        raise RuntimeError(msg)

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        return []


@final
class _PreparationObserver(ProjectRule):
    id = "parallel-preparation-fixture"
    code = "TEST004"
    description = "Observe the same rule lifecycle in serial and spawned analysis."

    @override
    def prepare_session(self, session: AnalysisSession) -> None:
        assert session.project is None
        super().prepare_session(session)

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        assert self._analysis_session is not None
        assert self._analysis_session.project is indexes
        super().prepare(indexes)

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        return [Diagnostic(context.path, 1, 1, self.code, "prepared")]


@final
class _FileFailure(Rule):
    id = "parallel-file-failure-fixture"
    code = "TEST005"
    description = "Fail one selected file while other files are queued."

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.name == "failure.py":
            msg = "fixture file failed"
            raise RuntimeError(msg)
        return [Diagnostic(context.path, 1, 1, self.code, "completed")]


def test_a_killed_worker_leaves_the_files_to_fewer_workers(tmp_path: Path) -> None:
    loaded = {tmp_path / name: "" for name in ("a.py", "b.py", "c.py")}

    with pytest.warns(RuntimeWarning, match="retrying with 1 of 2"):
        findings = parallel_engine.check_parallel([_KilledOnce], loaded, None, jobs=2)

    assert findings == [Diagnostic(path, 1, 1, "TEST007", "checked") for path in loaded]


def _check_until_killed(folder: Path) -> None:
    parallel_engine.check_parallel([_HeldWorker], {folder / name: "" for name in ("busy.py", "idle.py")}, None, jobs=2)


def _ends(alive: Path) -> bool:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX locks only.

    deadline = time.monotonic() + 30
    with alive.open("rb") as lock:
        while time.monotonic() < deadline:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(0.05)
            else:
                return True
    return False


@pytest.mark.skipif(os.name != "posix", reason="Windows has no kill that a process cannot see")
def test_workers_end_when_their_check_is_killed(tmp_path: Path) -> None:
    check = multiprocessing.get_context("spawn").Process(target=_check_until_killed, args=(tmp_path,))
    check.start()
    while len(list(tmp_path.glob("*.started"))) < 2 and check.is_alive():
        time.sleep(0.05)
    check.kill()
    check.join()

    assert (_ends(tmp_path / "busy.alive"), _ends(tmp_path / "idle.alive")) == (True, True)


def test_spawned_rule_preparation_matches_serial_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the real registry lifecycle is under test; injecting prepared rules would bypass it.
        engine, "REGISTRY", {**REGISTRY, _PreparationObserver.id: _PreparationObserver}
    )
    paths = [tmp_path / name for name in ("first.py", "last.py")]
    for path in paths:
        path.write_text("class Record: pass\n")
    serial = analyze([_PreparationObserver.id], paths)
    assert len(serial) == 2
    assert analyze([_PreparationObserver.id], paths, jobs=2) == serial


def test_worker_initialization_failure_is_not_serial_success(tmp_path: Path) -> None:
    before = {child.pid for child in multiprocessing.active_children()}
    with pytest.raises(BrokenProcessPool):
        parallel_engine.check_parallel(
            [_BrokenInitializer], {tmp_path / "first.py": "", tmp_path / "last.py": ""}, None, jobs=2
        )
    assert {child.pid for child in multiprocessing.active_children()} == before


@final
class _HeadOfLine(Rule):
    id = "parallel-head-of-line-fixture"
    code = "TEST006"
    description = "Hold the first file until a worker has checked the last file."

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        marker = context.path.with_name("last.done")
        if context.path.name == "last.py":
            marker.touch()
        if context.path.name != "first.py":
            return []
        for _ in range(_HEAD_OF_LINE_POLLS):
            if marker.exists():
                return [Diagnostic(context.path, 1, 1, self.code, "released")]
            time.sleep(0.05)
        return [Diagnostic(context.path, 1, 1, self.code, "stalled")]


_HEAD_OF_LINE_POLLS = 400


def test_slow_first_file_does_not_hold_back_later_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the real registry must dispatch this rule in spawned workers.
        engine, "REGISTRY", {**REGISTRY, _HeadOfLine.id: _HeadOfLine}
    )
    names = ["first.py", *(f"file_{index}.py" for index in range(18)), "last.py"]
    paths = [tmp_path / name for name in names]
    for path in paths:
        path.write_text("value = 1\n")
    diagnostics = analyze([_HeadOfLine.id], paths, jobs=2)
    assert [(diagnostic.path.name, diagnostic.message) for diagnostic in diagnostics] == [("first.py", "released")]


@pytest.mark.parametrize("failure_index", [0, 8])
def test_queued_file_failure_propagates_and_reaps_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_index: int
) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the real registry must dispatch this rule in spawned workers.
        engine, "REGISTRY", {**REGISTRY, _FileFailure.id: _FileFailure}
    )
    paths = [tmp_path / ("failure.py" if index == failure_index else f"file_{index}.py") for index in range(17)]
    for path in paths:
        path.write_text("value = 1\n")
    before = {child.pid for child in multiprocessing.active_children()}
    for jobs in (1, 2):
        with pytest.raises(RuntimeError, match="fixture file failed"):
            analyze([_FileFailure.id], paths, jobs=jobs)
        assert {child.pid for child in multiprocessing.active_children()} == before


@pytest.mark.parametrize("mode", ["resolutions", "modules"])
@pytest.mark.parametrize("requests", [511, 512, 513])
def test_full_native_caches_still_resolve_without_serial_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, requests: int
) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the registry lookup is under test; injecting rules would bypass it.
        engine, "REGISTRY", {**REGISTRY, _RequestFacts.id: _RequestFacts}
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n')
    (tmp_path / "provider.py").write_text("value = 1\n")
    first, last = tmp_path / "first.py", tmp_path / "last.py"
    first.write_text(f"# {mode}\n" + "".join(f"# missing_{i}.py\n" for i in range(requests - 1)))
    last.write_text(f"# {mode}\n# provider.py\n")
    original = parallel_engine.check_parallel
    replayed: list[bool] = []

    def observe(
        rule_types: list[type[Rule]],
        loaded: dict[Path, str],
        project: ProjectIndexSet | None,
        *,
        jobs: int,
        session: AnalysisSession | None = None,
    ) -> list[Diagnostic] | None:
        result = original(rule_types, loaded, project, jobs=jobs, session=session)
        replayed.append(result is None)
        return result

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe real replay; a fake pool would miss quota divergence.
        parallel_engine, "check_parallel", observe
    )
    before = {child.pid for child in multiprocessing.active_children()}
    expected = analyze([_RequestFacts.id], [first, last])
    actual = analyze([_RequestFacts.id], [first, last], jobs=2)
    assert actual == expected
    assert len(actual) == 1
    assert replayed == [False]
    assert {child.pid for child in multiprocessing.active_children()} == before


@pytest.mark.parametrize("mode", ["resolutions", "modules"])
def test_quota_replay_keeps_later_worker_failure_visible(tmp_path: Path, mode: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "quota-failure"\nversion = "0.1.0"\n')
    first, failure = tmp_path / "first.py", tmp_path / "failure.py"
    first_source = f"# {mode}\n" + "".join(f"# missing_{index}.py\n" for index in range(512))
    failure_source = f"# {mode}\n"
    first.write_text(first_source)
    failure.write_text(failure_source)
    before = {child.pid for child in multiprocessing.active_children()}

    with pytest.raises(RuntimeError, match="fixture file failed"):
        parallel_engine.check_parallel(
            [_RequestFacts, _FileFailure], {first: first_source, failure: failure_source}, None, jobs=2
        )

    assert {child.pid for child in multiprocessing.active_children()} == before


@pytest.mark.parametrize("entrypoint", ["console", "module"])
def test_native_cli_workers_preserve_order_output_baselines_and_errors(tmp_path: Path, entrypoint: str) -> None:
    files = [tmp_path / name for name in ("z.py", "a.py")]
    for path in files:
        path.write_text('__all__ = ["value"]\nvalue = 1\n')
    if entrypoint == "console":
        console = shutil.which("sarj-python-lint")
        assert console is not None
        command = [console]
    else:
        command = [sys.executable, "-m", "sarj_python_lint"]
    arguments = ["check", "--rule", "no-dunder-all"]

    def run(jobs: int, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*command, *arguments, "--jobs", str(jobs), *extra, *(str(path) for path in files)],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )

    serial, parallel = run(1), run(2)
    assert serial.returncode == parallel.returncode == 1
    assert serial.stdout == parallel.stdout
    assert not serial.stderr
    assert not parallel.stderr
    assert [line.split(":1:")[0] for line in parallel.stdout.splitlines()] == [str(path) for path in files]
    baseline = tmp_path / "baseline.json"
    assert run(2, "--update-baseline", str(baseline)).returncode == 0
    accepted = run(2, "--baseline", str(baseline))
    assert accepted.returncode == 0
    assert not accepted.stdout
    files[1].write_text("if broken ==\n")
    failed = run(2)
    assert failed.returncode == 2
    assert not failed.stdout
    assert "selected Python source could not be parsed" in failed.stderr


def test_default_analysis_stays_serial_and_rejects_invalid_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = [tmp_path / name for name in ("first.py", "second.py")]
    for path in files:
        path.write_text("value = 1\n")

    def unexpected(
        _rule_types: list[type[Rule]], _loaded: dict[Path, str], _project: ProjectIndexSet | None, *, jobs: int
    ) -> None:
        pytest.fail(f"serial analysis created a worker pool with budget {jobs}")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the boundary to prove the public default never creates a pool.
        parallel_engine, "check_parallel", unexpected
    )
    assert analyze(["no-dunder-all"], files) == []
    assert main(["check", "--rule", "no-dunder-all", *(str(path) for path in files)]) == 0
    with pytest.raises(ValueError, match="jobs must be at least 1"):
        analyze(["no-dunder-all"], files, jobs=0)


def test_complete_project_snapshot_preserves_unselected_sources_and_module_identity(tmp_path: Path) -> None:
    projects = [tmp_path / name for name in ("first", "second")]
    selected: list[Path] = []
    for index, project in enumerate(projects):
        project.mkdir()
        (project / "pyproject.toml").write_text(f'[project]\nname = "sample{index}"\nversion = "0.1.0"\n')
        consumer = project / "consumer.py"
        consumer.write_text("from models import Record\n")
        selected.append(consumer)
        (project / "models.py").write_text(f"class Record:\n    field{index}: str\n")
    original = ProjectIndexSet.build(selected, {path: path.read_text() for path in selected})
    payload = original.source_snapshot()
    for project in projects:
        (project / "models.py").write_text("class Changed: pass\n")
        (project / "pyproject.toml").unlink()
    snapshot = ProjectIndexSet.from_source_snapshot(payload)
    for path in (*selected, *(project / "models.py" for project in projects)):
        before, after = original.unit(path), snapshot.unit(path)
        assert before is not None
        assert after is not None
        assert (after.path, after.module, after.source, after.imports) == (
            before.path,
            before.module,
            before.source,
            before.imports,
        )
        assert before.tree is not None
        assert after.tree is not None
        assert ast.dump(after.tree, include_attributes=True) == ast.dump(before.tree, include_attributes=True)
    findings = parallel_engine.check_parallel(
        [_SnapshotObserver], {path: path.read_text() for path in selected}, original, jobs=2
    )
    assert findings == [
        Diagnostic(path, 1, 1, _SnapshotObserver.code, f"class Record:\n    field{index}: str\n")
        for index, path in enumerate(selected)
    ]


@pytest.mark.parametrize("count", [512, 513])
@pytest.mark.parametrize("captured", [False, True])
def test_large_analysis_keeps_serial_findings_source_order_and_late_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int, captured: bool
) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- exercise the public registry lifecycle with native quota and failure rules.
        engine, "REGISTRY", {**REGISTRY, _RequestFacts.id: _RequestFacts, _FileFailure.id: _FileFailure}
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname="large-analysis"\nversion="0.1.0"\n')
    provider = tmp_path / "provider.py"
    provider.write_text("value = 1\n")
    paths = [tmp_path / f"file_{index:04}.py" for index in reversed(range(count - 1))]
    paths.append(tmp_path / "failure.py")
    sources = SourceCatalog() if captured else None
    for path in paths:
        path.write_text("# resolutions\n# provider.py\n")
        if sources is not None:
            sources.capture(path)
            path.write_text("if broken ==\n")
    if sources is not None:
        sources.capture(provider)

    expected = analyze([_RequestFacts.id], paths, sources=sources)
    assert [diagnostic.path for diagnostic in expected] == paths

    before = {child.pid for child in multiprocessing.active_children()}
    handoffs = _observe_frozen_handoffs(monkeypatch)
    assert analyze([_RequestFacts.id], paths, jobs=2, sources=sources) == expected
    assert handoffs == [True]
    for jobs in (1, 2):
        with pytest.raises(RuntimeError, match="fixture file failed"):
            analyze([_RequestFacts.id, _FileFailure.id], paths, jobs=jobs, sources=sources)
    assert {child.pid for child in multiprocessing.active_children()} == before


_FULL_RESOLUTION_CACHE = "# resolutions\n" + "".join(f"# missing_{index}.py\n" for index in range(512))


def _write_saturating_analysis(tmp_path: Path, later: list[str]) -> list[Path]:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "frozen-cache"\nversion = "0.1.0"\n')
    (tmp_path / "provider.py").write_text("value = 1\n")
    first = tmp_path / "first.py"
    first.write_text(_FULL_RESOLUTION_CACHE)
    rest = [tmp_path / f"file_{index:03}.py" for index in range(len(later))]
    for path, source in zip(rest, later, strict=True):
        path.write_text(source)
    return [first, *rest]


def _observe_frozen_handoffs(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    original = parallel_engine.check_parallel
    handoffs: list[bool] = []

    def observe(
        rule_types: list[type[Rule]],
        loaded: dict[Path, str],
        project: ProjectIndexSet | None,
        *,
        jobs: int,
        source_inputs: PreparedSourceInputs | None = None,
        frozen: parallel_engine.FrozenResolutions | None = None,
        session: AnalysisSession | None = None,
    ) -> list[Diagnostic] | None:
        result = original(
            rule_types, loaded, project, jobs=jobs, source_inputs=source_inputs, frozen=frozen, session=session
        )
        speculative_small_batch = frozen is None
        if not speculative_small_batch:
            handoffs.append(result is not None)
        return result

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe the real handoff; a fake pool would miss quota divergence.
        parallel_engine, "check_parallel", observe
    )
    return handoffs


@pytest.mark.parametrize("later", ["resolutions", "modules"])
def test_small_batch_past_the_cache_size_stays_parallel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later: str
) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the registry lookup is under test; injecting rules would bypass it.
        engine, "REGISTRY", {**REGISTRY, _RequestFacts.id: _RequestFacts}
    )
    paths = _write_saturating_analysis(tmp_path, [f"# {later}\n# provider.py\n"] * engine.FROZEN_HANDOFF_MIN_FILES)
    expected = analyze([_RequestFacts.id], paths)
    assert len(expected) == engine.FROZEN_HANDOFF_MIN_FILES
    handoffs = _observe_frozen_handoffs(monkeypatch)
    before = {child.pid for child in multiprocessing.active_children()}
    assert analyze([_RequestFacts.id], paths, jobs=3) == expected
    assert handoffs == []
    assert {child.pid for child in multiprocessing.active_children()} == before


def test_small_batch_keeps_reading_modules_past_the_cache_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the registry lookup is under test; injecting rules would bypass it.
        engine, "REGISTRY", {**REGISTRY, _RequestFacts.id: _RequestFacts}
    )
    count = engine.FROZEN_HANDOFF_MIN_FILES
    later = [
        "# modules\n" + "".join(f"# absent_{index}_{item}.py\n" for item in range(512 // count + 1))
        for index in range(count)
    ]
    paths = _write_saturating_analysis(tmp_path, later)
    expected = analyze([_RequestFacts.id], paths)
    handoffs = _observe_frozen_handoffs(monkeypatch)
    assert analyze([_RequestFacts.id], paths, jobs=2) == expected
    assert handoffs == []


@pytest.mark.parametrize(
    ("first", "later"),
    [
        pytest.param(_FULL_RESOLUTION_CACHE, "# modules\n# first.py\n", id="full-resolution-cache"),
        pytest.param("# resolutions\n", "# fresh\n# provider.py\n", id="empty-resolution-cache"),
    ],
)
def test_frozen_handoff_uses_captured_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str, later: str
) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the registry lookup is under test; injecting rules would bypass it.
        engine, "REGISTRY", {**REGISTRY, _RequestFacts.id: _RequestFacts}
    )
    count = engine.FROZEN_HANDOFF_PREFIX_FILES + engine.FROZEN_HANDOFF_MIN_FILES - 1
    paths = _write_saturating_analysis(tmp_path, [later] * count)
    paths[0].write_text(first)
    sources = SourceCatalog()
    for path in paths:
        sources.capture(path)
    for path in paths:
        path.write_text("if broken ==\n")  # captured bytes must win over changed files
    expected = analyze([_RequestFacts.id], paths, sources=sources)
    assert len(expected) == count
    handoffs = _observe_frozen_handoffs(monkeypatch)
    assert analyze([_RequestFacts.id], paths, jobs=2, sources=sources) == expected
    assert handoffs == [True]


def test_small_remainder_after_the_prefix_stays_serial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the registry lookup is under test; injecting rules would bypass it.
        engine, "REGISTRY", {**REGISTRY, _RequestFacts.id: _RequestFacts}
    )
    count = engine.FROZEN_HANDOFF_PREFIX_FILES + engine.FROZEN_HANDOFF_MIN_FILES - 2
    paths = _write_saturating_analysis(tmp_path, ["# fresh\n# provider.py\n"] * count)
    handoffs = _observe_frozen_handoffs(monkeypatch)
    assert analyze([_RequestFacts.id], paths, jobs=2) == analyze([_RequestFacts.id], paths)
    assert handoffs == []


def _index_units(sources: dict[str, str]) -> dict[Path, SourceUnit]:
    return {
        Path(name.replace(".", "/") + ".py"): SourceUnit(
            Path(name.replace(".", "/") + ".py"), name, source, ast.parse(source), MappingProxyType({})
        )
        for name, source in sources.items()
    }


def test_restored_project_facts_match_recomputed_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    sources = {
        "app.models": "class Record:\n    pass\n\n\nclass Escaped:\n    pass\n",
        "app.focus": "import app.patch\nfrom app.models import Record\n\nvalue = Record()\n",
        "app.patch": "import psycopg as driver\nfrom app import models\n\nholder = models.Escaped\ndriver.Connection = object\n",
    }
    symbols = (SymbolRef("app.models", "Record"), SymbolRef("app.models", "Escaped"))
    warm = ProjectIndexSet(_index_units(sources), sealed=True)
    for unit in warm.source_units:
        warm.import_namespace_mutations.for_unit(unit)
        warm.typed_class_consumers(unit, "Record")
    dynamic = [warm.nominal_membership_is_dynamic(symbol) for symbol in symbols]
    snapshot = warm.source_snapshot(with_facts=True)
    assert snapshot.facts is not None
    transferred = {name for name, _ in snapshot.facts.cached}
    assert transferred >= {"_escaped_nominal_classes", "_typed_class_consumers"}

    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        restored = ProjectIndexSet.from_source_snapshot(pool.submit(copy.copy, snapshot).result(), sealed=True)
    cold = ProjectIndexSet(_index_units(sources), sealed=True)
    for unit in cold.source_units:
        cold.import_namespace_mutations.for_unit(unit)
        cold.typed_class_consumers(unit, "Record")
    assert [cold.nominal_membership_is_dynamic(symbol) for symbol in symbols] == dynamic
    restored_facts, cold_facts = dict[str, object](vars(restored)), dict[str, object](vars(cold))
    assert {name: restored_facts[name] for name in transferred} == {name: cold_facts[name] for name in transferred}
    assert [restored.nominal_membership_is_dynamic(symbol) for symbol in symbols] == dynamic
    assert len(cold.source_units) == len(sources)
    for restored_unit, cold_unit in zip(restored.source_units, cold.source_units, strict=True):
        assert restored.import_namespace_mutations.for_unit(restored_unit) == cold.import_namespace_mutations.for_unit(
            cold_unit
        )
    assert ProjectIndexSet(_index_units(sources)).source_snapshot().facts is None

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- an exhausted value-origin budget is the order-dependent state under test.
        warm, "_value_origins_incomplete", True
    )
    assert not warm.value_origins_complete
    assert warm.source_snapshot(with_facts=True).facts is None


def _class_index_leaves_the_collector() -> bool:
    start_worker()
    project = ProjectIndexSet(_index_units({"app.models": "class Record:\n    pass\n"}), sealed=True)
    before = gc.get_freeze_count()
    assert not tuple(project.class_references(frozenset({SymbolRef("app.models", "Missing")})))
    return gc.get_freeze_count() > before and gc.isenabled()


def test_a_worker_never_collects_the_trees_behind_its_class_index() -> None:
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        assert pool.submit(_class_index_leaves_the_collector).result()


def test_lazy_field_indexes_leave_the_collector_until_analysis_finishes() -> None:
    path = Path("app/models.py")
    source = (
        "from typing import NewType\n"
        "from dataclasses import dataclass\n"
        "FileId = NewType('FileId', str)\n"
        "@dataclass\n"
        "class Record:\n"
        "    file_id: FileId\n"
    )
    project = ProjectIndexSet({path: SourceUnit.lazy(path, "app.models", source)}, sealed=True)
    with analysis():
        assert project.nominal_for_field("file_id") is not None
        assert gc.get_freeze_count() > 0
        assert gc.isenabled()
    assert gc.get_freeze_count() == 0

    with analysis():
        assert project.consensus_for_field("file_id", "str") is None
        assert gc.get_freeze_count() > 0
        assert gc.isenabled()
    assert gc.get_freeze_count() == 0


@pytest.mark.parametrize("jobs", [1, 2])
def test_analysis_returns_frozen_collector_objects(tmp_path: Path, jobs: int) -> None:
    paths = [tmp_path / f"file_{index:03}.py" for index in range(engine.FROZEN_HANDOFF_MIN_FILES + 1)]
    for path in paths:
        path.write_text("value = 1\n")
    assert gc.get_freeze_count() == 0
    analyze(["no-dunder-all"], paths, jobs=jobs)
    assert gc.get_freeze_count() == 0
    assert gc.isenabled()


def test_analysis_keeps_objects_the_caller_froze(tmp_path: Path) -> None:
    path = tmp_path / "module.py"
    path.write_text("value = 1\n")
    assert gc.get_freeze_count() == 0
    gc.freeze()
    try:
        frozen = gc.get_freeze_count()
        assert frozen > 0
        analyze(["no-dunder-all"], [path])
        assert 0 < gc.get_freeze_count() <= frozen
        assert gc.isenabled()
    finally:
        gc.unfreeze()


_OVERLAP_WAIT_SECONDS = 30


@final
class _Overlap:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.first_reached = threading.Event()
        self.first_done = threading.Event()
        self._roles: dict[int, str] = {}

    def runs(self, name: str) -> bool:
        return self._roles.get(threading.get_ident()) == name

    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self._analyze, "first")
            assert self.first_reached.wait(_OVERLAP_WAIT_SECONDS)
            second = pool.submit(self._analyze, "second")
            first.result(timeout=_OVERLAP_WAIT_SECONDS)
            second.result(timeout=_OVERLAP_WAIT_SECONDS)

    def _analyze(self, name: str) -> None:
        self._roles[threading.get_ident()] = name
        analyze(["no-dunder-all"], [self.path])
        if name == "first":
            self.first_done.set()


def test_overlapping_analyses_leave_no_frozen_objects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "module.py"
    path.write_text("value = 1\n")
    overlap = _Overlap(path)
    second_started = threading.Event()
    expand = engine.expand_paths
    check = engine.check_source

    def expand_after_first(paths: list[Path]) -> list[Path]:
        if overlap.runs("second"):
            second_started.set()
            assert overlap.first_done.wait(_OVERLAP_WAIT_SECONDS)
        return expand(paths)

    def check_after_second_starts(
        rules: list[Rule], path: Path, source: str, *, session: AnalysisSession | None = None
    ) -> list[Diagnostic]:
        if overlap.runs("first"):
            overlap.first_reached.set()
            assert second_started.wait(_OVERLAP_WAIT_SECONDS)
        return check(rules, path, source, session=session)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- hold each thread at a real engine call; the interleaving is the behavior under test.
        engine, "expand_paths", expand_after_first
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- hold each thread at a real engine call; the interleaving is the behavior under test.
        engine, "check_source", check_after_second_starts
    )
    assert gc.get_freeze_count() == 0
    overlap.run()
    assert gc.get_freeze_count() == 0
    assert gc.isenabled()


def test_overlapping_loads_keep_collection_paused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "module.py"
    path.write_text("value = 1\n")
    overlap = _Overlap(path)
    second_loading = threading.Event()
    first_loaded = threading.Event()
    enabled_during_second_load: list[bool] = []
    load = engine._load_python_sources  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- observe the second load after the first one ends.
    prepare = engine._prepare_project  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- hold the first load open until the second one starts.
    check = engine.check_source

    def load_across_first(
        paths: Sequence[Path], sources: SourceCatalog | None, *, source_inputs: PreparedSourceInputs | None = None
    ) -> dict[Path, str]:
        if overlap.runs("second"):
            second_loading.set()
            assert first_loaded.wait(_OVERLAP_WAIT_SECONDS)
            enabled_during_second_load.append(gc.isenabled())
        return load(paths, sources, source_inputs=source_inputs)

    def prepare_with_second_loading(
        rules: list[Rule],
        expanded: list[Path],
        loaded: dict[Path, str],
        session: AnalysisSession,
        *,
        source_inputs: PreparedSourceInputs | None,
    ) -> None:
        if overlap.runs("first"):
            overlap.first_reached.set()
            assert second_loading.wait(_OVERLAP_WAIT_SECONDS)
        prepare(rules, expanded, loaded, session, source_inputs=source_inputs)

    def check_after_first_load(
        rules: list[Rule], path: Path, source: str, *, session: AnalysisSession | None = None
    ) -> list[Diagnostic]:
        if overlap.runs("first"):
            first_loaded.set()
        return check(rules, path, source, session=session)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- hold each thread at a real engine call; the interleaving is the behavior under test.
        engine, "_load_python_sources", load_across_first
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- hold each thread at a real engine call; the interleaving is the behavior under test.
        engine, "_prepare_project", prepare_with_second_loading
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- hold each thread at a real engine call; the interleaving is the behavior under test.
        engine, "check_source", check_after_first_load
    )
    assert gc.isenabled()
    overlap.run()
    assert enabled_during_second_load == [False]
    assert gc.isenabled()
    assert gc.get_freeze_count() == 0
