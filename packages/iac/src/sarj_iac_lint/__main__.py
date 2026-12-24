from collections import Counter
from dataclasses import dataclass
from functools import lru_cache, partial
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated

from sarj_rule_contracts import NewlinePolicy, RuleId, fix_file, iter_source_files
import typer

from sarj_iac_lint import __version__
from sarj_iac_lint._hcl import analysis_session, suppression_comment_lines
from sarj_iac_lint.autofix import GUARD_REMOVAL_RULES, fix_source
from sarj_iac_lint.json_boundary import is_object_mapping, parse_json
from sarj_iac_lint.rule_base import DefaultLevel, Diagnostic, is_suppressed
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules.conditional_resource_presence import ConditionalResourcePresence
from sarj_iac_lint.rules.no_coupled_bool_payload_variables import NoCoupledBoolPayloadVariables
from sarj_iac_lint.rules.no_environment_conditional import NoEnvironmentConditional
from sarj_iac_lint.rules.no_hardcoded_deployment_location import NoHardcodedDeploymentLocation
from sarj_iac_lint.rules.no_literal_key_option_bag import NoLiteralKeyOptionBag
from sarj_iac_lint.rules.no_nullable_boolean_variable import NoNullableBooleanVariable
from sarj_iac_lint.rules.no_plaintext_secret_env import NoPlaintextSecretEnv
from sarj_iac_lint.rules.no_reserved_serverless_env_name import NoReservedServerlessEnvName
from sarj_iac_lint.rules.no_string_absence_sentinel import NoStringAbsenceSentinel
from sarj_iac_lint.rules.no_terraform_comments import NoTerraformComments
from sarj_iac_lint.rules.no_terraform_guard_blocks import NoTerraformGuardBlocks, guard_blocks
from sarj_iac_lint.rules.optional_resource_reference import OptionalResourceReference
from sarj_iac_lint.rules.prefer_write_only_secret import PreferWriteOnlySecret
from sarj_iac_lint.rules.require_bounded_terraform_version import RequireBoundedTerraformVersion
from sarj_iac_lint.rules.require_closed_string_enum_validation import RequireClosedStringEnumValidation
from sarj_iac_lint.rules.require_kubernetes_object_reference import RequireKubernetesObjectReference
from sarj_iac_lint.rules.require_log_metric_reference import RequireLogMetricReference
from sarj_iac_lint.rules.require_namespace_reference import RequireNamespaceReference
from sarj_iac_lint.rules.require_precise_variable_type import RequirePreciseVariableType
from sarj_iac_lint.rules.shared_pod_labels import SharedPodLabels
from sarj_iac_lint.rules.unstable_sorted_instance_identity import UnstableSortedInstanceIdentity
from sarj_iac_lint.terraform import TerraformSession, is_terraform, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from sarj_rule_contracts import SourceCatalog

    from sarj_iac_lint._hcl import Block
    from sarj_iac_lint.guard_contracts import GuardContracts
    from sarj_iac_lint.rule_base import Rule


SKIP_DIR_NAMES = frozenset(
    {
        "node_modules",
        ".venv",
        "venv",
        ".git",
        "dist",
        "build",
        ".terraform",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
    }
)

_SCANNED_SUFFIXES = frozenset({".tf", ".hcl", ".tfvars", ".yaml", ".yml", ".json"})

_MAX_FILE_BYTES = 500_000
_SESSION_RULES = MappingProxyType(
    {
        ConditionalResourcePresence.id: ConditionalResourcePresence,
        NoCoupledBoolPayloadVariables.id: NoCoupledBoolPayloadVariables,
        NoEnvironmentConditional.id: NoEnvironmentConditional,
        NoHardcodedDeploymentLocation.id: NoHardcodedDeploymentLocation,
        NoLiteralKeyOptionBag.id: NoLiteralKeyOptionBag,
        NoNullableBooleanVariable.id: NoNullableBooleanVariable,
        NoPlaintextSecretEnv.id: NoPlaintextSecretEnv,
        NoReservedServerlessEnvName.id: NoReservedServerlessEnvName,
        NoStringAbsenceSentinel.id: NoStringAbsenceSentinel,
        PreferWriteOnlySecret.id: PreferWriteOnlySecret,
        RequireBoundedTerraformVersion.id: RequireBoundedTerraformVersion,
        OptionalResourceReference.id: OptionalResourceReference,
        RequireKubernetesObjectReference.id: RequireKubernetesObjectReference,
        RequireLogMetricReference.id: RequireLogMetricReference,
        RequireNamespaceReference.id: RequireNamespaceReference,
        RequireClosedStringEnumValidation.id: RequireClosedStringEnumValidation,
        RequirePreciseVariableType.id: RequirePreciseVariableType,
        SharedPodLabels.id: SharedPodLabels,
        UnstableSortedInstanceIdentity.id: UnstableSortedInstanceIdentity,
    }
)


def _expand_paths(paths: Sequence[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        try:
            metadata = p.stat()
        except FileNotFoundError as exc:
            msg = f"input does not exist: {p}"
            raise ValueError(msg) from exc
        if stat.S_ISREG(metadata.st_mode):
            if metadata.st_size > _MAX_FILE_BYTES:
                msg = f"input exceeds the {_MAX_FILE_BYTES:,}-byte analysis limit: {p}"
                raise ValueError(msg)
            out.append(p)
            continue
        out.extend(_iter_directory_inputs(p))
    return out


def _suppression_comments(path: Path, source: str, lines: Sequence[str]) -> Mapping[int, str]:
    if "sarj-noqa" not in source.casefold():
        return {}
    if path.suffix.lower() in {".yaml", ".yml"}:
        return dict(enumerate(lines, start=1))
    return suppression_comment_lines(source)


def _check(
    rule_names: Sequence[str],
    paths: Sequence[Path],
    *,
    sources: SourceCatalog | None = None,
    guard_contracts: GuardContracts | None = None,
    module_summaries: bool = False,
    rule_filter: Callable[[Path, str, str], bool] | None = None,
) -> list[Diagnostic]:
    unknown = [name for name in rule_names if name not in REGISTRY]
    if unknown:
        sys.stderr.write(f"unknown rule(s): {', '.join(unknown)}\n")
        sys.stderr.write(f"available: {', '.join(sorted(REGISTRY))}\n")
        raise SystemExit(2)
    expanded = _expand_paths(paths)
    texts = _module_sources(expanded, sources=sources)
    with analysis_session(texts.values()):
        session = TerraformSession({path: text for path, text in texts.items() if is_terraform(path)})
        rules: list[Rule] = []
        for name in rule_names:
            if name == NoTerraformGuardBlocks.id:
                rules.append(NoTerraformGuardBlocks(guard_contracts))
            elif name == NoTerraformComments.id:
                rules.append(NoTerraformComments(module_summaries=module_summaries))
            elif (session_rule := _SESSION_RULES.get(name)) is not None:
                rules.append(session_rule(session=session))
            else:
                rules.append(REGISTRY[RuleId(name)]())
        diags: list[Diagnostic] = []
        for p in expanded:
            diags.extend(_source_diagnostics(_path_rules(rules, p, rule_filter=rule_filter), p, texts[p]))
    return diags


def _path_rules(
    rules: Sequence[Rule],
    path: Path,
    *,
    rule_filter: Callable[[Path, str, str], bool] | None,
) -> Sequence[Rule]:
    if rule_filter is None:
        return rules
    return [rule for rule in rules if rule_filter(path, rule.id, rule.code)]


def _module_sources(paths: Sequence[Path], *, sources: SourceCatalog | None) -> dict[Path, str]:
    selected = set(paths)
    for directory in {path.parent for path in paths if is_terraform(path)}:
        selected.update(path for path in directory.iterdir() if path.is_file() and is_terraform(path))
    texts: dict[Path, str] = {}
    for path in sorted(selected):
        if path.stat().st_size > _MAX_FILE_BYTES:
            message = f"Terraform module input exceeds the {_MAX_FILE_BYTES:,}-byte analysis limit: {path}"
            raise ValueError(message)
        texts[path] = (
            path.read_text(encoding="utf-8-sig")
            if sources is None
            else sources.capture(path).decode("utf-8-sig", newlines=NewlinePolicy.UNIVERSAL).text
        )
    return texts


def _source_diagnostics(rules: Sequence[Rule], path: Path, source: str) -> list[Diagnostic]:
    lines = source.splitlines()
    comments = _suppression_comments(path, source, lines)
    ban_comments = path.suffix.lower() == ".tf" and _blocking_comment_ban(rules)
    diagnostics: list[Diagnostic] = []
    for rule in rules:
        if ban_comments and rule.id in {"no-comment-cruft", "no-restated-comment"}:
            continue
        for diagnostic in rule.check(path, source):
            if diagnostic.suppressible and is_suppressed(lines, diagnostic.line, diagnostic.code, comments=comments):
                continue
            diagnostics.append(diagnostic)
    diagnostics = _guard_ban_precedence(rules, path, source, diagnostics)
    precedence = {
        "SARJ204": ("SARJ221", "SARJ215"),
        "SARJ219": ("SARJ218",),
        "SARJ221": ("SARJ215",),
        "SARJ248": ("SARJ221",),
    }
    covered = {
        (diagnostic.line, diagnostic.col, code)
        for diagnostic in diagnostics
        for code in precedence.get(diagnostic.code, ())
    }
    return [
        diagnostic for diagnostic in diagnostics if (diagnostic.line, diagnostic.col, diagnostic.code) not in covered
    ]


def _blocking_comment_ban(rules: Sequence[Rule]) -> bool:
    for rule in rules:
        if rule.id == "no-terraform-comments":
            documentation = rule.documentation
            return documentation is not None and documentation.default_level is DefaultLevel.ERROR
    return False


def _blocking_guard_rule(rules: Sequence[Rule]) -> Rule | None:
    for rule in rules:
        if rule.id == "no-terraform-guard-blocks":
            documentation = rule.documentation
            return rule if documentation is not None and documentation.default_level is DefaultLevel.ERROR else None
    return None


def _guard_ban_precedence(
    rules: Sequence[Rule], path: Path, source: str, diagnostics: list[Diagnostic]
) -> list[Diagnostic]:
    guard_rule = _blocking_guard_rule(rules)
    if guard_rule is None:
        return diagnostics
    lines = source.splitlines()
    comments = _suppression_comments(path, source, lines)
    guards = (
        guard_rule.prohibited_guards(path, source)
        if isinstance(guard_rule, NoTerraformGuardBlocks)
        else guard_blocks(path, source)
    )
    banned_guards = tuple(
        block for block in guards if not is_suppressed(lines, block.line, guard_rule.code, comments=comments)
    )
    if not banned_guards:
        return diagnostics
    covered_resources = {
        (owner.line, owner.col)
        for owner in terraform_blocks(path, source)
        if _all_lifecycle_guards_banned(owner, banned_guards)
    }
    return [
        diagnostic
        for diagnostic in diagnostics
        if not (diagnostic.code == "SARJ210" and (diagnostic.line, diagnostic.col) in covered_resources)
        and not _covered_by_guard_ban(diagnostic, banned_guards)
    ]


def _all_lifecycle_guards_banned(owner: Block, guards: Sequence[Block]) -> bool:
    lifecycle = owner.child("lifecycle")
    if lifecycle is None:
        return False
    conditions = tuple(child for child in lifecycle.blocks if child.type in {"precondition", "postcondition"})
    return bool(conditions) and all(condition in guards for condition in conditions)


def _covered_by_guard_ban(diagnostic: Diagnostic, guards: Sequence[Block]) -> bool:
    if diagnostic.code not in {"SARJ209", "SARJ217"}:
        return False
    point = diagnostic.line, diagnostic.col
    pending = list(guards)
    while pending:
        block = pending.pop()
        if point == (block.line, block.col) or any(point == (item.line, item.col) for item in block.attributes):
            return True
        pending.extend(block.blocks)
    return False


def analyze(
    rule_ids: Sequence[str],  # sarj-noqa: SARJ093 -- Public parsing boundary accepts raw names.
    paths: Sequence[Path],
    *,
    sources: SourceCatalog | None = None,
    guard_contracts: GuardContracts | None = None,
    module_summaries: bool = False,
    rule_filter: Callable[[Path, str, str], bool] | None = None,
) -> list[Diagnostic]:
    return _check(
        rule_ids,
        paths,
        sources=sources,
        guard_contracts=guard_contracts,
        module_summaries=module_summaries,
        rule_filter=rule_filter,
    )


def _baseline_path(  # sarj-noqa: SARJ760 -- sarj-iac-lint does not depend on sarj-python-lint.
    path: Path, *, root: Path | None = None
) -> str:
    try:
        return path.resolve().relative_to((Path.cwd() if root is None else root).resolve()).as_posix()
    except ValueError:
        return str(path)


def baseline_counts(diags: Sequence[Diagnostic], *, root: Path | None = None) -> dict[str, dict[str, int]]:
    normalize_path = lru_cache(maxsize=1)(partial(_baseline_path, root=root))
    counts: dict[str, dict[str, int]] = {}
    for d in diags:
        if d.severity is DefaultLevel.WARNING:
            continue
        key = normalize_path(d.path)
        per_code = counts.setdefault(key, {})
        per_code[d.code] = per_code.get(d.code, 0) + 1
    return counts


def read_baseline(path: Path) -> dict[str, dict[str, int]]:
    raw = parse_json(path.read_text(encoding="utf-8"))
    if not is_object_mapping(raw):
        return {}
    counts: dict[str, dict[str, int]] = {}
    for file_key, per_code in raw.items():
        if not isinstance(file_key, str) or not is_object_mapping(per_code):
            continue
        counts[file_key] = {
            code: n
            for code, n in per_code.items()
            if isinstance(code, str) and isinstance(n, int) and not isinstance(n, bool)
        }
    return counts


def apply_baseline(
    diags: Sequence[Diagnostic],
    baseline: Mapping[str, dict[str, int]],
    *,
    root: Path | None = None,
) -> list[Diagnostic]:
    normalize_path = lru_cache(maxsize=1)(partial(_baseline_path, root=root))
    seen: Counter[tuple[str, str]] = Counter()
    out: list[Diagnostic] = []
    for d in diags:
        if d.severity is DefaultLevel.WARNING:
            out.append(d)
            continue
        path_key = normalize_path(d.path)
        key = (path_key, d.code)
        seen[key] += 1
        allowance = max(
            baseline.get(path_key, {}).get(d.code, 0),
            baseline.get(str(d.path), {}).get(d.code, 0),
        )
        if not d.baselineable or seen[key] > allowance:
            out.append(d)
    return out


def _atomic_write_text(path: Path, text: str) -> None:
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass
class _Result:
    code: int = 0


def _apply_fixes(rule: Sequence[str], files: Sequence[Path]) -> None:
    for path in _expand_paths(files):
        fix_file(path, partial(_contextual_fix, path, rule_ids=rule))


def _contextual_fix(path: Path, source: str, *, rule_ids: Sequence[str]) -> str:
    if not is_terraform(path):
        return fix_source(path, source, rule_ids=rule_ids)
    names = _terraform_members(path.parent)
    texts = _module_sources([path], sources=None)
    protected = _guard_removal_protected(path, names)
    selected = tuple(name for name in rule_ids if not (protected and name in GUARD_REMOVAL_RULES))
    fixed = fix_source(path, source, rule_ids=selected)
    if fixed != source:
        from sarj_iac_lint.declaration_fixes import observes_source  # ruff: ignore[import-outside-top-level] -- only source-changing operations need the complete-module observation proof.

        if observes_source({member: terraform_blocks(member, text) for member, text in texts.items()}):
            message = "Terraform fixes require review of source-reading functions; no source was changed"
            raise ValueError(message)
    current = _terraform_members(path.parent)
    if (
        names != current
        or protected != _guard_removal_protected(path, current)
        or texts != _module_sources([path], sources=None)
    ):
        message = "Terraform module or safeguard metadata changed during guard fix planning; rerun the command"
        raise ValueError(message)
    return fixed


def _guard_removal_protected(path: Path, names: tuple[str, ...]) -> bool:
    if any(is_terraform_override(Path(name)) for name in names):
        return True
    for parent in path.absolute().parents:
        if (parent / ".sarj-terraform-guards.json").exists():
            return True
        if (parent / ".git").exists():
            break
    return False


def _terraform_members(directory: Path) -> tuple[str, ...]:
    return tuple(sorted(item.name for item in directory.iterdir() if item.is_file() and is_terraform(item)))


def _run_check(
    rule: Sequence[str],
    files: Sequence[Path],
    baseline: Path | None,
    update_baseline: Path | None,
    *,
    exit_zero: bool,
    fix: bool = False,
) -> int:
    if fix and (unknown := set(rule) - REGISTRY.keys()):
        sys.stderr.write(f"error: unknown rule(s): {', '.join(sorted(unknown))}\n")
        return 2
    try:
        if fix:
            _apply_fixes(rule, files)
        diags = analyze(rule, files)
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if update_baseline is not None:
        counts = baseline_counts(diags)
        try:
            _atomic_write_text(update_baseline, json.dumps(counts, indent=2, sort_keys=True) + "\n")
        except OSError as exc:
            sys.stderr.write(f"error: cannot write baseline {update_baseline}: {exc}\n")
            return 2
        sys.stdout.write(f"baseline written: {update_baseline} ({len(diags)} diagnostics over {len(counts)} files)\n")
        return 0
    if baseline is not None:
        try:
            diags = apply_baseline(diags, read_baseline(baseline))
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"error: invalid baseline {baseline}: {exc}\n")
            return 2
    for d in diags:
        sys.stdout.write(d.format() + "\n")
    if exit_zero:
        return 0
    return 1 if any(d.severity is DefaultLevel.ERROR for d in diags) else 0


app = typer.Typer(
    help="Custom Terraform / IaC lint rules.",
    add_completion=False,
    no_args_is_help=False,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _show_version(*, value: bool) -> None:
    if value:
        sys.stdout.write(f"sarj-iac-lint {__version__}\n")
        raise typer.Exit


@app.callback()
def _root(
    *, _version: Annotated[bool, typer.Option("--version", callback=_show_version, is_eager=True)] = False
) -> None:
    pass


@app.command("list-rules", help="List available rule IDs.")
def _list_rules() -> None:
    for rid, cls in sorted(REGISTRY.items()):
        inst = cls()
        sys.stdout.write(f"{inst.code:8}  {rid:34}  {inst.description}\n")


@app.command("check", help="Run rules over files.")
def _check_command(
    context: typer.Context,
    files: Annotated[list[Path], typer.Argument()],
    rule: Annotated[list[str], typer.Option("--rule", help="Rule ID.")],
    baseline: Annotated[Path | None, typer.Option(help="Per-file shrink-only baseline JSON.")] = None,
    update_baseline: Annotated[
        Path | None, typer.Option(help="Write current diagnostic counts to JSON and exit 0.")
    ] = None,
    *,
    exit_zero: Annotated[bool, typer.Option("--exit-zero", help="Report but exit 0.")] = False,
    fix: Annotated[bool, typer.Option("--fix", help="Apply safe fixes before reporting remaining findings.")] = False,
) -> None:
    context.ensure_object(_Result).code = _run_check(
        rule, files, baseline, update_baseline, exit_zero=exit_zero, fix=fix
    )


def main(argv: list[str] | None = None) -> int:
    result = _Result()
    try:
        app(args=argv, prog_name="sarj-iac-lint", obj=result)
    except SystemExit as exc:
        if exc.code != 0:
            raise
    return result.code


def _iter_directory_inputs(p: Path) -> Iterator[Path]:
    for child in iter_source_files(p, suffixes=_SCANNED_SUFFIXES, skip_dirs=SKIP_DIR_NAMES):
        if child.suffix not in _SCANNED_SUFFIXES:
            continue
        try:
            if child.stat().st_size > _MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        yield child


if __name__ == "__main__":
    sys.exit(main())
