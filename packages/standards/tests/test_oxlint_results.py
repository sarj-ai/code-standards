from __future__ import annotations

from dataclasses import replace
import os
from typing import TYPE_CHECKING, Final

import pytest

from sarj_standards.libs.diagnostics import Completion, TrustMode
from sarj_standards.libs.linting import result_cache
from sarj_standards.libs.linting.external import analyze_external
from tests.oxlint_project import MODULES, TYPESCRIPT, project


if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from sarj_standards.libs.diagnostics import ToolReport


pytestmark = pytest.mark.skipif(os.name == "nt", reason="counts runs with a shell script")

_VIOLATIONS: Final = {
    "src/a.ts": "import { b } from './b.js';\nexport const n: number = b;\nPromise.resolve(1);\ndebugger;\n",
    "src/b.ts": "export const b = 'x';\n",
}
_VIOLATED: Final = {"tsc/TS2322", "typescript/no-floating-promises", "no-debugger"}


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SARJ_STANDARDS_RESULT_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("SARJ_STANDARDS_RESULT_CACHE_WRITE", "1")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- editable test installs have no immutable engine record.
        result_cache, "_engine_identity", lambda: "engine"
    )
    return _project(tmp_path / "repo", tmp_path / "runs")


def _project(root: Path, log: Path) -> Path:
    project(root, _VIOLATIONS)
    binaries = root / "node_modules/.bin"
    linked = tuple(binaries.iterdir())
    binaries.unlink()
    binaries.mkdir()
    for entry in linked:
        if entry.name != "tsgolint":
            (binaries / entry.name).symlink_to(MODULES / ".bin" / entry.name)
    _type_checker(root, log, "")
    return root


def _type_checker(root: Path, log: Path, script: str) -> None:
    wrapper = root / "node_modules/.bin/tsgolint"
    wrapper.write_text(
        f"#!/bin/sh\necho run >> '{log}'\n{script}\nexec '{MODULES / '.bin/tsgolint'}' \"$@\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)


def _check(root: Path, sources: str = "src") -> ToolReport:
    reports = analyze_external(
        [str(root / sources)], root=root, trust=TrustMode.TRUSTED, capabilities=frozenset({"typescript"})
    )
    [report] = [item for item in reports if item.name == "oxlint"]
    return replace(report, duration_ms=None)


def _runs(root: Path) -> int:
    return len((root.parent / "runs").read_text(encoding="utf-8").splitlines())


def test_an_unchanged_project_reuses_every_violation_without_running_oxlint(repository: Path) -> None:
    first = _check(repository)

    assert {item.rule_id for item in first.diagnostics} == _VIOLATED
    assert (_check(repository), _runs(repository)) == (first, 1)


def _edit_imported_module(root: Path) -> None:
    (root / "src/b.ts").write_text("export const b = 1;\n", encoding="utf-8")


def _add_a_declaration(root: Path) -> None:
    (root / "globals.d.ts").write_text("declare const shared: number;\n", encoding="utf-8")


def _relax_the_compiler(root: Path) -> None:
    config = root / "tsconfig.json"
    config.write_text(config.read_text(encoding="utf-8").replace('"strict":true', '"strict":false'), encoding="utf-8")


def _drop_a_rule(root: Path) -> None:
    config = root / "oxlint.strict.ts"
    config.write_text(config.read_text(encoding="utf-8").replace('"no-debugger": "error",', ""), encoding="utf-8")


def _suppress_a_finding(root: Path) -> None:
    (root / "oxlint-suppressions.json").write_text('{"src/a.ts":{"no-debugger":{"count":1}}}', encoding="utf-8")


def _change_an_installed_package(root: Path) -> None:
    manifest = root / "node_modules/@sarj/eslint-plugin/package.json"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")


def _add_an_installed_package(root: Path) -> None:
    (root / "node_modules/@types-extra").mkdir()
    (root / "node_modules/@types-extra/index.d.ts").write_text("export {};\n", encoding="utf-8")


def _replace_the_type_checker(root: Path) -> None:
    _type_checker(root, root.parent / "runs", ": another version")


@pytest.mark.parametrize(
    "change",
    [
        _edit_imported_module,
        _add_a_declaration,
        _relax_the_compiler,
        _drop_a_rule,
        _suppress_a_finding,
        _change_an_installed_package,
        _add_an_installed_package,
        _replace_the_type_checker,
    ],
)
def test_a_change_to_anything_oxlint_reads_runs_it_again(repository: Path, change: Callable[[Path], None]) -> None:
    _check(repository)
    change(repository)

    _check(repository)

    assert _runs(repository) == 2


def test_a_new_violation_after_a_stored_clean_result_is_reported(repository: Path) -> None:
    source = repository / "src/a.ts"
    source.write_text("export const n = 1;\n", encoding="utf-8")
    assert _check(repository).diagnostics == ()

    source.write_text("export const n = 1;\ndebugger;\n", encoding="utf-8")

    assert [item.rule_id for item in _check(repository).diagnostics] == ["no-debugger"]


def test_an_unfinished_run_is_never_reused(repository: Path) -> None:
    _type_checker(repository, repository.parent / "runs", "exit 2")

    first, second = _check(repository), _check(repository)

    assert (first.completion, second.completion) == (Completion.FAILED, Completion.FAILED)
    assert _runs(repository) == 2


def test_a_result_is_dropped_when_a_file_changed_during_the_run(repository: Path) -> None:
    module = repository / "src/b.ts"
    original = module.read_text(encoding="utf-8")
    edit_once = f"[ -e '{repository.parent}/edited' ] || echo 'export const b = 1;' > '{module}'"
    _type_checker(repository, repository.parent / "runs", edit_once)

    _check(repository)
    (repository.parent / "edited").touch()
    module.write_text(original, encoding="utf-8")

    assert {item.rule_id for item in _check(repository).diagnostics} == _VIOLATED
    assert _runs(repository) == 2


def test_continuous_integration_neither_stores_nor_reuses(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI", "true")

    _check(repository)
    _check(repository)

    assert _runs(repository) == 2


def _monorepo(root: Path, log: Path) -> Path:
    plugin = _project(root / "web", log) / "node_modules/@sarj/eslint-plugin"
    (plugin / "package.json").unlink()
    (plugin / "dist").unlink()
    plugin.rmdir()
    plugin.symlink_to(TYPESCRIPT, target_is_directory=True)
    (root / "web/node_modules/.pnpm").mkdir(exist_ok=True)
    (root / "web/node_modules/.pnpm/lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    (root / "service").mkdir()
    (root / "service/app.py").write_text("value = 1\n", encoding="utf-8")
    return root


def test_a_python_edit_beside_the_project_keeps_its_result(repository: Path) -> None:
    root = _monorepo(repository.parent / "one", repository.parent / "runs")
    first = _check(root, "web/src")
    (root / "service/app.py").write_text("value = 2\n", encoding="utf-8")

    assert (_check(root, "web/src"), _runs(root)) == (first, 1)


def test_a_typescript_edit_beside_the_project_runs_it_again(repository: Path) -> None:
    root = _monorepo(repository.parent / "one", repository.parent / "runs")
    _check(root, "web/src")
    (root / "shared.ts").write_text("export {};\n", encoding="utf-8")

    _check(root, "web/src")

    assert _runs(root) == 2


def test_another_checkout_with_the_same_files_and_packages_reuses_the_result(repository: Path) -> None:
    first, second = (_monorepo(repository.parent / name, repository.parent / "runs") for name in ("one", "two"))

    assert _check(first, "web/src") == _check(second, "web/src")
    assert _runs(first) == 1
