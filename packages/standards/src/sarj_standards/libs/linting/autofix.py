from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from importlib import import_module
from itertools import chain
from pathlib import Path, PurePosixPath
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- only its exception type is used.
import sys
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

from repo_standards.repository import GitIdentity
from sarj_rule_contracts import AutofixPolicy, RuleDocumentation

from sarj_standards.libs.adoption import manifest, transaction
from sarj_standards.libs.diagnostics import Diagnostic, Location, Severity, TrustMode

from . import runner
from .policy import Policy


if TYPE_CHECKING:
    from collections.abc import Collection, Generator

    from sarj_iac_lint.declaration_fixes import KeptDeclaration

    from sarj_standards.libs.adoption.lifecycle import Command
    from sarj_standards.libs.diagnostics import AnalysisReport, Region
    from sarj_standards.libs.diagnostics.baseline import Row

    from .old_file_fixes import OldFileFixes, RefusedFile


REFUSED_MODULE: Final = (
    "its .tf files read other files, run a provisioner or use an external data source, so an edit to them could "
    "change the plan; review and fix them by hand"
)
_PYTHON_SOURCE: Final = "sarj-python-lint"
_PARAMETER_RULE: Final = "prefer-read-only-container-parameter"
_ANY_MESSAGE: Final = ""
_DECLARATION_CODE: Final = "SARJ224"
_DEFAULT_RULE: Final = "no-unused-module-default"
_GIT_STATUS_PREFIX_LENGTH: Final = len("XY ")


class CheckBesideFixes(Protocol):
    def start(self) -> None: ...

    def release(self) -> None: ...

    def cancel(self) -> None: ...


class NoCheckBesideFixes:
    def start(self) -> None:
        return

    def release(self) -> None:
        return

    def cancel(self) -> None:
        return


_NO_CHECK: Final = NoCheckBesideFixes()


class _Rule(Protocol):
    code: str
    enabled_by_default: bool
    documentation: RuleDocumentation | None


@runtime_checkable
class _Registry(Protocol):
    REGISTRY: Mapping[str, type[_Rule]]


@runtime_checkable
class _Fixer(Protocol):
    def fix_source(self, path: Path, source: str, *, rule_ids: Sequence[str] | None = None) -> str: ...


@dataclass(frozen=True, slots=True)
class _Engine:
    source: str
    paths: Sequence[str]
    codes: Mapping[str, str]
    fix: Callable[[Path, str, Sequence[str]], str]


@dataclass(frozen=True, slots=True)
class _Change:
    path: Path
    original: bytes
    replacement: bytes


@dataclass(frozen=True, slots=True)
class _ModuleInputs:
    inputs: Mapping[Path, bytes]
    directories: Mapping[Path, tuple[str, ...]]
    index: GitIdentity | None = None


@dataclass(frozen=True, slots=True)
class _FixPlan:
    changes: tuple[_Change, ...]
    inputs: Mapping[Path, bytes]
    directories: Mapping[Path, tuple[str, ...]]
    index: GitIdentity | None = None
    refused_modules: tuple[Path, ...] = ()
    kept_declarations: tuple[KeptDeclaration, ...] = ()


@dataclass(frozen=True, slots=True)
class FixResult:
    status: int
    changed: tuple[Path, ...]
    refused_modules: tuple[Path, ...] = ()
    only_missing_tools: tuple[str, ...] = ()
    refused_files: tuple[RefusedFile, ...] = ()
    kept_declarations: tuple[KeptDeclaration, ...] = ()
    unproven_guards: bool = False
    rewrote: bool = False
    ran_oxlint: bool = False


@dataclass(frozen=True, slots=True)
class NativeFixes:
    changed: tuple[Path, ...]
    refused_modules: tuple[Path, ...]
    kept_declarations: tuple[KeptDeclaration, ...] = ()


@dataclass(frozen=True, slots=True)
class BaselineFixResult:
    files: int
    removed: int
    refused_modules: tuple[Path, ...] = ()
    refused_files: tuple[RefusedFile, ...] = ()
    kept_declarations: tuple[KeptDeclaration, ...] = ()
    held_files: tuple[RefusedFile, ...] = ()


@dataclass(frozen=True, slots=True)
class _Selection:
    formatter: tuple[str, ...]
    native: tuple[str, ...]
    python: tuple[str, ...]
    typescript: tuple[str, ...]
    iac: tuple[str, ...]


def run(
    root: Path,
    paths: Sequence[str],
    *,
    trusted: bool = False,
    typescript: bool = True,
    machine_output: bool = False,
    default_scope: bool = False,
    staged: bool = False,
    rules: frozenset[str] = frozenset(),
    past_missing_tools: bool = False,
    prove_layout: Callable[[], frozenset[str]] | None = None,
    check: CheckBesideFixes = _NO_CHECK,
) -> FixResult:
    from sarj_standards.libs.adoption import lifecycle  # ruff: ignore[import-outside-top-level] -- third-party execution is needed only for explicit fix operations.

    adopted = manifest.load(root)
    policy = Policy.from_manifest(root, adopted)
    selection = _selection(root, paths, policy=policy, default_scope=default_scope)
    selected = selection.formatter
    originals = _validated_sources(root, selected)
    suppressed = _suppressed_paths(root, selected)
    held = suppressed | _accepted_paths(root)
    overlap = _started_overlap(
        root,
        selection,
        _CheckOverlap(originals, check),
        suppressed=suppressed,
        held=held,
        policy=policy,
        oxlint=trusted and typescript,
    )
    layout_only = frozenset[str]() if prove_layout is None else prove_layout()
    format_only_paths = layout_only | held
    every_rule = policy
    if rules:
        policy = _only_rules(policy, selection.native, rules)
    old_files = _old_file_fixes(
        root,
        selection.native,
        policy=every_rule,
        fixable=policy,
        adopted=adopted,
        old=format_only_paths - layout_only if staged else None,
    )
    native = apply_native_fixes(
        root,
        tuple(path for path in selection.native if policy.relative(path) not in format_only_paths),
        policy=policy,
        staged=staged,
        terraform=adopted is None or "terraform" in adopted.enabled_capabilities,
    )
    with _applied_plan(
        root, _FixPlan(tuple(_Change(item.path, item.original, item.replacement) for item in old_files.fixed), {}, {})
    ):
        pass
    overlap.release()
    commands = (
        []
        if rules
        else [
            _with_local_oxlint(command, root)
            for command in lifecycle.selected_format_commands(
                root, selected, trusted=trusted, typescript=typescript, format_only_paths=format_only_paths
            )
        ]
    )
    with _preserving_unchanged_oxlint_ledgers(root, commands):
        executed = _execute_all(commands, machine_output=machine_output, past_missing_tools=past_missing_tools)
    return replace(
        executed,
        status=max(executed.status, int(bool(native.refused_modules))),
        changed=tuple(path for path, original in originals.items() if path.read_bytes() != original),
        refused_modules=native.refused_modules,
        refused_files=old_files.refused,
        kept_declarations=native.kept_declarations,
        rewrote=overlap.rewrote,
        ran_oxlint=any(command.label.startswith("Oxlint") for command in commands),
    )


def _validated_sources(root: Path, paths: Sequence[str]) -> Mapping[Path, bytes]:
    targets = tuple(Path(path) for path in paths)
    transaction.validate_targets(root, targets)
    return {path: path.read_bytes() for path in targets}


def _started_overlap(
    root: Path,
    selection: _Selection,
    overlap: _CheckOverlap,
    *,
    suppressed: frozenset[str],
    held: frozenset[str],
    policy: Policy,
    oxlint: bool,
) -> _CheckOverlap:
    relative = {path: policy.relative(path) for path in selection.formatter}
    oxlint_fixes = oxlint and _oxlint_owns(root, [path for path, name in relative.items() if name not in held])
    if oxlint_fixes and not suppressed.isdisjoint(relative.values()):
        overlap.check = _NO_CHECK
    early_ts = oxlint and bool(selection.typescript) and not oxlint_fixes
    early_py = bool(selection.python) and not oxlint_fixes
    if (early_ts or early_py) and not selection.iac:
        overlap.start()
    return overlap


@dataclass(slots=True)
class _CheckOverlap:
    originals: Mapping[Path, bytes]
    check: CheckBesideFixes
    before: Mapping[Path, tuple[int, ...]] | None = None

    def start(self) -> None:
        if self.originals and all(path.read_bytes() == raw for path, raw in self.originals.items()):
            self.before = self._observe()
            self.check.start()

    def release(self) -> None:
        if self.before is None:
            self.start()
        if self.before is not None:
            if self.rewrote:
                self.check.cancel()
            else:
                self.check.release()

    @property
    def rewrote(self) -> bool:
        return self.before is not None and self._observe() != self.before

    def _observe(self) -> Mapping[Path, tuple[int, ...]]:
        statuses = {path: path.lstat() for path in self.originals}
        return {
            path: (status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns)
            for path, status in statuses.items()
        }


def _old_file_fixes(
    root: Path,
    paths: Sequence[str],
    *,
    policy: Policy,
    fixable: Policy,
    adopted: manifest.Manifest | None,
    old: frozenset[str] | None,
) -> OldFileFixes:
    from . import old_file_fixes  # ruff: ignore[import-outside-top-level] -- only staged files with accepted findings need the comparison.

    if not old or adopted is None or adopted.diagnostic_baseline is None:
        return old_file_fixes.OldFileFixes()
    selected = [str(root / path) for path in paths if policy.relative(path) in old]
    grouped = runner.group_paths(selected, policy=policy)
    engine = next((item for item in _engines(grouped, root) if item.source == _PYTHON_SOURCE), None)
    if engine is None:
        return old_file_fixes.OldFileFixes()
    return old_file_fixes.plan(
        root,
        tuple(Path(path) for path in engine.paths),
        policy=policy,
        ledger=root / adopted.diagnostic_baseline,
        fixer=old_file_fixes.PythonFixer(
            engine.codes, lambda path: _selected_rules(fixable, engine, path, guarded=False), engine.fix
        ),
    )


def _execute_all(
    commands: Sequence[Command],
    *,
    machine_output: bool,
    past_missing_tools: bool,
) -> FixResult:
    from sarj_standards.libs.adoption import lifecycle  # ruff: ignore[import-outside-top-level] -- third-party execution is needed only for explicit fix operations.

    status = 0
    missing: dict[str, None] = {}
    for command in commands:
        result = (
            lifecycle.execute((command,), stdout_to_stderr=True) if machine_output else lifecycle.execute((command,))
        )
        result = 2 if result < 0 else result
        status = max(status, result)
        if result > 1 and not (past_missing_tools and shutil.which(command.argv[0]) is None):
            return FixResult(status, ())
        if result > 1:
            missing[command.argv[0]] = None
    return FixResult(status, (), only_missing_tools=tuple(missing))


def _only_rules(policy: Policy, paths: Sequence[str], rules: frozenset[str]) -> Policy:
    grouped = runner.group_paths([str(policy.root / path) for path in paths], policy=policy)
    native = frozenset(
        f"{engine.source.removeprefix('sarj-').removesuffix('-lint')}:{name}"
        for engine in _engines(grouped, policy.root)
        for name in engine.codes
    )
    if missing := sorted(rules - native):
        msg = f"{', '.join(missing)} has no native SAFE autofix for the selected paths"
        raise ValueError(msg)
    return replace(policy, excluded_rules=policy.excluded_rules | (native - rules))


def _suppressed_paths(root: Path, paths: Sequence[str]) -> frozenset[str]:
    from sarj_standards.libs.linting import oxlint  # ruff: ignore[import-outside-top-level] -- Oxlint imports lifecycle; discover ledger owners only at execution time.

    return frozenset(
        (command.cwd / path).relative_to(root).as_posix()
        for command in oxlint.select_oxlint_commands(root, paths).commands
        for path, rules in oxlint.read_suppressions(command.cwd).items()
        if rules
    )


def _oxlint_owns(root: Path, paths: Sequence[str]) -> bool:
    from sarj_standards.libs.linting import oxlint  # ruff: ignore[import-outside-top-level] -- Oxlint imports lifecycle; discover ledger owners only at execution time.

    return bool(oxlint.select_oxlint_commands(root, paths, fix=True).commands)


def _accepted_paths(root: Path) -> frozenset[str]:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- baseline parsing is needed only for explicit fix operations.

    adopted = manifest.load(root)
    if adopted is None or adopted.diagnostic_baseline is None:
        return frozenset()
    return baseline.historical_paths(root / adopted.diagnostic_baseline)


def _with_local_oxlint(command: Command, root: Path) -> Command:
    from .external import local_node_binary_argv  # ruff: ignore[import-outside-top-level] -- the checking adapter imports lifecycle at module load; resolve its local binary only for Oxlint fix commands.

    if "oxlint" not in command.argv:
        return command
    argv = local_node_binary_argv("oxlint", command.argv, command.cwd, root)
    return command if argv is None else replace(command, argv=argv)


@dataclass(frozen=True, slots=True)
class _LedgerSnapshot:
    raw: bytes
    mode: int
    entries: Mapping[str, Mapping[str, int]]


@contextmanager
def _preserving_unchanged_oxlint_ledgers(root: Path, commands: Sequence[Command]) -> Generator[None]:
    import stat  # ruff: ignore[import-outside-top-level] -- only needed when an Oxlint fix command runs.

    from sarj_standards.libs.adoption.configs import OXLINT_SUPPRESSIONS  # ruff: ignore[import-outside-top-level] -- only needed when an Oxlint fix command runs.
    from sarj_standards.libs.filesystem import is_link_like  # ruff: ignore[import-outside-top-level] -- only needed when an Oxlint fix command runs.
    from sarj_standards.libs.linting import oxlint  # ruff: ignore[import-outside-top-level] -- Oxlint imports lifecycle.

    repository = root.resolve()
    snapshots: dict[Path, _LedgerSnapshot] = {}
    for command in commands:
        if not command.label.startswith("Oxlint"):
            continue
        ledger = command.cwd / OXLINT_SUPPRESSIONS
        if is_link_like(ledger) or not ledger.is_file():
            continue
        resolved = ledger.resolve()
        if resolved in snapshots or not resolved.is_relative_to(repository):
            continue
        try:
            mode = stat.S_IMODE(resolved.stat(follow_symlinks=False).st_mode)
            snapshots[resolved] = _LedgerSnapshot(resolved.read_bytes(), mode, oxlint.read_suppressions(command.cwd))
        except OSError, ValueError:
            continue
    try:
        yield
    finally:
        for resolved, snapshot in snapshots.items():
            if is_link_like(resolved) or not resolved.is_file():
                continue
            try:
                if (
                    resolved.read_bytes() != snapshot.raw
                    and oxlint.read_suppressions(resolved.parent) == snapshot.entries
                ):
                    transaction.atomic_write_bytes(repository, resolved, snapshot.raw, mode=snapshot.mode)
            except OSError, ValueError:
                continue


def _selection(root: Path, paths: Sequence[str], *, policy: Policy, default_scope: bool) -> _Selection:
    from sarj_standards.libs.adoption import scaffold  # ruff: ignore[import-outside-top-level] -- only default fix discovery needs adopted ecosystem ownership.

    adopted = manifest.load(root) if default_scope else None
    python_roots = None
    if default_scope:
        ecosystems = scaffold.detect(root) if adopted is None else scaffold.detect_adopted(root, adopted)
        python_roots = () if ecosystems.python_root is None else (ecosystems.python_root,)
    grouped = runner.group_format_paths([str(root / path) for path in paths], policy=policy, python_roots=python_roots)
    python = tuple(grouped.python)
    native_other = (*grouped.sql, *grouped.iac, *grouped.text)
    if default_scope and adopted is not None and set(adopted.configs) == set(manifest.TYPESCRIPT_CONFIGS):
        native_other = ()
    return _Selection(
        tuple(
            dict.fromkeys(
                (
                    *python,
                    *grouped.sql,
                    *grouped.iac,
                    *grouped.text,
                    *grouped.typescript,
                    *grouped.shellcheck,
                    *grouped.swift,
                    *grouped.kotlin,
                )
            )
        ),
        tuple(dict.fromkeys((*python, *native_other))),
        python,
        tuple(grouped.typescript),
        tuple(grouped.iac),
    )


def selected_paths(root: Path, paths: Sequence[str], *, policy: Policy) -> tuple[str, ...]:
    grouped = runner.group_paths([str(root / path) for path in paths], policy=policy)
    return tuple(
        dict.fromkeys(
            (
                *grouped.python,
                *grouped.sql,
                *grouped.iac,
                *grouped.text,
                *grouped.typescript,
                *grouped.shellcheck,
                *grouped.swift,
                *grouped.kotlin,
            )
        )
    )


def fix_paths(
    root: Path, paths: Sequence[str], *, policy: Policy | None = None, staged: bool = False, terraform: bool = False
) -> tuple[Path, ...]:
    return apply_native_fixes(root, paths, policy=policy, staged=staged, terraform=terraform).changed


def apply_native_fixes(
    root: Path, paths: Sequence[str], *, policy: Policy | None = None, staged: bool = False, terraform: bool = False
) -> NativeFixes:
    repository = root.resolve()
    effective = policy if policy is not None else Policy.from_manifest(repository, manifest.load(repository))
    grouped = runner.group_paths([str(repository / path) for path in paths], policy=effective)
    plan = _plan(repository, effective, grouped, staged=staged, terraform=terraform)
    with _applied_plan(repository, plan):
        return NativeFixes(tuple(change.path for change in plan.changes), plan.refused_modules, plan.kept_declarations)


def fix_baselined(
    root: Path,
    paths: Sequence[str],
    *,
    selector: str,
    source: str,
    analyze: Callable[[Sequence[str], tuple[str, ...] | None], AnalysisReport],
) -> BaselineFixResult:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- baseline handling is needed only for this explicit fix.

    adopted = manifest.load(root)
    if adopted is None or adopted.diagnostic_baseline is None:
        msg = "the repository must configure a diagnostic baseline"
        raise ValueError(msg)

    ledger = root / adopted.diagnostic_baseline
    transaction.validate_targets(root, (ledger,))
    original_ledger = ledger.read_bytes()
    repository_policy = Policy.from_manifest(root, adopted)
    scope = _baselined_scope(repository_policy, paths, ledger=ledger, selector=selector, source=source)
    held = None
    if scope.moves_blocks or (scope.candidates and source == _PYTHON_SOURCE):
        accepted = analyze(scope.compared, scope.rules)
        if not scope.moves_blocks:
            _require_complete(accepted, selector)
        held = _held_lines(
            root,
            ledger,
            scope,
            accepted,
            source=source,
            policy=repository_policy,
            ruff=source == _PYTHON_SOURCE and "ruff" in adopted.enabled_capabilities,
        )
    plan_with = partial(
        _plan,
        root,
        scope.policy,
        runner.group_paths(scope.candidates, policy=scope.policy),
        staged=False,
        terraform=False,
    )
    plan = plan_with(held=held)
    held_files = _held_files(plan_with(), plan) if held and not scope.moves_blocks else ()
    if scope.rule == _PARAMETER_RULE:
        plan = _keep_parameter_chains_together(plan, held_files)
    transaction.assert_expected(root, ledger, original_ledger)
    if not plan.changes:
        return BaselineFixResult(
            0, 0, plan.refused_modules, kept_declarations=plan.kept_declarations, held_files=held_files
        )
    compared = scope.compared if scope.moves_blocks else [str(change.path) for change in plan.changes]
    if scope.reads_commit and (edited := _uncommitted(root, compared)):
        msg = (
            f"rules that compare modules read the last commit; commit or undo these changes first: {', '.join(edited)}"
        )
        raise ValueError(msg)

    report = analyze(compared, scope.rules)
    before = _finding_counts(root, compared, report, selector=selector, source=source, policy=repository_policy)

    def prune(applied: _FixPlan) -> int:
        with _applied_plan(root, applied, extra=(ledger,)) as mutation:
            if mutation.before[ledger].contents != original_ledger:
                msg = f"diagnostic baseline changed while planning: {ledger}"
                raise OSError(msg)
            after = _finding_counts(
                root,
                compared,
                analyze(compared, scope.rules),
                selector=selector,
                source=source,
                policy=repository_policy,
            ) - _resolved_defaults(root, report, applied.changes)
            for change in plan.changes:
                transaction.assert_expected(
                    root, change.path, change.replacement if change in applied.changes else change.original
                )
            if introduced := after - before:
                raise _NewFindingsError(introduced)
            remaining = {
                finding.fingerprint: after[finding]
                for finding, count in before.items()
                if finding.rule == scope.rule and after[finding] < count
            }
            transaction.assert_expected(root, ledger, original_ledger)
            pruned = baseline.prune_resolved(ledger, remaining)
            if pruned.removed:
                mutation.write_text(ledger, pruned.contents)
            return pruned.removed

    applied = _apply_unspoiled(plan, prune, policy=scope.policy, whole=scope.reads_commit)
    return BaselineFixResult(
        applied.files, applied.removed, plan.refused_modules, applied.refused, plan.kept_declarations, held_files
    )


def _keep_parameter_chains_together(plan: _FixPlan, held_files: Sequence[RefusedFile]) -> _FixPlan:
    partial_files = {item.path for item in held_files}
    return replace(plan, changes=tuple(change for change in plan.changes if change.path not in partial_files))


def _held_files(unlimited: _FixPlan, plan: _FixPlan) -> tuple[RefusedFile, ...]:
    from .old_file_fixes import RefusedFile  # ruff: ignore[import-outside-top-level] -- only a held edit needs this type.

    planned = {change.path: change.replacement for change in plan.changes}
    return tuple(
        RefusedFile(change.path, "an edit would touch a line with another accepted error")
        for change in unlimited.changes
        if planned.get(change.path) != change.replacement
    )


class _NewFindingsError(ValueError):
    def __init__(self, introduced: Counter[_Finding]) -> None:
        self.rules_by_path: defaultdict[str, set[str]] = defaultdict(set)
        for finding in introduced:
            self.rules_by_path[finding.path].add(finding.rule)
        names = ", ".join(sorted({f"{finding.path}: {finding.rule}" for finding in introduced}))
        super().__init__(f"the fix would leave {introduced.total()} new finding(s) ({names}); fix these files by hand")


@dataclass(frozen=True, slots=True)
class _Applied:
    files: int
    removed: int
    refused: tuple[RefusedFile, ...]


def _apply_unspoiled(plan: _FixPlan, apply: Callable[[_FixPlan], int], *, policy: Policy, whole: bool) -> _Applied:
    refused: list[RefusedFile] = []
    while plan.changes:
        try:
            return _Applied(len(plan.changes), apply(plan), tuple(refused))
        except _NewFindingsError as exc:
            spoiled = _refused_changes(plan, exc.rules_by_path, policy=policy)
            if whole or not spoiled:
                raise
            refused.extend(spoiled)
            paths = {item.path for item in spoiled}
            plan = replace(plan, changes=tuple(change for change in plan.changes if change.path not in paths))
    return _Applied(0, 0, tuple(refused))


def _refused_changes(
    plan: _FixPlan, rules_by_path: Mapping[str, set[str]], *, policy: Policy
) -> tuple[RefusedFile, ...]:
    from .old_file_fixes import RefusedFile  # ruff: ignore[import-outside-top-level] -- only a refused file needs this type.

    return tuple(
        RefusedFile(change.path, f"the fix would introduce {', '.join(sorted(rules))}")
        for change in plan.changes
        if (rules := rules_by_path.get(policy.relative(change.path)))
    )


@dataclass(frozen=True, slots=True)
class _BaselinedScope:
    policy: Policy
    rule: str
    candidates: Sequence[str]
    compared: Sequence[str]
    rules: tuple[str, ...] | None
    moves_blocks: bool

    @property
    def reads_commit(self) -> bool:
        return self.moves_blocks or self.rule == _DEFAULT_RULE


@dataclass(frozen=True, slots=True)
class _Finding:
    path: str
    rule: str
    fingerprint: str


def _baselined_scope(
    policy: Policy, paths: Sequence[str], *, ledger: Path, selector: str, source: str
) -> _BaselinedScope:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- load ledger selection only for baselined fixes.

    namespace, _, rule = selector.partition(":")
    grouped = runner.group_paths(paths, policy=policy)
    engine = next((engine for engine in _engines(grouped, policy.root) if engine.source == source), None)
    if engine is None or rule not in engine.codes:
        msg = f"{selector} has no native SAFE autofix for the selected paths"
        raise ValueError(msg)
    historical = baseline.historical_paths(
        ledger, selectors=frozenset({f"{source}:{rule}", f"{source}:{engine.codes[rule]}"})
    )
    candidates = [path for path in engine.paths if policy.relative(path) in historical]
    other_rules = frozenset(f"{namespace}:{name}" for name in engine.codes if name != rule)
    scoped = replace(policy, excluded_rules=policy.excluded_rules | other_rules)
    if engine.codes[rule] == _DECLARATION_CODE:
        return _declaration_scope(scoped, rule, engine.paths, candidates)
    rules = (
        (*_accepted_python_rules(ledger, frozenset(map(policy.relative, candidates)), besides=rule), selector)
        if candidates and source == _PYTHON_SOURCE
        else (selector,)
    )
    return _BaselinedScope(scoped, rule, candidates, candidates, rules, moves_blocks=False)


def _accepted_python_rules(ledger: Path, paths: frozenset[str], *, besides: str) -> tuple[str, ...]:
    from sarj_python_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- only baselined Python fixes compare the other accepted rules.

    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- load accepted rows only for baselined fixes.

    rows = baseline.matching_rows(ledger, selectors=frozenset(), paths=paths)
    return tuple(
        sorted(
            {
                f"python:{row.rule_id}"
                for row in rows
                if row.source == _PYTHON_SOURCE and row.rule_id in REGISTRY.keys() - {besides}
            }
        )
    )


def _declaration_scope(policy: Policy, rule: str, paths: Sequence[str], accepted: Sequence[str]) -> _BaselinedScope:
    from sarj_iac_lint.declaration_fixes import target_paths  # ruff: ignore[import-outside-top-level] -- only a declaration move also edits files without the finding.

    sources = set(map(Path, accepted))
    wanted = target_paths(sources) | sources
    modules = {path.parent for path in sources}
    return _BaselinedScope(
        policy,
        rule,
        [path for path in paths if Path(path) in wanted],
        [path for path in paths if Path(path).parent in modules],
        rules=None,
        moves_blocks=True,
    )


def _uncommitted(root: Path, paths: Sequence[str]) -> tuple[str, ...]:
    from sarj_standards.libs.staged_git import isolated_environment  # ruff: ignore[import-outside-top-level] -- only a declaration move compares files with the last commit.

    from .external import DEFAULT_EXECUTOR, process_request  # ruff: ignore[import-outside-top-level] -- only a declaration move compares files with the last commit.

    if (git := shutil.which("git")) is None:
        msg = "Git is required to compare Terraform files with the last commit"
        raise ValueError(msg)
    options = ("--porcelain", "-z", "--no-renames", "--untracked-files=all", "--ignored=matching")
    status = DEFAULT_EXECUTOR.run(
        process_request(
            (git, "--no-optional-locks", "--literal-pathspecs", "status", *options, "--", *paths),
            cwd=root,
            environment=isolated_environment(),
        )
    )
    if status.returncode:
        msg = "Git could not compare the Terraform files with the last commit"
        raise ValueError(msg)
    return tuple(entry[_GIT_STATUS_PREFIX_LENGTH:] for entry in status.stdout.split("\0") if entry)


def _held_lines(
    root: Path, ledger: Path, scope: _BaselinedScope, report: AnalysisReport, *, source: str, policy: Policy, ruff: bool
) -> dict[Path, Collection[int]]:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- only baselined fixes read accepted rows.

    held: dict[Path, set[int]] = {Path(path): set() for path in scope.candidates}
    rows = baseline.matching_rows(ledger, selectors=frozenset(), paths=frozenset())
    whole = {root / row.path for row in rows if scope.moves_blocks and row.source != source}
    extra = _accepted_ruff(policy, scope.candidates, rows, enabled=ruff)
    for diagnostic in chain(report.iter_diagnostics(), extra):
        path = root / diagnostic.location.path
        if path not in held or not _holds_line(diagnostic, scope, source=source, policy=policy):
            continue
        region, position = diagnostic.location.region, diagnostic.location.position
        if region is not None:
            held[path].update(_held_region(diagnostic, region))
        elif position is not None:
            held[path].add(position.line + 1)
        else:
            whole.add(path)
    return {path: range(1, sys.maxsize) if path in whole else lines for path, lines in held.items()}


def _holds_line(diagnostic: Diagnostic, scope: _BaselinedScope, *, source: str, policy: Policy) -> bool:
    if diagnostic.source == source and diagnostic.rule_id == scope.rule:
        return scope.rule == _PARAMETER_RULE and not diagnostic.fixes and _blocks_commit(diagnostic, policy)
    return scope.moves_blocks or _blocks_commit(diagnostic, policy)


def _held_region(diagnostic: Diagnostic, region: Region) -> range:
    first, last = region.start.line + 1, region.end.line + 1
    if diagnostic.source == "ruff" and diagnostic.rule_id == "I001":
        if region.end.character == 0 and last > first:
            last -= 1
        return range(first - 1, last + 2)
    return range(first, last + 1)


def _accepted_ruff(
    policy: Policy, candidates: Sequence[str], rows: Sequence[Row], *, enabled: bool
) -> tuple[Diagnostic, ...]:
    from . import analysis, external  # ruff: ignore[import-outside-top-level] -- only accepted Ruff findings need external analysis.

    if not enabled:
        return ()
    ruff = [row for row in rows if row.source == "ruff"]
    paths = {row.path for row in ruff}
    files = [path for path in candidates if policy.relative(path) in paths]
    if not files:
        return ()
    reports = external.analyze_external(
        files, root=policy.root, trust=TrustMode.SAFE, policy=policy, capabilities=frozenset({"ruff"})
    )
    report = analysis.report_from_tools(policy.root, reports)
    _require_complete(report, "ruff")
    accepted = {row.fingerprint for row in ruff}
    return tuple(item for item in report.iter_diagnostics() if item.fingerprint in accepted)


def _blocks_commit(diagnostic: Diagnostic, policy: Policy) -> bool:
    return diagnostic.severity is Severity.ERROR and policy.allows_rule(diagnostic)


def _finding_counts(
    root: Path, paths: Sequence[str], report: AnalysisReport, *, selector: str, source: str, policy: Policy
) -> Counter[_Finding]:
    from sarj_standards.libs.diagnostics import baseline  # ruff: ignore[import-outside-top-level] -- only baselined fixes compare findings.

    _require_complete(report, selector)
    selected = {Path(path).relative_to(root).as_posix() for path in paths}
    rule = selector.partition(":")[2]
    return Counter(
        _Finding(
            diagnostic.location.path,
            diagnostic.rule_name,
            _ANY_MESSAGE if source == _PYTHON_SOURCE and diagnostic.rule_id != rule else diagnostic.fingerprint,
        )
        for diagnostic in report.iter_diagnostics()
        if diagnostic.source == source
        and (
            source != _PYTHON_SOURCE
            or diagnostic.rule_id == rule
            or (_blocks_commit(diagnostic, policy) and not _compares_modules(diagnostic))
        )
        and diagnostic.location.path in selected
        and diagnostic.fingerprint is not None
        and baseline.is_baselineable(diagnostic)
    )


def _require_complete(report: AnalysisReport, selector: str) -> None:
    problems = [issue.message for issue in report.issues]
    problems.extend(coverage.reason for coverage in report.coverage if coverage.blocking)
    if problems:
        msg = f"cannot verify {selector} on the selected files: {', '.join(problems)}"
        raise ValueError(msg)


def _compares_modules(diagnostic: Diagnostic) -> bool:
    from sarj_python_lint.rule_base import ProjectRule  # ruff: ignore[import-outside-top-level] -- only baselined Python fixes tell the file that caused a finding from the one that holds it.
    from sarj_python_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- only baselined Python fixes look up other rules.

    rule = REGISTRY.get(diagnostic.rule_id or "")
    return rule is not None and issubclass(rule, ProjectRule)


def _resolved_defaults(root: Path, report: AnalysisReport, changes: Sequence[_Change]) -> Counter[_Finding]:
    from sarj_iac_lint.module_default_fixes import lines_without_default  # ruff: ignore[import-outside-top-level] -- only accepted module defaults compare the edited declarations.

    resolved: dict[str, frozenset[int]] = {}
    for change in changes:
        relative = PurePosixPath(change.path.relative_to(root).as_posix())
        encoding = _encoding(change.path, change.original)
        resolved[str(relative)] = lines_without_default(
            relative, before=change.original.decode(encoding), after=change.replacement.decode(encoding)
        )
    return Counter(
        _Finding(diagnostic.location.path, _DEFAULT_RULE, diagnostic.fingerprint)
        for diagnostic in report.iter_diagnostics()
        if diagnostic.rule_id == _DEFAULT_RULE
        and diagnostic.fingerprint is not None
        and diagnostic.location.position is not None
        and diagnostic.location.position.line + 1 in resolved.get(diagnostic.location.path, frozenset())
    )


@contextmanager
def _applied_plan(
    root: Path, plan: _FixPlan, *, extra: tuple[Path, ...] = ()
) -> Generator[transaction.FileTransaction]:
    written: dict[Path, bytes] = {}
    _assert_inputs(root, plan, written=written)
    mutation = transaction.FileTransaction.capture(
        root, (*extra, *(change.path for change in plan.changes)), mode=transaction.CaptureMode.SOURCE
    )
    for change in plan.changes:
        if mutation.before[change.path].contents != change.original:
            msg = f"planned mutation target changed concurrently: {change.path}; rerun the command"
            raise OSError(msg)
        transaction.assert_expected(root, change.path, change.original)
    try:
        for change in plan.changes:
            _assert_inputs(root, plan, written=written)
            mutation.write_bytes(change.path, change.replacement)
            written[change.path] = change.replacement
        yield mutation
        _assert_inputs(root, plan, written=written)
    except BaseException as exc:
        report = mutation.rollback()
        if report.issues:
            exc.add_note(str(report))
        raise


def _plan(
    root: Path,
    policy: Policy,
    grouped: runner.GroupedPaths,
    *,
    staged: bool,
    terraform: bool,
    held: Mapping[Path, Collection[int]] | None = None,
) -> _FixPlan:
    guarded = _guarded_repository(root, staged=staged) if grouped.iac else False
    module = _declaration_inputs(root, grouped.iac, policy=policy, staged=staged, terraform=terraform)
    if module.inputs:
        from sarj_iac_lint.terraform import is_terraform_override  # ruff: ignore[import-outside-top-level] -- reuse Terraform's override-loading boundary.

        overridden: frozenset[Path] = frozenset(path.parent for path in module.inputs if is_terraform_override(path))
    else:
        overridden = frozenset()
    changes = _native_changes(root, policy, grouped, guarded=guarded, overridden=overridden, held=held or {})
    refused: frozenset[Path] = frozenset()
    kept: tuple[KeptDeclaration, ...] = ()
    if module.inputs:
        refused = _refuse_observed_sources(changes, module.inputs)
        kept = _project_changes(changes, module.inputs, policy=policy, held=held or {})
    module = _module_default_changes(root, changes, module, policy=policy, staged=staged)
    if module.inputs and terraform:
        refused |= _format_terraform(changes, module.inputs, policy=policy)
    module = _environment_input_changes(root, changes, module, policy=policy, staged=staged)
    return _FixPlan(
        tuple(change for change in changes.values() if change.original != change.replacement),
        module.inputs,
        module.directories,
        module.index,
        tuple(sorted(refused)),
        kept,
    )


def _module_default_changes(
    root: Path, changes: dict[Path, _Change], module: _ModuleInputs, *, policy: Policy, staged: bool
) -> _ModuleInputs:
    selected = tuple(
        path
        for path, change in changes.items()
        if path.suffix == ".tf"
        and b"variable" in change.replacement
        and b"default" in change.replacement
        and policy.allows_rule(
            Diagnostic(
                "SARJ264",
                "",
                Severity.WARNING,
                "sarj-iac-lint",
                Location(policy.relative(path)),
                _DEFAULT_RULE,
            )
        )
    )
    if not selected or not (root / ".git").exists():
        return module
    from sarj_iac_lint.module_default_fixes import remove_unused_defaults  # ruff: ignore[import-outside-top-level] -- only selected Terraform defaults need the complete module graph.

    try:
        context = _module_graph(root, changes, staged=staged)
        editable = [
            relative
            for path in selected
            if (relative := PurePosixPath(path.relative_to(root).as_posix())) in context.sources
            and context.sources[relative] == context.worktree.get(relative)
        ]
        fixes = remove_unused_defaults(root, context.sources, selected=editable, worktree=context.worktree)
        directories = {
            folder: _terraform_names(folder)
            for folder in {root / relative.parent for relative in fixes} - module.directories.keys()
        }
        members = {
            folder / name: (folder / name).read_bytes() for folder, names in directories.items() for name in names
        }
    except OSError, RecursionError, ValueError, subprocess.SubprocessError:
        return module
    for relative, source in fixes.items():
        change = changes[root / relative]
        changes[change.path] = replace(change, replacement=source.encode(_encoding(change.path, change.original)))
    return _ModuleInputs(
        {**members, **module.inputs}, {**directories, **module.directories}, module.index or context.index
    )


@dataclass(frozen=True, slots=True)
class _ModuleGraph:
    sources: Mapping[PurePosixPath, str]
    worktree: Mapping[PurePosixPath, str]
    index: GitIdentity | None


def _module_graph(root: Path, changes: Mapping[Path, _Change], *, staged: bool) -> _ModuleGraph:
    from repo_standards.repository import git_index_identity  # ruff: ignore[import-outside-top-level] -- pin the selected index before collecting contextual files.

    from .iac_module_outputs import selected_sources, worktree_sources  # ruff: ignore[import-outside-top-level] -- reuse the exact tracked source boundary.

    index = git_index_identity(root) if staged else None
    snapshot = selected_sources(root, staged=True) if staged else None
    worktree = worktree_sources(root)
    if staged and git_index_identity(root) != index:
        message = "Git index changed while collecting Terraform callers"
        raise ValueError(message)
    sources = worktree if snapshot is None else {**snapshot.sources, **snapshot.tests}
    sources = {path: text for path, text in sources.items() if path.name != "envs.json"}
    planned = {
        PurePosixPath(path.relative_to(root).as_posix()): change
        for path, change in changes.items()
        if path.name.endswith((".tf", ".tf.json"))
    }
    return _ModuleGraph(_with_changes(sources, planned), _with_changes(worktree, planned), index)


def _with_changes(
    sources: Mapping[PurePosixPath, str], planned: Mapping[PurePosixPath, _Change]
) -> dict[PurePosixPath, str]:
    texts = dict(sources)
    for path, change in planned.items():
        encoding = _encoding(Path(path), change.original)
        if texts.get(path) == change.original.decode(encoding):
            texts[path] = change.replacement.decode(encoding)
    return texts


def _environment_input_changes(
    root: Path, changes: dict[Path, _Change], module: _ModuleInputs, *, policy: Policy, staged: bool
) -> _ModuleInputs:
    selected = tuple(
        path
        for path in changes
        if path.name.endswith((".tfvars", ".tfvars.json"))
        and policy.allows_rule(
            Diagnostic(
                "SARJ205",
                "",
                Severity.INFO,
                "sarj-iac-lint",
                Location(policy.relative(path)),
                "no-dead-environment-input",
            )
        )
    )
    if not selected:
        return module
    from sarj_iac_lint.rules.no_dead_environment_input import remove_stale_assignments  # ruff: ignore[import-outside-top-level] -- only explicit project fixes may delete proven stale assignments.

    context = _environment_inputs(root, staged=staged)
    if context is None:
        return module
    sources = {path: raw.decode("utf-8-sig") for path, raw in context.inputs.items()}
    for path, change in changes.items():
        if path in sources:
            if change.original != context.inputs[path]:
                message = "Terraform input changed while planning; no files changed"
                raise OSError(message)
            sources[path] = change.replacement.decode(_encoding(path, change.original))
    for path, source in remove_stale_assignments(sources, selected=selected).items():
        original = changes[path].original
        changes[path] = _Change(path, original, source.encode(_encoding(path, original)))
    return _ModuleInputs(
        {**module.inputs, **context.inputs}, {**module.directories, **context.directories}, context.index
    )


def _environment_inputs(root: Path, *, staged: bool) -> _ModuleInputs | None:
    from repo_standards.repository import git_index_identity  # ruff: ignore[import-outside-top-level] -- pin the selected index before collecting contextual files.

    from .iac_module_outputs import selected_sources  # ruff: ignore[import-outside-top-level] -- reuse the exact tracked source boundary and contract acquisition.

    index = git_index_identity(root) if staged else None
    snapshot = selected_sources(root, staged=staged)
    if snapshot is None:
        return None
    if staged and git_index_identity(root) != index:
        message = "Git index changed while collecting Terraform fix inputs; no files changed"
        raise ValueError(message)
    paths = tuple(root / path for path in snapshot.sources)
    transaction.validate_targets(root, paths)
    inputs = {path: path.read_bytes() for path in paths}
    directories = _environment_directories(paths)
    if staged and any(
        raw.decode("utf-8-sig") != snapshot.sources[PurePosixPath(path.relative_to(root).as_posix())]
        for path, raw in inputs.items()
    ):
        message = "Terraform context differs from the staged index; no stale inputs were fixed"
        raise ValueError(message)
    return _ModuleInputs(inputs, directories, index)


def _environment_directories(paths: Sequence[Path]) -> dict[Path, tuple[str, ...]]:
    from sarj_iac_lint.terraform import is_terraform  # ruff: ignore[import-outside-top-level] -- reuse supported module membership.

    expected: dict[Path, set[Path]] = {}
    for path in paths:
        if is_terraform(path):
            expected.setdefault(path.parent, set()).add(path)
    directories: dict[Path, tuple[str, ...]] = {}
    for directory, members in expected.items():
        names = _terraform_names(directory)
        if {directory / name for name in names} != members:
            message = "Terraform worktree membership differs from the selected tracked tree; no stale inputs were fixed"
            raise ValueError(message)
        directories[directory] = names
    return directories


def _native_changes(
    root: Path,
    policy: Policy,
    grouped: runner.GroupedPaths,
    *,
    guarded: bool,
    overridden: frozenset[Path],
    held: Mapping[Path, Collection[int]],
) -> dict[Path, _Change]:
    changes: dict[Path, _Change] = {}
    for engine in _engines(grouped, root):
        for name in engine.paths:
            path = Path(name)
            transaction.validate_targets(root, (path,))
            prior = changes.get(path)
            original = path.read_bytes() if prior is None else prior.original
            encoding = _encoding(path, original)
            source = (original if prior is None else prior.replacement).decode(encoding)
            rules = _selected_rules(policy, engine, path, guarded=guarded or path.parent in overridden)
            if not rules:
                fixed = source
            elif engine.source == _PYTHON_SOURCE and held.get(path):
                fixed = _python_fix(path, source, rules, held[path])
            else:
                fixed = engine.fix(path, source, rules)
            changes[path] = _Change(path, original, fixed.encode(encoding))
    return changes


def _python_fix(path: Path, source: str, rules: Sequence[str], held: Collection[int]) -> str:
    from sarj_python_lint.autofix import fix_source_around  # ruff: ignore[import-outside-top-level] -- only baselined Python fixes leave lines alone.

    return fix_source_around(path, source, rules=rules, held=held)


def _refuse_observed_sources(changes: dict[Path, _Change], inputs: Mapping[Path, bytes]) -> frozenset[Path]:
    from sarj_iac_lint.declaration_fixes import observes_source  # ruff: ignore[import-outside-top-level] -- reuse the source-observation proof shared with declaration movement.
    from sarj_iac_lint.terraform import terraform_blocks  # ruff: ignore[import-outside-top-level] -- use the established complete-module parser.

    directories = {
        path.parent for path, change in changes.items() if path in inputs and change.original != change.replacement
    }
    refused: set[Path] = set()
    for directory in directories:
        parsed = {
            path: terraform_blocks(path, raw.decode(_encoding(path, raw)))
            for path, raw in inputs.items()
            if path.parent == directory
        }
        if observes_source(parsed):
            refused.add(directory)
    for path, change in changes.items():
        if path in inputs and path.parent in refused:
            changes[path] = replace(change, replacement=change.original)
    return frozenset(refused)


def _project_changes(
    changes: dict[Path, _Change],
    inputs: Mapping[Path, bytes],
    *,
    policy: Policy,
    held: Mapping[Path, Collection[int]],
) -> tuple[KeptDeclaration, ...]:
    from sarj_iac_lint.declaration_fixes import plan_consolidation  # ruff: ignore[import-outside-top-level] -- only selected Terraform project fixes need module facts.

    sources = {path: raw.decode(_encoding(path, raw)) for path, raw in inputs.items()}
    for path, change in changes.items():
        if path not in inputs:
            continue
        if change.original != inputs[path]:
            message = f"Terraform fix input changed while planning: {path}"
            raise OSError(message)
        sources[path] = change.replacement.decode(_encoding(path, change.original))
    selected = tuple(path for path in changes if path in sources and _allows_declaration_fix(policy, path))
    plan = plan_consolidation(sources, selected=selected, held=held)
    for path, source in plan.changes.items():
        original = changes[path].original
        changes[path] = _Change(path, original, source.encode(_encoding(path, original)))
    return plan.kept


def _format_terraform(changes: dict[Path, _Change], inputs: Mapping[Path, bytes], *, policy: Policy) -> frozenset[Path]:
    from .terraform_format import format_sources  # ruff: ignore[import-outside-top-level] -- native Terraform is needed only for the actual CLI formatter operation.

    sources = {path: raw.decode(_encoding(path, raw)) for path, raw in inputs.items()}
    for path, change in changes.items():
        if path in sources:
            sources[path] = change.replacement.decode(_encoding(path, change.original))
    selected = tuple(
        path
        for path in changes
        if path in sources
        and policy.allows_rule(
            Diagnostic("fmt", "", Severity.INFO, "terraform", Location(policy.relative(path)), "fmt")
        )
    )
    formatted = format_sources(policy.root, sources, selected=selected)
    for path, source in formatted.changes.items():
        original = changes[path].original
        changes[path] = _Change(path, original, source.encode(_encoding(path, original)))
    return formatted.refused_modules


def _selected_rules(policy: Policy, engine: _Engine, path: Path, *, guarded: bool) -> tuple[str, ...]:
    protected: set[str] = {"no-redundant-variable-validation", "no-terraform-data-condition"} if guarded else set()
    return tuple(
        rule_id
        for rule_id, code in engine.codes.items()
        if not (engine.source == "sarj-iac-lint" and rule_id in protected)
        if policy.allows_rule(
            Diagnostic(code, "", Severity.INFO, engine.source, Location(policy.relative(path)), rule_id)
        )
    )


def _guarded_repository(root: Path, *, staged: bool) -> bool:
    from .iac_guard_contracts import CoreIAC, UnprovenGuardsError  # ruff: ignore[import-outside-top-level] -- validate existing safeguard provenance before selecting any guard-removal fix.

    try:
        return CoreIAC(root, staged=staged).prepare() is not None
    except (ValueError, subprocess.SubprocessError) as exc:
        from .guard_history import undownloaded_history  # ruff: ignore[import-outside-top-level] -- only a failed guard proof asks what this clone lacks.

        if (history := undownloaded_history(root, manifest.load(root), staged=staged)) is None:
            raise UnprovenGuardsError(str(exc)) from exc
        message = f"{exc}\n{history.explanation}"
        raise UnprovenGuardsError(message) from exc


def _declaration_inputs(
    root: Path, paths: Sequence[str], *, policy: Policy, staged: bool, terraform: bool
) -> _ModuleInputs:
    selected = [
        Path(path) for path in paths if Path(path).name.endswith((".tf", ".tf.json")) and policy.allows_path(Path(path))
    ]
    misplaced = {path.parent for path in selected if terraform or _requires_module_proof(path, policy=policy)}
    if not misplaced:
        return _ModuleInputs({}, {})
    directories = {directory: _terraform_names(directory) for directory in misplaced}
    members = tuple(directory / name for directory, names in directories.items() for name in names)
    transaction.validate_targets(root, members)
    inputs = {path: path.read_bytes() for path in members}
    from .iac_module_outputs import staged_module_index  # ruff: ignore[import-outside-top-level] -- reuse the complete staged module proof shared with analysis.

    index = staged_module_index(root, inputs) if staged else None
    return _ModuleInputs(inputs, directories, index)


def _requires_module_proof(path: Path, *, policy: Policy) -> bool:
    from sarj_iac_lint.autofix import fix_source  # ruff: ignore[import-outside-top-level] -- safe Terraform changes require complete source-observation evidence.
    from sarj_iac_lint.rules.canonical_terraform_declarations import CanonicalTerraformDeclarations  # ruff: ignore[import-outside-top-level] -- selected source-semantic project owner.

    if path.suffix != ".tf":
        return False
    source = path.read_text(encoding="utf-8-sig")
    if _allows_declaration_fix(policy, path) and CanonicalTerraformDeclarations().check(path, source):
        return True
    rules = _selected_rules(policy, _native("sarj_iac_lint", "sarj-iac-lint", ()), path, guarded=False)
    return bool(rules) and fix_source(path, source, rule_ids=rules) != source


def _allows_declaration_fix(policy: Policy, path: Path) -> bool:
    return policy.allows_path(path) and policy.allows_rule(
        Diagnostic(
            _DECLARATION_CODE,
            "",
            Severity.INFO,
            "sarj-iac-lint",
            Location(policy.relative(path)),
            "canonical-terraform-declarations",
        )
    )


def _terraform_names(directory: Path) -> tuple[str, ...]:
    return tuple(
        sorted(path.name for path in directory.iterdir() if path.is_file() and path.name.endswith((".tf", ".tf.json")))
    )


def _assert_inputs(root: Path, plan: _FixPlan, *, written: Mapping[Path, bytes]) -> None:
    if plan.index is not None:
        from repo_standards.repository import git_index_identity  # ruff: ignore[import-outside-top-level] -- compare the original selected index before every project write.

        if git_index_identity(root) != plan.index:
            message = "Git index changed during Terraform fix planning; rerun the command"
            raise OSError(message)
    if any(_terraform_names(directory) != names for directory, names in plan.directories.items()):
        message = "Terraform module membership changed during fix planning; rerun the command"
        raise OSError(message)
    for path, contents in plan.inputs.items():
        transaction.assert_expected(root, path, written.get(path, contents))


def _encoding(path: Path, raw: bytes) -> str:
    if path.suffix.lower() in {".py", ".pyi"}:
        from sarj_python_lint import python_source_encoding  # ruff: ignore[import-outside-top-level] -- Python owns cookie and BOM decoding.

        return python_source_encoding(raw)
    return "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"


def _engines(grouped: runner.GroupedPaths, root: Path) -> tuple[_Engine, ...]:
    engines = [
        _native(package, source, paths)
        for package, source, paths in (
            ("sarj_python_lint", _PYTHON_SOURCE, grouped.python),
            ("sarj_sql_lint", "sarj-sql-lint", grouped.sql),
            ("sarj_iac_lint", "sarj-iac-lint", grouped.iac),
        )
        if paths
    ]
    if grouped.text:
        from . import textlint  # ruff: ignore[import-outside-top-level] -- defer textlint import until text files require autofix.

        def fix_text(path: Path, text: str, rules: Sequence[str]) -> str:
            return textlint.fix_source(path, text, rule_ids=rules, root=root)

        engines.append(
            _Engine(
                "sarj-text-lint",
                grouped.text,
                {name: rule.code for name, rule in textlint.REGISTRY.items() if rule.autofix is AutofixPolicy.SAFE},
                fix_text,
            )
        )
    return tuple(engines)


def _native(package: str, source: str, paths: Sequence[str]) -> _Engine:
    registry = import_module(f"{package}.rules")
    fixer = import_module(f"{package}.autofix")
    if not isinstance(registry, _Registry) or not isinstance(fixer, _Fixer):
        msg = f"{package} does not expose the expected safe-fix API"
        raise TypeError(msg)
    codes = {
        name: rule.code
        for name, rule in registry.REGISTRY.items()
        if getattr(  # sarj-noqa: SARJ557 -- Support native plugin rule classes whose legacy metadata omits enabled_by_default.
            rule, "enabled_by_default", True
        )
        and rule.documentation is not None
        and rule.documentation.autofix is AutofixPolicy.SAFE
    }

    def fix(path: Path, text: str, rules: Sequence[str]) -> str:
        return fixer.fix_source(path, text, rule_ids=rules)

    return _Engine(source, paths, codes, fix)
