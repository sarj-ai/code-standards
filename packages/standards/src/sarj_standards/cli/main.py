from __future__ import annotations

from collections import Counter
from dataclasses import (
    asdict,  # ruff: ignore[banned-api] -- serialize internal CLI diagnostic report dataclass to JSON output.
    dataclass,
    field,
    replace,
)
from datetime import timedelta
from enum import StrEnum
from functools import lru_cache, partial
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- repository commands report failures from fixed-argument child processes.
import sys
import tempfile
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, Final, NamedTuple, NoReturn

import typer

from sarj_standards import __version__
from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.filesystem import is_link_like, read_prefix


_TEXT_DIAGNOSTIC_LIMIT: Final = 50
_MISSING_TOOLS_EXIT: Final = 69
_LISTED_FIXED_FILES: Final = 10


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from concurrent.futures import Future

    from pydantic import JsonValue
    from sarj_iac_lint.declaration_fixes import KeptDeclaration

    from sarj_standards.libs.adoption import doctor, lifecycle, manifest, service, upgrade
    from sarj_standards.libs.diagnostics import AnalysisReport, Diagnostic, ExecutionIssue, ToolReport
    from sarj_standards.libs.diagnostics.baseline import Budget
    from sarj_standards.libs.linting import autofix
    from sarj_standards.libs.linting.external import UpstreamRules
    from sarj_standards.libs.linting.old_file_fixes import RefusedFile
    from sarj_standards.libs.linting.policy import Policy
    from sarj_standards.libs.linting.process import OverlapCancellation
    from sarj_standards.libs.linting.pytest_coverage import CoverageInput
    from sarj_standards.libs.repository import rule_catalog_artifact
    from sarj_standards.libs.rules import RuleSelector
else:

    class RuleSelector:
        pass


@dataclass(slots=True)
class _CommandState:
    status: int | None = None


_NEXT_STEPS = (
    "\nnext: in your pyproject.toml, add:\n"
    "  [tool.ruff]\n"
    '  extend = ".ruff-strict.toml"\n'
    "\n(or run `code-standards setup`, which writes that and the rest of the wiring)\n"
)
_RELEASE_RESOLUTION_TIMEOUT = timedelta(seconds=120)
_UPDATE_TIMEOUT = timedelta(minutes=30)
_INVALID_DOCTOR_IDS = frozenset(
    {
        "doctor.manifest.invalid",
        "doctor.manifest.destination",
        "doctor.config.unknown",
        "doctor.package-json.invalid",
    }
)
_KEPT_STATUSES: Final = "ACMRT"
_TWO_PATH_STATUSES: Final = "CR"
_HOOK_INSTALL_IDS: Final = frozenset(
    {
        "doctor.hooks.precommit-install",
        "doctor.hooks.lefthook-install",
        "doctor.hooks.commit-message-install",
    }
)
_RULE_SOURCE_ALIASES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "sarj-iac-lint": "iac",
        "sarj-python-lint": "python",
        "sarj-sql-lint": "sql",
        "sarj-text-lint": "text",
    }
)
_BASELINE_RULE_ENGINE_SOURCES: Final[Mapping[str, str]] = MappingProxyType(
    {engine: source for source, engine in _RULE_SOURCE_ALIASES.items()}
)
_REACT_DOCTOR_RULE_SOURCES: Final = frozenset({"react-doctor", "react-hooks-js"})
_REACT_DOCTOR_RULE_PREFIXES: Final = tuple(f"{source}/" for source in sorted(_REACT_DOCTOR_RULE_SOURCES))


class _EvaluationScope(StrEnum):
    CORPUS = "corpus"
    EFFECTIVE = "effective"


@dataclass(frozen=True, slots=True)
class _PytestCoverageArguments:
    artifact: Path | None
    source: Path | None
    root: Path | None
    text_snapshot: Path | None


@dataclass
class _Args:
    cmd: str = ""
    dest: str = "."
    only: list[str] = field(default_factory=list)
    force: bool = False
    check: bool = False
    dry_run: bool = False
    python_dest: str | None = None
    typescript_dest: str | None = None
    swift_dest: str | None = None
    kotlin_dest: str | None = None
    configs: list[str] = field(default_factory=list)
    name: str = ""  # sarj-noqa: SARJ681 -- Flat CLI namespace shares optional string defaults across subcommands.
    files: list[str] = field(default_factory=list)
    repo_cmd: str = ""
    repo_only: list[str] = field(default_factory=list)
    commits: str | None = None
    policy_dest: str | None = None
    private_refs_file: str | None = None  # sarj-noqa: SARJ541 -- Independent options for separate CLI commands.
    text_files: list[str] = field(default_factory=list)
    quiet: bool = False
    roots: list[Path] = field(default_factory=list)
    include_text: Path | None = None
    rules_cmd: str = ""
    repeats: int = 5
    rule_category: _RuleCategoryChoice | None = None
    rule_summary: str = ""
    apply_rule: bool = False
    reference_cmd: str = ""
    docs_cmd: str = ""
    hooks_cmd: str = ""
    no_install: bool = False
    tools_only: bool = False
    commit_policy_only: bool = False
    enable_repository_rules: list[str] = field(default_factory=list)
    repair: bool = False
    message_file: Path | None = None
    profile: manifest.Profile | None = None
    output_format: str = "text"
    offline: bool = False
    target_version: str | None = None
    release_cmd: str = ""
    release_mode: _TypescriptReleaseMode | None = None
    tag: str = ""
    lockfile: Path | None = None
    minimum_age: timedelta | None = None
    release_exclude: list[str] = field(default_factory=list)
    release_exclude_file: list[Path] = field(default_factory=list)
    output: Path | None = None
    external: bool = False
    jobs: int = 1
    python_type_check: bool = True
    typescript: bool = True
    trust: str = "safe"
    trust_repository_code: bool = False
    before: str = ""
    after: str = ""
    github_output: Path | None = None
    release_target: _ReleaseTargetChoice | None = None
    release_targets: list[str] = field(default_factory=list)
    wheels: list[Path] = field(default_factory=list)
    hooks: manifest.HookManager | None = None
    show_cmd: str = ""
    catalog_cmd: str = ""
    typescript_built: bool = False
    exclude_cmd: str = ""
    exclude_kind: _ExcludeKind | None = None
    value: str = ""
    staged: bool = False
    fix: bool = False
    release_commit: str = ""
    max_annotations_per_level: int = 10
    analysis_mode: str = "policy"
    attempts: int = 6
    delay_seconds: timedelta = timedelta(seconds=10)
    ratchet_cmd: str = ""
    baseline_cmd: str = ""
    selected_rules: list[RuleSelector] = field(default_factory=list)
    test_value: bool = False
    observation_base: str | None = None
    pytest_coverage: _PytestCoverageArguments | None = None
    corpus_manifest: Path | None = None
    private_overlay: Path | None = None
    selector: RuleSelector | None = None
    evaluation_scope: _EvaluationScope = _EvaluationScope.CORPUS
    required_added_level: str | None = None
    warn_error_level_changes: bool = False
    baseline: Path | None = None
    baseline_budget: Path | None = None
    baseline_rules: list[str] = field(default_factory=list)
    react_doctor_triggered: bool = False
    package: list[str] = field(default_factory=list)
    exclude_subtree: list[str] = field(default_factory=list)
    allow_increase: bool = False
    slack_catalog: Path = Path()
    prepared_devops: list[Path] = field(default_factory=list)
    prepared_targets: list[str] = field(default_factory=list)
    prepared_only: bool = False
    web_policy: Path | None = None
    preserve_baselines: bool = False


def cmd_sync(args: _Args, *, next_steps: bool = True) -> int:
    from sarj_standards.libs.adoption import service  # ruff: ignore[import-outside-top-level] -- lazy route

    root = _resolve_dest(args.dest)
    try:
        plan = service.plan_sync(
            root,
            configs=args.only or None,
            python_dest=args.python_dest,
            typescript_dest=args.typescript_dest,
            profile=args.profile,
        )
    except ValueError as exc:
        _user_error(str(exc))
    result = service.apply_sync(plan, force=args.force, check=args.check)
    _render_sync(result)
    if (
        result.count(service.SyncOutcome.WRITTEN)
        and next_steps
        and any(target.name == "ruff" for target in plan.targets)
    ):
        print(_NEXT_STEPS)
    return result.status


def _resolve_dest(dest_arg: str) -> Path:
    dest = Path(dest_arg).absolute().resolve()
    if not dest.is_dir():
        _user_error(f"--root {dest} is not a directory")
    return dest


def _user_error(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(2)


def _parse_rule_selector(value: str) -> RuleSelector:
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- parser startup stays lazy
        RuleSelector as LiveRuleSelector,
    )

    try:
        return LiveRuleSelector.parse(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _canonical_baseline_rules(values: Sequence[str]) -> list[str]:
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- defer rules package off CLI startup
        oxlint_ids,
    )

    canonical: list[str] = []
    for value in values:
        selectors = oxlint_ids.canonical_selectors(value)
        if not selectors:
            msg = f"{value} names an ESLint rule that Oxlint does not run; it has no findings to re-baseline"
            raise typer.BadParameter(msg, param_hint="--rule")
        canonical.extend(selectors)
    return list(dict.fromkeys(canonical))


def _render_sync(result: service.SyncResult) -> None:
    from sarj_standards.libs.adoption import service  # ruff: ignore[import-outside-top-level] -- typed lazy route

    for record in result.records:
        destination = record.target.destination
        match record.outcome:
            case service.SyncOutcome.INVALID:
                print(f"invalid: {destination}  (destination must be a regular file)")
            case service.SyncOutcome.DRIFT:
                print(f"drift: {destination}")
            case service.SyncOutcome.OK:
                print(f"ok:    {destination}")
            case service.SyncOutcome.SKIPPED:
                print(f"skip:  {destination}  (exists; pass --force to overwrite)")
            case service.SyncOutcome.WRITTEN:
                print(f"wrote: {destination}")
    invalid = result.count(service.SyncOutcome.INVALID)
    if result.check:
        drift = result.count(service.SyncOutcome.DRIFT)
        suffix = f"; {invalid} invalid" if invalid else ""
        print(f"\nchecked {len(result.records)} config(s); {drift} drifted{suffix}.")
        return
    written = result.count(service.SyncOutcome.WRITTEN)
    skipped = result.count(service.SyncOutcome.SKIPPED)
    suffix = f"; {invalid} invalid" if invalid else ""
    print(f"\nsynced {written}/{len(result.records)} config(s); {skipped} skipped{suffix}.")


def cmd_list() -> int:
    from sarj_standards.libs.adoption.configs import (  # ruff: ignore[import-outside-top-level] -- defer adoption configs off CLI startup
        CONFIG_NAMES,
    )

    for name, (src, dst) in CONFIG_NAMES.items():
        full = CONFIGS_DIR / src
        size = full.stat().st_size if full.exists() else 0
        print(f"{name:8s}  {src:25s}  -> {dst:25s}  ({size:>5d} bytes)")
    return 0


def cmd_path(args: _Args) -> int:
    from sarj_standards.libs.adoption.configs import (  # ruff: ignore[import-outside-top-level] -- defer adoption configs off CLI startup
        CONFIG_NAMES,
    )

    src_name, _ = CONFIG_NAMES[args.name]
    print(CONFIGS_DIR / src_name)
    return 0


def cmd_peers(args: _Args) -> int:
    from sarj_standards.libs.adoption import manifest, packagemanager, scaffold  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    peers = manifest.typescript_peers()
    for name, pin in sorted(peers.items()):
        print(f"{name:50s} {pin}")
    root = _resolve_dest(args.dest)
    adopted = manifest.load(root)
    detected = scaffold.detect(root, typescript_dest=adopted.typescript_dest if adopted is not None else None)
    install_root = detected.typescript_install_root or detected.typescript_root or root
    client = packagemanager.detect(install_root)
    overrides = packagemanager.overrides_for(client)
    workspace = (
        client is packagemanager.PackageManager.PNPM
        or install_root != (detected.typescript_root or root)
        or (install_root / "pnpm-workspace.yaml").is_file()
    )
    yarn = packagemanager.yarn_variant(install_root)
    print(
        f"\ndetected {client} at {install_root}; install with:\n"
        f"{packagemanager.install_command(client, workspace=workspace, yarn=yarn)}"
    )
    if client is packagemanager.PackageManager.PNPM:
        rendered = "\n".join(f"  {json.dumps(key)}: {json.dumps(value)}" for key, value in overrides.entries.items())
        print(f"\n{client} also needs this in pnpm-workspace.yaml:\noverrides:\n{rendered}")
    else:
        print(
            f"\n{client} also needs this in package.json, or the tree does not resolve:\n"
            f"{json.dumps(overrides.as_document(), indent=2)}"
        )
    return 0


def cmd_doctor(args: _Args) -> int:
    from sarj_standards.libs.adoption import doctor  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    root = _resolve_dest(args.dest)
    repair = args.repair
    no_install: bool = args.no_install
    repair_status = 0
    commit_policy_only = doctor.is_commit_policy_only(root)
    if repair:
        if not _prepare_doctor_repair(root, install=not no_install, commit_policy_only=commit_policy_only):
            return 2
        if commit_policy_only:
            commit_policy_status = _repair_commit_policy(root, install=not no_install)
            if commit_policy_status is None:
                return 2
            repair_status = commit_policy_status
        else:
            repair_status = _repair_full_adoption(root, install=not no_install)
        if repair_status > 1:
            print(
                "error: automatic repair did not converge; tracked configuration changes were restored",
                file=sys.stderr,
            )
    findings = doctor.diagnose_commit_policy(root) if commit_policy_only else doctor.diagnose(root)
    if repair and no_install:
        findings = _without_install_findings(findings)
    return _report_doctor(args, root, findings, repair_status)


def _report_doctor(args: _Args, root: Path, findings: Sequence[doctor.Finding], repair_status: int) -> int:
    from sarj_standards.libs.adoption import doctor  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    repair = args.repair
    no_install = args.no_install
    drifted = sum(1 for finding in findings if finding.level is doctor.Level.DRIFT)
    warned = sum(1 for finding in findings if finding.level is doctor.Level.WARN)
    invalid = sum(finding.id in _INVALID_DOCTOR_IDS for finding in findings)
    unadopted = any(finding.id == "doctor.manifest.absent" for finding in findings)
    if args.output_format == "json":
        print(
            json.dumps(
                {
                    "schema": 1,
                    "root": str(root),
                    "summary": {
                        "checked": len(findings),
                        "drifted": drifted,
                        "warnings": warned,
                        "invalid": invalid,
                    },
                    "findings": [finding.as_dict() for finding in findings],
                },
                indent=2,
            )
        )
    else:
        _print_doctor_findings(root, findings, drifted, warned, unadopted=unadopted)
    if invalid:
        return max(repair_status, 2)
    unresolved_install = repair and not no_install and any(finding.id in _HOOK_INSTALL_IDS for finding in findings)
    return max(repair_status, 1 if drifted or unadopted or unresolved_install else 0)


def _prepare_doctor_repair(root: Path, *, install: bool, commit_policy_only: bool) -> bool:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup

    try:
        adopted = manifest.load(root)
    except (OSError, TypeError, ValueError) as exc:
        try:
            adopted = _repair_legacy_manifest(root, install=install)
        except (OSError, TypeError, ValueError) as migration_error:
            details = str(exc)
            migration_details = str(migration_error)
            if migration_details != details:
                details = f"{details}; {migration_details}"
            print(f"error: cannot repair invalid adoption manifest: {details}", file=sys.stderr)
            return False
    if adopted is None and not commit_policy_only:
        print("error: repository is not adopted; run `code-standards setup`", file=sys.stderr)
        return False
    return True


def _repair_commit_policy(root: Path, *, install: bool) -> int | None:
    from sarj_standards.libs.adoption import doctor, hooks, service  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    init_plan = service.plan_commit_policy(root, hook_manager=hooks.detect_manager(root))
    if init_plan.scaffold.errors:
        for error in init_plan.scaffold.errors:
            print(f"error: {error}", file=sys.stderr)
        return None
    current_findings = doctor.diagnose_commit_policy(root)
    current_drift = [finding for finding in current_findings if finding.level is doctor.Level.DRIFT]
    missing_hooks = install and any(finding.id in _HOOK_INSTALL_IDS for finding in current_findings)
    needs_repair = bool(
        init_plan.scaffold.writes
        or init_plan.scaffold.edits
        or init_plan.scaffold.deletes
        or current_drift
        or missing_hooks
    )
    if needs_repair:
        return service.apply_init(init_plan, install=install).status
    return 0


def _repair_full_adoption(root: Path, *, install: bool) -> int:
    from sarj_standards.libs.adoption import doctor, upgrade  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    plan = upgrade.build_plan(root)
    current_findings = list(plan.preflight_findings)
    blockers = upgrade.unmigrated_retired_findings(plan, current_findings)
    if blockers:
        print("warning: automatic repair cannot migrate these retired rule references:", file=sys.stderr)
        for finding in blockers:
            print(f"warning: {finding.where} -- {finding.detail}", file=sys.stderr)
    current_drift = [finding for finding in current_findings if finding.level is doctor.Level.DRIFT]
    missing_hooks = install and any(finding.id in _HOOK_INSTALL_IDS for finding in current_findings)
    return (
        0
        if not plan.changes and not current_drift and not missing_hooks
        else upgrade.apply(
            plan,
            install=install,
            allow_retired_debt=bool(blockers),
        )
    )


def _without_install_findings(findings: Sequence[doctor.Finding]) -> list[doctor.Finding]:
    from sarj_standards.libs.adoption import doctor, upgrade  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    return [
        doctor.Finding(
            doctor.Level.WARN,
            finding.where,
            f"{finding.detail}; installation intentionally skipped",
            finding.id,
            finding.remediation,
        )
        if (
            (finding.level is doctor.Level.DRIFT and upgrade.is_install_remediable(finding))
            or finding.id in _HOOK_INSTALL_IDS
        )
        else finding
        for finding in findings
    ]


def _print_doctor_findings(
    root: Path, findings: Sequence[doctor.Finding], drifted: int, warned: int, *, unadopted: bool
) -> None:
    from sarj_standards.libs.adoption import doctor  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    print(f"root:   {root}")
    for finding in findings:
        print(f"{finding.level.value:6s} {finding.id} {finding.where}  --  {finding.detail}")
    print(f"\nchecked {len(findings)} configuration site(s); {drifted} drifted; {warned} warning(s).")
    remediations = (
        ["run `code-standards setup`"]
        if unadopted
        else list(
            dict.fromkeys(
                finding.remediation
                for finding in findings
                if (finding.level is doctor.Level.DRIFT or finding.id in _HOOK_INSTALL_IDS) and finding.remediation
            )
        )
    )
    for remediation in remediations:
        print(f"fix: {remediation}")


def _repair_legacy_manifest(root: Path, *, install: bool) -> manifest.Manifest:
    from sarj_standards.libs.adoption import manifest, service  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    legacy = manifest.load_for_setup(root)
    if legacy is None:
        msg = "repository is not adopted; run `code-standards setup`"
        raise ValueError(msg)
    migration = service.plan_init(
        root,
        configs=legacy.configs,
        python_dest=legacy.python_dest,
        typescript_dest=legacy.typescript_dest,
        profile=legacy.profile,
        hook_manager=legacy.hook_manager,
        allow_existing_nested_oxlint=True,
    )
    if migration.scaffold.errors or migration.sync is None:
        detail = "; ".join(migration.scaffold.errors) or "setup plan is not applicable"
        msg = f"cannot repair legacy adoption: {detail}"
        raise ValueError(msg)
    migrated = service.apply_init(migration, install=install)
    if migrated.status:
        msg = f"cannot repair legacy adoption: {migrated.error}"
        raise ValueError(msg)
    adopted = manifest.load(root)
    if adopted is None:
        msg = "legacy manifest migration did not produce an adopted repository"
        raise ValueError(msg)
    return adopted


def cmd_update(args: _Args) -> int:
    from packaging.version import (  # ruff: ignore[import-outside-top-level] -- defer packaging off CLI startup
        InvalidVersion,
        Version,
    )

    from sarj_standards.libs.adoption import upgrade  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    target_version: str | None = None
    if args.target_version is not None:
        try:
            target_version = str(Version(args.target_version))
        except InvalidVersion:
            print(f"error: invalid standards version: {args.target_version}", file=sys.stderr)
            return 2
        if target_version != args.target_version:
            print(
                f"error: standards version must be canonical ({target_version}), got {args.target_version}",
                file=sys.stderr,
            )
            return 2

    bootstrapped = (
        os.environ.get(  # ruff: ignore[banned-api] -- private recursion sentinel, not application settings
            "SARJ_STANDARDS_BOOTSTRAPPED"
        )
        == "1"
    )
    if (
        target_version is not None
        and (bootstrapped or args.offline)
        and Version(__version__) != Version(target_version)
    ):
        print(
            f"error: exact update requested standards {target_version}, but the executing bundle is {__version__}",
            file=sys.stderr,
        )
        return 2

    if not args.offline and not bootstrapped:
        return _bootstrap_update(args, target_version)
    if args.offline:
        args.no_install = True
    root = _resolve_dest(args.dest)
    migrated_legacy = _prepare_update_manifest(root, check=args.check or args.preserve_baselines)
    if migrated_legacy is None:
        return 2
    try:
        plan = upgrade.build_plan(root)
    except (OSError, TypeError, ValueError) as exc:
        print(f"error: cannot plan upgrade: {exc}", file=sys.stderr)
        return 2
    preflight_findings = list(plan.preflight_findings)
    if not _update_preflight(plan, preflight_findings, preserve_baselines=args.preserve_baselines):
        return 2
    preview = upgrade.render(plan.changes, plan.notes)
    if args.check:
        return _preview_update(root, plan, preflight_findings, preview)
    return _apply_update(args, root, plan, preflight_findings, preview, migrated_legacy=migrated_legacy)


def _bootstrap_update(args: _Args, target_version: str | None) -> int:

    executable = shutil.which("uvx")
    if executable is None:
        print(
            "error: uvx is required to resolve the latest standards release; install uv and retry "
            "(--offline only reconverges the executing bundle)",
            file=sys.stderr,
        )
        return 2
    from sarj_standards.libs.adoption import launcher  # ruff: ignore[import-outside-top-level] -- lazy route

    command = [
        "--root",
        str(_resolve_dest(args.dest)),
        "update",
    ]
    if target_version is None:
        command.append("--offline")
    else:
        command.extend(("--to", target_version))
    if args.check:
        command.append("--check")
    if args.no_install:
        command.append("--no-install")
    if args.preserve_baselines:
        command.append("--preserve-baselines")
    environment = dict(os.environ)  # ruff: ignore[banned-api] -- preserve the caller environment for uvx
    environment["SARJ_STANDARDS_BOOTSTRAPPED"] = "1"
    environment.setdefault("UV_PYTHON_DOWNLOADS_JSON_URL", launcher.PYTHON_DOWNLOADS)
    return _run_resolved_update(
        launcher.argv(executable=executable, version=target_version, refresh=True), command, environment
    )


def _prepare_update_manifest(root: Path, *, check: bool) -> bool | None:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup

    migrated_legacy = False
    try:
        manifest.load(root)
    except (OSError, TypeError, ValueError) as exc:
        migration_error: OSError | TypeError | ValueError | None = None
        try:
            legacy = manifest.load_for_setup(root)
        except (OSError, TypeError, ValueError) as legacy_error:
            legacy = None
            migration_error = legacy_error
        if legacy is None:
            print(f"error: cannot plan upgrade: {migration_error or exc}", file=sys.stderr)
            return None
        if check:
            print(
                "error: the adoption manifest needs a one-way migration; run "
                "`code-standards doctor --repair --no-install`, then retry update",
                file=sys.stderr,
            )
            return None
        try:
            _repair_legacy_manifest(root, install=False)
            migrated_legacy = True
        except (OSError, TypeError, ValueError) as migration_error:
            print(f"error: cannot migrate legacy adoption before update: {migration_error}", file=sys.stderr)
            return None
        print("migrated: legacy adoption manifest")
    return migrated_legacy


def _update_preflight(
    plan: upgrade.UpgradePlan, preflight_findings: Sequence[doctor.Finding], *, preserve_baselines: bool
) -> bool:
    from sarj_standards.libs.adoption import upgrade  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    try:
        protected = upgrade.baseline_and_suppression_changes(plan) if preserve_baselines else ()
    except (OSError, TypeError, ValueError) as exc:
        print(f"error: cannot preserve baseline state: {exc}", file=sys.stderr)
        return False
    if protected:
        paths = ", ".join(str(path.relative_to(plan.root)) for path in protected)
        print(f"error: baseline preservation requires a separate migration for: {paths}", file=sys.stderr)
        return False
    invalid = [finding for finding in preflight_findings if finding.id in _INVALID_DOCTOR_IDS]
    if invalid:
        for finding in invalid:
            print(f"error: {finding.id} {finding.where} -- {finding.detail}", file=sys.stderr)
            if finding.remediation:
                print(f"fix: {finding.remediation}", file=sys.stderr)
        return False
    blockers = upgrade.unmigrated_retired_findings(plan, preflight_findings)
    if blockers:
        for finding in blockers:
            print(f"error: {finding.where} -- {finding.detail}", file=sys.stderr)
        return False
    return True


def _preview_update(
    root: Path, plan: upgrade.UpgradePlan, preflight_findings: Sequence[doctor.Finding], preview: str
) -> int:
    from sarj_standards.libs.adoption import doctor  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    drifted = [finding for finding in preflight_findings if finding.level is doctor.Level.DRIFT]
    if preview:
        print(preview)
    elif drifted:
        print(
            f"bundle current: {root} has standards {__version__},"
            f" but doctor found {len(drifted)} configuration drift(s)"
        )
    else:
        print(f"current: {root} already matches standards {__version__}")
    _print_drift(drifted)
    return 1 if plan.changes or drifted else 0


def _print_drift(findings: Sequence[doctor.Finding]) -> None:
    for finding in findings:
        print(f"drift: {finding.id} {finding.where} -- {finding.detail}")
    for remediation in dict.fromkeys(finding.remediation for finding in findings if finding.remediation):
        print(f"fix: {remediation}")


def _apply_update(
    args: _Args,
    root: Path,
    plan: upgrade.UpgradePlan,
    preflight_findings: Sequence[doctor.Finding],
    preview: str,
    *,
    migrated_legacy: bool,
) -> int:
    from sarj_standards.libs.adoption import doctor, lifecycle, upgrade  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    current_drift = [finding for finding in preflight_findings if finding.level is doctor.Level.DRIFT]
    missing_hooks = not args.no_install and any(finding.id in _HOOK_INSTALL_IDS for finding in preflight_findings)
    skipped_commands = (
        lifecycle.install_commands(root, plan.ecosystems, hook_manager=plan.adopted.hook_manager)
        if args.no_install
        else []
    )
    if not plan.changes and not current_drift and not missing_hooks and not skipped_commands and not migrated_legacy:
        print(f"current: {root} already matches standards {__version__}")
        return 0
    print(preview or f"current: {root} already matches standards {__version__}", flush=True)
    previewed_notes = len(plan.notes)
    status = upgrade.apply(plan, install=not args.no_install, preserve_baselines=args.preserve_baselines)
    if status:
        return _report_failed_update(root, status)
    for note in plan.notes[previewed_notes:]:
        print(f"note: {note}")
    return _update_postflight(root, skipped_commands, no_install=args.no_install)


def _update_postflight(root: Path, skipped_commands: Sequence[lifecycle.Command], *, no_install: bool) -> int:
    from sarj_standards.libs.adoption import doctor  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    postflight_findings = doctor.diagnose(root)
    invalid = [finding for finding in postflight_findings if finding.id in _INVALID_DOCTOR_IDS]
    if invalid:
        for finding in invalid:
            print(f"error: {finding.id} {finding.where} -- {finding.detail}", file=sys.stderr)
        return 2
    unresolved_hooks = [finding for finding in postflight_findings if finding.id in _HOOK_INSTALL_IDS]
    if not no_install and unresolved_hooks:
        for finding in unresolved_hooks:
            print(f"error: {finding.id} {finding.where} -- {finding.detail}", file=sys.stderr)
        return 1
    return _report_updated(root, postflight_findings, skipped_commands, no_install=no_install)


def _report_updated(
    root: Path,
    postflight_findings: Sequence[doctor.Finding],
    skipped_commands: Sequence[lifecycle.Command],
    *,
    no_install: bool,
) -> int:
    from sarj_standards.libs.adoption import doctor, upgrade  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    drifted = [finding for finding in postflight_findings if finding.level is doctor.Level.DRIFT]
    pending = [finding for finding in drifted if no_install and upgrade.is_install_remediable(finding)]
    remaining = [finding for finding in drifted if not (no_install and upgrade.is_install_remediable(finding))]
    if pending or skipped_commands:
        print(
            f"updated configuration: {root} now uses standards {__version__};"
            f" setup is incomplete ({len(skipped_commands)} setup command(s) skipped;"
            f" {len(pending)} finding(s) pending)"
        )
        for finding in pending:
            print(f"pending: {finding.id} {finding.where} -- {finding.detail}")
        print("next: run the skipped setup command(s), then `code-standards doctor`:")
        for command in skipped_commands:
            print(f"      {shlex.join(command.argv)}  (in {command.cwd})")
        _print_drift(remaining)
        return 0
    print(f"updated: {root} now uses standards {__version__}")
    print("next: run `code-standards check --trust-repository-code` and review every new finding")
    _print_drift(remaining)
    return 0


def _report_failed_update(root: Path, status: int) -> int:
    from sarj_standards.libs.adoption import doctor, transaction  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    print(transaction.UPDATE_RESTORED, file=sys.stderr)
    remaining = [finding for finding in doctor.diagnose(root) if finding.level is doctor.Level.DRIFT]
    for finding in remaining:
        print(f"error: {finding.id} {finding.where} -- {finding.detail}", file=sys.stderr)
    for remediation in dict.fromkeys(finding.remediation for finding in remaining if finding.remediation):
        print(f"fix: {remediation}", file=sys.stderr)
    return status


def _run_resolved_update(
    launcher_command: Sequence[str], arguments: Sequence[str], environment: Mapping[str, str]
) -> int:
    if environment.get("UV_NO_CACHE", "").lower() not in {"1", "true", "yes", "on"}:
        return _resolve_and_run_update(launcher_command, arguments, environment, environment)
    try:
        with tempfile.TemporaryDirectory(prefix="standards-update-") as cache_directory:
            resolution_environment = dict(environment)
            resolution_environment.pop("UV_NO_CACHE")
            resolution_environment["UV_CACHE_DIR"] = cache_directory
            return _resolve_and_run_update(launcher_command, arguments, resolution_environment, environment)
    except OSError as exc:
        print(f"error: cannot manage the temporary standards update cache: {exc}", file=sys.stderr)
        return 2


def _resolve_and_run_update(
    launcher_command: Sequence[str],
    arguments: Sequence[str],
    resolution_environment: Mapping[str, str],
    environment: Mapping[str, str],
) -> int:
    resolve_command = [*launcher_command[:-1], "python", "-I", "-c", "import sys; print(sys.executable)"]
    try:
        resolved = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed executable and argv
            resolve_command,
            check=False,
            env=resolution_environment,
            stdout=subprocess.PIPE,
            text=True,
            timeout=_RELEASE_RESOLUTION_TIMEOUT.total_seconds(),
        )
    except subprocess.TimeoutExpired:
        print(
            "error: resolving the requested standards release timed out; check the network and retry", file=sys.stderr
        )
        return 2
    except OSError as exc:
        print(f"error: cannot resolve the requested standards release: {exc}", file=sys.stderr)
        return 2
    if resolved.returncode:
        return resolved.returncode
    interpreter = resolved.stdout.strip()
    if not interpreter or not Path(interpreter).is_absolute():
        print("error: release resolution did not return an absolute Python interpreter path", file=sys.stderr)
        return 2
    try:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- interpreter resolved by uvx
            [interpreter, "-I", "-m", "sarj_standards", *arguments],
            check=False,
            env=environment,
            timeout=_UPDATE_TIMEOUT.total_seconds(),
        ).returncode
    except subprocess.TimeoutExpired:
        print(
            "error: standards update execution exceeded 30 minutes after release resolution; "
            "inspect the installation and verification output before retrying",
            file=sys.stderr,
        )
        return 2
    except OSError as exc:
        print(f"error: cannot execute the resolved standards release: {exc}", file=sys.stderr)
        return 2


def cmd_setup(args: _Args) -> int:
    root = _resolve_dest(args.dest)
    if args.enable_repository_rules and (args.tools_only or args.commit_policy_only):
        print("error: --enable-repository-rule requires full repository setup", file=sys.stderr)
        return 2
    if args.tools_only:
        return _setup_tools_only(args, root)
    selected_configs = tuple(dict.fromkeys((*args.configs, *args.only)))
    try:
        init_plan = _setup_plan(args, root, selected_configs)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: unsafe initialization plan: {exc}", file=sys.stderr)
        return 2
    plan = init_plan.scaffold
    if plan.errors:
        for error in plan.errors:
            print(f"error: {error}", file=sys.stderr)
        print("setup made no changes; resolve the wiring errors above and rerun", file=sys.stderr)
        return 2

    detected = [
        name
        for name, present in (
            ("python", plan.ecosystems.python),
            ("typescript", plan.ecosystems.typescript),
            ("swift", plan.ecosystems.swift),
            ("kotlin-mobile", plan.ecosystems.kotlin),
        )
        if present
    ]
    if args.commit_policy_only:
        print("scope: commit policy only (language tooling is untouched)")
    else:
        print(f"detected: {', '.join(detected) or 'nothing'}")
        print(f"configs: {', '.join(plan.configs)}")
    if args.dry_run:
        _preview_setup(args, init_plan)
    else:
        status = _apply_setup(args, root, init_plan)
        if status:
            return status

    _report_setup(args, root, init_plan)
    return 0


def _setup_tools_only(args: _Args, root: Path) -> int:
    from sarj_standards.libs.adoption import devops  # ruff: ignore[import-outside-top-level] -- explicit native installation avoids ordinary adoption writes.

    if any(
        (
            args.no_install,
            args.dry_run,
            args.commit_policy_only,
            args.force,
            args.hooks,
            args.python_dest,
            args.typescript_dest,
            args.swift_dest,
            args.kotlin_dest,
            args.profile,
            args.only,
            args.configs,
        )
    ):
        print("error: --tools-only cannot be combined with adoption or preview options", file=sys.stderr)
        return 2
    try:
        result = devops.setup_tools_only(root)
    except (OSError, ValueError) as error:
        print(f"error: cannot install native tools: {error}", file=sys.stderr)
        return 2
    return _report_doctor(args, root, list(result.findings), result.status)


def _preview_setup(args: _Args, init_plan: service.InitPlan) -> None:
    print("\n-- dry run; nothing is written --")
    if init_plan.sync is not None:
        pending_sync = 0
        for target in init_plan.sync.targets:
            if not target.destination.is_file() or target.destination.read_bytes() != target.source.read_bytes():
                print(f"would sync:  {target.destination}")
                pending_sync += 1
        if not pending_sync:
            print("configs are current")
    if not args.no_install:
        for command in init_plan.install_commands:
            print(f"would run:   {shlex.join(command.argv)}  (in {command.cwd})")


def _apply_setup(args: _Args, root: Path, init_plan: service.InitPlan) -> int:
    from sarj_standards.libs.adoption import doctor, service  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    result = service.apply_init(init_plan, install=not args.no_install)
    if not isinstance(result, service.InitSucceeded):
        event = "interrupted" if result.failure is service.InitFailure.INTERRUPTED else "failed"
        print(
            f"error: initialization {event}; rollback and generated-environment cleanup were attempted",
            file=sys.stderr,
        )
        if result.error:
            print(f"detail: {result.error}", file=sys.stderr)
        return result.status
    _render_sync(result.sync)
    for note in result.notes:
        print(f"note: {note}")
    if not args.no_install:
        unresolved_hooks = [finding for finding in doctor.diagnose(root) if finding.id in _HOOK_INSTALL_IDS]
        if unresolved_hooks:
            for finding in unresolved_hooks:
                print(
                    f"error: {finding.id} {finding.where} -- {finding.detail}",
                    file=sys.stderr,
                )
            return 1

    return 0


def _report_setup(args: _Args, root: Path, init_plan: service.InitPlan) -> None:
    from sarj_standards.libs.adoption import scaffold  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    plan = init_plan.scaffold
    verb_write = "would write" if args.dry_run else "wrote"
    verb_edit = "would append to" if args.dry_run else "appended to"
    verb_delete = "would remove" if args.dry_run else "removed"
    for path, _contents in plan.writes:
        print(f"{verb_write}: {path}")
    for path, _addition in plan.edits:
        print(f"{verb_edit}: {path}")
    for path in plan.deletes:
        print(f"{verb_delete}: {path}")
    for path, reason in plan.skips:
        print(f"skip:  {path}  ({reason})")

    for note in plan.notes:
        print(f"\nnote:  {note}")
    if args.no_install and init_plan.install_commands:
        print("\nnext:  dependency and hook installation was skipped; run:")
        for command in init_plan.install_commands:
            print(f"       {shlex.join(command.argv)}  (in {command.cwd})")
    if args.commit_policy_only:
        print("\nCI:    .github/workflows/commit-policy.yml runs the exact-base commit policy")
    else:
        workflows = scaffold.standards_check_workflows(root)
        if workflows:
            rendered = ", ".join(path.relative_to(root).as_posix() for path in workflows)
            print(f"\nCI:    {rendered} runs the pinned quality gate")
        else:
            print("\nCI:    would write .github/workflows/standards.yml")


def _setup_plan(args: _Args, root: Path, selected_configs: tuple[str, ...]) -> service.InitPlan:
    from sarj_standards.libs.adoption import service  # ruff: ignore[import-outside-top-level] -- lazy route

    if args.commit_policy_only:
        incompatible = any(
            (
                selected_configs,
                args.python_dest,
                args.typescript_dest,
                args.swift_dest,
                args.kotlin_dest,
                args.profile,
            )
        )
        if incompatible:
            msg = "--commit-policy-only cannot be combined with config, destination, or profile options"
            raise ValueError(msg)
        return service.plan_commit_policy(root, force=args.force, hook_manager=args.hooks)
    return service.plan_init(
        root,
        force=args.force,
        configs=selected_configs or None,
        python_dest=args.python_dest,
        typescript_dest=args.typescript_dest,
        swift_dest=args.swift_dest,
        kotlin_dest=args.kotlin_dest,
        profile=args.profile,
        hook_manager=args.hooks,
        enable_repository_rules=args.enable_repository_rules,
    )


def cmd_verify(args: _Args) -> int:
    root = _resolve_dest(args.dest)
    doctor_status = cmd_doctor(args)
    if doctor_status:
        return doctor_status
    sync_args = _Args()
    sync_args.dest = str(root)
    sync_args.check = True
    sync_status = cmd_sync(sync_args, next_steps=False)
    if sync_status:
        return sync_status
    adopted = _declared_manifest(args)
    if args.fix:
        return _run_canonical_check(
            root,
            None,
            raw=adopted is None,
            jobs=args.jobs,
            trusted=args.trust_repository_code,
            python_type_check=args.python_type_check,
            typescript=args.typescript,
            fix_args=args,
            fix_scope=_CheckScope(repository_wide=True),
        )
    return _run_canonical_check(
        root,
        None,
        raw=adopted is None,
        jobs=args.jobs,
        trusted=args.trust_repository_code,
        python_type_check=args.python_type_check,
        typescript=args.typescript,
    )


def _declared_manifest(args: _Args) -> manifest.Manifest | None:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup

    try:
        return manifest.load(_resolve_dest(args.dest))
    except TypeError, ValueError, SystemExit:
        return None


def cmd_library_policy(args: _Args, *, selected_paths: Iterable[str] | None = None) -> int:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup
    from sarj_standards.libs.linting import library_policy  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting only when this selected operation executes.

    root = _resolve_dest(args.dest)
    try:
        adopted = manifest.load(root)
    except (OSError, TypeError, ValueError) as exc:
        print(f"error: invalid standards manifest: {exc}", file=sys.stderr)
        return 2
    profile = args.profile or (adopted.profile if adopted is not None else "standard")
    try:
        findings = (
            library_policy.scan(root) if selected_paths is None else library_policy.scan_paths(root, selected_paths)
        )
    except library_policy.ManifestPolicyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.output_format == "json":
        print(
            json.dumps(
                {
                    "profile": profile,
                    "findings": [
                        {
                            "id": finding.id,
                            "path": str(finding.path),
                            "line": finding.line,
                            "column": finding.column,
                            "package": finding.package,
                            "replacement": finding.replacement,
                            "message": finding.message,
                        }
                        for finding in findings
                    ],
                },
                indent=2,
            )
        )
    elif findings or not args.quiet:
        print("\n".join(finding.render() for finding in findings) or "library policy ✓")
    return 1 if findings else 0


def cmd_check(args: _Args) -> int:
    root = _resolve_dest(args.dest)
    if args.fix and _validate_analysis_output(args, root):
        return 2
    scope = _CheckScope(repository_wide=not args.files)
    if args.staged:
        from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
            staged_environment,
        )

        try:
            scope.git_environment = staged_environment(root)
        except (OSError, ValueError) as exc:
            return _staged_input_error(args, root, str(exc))
    catalog_status = 0 if args.selected_rules or args.tools_only else _check_conventional_slack_catalog(args, root)
    if catalog_status:
        return catalog_status
    if not args.staged or args.jobs == 1 or args.selected_rules or args.tools_only:
        return _run_check(args, root, scope)
    from sarj_standards.libs.linting import (  # ruff: ignore[import-outside-top-level] -- only parallel staged checks start the repository checks early.
        repository_process,
    )

    with repository_process.started(root):
        from sarj_standards.libs.linting import (  # ruff: ignore[import-outside-top-level] -- lightweight proof slot avoids importing format_only before scope selection.
            format_only_state,
        )

        with format_only_state.kept_proof():
            return _run_check(args, root, scope)


def _run_check(args: _Args, root: Path, scope: _CheckScope) -> int:
    selection_status = _select_check_scope(args, root, scope)
    if selection_status is not None:
        return selection_status
    if len(args.files) == 1 and Path(args.files[0]).resolve() == root:
        args.files = []
        scope.repository_wide = True
    if args.tools_only:
        args.files.extend(scope.type_peers)
        return _check_needed_tools(args, root, scope)
    if args.selected_rules:
        return _apply_check_fixes(args, root, scope) or _check_selected_rules(args, root, scope)
    preparation_status = _prepare_check_inputs(args, root, scope)
    if preparation_status is not None:
        return preparation_status
    if args.output_format != "text":
        return _check_machine_output(args, root, scope)
    status = _with_missing_fix_tools(_check_text_output(args, root, scope), scope)
    return max(status, 2) if scope.unproven_guards else status


def _check_needed_tools(args: _Args, root: Path, scope: _CheckScope) -> int:
    if args.selected_rules:
        return 0
    from sarj_standards.libs.linting import (  # ruff: ignore[import-outside-top-level] -- only the tool check needs every analyzer's selection.
        needed_tools,
        outdated_git,
        repo_standards,
        runner,
    )

    if (outdated := outdated_git.find_outdated_git(root)) is not None and repo_standards.cannot_read_repository(
        root, staged=args.staged
    ):
        print(f"Not checked: your code was not judged. {outdated.explanation}.", file=sys.stderr)
        return _MISSING_TOOLS_EXIT

    if args.staged and scope.repository_wide and repo_standards.is_staged_scope_outdated(root):
        print(repo_standards.STAGED_SCOPE_OUTDATED, end="", file=sys.stderr)
        return _MISSING_TOOLS_EXIT

    files = args.files if args.files or args.staged or scope.pull_request_scoped else None
    if args.staged:
        files = [path for path in args.files if runner.accepts_hook_path(Path(path), root=root)]
    missing = needed_tools.missing_tools(
        root,
        files,
        trusted=args.trust_repository_code,
        typescript=args.typescript,
        python_types=args.python_type_check,
        removes_unused=args.fix,
    )
    if not missing:
        return 0
    print(needed_tools.missing_tools_text(missing), end="", file=sys.stderr)
    return _MISSING_TOOLS_EXIT


def _with_missing_fix_tools(status: int, scope: _CheckScope) -> int:
    if not scope.missing_fix_tools:
        return status
    print(
        f"code-standards: not finished, because {', '.join(scope.missing_fix_tools)} is not installed here. "
        "Run the repository's locked package install or `code-standards setup`, then retry.",
        file=sys.stderr,
    )
    return max(status, 2)


def _prepare_check_inputs(args: _Args, root: Path, scope: _CheckScope) -> int | None:
    from sarj_standards.libs.linting import runner  # ruff: ignore[import-outside-top-level] -- source routing is needed only for check execution.

    if args.staged:
        health_status = _check_staged_adoption_health(root, args.files, args=args)
        if health_status:
            return health_status
        args.files = [path for path in args.files if runner.accepts_hook_path(Path(path), root=root)]
    return _apply_check_fixes(args, root, scope)


def _apply_check_fixes(args: _Args, root: Path, scope: _CheckScope) -> int | None:
    if args.fix:
        fix = partial(
            _apply_safe_fixes,
            root,
            args.files,
            args=args,
            scoped=args.staged or scope.pull_request_scoped,
            past_missing_tools=args.output_format == "text",
        )
        result = _fix_beside_check(fix, args, root, scope) if _can_check_beside_fixes(args, root) else fix()
        scope.unproven_guards = result.unproven_guards and args.output_format == "text" and not args.selected_rules
        if result.status > 1 and not result.only_missing_tools and not scope.unproven_guards:
            return _emit_fix_failure(args, root, result.status)
        scope.missing_fix_tools = result.only_missing_tools
        if result.changed and args.staged:
            review_status = (
                _check_after_fixes(args, root, scope, result.changed)
                if args.output_format == "text" and not args.selected_rules
                else _emit_fix_review_required(args, root)
            )
            return _with_missing_fix_tools(review_status, scope)
    args.files.extend(scope.type_peers)
    return None


def _check_after_fixes(args: _Args, root: Path, scope: _CheckScope, changed: Sequence[Path]) -> int:
    if (report := _run_report_after_fixes(args, root, scope, changed)) is None:
        return _emit_fix_review_required(args, root)
    if not report.ok and (pruned := _prune_fixable_suppressions(args, root, scope, report, paths=args.files)):
        return _report_after_fixes(args, root, scope, tuple(dict.fromkeys((*changed, *pruned))))
    _print_after_fixes_report(report)
    return _emit_fix_review_required(args, root)


def _report_after_fixes(args: _Args, root: Path, scope: _CheckScope, changed: Sequence[Path]) -> int:
    if (report := _run_report_after_fixes(args, root, scope, changed)) is not None:
        _print_after_fixes_report(report)
    return _emit_fix_review_required(args, root)


def _run_report_after_fixes(
    args: _Args, root: Path, scope: _CheckScope, changed: Sequence[Path]
) -> AnalysisReport | None:
    from sarj_standards.libs.linting import after_fixes  # ruff: ignore[import-outside-top-level] -- only a check that fixed files reports what the fixes left.

    names = _repository_relative_names(root, map(str, changed))
    more = f" and {len(names) - _LISTED_FIXED_FILES} more" if len(names) > _LISTED_FIXED_FILES else ""
    print(
        f"code-standards: safe fixes changed {', '.join(names[:_LISTED_FIXED_FILES])}{more}. Checking what is left.",
        file=sys.stderr,
        flush=True,
    )
    analyze = partial(
        _canonical_report,
        root,
        args.files,
        trusted=args.trust_repository_code,
        staged=True,
        react_doctor_triggered=scope.react_doctor_triggered,
        jobs=args.jobs,
        python_type_check=args.python_type_check,
        typescript=args.typescript,
    )
    try:
        return after_fixes.report_as_if_staged(root, changed, analyze, parallel=args.jobs != 1)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"code-standards: the fixed files were not checked: {exc}. The retry checks them.", file=sys.stderr)
        return None


def _print_after_fixes_report(report: AnalysisReport) -> None:
    if report.ok:
        return
    from sarj_standards.libs.diagnostics import to_text  # ruff: ignore[import-outside-top-level] -- only a check that fixed files reports what the fixes left.
    from sarj_standards.libs.diagnostics.unfinished import (  # ruff: ignore[import-outside-top-level] -- only a check that fixed files reports what the fixes left.
        has_findings_to_fix,
        unfinished_steps_text,
        unresolved_imports_text,
    )

    print(to_text(report, max_diagnostics=_TEXT_DIAGNOSTIC_LIMIT).rstrip("\n"))
    print(f"{unresolved_imports_text(report)}{unfinished_steps_text(report)}", end="")
    if has_findings_to_fix(report):
        print("code-standards: the fixes left the findings above. Solve them before you retry.")
    sys.stdout.flush()


def _can_check_beside_fixes(args: _Args, root: Path) -> bool:
    if not args.staged or args.jobs == 1 or args.output_format != "text" or args.selected_rules:
        return False
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- only staged checks can run beside safe fixes.
    from sarj_standards.libs.diagnostics import initial_import  # ruff: ignore[import-outside-top-level] -- only staged checks can run beside safe fixes.
    from sarj_standards.libs.linting.result_cache import (  # ruff: ignore[import-outside-top-level] -- only staged checks can run beside safe fixes.
        ResultCache,
    )

    adopted = manifest.load(root)
    return (
        adopted is not None
        and set(manifest.QUALITY_ANALYZERS).isdisjoint(adopted.enabled_capabilities)
        and not initial_import.locks_index()
        and ResultCache.from_environment() is None
    )


def _fix_beside_check(
    fix: Callable[..., autofix.FixResult], args: _Args, root: Path, scope: _CheckScope
) -> autofix.FixResult:
    from concurrent.futures import (  # ruff: ignore[import-outside-top-level] -- only staged checks can run beside safe fixes.
        ThreadPoolExecutor,
    )
    from contextvars import copy_context  # ruff: ignore[import-outside-top-level] -- only staged checks can run beside safe fixes.

    from sarj_standards.libs.linting.process import (  # ruff: ignore[import-outside-top-level] -- only staged checks can run beside safe fixes.
        OverlapCancellation,
        initialize_process_cancellation,
    )

    superseded = OverlapCancellation()

    def analyze() -> AnalysisReport:
        initialize_process_cancellation(superseded)
        return _canonical_report(
            root,
            args.files,
            trusted=args.trust_repository_code,
            staged=True,
            react_doctor_triggered=scope.react_doctor_triggered,
            jobs=args.jobs,
            python_type_check=args.python_type_check,
            typescript=args.typescript,
        )

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="staged-check") as worker:
        try:
            check = _CheckBesideFixes(lambda: worker.submit(copy_context().run, analyze), superseded)
            result = fix(check=check)
            if check.analysis and not result.rewrote and (result.status <= 1 or result.only_missing_tools):
                scope.report = _undisturbed_report(check.analysis, ran_oxlint=result.ran_oxlint)
        finally:
            superseded.set()
    return result


@dataclass(slots=True)
class _CheckBesideFixes:
    submit: Callable[[], Future[AnalysisReport]]
    superseded: OverlapCancellation
    analysis: Future[AnalysisReport] | None = None

    def start(self) -> None:
        self.analysis = self.submit()

    def release(self) -> None:
        self.superseded.fixes_applied.set()

    def cancel(self) -> None:
        self.superseded.set()


def _undisturbed_report(analysis: Future[AnalysisReport], *, ran_oxlint: bool) -> AnalysisReport | None:
    from sarj_standards.libs.diagnostics import Completion  # ruff: ignore[import-outside-top-level] -- only staged checks can run beside safe fixes.

    if analysis.exception() is not None:
        return None
    report = analysis.result()
    unfinished_oxlint = ran_oxlint and any(
        tool.name == "oxlint" and tool.completion is not Completion.COMPLETE for tool in report.tools
    )
    return None if unfinished_oxlint else report


def _check_selected_rules(args: _Args, root: Path, scope: _CheckScope) -> int:
    from sarj_standards.api import Standards, TrustMode  # ruff: ignore[import-outside-top-level] -- load sarj_standards.api only when this selected operation executes.
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- defer rules package off CLI startup
        RuleEngine,
    )

    if _validate_analysis_output(args, root):
        return 2
    paths = args.files if args.files or args.staged or scope.pull_request_scoped else None
    report = Standards(root).analyze(
        paths,
        jobs=args.jobs,
        rules=args.selected_rules,
        external=any(selector.engine is RuleEngine.OXLINT for selector in args.selected_rules),
        trust=TrustMode.TRUSTED if args.trust_repository_code else TrustMode.SAFE,
        staged=args.staged,
    )
    return _emit_analysis_report(args, root, report)


def _check_text_output(args: _Args, root: Path, scope: _CheckScope) -> int:
    if scope.report is not None:
        if pruned := _prune_fixable_suppressions(args, root, scope, scope.report, paths=args.files):
            return _report_after_fixes(args, root, scope, pruned)
        return _print_canonical_report(root, scope.report, staged=True, staged_names=scope.staged_names)
    if args.staged and not args.files:
        if scope.react_doctor_triggered:
            return _run_canonical_check(
                root,
                (),
                trusted=args.trust_repository_code,
                staged=True,
                react_doctor_triggered=True,
                jobs=args.jobs,
                python_type_check=args.python_type_check,
                typescript=args.typescript,
                staged_names=scope.staged_names,
            )
        return _run_canonical_check(
            root,
            (),
            trusted=args.trust_repository_code,
            staged=True,
            jobs=args.jobs,
            python_type_check=args.python_type_check,
            typescript=args.typescript,
            staged_names=scope.staged_names,
        )
    if scope.pull_request_scoped:
        adoption_report = _machine_adoption_gate(root)
        if adoption_report is not None:
            return _emit_analysis_report(args, root, adoption_report)
        if not args.files:
            if scope.react_doctor_triggered:
                return _run_canonical_check(
                    root,
                    (),
                    trusted=args.trust_repository_code,
                    react_doctor_triggered=True,
                    jobs=args.jobs,
                    python_type_check=args.python_type_check,
                    typescript=args.typescript,
                )
            return _run_canonical_check(
                root,
                (),
                trusted=args.trust_repository_code,
                jobs=args.jobs,
                python_type_check=args.python_type_check,
                typescript=args.typescript,
            )
    if not args.files:
        return cmd_verify(args)
    return _check_text_files(args, root, scope)


def _check_text_files(args: _Args, root: Path, scope: _CheckScope) -> int:
    if args.fix and args.typescript and args.trust_repository_code and not args.selected_rules:
        if scope.react_doctor_triggered:
            return _run_canonical_check(
                root,
                list(args.files),
                trusted=args.trust_repository_code,
                staged=args.staged,
                react_doctor_triggered=True,
                jobs=args.jobs,
                python_type_check=args.python_type_check,
                typescript=args.typescript,
                staged_names=scope.staged_names,
                fix_args=args,
                fix_scope=scope,
            )
        return _run_canonical_check(
            root,
            list(args.files),
            trusted=args.trust_repository_code,
            staged=args.staged,
            jobs=args.jobs,
            python_type_check=args.python_type_check,
            typescript=args.typescript,
            staged_names=scope.staged_names,
            fix_args=args,
            fix_scope=scope,
        )
    if scope.react_doctor_triggered:
        return _run_canonical_check(
            root,
            list(args.files),
            trusted=args.trust_repository_code,
            staged=args.staged,
            react_doctor_triggered=True,
            jobs=args.jobs,
            python_type_check=args.python_type_check,
            typescript=args.typescript,
            staged_names=scope.staged_names,
        )
    return _run_canonical_check(
        root,
        list(args.files),
        trusted=args.trust_repository_code,
        staged=args.staged,
        jobs=args.jobs,
        python_type_check=args.python_type_check,
        typescript=args.typescript,
        staged_names=scope.staged_names,
    )


@dataclass(slots=True)
class _CheckScope:
    repository_wide: bool
    git_environment: dict[str, str] | None = None
    pull_request_scoped: bool = False
    type_peers: tuple[str, ...] = ()
    react_doctor_triggered: bool = False
    missing_fix_tools: tuple[str, ...] = ()
    unproven_guards: bool = False
    report: AnalysisReport | None = None
    staged_names: frozenset[str] | None = None


def _select_check_scope(args: _Args, root: Path, scope: _CheckScope) -> int | None:
    from sarj_standards.libs.linting import external  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting only when this selected operation executes.

    if args.staged:
        return _select_staged_check(args, root, scope)
    if args.files:
        return _select_explicit_check(args, root)
    if (root / ".git").exists() and (base := external.change_scope_base()):
        return _select_pull_request_check(args, root, scope, base)
    if (root / ".git").exists() and external.is_non_default_github_push():
        args.files = []
        scope.pull_request_scoped = True
    return None


def _staged_input_error(args: _Args, root: Path, message: str) -> int:
    if args.output_format != "text":
        return _emit_analysis_report(args, root, _machine_input_error(root, message))
    print(f"error: {message}", file=sys.stderr)
    return 2


def _select_staged_check(args: _Args, root: Path, scope: _CheckScope) -> int | None:
    from sarj_standards.libs.linting.policy import (  # ruff: ignore[import-outside-top-level] -- defer policy off CLI startup
        Policy,
    )

    try:
        changes = _staged_changes(root, environment=scope.git_environment)
        staged_names = _change_names(changes)
        scope.staged_names = frozenset(_repository_relative_names(root, staged_names))
        scope.react_doctor_triggered = _react_doctor_triggered_by(
            staged_names, policy=Policy.from_manifest(root, _declared_manifest(args))
        )
        staged = _safe_staged_paths(root, _change_names(changes, include_deleted=False))
    except (OSError, subprocess.SubprocessError) as exc:
        if args.output_format != "text":
            return _emit_analysis_report(args, root, _machine_input_error(root, f"cannot read staged files: {exc}"))
        print(f"error: cannot read staged files: {exc}", file=sys.stderr)
        return 2
    if args.files:
        requested = frozenset(_repository_relative_names(root, args.files))
        selected_staged_names = [name for name in staged_names if name in requested]
        staged_set = frozenset(staged)
        args.files = _requested_staged_paths(root, args.files, staged=staged_set)
    else:
        selected_staged_names = staged_names
        args.files = staged
    try:
        drifted = _unstaged_versions(root, selected_staged_names, environment=scope.git_environment)
    except (OSError, subprocess.SubprocessError) as exc:
        if args.output_format != "text":
            return _emit_analysis_report(args, root, _machine_input_error(root, f"cannot read staged files: {exc}"))
        print(f"error: cannot read staged files: {exc}", file=sys.stderr)
        return 2
    if drifted:
        message = (
            "--staged found files with unstaged content or unverifiable Git index flags; "
            "stage the intended versions and clear assume-unchanged/skip-worktree flags: " + ", ".join(drifted)
        )
        if args.output_format != "text":
            return _emit_analysis_report(args, root, _machine_input_error(root, message))
        print(f"error: {message}", file=sys.stderr)
        return 2
    return None


def _requested_staged_paths(root: Path, files: Sequence[str], *, staged: frozenset[str]) -> list[str]:
    return [path for path in _safe_staged_paths(root, files) if path in staged]


def _select_explicit_check(args: _Args, root: Path) -> int | None:
    try:
        args.files = _selected_paths(root, args.files)
    except ValueError as exc:
        if args.output_format != "text":
            return _emit_analysis_report(args, root, _machine_input_error(root, str(exc)))
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return None


def _select_pull_request_check(args: _Args, root: Path, scope: _CheckScope, base: str) -> int | None:
    from sarj_standards.libs.linting import runner  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting only when this selected operation executes.
    from sarj_standards.libs.linting.policy import (  # ruff: ignore[import-outside-top-level] -- defer policy off CLI startup
        Policy,
    )

    try:
        changed_names = _changed_file_names(root, base)
        policy = Policy.from_manifest(root, _declared_manifest(args))
        scope.react_doctor_triggered = _react_doctor_triggered_by(changed_names, policy=policy)
        args.files = [
            path for path in _safe_staged_paths(root, changed_names) if runner.accepts_hook_path(Path(path), root=root)
        ]
        scope.type_peers = _pull_request_peers(policy, changed_names, args.files, base=base, typescript=args.typescript)
    except (OSError, subprocess.SubprocessError) as exc:
        if args.output_format != "text":
            return _emit_analysis_report(
                args,
                root,
                _machine_input_error(root, f"cannot read pull-request changes: {exc}"),
            )
        print(f"error: cannot read pull-request changes: {exc}", file=sys.stderr)
        return 2
    scope.pull_request_scoped = True
    return None


def _pull_request_peers(
    policy: Policy,
    changed_names: Sequence[str],
    selected_files: Sequence[str],
    *,
    base: str,
    typescript: bool,
) -> tuple[str, ...]:
    from sarj_standards.libs.linting import (  # ruff: ignore[import-outside-top-level] -- only PR checks need source routing.
        python_nominal_peers,
    )

    typescript_peers = _type_peers(policy, selected_files) if typescript else ()
    python_peers = python_nominal_peers.nominal_peers(
        policy,
        changed_names,
        selected_files,
        base=base,
        git_environment=_git_environment(),
    )
    return tuple(dict.fromkeys((*typescript_peers, *python_peers)))


_BRAND = re.compile(rb"""\.\s*brand\s*<\s*(['"])([^'"\r\n]+)\1\s*>\s*\(""")
_INTERFACE = re.compile(rb"^(export\s+)?interface\s+([A-Za-z_$][\w$]*)\s*\{([\w\s$?:;,.\[\]|]+)\}", re.MULTILINE)
_MIN_INTERFACE_MEMBERS: Final = 2
_MAX_SOURCE_BYTES: Final = 2 * 1024 * 1024
_TYPESCRIPT_SUFFIXES = (".ts", ".tsx", ".cts", ".mts")


def _type_peers(policy: Policy, files: Sequence[str]) -> tuple[str, ...]:
    from sarj_standards.libs.linting import runner  # ruff: ignore[import-outside-top-level] -- only PR checks need source routing.

    root = policy.root
    keys = {
        key
        for path in policy.filter_paths(files)
        if path.endswith(_TYPESCRIPT_SUFFIXES)
        for key in _type_keys(path, exported=True)
    }
    if not keys:
        return ()
    if (git := shutil.which("git")) is None:
        msg = "git is required for pull-request change scoping"
        raise OSError(msg)
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed Git search over committed TypeScript.
        [git, "grep", "-lzF", "-f", "-", "HEAD", "--", *(f"*{suffix}" for suffix in _TYPESCRIPT_SUFFIXES)],
        input=b"\n".join(sorted({key.interface_name or b"brand" for key in keys})),
        cwd=root,
        capture_output=True,
        env=_git_environment(),
        check=False,
    )
    if result.returncode == 1:
        return ()
    result.check_returncode()
    paths = (os.fsdecode(raw.removeprefix(b"HEAD:")) for raw in result.stdout.split(b"\0") if raw)
    changed = frozenset(files)
    return tuple(
        path
        for path in _safe_staged_paths(root, paths)
        if path not in changed
        and policy.allows_path(path)
        and runner.accepts_hook_path(Path(path), root=root)
        and not keys.isdisjoint(_type_keys(path, exported=False))
    )


@dataclass(frozen=True, slots=True)
class _TypeKey:
    interface_name: bytes | None
    shape: bytes


def _type_keys(path: str, *, exported: bool) -> set[_TypeKey]:
    source = read_prefix(Path(path), _MAX_SOURCE_BYTES)
    keys = {_TypeKey(None, match[2]) for match in _BRAND.finditer(source)}
    for match in _INTERFACE.finditer(source):
        if bool(match[1]) == exported:
            body = b"".join(match[3].split()).replace(b";", b",").rstrip(b",")
            if body.count(b":") >= _MIN_INTERFACE_MEMBERS:
                keys.add(_TypeKey(match[2], body))
    return keys


def _check_machine_output(args: _Args, root: Path, scope: _CheckScope) -> int:
    if _validate_analysis_output(args, root):
        return 2
    args.external = True
    args.trust = "trusted" if args.trust_repository_code else "safe"
    args.analysis_mode = "policy"
    if scope.repository_wide and not args.staged:
        adoption_report = _machine_adoption_gate(root)
        if adoption_report is not None:
            return _emit_analysis_report(args, root, adoption_report)
    if (scope.pull_request_scoped or args.staged) and not args.files:
        from sarj_standards.api import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.api only when this selected operation executes.
            AnalysisMode,
            Standards,
            TrustMode,
        )

        report = Standards(root).analyze(
            (),
            external=True,
            jobs=args.jobs,
            trust=TrustMode.TRUSTED if args.trust_repository_code else TrustMode.SAFE,
            mode=AnalysisMode.POLICY,
            staged=args.staged,
            react_doctor_triggered=scope.react_doctor_triggered,
            python_type_check=args.python_type_check,
            typescript=args.typescript,
        )
        return _emit_analysis_report(args, root, report)
    args.react_doctor_triggered = scope.react_doctor_triggered
    if not args.fix:
        return cmd_analyze(args)
    report = _analyze_report(args, root)
    if _prune_fixable_suppressions(
        args,
        root,
        scope,
        report,
        paths=args.files if args.staged else args.files or None,
    ):
        if args.staged:
            return _emit_fix_review_required(args, root)
        report = _analyze_report(args, root)
    return _emit_analysis_report(args, root, report)


def cmd_validate_slack_automations(args: _Args) -> int:
    root = _resolve_dest(args.dest)
    path = _catalog_path(root, args.slack_catalog)
    return _render_slack_catalog_findings(args, root, path)


_CONVENTIONAL_SLACK_CATALOG: Final = Path("catalog/slack-automations.v1.json")


def _check_conventional_slack_catalog(args: _Args, root: Path) -> int:
    path = root / _CONVENTIONAL_SLACK_CATALOG
    return _render_slack_catalog_findings(args, root, path) if path.exists() or path.is_symlink() else 0


def _catalog_path(root: Path, value: Path) -> Path:
    path = value if value.is_absolute() else root / value
    if not path.resolve().is_relative_to(root):
        _user_error(f"catalog path escapes repository root: {value}")
    if not path.is_file():
        _user_error(f"catalog path is not a file: {value}")
    return path


def _render_slack_catalog_findings(args: _Args, root: Path, path: Path) -> int:
    from sarj_standards.libs.catalogs import validate_catalog  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.catalogs only when this selected operation executes.

    findings = validate_catalog(path, root=root)
    if not findings:
        if args.cmd == "validate-slack-automations":
            print(f"Slack automation catalog ✓ ({path.relative_to(root).as_posix()})")
        return 0
    relative = path.relative_to(root)
    if args.output_format == "text":
        print("\n".join(finding.render(relative) for finding in findings))
        return 1
    from sarj_standards.libs.diagnostics import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.
        Completion,
        Diagnostic,
        Location,
        Severity,
        ToolReport,
    )
    from sarj_standards.libs.linting.analysis import report_from_tools  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.analysis only when this selected operation executes.

    diagnostics = tuple(
        Diagnostic(
            "slack-automations.invalid",
            f"{finding.location}: {finding.message}",
            Severity.ERROR,
            "sarj-standards-slack-automations",
            Location(relative.as_posix()),
            rule_id="slack-automations.invalid",
            help="run `code-standards validate-slack-automations catalog/slack-automations.v1.json`",
        )
        for finding in findings
    )
    report = report_from_tools(
        root,
        (ToolReport("sarj-standards-slack-automations", Completion.COMPLETE, diagnostics=diagnostics),),
    )
    return _emit_analysis_report(args, root, report)


def _run_canonical_check(
    root: Path,
    paths: Sequence[str] | None,
    *,
    raw: bool = False,
    trusted: bool = False,
    staged: bool = False,
    react_doctor_triggered: bool = False,
    jobs: int = 1,
    python_type_check: bool = True,
    typescript: bool = True,
    staged_names: frozenset[str] | None = None,
    fix_args: _Args | None = None,
    fix_scope: _CheckScope | None = None,
) -> int:
    report = _canonical_report(
        root,
        paths,
        raw=raw,
        trusted=trusted,
        staged=staged,
        react_doctor_triggered=react_doctor_triggered,
        jobs=jobs,
        python_type_check=python_type_check,
        typescript=typescript,
    )
    if (
        fix_args is not None
        and fix_scope is not None
        and (pruned := _prune_fixable_suppressions(fix_args, root, fix_scope, report, paths=paths))
    ):
        if staged:
            return _report_after_fixes(fix_args, root, fix_scope, pruned)
        report = _canonical_report(
            root,
            paths,
            raw=raw,
            trusted=trusted,
            staged=False,
            react_doctor_triggered=react_doctor_triggered,
            jobs=jobs,
            python_type_check=python_type_check,
            typescript=typescript,
        )
    return _print_canonical_report(root, report, staged=staged, staged_names=staged_names)


def _prune_fixable_suppressions(
    args: _Args,
    root: Path,
    scope: _CheckScope,
    report: AnalysisReport,
    *,
    paths: Sequence[str] | None,
) -> tuple[Path, ...]:
    if not (args.fix and args.typescript and args.trust_repository_code and not args.selected_rules):
        return ()
    selected_paths = paths
    if paths is not None and scope.type_peers:
        peers = frozenset(scope.type_peers)
        selected_paths = [path for path in paths if path not in peers]
        if not selected_paths:
            return ()
    can_edit = partial(_can_edit_staged_ledger, root, environment=scope.git_environment) if args.staged else None
    from sarj_standards.libs.linting import external  # ruff: ignore[import-outside-top-level] -- defer external linting until a fix check needs suppression pruning.

    return external.prune_stale_oxlint_suppressions(
        root,
        selected_paths,
        report,
        scoped=args.staged or scope.pull_request_scoped or selected_paths is not None,
        can_edit=can_edit,
    )


def _can_edit_staged_ledger(root: Path, relative: str, *, environment: Mapping[str, str] | None) -> bool:
    if not (root / ".git").exists():
        return False
    from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
        staged_environment,
    )

    selected_environment = staged_environment(root) if environment is None else environment
    if (git := shutil.which("git")) is None:
        return False
    try:
        tracked = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
            [git, "--literal-pathspecs", "ls-files", "-z", "--", relative],
            cwd=root,
            check=True,
            capture_output=True,
            env=selected_environment,
        )
        if tracked.stdout != os.fsencode(relative) + b"\0":
            return False
        return not _unstaged_versions(root, (relative,), environment=selected_environment)
    except OSError, subprocess.SubprocessError:
        return False


def _canonical_report(
    root: Path,
    paths: Sequence[str] | None,
    *,
    raw: bool = False,
    trusted: bool,
    staged: bool,
    react_doctor_triggered: bool,
    jobs: int,
    python_type_check: bool,
    typescript: bool,
) -> AnalysisReport:
    from sarj_standards.api import AnalysisMode, Standards, TrustMode  # ruff: ignore[import-outside-top-level] -- load sarj_standards.api only when this selected operation executes.

    return Standards(root).analyze(
        paths,
        external=True,
        jobs=jobs,
        trust=TrustMode.TRUSTED if trusted else TrustMode.SAFE,
        mode=AnalysisMode.RAW if raw else AnalysisMode.POLICY,
        staged=staged,
        react_doctor_triggered=react_doctor_triggered,
        python_type_check=python_type_check,
        typescript=typescript,
    )


def _print_canonical_report(
    root: Path, report: AnalysisReport, *, staged: bool, staged_names: frozenset[str] | None
) -> int:
    from sarj_standards.libs.diagnostics import to_text  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.
    from sarj_standards.libs.diagnostics.staged import (  # ruff: ignore[import-outside-top-level] -- keep CLI startup cheap
        passing_staged_text,
    )
    from sarj_standards.libs.diagnostics.unfinished import (  # ruff: ignore[import-outside-top-level] -- keep CLI startup cheap
        has_findings_to_fix,
        unfinished_steps_text,
        unresolved_imports_text,
    )

    rendered = (
        passing_staged_text(
            report,
            staged_names=frozenset(_repository_relative_names(root, staged_file_names(root)))
            if staged_names is None
            else staged_names,
            max_diagnostics=_TEXT_DIAGNOSTIC_LIMIT,
        )
        if staged and report.ok
        else to_text(report, max_diagnostics=_TEXT_DIAGNOSTIC_LIMIT)
    )
    if rendered:
        print(rendered, end="" if rendered.endswith("\n") else "\n")
    exit_code = report.exit_code
    if staged and exit_code != 0 and has_findings_to_fix(report):
        print(
            "Agent: address the findings above. Run `code-standards fix --staged` for safe mechanical fixes, "
            "review the changes, stage the intended edits, and retry the commit."
        )
    print(f"{unresolved_imports_text(report)}{unfinished_steps_text(report)}", end="")
    return exit_code


def cmd_analyze_sources(args: _Args) -> int:
    if not args.staged:
        return cmd_analyze(args)
    from sarj_standards.libs.linting import runner  # ruff: ignore[import-outside-top-level] -- source routing is needed only for staged files.
    from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
        staged_environment,
    )

    root = _resolve_dest(args.dest)
    if _validate_analysis_output(args, root):
        return 2
    if args.external or args.prepared_only or args.prepared_devops or args.prepared_targets:
        return _staged_input_error(
            args, root, "--staged runs the built-in rules only; use `check --staged` for the rest"
        )
    try:
        scope = _CheckScope(repository_wide=False, git_environment=staged_environment(root))
    except (OSError, ValueError) as exc:
        return _staged_input_error(args, root, str(exc))
    if (selection_status := _select_staged_check(args, root, scope)) is not None:
        return selection_status
    args.files = [path for path in args.files if runner.accepts_hook_path(Path(path), root=root)]
    return cmd_analyze(args)


def cmd_analyze(args: _Args) -> int:
    root = _resolve_dest(args.dest)
    if _validate_analysis_output(args, root):
        return 2
    return _emit_analysis_report(args, root, _analyze_report(args, root))


def _analyze_report(args: _Args, root: Path) -> AnalysisReport:
    from sarj_standards.api import (  # ruff: ignore[import-outside-top-level] -- keep CLI startup cheap
        AnalysisMode,
        Standards,
    )

    return Standards(root).analyze(
        args.files if args.staged else args.files or None,
        jobs=args.jobs,
        external=args.external,
        trust=args.trust,
        mode=AnalysisMode(args.analysis_mode),
        staged=args.staged,
        react_doctor_triggered=args.react_doctor_triggered,
        prepared_devops=args.prepared_devops,
        prepared_targets=args.prepared_targets,
        prepared_only=args.prepared_only,
        python_type_check=args.python_type_check,
        typescript=args.typescript,
        repository_wide=args.staged
        or args.external
        or not args.files
        or not all(_is_existing_file(root, path) for path in args.files)
        or any(
            ".repo-standards" in Path(path).parts or Path(path).name == ".sarj-standards.toml" for path in args.files
        ),
    )


def _is_existing_file(root: Path, path: str) -> bool:
    try:
        return (root / path).is_file()
    except OSError, ValueError:
        return False


def cmd_rule_evaluate(args: _Args) -> int:
    from sarj_standards.api import AnalysisMode, Standards, TrustMode  # ruff: ignore[import-outside-top-level] -- load sarj_standards.api only when this selected operation executes.
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- defer rules package off CLI startup
        RuleEngine,
    )

    root = _resolve_dest(args.dest)
    if args.private_overlay is not None and args.corpus_manifest is None:
        print("error: --private-overlay requires --corpus-manifest", file=sys.stderr)
        return 2
    if args.corpus_manifest is not None:
        return _cmd_rule_evaluate_manifest(args, root)
    if _validate_analysis_output(args, root):
        return 2
    report = Standards(root).analyze(
        args.files or None,
        jobs=args.jobs,
        external=any(selector.engine is RuleEngine.OXLINT for selector in args.selected_rules),
        trust=TrustMode.TRUSTED if args.trust_repository_code else TrustMode.SAFE,
        mode=(AnalysisMode.CORPUS if args.evaluation_scope is _EvaluationScope.CORPUS else AnalysisMode.POLICY),
        rules=args.selected_rules,
    )
    status = _emit_analysis_report(args, root, report)
    if args.output_format == "text" and not report.issues:
        print(_rule_evaluation_summary(report, args.selected_rules))
    return status


def _cmd_rule_evaluate_manifest(args: _Args, root: Path) -> int:
    from sarj_standards.libs.corpus import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.corpus only when this selected operation executes.
        CorpusVisibility,
        load_manifest,
        load_private_overlay,
        merge_manifests,
    )
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.rules only when this selected operation executes.
        CorpusLintError,
        run_isolated_corpora,
    )

    if args.files:
        print("error: positional files cannot be combined with --corpus-manifest", file=sys.stderr)
        return 2
    if args.evaluation_scope is not _EvaluationScope.CORPUS:
        print("error: --corpus-manifest requires --scope corpus", file=sys.stderr)
        return 2
    if _validate_analysis_output(args, root):
        return 2
    public_argument = args.corpus_manifest
    if public_argument is None:  # pragma: no cover - caller routes only manifest requests.
        msg = "corpus manifest routing lost its manifest"
        raise TypeError(msg)
    public_path = public_argument if public_argument.is_absolute() else root / public_argument
    private_path = args.private_overlay
    if private_path is not None and not private_path.is_absolute():
        private_path = root / private_path
    try:
        public = load_manifest(public_path)
        private = None if private_path is None else load_private_overlay(private_path)
        corpus_manifest = merge_manifests(public, private)
    except (OSError, PermissionError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    command = _corpus_evaluation_command(args)

    diagnostics: list[dict[str, JsonValue]] = []
    batches: list[dict[str, object]] = []

    def observe(source: object, batch: object, stdout: bytes, _stderr: bytes) -> None:
        from pydantic import ValidationError  # ruff: ignore[import-outside-top-level] -- defer pydantic off CLI startup.

        from sarj_standards.libs.corpus import CorpusSource  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.corpus only when this selected operation executes.
        from sarj_standards.libs.rules import CorpusBatchResult  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.rules only when this selected operation executes.

        if not isinstance(source, CorpusSource) or not isinstance(batch, CorpusBatchResult):
            msg = "corpus runner returned an invalid result"
            raise TypeError(msg)
        try:
            raw_diagnostics = _parse_corpus_lint_report(stdout)
        except ValidationError as exc:
            msg = f"corpus {source.report_name} batch {batch.ordinal} returned invalid JSON"
            raise CorpusLintError(msg) from exc
        for raw in raw_diagnostics:
            if not raw:
                msg = f"corpus {source.report_name} batch {batch.ordinal} returned an invalid diagnostic"
                raise CorpusLintError(msg)
            diagnostic = _corpus_diagnostic(
                raw, source.report_name, private=source.visibility is CorpusVisibility.PRIVATE
            )
            diagnostics.append(diagnostic)
        batches.append(
            {
                "corpus": source.report_name,
                "ordinal": batch.ordinal,
                "files": batch.files,
                "findings": len(raw_diagnostics),
            }
        )

    try:
        report = run_isolated_corpora(tuple(corpus_manifest.sources.values()), tuple(command), observer=observe)
    except (CorpusLintError, OSError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    result = {
        "schemaVersion": 1,
        "scope": "corpus",
        "rules": [str(selector) for selector in sorted(set(args.selected_rules))],
        "files": report.files,
        "batches": batches,
        "diagnostics": diagnostics,
        "exitCode": 1 if diagnostics else 0,
    }
    payload = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output_format == "text":
        lines = [
            f"{item.get('corpus')}: {item.get('findings')} finding(s) across {item.get('files')} file(s)"
            for item in batches
        ]
        lines.append(f"calibration summary: {len(diagnostics)} finding(s) across {report.files} file(s)")
        payload = "\n".join(lines) + "\n"
    if args.output is None or str(args.output) == "-":
        print(payload, end="")
    else:
        _write_report(root, args.output, payload, output_format=args.output_format)
    return 1 if diagnostics else 0


def _parse_corpus_lint_report(stdout: bytes) -> list[dict[str, JsonValue]]:
    from pydantic import (  # ruff: ignore[import-outside-top-level] -- defer pydantic off CLI startup.
        BaseModel,
        JsonValue as RuntimeJsonValue,
    )

    class _CorpusLintReport(BaseModel):
        diagnostics: list[dict[str, RuntimeJsonValue]]

    return _CorpusLintReport.model_validate_json(stdout).diagnostics


def _corpus_evaluation_command(args: _Args) -> list[str]:
    command = [
        sys.executable,
        "-I",
        "-m",
        "sarj_standards",
        "--root",
        ".",
        "maintain",
        "rules",
        "evaluate",
    ]
    for selector in args.selected_rules:
        command.extend(("--rule", str(selector)))
    command.extend(("--scope", "corpus", "--format", "json"))
    if args.trust_repository_code:
        command.append("--trust-repository-code")

    return command


def _corpus_diagnostic(
    diagnostic: dict[str, JsonValue],
    corpus: str,
    *,
    private: bool,
) -> dict[str, JsonValue]:
    def rewrite(value: JsonValue) -> JsonValue:
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        if not isinstance(value, dict):
            return value
        rewritten: dict[str, JsonValue] = {}
        for key, item in value.items():
            if key == "path" and isinstance(item, str):
                rewritten[key] = "<private-corpus-file>" if private else f"{corpus}/{item}"
            else:
                rewritten[key] = rewrite(item)
        return rewritten

    rendered = rewrite(diagnostic)
    if not isinstance(rendered, dict):  # pragma: no cover - input is a dictionary.
        msg = "corpus diagnostic rendering failed"
        raise TypeError(msg)
    return rendered


def cmd_observe(args: _Args) -> int:
    from sarj_standards.api import AnalysisMode, Standards, TrustMode  # ruff: ignore[import-outside-top-level] -- load sarj_standards.api only when this selected operation executes.
    from sarj_standards.libs.diagnostics import AnalysisReport  # ruff: ignore[import-outside-top-level] -- load diagnostics for this selected operation.
    from sarj_standards.libs.linting.external import UpstreamRules  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.external only when this selected operation executes.
    from sarj_standards.libs.linting.test_value import UPSTREAM_RULES  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.test_value only when this selected operation executes.

    root = _resolve_dest(args.dest)
    if _validate_analysis_output(args, root):
        return 2
    try:
        if _coverage_output_overlaps_input(args, root):
            print("error: --output must differ from the pytest coverage input", file=sys.stderr)
            return 2
    except OSError as exc:
        print(f"error: could not verify the report output and coverage inputs: {exc}", file=sys.stderr)
        return 2
    requested = args.pytest_coverage
    coverage_input = None
    if requested is not None:
        if not args.test_value or requested.artifact is None or requested.source is None or requested.root is None:
            msg = "--pytest-coverage, --coverage-source, and --pytest-root must be supplied together with --test-value"
            print(f"error: {msg}", file=sys.stderr)
            return _emit_analysis_report(args, root, _machine_input_error(root, msg))
        from sarj_standards.libs.linting.pytest_coverage import CoverageInput  # ruff: ignore[import-outside-top-level] -- load the artifact reader only when requested.

        coverage_input = CoverageInput(requested.artifact, requested.source, requested.root, requested.text_snapshot)
    if args.observation_base is not None and args.files:
        msg = "observe --base cannot be combined with explicit paths"
        print(f"error: {msg}", file=sys.stderr)
        return _emit_analysis_report(args, root, _machine_input_error(root, msg))
    try:
        selected_rules = _observation_rules(args)
        paths = _observation_paths(args, root)
        coverage = _observation_coverage(root, coverage_input, paths.scopes) if coverage_input is not None else None
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _emit_analysis_report(args, root, _machine_input_error(root, str(exc)))
    if paths.static_files == ():
        return _emit_analysis_report(
            args, root, AnalysisReport.from_tools(root, (coverage,) if coverage is not None else ())
        )
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- defer rules package off CLI startup
        RuleEngine,
    )

    report = Standards(root).analyze(
        paths.static_files,
        jobs=args.jobs,
        external=args.test_value or any(selector.engine is RuleEngine.OXLINT for selector in selected_rules),
        trust=TrustMode.TRUSTED if args.trust_repository_code else TrustMode.SAFE,
        mode=AnalysisMode.OBSERVE,
        rules=selected_rules,
        upstream_rules=UpstreamRules(UPSTREAM_RULES, warning_only=True) if args.test_value else UpstreamRules(),
    )
    if coverage is not None:
        report = AnalysisReport.from_tools(root, (*report.tools, coverage), coverage=report.coverage)
    return _emit_analysis_report(args, root, report)


def _observation_rules(args: _Args) -> list[RuleSelector]:
    from sarj_standards.libs.linting.policy import warning_selectors  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.policy only when this selected operation executes.
    from sarj_standards.libs.linting.test_value import SELECTORS  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.test_value only when this selected operation executes.

    warning_rules = warning_selectors()
    test_value_rules: frozenset[RuleSelector] = SELECTORS if args.test_value else frozenset()
    selected_rules = sorted(set(args.selected_rules) | test_value_rules, key=str)
    if not selected_rules:
        msg = "observe requires --rule or --test-value"
        raise ValueError(msg)
    invalid = sorted(set(selected_rules) - (warning_rules | test_value_rules))
    if invalid:
        rendered = ", ".join(map(str, invalid))
        msg = (
            f"observe accepts warning-stage rules only: {rendered}; "
            f"next: code-standards maintain rules stage-warning {invalid[0]}"
        )
        raise ValueError(msg)
    return selected_rules


@dataclass(frozen=True, slots=True)
class _ObservationPaths:
    static_files: tuple[str, ...] | None
    scopes: tuple[str, ...]


def _observation_paths(args: _Args, root: Path) -> _ObservationPaths:
    from sarj_standards.libs.linting.test_value import select_test_paths  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.test_value only when this selected operation executes.

    files = args.files or None
    if args.observation_base is not None:
        files = _changed_file_paths(root, args.observation_base)
    if not args.test_value:
        return _ObservationPaths(None if files is None else tuple(files), ())
    scopes = _selected_paths(root, ["."] if files is None else files)
    return _ObservationPaths(tuple(select_test_paths(root, scopes)), tuple(scopes))


def _coverage_output_overlaps_input(args: _Args, root: Path) -> bool:
    requested = args.pytest_coverage
    if requested is None or args.output is None or args.output == Path("-"):
        return False
    output = (root / args.output).resolve()
    source = root / requested.source if requested.source is not None else None
    return any(
        path is not None and _same_coverage_path(path, output)
        for path in (requested.artifact, source, requested.text_snapshot)
    )


def _same_coverage_path(path: Path, output: Path) -> bool:
    if path.resolve() == output:
        return True
    try:
        return path.samefile(output)
    except FileNotFoundError:
        return False


def _observation_coverage(root: Path, request: CoverageInput, scopes: Sequence[str]) -> ToolReport:
    from sarj_standards.libs.linting.pytest_coverage import observe_coverage  # ruff: ignore[import-outside-top-level] -- load the artifact reader only when requested.

    (source,) = _selected_paths(root, [str(request.source)])
    (test_root,) = _selected_paths(root, [str(request.pytest_root)])
    return observe_coverage(root, replace(request, source=Path(source), pytest_root=Path(test_root)), scopes)


def _rule_evaluation_summary(report: object, selectors: Sequence[RuleSelector]) -> str:
    from sarj_standards.libs.diagnostics import AnalysisReport  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- defer rules package off CLI startup
        oxlint_ids,
    )

    if not isinstance(report, AnalysisReport):
        msg = "rule evaluation report has an invalid internal type"
        raise TypeError(msg)
    counts: dict[str, dict[str, int]] = {}
    for selector in selectors:
        counts.setdefault(selector.engine.value, {})[selector.native_rule_id] = 0
    for source, engine in (*_RULE_SOURCE_ALIASES.items(), (oxlint_ids.LEGACY_SOURCE, oxlint_ids.SOURCE)):
        if engine in counts:
            counts[source] = counts[engine]
    for item in report.iter_diagnostics():
        source_counts = counts.get(item.source)
        if source_counts is None:
            continue
        rule_id = item.rule_name
        if rule_id in source_counts:
            source_counts[rule_id] += 1
    lines = ["calibration summary:"]
    ordered_selectors = sorted(set(selectors))
    for selector in ordered_selectors:
        count = counts[selector.engine.value][selector.native_rule_id]
        noun = "finding" if count == 1 else "findings"
        lines.append(f"  {selector}: {count} {noun}")
    if ordered_selectors:
        lines.extend(
            (
                "next: review these findings for false positives; stage an approved rule with:",
                f"  code-standards maintain rules stage-warning {ordered_selectors[0]}",
            )
        )
    return "\n".join(lines)


def _emit_analysis_report(args: _Args, root: Path, report: object) -> int:
    from sarj_standards.libs.diagnostics import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.
        AnalysisReport,
        to_github,
        to_json,
        to_sarif,
        to_text,
    )

    if not isinstance(report, AnalysisReport):
        msg = "analysis report has an invalid internal type"
        raise TypeError(msg)
    if args.output is not None and str(args.output) != "-" and args.output_format not in {"json", "sarif"}:
        print("error: --output is supported only with --format json or sarif", file=sys.stderr)
        return 2
    if args.output is not None and str(args.output) != "-":
        try:
            _prepare_report_parent(root, args.output)
            _report_destination(root, args.output, output_format=args.output_format)
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    match args.output_format:
        case "text":
            payload = to_text(report, max_diagnostics=_TEXT_DIAGNOSTIC_LIMIT)
        case "github":
            payload = to_github(report, max_annotations_per_level=args.max_annotations_per_level)
        case "json":
            payload = to_json(report)
        case "sarif":
            payload = to_sarif(report)
        case _:
            raise KeyError(args.output_format)
    if args.output is None or str(args.output) == "-":
        print(payload, end="")
        if args.output_format == "text":
            _suggest_baseline_show(root, report)
    else:
        _write_report(root, args.output, payload, output_format=args.output_format)
    return report.exit_code


def _suggest_baseline_show(root: Path, report: AnalysisReport) -> None:
    if any(tool.baselined_count for tool in report.tools if tool.name != "repo-standards"):
        command = "code-standards" if root == Path.cwd() else f"code-standards --root {shlex.quote(str(root))}"
        print(f"Agent: to see the accepted findings, run `{command} baseline show [PATH...]`.")


def _validate_analysis_output(args: _Args, root: Path) -> bool:
    if args.output is None or str(args.output) == "-":
        return False
    if args.output_format not in {"json", "sarif"}:
        print("error: --output is supported only with --format json or sarif", file=sys.stderr)
        return True
    try:
        _prepare_report_parent(root, args.output)
        _report_destination(root, args.output, output_format=args.output_format)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return True
    return False


def _machine_adoption_gate(root: Path) -> AnalysisReport | None:
    from sarj_standards.libs.adoption import doctor, manifest, service  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.
    from sarj_standards.libs.diagnostics import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.
        Completion,
        Diagnostic,
        ExecutionIssue,
        Location,
        Severity,
        ToolReport,
    )
    from sarj_standards.libs.linting.analysis import report_from_tools  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.analysis only when this selected operation executes.

    diagnosed = doctor.diagnose(root)
    absent = next((finding for finding in diagnosed if finding.id == "doctor.manifest.absent"), None)
    if absent is not None:
        diagnostic = Diagnostic(
            absent.id,
            absent.detail,
            Severity.ERROR,
            "sarj-standards-doctor",
            Location(manifest.MANIFEST_NAME),
            rule_id=absent.id,
            help=absent.remediation or "run `code-standards setup`",
        )
        return report_from_tools(
            root,
            (ToolReport("sarj-standards-adoption", Completion.COMPLETE, diagnostics=(diagnostic,)),),
        )
    drifted = [finding for finding in diagnosed if finding.level is doctor.Level.DRIFT]
    invalid_ids = _INVALID_DOCTOR_IDS
    issues = tuple(
        ExecutionIssue("sarj-standards-doctor", finding.id, f"{finding.where}: {finding.detail}", exit_code=2)
        for finding in drifted
        if finding.id in invalid_ids
    )
    diagnostics = tuple(
        Diagnostic(
            finding.id,
            finding.detail,
            Severity.ERROR,
            "sarj-standards-doctor",
            Location(_doctor_location(root, finding.where)),
            rule_id=finding.id,
            help=finding.remediation,
        )
        for finding in drifted
        if finding.id not in invalid_ids
    )
    try:
        sync = service.apply_sync(service.plan_sync(root), check=True)
    except (OSError, TypeError, ValueError) as exc:
        issues = (*issues, ExecutionIssue("sarj-standards-config", "config-sync-invalid", str(exc), exit_code=2))
    else:
        findings = _merge_sync_findings(root, sync, diagnostics, issues)
        diagnostics = findings.diagnostics
        issues = findings.issues
    if not diagnostics and not issues:
        return None
    completion = Completion.FAILED if issues else Completion.COMPLETE
    tool = ToolReport("sarj-standards-adoption", completion, diagnostics=diagnostics, issues=issues)
    return report_from_tools(root, (tool,))


@dataclass(frozen=True, slots=True)
class _SyncFindings:
    diagnostics: tuple[Diagnostic, ...]
    issues: tuple[ExecutionIssue, ...]


def _merge_sync_findings(
    root: Path,
    sync: service.SyncResult,
    diagnostics: tuple[Diagnostic, ...],
    issues: tuple[ExecutionIssue, ...],
) -> _SyncFindings:
    from sarj_standards.libs.adoption import service  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.
    from sarj_standards.libs.diagnostics import Diagnostic, ExecutionIssue, Location, Severity  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.

    doctor_paths = {diagnostic.location.path for diagnostic in diagnostics}
    sync_diagnostics_list: list[Diagnostic] = []
    for record in sync.records:
        relative = record.target.destination.relative_to(root).as_posix()
        if record.outcome is not service.SyncOutcome.DRIFT or relative in doctor_paths:
            continue
        sync_diagnostics_list.append(
            Diagnostic(
                "standards.config.sync",
                "generated configuration differs from the installed Standards version",
                Severity.ERROR,
                "sarj-standards-config",
                Location(relative),
                rule_id="standards.config.sync",
                help="run `code-standards update --offline`",
            )
        )
    sync_diagnostics = tuple(sync_diagnostics_list)
    diagnostics = (*diagnostics, *sync_diagnostics)
    if any(record.outcome is service.SyncOutcome.INVALID for record in sync.records):
        issues = (
            *issues,
            ExecutionIssue(
                "sarj-standards-config",
                "config-sync-invalid",
                "a generated configuration destination is not a regular file",
                exit_code=2,
            ),
        )
    return _SyncFindings(diagnostics=diagnostics, issues=issues)


def _machine_input_error(root: Path, message: str) -> AnalysisReport:
    from sarj_standards.libs.diagnostics import (  # ruff: ignore[import-outside-top-level] -- machine formats stay lazy
        Completion,
        ExecutionIssue,
        ToolReport,
    )
    from sarj_standards.libs.linting.analysis import (  # ruff: ignore[import-outside-top-level] -- machine formats stay lazy
        report_from_tools,
    )

    issue = ExecutionIssue("sarj-standards", "invalid-input", message, exit_code=2)
    return report_from_tools(root, (ToolReport("sarj-standards-input", Completion.FAILED, issues=(issue,)),))


def _doctor_location(root: Path, where: str) -> str:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup

    rendered = where.split(":", 1)[0]
    candidate = Path(rendered)
    if not candidate.is_absolute() and ".." not in candidate.parts and (root / candidate).exists():
        return candidate.as_posix()
    return manifest.MANIFEST_NAME


def _report_destination(root: Path, output: Path, *, output_format: str) -> Path:
    candidate = output if output.is_absolute() else root / output
    lexical = Path(os.path.abspath(candidate))  # ruff: ignore[os-path-abspath] -- preserve symlink components for rejection
    try:
        relative = lexical.relative_to(root)
    except ValueError as exc:
        msg = f"report output must stay inside repository root: {output}"
        raise OSError(msg) from exc
    current = root
    for part in relative.parent.parts:
        current /= part
        if is_link_like(current):
            msg = f"report output parent must not traverse a symlink: {current}"
            raise OSError(msg)
    destination = lexical.resolve(strict=False)
    try:
        destination.relative_to(root)
    except ValueError as exc:
        msg = f"report output must stay inside repository root: {output}"
        raise OSError(msg) from exc
    expected_suffix = destination.name.endswith(".sarif") or destination.name.endswith(".sarif.json")
    extension_matches = {
        "json": destination.suffix == ".json",
        "sarif": expected_suffix,
    }[output_format]
    if not extension_matches:
        msg = f"report output extension does not match {output_format}: {output}"
        raise OSError(msg)
    parent = destination.parent
    if not parent.is_dir():
        msg = f"report output parent does not exist: {parent}"
        raise OSError(msg)
    if destination.is_dir() or is_link_like(destination):
        msg = f"report output must be a regular file: {destination}"
        raise OSError(msg)
    return destination


def _prepare_report_parent(root: Path, output: Path) -> None:
    candidate = output if output.is_absolute() else root / output
    lexical = Path(os.path.abspath(candidate))  # ruff: ignore[os-path-abspath] -- inspect lexical parent components.
    try:
        relative = lexical.relative_to(root)
    except ValueError as exc:
        msg = f"report output must stay inside repository root: {output}"
        raise OSError(msg) from exc
    current = root
    for part in relative.parent.parts:
        current /= part
        if is_link_like(current):
            msg = f"report output parent must not traverse a symlink: {current}"
            raise OSError(msg)
        if current.exists() and not current.is_dir():
            msg = f"report output parent must be a directory: {current}"
            raise OSError(msg)
        current.mkdir(exist_ok=True)


def _write_report(root: Path, output: Path, payload: str, *, output_format: str) -> None:
    destination = _report_destination(root, output, output_format=output_format)
    parent = destination.parent
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", suffix=".tmp", dir=parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _check_staged_adoption_health(
    root: Path,
    staged_paths: Iterable[str] = (),
    *,
    args: _Args,
) -> int:
    from sarj_standards.libs.adoption import doctor  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    selected = tuple(Path(path) for path in staged_paths)
    drifted = [
        finding for finding in doctor.diagnose_adoption_health(root, selected) if finding.level is doctor.Level.DRIFT
    ]
    invalid = any(finding.id in {"doctor.manifest.invalid", "doctor.package-json.invalid"} for finding in drifted)
    status = 2 if invalid else 1 if drifted else 0
    if args.output_format != "text" and status:
        return _emit_staged_adoption_health(args, root, drifted)
    for finding in drifted:
        print(f"drift: {finding.id} {finding.where} -- {finding.detail}")
    remediations = list(dict.fromkeys(finding.remediation for finding in drifted if finding.remediation))
    for remediation in remediations:
        print(f"fix: {remediation}")
    if invalid:
        return 2
    return 1 if drifted else 0


def _emit_staged_adoption_health(args: _Args, root: Path, drifted: Sequence[doctor.Finding]) -> int:
    from sarj_standards.libs.diagnostics import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.
        Completion,
        Diagnostic,
        ExecutionIssue,
        Location,
        Severity,
        ToolReport,
    )
    from sarj_standards.libs.linting.analysis import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.analysis only when this selected operation executes.
        report_from_tools,
    )

    issues = tuple(
        ExecutionIssue("sarj-standards-doctor", finding.id, finding.detail, exit_code=2)
        for finding in drifted
        if finding.id in _INVALID_DOCTOR_IDS
    )
    diagnostics = tuple(
        Diagnostic(
            finding.id,
            finding.detail,
            Severity.ERROR,
            "sarj-standards-doctor",
            Location(_doctor_location(root, finding.where)),
            rule_id=finding.id,
            help=finding.remediation,
        )
        for finding in drifted
        if finding.id not in _INVALID_DOCTOR_IDS
    )
    completion = Completion.FAILED if issues else Completion.COMPLETE
    report = report_from_tools(
        root,
        (ToolReport("sarj-standards-adoption", completion, diagnostics=diagnostics, issues=issues),),
    )
    return _emit_analysis_report(args, root, report)


class _StagedChange(NamedTuple):
    status: str
    name: str


def staged_file_names(
    root: Path, *, include_deleted: bool = True, environment: Mapping[str, str] | None = None
) -> list[str]:
    return _change_names(_staged_changes(root, environment=environment), include_deleted=include_deleted)


def _change_names(changes: Iterable[_StagedChange], *, include_deleted: bool = True) -> list[str]:
    return list(dict.fromkeys(change.name for change in changes if include_deleted or change.status in _KEPT_STATUSES))


def _staged_changes(root: Path, *, environment: Mapping[str, str] | None = None) -> list[_StagedChange]:
    from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
        staged_environment,
    )

    git = shutil.which("git")
    if git is None:
        msg = "git is required for --staged"
        raise OSError(msg)
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
        [git, "diff", "--cached", "--name-status", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
        env=staged_environment(root) if environment is None else environment,
    )
    fields = iter(completed.stdout.decode("utf-8", errors="surrogateescape").split("\0"))
    changes: list[_StagedChange] = []
    while status := next(fields):
        path = next(fields)
        changes.append(_StagedChange(status[0], next(fields) if status[0] in _TWO_PATH_STATUSES else path))
    if not changes:
        return changes
    selected_environment = staged_environment(root) if environment is None else environment
    merge_head_path = (
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
            [git, "rev-parse", "--path-format=absolute", "--git-path", "MERGE_HEAD"],
            cwd=root,
            check=True,
            capture_output=True,
            env=selected_environment,
        )
        .stdout.decode("utf-8", errors="surrogateescape")
        .strip()
    )
    try:
        merge_heads = Path(merge_head_path).read_text(encoding="ascii").splitlines()
    except FileNotFoundError:
        return changes
    if len(merge_heads) != 1 or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", merge_heads[0]) is None:
        return changes

    merge_head = merge_heads[0]
    unmerged = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
        [git, "ls-files", "--unmerged", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
        env=selected_environment,
    )
    if unmerged.stdout:
        return changes
    base = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
        [git, "merge-base", "--all", "HEAD", merge_head],
        cwd=root,
        check=False,
        capture_output=True,
        env=selected_environment,
    )
    bases = base.stdout.decode("ascii").splitlines()
    if base.returncode != 0 or len(bases) != 1:
        return changes

    def changed_names(*arguments: str) -> set[str]:
        result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
            [git, "diff", "--no-renames", "--name-only", "-z", *arguments],
            cwd=root,
            check=True,
            capture_output=True,
            env=selected_environment,
        )
        return {part.decode("utf-8", errors="surrogateescape") for part in result.stdout.split(b"\0") if part}

    own_changes = changed_names(bases[0], "HEAD")
    differs_from_incoming = changed_names("--cached", merge_head)
    return [change for change in changes if change.name in own_changes or change.name in differs_from_incoming]


def _changed_file_paths(root: Path, base: str) -> list[str]:
    return _safe_staged_paths(root, _changed_file_names(root, base))


def _changed_file_names(root: Path, base: str) -> list[str]:
    git = shutil.which("git")
    if git is None:
        msg = "git is required for pull-request change scoping"
        raise OSError(msg)
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
        [git, "diff", "--name-only", "--diff-filter=ACDMRT", "-z", f"{base}...HEAD", "--"],
        cwd=root,
        check=True,
        capture_output=True,
        env=_git_environment(),
    )
    return [part.decode("utf-8", errors="surrogateescape") for part in completed.stdout.split(b"\0") if part]


def _react_doctor_triggered_by(paths: Iterable[str], *, policy: Policy) -> bool:
    from sarj_standards.libs.adoption.configs import (  # ruff: ignore[import-outside-top-level] -- defer adoption configs off CLI startup
        TYPESCRIPT_SOURCE_SUFFIXES,
    )
    from sarj_standards.libs.linting import external  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting only when this selected operation executes.

    return any(
        external.is_react_doctor_metadata(Path(value))
        or (
            Path(value).suffix.lower() in TYPESCRIPT_SOURCE_SUFFIXES
            and (source := _safe_scope_path(policy.root, value)) is not None
            and policy.allows_path(source)
        )
        for value in paths
    )


def _safe_staged_paths(root: Path, paths: Iterable[str]) -> list[str]:
    return list(
        dict.fromkeys(
            str(path) for raw in paths if (path := _safe_scope_path(root, raw)) is not None and path.is_file()
        )
    )


def _safe_scope_path(root: Path, raw: str) -> Path | None:
    repository = root.resolve()
    if not raw:
        return None
    supplied = Path(raw)
    lexical = Path(
        os.path.abspath(  # ruff: ignore[os-path-abspath] -- preserve lexical symlink components before resolve.
            supplied if supplied.is_absolute() else repository / supplied
        )
    )
    try:
        relative = lexical.relative_to(repository)
    except ValueError:
        return None
    cursor = repository
    if any(is_link_like(cursor := cursor / part) for part in relative.parts):
        return None
    resolved = lexical.resolve()
    return resolved if resolved.is_relative_to(repository) else None


def _unstaged_versions(
    root: Path, staged_paths: Iterable[str], *, environment: Mapping[str, str] | None
) -> tuple[str, ...]:
    if not (root / ".git").exists():
        return ()
    from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
        staged_environment,
    )

    selected_environment = staged_environment(root) if environment is None else environment
    git = shutil.which("git")
    if git is None:
        msg = "git is required for --staged"
        raise OSError(msg)
    selected = set(_repository_relative_names(root, staged_paths))
    if not selected:
        return ()
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv, no shell.
        [
            git,
            "--literal-pathspecs",
            "-c",
            "diff.autoRefreshIndex=false",
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--exit-code",
            "--numstat",
            "-z",
            "--no-renames",
            "--",
            *sorted(selected),
        ],
        cwd=root,
        check=False,
        capture_output=True,
        env=selected_environment,
    )
    if completed.returncode not in {0, 1}:
        completed.check_returncode()
    entries = _numstat_entries(completed.stdout)
    unstaged = {
        path
        for path, binary in entries.items()
        if path in selected
        and (not binary or _binary_worktree_differs(root, git, path, environment=selected_environment))
    }
    if selected:
        tracked = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- literal selected paths and NUL records preserve authored filenames.
            [git, "--literal-pathspecs", "ls-files", "-v", "-z", "--", *sorted(selected)],
            cwd=root,
            check=True,
            capture_output=True,
            env=selected_environment,
        )
        unstaged.update(
            entry[2:].decode("utf-8", errors="surrogateescape")
            for entry in tracked.stdout.split(b"\0")
            if entry and (b"a" <= entry[:1] <= b"z" or entry[:1] == b"S")
        )
    return tuple(sorted(unstaged & selected))


def _numstat_entries(output: bytes) -> dict[str, bool]:
    if not output:
        return {}
    if not output.endswith(b"\0"):
        msg = "git diff returned malformed numstat output"
        raise OSError(msg)
    entries: dict[str, bool] = {}
    for record in output[:-1].split(b"\0"):
        try:
            added, deleted, raw_path = record.split(b"\t", 2)
        except ValueError as exc:
            msg = "git diff returned malformed numstat output"
            raise OSError(msg) from exc
        if not raw_path:
            msg = "git diff returned malformed numstat output"
            raise OSError(msg)
        binary = added == deleted == b"-"
        if not binary and not (added.isdigit() and deleted.isdigit()):
            msg = "git diff returned malformed numstat output"
            raise OSError(msg)
        path = raw_path.decode("utf-8", errors="surrogateescape")
        if path not in entries or not binary:
            entries[path] = binary
    return entries


def _binary_worktree_differs(root: Path, git: str, path: str, *, environment: Mapping[str, str]) -> bool:
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv and literal selected path, no shell.
        [
            git,
            "--literal-pathspecs",
            "-c",
            "diff.autoRefreshIndex=false",
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--exit-code",
            "--patch",
            "--no-renames",
            "--no-color",
            "--",
            path,
        ],
        cwd=root,
        check=False,
        capture_output=True,
        env=environment,
    )
    if completed.returncode not in {0, 1}:
        completed.check_returncode()
    return bool(completed.stdout)


def _repository_relative_names(root: Path, paths: Iterable[str]) -> list[str]:
    repository = root.resolve()
    relative_names: list[str] = []
    for raw in paths:
        supplied = Path(raw)
        lexical = Path(
            os.path.abspath(  # ruff: ignore[os-path-abspath] -- preserve a missing worktree path lexically.
                supplied if supplied.is_absolute() else repository / supplied
            )
        )
        try:
            relative_names.append(lexical.relative_to(repository).as_posix())
        except ValueError:
            continue
    return list(dict.fromkeys(relative_names))


def _git_environment() -> dict[str, str]:
    from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
        isolated_environment,
    )

    return isolated_environment()


def _selected_paths(root: Path, paths: Iterable[str]) -> list[str]:
    repository = root.resolve()
    selected: list[str] = []
    for raw in paths:
        supplied = Path(raw)
        lexical = Path(
            os.path.abspath(  # ruff: ignore[os-path-abspath] -- inspect lexical symlink components before resolve.
                supplied if supplied.is_absolute() else repository / supplied
            )
        )
        try:
            relative = lexical.relative_to(repository)
        except ValueError as exc:
            msg = f"input escapes repository root: {raw}"
            raise ValueError(msg) from exc
        cursor = repository
        if any(is_link_like(cursor := cursor / part) for part in relative.parts):
            msg = f"refusing symlink input: {raw}"
            raise ValueError(msg)
        resolved = lexical.resolve()
        if not resolved.is_relative_to(repository):
            msg = f"input escapes repository root: {raw}"
            raise ValueError(msg)
        if not resolved.exists():
            msg = f"input does not exist: {raw}"
            raise ValueError(msg)
        selected.append(str(resolved))
    return list(dict.fromkeys(selected))


def cmd_format(args: _Args) -> int:
    root = _resolve_dest(args.dest)
    if args.staged:
        from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
            staged_environment,
        )

        try:
            staged_environment(root)
        except (OSError, ValueError) as exc:
            return _staged_input_error(args, root, str(exc))
    if (adoption_status := _format_adoption_status(root)) is not None:
        return adoption_status
    if args.staged:
        selection_status = _select_staged_fix(args, root)
        if selection_status is not None:
            return selection_status
    elif args.files:
        try:
            args.files = _selected_paths(root, args.files)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    return _apply_safe_fixes(root, args.files, args=args, trusted=True).status


def _format_adoption_status(root: Path) -> int | None:
    from sarj_standards.libs.adoption import doctor  # ruff: ignore[import-outside-top-level] -- diagnosis gates an explicit fix operation.

    diagnosed = doctor.diagnose(root)
    if any(finding.id == "doctor.manifest.absent" for finding in diagnosed):
        print("error: repository is not adopted; run `code-standards setup`", file=sys.stderr)
        return 2
    drifted = [finding for finding in diagnosed if finding.level is doctor.Level.DRIFT]
    if drifted:
        for finding in drifted:
            print(f"error: {finding.id} {finding.where} -- {finding.detail}", file=sys.stderr)
        print("fix: run `code-standards doctor --repair`, then retry", file=sys.stderr)
        return 2 if any(finding.id in _INVALID_DOCTOR_IDS for finding in drifted) else 1
    return None


def _apply_safe_fixes(
    root: Path,
    files: Sequence[str],
    *,
    args: _Args,
    trusted: bool = False,
    scoped: bool = False,
    past_missing_tools: bool = False,
    check: autofix.CheckBesideFixes | None = None,
) -> autofix.FixResult:
    from sarj_standards.libs.linting import autofix  # ruff: ignore[import-outside-top-level] -- native fixers are not needed for read-only checks.

    requested = files if files or scoped else [str(root)]
    try:
        prove_layout = None
        if args.staged and args.trust_repository_code:
            from sarj_standards.libs.linting import format_only  # ruff: ignore[import-outside-top-level] -- the staged formatter proof needs the provisioned native runtime only for a trusted fix.

            prove_layout = partial(format_only.equivalent_paths, root, files, staged=True)
        result = autofix.run(
            root,
            requested,
            trusted=trusted or args.trust_repository_code,
            typescript=args.typescript,
            machine_output=args.output_format != "text",
            default_scope=not files and not scoped,
            prove_layout=prove_layout,
            staged=args.staged,
            rules=frozenset(map(str, args.selected_rules)),
            past_missing_tools=past_missing_tools,
            check=check or autofix.NoCheckBesideFixes(),
        )
    except (OSError, SyntaxError, UnicodeError, ValueError) as exc:
        print(f"error: cannot apply safe fixes: {exc}", file=sys.stderr)
        from sarj_standards.libs.linting.iac_guard_contracts import (  # ruff: ignore[import-outside-top-level] -- only a stopped fix asks why it stopped.
            UnprovenGuardsError,
        )

        return autofix.FixResult(2, (), unproven_guards=isinstance(exc, UnprovenGuardsError))
    _report_refused_modules(root, result.refused_modules)
    _report_refused_files(root, result.refused_files)
    _report_kept_declarations(root, result.kept_declarations)
    return result


def _report_refused_modules(root: Path, modules: Sequence[Path]) -> None:
    from sarj_standards.libs.linting import autofix  # ruff: ignore[import-outside-top-level] -- native fixers are not needed for read-only checks.

    for module in modules:
        name = module.relative_to(root.resolve()).as_posix()
        print(f"not fixed: Terraform module {name}: {autofix.REFUSED_MODULE}", file=sys.stderr)


def _report_refused_files(root: Path, files: Sequence[RefusedFile]) -> None:
    for refused in files:
        print(f"skipped fix: {refused.path.relative_to(root.resolve())}: {refused.reason}", file=sys.stderr)


def _report_kept_declarations(root: Path, declarations: Sequence[KeptDeclaration]) -> None:
    for kept in declarations:
        where = kept.path.relative_to(root.resolve()).as_posix()
        print(f"not moved (SARJ224): {where}: {kept.name}: {kept}", file=sys.stderr)


def _emit_fix_failure(args: _Args, root: Path, status: int) -> int:
    if args.output_format == "text":
        return status
    from sarj_standards.libs.diagnostics import (  # ruff: ignore[import-outside-top-level] -- failed fixes must preserve the requested machine report contract.
        Completion,
        ExecutionIssue,
        ToolReport,
    )
    from sarj_standards.libs.linting.analysis import report_from_tools  # ruff: ignore[import-outside-top-level] -- use the existing analysis output contract.

    issue = ExecutionIssue(
        "sarj-standards-autofix",
        "autofix-failed",
        "Safe-fix execution failed. Review any applied changes and the tool error output, then retry.",
        exit_code=status,
    )
    report = report_from_tools(root, (ToolReport("sarj-standards-autofix", Completion.FAILED, issues=(issue,)),))
    return _emit_analysis_report(args, root, report)


def _emit_fix_review_required(args: _Args, root: Path) -> int:
    message = "Safe fixes applied. Review and stage the changes, then retry the commit."
    if args.output_format == "text":
        print(message, file=sys.stderr)
        return 1
    from sarj_standards.libs.diagnostics import (  # ruff: ignore[import-outside-top-level] -- structured results are needed only for machine output.
        Completion,
        Diagnostic,
        Location,
        Severity,
        ToolReport,
    )
    from sarj_standards.libs.linting.analysis import report_from_tools  # ruff: ignore[import-outside-top-level] -- use the existing analysis output contract.

    diagnostic = Diagnostic(
        "fix.review-required",
        message,
        Severity.ERROR,
        "sarj-standards-autofix",
        Location("."),
        rule_id="fix.review-required",
        help="Review and stage the changes, then retry the commit.",
    )
    report = report_from_tools(
        root, (ToolReport("sarj-standards-autofix", Completion.COMPLETE, diagnostics=(diagnostic,)),)
    )
    return _emit_analysis_report(args, root, report)


def _select_staged_fix(args: _Args, root: Path) -> int | None:
    try:
        args.files = staged_fix_paths(root, args.files)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"error: cannot read staged files: {exc}", file=sys.stderr)
        return 2
    if not args.files:
        print("No staged files to fix.")
        return 0
    return None


def staged_fix_paths(root: Path, files: Sequence[str]) -> list[str]:
    from sarj_standards.libs.staged_git import (  # ruff: ignore[import-outside-top-level] -- defer staged_git off CLI startup
        staged_environment,
    )

    environment = staged_environment(root)
    staged_names = staged_file_names(root, include_deleted=False, environment=environment)
    if files:
        requested = set(_repository_relative_names(root, files))
        staged_names = [name for name in staged_names if name in requested]
    if drifted := _unstaged_versions(root, staged_names, environment=environment):
        msg = (
            "--staged found files with unstaged content or unverifiable Git index flags; "
            "stage the intended versions and clear assume-unchanged/skip-worktree flags before fixing: "
            + ", ".join(drifted)
        )
        raise ValueError(msg)
    return _safe_staged_paths(root, staged_names)


def cmd_inspect(args: _Args) -> int:
    from sarj_standards.libs.adoption import lifecycle  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    sys.stdout.write(lifecycle.inspection_json(_resolve_dest(args.dest)))
    return 0


def cmd_show(args: _Args) -> int:
    match args.show_cmd:
        case "state":
            return cmd_inspect(args)
        case "configs":
            return cmd_list()
        case "config":
            return cmd_path(args)
        case "peers":
            return cmd_peers(args)
        case "rules":
            from sarj_standards.libs.repository import rule_catalog_artifact  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

            print(json.dumps(rule_catalog_artifact.load(), indent=2))
            return 0
        case "ci":
            from sarj_standards.libs.adoption import scaffold  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

            root = _resolve_dest(args.dest)
            rendered = scaffold.github_ci_workflow(root)
            if args.output is None:
                print(rendered, end="")
            else:
                from sarj_standards.libs.adoption import transaction  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

                output = args.output if args.output.is_absolute() else root / args.output
                transaction.atomic_write_text(root, output, rendered)
                print(f"wrote: {output}")
            return 0
        case _:
            return 2


def cmd_exclude(args: _Args) -> int:
    from sarj_standards.libs.adoption import exclusions  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    root = _resolve_dest(args.dest)
    if args.exclude_cmd == "list":
        adopted = exclusions.read(root)
        if args.files:
            return _list_exclusions_for_path(root, adopted, args.files[0])
        if not adopted.excluded_paths and not adopted.excluded_rules and not adopted.exclusion_overrides:
            print("no exclusions; all rules apply to all paths")
            return 0
        for value in adopted.excluded_paths:
            print(f"path  {value}")
        for value in adopted.excluded_rules:
            print(f"rule  {value}")
        if adopted.exclusion_overrides:
            print(
                f"{len(adopted.exclusion_overrides)} path override(s) not shown; name a path to see which apply to it"
            )
        return 0

    kind: exclusions.ExclusionKind = "path" if args.exclude_kind is _ExcludeKind.PATH else "rule"
    result = (
        exclusions.add(root, kind, args.value)
        if args.exclude_cmd == "add"
        else exclusions.remove(root, kind, args.value)
    )
    if result.changed:
        print(f"{'excluded' if result.added else 'included'} {result.kind}: {result.value}")
    else:
        print(f"already {'excluded' if result.added else 'included'} {result.kind}: {result.value}")
    return 0


def _list_exclusions_for_path(root: Path, adopted: manifest.Manifest, path: str) -> int:
    from sarj_standards.libs.linting.policy import Policy  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting only when this selected operation executes.

    policy = Policy.from_manifest(root, adopted)
    relative = policy.relative(path)
    if (root / relative).is_dir():
        _user_error(f"{relative} is a directory; name one file, because entries can match only part of a directory")
    if not (root / relative).exists():
        print(f"note: {relative} does not exist in {root}", file=sys.stderr)
    if not policy.allows_path(path):
        print(f"{relative} is excluded from check and analyze by [exclude].paths, except for required policies")
        return 0
    for rule in adopted.excluded_rules:
        print(f"rule  {rule}  (every path)")
    overrides = [adopted.exclusion_overrides[index] for index in policy.matching_override_indexes(path)]
    for override in overrides:
        print(f"override  {', '.join(override.paths)}\n  reason: {override.reason}")
        for rule in override.rules:
            print(f"  rule  {rule}")
    if adopted.excluded_rules or overrides:
        print("A finding that a required policy protects is reported anyway.")
    else:
        print(f"no [exclude] entry applies to {relative}")
    return 0


def cmd_ratchet(args: _Args) -> int:
    from sarj_python_lint import run_ratchet  # ruff: ignore[import-outside-top-level] -- load sarj_python_lint only when this selected operation executes.

    root = _resolve_dest(args.dest)
    baseline = args.baseline if args.baseline is not None else root / "suppression-baseline.json"
    if args.ratchet_cmd == "init" and baseline.exists():
        print(
            f"error: suppression budget already exists: {baseline}; use `code-standards ratchet update`",
            file=sys.stderr,
        )
        return 2
    argv = [str(root), "--baseline", str(baseline)]
    for package in args.package:
        argv.extend(("--package", package))
    for subtree in args.exclude_subtree:
        argv.extend(("--exclude-subtree", subtree))
    if args.ratchet_cmd in {"init", "update"}:
        argv.append("--update")
    if args.allow_increase:
        argv.append("--allow-increase")
    return run_ratchet(argv)


_DEFAULT_DIAGNOSTIC_BASELINE = "diagnostic-baseline.json"
_BASELINE_SHOW_LIMIT = 20


def _repair_repository_baseline(root: Path) -> int:
    from sarj_standards.libs.linting import repo_standards  # ruff: ignore[import-outside-top-level] -- only this command repairs the repository baseline.

    try:
        repair = repo_standards.repair_staged_baseline(root)
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if repair.changed:
        names = " ".join(path.as_posix() for path in repair.changed)
        print(f"updated {names}; no finding was added. Next: git add {names}")
    if repair.kept_rows:
        print(
            f"error: kept {repair.kept_rows} row(s) that the whole pull request may still need; they still stop the "
            "check, which names them",
            file=sys.stderr,
        )
        return 2
    if not repair.changed:
        print("the repository baseline is up to date")
    return 0


def cmd_baseline(args: _Args) -> int:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.

    root = _resolve_dest(args.dest)
    output = args.output if args.output is not None else root / _DEFAULT_DIAGNOSTIC_BASELINE
    if args.baseline_cmd == "init" and output.exists():
        print(
            f"error: diagnostic baseline already exists: {output}; use `code-standards baseline update`",
            file=sys.stderr,
        )
        return 2
    try:
        selected = _baseline_selected_paths(
            root,
            args.files,
            scoped=args.baseline_cmd == "update" and bool(args.baseline_rules),
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    budget = baseline.load_budget(args.baseline_budget) if args.baseline_budget is not None else None
    reports = _baseline_analysis_reports(args, root, selected)
    blocked = [
        issue
        for report in reports
        for issue in report.issues
        if issue.kind not in {"baseline-failure", "stale-baseline-digest"}
    ]
    if blocked:
        for issue in blocked:
            print(f"error: {issue.kind}: {issue.message}", file=sys.stderr)
        return 2
    eligible = _eligible_baseline_diagnostics(reports, args.baseline_rules, budget=budget)
    if (rendered := _render_diagnostic_baseline(args, root, output, selected, eligible)) is None:
        return 2
    return _write_diagnostic_baseline(root, output, rendered, len(eligible))


def _render_diagnostic_baseline(
    args: _Args, root: Path, output: Path, selected: Sequence[str] | None, eligible: Sequence[Diagnostic]
) -> str | None:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.

    provenance = {
        "bundle_version": __version__,
        "consumer_base_sha": baseline.repository_base_sha(root),
        "catalog_digest": baseline.bundled_catalog_digest(),
    }
    update = args.baseline_cmd == "update"
    scope = (
        tuple(Path(path).relative_to(root.resolve()).as_posix() for path in selected)
        if update and selected is not None and args.files
        else ()
    )
    if not update or not (args.baseline_rules or (scope and output.is_file())):
        return baseline.render(eligible, **provenance)
    if not output.is_file():
        print(f"error: scoped diagnostic baseline update requires an existing baseline: {output}", file=sys.stderr)
        return None
    return baseline.merge_scoped(
        output,
        eligible,
        selectors=_baseline_merge_selectors(args.baseline_rules),
        paths=scope,
        **provenance,
    )


def _fix_diagnostic_baseline(root: Path, files: Sequence[str], rule: str) -> int:
    from sarj_standards.api import AnalysisMode, Standards  # ruff: ignore[import-outside-top-level] -- load analysis only for this explicit command.
    from sarj_standards.libs.linting import autofix  # ruff: ignore[import-outside-top-level] -- native fixers run only on explicit request.

    prefix, _, name = rule.partition(":")
    namespace = _RULE_SOURCE_ALIASES.get(prefix, prefix)
    source = _BASELINE_RULE_ENGINE_SOURCES.get(namespace)
    if source is None or not name:
        print(
            "error: choose one native rule using a qualified selector such as python:excessive-commentary",
            file=sys.stderr,
        )
        return 2
    try:
        paths = _selected_paths(root, files)
        selector = f"{namespace}:{name}"
        standards = Standards(root)
        result = autofix.fix_baselined(
            root,
            paths,
            selector=selector,
            source=source,
            analyze=lambda names, rules: standards.analyze(names, mode=AnalysisMode.CORPUS, rules=rules),
        )
    except (OSError, SyntaxError, UnicodeError, ValueError) as exc:
        print(f"error: cannot fix baselined diagnostics: {exc}", file=sys.stderr)
        return 2
    print(f"Fixed {result.files} file(s) and removed {result.removed} accepted diagnostic(s).")
    _report_refused_modules(root, result.refused_modules)
    _report_refused_files(root, (*result.refused_files, *result.held_files))
    _report_kept_declarations(root, result.kept_declarations)
    return 1 if result.refused_modules or result.refused_files else 0


def _show_diagnostic_baseline(args: _Args) -> int:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.

    root = _resolve_dest(args.dest)
    adopted = manifest.load(root)
    recorded = None if adopted is None else adopted.diagnostic_baseline
    name = recorded if recorded is not None else _DEFAULT_DIAGNOSTIC_BASELINE
    if outside := [value for value in args.files if not _repository_relative_names(root, [value])]:
        _user_error(f"{', '.join(outside)} must be inside {root}")
    paths = _repository_relative_names(root, args.files)
    catalogued = {value: _catalogued_rules(value) for value in args.baseline_rules}
    selectors = _baseline_merge_selectors([key for value, keys in catalogued.items() for key in (value, *keys)])
    rows = baseline.matching_rows(root / name, selectors=frozenset(selectors), paths=frozenset(paths))
    unknown_rules = [
        value
        for value, keys in catalogued.items()
        if not keys
        and not baseline.matching_rows(
            root / name, selectors=frozenset(_baseline_merge_selectors([value])), paths=frozenset()
        )
    ]
    _note_unmatched_baseline_filters(root, paths, unknown_rules)
    findings = sum(row.count for row in rows)
    if args.output_format == _TextJsonFormat.JSON:
        listed = [row.model_dump(mode="json", by_alias=True) for row in rows]
        print(json.dumps({"baseline": name, "rows": len(rows), "findings": findings, "diagnostics": listed}, indent=2))
        return 0
    print(f"{name}: {findings} baselined finding(s) in {len(rows)} row(s) match")
    _print_baseline_group("rule", ((row.rule, row.count) for row in rows))
    _print_baseline_group("path", ((row.path, row.count) for row in rows))
    return 0


def _catalogued_rules(value: str) -> tuple[str, ...]:
    from sarj_standards.libs.repository import rule_catalog_artifact  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    catalog = _baseline_catalog()
    source, separator, name = value.partition(":")
    if separator:
        canonical = catalog.resolve(f"{_RULE_SOURCE_ALIASES.get(source, source)}:{name}")
        return (canonical,) if canonical in catalog.canonical else ()
    rules = rule_catalog_artifact.load()["rules"]
    entries = rules if isinstance(rules, list) else []
    coded = frozenset(str(rule["key"]) for rule in entries if isinstance(rule, dict) and rule.get("code") == value)
    return tuple(
        key
        for key in sorted(catalog.canonical)
        if key in coded or value in {selector.partition(":")[2] for selector in catalog.equivalents(key)}
    )


def _note_unmatched_baseline_filters(root: Path, paths: Sequence[str], unknown_rules: Sequence[str]) -> None:
    for path in paths:
        if not (root / path).exists():
            print(f"note: {path} does not exist in {root}", file=sys.stderr)
    for rule in unknown_rules:
        print(f"note: {rule} has no row in the baseline and names no rule in this bundle", file=sys.stderr)


def _print_baseline_group(label: str, values: Iterable[tuple[str, int]]) -> None:
    findings: Counter[str] = Counter()
    rows: Counter[str] = Counter()
    for name, count in values:
        findings[name] += count
        rows[name] += 1
    if not findings:
        return
    print(f"\nfindings  rows  {label}")
    ranked = sorted(findings, key=lambda name: (-findings[name], name))
    for name in ranked[:_BASELINE_SHOW_LIMIT]:
        print(f"{findings[name]:8}  {rows[name]:4}  {name}")
    if (omitted := len(ranked) - _BASELINE_SHOW_LIMIT) > 0:
        print(f"{omitted} more {label}(s) not shown; narrow with a path or --rule, or use --format json for every row")


def _write_diagnostic_baseline(root: Path, output: Path, rendered: str, recorded: int) -> int:
    from sarj_standards.libs.adoption import transaction  # ruff: ignore[import-outside-top-level] -- defer transaction off CLI startup

    try:
        transaction.atomic_write_text(output.parent, output, rendered)
    except (OSError, ValueError) as exc:
        print(f"error: cannot write diagnostic baseline {output}: {exc}", file=sys.stderr)
        return 2
    print(f"baseline written: {output} ({recorded} diagnostic(s) recorded)")
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup

    adopted = manifest.load(root)
    if adopted is None or adopted.diagnostic_baseline is None:
        relative = output.relative_to(root) if output.is_relative_to(root) else output
        print(f'point the manifest at it: [baseline] diagnostics = "{relative}"')
    return 0


def _baseline_analysis_reports(args: _Args, root: Path, selected: list[str] | None) -> list[AnalysisReport]:
    from sarj_standards.api import AnalysisMode, Standards, TrustMode  # ruff: ignore[import-outside-top-level] -- load sarj_standards.api only when this selected operation executes.

    trust = TrustMode.TRUSTED if args.trust_repository_code else TrustMode.SAFE
    operations: list[Callable[[], AnalysisReport]] = []
    selection = _baseline_scan_rules(args)
    scoped_rules, upstream_typescript = selection.rules, selection.upstream_typescript
    external_capabilities = {
        capability
        for selector in args.baseline_rules
        if (capability := _baseline_external_capability(selector)) is not None
    }
    if scoped_rules is None or scoped_rules:
        operations.append(
            partial(
                Standards(root).analyze,
                selected,
                external=True,
                trust=trust,
                mode=AnalysisMode.BASELINE,
                rules=scoped_rules,
                include_react_doctor=False,
                pass_on_unpruned_suppressions=args.baseline_cmd == "update" and bool(args.baseline_rules),
                jobs=args.jobs
                if not (
                    upstream_typescript
                    or _react_doctor_rules_for_baseline(args.baseline_rules)
                    or external_capabilities
                )
                else 1,
            )
        )
    if upstream_typescript:
        operations.append(partial(_baseline_upstream_typescript_report, args, root, selected, trust))
    if _react_doctor_rules_for_baseline(args.baseline_rules):
        operations.append(partial(_react_doctor_baseline_report, root, selected, trust, _baseline_corpus_policy(root)))
    operations.extend(
        partial(_baseline_external_report, root, selected, trust, capability)
        for capability in sorted(external_capabilities)
    )
    if args.jobs == 1 or len(operations) <= 1:
        return [operation() for operation in operations]
    from concurrent.futures import (  # ruff: ignore[import-outside-top-level] -- defer concurrent.futures off CLI startup
        ThreadPoolExecutor,
    )

    with ThreadPoolExecutor(max_workers=args.jobs, thread_name_prefix="baseline") as workers:
        pending = [workers.submit(operation) for operation in operations]
        return [result.result() for result in pending]


@dataclass(frozen=True, slots=True)
class _BaselineScanRules:
    rules: tuple[str, ...] | None
    upstream_typescript: bool


def _baseline_scan_rules(args: _Args) -> _BaselineScanRules:
    scoped_rules = _analysis_rules_for_baseline(args.baseline_rules) if args.baseline_cmd == "update" else None
    upstream_typescript = bool(_upstream_typescript_rules_for_baseline(args.baseline_rules))
    if upstream_typescript and scoped_rules is not None:
        from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- defer rules package off CLI startup
            RuleSelector,
        )

        for selector in scoped_rules:
            if (
                selector.startswith("oxlint:")
                and str(RuleSelector.parse(selector)) not in _baseline_catalog_selectors()
            ):
                msg = f"unknown or invalid rule selector: {selector}"
                raise ValueError(msg)
        scoped_rules = [selector for selector in scoped_rules if not selector.startswith("oxlint:")]
    return _BaselineScanRules(None if scoped_rules is None else tuple(scoped_rules), upstream_typescript)


def _baseline_upstream_typescript_report(
    args: _Args, root: Path, selected: Sequence[str] | None, trust: str
) -> AnalysisReport:
    from sarj_standards.libs.linting.external import UpstreamRules  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.external only when this selected operation executes.

    custom = frozenset(
        selector.removeprefix("oxlint:")
        for selector in (_analysis_rules_for_baseline(args.baseline_rules) or [])
        if selector.startswith("oxlint:")
    )
    upstream = UpstreamRules(
        frozenset(
            selector.removeprefix("oxlint:")
            for selector in _upstream_typescript_rules_for_baseline(args.baseline_rules)
        )
    )
    return _baseline_external_report(root, selected, trust, "typescript", rule_ids=custom, upstream_rules=upstream)


def _baseline_external_report(
    root: Path,
    selected: Sequence[str] | None,
    trust: str,
    capability: str,
    *,
    rule_ids: frozenset[str] | None = None,
    upstream_rules: UpstreamRules | None = None,
) -> AnalysisReport:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup
    from sarj_standards.libs.linting.analysis import report_from_tools  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.analysis only when this selected operation executes.
    from sarj_standards.libs.linting.external import UpstreamRules, analyze_external  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.external only when this selected operation executes.

    return report_from_tools(
        root,
        analyze_external(
            selected or [str(root)],
            root=root,
            trust=trust,
            policy=_baseline_corpus_policy(root),
            capabilities=frozenset({capability}),
            include_react_doctor=False,
            pass_on_unpruned_suppressions=capability in manifest.TYPESCRIPT_CONFIGS,
            rule_ids=rule_ids,
            upstream_rules=upstream_rules or UpstreamRules(),
        ),
    )


def _baseline_selected_paths(root: Path, files: Sequence[str], *, scoped: bool) -> list[str] | None:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.

    selected = _selected_paths(root, files) if files else None
    if selected is not None or not scoped or (adopted := manifest.load(root)) is None:
        return selected
    verified = (str(root / path) for path in adopted.verify_paths)
    return list(dict.fromkeys((*verified, *baseline.tracked_terraform_test_paths(root))))


def _baseline_corpus_policy(root: Path) -> Policy:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- defer manifest off CLI startup
    from sarj_standards.libs.linting.policy import (  # ruff: ignore[import-outside-top-level] -- defer policy off CLI startup
        Policy,
    )

    return Policy.corpus_from_manifest(root, manifest.load(root))


def _react_doctor_baseline_report(
    root: Path,
    selected: Sequence[str] | None,
    trust: str,
    policy: Policy,
) -> AnalysisReport:
    from sarj_standards.libs.linting.analysis import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.analysis only when this selected operation executes.
        report_from_tools,
    )
    from sarj_standards.libs.linting.external import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.external only when this selected operation executes.
        analyze_external,
    )

    return report_from_tools(
        root,
        analyze_external(
            selected or [str(root)],
            root=root,
            trust=trust,
            policy=policy,
            capabilities=frozenset({"react-doctor"}),
            include_react_doctor=True,
            force_react_doctor=True,
            react_doctor_full_scan=True,
        ),
    )


def _eligible_baseline_diagnostics(
    reports: Sequence[AnalysisReport], selectors: Sequence[str], *, budget: Budget | None
) -> tuple[Diagnostic, ...]:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.diagnostics only when this selected operation executes.
    from sarj_standards.libs.linting.analysis import baseline_alternates  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting.analysis only when this selected operation executes.

    selected = frozenset(_baseline_merge_selectors(selectors))
    eligible = tuple(
        item
        for report in reports
        for item in report.iter_diagnostics()
        if baseline.is_baselineable(item) and (not selectors or _diagnostic_matches(item, selected))
    )
    if budget is None:
        return eligible
    retained = baseline.within_budget(eligible, budget, alternates=baseline_alternates)
    print(f"baseline refresh: {len(eligible) - len(retained)} new/increased diagnostic(s) left unaccepted")
    return retained


def _analysis_rules_for_baseline(selectors: Sequence[str]) -> list[str] | None:
    if not selectors:
        return None
    normalized: list[str] = []
    for selector in selectors:
        source, separator, rule_id = selector.partition(":")
        if (
            _is_react_doctor_selector(source=source, rule_id=rule_id, separator=bool(separator))
            or _baseline_external_capability(selector) is not None
        ):
            continue
        if separator and source in _RULE_SOURCE_ALIASES:
            normalized.append(f"{_RULE_SOURCE_ALIASES[source]}:{rule_id}")
        elif selector.startswith("oxlint:@sarj/"):
            normalized.append("oxlint:" + selector.removeprefix("oxlint:@sarj/"))
        elif selector.startswith("oxlint:"):
            if selector in _baseline_catalog_selectors():
                normalized.append(selector)
        else:
            normalized.append(selector)
    return normalized


def _upstream_typescript_rules_for_baseline(selectors: Sequence[str]) -> frozenset[str]:
    return frozenset(
        selector
        for selector in selectors
        if selector.startswith("oxlint:")
        and not selector.startswith("oxlint:@sarj/")
        and selector not in _baseline_catalog_selectors()
        and not _is_react_doctor_rule_id(selector.removeprefix("oxlint:"))
    )


def _react_doctor_rules_for_baseline(selectors: Sequence[str]) -> frozenset[str]:
    return frozenset(
        selector
        for selector in selectors
        if (source := selector.partition(":")[0]) in _REACT_DOCTOR_RULE_SOURCES
        or (source == "oxlint" and _is_react_doctor_rule_id(selector.partition(":")[2]))
    )


def _baseline_external_capability(selector: str) -> str | None:
    source, _, rule_id = selector.partition(":")
    if (source == "ruff" and re.fullmatch(r"[A-Z]+[0-9]+|[a-z][a-z0-9-]*", rule_id) is not None) or (
        source == "shellcheck" and (rule_id == "*" or re.fullmatch(r"SC[0-9]{4}", rule_id) is not None)
    ):
        return source
    return None


def _is_react_doctor_selector(*, source: str, rule_id: str, separator: bool) -> bool:
    return separator and (
        source in _REACT_DOCTOR_RULE_SOURCES or (source == "oxlint" and _is_react_doctor_rule_id(rule_id))
    )


def _is_react_doctor_rule_id(rule_id: str) -> bool:
    return rule_id.startswith(_REACT_DOCTOR_RULE_PREFIXES)


def _baseline_merge_selectors(selectors: Sequence[str]) -> tuple[str, ...]:
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- defer rules package off CLI startup
        oxlint_ids,
    )

    catalog = _baseline_catalog()
    resolved = [
        spelling
        for requested in selectors
        for selector in catalog.equivalents(requested)
        for spelling in _baseline_selector_spellings(selector, catalog)
    ]
    legacy = (spelling for selector in resolved for spelling in oxlint_ids.legacy_selectors(selector))
    return tuple(dict.fromkeys((*resolved, *legacy)))


def _baseline_selector_spellings(selector: str, catalog: rule_catalog_artifact.SelectorIndex) -> tuple[str, ...]:
    source, separator, rule_id = selector.partition(":")
    native_source = _BASELINE_RULE_ENGINE_SOURCES.get(source)
    if selector == "react-doctor:*" or not separator:
        return (selector,)
    if source == "oxlint" and _is_react_doctor_rule_id(rule_id):
        plugin, _, plugin_rule_id = rule_id.partition("/")
        return (selector, f"react-doctor:{rule_id}", f"{plugin}:{plugin_rule_id}")
    if source == "react-hooks-js":
        return (selector, f"react-doctor:react-hooks-js/{rule_id}")
    if source == "react-doctor" and not _is_react_doctor_rule_id(rule_id):
        return (selector, f"react-doctor:react-doctor/{rule_id}")
    if native_source is not None:
        return (selector, f"{native_source}:{rule_id}")
    if source == "oxlint" and selector in catalog.canonical:
        return (selector, f"oxlint:@sarj/{rule_id}")
    return (selector,)


@lru_cache(maxsize=1)
def _baseline_catalog_selectors() -> frozenset[str]:
    return _baseline_catalog().canonical


@lru_cache(maxsize=1)
def _baseline_catalog() -> rule_catalog_artifact.SelectorIndex:
    from sarj_standards.libs.repository import rule_catalog_artifact  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    return rule_catalog_artifact.selector_index()


def _diagnostic_matches(item: Diagnostic, selectors: frozenset[str]) -> bool:
    return item.rule_id is not None and (
        f"{item.source}:*" in selectors or f"{item.source}:{item.rule_id}" in selectors
    )


def cmd_commit_message(args: _Args) -> int:
    from repo_standards.core.commit_message import (  # ruff: ignore[import-outside-top-level] -- defer commit-message parser off unrelated CLI commands
        AppliedCommitRepair,
        check_local_commit_message_file,
        is_commit_message_satisfied,
    )
    from repo_standards.core.subject import (  # ruff: ignore[import-outside-top-level] -- defer commit-message advisories off unrelated CLI commands
        subject_advisories,
    )

    if args.message_file is None:
        msg = "commit-message requires one message file"
        raise ValueError(msg)
    result = check_local_commit_message_file(
        args.message_file,
        root=_resolve_dest(args.dest),
        fix_safe=True,
    )
    if isinstance(result, AppliedCommitRepair):
        print("Commit message: safely normalized; validation passed.")
    if is_commit_message_satisfied(result):
        for advice in subject_advisories(result.header):
            print(f"Advisory: {advice.code}\n{advice.message}\n{advice.remediation}")
        return 0
    finding = result.finding
    print(f"Commit message: {finding.code}", file=sys.stderr)
    print(finding.message, file=sys.stderr)
    print(f"Fix: {finding.remediation}", file=sys.stderr)
    print(
        "Agent: preserve the body and trailers, rewrite only the subject after reviewing staged changes, "
        "then retry the original commit.",
        file=sys.stderr,
    )
    return 1


def cmd_squash_message() -> int:
    from sarj_standards.libs.repository import squash_message  # ruff: ignore[import-outside-top-level] -- load only for this command.

    message = squash_message.squash_message(squash_message.PullRequestText.model_validate_json(sys.stdin.read()))
    if not message:
        print("error: the pull request text explains nothing; say there what changed and why", file=sys.stderr)
        return 1
    print(message, end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = _root_option_first(
        sys.argv[1:] if argv is None else argv  # sarj-noqa: SARJ533 -- typed CLI forwarding
    )
    callback_state = _CommandState(status=None)

    def dispatch(args: _Args) -> int:
        callback_state.status = _dispatch(args)
        return callback_state.status

    try:
        try:
            build_app(dispatch)(raw_argv, prog_name="code-standards")
        except SystemExit as exc:
            if callback_state.status is None or exc.code != 0:
                raise
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130
    except (OSError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    else:
        return callback_state.status if callback_state.status is not None else 0


def _root_option_first(argv: list[str]) -> list[str]:
    options = argv[: argv.index("--")] if "--" in argv else argv  # sarj-noqa: SARJ533 -- Allow --root after commands.
    equals_positions = [index for index, value in enumerate(options) if value.startswith("--root=")]
    if equals_positions:
        if len(equals_positions) != 1:
            return argv
        index = equals_positions[0]
        value = argv[index].partition("=")[2]
        return ["--root", value, *argv[:index], *argv[index + 1 :]]
    positions = [index for index, value in enumerate(options) if value == "--root"]
    if not positions or positions == [0] or len(positions) != 1:
        return argv
    index = positions[0]
    if index + 1 >= len(options):
        return argv
    return ["--root", argv[index + 1], *argv[:index], *argv[index + 2 :]]


def cmd_web_security(args: _Args) -> int:
    from sarj_standards.libs.security.web import check_policy  # ruff: ignore[import-outside-top-level] -- Keep network-policy dependencies off unrelated CLI startup paths.

    if args.web_policy is None:
        print('{"errors":["A web policy path is required."]}')
        return 2
    try:
        report = check_policy(Path(args.dest) / args.web_policy)
    except OSError, ValueError:
        print('{"errors":["The web policy is unreadable or invalid; input values are withheld."]}')
        return 2
    print(report.model_dump_json())
    return report.exit_code


def _dispatch(args: _Args) -> int:
    match args.cmd:
        case "web-security":
            return cmd_web_security(args)
        case "doctor":
            return cmd_doctor(args)
        case "update":
            return cmd_update(args)
        case "setup":
            return cmd_setup(args)
        case "fix":
            return cmd_format(args)
        case "check":
            return cmd_check(args)
        case "analyze":
            return cmd_analyze_sources(args)
        case "commit-message":
            return cmd_commit_message(args)
        case "squash-message":
            return cmd_squash_message()
        case "validate-slack-automations":
            return cmd_validate_slack_automations(args)
        case "observe":
            return cmd_observe(args)
        case "show":
            return cmd_show(args)
        case "exclude":
            return cmd_exclude(args)
        case "ratchet":
            return cmd_ratchet(args)
        case "baseline":
            return cmd_baseline(args)
        case "baseline-show":
            return _show_diagnostic_baseline(args)
        case "baseline-repository":
            return _repair_repository_baseline(_resolve_dest(args.dest))
        case "baseline-fix":
            return _fix_diagnostic_baseline(_resolve_dest(args.dest), args.files, args.baseline_rules[0])
        case "maintain":
            return _cmd_repo(args)
        case _:
            return 2


class _TextJsonFormat(StrEnum):
    TEXT = "text"
    JSON = "json"


class _JsonTextFormat(StrEnum):
    JSON = "json"
    TEXT = "text"


class _HookChoice(StrEnum):
    PRE_COMMIT = "pre-commit"
    LEFTHOOK = "lefthook"
    NONE = "none"


class _ProfileChoice(StrEnum):
    STANDARD = "standard"
    APPLICATION = "application"


class _ConfigChoice(StrEnum):
    CHECKOV = "checkov"
    DETEKT = "detekt"
    KTLINT = "ktlint"
    MARKDOWNLINT = "markdownlint"
    MOBILE_SECURITY = "mobile-security"
    PYRIGHT = "pyright"
    RUFF = "ruff"
    SHELLCHECK = "shellcheck"
    SWIFTFORMAT = "swiftformat"
    SWIFTLINT = "swiftlint"
    TAPLO = "taplo"
    TYPESCRIPT = "typescript"
    YAMLLINT = "yamllint"
    ZIZMOR = "zizmor"


class _DiagnosticFormat(StrEnum):
    TEXT = "text"
    JSON = "json"
    SARIF = "sarif"
    GITHUB = "github"


class _ExcludeKind(StrEnum):
    PATH = "path"
    RULE = "rule"


class _ReleaseTargetChoice(StrEnum):
    CONTRACTS = "contracts"
    TYPESCRIPT = "typescript"
    BOOTSTRAP = "bootstrap"
    PYTHON = "python"
    SQL = "sql"
    IAC = "iac"
    STANDARDS = "standards"
    TSCONFIG = "tsconfig"


class _TypescriptReleaseMode(StrEnum):
    CHECK = "check"
    PACK = "pack"
    PUBLISH = "publish"


class _RepositoryCheck(StrEnum):
    CI_HISTORY = "ci-history"
    FILE_CONVENTIONS = "file-conventions"
    PRIVATE_REFS = "private-refs"
    VERSIONS = "versions"


class _RuleCategoryChoice(StrEnum):
    ARCHITECTURE = "architecture"
    CORRECTNESS = "correctness"
    MAINTAINABILITY = "maintainability"
    PERFORMANCE = "performance"
    SECURITY = "security"
    STYLE = "style"
    TESTING = "testing"


class _RequiredAddedLevel(StrEnum):
    WARNING = "warning"


def _version_option(*, value: bool) -> None:
    if value:
        print(f"code-standards {__version__}")
        raise typer.Exit


def build_app(handler: Callable[[_Args], int] = _dispatch) -> typer.Typer:
    app = typer.Typer(
        name="code-standards",
        help=f"Adopt, check, fix, diagnose, and update sarj-ai standards (v{__version__}).",
        epilog="Start with `code-standards setup`, then use `code-standards check`.",
        no_args_is_help=False,
        add_completion=False,
        rich_markup_mode=None,
        pretty_exceptions_enable=False,
        context_settings={"help_option_names": ["-h", "--help"]},
    )

    @app.callback()
    def root(
        ctx: typer.Context,
        *,
        dest: Annotated[
            str,
            typer.Option("--root", help="repository root shared by the selected command (default: current directory)"),
        ] = ".",
        _version: Annotated[bool, typer.Option("--version", callback=_version_option, is_eager=True)] = False,
    ) -> None:
        ctx.obj = dest

    group_baseline = typer.Typer(no_args_is_help=False, help="grandfather today's findings so only new ones fail")
    app.add_typer(group_baseline, name="baseline")
    group_ratchet = typer.Typer(no_args_is_help=False, help="keep the Python suppression budget from growing")
    app.add_typer(group_ratchet, name="ratchet")
    group_exclude = typer.Typer(no_args_is_help=False, help="inspect or change explicit path and rule exclusions")
    app.add_typer(group_exclude, name="exclude")
    group_show = typer.Typer(no_args_is_help=False, help="print read-only package and adoption information")
    app.add_typer(group_show, name="show")
    group_maintain = typer.Typer(no_args_is_help=False, help="repository policy, hooks, rule ledgers, and releases")
    app.add_typer(group_maintain, name="maintain")
    group_maintain_release = typer.Typer(no_args_is_help=False, help="validate and build publishable release artifacts")
    group_maintain.add_typer(group_maintain_release, name="release")
    group_maintain_docs = typer.Typer(no_args_is_help=False, help="check or synchronize source-derived documentation")
    group_maintain.add_typer(group_maintain_docs, name="docs")
    group_maintain_hooks = typer.Typer(no_args_is_help=False, help="manage the pinned repository hooks")
    group_maintain.add_typer(group_maintain_hooks, name="hooks")
    group_maintain_rules = typer.Typer(no_args_is_help=False, help="inspect live custom rules")
    group_maintain.add_typer(group_maintain_rules, name="rules")
    group_maintain_catalog = typer.Typer(no_args_is_help=False, help="maintain the source-derived public rule catalog")
    group_maintain.add_typer(group_maintain_catalog, name="catalog")
    group_maintain_cli_reference = typer.Typer(no_args_is_help=False, help="maintain the source-derived CLI reference")
    group_maintain.add_typer(group_maintain_cli_reference, name="cli-reference")

    @app.command("commit-message", help="enforce [(i/N) ][TICKET] type(scope)!: description with safe mechanical fixes")
    def command_commit_message(
        ctx: typer.Context,
        *,
        message_file: Annotated[
            Path,
            typer.Argument(help="Git commit-message file supplied by the commit-msg hook", metavar="COMMIT_MSG_FILE"),
        ],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="commit-message",
                message_file=message_file,
            )
        )

    @app.command(
        "squash-message",
        help="turn `gh pr view N --json author,body,commits` on stdin into the text for `gh pr merge N --squash --body-file`",
    )
    def command_squash_message(ctx: typer.Context) -> int:
        return handler(_Args(dest=_command_root(ctx), cmd="squash-message"))

    @app.command("doctor", help="diagnose adoption health and optionally repair safe drift")
    def command_doctor(
        ctx: typer.Context,
        *,
        output_format: Annotated[
            _TextJsonFormat, typer.Option("--format", help="output format (default: text)")
        ] = _TextJsonFormat.TEXT,
        repair: Annotated[
            bool,
            typer.Option(
                "--repair",
                help="transactionally repair safe drift with the executing bundle, then re-diagnose",
            ),
        ] = False,
        no_install: Annotated[
            bool,
            typer.Option(
                "--no-install",
                help="with --repair, update configuration without installing dependencies or hooks",
            ),
        ] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="doctor",
                output_format=output_format.value,
                repair=repair,
                no_install=no_install,
            )
        )

    @app.command("setup", help="adopt or converge the repository in one idempotent operation")
    def command_setup(
        ctx: typer.Context,
        *,
        hooks: Annotated[
            _HookChoice | None,
            typer.Option("--hooks", help="hook manager (default: detect Lefthook, otherwise pre-commit)"),
        ] = None,
        python_dest: Annotated[
            str | None, typer.Option("--python-dest", help="the directory that owns pyproject.toml (default: detected)")
        ] = None,
        typescript_dest: Annotated[
            str | None,
            typer.Option(
                "--typescript-dest",
                help="the directory that owns the npm lockfile (default: detected); it receives oxlint.config.mts",
            ),
        ] = None,
        swift_dest: Annotated[
            str | None,
            typer.Option(
                "--swift-dest",
                help="the directory that owns one reviewed Swift project (default: mobile project detection)",
            ),
        ] = None,
        kotlin_dest: Annotated[
            str | None,
            typer.Option(
                "--kotlin-dest", help="the directory that owns one reviewed Android/KMP project (default: detected)"
            ),
        ] = None,
        dry_run: Annotated[bool, typer.Option("--dry-run", help="print the complete plan without writing")] = False,
        force: Annotated[
            bool,
            typer.Option("--force", help="replace conflicting generated lint configuration after review"),
        ] = False,
        profile: Annotated[_ProfileChoice | None, typer.Option("--profile", hidden=True)] = None,
        no_install: Annotated[
            bool,
            typer.Option("--no-install", help="write wiring without installing dependencies or hooks"),
        ] = False,
        tools_only: Annotated[
            bool,
            typer.Option("--tools-only", help="install and attest pinned native tools for an adopted repository"),
        ] = False,
        commit_policy_only: Annotated[
            bool,
            typer.Option(
                "--commit-policy-only",
                help="adopt only commit-message and PR-history policy without changing language tooling",
            ),
        ] = False,
        only: Annotated[
            list[_ConfigChoice] | None, typer.Option("--config", help="select one config explicitly (repeatable)")
        ] = None,
        enable_repository_rule: Annotated[
            list[str] | None,
            typer.Option(
                "--enable-repository-rule",
                help=(
                    "explicitly enable one reviewed, installed error-stage repository rule (repeatable); "
                    "preserve existing rules and capped exceptions"
                ),
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="setup",
                hooks=hooks.value if hooks is not None else None,
                python_dest=python_dest if python_dest is not None else None,
                typescript_dest=typescript_dest if typescript_dest is not None else None,
                swift_dest=swift_dest if swift_dest is not None else None,
                kotlin_dest=kotlin_dest if kotlin_dest is not None else None,
                dry_run=dry_run,
                force=force,
                profile=profile.value if profile is not None else None,
                no_install=no_install,
                tools_only=tools_only,
                commit_policy_only=commit_policy_only,
                only=[item.value for item in only] if only is not None else [],
                enable_repository_rules=enable_repository_rule or [],
            )
        )

    @app.command("analyze", help="emit canonical diagnostics, including prepared DevOps artifacts")
    def command_analyze(
        ctx: typer.Context,
        *,
        external: Annotated[bool, typer.Option("--external", help="run pinned upstream analyzers")] = False,
        staged: Annotated[
            bool,
            typer.Option(
                "--staged",
                help="run the built-in rules on staged files, with the baseline scope of `check --staged`",
            ),
        ] = False,
        prepared_only: Annotated[
            bool,
            typer.Option(
                "--prepared-only", help="validate prepared artifacts; source analysis stays in the CI source gate"
            ),
        ] = False,
        trust_repository_code: Annotated[
            bool,
            typer.Option("--trust-repository-code", help="allow native validation that may execute repository code"),
        ] = False,
        prepared_devops: Annotated[
            list[Path] | None, typer.Option("--prepared-devops", help="data-only preparation receipt (repeatable)")
        ] = None,
        prepared_target: Annotated[
            list[str] | None, typer.Option("--prepared-target", help="select an exact declared target (repeatable)")
        ] = None,
        output_format: Annotated[_DiagnosticFormat, typer.Option("--format")] = _DiagnosticFormat.TEXT,
        output: Annotated[Path | None, typer.Option("--output")] = None,
        files: Annotated[list[str] | None, typer.Argument(help="selected source paths")] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="analyze",
                external=external,
                staged=staged,
                prepared_only=prepared_only,
                trust="trusted" if trust_repository_code else "safe",
                prepared_devops=prepared_devops or [],
                prepared_targets=prepared_target or [],
                output_format=output_format.value,
                output=output,
                files=files or [],
            )
        )

    @app.command("check", help="run the complete quality gate or check selected paths or custom rules")
    def command_check(
        ctx: typer.Context,
        *,
        trust_repository_code: Annotated[
            bool,
            typer.Option(
                "--trust-repository-code",
                help="allow executable repository Oxlint, oxfmt and Doctor configuration (generated hooks and CI set this explicitly)",
            ),
        ] = False,
        jobs: Annotated[
            int,
            typer.Option(
                "--jobs", min=1, max=2, help="overlap native and external analysis (default: 2; 1 for serial debugging)"
            ),
        ] = 2,
        skip_python_type_check: Annotated[
            bool,
            typer.Option(
                "--skip-python-type-check",
                help="leave BasedPyright to the repository's own required CI; configs stay managed",
            ),
        ] = False,
        skip_typescript: Annotated[
            bool,
            typer.Option(
                "--skip-typescript",
                help=(
                    "leave Oxlint, oxfmt and the tsrs type check to the repository's own required CI; "
                    "configs stay managed and React Doctor still runs"
                ),
            ),
        ] = False,
        skip_eslint: Annotated[bool, typer.Option("--skip-eslint", hidden=True)] = False,
        staged: Annotated[
            bool,
            typer.Option(
                "--staged",
                help="run the complete gate on staged files; optional paths narrow the staged selection",
            ),
        ] = False,
        fix: Annotated[
            bool,
            typer.Option("--fix", help="apply safe fixes before checking; staged edits remain unstaged for review"),
        ] = False,
        tools_only: Annotated[
            bool,
            typer.Option(
                "--tools-only",
                help="only test that the tools this check needs are installed; exits 69 and lists them when one is missing",
            ),
        ] = False,
        selected_rules: Annotated[
            list[RuleSelector] | None,
            typer.Option(
                "--rule", parser=_parse_rule_selector, help="check only this custom ENGINE:ID rule (repeatable)"
            ),
        ] = None,
        output_format: Annotated[_DiagnosticFormat, typer.Option("--format")] = _DiagnosticFormat.TEXT,
        output: Annotated[Path | None, typer.Option("--output", help="write JSON or SARIF atomically to PATH")] = None,
        max_annotations_per_level: Annotated[int, typer.Option("--max-annotations-per-level", min=0, max=10)] = 10,
        files: Annotated[
            list[str] | None, typer.Argument(help="selected paths; when omitted, check the complete repository")
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="check",
                jobs=jobs,
                python_type_check=not skip_python_type_check,
                typescript=not (skip_typescript or skip_eslint),
                trust_repository_code=trust_repository_code,
                staged=staged,
                fix=fix,
                tools_only=tools_only,
                selected_rules=selected_rules if selected_rules is not None else [],
                output_format=output_format.value,
                output=output if output is not None else None,
                max_annotations_per_level=max_annotations_per_level,
                files=files if files is not None else [],
            )
        )

    @app.command(
        "web-security",
        help="check declared HTTPS deployment policies; violations exit 1, invalid input or execution exits 2",
    )
    def command_web_security(
        ctx: typer.Context,
        *,
        web_policy: Annotated[Path, typer.Argument(metavar="POLICY")],
    ) -> int:
        return handler(_Args(dest=_command_root(ctx), cmd="web-security", web_policy=web_policy))

    @app.command("validate-slack-automations", help="validate a versioned Slack automation catalog")
    def command_validate_slack_automations(
        ctx: typer.Context,
        *,
        slack_catalog: Annotated[Path, typer.Argument(metavar="PATH")],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="validate-slack-automations",
                slack_catalog=slack_catalog,
            )
        )

    @app.command("observe", help="report warning-stage findings with exit 0; invalid input or execution still exits 2")
    def command_observe(
        ctx: typer.Context,
        *,
        selected_rules: Annotated[
            list[RuleSelector] | None,
            typer.Option("--rule", parser=_parse_rule_selector, help="canonical ENGINE:ID selector (repeatable)"),
        ] = None,
        test_value: Annotated[
            bool, typer.Option("--test-value", help="report curated test-oracle and redundancy advisories")
        ] = False,
        pytest_coverage: Annotated[
            Path | None, typer.Option("--pytest-coverage", help="read a pytest-cov branch data file with test contexts")
        ] = None,
        coverage_source: Annotated[
            Path | None, typer.Option("--coverage-source", help="compare arcs in this repository-relative source file")
        ] = None,
        coverage_source_text: Annotated[
            Path | None,
            typer.Option("--coverage-source-text", help="read the UTF-8 source text compiled by a custom loader"),
        ] = None,
        pytest_root: Annotated[
            Path | None,
            typer.Option("--pytest-root", help="root of the recorded pytest test paths, relative to the repository"),
        ] = None,
        base: Annotated[
            str | None, typer.Option("--base", help="observe existing paths changed from this Git base")
        ] = None,
        output_format: Annotated[_DiagnosticFormat, typer.Option("--format")] = _DiagnosticFormat.TEXT,
        output: Annotated[Path | None, typer.Option("--output")] = None,
        trust_repository_code: Annotated[
            bool,
            typer.Option("--trust-repository-code", help="allow repository Oxlint and oxfmt configuration to execute"),
        ] = False,
        max_annotations_per_level: Annotated[int, typer.Option("--max-annotations-per-level")] = 10,
        files: Annotated[
            list[str] | None, typer.Argument(help="selected paths; defaults to adopted verification paths")
        ] = None,
    ) -> int:
        coverage = (
            _PytestCoverageArguments(pytest_coverage, coverage_source, pytest_root, coverage_source_text)
            if any(path is not None for path in (pytest_coverage, coverage_source, pytest_root, coverage_source_text))
            else None
        )
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="observe",
                selected_rules=selected_rules or [],
                test_value=test_value,
                observation_base=base,
                pytest_coverage=coverage,
                output_format=output_format.value,
                output=output if output is not None else None,
                trust_repository_code=trust_repository_code,
                max_annotations_per_level=max_annotations_per_level,
                files=files if files is not None else [],
            )
        )

    @app.command("fix", help="apply safe formatting and lint fixes")
    def command_fix(
        ctx: typer.Context,
        *,
        staged: Annotated[bool, typer.Option("--staged", help="fix only files staged in Git")] = False,
        files: Annotated[
            list[str] | None, typer.Argument(help="selected paths; when omitted, fix the complete repository")
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="fix",
                staged=staged,
                files=files if files is not None else [],
            )
        )

    @app.command("update", help="upgrade to the latest published coherent Standards bundle")
    def command_update(
        ctx: typer.Context,
        *,
        check: Annotated[
            bool, typer.Option("--check", help="preview without writing; exit 1 when changes exist")
        ] = False,
        offline: Annotated[
            bool,
            typer.Option(
                "--offline",
                help="reconverge the executing bundle and skip every network-dependent install; does not resolve latest",
            ),
        ] = False,
        target_version: Annotated[
            str | None,
            typer.Option(
                "--to", help="resolve and apply exactly this immutable coherent bundle version", metavar="VERSION"
            ),
        ] = None,
        no_install: Annotated[bool, typer.Option("--no-install", help="do not install dependencies or hooks")] = False,
        preserve_baselines: Annotated[
            bool, typer.Option("--preserve-baselines", help="refuse baseline and suppression migrations before writing")
        ] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="update",
                check=check,
                offline=offline,
                target_version=target_version if target_version is not None else None,
                no_install=no_install,
                preserve_baselines=preserve_baselines,
            )
        )

    @group_baseline.command("init", help="record the first diagnostic baseline")
    def command_baseline_init(
        ctx: typer.Context,
        *,
        jobs: Annotated[int, typer.Option("--jobs", min=1, max=2, help="overlap independent baseline scans")] = 1,
        output: Annotated[
            Path | None, typer.Option("--output", help="baseline JSON (default: diagnostic-baseline.json)")
        ] = None,
        trust_repository_code: Annotated[
            bool,
            typer.Option("--trust-repository-code", help="run repository-local analyzers that execute project code"),
        ] = False,
        files: Annotated[
            list[str] | None, typer.Argument(help="paths to analyze (default: the whole repository)")
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="baseline",
                baseline_cmd="init",
                jobs=jobs,
                output=output if output is not None else None,
                trust_repository_code=trust_repository_code,
                files=files if files is not None else [],
            )
        )

    @group_baseline.command("update", help="re-record the diagnostic baseline after reviewed cleanup")
    def command_baseline_update(
        ctx: typer.Context,
        *,
        jobs: Annotated[int, typer.Option("--jobs", min=1, max=2, help="overlap independent baseline scans")] = 1,
        output: Annotated[
            Path | None, typer.Option("--output", help="baseline JSON (default: diagnostic-baseline.json)")
        ] = None,
        budget: Annotated[
            Path | None,
            typer.Option(
                "--budget",
                help="cap refreshed fingerprints and counts at this existing baseline; new findings stay active",
            ),
        ] = None,
        trust_repository_code: Annotated[
            bool,
            typer.Option("--trust-repository-code", help="run repository-local analyzers that execute project code"),
        ] = False,
        baseline_rules: Annotated[
            list[str] | None,
            typer.Option(
                "--rule",
                help="replace debt only for this newly promoted rule (repeatable; source:RULE is also accepted)",
            ),
        ] = None,
        files: Annotated[
            list[str] | None,
            typer.Argument(
                help="paths to analyze; only their baseline rows are replaced (default: the whole repository)"
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="baseline",
                baseline_cmd="update",
                baseline_budget=budget,
                jobs=jobs,
                output=output if output is not None else None,
                trust_repository_code=trust_repository_code,
                baseline_rules=_canonical_baseline_rules(baseline_rules or []),
                files=files if files is not None else [],
            )
        )

    @group_baseline.command("fix", help="apply one native safe autofix and prune the resolved baseline findings")
    def command_baseline_fix(
        ctx: typer.Context,
        *,
        rule: Annotated[str, typer.Option("--rule", help="qualified native rule selector")],
        files: Annotated[list[str], typer.Argument(help="files or directories to fix")],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="baseline-fix",
                baseline_rules=[rule],
                files=files,
            )
        )

    @group_baseline.command(
        "repository",
        help="match .repo-standards/baseline.json to the staged manifest and drop resolved findings; accepts no new one",
    )
    def command_baseline_repository(ctx: typer.Context) -> int:
        return handler(_Args(dest=_command_root(ctx), cmd="baseline-repository"))

    @group_baseline.command("show", help="count the recorded findings for a path or rule without scanning or writing")
    def command_baseline_show(
        ctx: typer.Context,
        *,
        rules: Annotated[
            list[str] | None,
            typer.Option("--rule", help="rule code, name or source:RULE (repeatable; default: every rule)"),
        ] = None,
        output_format: Annotated[
            _TextJsonFormat, typer.Option("--format", help="output format (default: text); json lists every row")
        ] = _TextJsonFormat.TEXT,
        paths: Annotated[
            list[str] | None,
            typer.Argument(help="repository-relative files or directories (default: the whole repository)"),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="baseline-show",
                baseline_rules=_canonical_baseline_rules(rules or []),
                files=paths if paths is not None else [],
                output_format=output_format.value,
            )
        )

    @group_ratchet.command("init", help="create the first suppression budget")
    def command_ratchet_init(
        ctx: typer.Context,
        *,
        baseline: Annotated[
            Path | None, typer.Option("--baseline", help="budget JSON (default: suppression-baseline.json)")
        ] = None,
        package: Annotated[list[str] | None, typer.Option("--package", help="Python package root (repeatable)")] = None,
        exclude_subtree: Annotated[
            list[str] | None,
            typer.Option(
                "--exclude-subtree", help="generated or vendored subtree to persistently exclude (repeatable)"
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="ratchet",
                ratchet_cmd="init",
                baseline=baseline if baseline is not None else None,
                package=package if package is not None else [],
                exclude_subtree=exclude_subtree if exclude_subtree is not None else [],
            )
        )

    @group_ratchet.command("check", help="fail when suppression debt grows")
    def command_ratchet_check(
        ctx: typer.Context,
        *,
        baseline: Annotated[
            Path | None, typer.Option("--baseline", help="budget JSON (default: suppression-baseline.json)")
        ] = None,
        package: Annotated[list[str] | None, typer.Option("--package", help="Python package root (repeatable)")] = None,
        exclude_subtree: Annotated[
            list[str] | None,
            typer.Option(
                "--exclude-subtree", help="generated or vendored subtree to persistently exclude (repeatable)"
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="ratchet",
                ratchet_cmd="check",
                baseline=baseline if baseline is not None else None,
                package=package if package is not None else [],
                exclude_subtree=exclude_subtree if exclude_subtree is not None else [],
            )
        )

    @group_ratchet.command("status", help="show current suppression debt and available reductions")
    def command_ratchet_status(
        ctx: typer.Context,
        *,
        baseline: Annotated[
            Path | None, typer.Option("--baseline", help="budget JSON (default: suppression-baseline.json)")
        ] = None,
        package: Annotated[list[str] | None, typer.Option("--package", help="Python package root (repeatable)")] = None,
        exclude_subtree: Annotated[
            list[str] | None,
            typer.Option(
                "--exclude-subtree", help="generated or vendored subtree to persistently exclude (repeatable)"
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="ratchet",
                ratchet_cmd="status",
                baseline=baseline if baseline is not None else None,
                package=package if package is not None else [],
                exclude_subtree=exclude_subtree if exclude_subtree is not None else [],
            )
        )

    @group_ratchet.command("update", help="lock in reviewed suppression-budget changes")
    def command_ratchet_update(
        ctx: typer.Context,
        *,
        baseline: Annotated[
            Path | None, typer.Option("--baseline", help="budget JSON (default: suppression-baseline.json)")
        ] = None,
        package: Annotated[list[str] | None, typer.Option("--package", help="Python package root (repeatable)")] = None,
        exclude_subtree: Annotated[
            list[str] | None,
            typer.Option(
                "--exclude-subtree", help="generated or vendored subtree to persistently exclude (repeatable)"
            ),
        ] = None,
        allow_increase: Annotated[
            bool, typer.Option("--allow-increase", help="permit a reviewed increase in suppression debt")
        ] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="ratchet",
                ratchet_cmd="update",
                baseline=baseline if baseline is not None else None,
                package=package if package is not None else [],
                exclude_subtree=exclude_subtree if exclude_subtree is not None else [],
                allow_increase=allow_increase,
            )
        )

    @group_exclude.command("list", help="list the denylist, or only what applies to one path")
    def command_exclude_list(
        ctx: typer.Context,
        *,
        path: Annotated[
            str | None, typer.Argument(help="repository-relative file (default: list every path and rule entry)")
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="exclude",
                exclude_cmd="list",
                files=[] if path is None else [path],
            )
        )

    @group_exclude.command("add", help="add one exact denylist entry")
    def command_exclude_add(
        ctx: typer.Context,
        *,
        exclude_kind: Annotated[_ExcludeKind, typer.Argument(metavar="{path,rule}")],
        value: Annotated[str, typer.Argument(help="repository-relative glob or canonical engine:rule selector")],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="exclude",
                exclude_cmd="add",
                exclude_kind=exclude_kind,
                value=value,
            )
        )

    @group_exclude.command("remove", help="remove one exact denylist entry")
    def command_exclude_remove(
        ctx: typer.Context,
        *,
        exclude_kind: Annotated[_ExcludeKind, typer.Argument(metavar="{path,rule}")],
        value: Annotated[str, typer.Argument(help="repository-relative glob or canonical engine:rule selector")],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="exclude",
                exclude_cmd="remove",
                exclude_kind=exclude_kind,
                value=value,
            )
        )

    @group_show.command("state", help="print detected adoption state as JSON")
    def command_show_state(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="show",
                show_cmd="state",
            )
        )

    @group_show.command("configs", help="list bundled configurations")
    def command_show_configs(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="show",
                show_cmd="configs",
            )
        )

    @group_show.command("config", help="print one bundled configuration path")
    def command_show_config(
        ctx: typer.Context,
        *,
        name: Annotated[_ConfigChoice, typer.Argument()],
        profile: Annotated[_ProfileChoice, typer.Option("--profile", hidden=True)] = _ProfileChoice.STANDARD,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="show",
                show_cmd="config",
                name=name.value,
                profile=profile.value,
            )
        )

    @group_show.command("peers", help="show tested TypeScript toolchain peer dependencies and install command")
    def command_show_peers(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="show",
                show_cmd="peers",
            )
        )

    @group_show.command("rules", help="print the machine-readable custom-rule inventory")
    def command_show_rules(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="show",
                show_cmd="rules",
            )
        )

    @group_show.command("ci", help="print a complete versioned GitHub Actions standards workflow")
    def command_show_ci(
        ctx: typer.Context,
        *,
        output: Annotated[
            Path | None, typer.Option("--output", help="write a managed workflow inside the repository")
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="show",
                show_cmd="ci",
                output=output if output is not None else None,
            )
        )

    @group_maintain.command("setup", help="install every standards development environment and repository hook")
    def command_maintain_setup(
        ctx: typer.Context,
        *,
        check: Annotated[
            bool, typer.Option("--check", help="print the deterministic setup plan without executing it")
        ] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="setup",
                check=check,
            )
        )

    @group_maintain_release.command("check-tag", help="require a release tag to match its package manifest")
    def command_maintain_release_check_tag(
        ctx: typer.Context,
        *,
        tag: Annotated[str, typer.Argument()],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="check-tag",
                tag=tag,
            )
        )

    @group_maintain_release.command("verify-tags", help="verify all manifest release tags on origin")
    def command_maintain_release_verify_tags(
        ctx: typer.Context,
        *,
        release_commit: Annotated[
            str | None,
            typer.Option(
                "--commit",
                help="also require existing tags to match this publishing commit or an unchanged package tree",
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="verify-tags",
                release_commit=release_commit or "",
            )
        )

    @group_maintain_release.command("create-tags", help="create and push manifest release tags")
    def command_maintain_release_create_tags(
        ctx: typer.Context,
        *,
        release_targets: Annotated[list[_ReleaseTargetChoice], typer.Argument()],
        release_commit: Annotated[str, typer.Option("--commit", help="exact commit that was published")],
        attempts: Annotated[int, typer.Option("--attempts")] = 6,
        delay_seconds: Annotated[float, typer.Option("--delay-seconds")] = 10.0,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="create-tags",
                release_targets=[item.value for item in release_targets],
                release_commit=release_commit,
                attempts=attempts,
                delay_seconds=timedelta(seconds=delay_seconds),
            )
        )

    @group_maintain_release.command("changes", help="emit package version changes between Git revisions")
    def command_maintain_release_changes(
        ctx: typer.Context,
        *,
        before: Annotated[str, typer.Option("--before")],
        after: Annotated[str, typer.Option("--after")],
        github_output: Annotated[Path, typer.Option("--github-output")],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="changes",
                before=before,
                after=after,
                github_output=github_output,
            )
        )

    @group_maintain_release.command("causality", help="report publishable package changes awaiting the release stamp")
    def command_maintain_release_causality(
        ctx: typer.Context,
        *,
        before: Annotated[str, typer.Option("--before")],
        after: Annotated[str, typer.Option("--after")],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="causality",
                before=before,
                after=after,
            )
        )

    @group_maintain_release.command("lock-age", help="enforce npm lockfile minimum release age")
    def command_maintain_release_lock_age(
        ctx: typer.Context,
        *,
        lockfile: Annotated[Path, typer.Argument()],
        minimum_age: Annotated[int | None, typer.Option("--minimum-days")] = None,
        release_exclude: Annotated[list[str] | None, typer.Option("--exclude")] = None,
        release_exclude_file: Annotated[
            list[Path] | None,
            typer.Option("--exclude-file", help="line-oriented exact package@version exceptions (repeatable)"),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="lock-age",
                lockfile=lockfile,
                minimum_age=timedelta(days=minimum_age) if minimum_age is not None else None,
                release_exclude=release_exclude if release_exclude is not None else [],
                release_exclude_file=release_exclude_file if release_exclude_file is not None else [],
            )
        )

    @group_maintain_release.command("typescript", help="check, pack, or publish the TypeScript package")
    def command_maintain_release_typescript(
        ctx: typer.Context,
        *,
        release_mode: Annotated[_TypescriptReleaseMode, typer.Argument()],
        output: Annotated[Path | None, typer.Option("--output", help="artifact directory (required for pack)")] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="typescript",
                release_mode=release_mode,
                output=output if output is not None else None,
            )
        )

    @group_maintain_release.command("verify-wheel", help="require non-empty license text in built Python wheels")
    def command_maintain_release_verify_wheel(
        ctx: typer.Context,
        *,
        wheels: Annotated[list[Path], typer.Argument()],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="verify-wheel",
                wheels=wheels,
            )
        )

    @group_maintain_release.command("status", help="show release stages and queue time for an exact revision")
    def command_maintain_release_status(
        ctx: typer.Context,
        *,
        release_commit: Annotated[str, typer.Option("--commit")] = "HEAD",
        output_format: Annotated[_JsonTextFormat, typer.Option("--format")] = _JsonTextFormat.TEXT,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="status",
                release_commit=release_commit,
                output_format=output_format.value,
            )
        )

    @group_maintain_release.command(
        "verify-publications", help="wait for every exact sibling publication required by Standards"
    )
    def command_maintain_release_verify_publications(
        ctx: typer.Context,
        *,
        attempts: Annotated[int, typer.Option("--attempts")] = 6,
        delay_seconds: Annotated[float, typer.Option("--delay-seconds")] = 10.0,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="verify-publications",
                attempts=attempts,
                delay_seconds=timedelta(seconds=delay_seconds),
            )
        )

    @group_maintain_release.command("publish", help="build and publish one package through its native client")
    def command_maintain_release_publish(
        ctx: typer.Context,
        *,
        release_target: Annotated[_ReleaseTargetChoice, typer.Argument()],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="release",
                release_cmd="publish",
                release_target=release_target,
            )
        )

    @group_maintain.command("check", help="run repository policy gates")
    def command_maintain_check(
        ctx: typer.Context,
        *,
        repo_only: Annotated[list[_RepositoryCheck] | None, typer.Option("--only")] = None,
        commits: Annotated[
            str | None, typer.Option("--commits", help="also inspect commit messages in this revision range")
        ] = None,
        policy_dest: Annotated[
            str | None, typer.Option("--policy-root", help="trusted repository policy root (default: --root)")
        ] = None,
        private_refs_file: Annotated[
            str | None,
            typer.Option("--private-refs-file", help="private-reference TOML outside the scanned repository"),
        ] = None,
        text_files: Annotated[
            list[str] | None,
            typer.Option("--text-file", help="extra text file to scan for private references"),
        ] = None,
        quiet: Annotated[bool, typer.Option("--quiet", help="hide finding details")] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="check",
                repo_only=[item.value for item in repo_only] if repo_only is not None else [],
                commits=commits if commits is not None else None,
                policy_dest=policy_dest if policy_dest is not None else None,
                private_refs_file=private_refs_file if private_refs_file is not None else None,
                text_files=list(text_files) if text_files is not None else [],
                quiet=quiet,
            )
        )

    @group_maintain.command("sync-ledger", help="synchronize the rule compatibility ledger")
    def command_maintain_sync_ledger(
        ctx: typer.Context,
        *,
        check: Annotated[bool, typer.Option("--check", help="report drift without writing")] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="sync-ledger",
                check=check,
            )
        )

    @group_maintain_docs.command("check", help="")
    def command_maintain_docs_check(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="docs",
                docs_cmd="check",
            )
        )

    @group_maintain_docs.command("sync", help="")
    def command_maintain_docs_sync(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="docs",
                docs_cmd="sync",
            )
        )

    @group_maintain.command("comment-corpus", help="extract comments for calibration")
    def command_maintain_comment_corpus(
        ctx: typer.Context,
        *,
        roots: Annotated[list[Path], typer.Argument()],
        include_text: Annotated[
            Path | None,
            typer.Option(
                "--include-text",
                help="write sensitive comment text to a new owner-readable file",
                metavar="PRIVATE_JSONL",
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="comment-corpus",
                roots=roots,
                include_text=include_text if include_text is not None else None,
            )
        )

    @group_maintain_hooks.command("install", help="install Lefthook")
    def command_maintain_hooks_install(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="hooks",
                hooks_cmd="install",
            )
        )

    @group_maintain_rules.command("manifest", help="print the shipped rule inventory")
    def command_maintain_rules_manifest(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="manifest",
            )
        )

    @group_maintain_rules.command("check", help="verify the shipped rule inventory matches live registries")
    def command_maintain_rules_check(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="check",
            )
        )

    @group_maintain_rules.command("sync", help="update the shipped rule inventory from live registries")
    def command_maintain_rules_sync(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="sync",
            )
        )

    @group_maintain_rules.command("new", help="plan or create author-owned rule and test skeletons")
    def command_maintain_rules_new(
        ctx: typer.Context,
        *,
        selector: Annotated[
            RuleSelector, typer.Argument(parser=_parse_rule_selector, help="canonical ENGINE:ID selector")
        ],
        rule_category: Annotated[_RuleCategoryChoice, typer.Option("--category")],
        rule_summary: Annotated[str, typer.Option("--summary")],
        apply_rule: Annotated[bool, typer.Option("--apply", help="create the planned files")] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="new",
                selector=selector,
                rule_category=rule_category,
                rule_summary=rule_summary,
                apply_rule=apply_rule,
            )
        )

    @group_maintain_rules.command("stage-warning", help="prepare one registered rule for warning-first publication")
    def command_maintain_rules_stage_warning(
        ctx: typer.Context,
        *,
        selector: Annotated[
            RuleSelector, typer.Argument(parser=_parse_rule_selector, help="canonical ENGINE:ID selector")
        ],
        check: Annotated[bool, typer.Option("--check", help="report required staging without writing")] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="stage-warning",
                selector=selector,
                check=check,
            )
        )

    @group_maintain_rules.command("promote-error", help="promote one warning-staged rule to blocking error severity")
    def command_maintain_rules_promote_error(
        ctx: typer.Context,
        *,
        selector: Annotated[
            RuleSelector, typer.Argument(parser=_parse_rule_selector, help="canonical ENGINE:ID selector")
        ],
        check: Annotated[bool, typer.Option("--check", help="report required promotion without writing")] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="promote-error",
                selector=selector,
                check=check,
            )
        )

    @group_maintain_rules.command(
        "prepare", help="validate and prepare one registered rule for warning-first publication"
    )
    def command_maintain_rules_prepare(
        ctx: typer.Context,
        *,
        selector: Annotated[
            RuleSelector, typer.Argument(parser=_parse_rule_selector, help="canonical ENGINE:ID selector")
        ],
        check: Annotated[bool, typer.Option("--check", help="report required preparation without writing")] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="prepare",
                selector=selector,
                check=check,
            )
        )

    @group_maintain_rules.command("verify", help="validate one registered rule's authored files and public examples")
    def command_maintain_rules_verify(
        ctx: typer.Context,
        *,
        selector: Annotated[
            RuleSelector, typer.Argument(parser=_parse_rule_selector, help="canonical ENGINE:ID selector")
        ],
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="verify",
                selector=selector,
            )
        )

    @group_maintain_rules.command("bench", help="measure native Python analysis with diagnostic and source digests")
    def command_maintain_rules_bench(
        ctx: typer.Context,
        files: Annotated[list[str], typer.Argument(help="Python files or directories")],
        *,
        repeats: Annotated[int, typer.Option(min=1)] = 5,
        selected_rules: Annotated[
            list[RuleSelector] | None,
            typer.Option(
                "--rule", parser=_parse_rule_selector, help="python:ID selector; defaults to all Python rules"
            ),
        ] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="bench",
                files=files,
                repeats=repeats,
                selected_rules=selected_rules or [],
            )
        )

    @group_maintain_rules.command("changes", help="compare rule inventory and policy between two Git revisions")
    def command_maintain_rules_changes(
        ctx: typer.Context,
        *,
        before: Annotated[str, typer.Option("--before")],
        after: Annotated[str, typer.Option("--after")],
        output_format: Annotated[_JsonTextFormat, typer.Option("--format")] = _JsonTextFormat.JSON,
        required_added_level: Annotated[
            _RequiredAddedLevel | None,
            typer.Option("--require-added-level", help="fail when an added rule does not start at this level"),
        ] = None,
        warn_error_level_changes: Annotated[
            bool,
            typer.Option(
                "--warn-error-level-changes",
                help="emit non-blocking rollout warnings when existing error-level rules change behavior or policy",
            ),
        ] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="changes",
                before=before,
                after=after,
                output_format=output_format.value,
                required_added_level=required_added_level.value if required_added_level is not None else None,
                warn_error_level_changes=warn_error_level_changes,
            )
        )

    @group_maintain_rules.command(
        "evaluate", help="calibrate selected custom rules; findings exit 1 and invalid input or execution exits 2"
    )
    def command_maintain_rules_evaluate(
        ctx: typer.Context,
        *,
        selected_rules: Annotated[
            list[RuleSelector],
            typer.Option("--rule", parser=_parse_rule_selector, help="canonical ENGINE:ID selector (repeatable)"),
        ],
        corpus_manifest: Annotated[
            Path | None,
            typer.Option(
                "--corpus-manifest", help="evaluate immutable repositories declared by a public corpus manifest"
            ),
        ] = None,
        private_overlay: Annotated[
            Path | None,
            typer.Option(
                "--private-overlay", help="merge an owner-readable private corpus overlay (requires --corpus-manifest)"
            ),
        ] = None,
        evaluation_scope: Annotated[
            _EvaluationScope,
            typer.Option(
                "--scope", help="corpus ignores baselines/rule exclusions; effective applies adopted repository policy"
            ),
        ] = _EvaluationScope.CORPUS,
        output_format: Annotated[_JsonTextFormat, typer.Option("--format")] = _JsonTextFormat.JSON,
        output: Annotated[Path | None, typer.Option("--output")] = None,
        trust_repository_code: Annotated[
            bool,
            typer.Option(
                "--trust-repository-code", help="allow executable repository Oxlint, oxfmt and Doctor configuration"
            ),
        ] = False,
        files: Annotated[list[str] | None, typer.Argument()] = None,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="rules",
                rules_cmd="evaluate",
                selected_rules=selected_rules,
                corpus_manifest=corpus_manifest if corpus_manifest is not None else None,
                private_overlay=private_overlay if private_overlay is not None else None,
                evaluation_scope=evaluation_scope,
                output_format=output_format.value,
                output=output if output is not None else None,
                trust_repository_code=trust_repository_code,
                files=files if files is not None else [],
            )
        )

    @group_maintain_catalog.command("check", help="verify the public catalog matches every live rule")
    def command_maintain_catalog_check(
        ctx: typer.Context,
        *,
        typescript_built: Annotated[
            bool,
            typer.Option("--typescript-built", help="reuse the TypeScript build completed by this verification run"),
        ] = False,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="catalog",
                catalog_cmd="check",
                typescript_built=typescript_built,
            )
        )

    @group_maintain_catalog.command("sync", help="update the public catalog from source-owned rule metadata")
    def command_maintain_catalog_sync(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="catalog",
                catalog_cmd="sync",
            )
        )

    @group_maintain_cli_reference.command("check", help="verify the shipped reference matches the parser graph")
    def command_maintain_cli_reference_check(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="cli-reference",
                reference_cmd="check",
            )
        )

    @group_maintain_cli_reference.command("sync", help="update the shipped reference from the parser graph")
    def command_maintain_cli_reference_sync(
        ctx: typer.Context,
    ) -> int:
        return handler(
            _Args(
                dest=_command_root(ctx),
                cmd="maintain",
                repo_cmd="cli-reference",
                reference_cmd="sync",
            )
        )

    return app


def _command_root(ctx: typer.Context) -> str:
    value = ctx.find_object(str)
    if not isinstance(value, str):
        msg = "CLI root context is missing"
        raise TypeError(msg)
    return value


def _cmd_repo(args: _Args) -> int:
    try:
        return _run_repo(args)
    except (OSError, RuntimeError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _run_repo(args: _Args) -> int:
    if args.repo_cmd == "setup":
        return _run_repo_setup(args)
    if args.repo_cmd == "release":
        return _run_repo_release(args)
    if args.repo_cmd == "check":
        return _run_repo_check(args)
    if args.repo_cmd == "sync-ledger":
        return _run_repo_sync_ledger(args)
    if args.repo_cmd == "docs":
        return _run_repo_docs(args)
    if args.repo_cmd == "comment-corpus":
        return _run_repo_comment_corpus(args)
    if args.repo_cmd == "hooks" and args.hooks_cmd == "install":
        return _run_repo_hooks(args)
    if args.repo_cmd == "rules":
        return _run_repo_rules(args)
    if args.repo_cmd == "catalog":
        return _run_repo_catalog(args)
    if args.repo_cmd == "cli-reference":
        return _run_repo_cli_reference(args)
    return 2


def _run_repo_setup(args: _Args) -> int:
    from sarj_standards.libs.setup import apply_setup, plan_setup  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.setup only when this selected operation executes.

    plan = plan_setup(_resolve_dest(args.dest))
    if args.check:
        if plan.install_hooks:
            print(f"would install: Lefthook repository hooks  (in {plan.root})")
        for command in plan.commands:
            print(f"would run: {shlex.join(command.argv)}  (in {command.cwd})")
        return 0
    return apply_setup(plan)


def _run_repo_release(args: _Args) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    root = _resolve_dest(args.dest)
    if args.release_cmd == "status":
        from sarj_standards.libs.release.status import print_release_status  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.release.status only when this selected operation executes.

        return print_release_status(root, commit=args.release_commit, output_format=args.output_format)
    if args.release_cmd == "check-tag":
        validated = release.validate_release_tag(args.tag, root)
        print(f"{validated.tag} exactly matches {validated.manifest}")
        return 0
    if args.release_cmd == "verify-tags":
        return _run_repo_release_verify_tags(args, root)
    if args.release_cmd == "create-tags":
        return _run_repo_release_create_tags(args, root)
    if args.release_cmd == "changes" and args.github_output is not None:
        return _run_repo_release_changes(args, root, args.github_output)
    if args.release_cmd == "causality":
        return _run_repo_release_causality(args, root)
    if args.release_cmd == "lock-age" and args.lockfile is not None:
        return _run_repo_release_lock_age(args, root, args.lockfile)
    if args.release_cmd == "typescript":
        return _run_repo_release_typescript(args, root)
    if args.release_cmd == "verify-wheel":
        for wheel in args.wheels:
            release.verify_python_wheel_license(wheel.resolve())
            print(f"verified wheel license: {wheel}")
        return 0
    if args.release_cmd == "verify-publications":
        from sarj_standards.libs.release import registry  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.release only when this selected operation executes.

        return registry.main(
            [
                "--root",
                str(root),
                "--attempts",
                str(args.attempts),
                "--delay-seconds",
                str(args.delay_seconds.total_seconds()),
            ]
        )
    if args.release_cmd == "publish":
        return _run_repo_release_publish(args, root)
    return 2


def _run_repo_check(args: _Args) -> int:
    from sarj_standards.libs.repository import repository  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    findings = repository.check(
        _resolve_dest(args.dest),
        selected=frozenset(args.repo_only),
        commits=args.commits,
        policy_root=_resolve_dest(args.policy_dest) if args.policy_dest else None,
        private_refs_path=Path(args.private_refs_file).resolve() if args.private_refs_file else None,
        text_files=tuple(Path(item) for item in args.text_files),
    )
    if args.quiet:
        print("repository policy failed" if findings else "repository policy ✓")
    else:
        print("\n".join(finding.render() for finding in findings) or "repository policy ✓")
    return 1 if findings else 0


def _run_repo_sync_ledger(args: _Args) -> int:
    from sarj_standards.libs.repository import rule_checkout, rule_maintenance  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    rule_checkout.ensure_current(
        _resolve_dest(args.dest), ("maintain", "sync-ledger", *(("--check",) if args.check else ())), all_engines=True
    )
    result = rule_maintenance.sync_ledger(_resolve_dest(args.dest), check=args.check)
    print(result.message)
    return result.status


def _run_repo_docs(args: _Args) -> int:
    from sarj_standards.libs.repository import docs  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    root = _resolve_dest(args.dest)
    if args.docs_cmd == "check":
        result = docs.check(root)
        for path in result.changed:
            print(f"drift: {path.relative_to(root)}")
        print("documentation is current" if not result.changed else "run `code-standards maintain docs sync`")
        return result.status
    result = docs.sync(root)
    for path in result.changed:
        print(f"wrote: {path.relative_to(root)}")
    return 0


def _run_repo_comment_corpus(args: _Args) -> int:
    from sarj_standards.libs.repository import comment_corpus  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    if args.include_text is not None:
        return comment_corpus.write_records(args.roots, args.include_text)
    return comment_corpus.emit_summary(args.roots, sys.stdout)


def _run_repo_hooks(args: _Args) -> int:
    from sarj_standards.libs.repository import hooks  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    return hooks.install(_resolve_dest(args.dest))


def _run_repo_rules(args: _Args) -> int:
    from sarj_standards.libs.repository import rule_checkout, rule_inventory_artifact  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    if args.selector is not None and args.rules_cmd in {"new", "verify", "prepare", "stage-warning", "promote-error"}:
        rule_checkout.ensure_current(
            _resolve_dest(args.dest),
            ("maintain", "rules", args.rules_cmd, str(args.selector)),
            engine=args.selector.engine,
            all_engines=args.rules_cmd in {"prepare", "stage-warning", "promote-error"},
        )
    if args.rules_cmd in {"sync", "check"}:
        rule_checkout.ensure_current(_resolve_dest(args.dest), ("maintain", "rules", args.rules_cmd), all_engines=True)
    if args.rules_cmd == "manifest":
        print(json.dumps(rule_inventory_artifact.load(), indent=2))
        return 0
    if args.rules_cmd == "changes":
        return _run_repo_rules_changes(args)
    if args.rules_cmd == "evaluate":
        return cmd_rule_evaluate(args)
    if args.rules_cmd == "bench":
        return _run_repo_rules_bench(args)
    if args.rules_cmd == "new":
        return _run_repo_rules_new(args)
    if args.rules_cmd == "verify":
        return _run_repo_rules_verify(args)
    if args.rules_cmd in {"stage-warning", "prepare", "promote-error"}:
        return _run_repo_rules_stage_warning(args)
    result = rule_inventory_artifact.sync(_resolve_dest(args.dest), check=args.rules_cmd == "check")
    print(result.message)
    return result.status


def _run_repo_rules_bench(args: _Args) -> int:
    from sarj_python_lint.benchmark import measure  # ruff: ignore[import-outside-top-level] -- benchmark-only dependency
    from sarj_python_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- benchmark selection

    for selector in args.selected_rules:
        if selector.engine.value != "python" or selector.rule_id not in REGISTRY:
            print(f"error: benchmark requires a registered python:ID selector: {selector}", file=sys.stderr)
            return 2
    root = _resolve_dest(args.dest)
    try:
        result = measure(
            [root / path for path in args.files],
            [selector.rule_id for selector in args.selected_rules] or None,
            repeats=args.repeats,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: benchmark failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(result), indent=2))
    return 0


def _run_repo_catalog(args: _Args) -> int:
    from sarj_standards.libs.repository import rule_catalog_artifact, rule_checkout  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    root = _resolve_dest(args.dest)
    rule_checkout.ensure_current(root, ("maintain", "catalog", args.catalog_cmd), all_engines=True)
    if args.typescript_built:
        projection = rule_catalog_artifact.typescript_specs(root, already_built=True)
        result = rule_catalog_artifact.sync(root, check=args.catalog_cmd == "check", typescript=projection)
    else:
        result = rule_catalog_artifact.sync(root, check=args.catalog_cmd == "check")
    print(result.message)
    return result.status


def _run_repo_cli_reference(args: _Args) -> int:
    from sarj_standards.libs.repository import cli_reference_artifact  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    result = cli_reference_artifact.sync(_resolve_dest(args.dest), build_app(), check=args.reference_cmd == "check")
    print(result.message)
    return result.status


def _run_repo_release_verify_tags(args: _Args, root: Path) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    missing = (
        release.verify_remote_release_tags(root, commit=args.release_commit)
        if args.release_commit
        else release.missing_remote_release_tags(root)
    )
    if missing:
        for tag_name in missing:
            print(f"missing release tag: {tag_name}")
        return 1
    print("all current package versions have release tags")
    return 0


def _run_repo_release_create_tags(args: _Args, root: Path) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    result = release.create_release_tags(
        root,
        tuple(args.release_targets),
        commit=args.release_commit,
        attempts=args.attempts,
        delay=args.delay_seconds,
    )
    for tag_name in result.existing:
        print(f"release tag already exists: {tag_name}")
    for tag_name in result.created:
        print(f"created release tag: {tag_name}")
    return 0


def _run_repo_release_changes(args: _Args, root: Path, github_output: Path) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    changed = release.pending_release_targets(root, before=args.before, after=args.after)
    with github_output.open("a", encoding="utf-8") as output:
        for target, value in changed.items():
            output.write(f"{target}={'true' if value else 'false'}\n")
    return 0


def _run_repo_release_causality(args: _Args, root: Path) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    report = release.check_release_causality(root, before=args.before, after=args.after)
    if report.violations:
        print("\n".join(violation.render() for violation in report.violations))
        return 1
    if report.awaiting_stamp:
        print("\n".join(pending.render() for pending in report.awaiting_stamp))
    changed = ", ".join(report.changed_targets) or "none"
    print(f"release causality ✓ (publishable targets changed: {changed})")
    return 0


def _run_repo_release_lock_age(args: _Args, root: Path, lockfile: Path) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    environment_policy = release.ReleaseAgePolicy.from_strings(
        os.environ.get("MIN_RELEASE_AGE_DAYS"),  # ruff: ignore[banned-api] -- compatibility with the retired release script.
        os.environ.get("MIN_RELEASE_AGE_EXCLUDE"),  # ruff: ignore[banned-api] -- compatibility with the retired release script.
    )
    policy = release.ReleaseAgePolicy(
        args.minimum_age if args.minimum_age is not None else environment_policy.minimum_age,
        environment_policy.exclusions
        | frozenset(args.release_exclude)
        | frozenset(
            exclusion
            for exclusion_file in args.release_exclude_file
            for exclusion in release.load_exact_exclusions((root / exclusion_file).resolve())
        ),
    )
    report = release.check_lockfile_release_age((root / lockfile).resolve(), policy)
    if report.failures:
        print("\n".join(str(failure) for failure in report.failures))
        return 1
    print(f"release-age policy ✓ ({len(report.checked)} package versions checked)")
    return 0


def _run_repo_release_typescript(args: _Args, root: Path) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    if args.release_mode is None:
        return 2
    artifact = release.run_typescript_release(
        args.release_mode.value,
        root / "packages" / "typescript",
        destination=args.output,
    )
    if artifact is not None:
        print(f"packed and verified {artifact.path}")
    return 0


def _run_repo_release_publish(args: _Args, root: Path) -> int:
    from sarj_standards.libs import release  # ruff: ignore[import-outside-top-level] -- lazy route

    if args.release_target is None:
        return 2
    release.publish_target(root, args.release_target.value)
    return 0


def _run_repo_rules_changes(args: _Args) -> int:
    from sarj_standards.libs.release.process import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.release.process only when this selected operation executes.
        ProcessFailureError,
    )
    from sarj_standards.libs.repository import rule_changes  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    try:
        inspection = rule_changes.inspect(
            _resolve_dest(args.dest),
            before=args.before,
            after=args.after,
        )
    except (OSError, TypeError, ValueError, ProcessFailureError) as exc:
        print(f"error: cannot compare rule revisions: {exc}", file=sys.stderr)
        return 2
    comparison = inspection.change_set
    required_added_level: rule_changes.RuleLevel | None = "warning" if args.required_added_level == "warning" else None
    if required_added_level is not None:
        invalid = rule_changes.added_rules_at_other_levels(
            comparison,
            required=required_added_level,
        )
        if invalid:
            print(
                f"error: new judgment rules must enter the fleet at {required_added_level} level",
                file=sys.stderr,
            )
            for selector in invalid:
                print(f"Run: code-standards --root . maintain rules stage-warning {selector}", file=sys.stderr)
            return 1
    if args.warn_error_level_changes and inspection.error_level_impacts:
        github_actions = (
            os.environ.get("GITHUB_ACTIONS") == "true"  # ruff: ignore[banned-api] -- GitHub Actions runtime probe, not application settings.
        )
        advisory = rule_changes.render_error_level_advisories(
            inspection.error_level_impacts,
            github_actions=github_actions,
        )
        print(advisory, file=sys.stderr)
    print(json.dumps(comparison, indent=2) if args.output_format == "json" else rule_changes.render_text(comparison))
    return 0


def _run_repo_rules_new(args: _Args) -> int:
    from sarj_standards.libs.repository import rule_authoring  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    if args.selector is None or args.rule_category is None:  # pragma: no cover - Typer requires both values
        msg = "new requires a rule selector and category"
        raise TypeError(msg)
    try:
        plan = rule_authoring.plan_new(
            _resolve_dest(args.dest), args.selector, category=args.rule_category.value, summary=args.rule_summary
        )
        if args.apply_rule:
            rule_authoring.apply(plan, _resolve_dest(args.dest))
    except (OSError, TypeError, ValueError) as exc:
        print(f"error: cannot scaffold rule: {exc}", file=sys.stderr)
        return 2
    print(plan.render(_resolve_dest(args.dest)))
    return 0


def _run_repo_rules_verify(args: _Args) -> int:
    from sarj_standards.libs.repository import rule_authoring  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    if args.selector is None:  # pragma: no cover - Typer requires the positional value
        msg = "verify requires a rule selector"
        raise TypeError(msg)
    try:
        result = rule_authoring.verify(_resolve_dest(args.dest), args.selector, run_tests=True)
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        print(f"error: cannot verify rule: {exc}", file=sys.stderr)
        return 2
    print(result.message)
    return result.status


def _run_repo_rules_stage_warning(args: _Args) -> int:
    from sarj_standards.libs.repository import rule_lifecycle  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.

    if args.selector is None:  # pragma: no cover - Typer requires the positional value
        msg = f"{args.rules_cmd} requires a rule selector"
        raise TypeError(msg)
    typescript = None
    if args.rules_cmd == "prepare":
        from sarj_standards.libs.repository import (  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.repository only when this selected operation executes.
            rule_authoring,
        )

        try:
            verified = rule_authoring.verify(_resolve_dest(args.dest), args.selector, run_tests=True)
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            print(f"error: cannot verify rule before preparation: {exc}", file=sys.stderr)
            return 2
        if verified.status != 0:
            print(verified.message)
            return verified.status
        typescript = verified.typescript
    try:
        operation = rule_lifecycle.promote_error if args.rules_cmd == "promote-error" else rule_lifecycle.stage_warning
        result = (
            operation(_resolve_dest(args.dest), args.selector, check=args.check)
            if typescript is None
            else operation(_resolve_dest(args.dest), args.selector, check=args.check, typescript=typescript)
        )
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        print(f"error: cannot update rule lifecycle: {exc}", file=sys.stderr)
        return 2
    print(result.message)
    if result.status == 0 and args.rules_cmd != "promote-error":
        print(_rule_author_next_steps(args.selector))
    return result.status


def _rule_author_next_steps(selector: RuleSelector) -> str:
    return (
        "next: validate the staged rule locally\n"
        f"  code-standards --root . maintain rules evaluate --rule {selector} --scope corpus\n"
        "  make verify\n"
        "after committing the result:\n"
        "  code-standards --root . maintain rules changes --before origin/main --after HEAD"
    )
