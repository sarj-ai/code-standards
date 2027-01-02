from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial
import os
from pathlib import Path
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- latest updates execute a fixed uvx argv.
import sys
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal, Protocol, TypeGuard, override

from ._meta import __version__ as __version__
from .libs.adoption import launcher
from .libs.adoption.doctor import Finding as DoctorFinding, Level as DoctorLevel, diagnose
from .libs.adoption.lifecycle import (
    Inspection,
    execute,
    inspect,
    selected_typescript_commands,
    verification_commands,
)
from .libs.adoption.manifest import load as load_manifest
from .libs.adoption.scaffold import detect
from .libs.adoption.service import (
    InitPlan,
    InitSucceeded,
    apply_init,
    apply_sync,
    plan_init,
    plan_sync,
)
from .libs.diagnostics import (
    AnalysisReport as AnalysisReport,
    Completion as Completion,
    Conclusion as Conclusion,
    CoverageDisposition,
    CoverageNotice as CoverageNotice,
    Diagnostic as Diagnostic,
    ExecutionIssue as ExecutionIssue,
    Fix as Fix,
    FixSafety as FixSafety,
    Location as Location,
    Position as Position,
    Region as Region,
    RelatedLocation as RelatedLocation,
    Severity as Severity,
    SourceDocument,
    TextEdit as TextEdit,
    ToolReport as ToolReport,
    TrustMode as TrustMode,
    baseline as diagnostic_baseline,
    initial_import,
    to_github as to_github,
    to_json as to_json,
    to_sarif as to_sarif,
    to_text as to_text,
)
from .libs.diagnostics.failure import failure_text
from .libs.filesystem import is_link_like
from .libs.linting.analysis import analyze as analyze_paths, baseline_alternates, report_from_tools
from .libs.linting.complexity_baseline import ComplexityBaselineResolver
from .libs.linting.execution_plan import analysis_jobs
from .libs.linting.external import UpstreamRules, analyze_external
from .libs.linting.library_policy import (
    ManifestPolicyError,
    accepts_path as library_policy_accepts_path,
    scan as check_library_policy,
    scan_paths as check_selected_library_policy,
)
from .libs.linting.policy import Policy
from .libs.linting.prepared_devops import analyze_prepared
from .libs.linting.runner import group_paths, run as check
from .libs.linting.scheduling import analyze_groups
from .libs.linting.unused_exclusions import find as find_unused_exclusions
from .libs.rules import RuleEngine, RuleId, RuleSelection, RuleSelector, oxlint_ids
from .libs.staged_git import staged_environment
from .libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from .libs.adoption.manifest import Manifest, Profile
    from .libs.linting.embedded_sql import EmbeddedSQLPass
    from .libs.linting.runner import GroupedPaths


type _AnalysisFailureKind = Literal[
    "baseline-comparison-failure",
    "baseline-failure",
    "invalid-input",
    "line-comparison-failure",
    "stale-baseline-digest",
]

_INVALID_EXIT = 2
_INTERRUPTED_EXIT = 130
_NO_UPSTREAM_RULES = UpstreamRules()
_PYTHON_ANALYZER: Final = "sarj-python-lint"
_REVISION_ANALYZERS = frozenset({_PYTHON_ANALYZER, "sarj-sql-lint", "sarj-iac-lint", "sarj-text-lint"})
_EXTERNAL_ENGINE_CAPABILITIES: Mapping[RuleEngine, str] = MappingProxyType(
    {RuleEngine.OXLINT: "typescript", RuleEngine.CHECKOV: "checkov", RuleEngine.ZIZMOR: "zizmor"}
)
_INVALID_DOCTOR_FINDING_IDS = frozenset(
    {"doctor.manifest.destination", "doctor.config.unknown", "doctor.package-json.invalid"}
)


class Status(StrEnum):
    OK = "ok"
    CHANGED = "changed"
    DRIFT = "drift"
    INVALID = "invalid"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class AnalysisMode(StrEnum):
    POLICY = "policy"
    CORPUS = "corpus"
    BASELINE = "baseline"
    OBSERVE = "observe"
    RAW = "raw"


_POLICY_OR_OBSERVE_MODES = frozenset({AnalysisMode.POLICY, AnalysisMode.OBSERVE})


def _native_python_workers(group_jobs: int) -> int:
    if group_jobs == 1:
        return 1
    available = os.process_cpu_count() or 1
    budget = os.environ.get("SARJ_LOCAL_CHECK_WORKERS")  # ruff: ignore[banned-api] -- honor the native supervisor's explicit worker budget.
    if budget is None:
        return available
    try:
        return max(1, min(available, int(budget)))
    except ValueError:
        return 1


def _analysis_manifest(root: Path, mode: AnalysisMode) -> Manifest | None:
    if mode is AnalysisMode.RAW:
        return None
    if mode is not AnalysisMode.CORPUS:
        return load_manifest(root)
    try:
        return load_manifest(root)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class Finding:
    id: str
    level: str
    message: str
    path: str | None = None
    remediation: str | None = None


@dataclass(frozen=True, slots=True)
class Change:
    action: str
    description: str
    path: Path | None = None


@dataclass(frozen=True, slots=True)
class Result:
    status: Status
    findings: tuple[Finding, ...] = ()
    changes: tuple[Change, ...] = ()
    exit_code: int = 0

    def __post_init__(self) -> None:
        if type(self.status) is not Status:
            msg = "result status must be a Status"
            raise TypeError(msg)
        if isinstance(self.exit_code, bool) or not isinstance(self.exit_code, int):  # pyright: ignore[reportUnnecessaryIsInstance] -- validate untyped public constructor and dataclass replacement calls as well as typed callers.
            msg = "result exit code must be an integer"
            raise TypeError(msg)
        if (self.status in {Status.OK, Status.CHANGED}) != (self.exit_code == 0):
            msg = "result status and exit code must agree on success"
            raise ValueError(msg)

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


class Standards:
    def __init__(self, root: str | Path = ".") -> None:
        resolved = Path(root).resolve()
        if not resolved.is_dir():
            msg = f"repository root {resolved} is not a directory"
            raise ValueError(msg)
        self.root: Path = resolved

    def setup(
        self,
        *,
        profile: Profile | None = None,
        configs: Sequence[str] | None = None,
        python_root: str | None = None,
        typescript_root: str | None = None,
        force: bool = False,
        install: bool = True,
        dry_run: bool = False,
        enable_repository_rules: Sequence[str] = (),
    ) -> Result:
        try:
            plan = plan_init(
                self.root,
                profile=profile,
                configs=configs,
                python_dest=python_root,
                typescript_dest=typescript_root,
                force=force,
                enable_repository_rules=enable_repository_rules,
            )
        except (KeyError, OSError, TypeError, ValueError) as exc:
            return Result(
                Status.INVALID,
                findings=(Finding("setup.input.invalid", "error", str(exc)),),
                exit_code=_INVALID_EXIT,
            )
        changes = _init_changes(plan, install=install)
        if plan.scaffold.errors or plan.sync is None:
            detail = "; ".join(plan.scaffold.errors) or "setup plan is not applicable"
            return Result(
                Status.INVALID,
                findings=(Finding("setup.plan.invalid", "error", detail),),
                changes=changes,
                exit_code=_INVALID_EXIT,
            )
        if dry_run:
            return Result(Status.CHANGED if changes else Status.OK, changes=changes)
        applied = apply_init(plan, install=install)
        findings = (
            ()
            if isinstance(applied, InitSucceeded) or applied.error is None
            else (
                Finding(
                    f"setup.{applied.failure.value}.failed",
                    "error",
                    applied.error,
                ),
            )
        )
        if applied.status:
            status = Status.INTERRUPTED if applied.status == _INTERRUPTED_EXIT else Status.FAILED
            return Result(status, findings, changes, applied.status)
        diagnosed = diagnose(self.root)
        return _operation_result(_doctor_status(diagnosed), changes, findings=_doctor_findings(diagnosed))

    def check(self, paths: Sequence[str] | None = None) -> Result:
        if paths is not None:
            try:
                selected = _contained_paths(self.root, paths)
            except ValueError as exc:
                return Result(
                    Status.INVALID,
                    findings=(Finding("check.input.invalid", "error", str(exc)),),
                    exit_code=_INVALID_EXIT,
                )
            try:
                adopted = load_manifest(self.root)
                policy = Policy.from_manifest(self.root, adopted)
                selected = list(policy.filter_paths(selected))
            except (OSError, TypeError, ValueError, ManifestPolicyError) as exc:
                return Result(
                    Status.INVALID,
                    findings=(Finding("check.policy.invalid", "error", str(exc)),),
                    exit_code=_INVALID_EXIT,
                )
            try:
                selected_groups = group_paths(selected, policy=policy)
                policy_findings = check_selected_library_policy(
                    self.root, selected, python_paths=selected_groups.python
                )
            except (OSError, TypeError, ValueError, ManifestPolicyError) as exc:
                return Result(
                    Status.INVALID,
                    findings=(Finding("check.policy.invalid", "error", str(exc)),),
                    exit_code=_INVALID_EXIT,
                )
            findings = tuple(
                Finding(item.id, "error", item.message, str(item.path), f"use {item.replacement}")
                for item in policy_findings
            )
            source_status = check(selected, policy=policy, grouped=selected_groups)
            typescript_status = execute(selected_typescript_commands(self.root, selected))
            return _operation_result(max(source_status, typescript_status, 1 if findings else 0), findings=findings)
        return _operation_result(_verify(self.root))

    def analyze(
        self,
        paths: Sequence[str] | None = None,
        *,
        external: bool = False,
        trust: TrustMode | str = TrustMode.SAFE,
        mode: AnalysisMode | str = AnalysisMode.POLICY,
        rules: Sequence[str | RuleSelector] | None = None,
        upstream_rules: UpstreamRules = _NO_UPSTREAM_RULES,
        staged: bool = False,
        react_doctor_triggered: bool = False,
        include_react_doctor: bool = True,
        pass_on_unpruned_suppressions: bool = False,
        jobs: int = 1,
        prepared_devops: Sequence[Path] = (),
        prepared_targets: Sequence[str] = (),
        prepared_only: bool = False,
        python_type_check: bool = True,
        typescript: bool = True,
        repository_wide: bool = True,
    ) -> AnalysisReport:
        try:
            normalized_paths = _path_inputs(paths) if paths is not None else None
        except ValueError as exc:
            return _failed_analysis(self.root, "invalid-input", str(exc))
        return self._analyze(
            normalized_paths,
            external=external,
            trust=trust,
            mode=mode,
            rules=rules,
            upstream_rules=upstream_rules,
            staged=staged,
            react_doctor_triggered=react_doctor_triggered,
            include_react_doctor=include_react_doctor,
            pass_on_unpruned_suppressions=pass_on_unpruned_suppressions,
            jobs=jobs,
            prepared_devops=prepared_devops,
            prepared_targets=prepared_targets,
            prepared_only=prepared_only,
            python_type_check=python_type_check,
            typescript=typescript,
            repository_wide=repository_wide,
        )

    def _analyze(
        self,
        paths: tuple[str, ...] | None,
        *,
        external: bool,
        trust: TrustMode | str,
        mode: AnalysisMode | str,
        rules: Sequence[str | RuleSelector] | None,
        upstream_rules: UpstreamRules,
        staged: bool,
        react_doctor_triggered: bool,
        include_react_doctor: bool,
        pass_on_unpruned_suppressions: bool,
        jobs: int,
        prepared_devops: Sequence[Path],
        prepared_targets: Sequence[str],
        prepared_only: bool,
        python_type_check: bool,
        typescript: bool,
        repository_wide: bool,
    ) -> AnalysisReport:
        try:
            analysis_jobs(jobs)
        except ValueError as exc:
            return _failed_analysis(self.root, "invalid-input", str(exc))
        if staged:
            try:
                staged_environment(self.root)
            except (OSError, ValueError) as exc:
                return _failed_analysis(self.root, "invalid-input", str(exc))
        try:
            import_context = initial_import.load(self.root, staged=staged)
        except ValueError as exc:
            return _failed_analysis(self.root, "invalid-input", str(exc))
        external = external or bool(upstream_rules.ids)
        try:
            normalized_trust = TrustMode(trust)
            normalized_mode = AnalysisMode(mode)
        except ValueError as exc:
            return _failed_analysis(self.root, "invalid-input", str(exc))
        try:
            adopted = _analysis_manifest(self.root, normalized_mode)
        except (OSError, TypeError, ValueError) as exc:
            return _failed_analysis(self.root, "invalid-input", str(exc))
        if prepared_only:
            return _validated_initial_import(
                _prepared_only_analysis(
                    self.root,
                    adopted,
                    prepared_devops,
                    prepared_targets,
                    paths=paths,
                    rules=rules,
                    trust=normalized_trust,
                ),
                import_context,
                staged=staged,
            )
        try:
            selection_policy = _selection_policy(self.root, adopted, normalized_mode)
            rule_selection = _rule_selection(rules)
            if normalized_mode is AnalysisMode.POLICY and not staged and rule_selection is None:
                selection_policy = selection_policy.recording_hidden()
            selected = _analysis_inputs(
                self.root, paths, adopted=adopted, mode=normalized_mode, rule_selection=rule_selection
            )
        except (OSError, TypeError, ValueError) as exc:
            return _failed_analysis(self.root, "invalid-input", str(exc))
        try:
            baseline_budget = _analysis_baseline(self.root, adopted, normalized_mode)
        except (OSError, TypeError, ValueError) as exc:
            return _failed_analysis(self.root, "baseline-failure", str(exc))
        try:
            active_selected = list(selection_policy.filter_paths(selected))
            selected_groups = group_paths(active_selected, policy=selection_policy)
        except (OSError, TypeError, ValueError) as exc:
            return _failed_analysis(self.root, "invalid-input", str(exc))

        def native_analysis() -> tuple[ToolReport, ...]:
            baseline_guards = (
                normalized_mode is AnalysisMode.BASELINE
                and adopted is not None
                and adopted.terraform_guard_contracts is not None
                and bool(selected_groups.iac)
                and (rule_selection is None or "no-terraform-guard-blocks" in rule_selection.ids_for(RuleEngine.IAC))
            )
            native = analyze_paths(
                active_selected,
                root=self.root,
                policy=selection_policy,
                grouped=selected_groups,
                rule_selection=rule_selection,
                python_jobs=_native_python_workers(jobs),
                staged=staged,
                use_guard_contracts=normalized_mode in _POLICY_OR_OBSERVE_MODES or baseline_guards,
                module_summaries=adopted is not None and adopted.terraform_module_summaries,
            )
            if rule_selection is None:
                native = _with_library_policy(
                    self.root, native, active_selected, selection_policy, python_paths=selected_groups.python
                )
            if repository_wide and rule_selection is None and normalized_mode is AnalysisMode.POLICY:
                native = _with_repository_analysis(self.root, native, staged=staged, parallel=external and jobs > 1)
            prepared = _prepared_reports(self.root, adopted, prepared_devops, prepared_targets, trust=normalized_trust)
            return (*native.tools, *prepared)

        base_analysis = _BaseAnalysis(
            self.root,
            partial(
                _analyze_revision,
                root=self.root,
                policy=selection_policy,
                rule_selection=rule_selection,
                use_guard_contracts=normalized_mode in _POLICY_OR_OBSERVE_MODES,
                module_summaries=adopted is not None and adopted.terraform_module_summaries,
            ),
            staged=staged,
        )

        coverage = _selection_coverage(
            self.root, selected, active_selected, selected_groups, rule_selection, upstream_rules=upstream_rules
        )
        coverage.extend(_prepared_coverage(adopted, prepared_devops))
        coverage.extend(
            _skipped_repository_policy(
                self.root,
                paths,
                repository_wide=repository_wide,
                mode=normalized_mode,
                rule_selection=rule_selection,
            )
        )
        if not external:
            combined = _with_unused_exclusions(
                report_from_tools(self.root, native_analysis()), adopted, selection_policy, selected_groups
            )
            changed_scope = _analysis_changed_scope(
                self.root, combined, baseline_budget, staged=staged, trusted=normalized_trust is TrustMode.TRUSTED
            )
            _native_typescript_coverage(selected_groups, adopted, rule_selection, coverage, staged=staged)
            if normalized_mode in _POLICY_OR_OBSERVE_MODES:
                combined = _with_warning_severity(combined, _warning_rule_keys(normalized_mode, rule_selection))
            return _validated_initial_import(
                _with_coverage(
                    _with_stale_baseline(
                        _with_failed_comparison(
                            _without_baselined_diagnostics(
                                combined,
                                baseline_budget.counts,
                                changed_scope=changed_scope,
                                provenance=baseline_budget.provenance,
                                base_analysis=base_analysis,
                            ),
                            baseline_budget,
                            changed_scope,
                            paths=paths,
                            staged=staged,
                        ),
                        baseline_budget,
                        adopted,
                    ),
                    coverage,
                ),
                import_context,
                staged=staged,
                changed_scope=changed_scope,
            )
        coverage.extend(
            _source_analyzer_coverage(
                selected_groups,
                adopted,
                full=rule_selection is None and not upstream_rules.ids,
                python_type_check=python_type_check,
                typescript=typescript,
            )
        )

        def external_analysis() -> tuple[ToolReport, ...]:
            return _selected_external_analysis(
                active_selected,
                root=self.root,
                selected_groups=selected_groups,
                adopted=adopted,
                selection_policy=selection_policy,
                rule_selection=rule_selection,
                normalized_trust=normalized_trust,
                include_react_doctor=include_react_doctor,
                react_doctor_triggered=react_doctor_triggered,
                staged=staged,
                react_doctor_full_scan=_react_doctor_full_scan(adopted, paths, staged=staged),
                pass_on_unpruned_suppressions=pass_on_unpruned_suppressions,
                python_type_check=python_type_check,
                typescript=typescript,
                upstream_rules=upstream_rules,
                parallel=staged and jobs > 1,
            )

        combined = _finalize_external_analysis(
            self.root,
            native_analysis,
            external_analysis,
            jobs=jobs,
            sql_pass=_embedded_sql_pass(
                self.root,
                files=selected_groups.python,
                adopted=adopted,
                enabled=rule_selection is None and not upstream_rules.ids,
            ),
            policy=selection_policy,
            repository=_staged_repository_group(
                self.root,
                staged=staged,
                jobs=jobs,
                mode=normalized_mode,
                rule_selection=rule_selection,
                repository_wide=repository_wide,
            ),
            mode=normalized_mode,
            rule_selection=rule_selection,
            upstream_rules=upstream_rules,
            paths=paths,
            staged=staged,
            trusted=normalized_trust is TrustMode.TRUSTED,
            budget=baseline_budget,
            sources=active_selected,
        )
        return _validated_initial_import(
            _with_coverage(
                _with_stale_baseline(
                    _with_failed_comparison(
                        _without_baselined_diagnostics(
                            _with_unused_exclusions(combined.report, adopted, selection_policy, selected_groups),
                            baseline_budget.counts,
                            changed_scope=combined.scope,
                            provenance=baseline_budget.provenance,
                            base_analysis=base_analysis,
                        ),
                        baseline_budget,
                        combined.scope,
                        paths=paths,
                        staged=staged,
                    ),
                    baseline_budget,
                    adopted,
                ),
                coverage,
            ),
            import_context,
            staged=staged,
            changed_scope=combined.scope,
        )

    def run(
        self,
        paths: Sequence[str] | None = None,
        *,
        external: bool = False,
        trust: TrustMode | str = TrustMode.SAFE,
        mode: AnalysisMode | str = AnalysisMode.POLICY,
        rules: Sequence[str | RuleSelector] | None = None,
        staged: bool = False,
        jobs: int = 1,
    ) -> AnalysisReport:
        return self.analyze(paths, external=external, trust=trust, mode=mode, rules=rules, staged=staged, jobs=jobs)

    def fix(self, paths: Sequence[str] | None = None) -> Result:
        from .libs.linting import autofix  # ruff: ignore[import-outside-top-level] -- selected operation only.

        try:
            selected = (
                [str(self.root / path) for path in _path_inputs(paths)] if paths is not None else [str(self.root)]
            )
            result = autofix.run(self.root, selected, trusted=True, default_scope=paths is None)
        except (OSError, SyntaxError, TypeError, UnicodeError, ValueError) as exc:
            return Result(
                Status.INVALID,
                findings=(Finding("fix.input.invalid", "error", str(exc)),),
                exit_code=_INVALID_EXIT,
            )
        changes = tuple(Change("update", "applied safe fixes", path) for path in result.changed)
        findings = tuple(
            Finding("fix.terraform.refused", "error", autofix.REFUSED_MODULE, str(path))
            for path in result.refused_modules
        )
        return _operation_result(result.status, changes, findings=findings)

    def doctor(self) -> Result:
        diagnosed = diagnose(self.root)
        return _operation_result(_doctor_status(diagnosed), findings=_doctor_findings(diagnosed))

    def update(
        self,
        *,
        version: str | None = None,
        offline: bool = False,
        install: bool = True,
        check_only: bool = False,
    ) -> Result:
        return self._update_target(version=version, offline=offline, install=install, check_only=check_only)

    def _update_target(self, *, version: str | None, offline: bool, install: bool, check_only: bool) -> Result:
        executable = shutil.which("uvx")
        if executable is None:
            finding = Finding(
                "update.latest.unavailable",
                "error",
                "uvx is required to resolve the latest Standards release; install uv and retry",
            )
            return Result(Status.FAILED, findings=(finding,), exit_code=_INVALID_EXIT)
        try:
            launch_argv = launcher.argv(executable=executable, version=version, refresh=not offline)
        except ValueError as exc:
            finding = Finding("update.version.invalid", "error", str(exc))
            return Result(Status.INVALID, findings=(finding,), exit_code=_INVALID_EXIT)
        command = [
            *launch_argv,
            "--root",
            str(self.root),
            "update",
            "--offline",
        ]
        if version is not None:
            command.extend(("--to", version))
        if check_only:
            command.append("--check")
        if not install:
            command.append("--no-install")
        environment = dict(os.environ)  # ruff: ignore[banned-api] -- preserve caller environment for the fixed uvx process.
        environment["SARJ_STANDARDS_BOOTSTRAPPED"] = "1"
        environment.setdefault("UV_PYTHON_DOWNLOADS_JSON_URL", launcher.PYTHON_DOWNLOADS)
        try:
            completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed executable and argv.
                command,
                check=False,
                capture_output=True,
                text=True,
                env=environment,
            )
        except OSError as exc:
            finding = Finding("update.latest.failed", "error", str(exc))
            return Result(Status.FAILED, findings=(finding,), exit_code=_INVALID_EXIT)
        output = (completed.stderr or completed.stdout).strip()
        if completed.returncode == 0:
            status = Status.OK if check_only else Status.CHANGED
            changes = () if check_only else (Change("update", "applied the latest coherent Standards bundle"),)
            return Result(status, changes=changes)
        if completed.returncode == 1:
            if check_only:
                finding = Finding("update.latest.available", "warning", output or "a standards update is available")
                return Result(Status.DRIFT, findings=(finding,), exit_code=1)
            finding = Finding(
                "update.latest.failed",
                "error",
                output or "the latest standards update did not converge; tracked configuration files were restored",
            )
            return Result(Status.FAILED, findings=(finding,), exit_code=1)
        finding = Finding("update.latest.failed", "error", output or "latest standards update failed")
        status = Status.INTERRUPTED if completed.returncode == _INTERRUPTED_EXIT else Status.FAILED
        return Result(status, findings=(finding,), exit_code=completed.returncode)

    def inspect(self) -> Inspection:
        return inspect(self.root)


def _doctor_status(findings: Sequence[DoctorFinding]) -> int:
    if any(finding.id.endswith(".invalid") or finding.id in _INVALID_DOCTOR_FINDING_IDS for finding in findings):
        return _INVALID_EXIT
    return (
        1
        if any(finding.level is DoctorLevel.DRIFT or finding.id == "doctor.manifest.absent" for finding in findings)
        else 0
    )


def _doctor_findings(findings: Sequence[DoctorFinding]) -> tuple[Finding, ...]:
    return tuple(Finding(item.id, item.level.value, item.detail, item.where, item.remediation) for item in findings)


def _verify(root: Path) -> int:
    status = _doctor_status(diagnose(root))
    if status:
        return status
    sync_result = apply_sync(plan_sync(root), check=True)
    if sync_result.status:
        return sync_result.status
    try:
        adopted = load_manifest(root)
    except OSError, TypeError, ValueError:
        return _INVALID_EXIT
    verify_paths = adopted.verify_paths if adopted is not None else (".",)
    policy = Policy.from_manifest(root, adopted)
    selected = [str(root / path) for path in verify_paths]
    selected_groups = group_paths(selected, policy=policy)
    if check(selected, policy=policy, grouped=selected_groups):
        return 1
    if check_library_policy(root, python_paths=selected_groups.python):
        return 1
    return execute(verification_commands(detect(root)))


def _init_changes(plan: InitPlan, *, install: bool) -> tuple[Change, ...]:
    scaffold = plan.scaffold
    return (
        *(Change("create", "write adoption file", path) for path, _contents in scaffold.writes),
        *(Change("update", "extend adoption file", path) for path, _contents in scaffold.edits),
        *(Change("delete", "remove retired repository launcher", path) for path in scaffold.deletes),
        *(
            Change(
                "create" if not target.destination.exists() else "update",
                f"sync {target.name} config",
                target.destination,
            )
            for target in (() if plan.sync is None else plan.sync.targets)
            if _sync_target_changes(source=target.source, destination=target.destination)
        ),
        *(Change("run", command.label) for command in plan.install_commands if install),
    )


def _operation_result(
    exit_code: int,
    changes: tuple[Change, ...] = (),
    *,
    findings: tuple[Finding, ...] = (),
) -> Result:
    match exit_code:
        case 0:
            status = Status.CHANGED if changes else Status.OK
        case 1:
            status = Status.DRIFT
        case _ if exit_code == _INVALID_EXIT:
            status = Status.INVALID
        case _ if exit_code == _INTERRUPTED_EXIT:
            status = Status.INTERRUPTED
        case _:
            status = Status.FAILED
    return Result(status, findings, changes, exit_code)


def _source_analyzer_coverage(
    selected_groups: GroupedPaths,
    adopted: Manifest | None,
    *,
    full: bool,
    python_type_check: bool,
    typescript: bool,
) -> list[CoverageNotice]:
    coverage: list[CoverageNotice] = []
    if full and selected_groups.python and adopted is not None:
        requested_python_tools = ("ruff", "pyright") if python_type_check else ("ruff",)
        coverage.extend(
            CoverageNotice(
                "basedpyright" if tool == "pyright" else tool,
                "disabled by repository capabilities",
                len(selected_groups.python),
                CoverageDisposition.NOT_REQUESTED,
            )
            for tool in requested_python_tools
            if tool not in adopted.enabled_capabilities
        )
    if selected_groups.typescript and not typescript:
        coverage.append(
            CoverageNotice(
                "oxlint",
                "Oxlint is left to the repository's own CI",
                len(selected_groups.typescript),
                CoverageDisposition.NOT_REQUESTED,
            )
        )
    elif selected_groups.typescript and adopted is not None and "typescript" not in adopted.configs:
        coverage.append(
            CoverageNotice(
                "oxlint",
                "disabled by repository capabilities",
                len(selected_groups.typescript),
                CoverageDisposition.NOT_REQUESTED,
            )
        )
    coverage.extend(_css_source_coverage(selected_groups, adopted, typescript=typescript))
    if selected_groups.python and not python_type_check:
        coverage.append(
            CoverageNotice(
                "basedpyright",
                "Python type checking is left to the repository's own CI",
                len(selected_groups.python),
                CoverageDisposition.NOT_REQUESTED,
            )
        )
    return coverage


def _css_source_coverage(groups: GroupedPaths, adopted: Manifest | None, *, typescript: bool) -> list[CoverageNotice]:
    if not groups.css:
        return []
    if typescript and (adopted is None or "typescript" in adopted.configs):
        return []
    return [
        CoverageNotice(
            "stylelint", "disabled by repository capabilities", len(groups.css), CoverageDisposition.NOT_REQUESTED
        )
    ]


def _prepared_only_analysis(
    root: Path,
    adopted: Manifest | None,
    receipts: Sequence[Path],
    targets: Sequence[str],
    *,
    paths: Sequence[str] | None,
    rules: Sequence[str | RuleSelector] | None,
    trust: TrustMode,
) -> AnalysisReport:
    if not receipts or paths or rules:
        return _failed_analysis(
            root,
            "invalid-input",
            "prepared-only analysis requires receipts and cannot include source paths or rule selectors",
        )
    return report_from_tools(root, _prepared_reports(root, adopted, receipts, targets, trust=trust))


def _prepared_reports(
    root: Path,
    adopted: Manifest | None,
    receipts: Sequence[Path],
    targets: Sequence[str],
    *,
    trust: TrustMode,
) -> tuple[ToolReport, ...]:
    if not receipts and not targets:
        return ()
    declared = adopted.prepared_targets if adopted is not None else ()
    return analyze_prepared(
        receipts, root=root, declared=declared, selected=targets, trust_repository_code=trust is TrustMode.TRUSTED
    )


def _prepared_coverage(adopted: Manifest | None, receipts: Sequence[Path]) -> tuple[CoverageNotice, ...]:
    if adopted is None or not adopted.prepared_targets or receipts:
        return ()
    return (
        CoverageNotice(
            "prepared-devops",
            "prepared artifact validation deferred; supply --prepared-devops before release",
            len(adopted.prepared_targets),
            CoverageDisposition.NOT_REQUESTED,
        ),
    )


def _with_stale_baseline(
    report: AnalysisReport, budget: diagnostic_baseline.Budget, adopted: Manifest | None
) -> AnalysisReport:
    if adopted is None or not diagnostic_baseline.has_stale_catalog_digest(budget, report.root):
        return report
    problem = diagnostic_baseline.STALE_DIGEST.format(name=adopted.diagnostic_baseline)
    return report_from_tools(
        report.root,
        (*report.tools, *_failed_analysis(report.root, "stale-baseline-digest", problem).tools),
        coverage=report.coverage,
    )


def _with_unused_exclusions(
    report: AnalysisReport, adopted: Manifest | None, policy: Policy, groups: GroupedPaths
) -> AnalysisReport:
    if adopted is None:
        return report
    unused = find_unused_exclusions(policy, adopted.exclusion_overrides, report.tools, groups=groups)
    if unused is None:
        return report
    return report_from_tools(report.root, (*report.tools, unused), coverage=report.coverage)


def _failed_analysis(root: Path, kind: _AnalysisFailureKind, message: str) -> AnalysisReport:
    issue = ExecutionIssue("sarj-standards", kind, message)
    tool = ToolReport("sarj-standards", Completion.FAILED, issues=(issue,))
    return AnalysisReport(root, Completion.FAILED, Conclusion.INCONCLUSIVE, (tool,))


def _validated_initial_import(
    report: AnalysisReport,
    context: initial_import.InitialImport | None,
    *,
    staged: bool,
    changed_scope: diagnostic_baseline.ChangedLineScope | None = None,
) -> AnalysisReport:
    failure: str | None = None
    try:
        initial_import.validate(report.root, context, staged=staged)
    except ValueError as exc:
        failure = str(exc)
    if failure is None and context is not None and changed_scope is not None and changed_scope.failed:
        failure = "initial-import changed-line comparison failed"
    if failure is None:
        return report
    return report_from_tools(
        report.root,
        (*report.tools, *_failed_analysis(report.root, "invalid-input", failure).tools),
        coverage=report.coverage,
    )


def _compared_findings(
    report: AnalysisReport, budget: diagnostic_baseline.Budget, *, shell_format: bool
) -> Iterator[Diagnostic]:
    return (
        item
        for item in report.diagnostics
        if (budget.counts and diagnostic_baseline.is_baselineable(item))
        or (item.source == "shfmt" and item.rule_id == "format" and (shell_format or item.location.region is not None))
    )


def _with_failed_comparison(
    report: AnalysisReport,
    budget: diagnostic_baseline.Budget,
    changed_scope: diagnostic_baseline.ChangedLineScope | None,
    *,
    paths: Sequence[str] | None,
    staged: bool,
) -> AnalysisReport:
    compared = _compared_findings(report, budget, shell_format=paths is None and not staged)
    if (
        not isinstance(changed_scope, diagnostic_baseline.UnavailableChangedLines)
        or initial_import.locks_index()
        or all(item.severity is not Severity.ERROR for item in compared)
    ):
        return report
    kind: _AnalysisFailureKind = "baseline-comparison-failure" if budget.counts else "line-comparison-failure"
    effect = (
        "no accepted finding was recognized" if budget.counts else "shell formatting of unchanged lines is an error too"
    )
    problem = (
        f"could not read which lines changed ({changed_scope.reason}), so every line counted as changed and {effect}"
    )
    return report_from_tools(
        report.root,
        (*report.tools, *_failed_analysis(report.root, kind, problem).tools),
        coverage=report.coverage,
    )


_EARLY_CHANGED_SCOPE_LIMIT: Final = 16


def _analysis_changed_scope(
    root: Path,
    report: AnalysisReport,
    budget: diagnostic_baseline.Budget,
    *,
    staged: bool,
    shell_format: bool = False,
    trusted: bool = False,
    sources: Sequence[str] = (),
    precomputed: diagnostic_baseline.ChangedLineScope | None = None,
    precomputed_paths: frozenset[str] = frozenset(),
    precomputed_format_checked: bool = False,
    precomputed_all_changed: frozenset[str] | None = None,
    precomputed_renamed: bool = False,
) -> diagnostic_baseline.ChangedLineScope | None:
    paths = frozenset(item.location.path for item in _compared_findings(report, budget, shell_format=shell_format))
    if not paths:
        return None
    proved = trusted and bool(budget.counts)
    if isinstance(precomputed, diagnostic_baseline.KnownChangedLines):
        if precomputed_renamed:
            return _reuse_precomputed_scope(
                root,
                precomputed,
                paths=precomputed.paths,
                precomputed_paths=precomputed.paths,
                staged=staged,
                need_format_check=proved and not precomputed_format_checked and bool(precomputed.paths),
            )
        relevant = paths if precomputed_all_changed is None else (paths & precomputed_all_changed)
        if relevant.issubset(precomputed_paths):
            return _reuse_precomputed_scope(
                root,
                precomputed,
                paths=relevant,
                precomputed_paths=precomputed_paths,
                staged=staged,
                need_format_check=proved and not precomputed_format_checked and bool(relevant),
            )
    overlap = proved and staged and not initial_import.locks_index()
    reported = paths.intersection(Path(source).relative_to(root).as_posix() for source in sources if overlap)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="format-proof") as worker:
        early = worker.submit(copy_context().run, _format_only_paths, root, reported, staged=staged)
        scope = diagnostic_baseline.changed_line_scope(root, staged=staged, paths=paths)
        if proved and isinstance(scope, diagnostic_baseline.KnownChangedLines):
            equivalent = (
                early.result() if scope.paths == reported else _format_only_paths(root, scope.paths, staged=staged)
            )
            scope = replace(scope, paths=scope.paths - equivalent)
    return scope


def _reuse_precomputed_scope(
    root: Path,
    precomputed: diagnostic_baseline.KnownChangedLines,
    *,
    paths: frozenset[str],
    precomputed_paths: frozenset[str],
    staged: bool,
    need_format_check: bool,
) -> diagnostic_baseline.KnownChangedLines:
    scope = precomputed if paths == precomputed_paths else _narrow_changed_scope(precomputed, paths)
    if need_format_check:
        return replace(scope, paths=scope.paths - _format_only_paths(root, scope.paths, staged=staged))
    return scope


def _narrow_changed_scope(
    scope: diagnostic_baseline.KnownChangedLines,
    paths: frozenset[str],
) -> diagnostic_baseline.KnownChangedLines:
    return diagnostic_baseline.KnownChangedLines(
        paths=scope.paths & paths,
        lines={path: value for path, value in scope.lines.items() if path in paths},
        identical_renames=scope.identical_renames & paths,
        cuts={path: value for path, value in scope.cuts.items() if path in paths},
    )


def _format_only_paths(root: Path, paths: frozenset[str], *, staged: bool) -> frozenset[str]:
    if not paths:
        return frozenset()
    from .libs.linting import format_only  # ruff: ignore[import-outside-top-level] -- native proof is only needed when changed source intersects an accepted diagnostic budget.

    return format_only.equivalent_paths(root, paths, staged=staged)


def _with_shell_format_severity(
    report: AnalysisReport,
    *,
    paths: Sequence[str] | None,
    staged: bool,
    changed_scope: diagnostic_baseline.ChangedLineScope | None,
) -> AnalysisReport:
    required = paths is not None or staged

    def changed(item: Diagnostic) -> bool:
        if item.location.region is not None:
            return required if changed_scope is None else diagnostic_baseline.touches_changed_lines(item, changed_scope)
        return required or (
            changed_scope is not None
            and (
                isinstance(changed_scope, diagnostic_baseline.UnavailableChangedLines)
                or item.location.path in changed_scope.paths
            )
        )

    tools = tuple(
        replace(
            tool,
            diagnostics=tuple(
                replace(item, severity=Severity.ERROR)
                if item.source == "shfmt" and item.rule_id == "format" and changed(item)
                else item
                for item in tool.diagnostics
            ),
        )
        for tool in report.tools
    )
    return report_from_tools(report.root, tools, coverage=report.coverage)


class _TreeAnalysis(Protocol):
    def __call__(
        self,
        paths: Sequence[str],
        /,
        *,
        revision: Mapping[Path, bytes],
        python_rules: frozenset[RuleId],
        root: Path = ...,
    ) -> AnalysisReport: ...


def _analyze_revision(
    paths: Sequence[str],
    /,
    *,
    root: Path,
    policy: Policy,
    rule_selection: RuleSelection | None,
    use_guard_contracts: bool,
    module_summaries: bool,
    revision: Mapping[Path, bytes],
    python_rules: frozenset[RuleId],
) -> AnalysisReport:
    return analyze_paths(
        paths,
        root=root,
        policy=replace(policy, root=root),
        rule_selection=rule_selection,
        use_guard_contracts=use_guard_contracts,
        module_summaries=module_summaries,
        revision=revision,
        python_rules=python_rules,
    )


@dataclass(frozen=True, slots=True)
class _BaseAnalysis:
    root: Path
    analysis: _TreeAnalysis
    staged: bool

    def report(self, files: frozenset[str], python_rules: frozenset[RuleId]) -> AnalysisReport | None:
        blobs = diagnostic_baseline.base_sources(self.root, sorted(files), staged=self.staged)
        if not blobs:
            return None
        revision = {(self.root / path).resolve(): raw for path, raw in blobs.items()}
        return self.analysis(sorted(blobs), revision=revision, python_rules=python_rules)

    def report_with_base_imports(self, files: frozenset[str], python_rules: frozenset[RuleId]) -> AnalysisReport | None:
        if self.staged:
            return None
        from .libs.diagnostics.base_tree import (  # ruff: ignore[import-outside-top-level] -- only an error the base seems to have needs the whole base.
            base_tree,
        )

        try:
            with base_tree(self.root) as tree:
                report = self.analysis(sorted(files), root=tree, revision={}, python_rules=python_rules)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            problem = str(error)
        else:
            if report.completion is Completion.COMPLETE:
                return report
            problem = "its analysis did not complete"
        sys.stderr.write(
            f"code-standards: did not check whether other changed files cause errors in {', '.join(sorted(files))}: "
            f"could not use the base commit ({problem})\n"
        )
        return None


class _BaseReports(Protocol):
    def report(self, files: frozenset[str], python_rules: frozenset[RuleId]) -> AnalysisReport | None: ...

    def report_with_base_imports(
        self, files: frozenset[str], python_rules: frozenset[RuleId]
    ) -> AnalysisReport | None: ...


class _NoBaseReports(_BaseReports):
    @override
    def report(self, files: frozenset[str], python_rules: frozenset[RuleId]) -> AnalysisReport | None:
        return None

    @override
    def report_with_base_imports(self, files: frozenset[str], python_rules: frozenset[RuleId]) -> AnalysisReport | None:
        return None


_NO_BASE_REPORTS: Final = _NoBaseReports()


def _without_baselined_diagnostics(
    report: AnalysisReport,
    counts: Mapping[str, int],
    *,
    changed_scope: diagnostic_baseline.ChangedLineScope | None = None,
    provenance: diagnostic_baseline.Provenance | None = None,
    base_analysis: _BaseReports = _NO_BASE_REPORTS,
) -> AnalysisReport:
    if not counts:
        return report
    compatibility = ComplexityBaselineResolver(report.root, provenance) if provenance is not None else None
    existing = (
        _base_findings(report, counts, changed_scope, base_analysis)
        if isinstance(changed_scope, diagnostic_baseline.KnownChangedLines)
        else Counter[str]()
    )

    findings = _acceptable_findings(report, changed_scope)
    earlier = _positions_at_base(findings, existing)

    def own_rows(diagnostic: Diagnostic) -> Iterator[str]:
        if diagnostic.fingerprint is not None:
            yield diagnostic.fingerprint
        if compatibility is not None and (row := compatibility.resolve(diagnostic)) is not None:
            yield row

    accepted = earlier | diagnostic_baseline.accepted_positions(
        findings, counts, earlier=earlier, own_rows=own_rows, alternates=baseline_alternates
    )
    hidden = Counter(id(findings[position]) for position in accepted)

    def active(diagnostic: Diagnostic) -> bool:
        if hidden[id(diagnostic)] < 1:
            return True
        hidden[id(diagnostic)] -= 1
        return False

    def filter_tool(item: ToolReport) -> ToolReport:
        if item.policy_failed:
            return item
        diagnostics = tuple(diagnostic for diagnostic in item.diagnostics if active(diagnostic))
        return replace(
            item,
            diagnostics=diagnostics,
            baselined_count=item.baselined_count + len(item.diagnostics) - len(diagnostics),
        )

    tools = tuple(filter_tool(item) for item in report.tools)
    if compatibility is not None and compatibility.issues:
        tools = (*tools, ToolReport("sarj-standards", Completion.FAILED, issues=tuple(compatibility.issues)))
    return report_from_tools(report.root, tools, coverage=report.coverage)


def _acceptable_findings(
    report: AnalysisReport, changed_scope: diagnostic_baseline.ChangedLineScope | None
) -> tuple[Diagnostic, ...]:
    return tuple(
        item
        for tool in report.tools
        if not tool.policy_failed
        for item in tool.diagnostics
        if diagnostic_baseline.is_baselineable(item)
        and not diagnostic_baseline.touches_changed_lines(item, changed_scope)
    )


def _positions_at_base(findings: Sequence[Diagnostic], existing: Counter[str]) -> frozenset[int]:
    unmatched = existing.copy()
    positions: set[int] = set()
    for position, item in enumerate(findings):
        if item.fingerprint is not None and unmatched[item.fingerprint] > 0:
            unmatched[item.fingerprint] -= 1
            positions.add(position)
    return frozenset(positions)


def _base_findings(
    report: AnalysisReport,
    counts: Mapping[str, int],
    changed_scope: diagnostic_baseline.KnownChangedLines,
    base_analysis: _BaseReports,
) -> Counter[str]:
    def is_untouched(item: Diagnostic) -> bool:
        return (
            item.location.path in changed_scope.paths
            and diagnostic_baseline.is_baselineable(item)
            and not diagnostic_baseline.touches_changed_lines(item, changed_scope)
        )

    def unaccepted(findings: Counter[tuple[str, str]]) -> Iterator[tuple[str, str]]:
        return (key for key, count in findings.items() if count > counts.get(key[1], 0))

    compared = frozenset(unaccepted(_native_findings(report, is_untouched)))
    paths = frozenset(path for path, _ in compared)
    python_rules = _python_rules_of(report, compared)
    found = (
        _complete_findings(base_analysis.report(paths, python_rules), paths) if paths else Counter[tuple[str, str]]()
    )
    errors = _native_findings(report, lambda item: item.severity is Severity.ERROR and is_untouched(item))
    if excused := frozenset(key[0] for key in unaccepted(errors) if found[key]):
        with_base_imports = base_analysis.report_with_base_imports(excused, python_rules)
        if with_base_imports is not None:
            kept = Counter({key: count for key, count in found.items() if key[0] not in excused})
            found = kept + (found & _complete_findings(with_base_imports, excused))
    return Counter({fingerprint: count for (_, fingerprint), count in found.items()})


def _python_rules_of(report: AnalysisReport, findings: frozenset[tuple[str, str]]) -> frozenset[RuleId]:
    return frozenset(
        RuleId(item.rule_id)
        for tool in report.tools
        if tool.name == _PYTHON_ANALYZER
        for item in tool.diagnostics
        if item.rule_id is not None and (item.location.path, item.fingerprint) in findings
    )


def _complete_findings(report: AnalysisReport | None, paths: frozenset[str]) -> Counter[tuple[str, str]]:
    if report is None or report.completion is not Completion.COMPLETE:
        return Counter()
    return _native_findings(report, lambda item: item.location.path in paths)


def _native_findings(report: AnalysisReport, selected: Callable[[Diagnostic], bool]) -> Counter[tuple[str, str]]:
    return Counter(
        (item.location.path, item.fingerprint)
        for tool in report.tools
        if tool.name in _REVISION_ANALYZERS
        for item in tool.diagnostics
        if item.fingerprint is not None and selected(item)
    )


def _with_coverage(report: AnalysisReport, coverage: Sequence[CoverageNotice]) -> AnalysisReport:
    notices = tuple(coverage)
    if not notices:
        return report
    combined = tuple(dict.fromkeys((*report.coverage, *notices)))
    return AnalysisReport.from_tools(report.root, report.tools, coverage=combined)


def _analysis_inputs(
    root: Path,
    paths: Sequence[str] | None,
    *,
    adopted: Manifest | None,
    mode: AnalysisMode,
    rule_selection: RuleSelection | None,
) -> list[str]:
    if paths is not None:
        selected = _contained_paths(root, paths)
    elif mode is AnalysisMode.RAW:
        return [str(root)]
    else:
        verify_paths = adopted.verify_paths if adopted is not None else (".",)
        selected = [str(root / path) for path in verify_paths]
    if mode in {AnalysisMode.RAW, AnalysisMode.OBSERVE} or (
        rule_selection is not None and rule_selection.engines.isdisjoint(_TERRAFORM_ENGINES)
    ):
        return selected
    return _with_tracked_terraform_tests(root, selected)


def _with_tracked_terraform_tests(root: Path, selected: Sequence[str]) -> list[str]:
    return list(dict.fromkeys((*selected, *diagnostic_baseline.tracked_terraform_test_paths(root))))


def _selection_policy(root: Path, adopted: Manifest | None, normalized_mode: AnalysisMode) -> Policy:
    return (
        Policy.corpus_from_manifest(root, adopted)
        if normalized_mode in {AnalysisMode.CORPUS, AnalysisMode.BASELINE}
        else (
            Policy.observe_from_manifest(root, adopted)
            if normalized_mode is AnalysisMode.OBSERVE
            else Policy.from_manifest(root, adopted)
        )
    )


@dataclass(frozen=True, slots=True)
class _FinalizedExternal:
    report: AnalysisReport
    scope: diagnostic_baseline.ChangedLineScope | None


@dataclass(frozen=True, slots=True)
class _TailPrepResult:
    combined: AnalysisReport
    precomputed_staged: diagnostic_baseline.PrecomputedStagedScope | None
    warnings: frozenset[RuleSelector]


def _finalize_external_analysis(
    root: Path,
    native: Callable[[], tuple[ToolReport, ...]],
    external: Callable[[], tuple[ToolReport, ...]],
    *,
    jobs: int,
    sql_pass: EmbeddedSQLPass,
    policy: Policy,
    repository: Callable[[], tuple[ToolReport, ...]] | None,
    mode: AnalysisMode,
    rule_selection: RuleSelection | None,
    upstream_rules: UpstreamRules,
    paths: Sequence[str] | None,
    staged: bool,
    trusted: bool,
    budget: diagnostic_baseline.Budget,
    sources: Sequence[str],
) -> _FinalizedExternal:
    want_warnings = mode in _POLICY_OR_OBSERVE_MODES
    can_precompute_scope = staged and jobs > 1 and bool(budget.counts) and not initial_import.locks_index()
    candidate_paths: frozenset[str] = (
        _staged_scope_candidates(root, sources, budget, staged=staged) if can_precompute_scope else frozenset()
    )
    precompute_format_only = trusted and len(candidate_paths) == 1
    result = _run_with_tail_prep(
        root,
        native,
        external,
        jobs=jobs,
        sql_pass=sql_pass,
        policy=policy,
        repository=repository,
        mode=mode,
        rule_selection=rule_selection,
        want_warnings=want_warnings,
        can_precompute_scope=can_precompute_scope,
        candidate_paths=candidate_paths,
        precompute_format_only=precompute_format_only,
    )
    precomputed_staged = result.precomputed_staged
    changed_scope = _analysis_changed_scope(
        root,
        result.combined,
        budget,
        staged=staged,
        shell_format=paths is None and not staged,
        trusted=trusted,
        sources=sources,
        precomputed=None if precomputed_staged is None else precomputed_staged.scope,
        precomputed_paths=candidate_paths,
        precomputed_format_checked=precompute_format_only
        and (precomputed_staged is None or not precomputed_staged.renamed),
        precomputed_all_changed=None if precomputed_staged is None else precomputed_staged.all_changed_paths,
        precomputed_renamed=False if precomputed_staged is None else precomputed_staged.renamed,
    )
    combined = _with_shell_format_severity(result.combined, paths=paths, staged=staged, changed_scope=changed_scope)
    combined = _with_warning_severity(combined, result.warnings, upstream_rules=upstream_rules)
    return _FinalizedExternal(combined, changed_scope)


def _run_with_tail_prep(
    root: Path,
    native: Callable[[], tuple[ToolReport, ...]],
    external: Callable[[], tuple[ToolReport, ...]],
    *,
    jobs: int,
    sql_pass: EmbeddedSQLPass,
    policy: Policy,
    repository: Callable[[], tuple[ToolReport, ...]] | None,
    mode: AnalysisMode,
    rule_selection: RuleSelection | None,
    want_warnings: bool,
    can_precompute_scope: bool,
    candidate_paths: frozenset[str],
    precompute_format_only: bool,
) -> _TailPrepResult:
    empty_warnings: frozenset[RuleSelector] = frozenset()
    if jobs <= 1 or (not want_warnings and not can_precompute_scope):
        combined = _grouped_analysis(
            root, native, external, jobs=jobs, sql_pass=sql_pass, policy=policy, repository=repository
        )
        warnings = _warning_rule_keys(mode, rule_selection) if want_warnings else empty_warnings
        return _TailPrepResult(combined, None, warnings)
    from .libs.linting.process import (  # ruff: ignore[import-outside-top-level] -- only parallel external analysis overlaps tail metadata queries.
        current_cancellation,
        initialize_process_cancellation,
    )

    with ThreadPoolExecutor(
        max_workers=2,
        thread_name_prefix="tail-prep",
        initializer=initialize_process_cancellation,
        initargs=(current_cancellation(),),
    ) as prep_pool:
        early_warnings = (
            prep_pool.submit(copy_context().run, _warning_rule_keys, mode, rule_selection) if want_warnings else None
        )
        early_scope = (
            prep_pool.submit(
                copy_context().run,
                _prepare_staged_scope,
                root,
                candidate_paths,
                precompute_format_only=precompute_format_only,
            )
            if can_precompute_scope
            else None
        )
        combined = _grouped_analysis(
            root, native, external, jobs=jobs, sql_pass=sql_pass, policy=policy, repository=repository
        )
        return _TailPrepResult(
            combined,
            early_scope.result() if early_scope is not None else None,
            early_warnings.result() if early_warnings is not None else empty_warnings,
        )


def _prepare_staged_scope(
    root: Path,
    candidate_paths: frozenset[str],
    *,
    precompute_format_only: bool,
) -> diagnostic_baseline.PrecomputedStagedScope:
    from .libs.linting.process import wait_for_fixes  # ruff: ignore[import-outside-top-level] -- only parallel external analysis overlaps tail metadata queries.

    wait_for_fixes()
    pre = diagnostic_baseline.precompute_staged_changed_scope(root, candidate_paths)
    if (
        precompute_format_only
        and not pre.renamed
        and isinstance(pre.scope, diagnostic_baseline.KnownChangedLines)
        and pre.scope.paths
    ):
        equivalent = _format_only_paths(root, pre.scope.paths, staged=True)
        return replace(pre, scope=replace(pre.scope, paths=pre.scope.paths - equivalent))
    return pre


def _staged_scope_candidates(
    root: Path,
    sources: Sequence[str],
    budget: diagnostic_baseline.Budget,
    *,
    staged: bool,
) -> frozenset[str]:
    if (
        not staged
        or not budget.counts
        or not budget.paths
        or initial_import.locks_index()
        or len(sources) > _EARLY_CHANGED_SCOPE_LIMIT
    ):
        return frozenset()
    relatives = (Path(source).relative_to(root).as_posix() for source in sources)
    return budget.paths.intersection(relatives)


def _grouped_analysis(
    root: Path,
    native: Callable[[], tuple[ToolReport, ...]],
    external: Callable[[], tuple[ToolReport, ...]],
    *,
    jobs: int,
    sql_pass: EmbeddedSQLPass,
    policy: Policy,
    repository: Callable[[], tuple[ToolReport, ...]] | None,
) -> AnalysisReport:
    from .libs.linting import repository_process  # ruff: ignore[import-outside-top-level] -- only grouped analysis hands early results to its workers.
    from .libs.linting.process import wait_for_fixes  # ruff: ignore[import-outside-top-level] -- only grouped analysis can overlap safe fixes.

    def external_then_sql() -> tuple[ToolReport, ...]:
        reports = external()
        wait_for_fixes()
        sql_pass.run()
        return reports

    native = repository_process.with_started_checks(native)
    tools = analyze_groups(root, native, external_then_sql, jobs=jobs, repository=repository)
    return sql_pass.merge(report_from_tools(root, tools), policy=policy)


def _embedded_sql_pass(root: Path, *, files: Sequence[str], adopted: Manifest | None, enabled: bool) -> EmbeddedSQLPass:
    from .libs.linting.embedded_sql import (  # ruff: ignore[import-outside-top-level] -- selected native SQL analysis is an opt-in Python capability.
        EmbeddedSQLPass,
        analyze_embedded_sql,
    )

    return EmbeddedSQLPass(root, files=files, adopted=adopted, enabled=enabled, analyze=analyze_embedded_sql)


def _selected_external_analysis(
    active_selected: Sequence[str],
    *,
    root: Path,
    selected_groups: GroupedPaths,
    adopted: Manifest | None,
    selection_policy: Policy,
    rule_selection: RuleSelection | None,
    normalized_trust: TrustMode,
    include_react_doctor: bool,
    react_doctor_triggered: bool,
    staged: bool,
    react_doctor_full_scan: bool,
    pass_on_unpruned_suppressions: bool,
    python_type_check: bool,
    typescript: bool,
    upstream_rules: UpstreamRules,
    parallel: bool,
) -> tuple[ToolReport, ...]:
    rule_ids = (
        frozenset(str(value) for value in rule_selection.ids_for(RuleEngine.OXLINT))
        if rule_selection is not None
        else None
    )
    selected_capabilities = (
        _selected_external_capabilities(rule_selection, upstream_rules) if rule_selection is not None else None
    )
    run_external = selected_capabilities is None or bool(selected_capabilities)
    external_reports = (
        (
            analyze_external(
                active_selected,
                root=root,
                trust=normalized_trust,
                policy=selection_policy,
                capabilities=(
                    selected_capabilities if rule_selection is not None else frozenset(adopted.enabled_capabilities)
                ),
                grouped=selected_groups,
                rule_ids=rule_ids,
                upstream_rules=upstream_rules,
                security_selection=rule_selection,
                include_react_doctor=include_react_doctor and rule_selection is None,
                force_react_doctor=react_doctor_triggered,
                react_doctor_staged=staged,
                react_doctor_full_scan=react_doctor_full_scan,
                pass_on_unpruned_suppressions=pass_on_unpruned_suppressions,
                python_type_check=python_type_check,
                typescript=typescript,
                parallel=parallel,
            )
            if adopted is not None
            else analyze_external(
                active_selected,
                root=root,
                trust=normalized_trust,
                capabilities=selected_capabilities,
                grouped=selected_groups,
                rule_ids=rule_ids,
                upstream_rules=upstream_rules,
                security_selection=rule_selection,
                include_react_doctor=include_react_doctor and rule_selection is None,
                force_react_doctor=react_doctor_triggered,
                react_doctor_staged=staged,
                react_doctor_full_scan=react_doctor_full_scan,
                pass_on_unpruned_suppressions=pass_on_unpruned_suppressions,
                python_type_check=python_type_check,
                typescript=typescript,
                parallel=parallel,
            )
        )
        if run_external
        else ()
    )
    if rule_selection is not None:
        external_reports = tuple(
            _filter_report_selectors(report, rule_selection, upstream_rules=upstream_rules)
            for report in external_reports
        )
    return external_reports


def _selected_external_capabilities(selection: RuleSelection, upstream_rules: UpstreamRules) -> frozenset[str]:
    engines = selection.engines | frozenset({RuleEngine.OXLINT} if upstream_rules.ids else ())
    return frozenset(capability for engine, capability in _EXTERNAL_ENGINE_CAPABILITIES.items() if engine in engines)


def _with_library_policy(
    root: Path,
    native: AnalysisReport,
    active_selected: Sequence[str],
    selection_policy: Policy,
    *,
    python_paths: Sequence[str] = (),
) -> AnalysisReport:
    try:
        policy = _filter_tool_report(_policy_report(root, active_selected, python_paths=python_paths), selection_policy)
    except (OSError, TypeError, ValueError, ManifestPolicyError) as exc:
        issue = ExecutionIssue("sarj-library-policy", "policy-failure", failure_text(exc))
        policy = ToolReport("sarj-library-policy", Completion.FAILED, issues=(issue,))
    return report_from_tools(root, (*native.tools, policy), coverage=native.coverage)


def _staged_repository_group(
    root: Path,
    *,
    staged: bool,
    jobs: int,
    mode: AnalysisMode,
    rule_selection: RuleSelection | None,
    repository_wide: bool,
) -> Callable[[], tuple[ToolReport, ...]] | None:
    if repository_wide and staged and jobs > 1 and mode is AnalysisMode.POLICY and rule_selection is None:
        from .libs.linting import repository_process  # ruff: ignore[import-outside-top-level] -- only parallel staged checks can use repository checks that started early.

        return partial(_repository_reports, repository_process.staged_analysis(root))
    return None


def _with_repository_analysis(
    root: Path, native: AnalysisReport, *, staged: bool, parallel: bool = False
) -> AnalysisReport:
    if staged and parallel:
        return native
    from .libs.linting.repo_standards import (  # ruff: ignore[import-outside-top-level] -- load libs.linting.repo_standards only when this selected operation executes.
        analyze as analyze_repository,
    )

    repository = _repository_reports(partial(analyze_repository, root, staged=staged))
    return report_from_tools(root, (*native.tools, *repository), coverage=native.coverage) if repository else native


def _skipped_repository_policy(
    root: Path,
    named: Sequence[str] | None,
    *,
    repository_wide: bool,
    mode: AnalysisMode,
    rule_selection: RuleSelection | None,
) -> tuple[CoverageNotice, ...]:
    from .libs.linting.repo_standards import (  # ruff: ignore[import-outside-top-level] -- load libs.linting.repo_standards only when this selected operation executes.
        is_adopted,
    )

    if (
        repository_wide
        or rule_selection is not None
        or mode is not AnalysisMode.POLICY
        or not named
        or not is_adopted(root)
    ):
        return ()
    reason = "repository policy was not checked because only files were named; name no files to check it"
    return (CoverageNotice("repo-standards", reason, len(named), CoverageDisposition.NOT_REQUESTED),)


def _repository_reports(analyze: Callable[[], ToolReport | None]) -> tuple[ToolReport, ...]:
    try:
        repository = analyze()
    except Exception as exc:  # ruff: ignore[catch-exception-or-base-exception] -- dependency contract failures must fail closed.
        issue = ExecutionIssue(
            "repo-standards",
            "integration-failure",
            failure_text(exc),
        )
        repository = ToolReport("repo-standards", Completion.FAILED, issues=(issue,))
    return () if repository is None else (repository,)


def _react_doctor_full_scan(adopted: Manifest | None, paths: Sequence[str] | None, *, staged: bool) -> bool:
    requested_paths = adopted.verify_paths if paths is None and adopted is not None else paths
    return not staged and (requested_paths is None or any(Path(path) == Path() for path in requested_paths))


def _selection_coverage(
    root: Path,
    selected: Sequence[str],
    active_selected: Sequence[str],
    selected_groups: GroupedPaths,
    rule_selection: RuleSelection | None,
    *,
    upstream_rules: UpstreamRules,
) -> list[CoverageNotice]:
    coverage: list[CoverageNotice] = []
    active = frozenset(active_selected)
    excluded = sum(Path(item).is_file() and item not in active for item in selected)
    if excluded:
        coverage.append(
            CoverageNotice(
                "sarj-standards",
                "excluded by repository policy",
                excluded,
                CoverageDisposition.EXCLUDED,
            )
        )
    routed = _routed_for_selection(selected_groups, rule_selection)
    if upstream_rules.ids:
        routed.update(selected_groups.typescript)
    if rule_selection is None:
        routed.update(
            item for item in active_selected if Path(item).is_file() and library_policy_accepts_path(Path(item), root)
        )
    unsupported = sum(Path(item).is_file() and item not in routed for item in active_selected)
    if unsupported:
        coverage.append(
            CoverageNotice(
                "sarj-standards",
                "no bundled analyzer accepts the selected file type",
                unsupported,
            )
        )
    return coverage


def _native_typescript_coverage(
    selected_groups: GroupedPaths,
    adopted: Manifest | None,
    rule_selection: RuleSelection | None,
    coverage: list[CoverageNotice],
    *,
    staged: bool,
) -> None:
    unavailable = CoverageDisposition.NOT_REQUESTED if staged else CoverageDisposition.FAILED
    if selected_groups.typescript and (rule_selection is None or RuleEngine.OXLINT in rule_selection.engines):
        typescript_enabled = adopted is None or "typescript" in adopted.configs
        coverage.append(
            CoverageNotice(
                "oxlint",
                (
                    "native analysis does not run TypeScript; use check or external trusted analysis"
                    if typescript_enabled
                    else "disabled by repository capabilities"
                ),
                len(selected_groups.typescript),
                unavailable if typescript_enabled else CoverageDisposition.NOT_REQUESTED,
            )
        )

    if selected_groups.css and rule_selection is None:
        enabled = adopted is None or "typescript" in adopted.configs
        coverage.append(
            CoverageNotice(
                "stylelint",
                "CSS analysis requires external trusted analysis" if enabled else "disabled by repository capabilities",
                len(selected_groups.css),
                unavailable if enabled else CoverageDisposition.NOT_REQUESTED,
            )
        )


def _analysis_baseline(
    root: Path, adopted: Manifest | None, normalized_mode: AnalysisMode
) -> diagnostic_baseline.Budget:
    return (
        diagnostic_baseline.load_budget(
            root / adopted.diagnostic_baseline,
            require_v2=True,
            expected_bundle_version=__version__,
        )
        if normalized_mode is AnalysisMode.POLICY and adopted is not None and adopted.diagnostic_baseline is not None
        else diagnostic_baseline.Budget({}, None)
    )


def _rule_selection(values: Sequence[str | RuleSelector] | None) -> RuleSelection | None:
    if values is None:
        return None
    if isinstance(values, str):
        msg = "rules must be a sequence of canonical selectors, not one string"
        raise TypeError(msg)
    from sarj_standards.libs.linting import (  # ruff: ignore[import-outside-top-level] -- load the upstream selectors with the catalog.
        security_tools,
    )
    from sarj_standards.libs.repository import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.
        rule_catalog_artifact,
    )

    catalog = rule_catalog_artifact.load()
    raw_rules = _object_list(catalog.get("rules"), "shipped rule catalog rules")
    live: set[RuleSelector] = set()
    live.update(RuleSelector(RuleEngine.CHECKOV, RuleId(rule)) for rule in security_tools.CHECKOV_CHECKS)
    live.update(RuleSelector(RuleEngine.ZIZMOR, RuleId(rule)) for rule in security_tools.ZIZMOR_RULES)
    for value in raw_rules:
        key = value.get("key") if is_object_mapping(value) else None
        if isinstance(key, str):
            live.add(RuleSelector.parse(key))
    selected: set[RuleSelector] = set()
    for value in values:
        selector = value if isinstance(value, RuleSelector) else RuleSelector.parse(value)
        if selector.engine is RuleEngine.ZIZMOR and selector.rule_id in security_tools.ZIZMOR_ONLINE_ONLY:
            msg = f"{selector} cannot run in offline analysis; choose an offline audit"
            raise ValueError(msg)
        if selector not in live:
            msg = f"unknown or invalid rule selector: {value}"
            raise ValueError(msg)
        selected.add(selector)
    return RuleSelection(frozenset(selected))


_TERRAFORM_ENGINES = frozenset({RuleEngine.IAC, RuleEngine.CHECKOV, RuleEngine.ZIZMOR})


def _routed_for_selection(grouped: object, selected: RuleSelection | None) -> set[str]:
    from sarj_standards.libs.linting.runner import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.runner only when this selected operation executes.
        GroupedPaths,
    )

    if not isinstance(grouped, GroupedPaths):
        msg = "analysis routing has an invalid internal type"
        raise TypeError(msg)
    engines = frozenset(RuleEngine) if selected is None else selected.engines
    routed: set[str] = set()
    if RuleEngine.PYTHON in engines:
        routed.update(grouped.python)
    if RuleEngine.SQL in engines:
        routed.update(grouped.sql)
    if not engines.isdisjoint(_TERRAFORM_ENGINES):
        routed.update(grouped.iac)
    if RuleEngine.TEXT in engines:
        routed.update(grouped.text)
        routed.update(grouped.skills)
        routed.update(grouped.kotlin)
    if RuleEngine.OXLINT in engines:
        routed.update(grouped.typescript)
    if selected is None:
        routed.update(grouped.css)
        routed.update(grouped.kotlin)
        routed.update(grouped.swift)
    return routed


def _filter_report_selectors(
    report: ToolReport,
    selected: RuleSelection,
    *,
    upstream_rules: UpstreamRules = _NO_UPSTREAM_RULES,
) -> ToolReport:
    if report.policy_failed:
        return report
    engine = RuleEngine(report.name) if report.name in {oxlint_ids.SOURCE, "zizmor", "checkov"} else None
    allowed: frozenset[str] = frozenset() if engine is None else selected.native_ids_for(engine)
    if engine is RuleEngine.OXLINT:
        allowed |= upstream_rules.ids
    return replace(report, diagnostics=tuple(item for item in report.diagnostics if item.rule_id in allowed))


def _warning_rule_keys(mode: AnalysisMode, selected: RuleSelection | None) -> frozenset[RuleSelector]:
    from sarj_standards.libs.linting.policy import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.policy only when this selected operation executes.
        warning_selectors,
    )
    from sarj_standards.libs.linting.test_value import SELECTORS  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.test_value only when this selected operation executes.

    warnings = warning_selectors()
    if mode is AnalysisMode.OBSERVE and selected is not None:
        return warnings | (selected.selectors & SELECTORS)
    return warnings


def _with_warning_severity(
    report: AnalysisReport,
    selectors: frozenset[RuleSelector],
    *,
    upstream_rules: UpstreamRules = _NO_UPSTREAM_RULES,
) -> AnalysisReport:
    if not selectors and not upstream_rules.warning_only:
        return report
    tools = tuple(
        replace(
            tool,
            diagnostics=tuple(
                replace(item, severity=Severity.WARNING)
                if "required-source-policy" not in item.tags
                and (
                    _selector_for_diagnostic(item) in selectors
                    or (
                        tool.name == oxlint_ids.SOURCE
                        and upstream_rules.warning_only
                        and item.rule_id in upstream_rules.ids
                    )
                )
                else item
                for item in tool.diagnostics
            ),
        )
        for tool in report.tools
    )
    return report_from_tools(report.root, tools, coverage=report.coverage)


def _selector_for_diagnostic(item: Diagnostic) -> RuleSelector | None:
    engine = _engine_for_diagnostic(item)
    if engine is None:
        return None
    identity = item.rule_name
    if engine is RuleEngine.OXLINT and identity.startswith("@sarj/"):
        identity = identity.removeprefix("@sarj/")
    try:
        return RuleSelector(engine, RuleId(identity))
    except ValueError:
        return None


def _engine_for_diagnostic(item: Diagnostic) -> RuleEngine | None:
    return {
        "sarj-python-lint": RuleEngine.PYTHON,
        "sarj-sql-lint": RuleEngine.SQL,
        "sarj-iac-lint": RuleEngine.IAC,
        "sarj-text-lint": RuleEngine.TEXT,
        "python": RuleEngine.PYTHON,
        "sql": RuleEngine.SQL,
        "iac": RuleEngine.IAC,
        "text": RuleEngine.TEXT,
        oxlint_ids.SOURCE: RuleEngine.OXLINT,
        oxlint_ids.LEGACY_SOURCE: RuleEngine.OXLINT,
        "checkov": RuleEngine.CHECKOV,
        "zizmor": RuleEngine.ZIZMOR,
    }.get(item.source)


def _policy_report(root: Path, selected: Sequence[str], *, python_paths: Sequence[str]) -> ToolReport:
    findings = check_selected_library_policy(root, selected, python_paths=python_paths)
    documents: dict[Path, SourceDocument] = {}
    diagnostics: list[Diagnostic] = []
    for finding in findings:
        resolved = (root / finding.path).resolve()
        relative = resolved.relative_to(root)
        if resolved not in documents:
            documents[resolved] = SourceDocument.read(resolved)
        position = documents[resolved].point(line=finding.line, column=finding.column)
        diagnostics.append(
            Diagnostic(
                finding.id,
                finding.message,
                Severity.ERROR,
                "sarj-library-policy",
                Location(relative.as_posix(), position=position),
                rule_id=finding.id,
                help=f"Replace {finding.package} with {finding.replacement}",
            )
        )
    return ToolReport("sarj-library-policy", Completion.COMPLETE, diagnostics=tuple(diagnostics))


def _filter_tool_report(report: ToolReport, policy: Policy) -> ToolReport:
    if report.policy_failed:
        return report
    return replace(report, diagnostics=policy.filter_diagnostics(report.diagnostics))


def _path_inputs(value: object) -> tuple[str, ...]:
    if not _is_path_sequence(value):
        msg = "paths must be a sequence of path strings; pass a list of paths, for example ['source.py']"
        raise ValueError(msg)
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item or "\0" in item:
            msg = "each path must be a nonempty string without NUL; pass a list of paths"
            raise ValueError(msg)
        result.append(item)
    return tuple(result)


def _is_path_sequence(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _contained_paths(root: Path, paths: Sequence[str]) -> list[str]:
    selected: list[str] = []
    for raw in _path_inputs(paths):
        supplied = Path(raw)
        candidate = supplied if supplied.is_absolute() else root / supplied
        try:
            relative = candidate.absolute().relative_to(root)
        except ValueError as exc:
            msg = f"input must exist inside repository root: {raw}"
            raise ValueError(msg) from exc
        cursor = root
        if any(is_link_like(cursor := cursor / part) for part in relative.parts):
            msg = f"input must not traverse a symlink: {raw}"
            raise ValueError(msg)
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root) or not resolved.exists():
            msg = f"input must exist inside repository root: {raw}"
            raise ValueError(msg)
        selected.append(str(resolved))
    return list(dict.fromkeys(selected))


def _sync_target_changes(*, source: Path, destination: Path) -> bool:
    try:
        return not destination.is_file() or source.read_bytes() != destination.read_bytes()
    except OSError:
        return True


def _object_list(
    value: object,  # sarj-noqa: SARJ528 -- Shallow validation preserves unchecked array elements.
    label: str,
) -> list[  # sarj-noqa: SARJ528 -- Shallow validation preserves unchecked array elements.
    object
]:
    if not is_object_list(value):
        msg = f"{label} must be an array"
        raise TypeError(msg)
    return value
