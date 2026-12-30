from __future__ import annotations

from dataclasses import replace
import os
import shutil
from time import monotonic
from typing import TYPE_CHECKING, Final

import pytest

from sarj_standards.libs.diagnostics import Completion, TrustMode
from sarj_standards.libs.linting import external, oxlint_results, result_cache
from sarj_standards.libs.linting.external import analyze_external
from tests.oxlint_project import MODULES, TYPESCRIPT, project


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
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
    plugin = root / "node_modules/@sarj/eslint-plugin/dist"
    plugin.unlink()
    shutil.copytree(TYPESCRIPT / "dist", plugin)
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
    _project(root / "web", log)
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


def test_another_checkout_never_reuses_the_result(repository: Path) -> None:
    first, second = (_monorepo(repository.parent / name, repository.parent / "runs") for name in ("one", "two"))

    assert _check(first, "web/src") == _check(second, "web/src")
    assert _runs(first) == 2


def test_an_edit_undone_during_the_run_is_not_stored(repository: Path) -> None:
    source, kept = repository / "src/a.ts", repository.parent / "kept.txt"
    kept.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    log = repository.parent / "runs"
    checker = f"'{MODULES / '.bin/tsgolint'}'"
    _type_checker(
        repository, log, f"echo 'export {{}};' > '{source}'; {checker} \"$@\"; cat '{kept}' > '{source}'; exit 0"
    )
    _check(repository)

    _check(repository)

    assert _runs(repository) == 2


def _extend_an_outside_config(root: Path) -> None:
    (root.parent / "base.json").write_text('{"compilerOptions":{}}', encoding="utf-8")
    (root / "tsconfig.json").write_text(
        '{"extends":"../base.json","compilerOptions":{"module":"nodenext"},"include":["**/*.ts"]}', encoding="utf-8"
    )


def _import_an_outside_module(root: Path) -> None:
    (root.parent / "outside.ts").write_text("export const o = 1;\n", encoding="utf-8")
    (root / "src/c.ts").write_text("export { o } from '../../outside.js';\n", encoding="utf-8")


def _join_an_outside_workspace(root: Path) -> None:
    (root.parent / "package.json").write_text('{"workspaces":["repo"]}', encoding="utf-8")


def _link_into_a_skipped_folder(root: Path) -> None:
    (root / ".venv/types").mkdir(parents=True)
    (root / "src/generated").symlink_to(root / ".venv/types", target_is_directory=True)


def _add_a_named_pipe(root: Path) -> None:
    os.mkfifo(root / ".env")


def _write(name: str, text: str) -> Callable[[Path], None]:
    def change(root: Path) -> None:
        outside = root.parent / "outside"
        (outside / "types").mkdir(parents=True)
        (outside / "types/o.ts").write_text("export const o = 1;\n", encoding="utf-8")
        (root / ".venv").mkdir()
        (root / ".venv/o.ts").write_text("export const o = 1;\n", encoding="utf-8")
        (root / name).write_text(text.replace("<outside>", str(outside)), encoding="utf-8")

    return change


def _configure_an_outside_folder(root: Path) -> None:
    (root.parent / "tsconfig.json").write_text("{}", encoding="utf-8")


def _link_a_package_from_outside(root: Path) -> None:
    (root.parent / "library").mkdir()
    (root / "node_modules/library").symlink_to(root.parent / "library", target_is_directory=True)


@pytest.mark.parametrize(
    "change",
    [
        _write("src/c.ts", "import(/* webpackChunkName: 'x' */ '../../outside/types/o.ts');\n"),
        _write("src/c.ts", "export { o } from // why\n  '../../outside/types/o.ts';\n"),
        _write("src/c.ts", "export { o } from '..\\u002f../outside/types/o.ts';\n"),
        _write("src/c.ts", "export { o } from '../.venv/o.ts';\n"),
        _write("src/c.ts", "export { o } from '<outside>/types/o.ts';\n"),
        _write("src/c.ts", '/// <reference types="../../outside/types/o.ts" />\n'),
        _write("rules.ts", 'readFileSync(join(import.meta.dirname, "..", "outside", "rules.json"));\n'),
        _write("tsconfig.extra.json", '{"include":["../outside/types/*.ts"]}'),
        _write("tsconfig.extra.json", '{"include":["src/../../outside/**"]}'),
        _write("tsconfig.extra.json", '{"include":["${configDir}/../outside/**"]}'),
        _write("tsconfig.extra.json", '{"include":["..\\/outside\\/**"]}'),
        _write("tsconfig.extra.json", '{"include":["<outside>/types/**/*.ts"]}'),
        _write(".oxlintrc.json", '{"jsPlugins":["../outside/plugin.js"]}'),
        _configure_an_outside_folder,
        _link_a_package_from_outside,
        _extend_an_outside_config,
        _import_an_outside_module,
        _join_an_outside_workspace,
        _link_into_a_skipped_folder,
        _add_a_named_pipe,
    ],
)
def test_an_input_that_cannot_be_compared_prevents_reuse(
    repository: Path, capsys: pytest.CaptureFixture[str], change: Callable[[Path], None]
) -> None:
    _check(repository)
    assert "oxlint ran" in capsys.readouterr().err
    change(repository)

    _check(repository)

    assert "oxlint runs: fingerprint unavailable (UnknownInputsError)" in capsys.readouterr().err


def test_a_package_rewritten_with_its_old_time_runs_oxlint_again(repository: Path) -> None:
    package = repository / "node_modules/@types-extra/index.d.ts"
    package.parent.mkdir()
    package.write_text("export type T = number;\n", encoding="utf-8")
    old = package.stat()
    _check(repository)
    package.write_text("export type T = string;\n", encoding="utf-8")
    os.utime(package, ns=(old.st_atime_ns, old.st_mtime_ns))

    _check(repository)

    assert _runs(repository) == 2


@pytest.mark.parametrize("folder", [".", "src"])
def test_a_file_that_appears_only_during_the_run_prevents_storing(repository: Path, folder: str) -> None:
    extra = repository / folder / "globals.d.ts"
    checker = MODULES / ".bin/tsgolint"
    during = f"echo 'declare const g: 1;' > '{extra}'; '{checker}' \"$@\"; code=$?; rm '{extra}'; exit $code"
    _type_checker(repository, repository.parent / "runs", during)
    _check(repository)

    _check(repository)

    assert _runs(repository) == 2


def test_a_package_swapped_only_during_the_run_prevents_storing(repository: Path) -> None:
    package, aside = repository / "node_modules/@types-extra", repository / "node_modules/.aside"
    package.mkdir()
    (package / "index.d.ts").write_text("export {};\n", encoding="utf-8")
    checker = MODULES / ".bin/tsgolint"
    during = f"mv '{package}' '{aside}'; '{checker}' \"$@\"; code=$?; mv '{aside}' '{package}'; exit $code"
    _type_checker(repository, repository.parent / "runs", during)
    _check(repository)

    _check(repository)

    assert _runs(repository) == 2


def test_a_long_unbroken_text_is_compared_in_seconds(repository: Path) -> None:
    (repository / "src/logo.ts").write_text(f"export const logo = '{'QUJD' * 50_000}';\n", encoding="utf-8")
    started = monotonic()

    first = _check(repository)

    assert (_check(repository), _runs(repository)) == (first, 1)
    assert monotonic() - started < 20


def test_comparing_files_does_not_use_up_the_time_limit(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = repository.parent / "several"
    for name in ("alpha", "beta"):
        _project(root / name, repository.parent / "runs")
    elapsed = [0.0]
    walk = os.walk

    def slow_walk(top: Path, *, onerror: Callable[[OSError], None]) -> Iterator[tuple[str, list[str], list[str]]]:
        elapsed[0] += 200.0
        return walk(top, onerror=onerror)

    monkeypatch.setattr(os, "walk", slow_walk)  # sarj-noqa: SARJ445 -- a disk that needs minutes.
    for module in (external, oxlint_results):
        monkeypatch.setattr(module, "monotonic", lambda: elapsed[0])  # sarj-noqa: SARJ445 -- controls the deadline.

    reports = analyze_external([str(root)], root=root, trust=TrustMode.TRUSTED, capabilities=frozenset({"typescript"}))

    assert elapsed[0] >= 800.0
    assert [report.completion for report in reports if report.name == "oxlint"] == [Completion.COMPLETE] * 2
