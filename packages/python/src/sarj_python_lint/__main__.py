from __future__ import annotations

import ast
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache, partial
import json
from pathlib import Path
import stat
import sys
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, NamedTuple

from sarj_rule_contracts import RuleId, iter_source_files
import typer

from sarj_python_lint import __version__
from sarj_python_lint._collector import analysis, retained_allocations, watch_project
from sarj_python_lint._filesystem import atomic_write_text
from sarj_python_lint._prepared_sources import PreparedSourceInputs
from sarj_python_lint._source import read_python_source
from sarj_python_lint.json_boundary import is_object_mapping, parse_json
from sarj_python_lint.rule_base import (
    Diagnostic,
    DiagnosticSubject,
    ProjectRule,
    Rule,
    Severity,
    lifted_suppressions,
    recorded_suppressions,
)
from sarj_python_lint.suppression_policy import PROTECTED_SUPPRESSION_CODES


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence, Set as AbstractSet

    from sarj_rule_contracts import SourceCatalog

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules import REGISTRY as REGISTRY  # ruff: ignore[runtime-import-in-type-checking-block] -- the lazy compatibility export has this type; eager loading would import every rule during help/version.


def _rule_registry() -> Mapping[str, type[Rule]]:
    try:
        return REGISTRY
    except NameError:
        from sarj_python_lint.rules import REGISTRY as _REGISTRY  # ruff: ignore[import-outside-top-level] -- ordinary operations load the canonical owner; legacy module overrides take precedence.

        return _REGISTRY


def __getattr__(name: str) -> object:
    if name == "REGISTRY":
        from sarj_python_lint.rules._registry import REGISTRY as _REGISTRY  # ruff: ignore[import-outside-top-level] -- preserve the published export independently of temporary facade overrides.

        return _REGISTRY
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)


_UNUSED_SUPPRESSION = RuleId("no-unused-suppression")
SKIP_DIR_NAMES = frozenset(
    {
        "node_modules",
        ".venv",
        "venv",
        ".git",
        "dist",
        "build",
        ".next",
        "coverage",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".uv-cache",
        ".mypy_cache",
        ".turbo",
        ".yarn",
        ".pnpm-store",
    }
)

_MAX_FILE_BYTES = 500_000
FROZEN_HANDOFF_PREFIX_FILES = 32
FROZEN_HANDOFF_MIN_FILES = 64


def _checked_size(path: Path, size: int) -> Path:
    if size > _MAX_FILE_BYTES:
        msg = f"selected Python source exceeds {_MAX_FILE_BYTES} bytes: {path}; use an explicit path exclusion for generated source"
        raise ValueError(msg)
    return path


def expand_paths(paths: Sequence[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        try:
            metadata = p.stat()
        except FileNotFoundError as exc:
            msg = f"input does not exist: {p}"
            raise ValueError(msg) from exc
        if stat.S_ISREG(metadata.st_mode):
            out.append(_checked_size(p, metadata.st_size))
            continue
        out.extend(_python_files(p))
    return out


def _python_files(p: Path, *, skip_dirs: frozenset[str] = SKIP_DIR_NAMES) -> list[Path]:
    return sorted(
        _checked_size(child, child.stat().st_size)
        for child in iter_source_files(p, suffixes=frozenset({".py", ".pyi"}), skip_dirs=skip_dirs)
    )


def _canonical_rule_ids(rule_names: Sequence[str]) -> list[RuleId]:
    from sarj_python_lint.rules._runtime_registry import canonical_aliases  # ruff: ignore[import-outside-top-level] -- class-free alias data is needed only by rule selection.

    registry = _rule_registry()
    aliases = canonical_aliases(registry)
    if aliases is None:
        aliases = {
            alias: rule_id
            for rule_id, cls in registry.items()
            if (documentation := cls.documentation) is not None
            for alias in documentation.aliases
        }
    return list(dict.fromkeys(RuleId(name if name in registry else aliases.get(name, name)) for name in rule_names))


def _check(
    rule_names: Sequence[str], paths: Sequence[Path], *, jobs: int = 1, sources: SourceCatalog | None = None
) -> list[Diagnostic]:
    with analysis():
        selected = _canonical_rule_ids(rule_names)
        if _UNUSED_SUPPRESSION not in selected:
            return _check_retained(selected, paths, jobs=jobs, sources=sources)
        from sarj_python_lint.rules import DEFAULT_REGISTRY  # ruff: ignore[import-outside-top-level] -- only unused-suppression judgement needs the default rule set.

        diags = _check_retained([*selected, *DEFAULT_REGISTRY], paths, jobs=jobs, sources=sources)
    from sarj_python_lint.rules._runtime_registry import canonical_rule_codes  # ruff: ignore[import-outside-top-level] -- descriptor codes avoid importing skipped rules.

    registry = _rule_registry()
    codes = canonical_rule_codes(registry, selected)
    if codes is None:
        codes = frozenset(registry[rule_id].code for rule_id in selected)
    return [diagnostic for diagnostic in diags if diagnostic.code in codes]


def _check_retained(
    rule_names: Sequence[str], paths: Sequence[Path], *, jobs: int, sources: SourceCatalog | None
) -> list[Diagnostic]:
    from sarj_python_lint._analysis_session import AnalysisSession  # ruff: ignore[import-outside-top-level] -- construct semantic state only for analysis.
    from sarj_python_lint.rules._paths import clear_path_caches  # ruff: ignore[import-outside-top-level] -- analysis owns semantic cache lifetime.

    registry = _rule_registry()
    rule_ids = _validated_rule_ids(rule_names, registry)
    source_inputs = None if sources is None else PreparedSourceInputs(sources)
    session = AnalysisSession() if source_inputs is None else AnalysisSession(source_inputs=source_inputs)
    clear_path_caches()
    expanded = expand_paths(paths)
    with retained_allocations():
        loaded = (
            _load_python_sources(expanded, sources)
            if source_inputs is None
            else _load_python_sources(expanded, sources, source_inputs=source_inputs)
        )
        session.single_file_analysis = len(loaded) == 1
        rules = _instantiate_applicable_rules(registry, rule_ids, loaded, session)
        session.lazy_project_sources = source_inputs is None or jobs <= 1 or len(loaded) <= 1
        _prepare_project(rules, expanded, loaded, session, source_inputs=source_inputs)
    if (parallel := _parallel_diagnostics(rules, loaded, session, jobs=jobs, source_inputs=source_inputs)) is not None:
        return parallel
    return _check_loaded_serial(
        rules,
        loaded,
        session,
        jobs=jobs,
        run_frozen=lambda remaining, resolutions: _frozen_diagnostics(
            rules, remaining, session, resolutions, jobs=jobs, source_inputs=source_inputs
        ),
    )


def _validated_rule_ids(rule_names: Sequence[str], registry: Mapping[str, type[Rule]]) -> list[RuleId]:
    rule_ids = _canonical_rule_ids(rule_names)
    unknown = [rid for rid in rule_ids if rid not in registry]
    if unknown:
        sys.stderr.write(f"unknown rule(s): {', '.join(unknown)}\n")
        sys.stderr.write(f"available: {', '.join(sorted(registry))}\n")
        raise SystemExit(2)
    return rule_ids


def _instantiate_applicable_rules(
    registry: Mapping[str, type[Rule]],
    rule_ids: Sequence[RuleId],
    loaded: Mapping[Path, str],
    session: AnalysisSession,
) -> list[Rule]:
    from sarj_python_lint.rules._rule_prefilter import filter_applicable_rule_ids  # ruff: ignore[import-outside-top-level] -- skip importing rules that provably cannot match selected targets.
    from sarj_python_lint.rules._runtime_registry import can_prefilter_rules, canonical_rule_codes  # ruff: ignore[import-outside-top-level] -- only skip imports when the runtime registry is canonical.

    if loaded and can_prefilter_rules(registry):
        session.judged_rule_codes = canonical_rule_codes(registry, rule_ids) or frozenset()
        active_rule_ids: Sequence[RuleId] = filter_applicable_rule_ids(rule_ids, loaded)
    else:
        active_rule_ids = rule_ids
    rules = [registry[rid]() for rid in active_rule_ids]
    for rule in rules:
        rule.prepare_session(session)
    return rules


def _check_loaded_serial(
    rules: Sequence[Rule],
    loaded: Mapping[Path, str],
    session: AnalysisSession,
    *,
    jobs: int,
    run_frozen: Callable[
        [dict[Path, str], tuple[tuple[tuple[Path, str | None, int], Path | None], ...]], list[Diagnostic] | None
    ],
) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    pending = list(loaded.items())
    handoff = jobs > 1
    for index, (p, source) in enumerate(pending):
        diags.extend(check_source(rules, p, source, session=session))
        checked = index + 1
        if not handoff or checked < FROZEN_HANDOFF_PREFIX_FILES or len(pending) - checked < FROZEN_HANDOFF_MIN_FILES:
            continue
        handoff = False
        resolutions = session.local_source.recorded_resolutions()
        if (frozen := run_frozen(dict(pending[checked:]), resolutions)) is not None:
            diags.extend(frozen)
            return diags
    return diags


def _load_python_sources(
    paths: Sequence[Path], sources: SourceCatalog | None, *, source_inputs: PreparedSourceInputs | None = None
) -> dict[Path, str]:
    if sources is None:
        return {path: read_python_source(path) for path in paths}
    loaded = {path: read_python_source(path, sources=sources) for path in paths}
    if source_inputs is not None:
        for path in loaded:
            snapshot = sources.get(path)
            if snapshot is not None:
                source_inputs.remember_selected(path, snapshot)
    return loaded


def _prepare_project(
    rules: Sequence[Rule],
    expanded: list[Path],
    loaded: dict[Path, str],
    session: AnalysisSession,
    *,
    source_inputs: PreparedSourceInputs | None,
) -> None:
    project_rules = [rule for rule in rules if isinstance(rule, ProjectRule)]
    if not project_rules:
        return
    from sarj_python_lint.rules._project_index import ProjectIndexSet  # ruff: ignore[import-outside-top-level] -- project rules own project indexing.

    lazy_sources = session.lazy_project_sources
    indexes = (
        ProjectIndexSet.build(expanded, loaded, facts=session.first_party, lazy_sources=lazy_sources)
        if source_inputs is None
        else ProjectIndexSet.build(
            expanded, loaded, facts=session.first_party, source_inputs=source_inputs, lazy_sources=lazy_sources
        )
    )
    session.project = indexes
    watch_project(indexes)
    for rule in project_rules:
        rule.prepare(indexes)


def _parallel_diagnostics(
    rules: Sequence[Rule],
    loaded: Mapping[Path, str],
    session: AnalysisSession,
    *,
    jobs: int,
    source_inputs: PreparedSourceInputs | None,
) -> list[Diagnostic] | None:
    if jobs <= 1 or len(loaded) <= 1:
        return None
    from sarj_python_lint._parallel import check_parallel  # ruff: ignore[import-outside-top-level] -- serial API users do not need multiprocessing.

    if source_inputs is None:
        return check_parallel([type(rule) for rule in rules], loaded, session.project, jobs=jobs, session=session)
    return check_parallel(
        [type(rule) for rule in rules], loaded, session.project, jobs=jobs, source_inputs=source_inputs, session=session
    )


def _frozen_diagnostics(
    rules: Sequence[Rule],
    remaining: Mapping[Path, str],
    session: AnalysisSession,
    resolutions: tuple[tuple[tuple[Path, str | None, int], Path | None], ...],
    *,
    jobs: int,
    source_inputs: PreparedSourceInputs | None,
) -> list[Diagnostic] | None:
    from sarj_python_lint._parallel import FrozenResolutions, check_parallel  # ruff: ignore[import-outside-top-level] -- serial API users do not need multiprocessing.

    if session.project is not None and not session.project.value_origins_complete:
        return None
    frozen = FrozenResolutions(resolutions)
    return check_parallel(
        [type(rule) for rule in rules],
        remaining,
        session.project,
        jobs=jobs,
        source_inputs=source_inputs,
        frozen=frozen,
        session=session,
    )


def check_source(
    rules: Sequence[Rule], p: Path, source: str, *, session: AnalysisSession | None = None
) -> list[Diagnostic]:
    from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- source checks own native AST context construction.

    return check_context(rules, PythonFileContext(p, source, session))


def check_context(rules: Sequence[Rule], context: PythonFileContext) -> list[Diagnostic]:
    if rules and context.tree is None:
        msg = f"selected Python source could not be parsed: {context.path}"
        raise ValueError(msg)
    judges = [rule for rule in rules if rule.id == _UNUSED_SUPPRESSION]
    raw = [diagnostic for rule in rules if rule.id != _UNUSED_SUPPRESSION for diagnostic in rule.check_context(context)]
    with recorded_suppressions() as uses:
        kept = [
            diagnostic for diagnostic in raw if not context.suppressions.is_suppressed(diagnostic.line, diagnostic.code)
        ]
    if judges:
        uses |= _suppressions_that_hide_a_finding(rules, context, raw, uses)
    for judge in judges:
        kept.extend(_unused_suppressions(judge, rules, context, uses))
    return deduplicate_diagnostics(kept, source=context.source, context=context)


def _suppressions_that_hide_a_finding(
    rules: Sequence[Rule], context: PythonFileContext, raw: Sequence[Diagnostic], used: AbstractSet[tuple[int, str]]
) -> set[tuple[int, str]]:
    from sarj_python_lint.rules._suppression_comments import scan_comments_or_none  # ruff: ignore[import-outside-top-level] -- only unused-suppression judgement needs the comment scanner.

    comments = scan_comments_or_none(context.source) or []
    hiding: set[tuple[int, str]] = set()
    for rule in rules:
        candidates = {
            (comment.line, rule.code): comment.col
            for comment in comments
            if rule.code in context.suppressions.codes(comment.line) and (comment.line, rule.code) not in used
        }
        if not candidates or rule.id == _UNUSED_SUPPRESSION:
            continue
        found = _positions(rule, raw)
        if _stays_quiet_without(candidates, rule, context, found):
            continue
        idle: dict[tuple[int, str], int] = {}
        for use, column in candidates.items():
            if _stays_quiet_without(idle | {use: column}, rule, context, found):
                idle[use] = column
            else:
                hiding.add(use)
    return hiding


def _stays_quiet_without(
    exceptions: Mapping[tuple[int, str], int], rule: Rule, context: PythonFileContext, found: Counter[tuple[int, str]]
) -> bool:
    from sarj_python_lint._file_context import PythonFileContext as FreshContext  # ruff: ignore[import-outside-top-level] -- a new context drops what the rule cached under the exceptions.

    lines = context.source.split("\n")
    for (line, _), column in exceptions.items():
        lines[line - 1] = lines[line - 1][: column - 1].rstrip()
    with lifted_suppressions(exceptions.keys()):
        return all(
            _positions(rule, rule.check_context(FreshContext(context.path, source, context.session))) <= found
            for source in (context.source, "\n".join(lines))
        )


def _positions(rule: Rule, diagnostics: Sequence[Diagnostic]) -> Counter[tuple[int, str]]:
    return Counter((item.line, item.message) for item in diagnostics if item.code == rule.code)


def _unused_suppressions(
    judge: Rule, rules: Sequence[Rule], context: PythonFileContext, uses: set[tuple[int, str]]
) -> list[Diagnostic]:
    from sarj_python_lint.rules.no_unused_suppression import NoUnusedSuppression  # ruff: ignore[import-outside-top-level] -- only unused-suppression judgement needs the comment scanner.

    if not isinstance(judge, NoUnusedSuppression):
        return []
    judged = frozenset(rule.code for rule in rules) | context.session.judged_rule_codes
    judge.judge(uses, judged)
    return [
        item for item in judge.check_context(context) if not context.suppressions.is_suppressed(item.line, item.code)
    ]


def analyze(
    rule_ids: Sequence[str],  # sarj-noqa: SARJ093 -- Public parsing boundary accepts raw names.
    paths: Sequence[Path],
    *,
    baseline: Path | None = None,
    root: Path | None = None,
    jobs: int = 1,
    sources: SourceCatalog | None = None,
) -> list[Diagnostic]:
    if jobs < 1:
        msg = "jobs must be at least 1"
        raise ValueError(msg)
    diagnostics = _check(rule_ids, paths, jobs=jobs, sources=sources)
    return diagnostics if baseline is None else _apply_baseline(diagnostics, _read_baseline(baseline), root=root)


_DIAGNOSTIC_PRECEDENCE = MappingProxyType(
    {
        "SARJ006": frozenset({"SARJ530"}),
        "SARJ008": frozenset({"SARJ568"}),
        "SARJ071": frozenset({"SARJ569"}),
        "SARJ556": frozenset({"SARJ421"}),
        "SARJ020": frozenset({"SARJ437"}),
        "SARJ054": frozenset({"SARJ419"}),
        "SARJ448": frozenset({"SARJ419"}),
        "SARJ523": frozenset({"SARJ419"}),
        "SARJ050": frozenset({"SARJ420"}),
        "SARJ084": frozenset({"SARJ050", "SARJ420"}),
        "SARJ085": frozenset({"SARJ420"}),
        "SARJ086": frozenset({"SARJ420"}),
        "SARJ087": frozenset({"SARJ420"}),
        "SARJ088": frozenset({"SARJ050", "SARJ085", "SARJ420"}),
        "SARJ089": frozenset({"SARJ551"}),
        "SARJ092": frozenset({"SARJ086", "SARJ087", "SARJ420"}),
        "SARJ093": frozenset({"SARJ034"}),
        "SARJ094": frozenset({"SARJ008", "SARJ447", "SARJ568"}),
        "SARJ095": frozenset({"SARJ468"}),
        "SARJ099": frozenset({"SARJ420"}),
        "SARJ411": frozenset({"SARJ521"}),
        "SARJ447": frozenset({"SARJ008"}),
        "SARJ450": frozenset({"SARJ521"}),
        "SARJ457": frozenset({"SARJ045", "SARJ526"}),
        "SARJ465": frozenset({"SARJ071", "SARJ569"}),
        "SARJ491": frozenset({"SARJ400"}),
        "SARJ510": frozenset({"SARJ796"}),
        "SARJ573": frozenset({"SARJ530"}),
        "SARJ579": frozenset({"SARJ592"}),
        "SARJ584": frozenset({"SARJ468"}),
        "SARJ611": frozenset({"SARJ530"}),
        "SARJ613": frozenset({"SARJ530"}),
        "SARJ643": frozenset({"SARJ530"}),
    }
)

_ADVISORY_PRECEDENCE = frozenset({("SARJ611", "SARJ530")})

_DOCSTRING_PRECEDENCE_CODES = frozenset(
    {"SARJ050", "SARJ084", "SARJ085", "SARJ086", "SARJ087", "SARJ088", "SARJ092", "SARJ099"}
)


class _OwnerLocation(NamedTuple):
    line: int
    column: int


@dataclass(frozen=True, slots=True)
class _DiagnosticOwners:
    docstrings: Mapping[int, _OwnerLocation]
    signatures: Mapping[int, _OwnerLocation]
    fields: tuple[ast.AnnAssign, ...]

    def location(self, diagnostic: Diagnostic) -> _OwnerLocation:
        if diagnostic.code == "SARJ568":
            if diagnostic.subject is DiagnosticSubject.RETURN:
                return _OwnerLocation(*self.signatures.get(diagnostic.line, (diagnostic.line, diagnostic.col)))
            return _OwnerLocation(diagnostic.line, diagnostic.col)
        if diagnostic.code in {"SARJ400", "SARJ491"}:
            return _field_owner_location(diagnostic, self.fields)
        owners = (
            self.signatures
            if diagnostic.code in {"SARJ008", "SARJ034", "SARJ093", "SARJ094", "SARJ447"}
            else self.docstrings
        )
        return _OwnerLocation(*owners.get(diagnostic.line, (diagnostic.line, diagnostic.col)))

    def presence(self, diags: Sequence[Diagnostic]) -> dict[tuple[Path, int, int], dict[str, set[Severity]]]:
        present: dict[tuple[Path, int, int], dict[str, set[Severity]]] = {}
        for diagnostic in diags:
            if diagnostic.code == "SARJ094" and diagnostic.subject is not DiagnosticSubject.RETURN:
                continue
            location = self.location(diagnostic)
            by_code = present.setdefault((diagnostic.path, location.line, location.column), {})
            by_code.setdefault(diagnostic.code, set()).add(diagnostic.severity)
        return present


def deduplicate_diagnostics(
    diags: list[Diagnostic], *, source: str | None = None, context: PythonFileContext | None = None
) -> list[Diagnostic]:
    codes = frozenset(diagnostic.code for diagnostic in diags)
    needs_docstring_owners = ("SARJ092" in codes and not codes.isdisjoint(_DIAGNOSTIC_PRECEDENCE["SARJ092"])) or (
        "SARJ420" in codes and not codes.isdisjoint(_DOCSTRING_PRECEDENCE_CODES)
    )
    needs_signature_owners = (
        ("SARJ568" in codes and not codes.isdisjoint({"SARJ008", "SARJ094"}))
        or ("SARJ093" in codes and "SARJ034" in codes)
        or ("SARJ447" in codes and "SARJ008" in codes)
        or ("SARJ094" in codes and not codes.isdisjoint(_DIAGNOSTIC_PRECEDENCE["SARJ094"]))
    )
    needs_composition_owners = {"SARJ066", "SARJ457"} <= codes
    needs_field_owners = {"SARJ400", "SARJ491"} <= codes
    needs_outcome_owners = {"SARJ510", "SARJ571"} <= codes
    tree = (
        _diagnostic_owner_tree(source, context)
        if needs_docstring_owners
        or needs_signature_owners
        or needs_composition_owners
        or needs_field_owners
        or needs_outcome_owners
        else None
    )
    diags = _deduplicate_test_composition(diags, tree)
    diags = _deduplicate_outcome_variants(diags, tree)
    diags = _deduplicate_field_consensus(diags)
    owners = _DiagnosticOwners(
        docstrings=_docstring_owner_locations(tree) if needs_docstring_owners else {},
        signatures=_function_signature_owner_locations(tree) if needs_signature_owners else {},
        fields=_field_owners(tree) if needs_field_owners else (),
    )

    suppressed = _suppressed_diagnostics(owners.presence(diags))
    return [
        diagnostic
        for diagnostic in diags
        if (
            (
                (
                    diagnostic.path,
                    owners.location(diagnostic).line,
                    owners.location(diagnostic).column,
                ),
                diagnostic.code,
                diagnostic.severity,
            )
            not in suppressed
        )
    ]


def _diagnostic_owner_tree(source: str | None, context: PythonFileContext | None) -> ast.Module | None:
    if source is None:
        return None
    if context is not None and context.source == source:
        return context.tree
    with suppress(SyntaxError):
        return ast.parse(source)
    return None


def _deduplicate_field_consensus(diags: list[Diagnostic]) -> list[Diagnostic]:
    consensus = {(item.path, item.line) for item in diags if item.subject is DiagnosticSubject.FIELD_TYPE_CONSENSUS}
    if not consensus:
        return diags
    owned = {
        (item.path, item.line)
        for item in diags
        if item.code in {"SARJ573", "SARJ613", "SARJ643"}
        or (item.code == "SARJ530" and item.severity is Severity.ERROR)
    }
    suggested = consensus - owned
    return [
        item
        for item in diags
        if not (
            (item.subject is DiagnosticSubject.FIELD_TYPE_CONSENSUS and (item.path, item.line) in owned)
            or (item.code == "SARJ530" and item.severity is Severity.WARNING and (item.path, item.line) in suggested)
        )
    ]


def _field_owners(tree: ast.Module | None) -> tuple[ast.AnnAssign, ...]:
    if tree is None:
        return ()
    return tuple(node for node in ast.walk(tree) if isinstance(node, ast.AnnAssign))


def _field_owner_location(diagnostic: Diagnostic, fields: tuple[ast.AnnAssign, ...]) -> _OwnerLocation:
    location = (diagnostic.line, diagnostic.col - 1)
    for field in fields:
        start = (field.lineno, field.col_offset)
        end = (field.end_lineno or field.lineno, field.end_col_offset or field.col_offset)
        if start <= location < end:
            return _OwnerLocation(field.lineno, field.col_offset + 1)
    return _OwnerLocation(diagnostic.line, diagnostic.col)


def _deduplicate_test_composition(diags: list[Diagnostic], tree: ast.Module | None) -> list[Diagnostic]:
    codes = {diagnostic.code for diagnostic in diags}
    if tree is None or not {"SARJ066", "SARJ457"} <= codes:
        return diags
    whole_tests = {
        (diagnostic.path, diagnostic.line): diagnostic.severity for diagnostic in diags if diagnostic.code == "SARJ066"
    }
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]

    def redundant(diagnostic: Diagnostic) -> bool:
        if diagnostic.code != "SARJ457":
            return False
        owners = [node for node in functions if node.lineno <= diagnostic.line <= (node.end_lineno or node.lineno)]
        if not owners:
            return False
        owner = max(owners, key=lambda node: node.lineno)
        severity = whole_tests.get((diagnostic.path, owner.lineno))
        return severity is not None and (severity is Severity.ERROR or diagnostic.severity is Severity.WARNING)

    return [diagnostic for diagnostic in diags if not redundant(diagnostic)]


def _deduplicate_outcome_variants(diags: list[Diagnostic], tree: ast.Module | None) -> list[Diagnostic]:
    if tree is None or not {"SARJ510", "SARJ571"} <= {diagnostic.code for diagnostic in diags}:
        return diags
    proven = _proven_outcome_models(diags, tree)
    return [
        diagnostic
        for diagnostic in diags
        if not (
            diagnostic.code == "SARJ571"
            and any(_model_contains_line(model, diagnostic.line) for model in proven.get(diagnostic.path, ()))
        )
    ]


def _proven_outcome_models(diags: Sequence[Diagnostic], tree: ast.Module) -> dict[Path, list[ast.ClassDef]]:
    models = tuple(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef))
    proven: dict[Path, list[ast.ClassDef]] = {}
    for diagnostic in diags:
        if diagnostic.code == "SARJ510" and diagnostic.severity is Severity.ERROR:
            proven.setdefault(diagnostic.path, []).extend(
                model for model in models if _model_contains_line(model, diagnostic.line)
            )
    return proven


def _model_contains_line(model: ast.ClassDef, line: int) -> bool:
    return model.lineno <= line <= (model.end_lineno or model.lineno)


def _suppressed_diagnostics(
    present: Mapping[tuple[Path, int, int], dict[str, set[Severity]]],
) -> set[tuple[tuple[Path, int, int], str, Severity]]:
    return {
        (location, generic, severity)
        for location, codes in present.items()
        for generic, severity in _suppressed_codes(codes)
    }


def _suppressed_codes(codes: Mapping[str, set[Severity]]) -> set[tuple[str, Severity]]:
    suppressed = _precedence_suppressions(codes)
    if "SARJ094" in codes:
        suppressed.update(_route_contract_suppressions(codes))
    if _typed_docstring_warning_is_superseded(codes):
        suppressed.add(("SARJ092", Severity.WARNING))
    return suppressed


def _precedence_suppressions(codes: Mapping[str, set[Severity]]) -> set[tuple[str, Severity]]:
    suppressed: set[tuple[str, Severity]] = set()
    for specific, generics in _DIAGNOSTIC_PRECEDENCE.items():
        if specific not in codes:
            continue
        specific_severities = codes[specific]
        for generic in generics:
            for generic_severity in codes.get(generic, set()):
                if (
                    generic_severity is Severity.WARNING
                    or Severity.ERROR in specific_severities
                    or (specific, generic) in _ADVISORY_PRECEDENCE
                ):
                    suppressed.add((generic, generic_severity))
    return suppressed


def _route_contract_suppressions(codes: Mapping[str, set[Severity]]) -> set[tuple[str, Severity]]:
    return {
        (generic, severity) for generic in _DIAGNOSTIC_PRECEDENCE["SARJ094"] for severity in codes.get(generic, set())
    }


def _typed_docstring_warning_is_superseded(codes: Mapping[str, set[Severity]]) -> bool:
    if Severity.WARNING not in codes.get("SARJ092", set()):
        return False
    return any(Severity.ERROR in codes.get(generic, set()) for generic in ("SARJ086", "SARJ087"))


def _function_signature_owner_locations(tree: ast.Module | None) -> dict[int, _OwnerLocation]:
    if tree is None:
        return {}
    owners: dict[int, _OwnerLocation] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body_line = node.body[0].lineno if node.body else node.lineno + 1
        end_line = max(node.lineno, body_line - 1)
        owners.update(dict.fromkeys(range(node.lineno, end_line + 1), _OwnerLocation(node.lineno, node.col_offset + 1)))
    return owners


def _docstring_owner_locations(tree: ast.Module | None) -> dict[int, _OwnerLocation]:
    if tree is None:
        return {}
    owners: dict[int, _OwnerLocation] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) or not node.body:
            continue
        expression = node.body[0]
        if not (
            isinstance(expression, ast.Expr)
            and isinstance(expression.value, ast.Constant)
            and isinstance(expression.value.value, str)
        ):
            continue
        location = _OwnerLocation(expression.lineno, expression.col_offset + 1)
        lines = range(expression.lineno, (expression.end_lineno or expression.lineno) + 1)
        owners.update(dict.fromkeys(lines, location))
    return owners


@dataclass
class _Result:
    code: int = 0


def _explain(wanted: str) -> int:
    registry = _rule_registry()
    key = wanted.strip()
    cls = registry.get(key) or next((c for c in registry.values() if c.code.upper() == key.upper()), None)
    if cls is None:
        sys.stderr.write(f"unknown rule: {wanted}\navailable: {', '.join(sorted(registry))}\n")
        return 2
    sys.stdout.write(f"{cls.code}  {cls.id}\n{cls.description}\nexamples: {cls.examples_url()}\n")
    return 0


def _baseline_counts(diags: Sequence[Diagnostic]) -> dict[str, dict[str, int]]:
    normalize_path = lru_cache(maxsize=1)(_baseline_path)
    counts: dict[str, dict[str, int]] = {}
    for d in diags:
        if d.severity is Severity.WARNING or d.code in PROTECTED_SUPPRESSION_CODES:
            continue
        key = normalize_path(d.path)
        counts.setdefault(key, {})
        counts[key][d.code] = counts[key].get(d.code, 0) + 1
    return counts


def _baseline_path(  # sarj-noqa: SARJ760 -- sarj-iac-lint has its own CLI and does not depend on sarj-python-lint.
    path: Path, *, root: Path | None = None
) -> str:
    try:
        return path.resolve().relative_to((Path.cwd() if root is None else root).resolve()).as_posix()
    except ValueError:
        return str(path)


def _read_baseline(path: Path) -> dict[str, dict[str, int]]:
    raw = parse_json(path.read_text(encoding="utf-8"))
    if not is_object_mapping(raw):
        msg = "baseline must be an object of file paths and diagnostic counts"
        raise ValueError(msg)
    counts: dict[str, dict[str, int]] = {}
    for file_key, per_code in raw.items():
        if not isinstance(file_key, str) or not file_key or not is_object_mapping(per_code):
            msg = "baseline entries must map non-empty file paths to diagnostic counts"
            raise ValueError(msg)
        validated: dict[str, int] = {}
        for code, count in per_code.items():
            if (
                not isinstance(code, str)
                or not code
                or not isinstance(count, int)
                or isinstance(count, bool)
                or count < 0
            ):
                msg = "baseline counts must map non-empty diagnostic codes to non-negative integers"
                raise ValueError(msg)
            validated[code] = count
        counts[file_key] = validated
    return counts


def _apply_baseline(
    diags: Sequence[Diagnostic],
    baseline: Mapping[str, dict[str, int]],
    *,
    root: Path | None = None,
) -> list[Diagnostic]:
    normalize_path = lru_cache(maxsize=1)(partial(_baseline_path, root=root))
    seen: Counter[tuple[str, str]] = Counter()
    out: list[Diagnostic] = []
    for d in diags:
        if d.severity is Severity.WARNING or d.code in PROTECTED_SUPPRESSION_CODES:
            out.append(d)
            continue
        path_key = normalize_path(d.path)
        key = (path_key, d.code)
        seen[key] += 1
        allowance = max(
            baseline.get(path_key, {}).get(d.code, 0),
            baseline.get(str(d.path), {}).get(d.code, 0),
        )
        if seen[key] > allowance:
            out.append(d)
    return out


def _run_check(
    rule: Sequence[str], files: Sequence[Path], baseline: Path | None, update_baseline: Path | None, *, jobs: int
) -> int:
    try:
        diags = analyze(rule, files, jobs=jobs)
    except (OSError, ValueError, SyntaxError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if update_baseline is not None:
        counts = _baseline_counts(diags)
        blocking = sum(d.severity is Severity.ERROR for d in diags)
        warnings = len(diags) - blocking
        try:
            atomic_write_text(update_baseline, json.dumps(counts, indent=2, sort_keys=True) + "\n")
        except OSError as exc:
            sys.stderr.write(f"error: cannot write baseline {update_baseline}: {exc}\n")
            return 2
        sys.stdout.write(
            f"baseline written: {update_baseline} "
            f"({blocking} blocking diagnostics over {len(counts)} files; {warnings} warnings excluded)\n"
        )
        return 0
    if baseline is not None:
        try:
            diags = _apply_baseline(diags, _read_baseline(baseline))
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"error: invalid baseline {baseline}: {exc}\n")
            return 2
    for d in diags:
        sys.stdout.write(d.format() + "\n")
    return 1 if any(d.severity is Severity.ERROR for d in diags) else 0


app = typer.Typer(
    help="Custom Python lint rules.",
    add_completion=False,
    no_args_is_help=False,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _show_version(*, value: bool) -> None:
    if value:
        sys.stdout.write(f"sarj-python-lint {__version__}\n")
        raise typer.Exit


@app.callback()
def _root(
    *,
    _version: Annotated[bool, typer.Option("--version", callback=_show_version, is_eager=True)] = False,
) -> None:
    pass


@app.command("list-rules", help="List available rule IDs.")
def _list_rules() -> None:
    for rid, cls in sorted(_rule_registry().items()):
        inst = cls()
        sys.stdout.write(f"{inst.code:8}  {rid:40}  {inst.description}\n")


@app.command("explain", help="Print one rule's summary and the links to its examples and evidence.")
def _explain_command(
    context: typer.Context, which: Annotated[str, typer.Argument(metavar="rule", help="Rule ID or SARJ code.")]
) -> None:
    context.ensure_object(_Result).code = _explain(which)


@app.command("check", help="Run rules over files.")
def _check_command(
    context: typer.Context,
    files: Annotated[list[Path], typer.Argument()],
    rule: Annotated[list[str], typer.Option("--rule", help="Rule ID (repeat for multiple).")],
    *,
    baseline: Annotated[
        Path | None, typer.Option(help="Per-file shrink-only baseline JSON: {path: {CODE: count}}.")
    ] = None,
    update_baseline: Annotated[
        Path | None, typer.Option(help="Write current per-file diagnostic counts to JSON and exit 0.")
    ] = None,
    fix: Annotated[
        bool, typer.Option("--fix", help="Apply proven safe fixes before checking the remaining diagnostics.")
    ] = False,
    jobs: Annotated[
        int,
        typer.Option(
            min=1, help="Analysis worker budget; default is serial. Batches under 512 files use at most 2 workers."
        ),
    ] = 1,
) -> None:
    if fix:
        from sarj_python_lint.autofix import fix_paths  # ruff: ignore[import-outside-top-level] -- load mutation support only for an explicit fix request.

        registry = _rule_registry()
        canonical = _canonical_rule_ids(rule)
        unknown = [rule_id for rule_id in canonical if rule_id not in registry]
        if unknown:
            context.ensure_object(_Result).code = _run_check(rule, files, baseline, update_baseline, jobs=jobs)
            return
        try:
            fix_paths(files, rule_ids=canonical)
        except (OSError, ValueError, SyntaxError, UnicodeError) as exc:
            sys.stderr.write(f"error: {exc}\n")
            context.ensure_object(_Result).code = 2
            return
    context.ensure_object(_Result).code = _run_check(rule, files, baseline, update_baseline, jobs=jobs)


@app.command("rename-store-methods", help="Rename store methods that repeat the entity, with every caller.")
def _rename_store_methods_command(
    context: typer.Context,
    root: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            help="Root of the complete Python tree. Callers outside it, in virtual environment, node_modules or cache folders, or in files not ending in .py or .pyi are not seen, and neither is a library that calls a store it is given. An untyped receiver is matched by its name, so type check the result.",
        ),
    ],
    *,
    method: Annotated[
        list[str] | None, typer.Option("--method", help="Reported method name to rename (repeat for multiple).")
    ] = None,
    write: Annotated[bool, typer.Option("--write", help="Apply the planned renames.")] = False,
) -> None:
    from sarj_python_lint._store_method_renames import apply_renames, plan_renames, read_tree  # ruff: ignore[import-outside-top-level] -- load rename support only for this explicit request.

    try:
        sources = read_tree(_python_files(root, skip_dirs=SKIP_DIR_NAMES - {"build", "coverage", "dist"}))
        plan = plan_renames(sources, methods=method or ())
        if write:
            apply_renames(sources, plan)
    except (OSError, ValueError, SyntaxError, UnicodeError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        context.ensure_object(_Result).code = 2
        return
    for rename in plan.renames:
        sys.stdout.write(
            f"{'renamed' if write else 'would rename'} {rename.old} -> {rename.new} "
            f"({rename.places} places in {rename.files} files): {', '.join(rename.owners)}\n"
        )
    for skip in plan.skipped:
        sys.stdout.write(f"skipped {skip.old}: {skip.reason}\n")


def main(argv: list[str] | None = None) -> int:
    result = _Result()
    try:
        app(args=argv, prog_name="sarj-python-lint", obj=result)
    except SystemExit as exc:
        if exc.code != 0:
            raise
    return result.code


if __name__ == "__main__":
    sys.exit(main())
