from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import PurePosixPath
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- repository-owned TypeScript verifier.
import sys
import tomllib
from typing import TYPE_CHECKING

from sarj_rule_contracts.examples import ExampleAnalyzer, ExampleFinding, ExampleFixer, verify_examples

from sarj_standards.libs.adoption.manifest import terraform_internal_modules
from sarj_standards.libs.repository import rule_catalog_artifact, rule_maintenance
from sarj_standards.libs.rules import Language, RuleEngine, RuleSelector, RuleSpec


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_rule_contracts.examples import NativeAnalyzer, NativeRule


@dataclass(frozen=True, slots=True)
class SelectedRule:
    spec: RuleSpec
    analyze: ExampleAnalyzer
    fix: ExampleFixer | None = None


_NODE_VERIFY = """import {rules} from './dist/catalog.js';
import {verifyRuleExamples} from './dist/rule-examples.js';
const rule = rules[process.argv[1]];
if (!rule) throw new Error('unknown live rule selector: oxlint:' + process.argv[1]);
console.log(await verifyRuleExamples(rule, {installedDependencyRoot: process.cwd()}));
"""


def verify(root: Path, selector: RuleSelector) -> int:
    if selector.engine is RuleEngine.OXLINT:
        return _typescript(root, selector)
    rule = selected(selector)
    return verify_examples(rule.spec.examples, rule.analyze, expected_code=rule.spec.code, fix=rule.fix)


def selected(selector: RuleSelector) -> SelectedRule:
    match selector.engine:
        case RuleEngine.PYTHON:
            return _python(str(selector.rule_id))
        case RuleEngine.SQL:
            return _sql(str(selector.rule_id))
        case RuleEngine.IAC:
            return _iac(str(selector.rule_id))
        case RuleEngine.TEXT:
            return _text(str(selector.rule_id))
        case _:
            msg = f"native example runner does not support {selector.engine}"
            raise ValueError(msg)


def _python(rule_id: str) -> SelectedRule:
    from sarj_python_lint.__main__ import analyze  # ruff: ignore[import-outside-top-level] -- load only the selected engine.
    from sarj_python_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- load sarj_python_lint.rules only when this selected operation executes.

    return _native(rule_id, RuleEngine.PYTHON, REGISTRY.get(rule_id), analyze)


def _sql(rule_id: str) -> SelectedRule:
    from sarj_sql_lint.__main__ import analyze  # ruff: ignore[import-outside-top-level] -- load only the selected engine.
    from sarj_sql_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- load sarj_sql_lint.rules only when this selected operation executes.

    return _native(rule_id, RuleEngine.SQL, REGISTRY.get(rule_id), analyze)


def _iac(rule_id: str) -> SelectedRule:
    from sarj_iac_lint.__main__ import analyze  # ruff: ignore[import-outside-top-level] -- load only the selected engine.
    from sarj_iac_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- load sarj_iac_lint.rules only when this selected operation executes.

    selected_rule = _native(rule_id, RuleEngine.IAC, REGISTRY.get(rule_id), analyze)
    if rule_id == "canonical-terraform-declarations":
        return SelectedRule(selected_rule.spec, selected_rule.analyze, _declaration_fix)
    if rule_id == "no-dead-environment-input":
        return SelectedRule(selected_rule.spec, selected_rule.analyze, _environment_input_fix)
    if rule_id == "no-unreachable-environment-default":
        return SelectedRule(selected_rule.spec, _unreachable_environment_defaults)
    if rule_id == "no-unused-module-default":
        return SelectedRule(selected_rule.spec, _unused_module_defaults, _module_default_fix)
    if rule_id == "no-delayed-module-reads":
        return SelectedRule(selected_rule.spec, _delayed_module_reads)
    if rule_id not in {"no-unused-module-outputs", "no-unused-module-inputs"}:
        return selected_rule
    from sarj_iac_lint.rules.no_unused_module_inputs import NoUnusedModuleInputs  # ruff: ignore[import-outside-top-level] -- this rule shares the complete example graph.
    from sarj_iac_lint.rules.no_unused_module_outputs import NoUnusedModuleOutputs  # ruff: ignore[import-outside-top-level] -- this rule requires the explicit complete example boundary.

    def run(root: Path, _focus: Path) -> list[ExampleFinding]:
        manifest = root / ".sarj-standards.toml"
        options = tomllib.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
        sources = {
            PurePosixPath(path.relative_to(root).as_posix()): path.read_text(encoding="utf-8")
            for path in root.rglob("*")
            if path.is_file() and path.name.endswith((".tf", ".tf.json"))
        }
        return [
            ExampleFinding(d.path, d.line, d.col, d.code, d.message)
            for d in (
                NoUnusedModuleOutputs if rule_id == NoUnusedModuleOutputs.id else NoUnusedModuleInputs
            ).check_project(root, sources, internal_modules=terraform_internal_modules(options))
        ]

    return SelectedRule(selected_rule.spec, run)


def _terraform_sources(root: Path, suffixes: tuple[str, ...] = (".tf", ".tf.json")) -> dict[PurePosixPath, str]:
    return {
        PurePosixPath(path.relative_to(root).as_posix()): path.read_text(encoding="utf-8")
        for path in root.rglob("*")
        if path.is_file() and path.name.endswith(suffixes)
    }


def _unreachable_environment_defaults(root: Path, _focus: Path) -> list[ExampleFinding]:
    from sarj_iac_lint.rules.no_unreachable_environment_default import NoUnreachableEnvironmentDefault  # ruff: ignore[import-outside-top-level] -- this rule reads every environment of the example.

    return [
        ExampleFinding(d.path, d.line, d.col, d.code, d.message)
        for d in NoUnreachableEnvironmentDefault.check_project(root, _terraform_sources(root, (".tf", ".tfvars")))
    ]


def _unused_module_defaults(root: Path, _focus: Path) -> list[ExampleFinding]:
    from sarj_iac_lint.rules.no_unused_module_default import NoUnusedModuleDefault  # ruff: ignore[import-outside-top-level] -- this rule reads the complete example graph.

    return [
        ExampleFinding(d.path, d.line, d.col, d.code, d.message)
        for d in NoUnusedModuleDefault.check_project(root, _terraform_sources(root))
    ]


def _module_default_fix(root: Path, path: Path, source: str) -> str:
    from sarj_iac_lint.module_default_fixes import remove_unused_defaults  # ruff: ignore[import-outside-top-level] -- the example's complete authored source set supplies the project proof boundary.

    fixes = remove_unused_defaults(root, (sources := _terraform_sources(root)), selected=tuple(sources))
    return fixes.get(PurePosixPath(path.relative_to(root).as_posix()), source)


def _delayed_module_reads(root: Path, _focus: Path) -> list[ExampleFinding]:
    from sarj_iac_lint.rules.no_delayed_module_reads import NoDelayedModuleReads  # ruff: ignore[import-outside-top-level] -- this rule reads the complete example graph.

    return [
        ExampleFinding(d.path, d.line, d.col, d.code, d.message)
        for d in NoDelayedModuleReads.check_project(root, _terraform_sources(root))
    ]


def _declaration_fix(root: Path, path: Path, source: str) -> str:
    from sarj_iac_lint.declaration_fixes import consolidate_declarations  # ruff: ignore[import-outside-top-level] -- only project declaration examples need the module planner.

    sources = {
        item: item.read_text(encoding="utf-8", newline="")
        for item in root.rglob("*")
        if item.is_file() and item.name.endswith((".tf", ".tf.json"))
    }
    return consolidate_declarations(sources, selected=tuple(sources)).get(path, source)


def _environment_input_fix(root: Path, path: Path, source: str) -> str:
    from sarj_iac_lint.rules.no_dead_environment_input import remove_stale_assignments  # ruff: ignore[import-outside-top-level] -- the example's complete authored source set supplies the project proof boundary.

    sources = {
        item: item.read_text(encoding="utf-8", newline="")
        for item in root.rglob("*")
        if item.is_file() and item.name.endswith((".tf", ".tf.json", ".tfvars", ".tfvars.json"))
    }
    return remove_stale_assignments(sources, selected=tuple(sources)).get(path, source)


def _native(rule_id: str, engine: RuleEngine, rule: type[NativeRule] | None, analyze: NativeAnalyzer) -> SelectedRule:
    if rule is None or (native := rule.native_spec()) is None:
        msg = f"unknown or undocumented live rule selector: {engine}:{rule_id}"
        raise ValueError(msg)
    spec = rule_catalog_artifact.native_spec(native, engine=engine, languages=frozenset({Language(engine.value)}))

    def run(_root: Path, focus: Path) -> list[ExampleFinding]:
        return [ExampleFinding(d.path, d.line, d.col, d.code, d.message) for d in analyze([rule_id], [focus])]

    def fix(_root: Path, path: Path, source: str) -> str:
        match engine:
            case RuleEngine.PYTHON:
                from sarj_python_lint.autofix import fix_source  # ruff: ignore[import-outside-top-level] -- selected engine only.
            case RuleEngine.SQL:
                from sarj_sql_lint.autofix import fix_source  # ruff: ignore[import-outside-top-level] -- selected engine only.
            case RuleEngine.IAC:
                from sarj_iac_lint.autofix import fix_source  # ruff: ignore[import-outside-top-level] -- selected engine only.
            case _:
                msg = f"native fix adapter does not support {engine}"
                raise ValueError(msg)
        return fix_source(path, source, rule_ids=(rule_id,))

    return SelectedRule(spec, run, fix)


def _text(rule_id: str) -> SelectedRule:
    from sarj_standards.libs.linting import textlint  # ruff: ignore[import-outside-top-level] -- selected engine only.

    meta = textlint.REGISTRY.get(rule_id)
    if meta is None:
        msg = f"unknown live rule selector: text:{rule_id}"
        raise ValueError(msg)

    def run(root: Path, focus: Path) -> list[ExampleFinding]:
        return [
            ExampleFinding(d.path, d.line, 1, d.code, d.message)
            for d in textlint.check_paths([str(focus)], root=root, rule_ids=frozenset({rule_id}))
        ]

    def fix(root: Path, path: Path, source: str) -> str:
        return textlint.fix_source(path, source, rule_ids=(rule_id,), root=root)

    return SelectedRule(meta.native_spec(rule_id), run, fix)


def _typescript(root: Path, selector: RuleSelector) -> int:
    rule_catalog_artifact.build_typescript(root)
    node = shutil.which("node")
    if node is None:
        msg = "cannot verify TypeScript examples: node is not installed"
        raise RuntimeError(msg)
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed verifier, selector is argv.
        (node, "--input-type=module", "--eval", _NODE_VERIFY, str(selector.rule_id)),
        cwd=root / "packages/typescript",
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if completed.returncode:
        raise ValueError(completed.stderr.strip() or "TypeScript example verification failed")
    return int(completed.stdout.strip())


def run_focused_tests(root: Path, selector: RuleSelector) -> None:
    package = (
        root
        / "packages"
        / (
            "typescript"
            if selector.engine is RuleEngine.OXLINT
            else "standards"
            if selector.engine is RuleEngine.TEXT
            else selector.engine.value
        )
    )
    family = "typescript" if selector.engine is RuleEngine.OXLINT else selector.engine.value
    entry = next(
        (
            item
            for item in rule_maintenance.inventory(root)
            if item["family"] == family and item["id"] == str(selector.rule_id)
        ),
        None,
    )
    if entry is None:
        msg = f"unknown live rule selector: {selector}"
        raise ValueError(msg)
    test = root / entry["test"]
    if selector.engine is RuleEngine.OXLINT:
        npm = shutil.which("npm")
        if npm is None:
            msg = "cannot execute selected tests: npm is not installed"
            raise RuntimeError(msg)
        command = (npm, "run", "test", "--", str(test))
    else:
        command = (sys.executable, "-m", "pytest", str(test), "-q", "-o", "addopts=")
    if not test.is_file():
        msg = f"missing selected-rule test: {test.relative_to(root)}"
        raise ValueError(msg)
    environment = dict(os.environ)  # ruff: ignore[banned-api] -- forward the process environment to the selected test runner.
    environment["PYTHONPATH"] = os.pathsep.join(
        str(root / f"packages/{name}/src") for name in ("contracts", "python", "sql", "iac", "standards")
    )
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed owning-package command.
        command,
        cwd=package,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if completed.returncode:
        raise ValueError(completed.stdout.strip() + "\n" + completed.stderr.strip())
