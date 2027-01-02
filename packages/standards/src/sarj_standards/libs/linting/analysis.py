from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from hashlib import sha256
from itertools import product
import os
from pathlib import Path
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- report bounded immutable Git provenance failures.
import time
from typing import TYPE_CHECKING, ClassVar, Final, Literal, NamedTuple, Protocol, final, override, runtime_checkable

from sarj_rule_contracts import SourceCatalog, SourceSnapshot

from sarj_standards.libs.diagnostics import (
    AnalysisReport,
    AnalyzerId,
    Completion,
    Conclusion,
    CoverageNotice,
    Diagnostic,
    ExecutionIssue,
    Fix,
    FixSafety,
    InvocationId,
    Location,
    Position,
    Region,
    Severity,
    SourceDocument,
    TextEdit,
    ToolReport,
    diagnostic_fingerprint,
)
from sarj_standards.libs.diagnostics.failure import failure_text
from sarj_standards.libs.filesystem import contained_path as _contained_path
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelection

from .process import current_cancellation, initialize_process_cancellation, raise_if_cancelled
from .read_tracking import tracked_reads
from .result_cache import (
    KEEP_PER_UNIT,
    CachedResult,
    ResultCache,
    TrackedResult,
    UnknownInputsError,
    cached_python_analysis,
    cached_tracked_analysis,
    executable_identity,
    file_identity,
    notice_outcomes,
)
from .runner import KOTLIN_TEXT_RULES, SKILL_TEXT_RULES, GroupedPaths, NativePackage, group_paths


_MILLISECONDS_PER_SECOND = 1_000


_PARALLEL_PYTHON_FILES = 512
_DAILY_PYTHON_RULES = frozenset({"require-entry-point-lifecycle", "no-expired-entry-point"})
_IAC_OUTPUTS_TOOL = "sarj-iac-lint/module-outputs"
_POST_CREATE_FINGERPRINT_ANCHOR = (
    "POST already means create; name the collection (POST /tickets) instead of a create, add or new segment, "
    "and use PUT for an upsert."
)

_EXCEPTION_PROPAGATION_FINGERPRINT_ANCHOR = (
    "This handler only copies the caught message into a generic error; review letting the original "
    "exception propagate while preserving intentional boundary contracts."
)
_NON_BLANK_VALIDATOR_FINGERPRINT_ANCHOR = (
    "This field validator rejects blank text; annotate the field with one shared alias such as "
    "`NonEmptyStr = Annotated[str, StringConstraints(pattern=r'\\S')]`, adding strip_whitespace=True only when trimming is intended."
)
_AGENT_INSTRUCTION_BUDGET_FINGERPRINT_ANCHOR = "Keep agent instructions within 1,000 words."
_LINE_REFERENCE = re.compile(r"(\bline |(?:\.(?:py|[cm]?tsx?)|<path>):)\d+")
_LINE_REFERENCE_RULES = frozenset(
    {
        ("oxlint", "@sarj/no-duplicate-module-constant"),
        ("oxlint", "@sarj/no-duplicate-module-function"),
        ("oxlint", "@sarj/no-duplicate-type-declaration"),
        ("oxlint", "@sarj/no-redeclared-zod-brand"),
        ("oxlint", "@sarj/prefer-shared-zod-constraint"),
        ("sarj-python-lint", "duplicate-module-helper"),
        ("sarj-python-lint", "duplicate-pytest-fixture-params"),
        ("sarj-python-lint", "no-duplicate-dunder-all-entry"),
        ("sarj-python-lint", "no-empty-string-absence-default"),
        ("sarj-python-lint", "no-provably-dead-mock-configuration"),
        ("sarj-python-lint", "no-repeated-structured-string-literal"),
        ("sarj-python-lint", "no-repeated-test-body"),
        ("sarj-python-lint", "stepdown"),
        ("sarj-sql-lint", "combine-alter-table"),
        ("sarj-sql-lint", "mixed-migration-phases"),
    }
)
_PEER_LISTS: Final[Mapping[str, re.Pattern[str]]] = {
    "oxlint:@sarj/no-layout-copy-in-loading": re.compile(r"^\d+ |(?<= class lists from ).*$"),
    "sarj-python-lint:no-duplicate-test-record-factory": re.compile(
        r"(?<=, like )\d+ (?=other test modules )|(?<= other test modules) \([^)]*\)(?=;)"
    ),
    "sarj-python-lint:prefer-package-for-module-family": re.compile(
        r"(?<= is one of )\d+ |(?<= linked by imports) \(.*$"
    ),
}
_RULE_MEASURES: Final[Mapping[str, re.Pattern[str]]] = {
    "oxlint:complexity": re.compile(r"has a complexity of (\d+)\."),
    "oxlint:max-classes-per-file": re.compile(r"has too many classes \((\d+)\)"),
    "oxlint:max-depth": re.compile(r"nested too deeply \((\d+)\)"),
    "oxlint:max-lines": re.compile(r"has too many lines \((\d+)\)"),
    "oxlint:max-lines-per-function": re.compile(r"has too many lines \((\d+)\)"),
    "oxlint:max-nested-callbacks": re.compile(r"nested callbacks \((\d+)\)"),
    "oxlint:max-params": re.compile(r"has too many parameters \((\d+)\)"),
    "oxlint:max-statements": re.compile(r"has too many statements \((\d+)\)"),
    "oxlint:oxc/no-barrel-file": re.compile(r"^Barrel file detected, (\d+) modules are loaded"),
    "sarj-iac-lint:expression-complexity": re.compile(r" complexity (\d+) exceeds "),
    "sarj-python-lint:no-unimplemented-test-double": re.compile(r"` stubs (\d+) methods with "),
    "sarj-python-lint:no-wide-interface": re.compile(r"` declares (\d+) operations;"),
    "sarj-python-lint:pytest-test-size-budget": re.compile(r"` has (\d+) statements;"),
}
_FORMER_MESSAGES: Final[Mapping[str, str]] = {
    "oxlint:@sarj/no-busy-label-in-closing-action": (
        "`AlertDialogAction` closes the dialog immediately on click, so this busy label or indicator never shows and "
        "failures can be hidden. Call `event.preventDefault()` in `onClick` and close after the work settles, or use a "
        "regular `Button` instead."
    ),
    "oxlint:@sarj/no-client-side-data-fetching": (
        "Avoid direct data fetching inside useEffect / useLayoutEffect. This causes waterfalls and layout shifts. "
        "Prefer React Server Components, Server Actions, or client-side caching libraries like SWR or React Query."
    ),
    "oxlint:@sarj/no-log-only-catch": (
        "Empty catch silently swallows the error. Rethrow it, handle it, or add a comment explaining why it is safe to "
        "ignore."
    ),
    "oxlint:@sarj/no-unnecessary-div-wrapper": (
        "This bare `<div>` has no attributes and wraps a single JSX element. Remove the redundant wrapper node or add "
        "the layout/semantic attributes it requires."
    ),
    "oxlint:@sarj/no-raw-content-type-comparison": (
        "HTTP `Content-Type` headers can include optional whitespace and parameters such as `; charset=utf-8`. "
        'Extract, trim, and lowercase the media type first (`(contentType ?? "").split(";", 1)[0]?.trim().toLowerCase() ?? ""`), '
        "or match with a case-insensitive regular expression allowing optional whitespace before `;` "
        "(e.g. `/^application\\/json(?:\\s*;|$)/i`)."
    ),
    "oxlint:@sarj/no-silent-zod-recovery": (
        "Rows that fail this safeParse vanish from the list, so a producer change hides real records. Parse with "
        "`z.array(RowSchema)` and fail the page, or keep each failed row as an explicit unreadable entry."
    ),
    "oxlint:@sarj/no-split-sql-writes": (
        "Each of these SQL writes commits alone, so a failure between them leaves half of the change. Send them "
        "together: `batch([...])` on D1, a transaction elsewhere."
    ),
    "oxlint:@sarj/require-camelcase-properties": "Property `{name}` must use camelCase outside an external contract.",
    "sarj-iac-lint:no-increase-over-log-metric": (
        "increase() over a log-based user metric returns nothing on a sparse series; use sum_over_time instead"
    ),
    "sarj-iac-lint:prefer-terraform-data": (
        "null_resource needs the hashicorp/null provider; use the built-in terraform_data with triggers_replace and a "
        "moved block"
    ),
    "sarj-python-lint:acquire-before-try": (
        "Move the resource acquisition immediately before or inside the try block that releases it; an await between "
        "acquire and try can cancel before cleanup runs."
    ),
    "sarj-python-lint:fakes-in-shared-location": (
        "named top-level test double `{name}` may need shared ownership; move it only when reused across modules, "
        "otherwise keep it local with an exact SARJ428 suppression and rationale"
    ),
    "sarj-python-lint:prefer-immutable-module-constant": (
        "uppercase module dictionary `{name}` should declare constant intent with Final[dict[K, V]]; "
        "Final prevents reassignment in type-checked code but does not freeze dictionary contents."
    ),
    "sarj-python-lint:no-permissive-pydantic-input-config": (
        "`{name}` is settings with `extra='allow'`, so every unrelated environment or dotenv key is kept on it; "
        "use `extra='ignore'`."
    ),
    "sarj-python-lint:no-uninspected-speech-handle-await": (
        "This waits for speech and never checks whether it was heard, then {name} acts as if it was. "
        "A failed or interrupted utterance completes the wait normally. "
        "Before {name}, check handle.exception() is None and that the speech was not interrupted."
    ),
}
_FORMER_WORDING: Final[Mapping[str, tuple[str, str]]] = {
    "sarj-python-lint:no-copied-record-expression": (
        "give that property a public name and read it.",
        "read that property.",
    ),
    "sarj-python-lint:no-numbered-row-columns": (
        "give each selected expression an alias and read `result.named_results()`.",
        "let the driver match columns by name, for example with `class_row(Model)`.",
    ),
    "sarj-python-lint:no-unimplemented-test-double": (
        (
            "let the code under test take a small role Protocol the double implements fully, or use "
            "create_autospec(Contract, instance=True, spec_set=True) and assert the other methods were not called."
        ),
        "use create_autospec(Contract, instance=True, spec_set=True) and configure the methods the test uses.",
    ),
}
_ADDED_TEXT: Final[Mapping[str, str]] = {
    "oxlint:@sarj/no-silent-zod-recovery": " Check deployed values first",
    "sarj-iac-lint:no-authoritative-iam": ". Destroying it ",
    "sarj-iac-lint:no-ignored-declared-attribute": ". Read the plan ",
    "sarj-iac-lint:no-terraform-comments": " A Semgrep directive ",
    "sarj-iac-lint:no-string-absence-sentinel": " Change every caller and reader together:",
    "sarj-iac-lint:require-cloud-sql-encrypted-connections": ". First ",
    "sarj-iac-lint:require-namespace-pod-security-level": ". If pods already run there, ",
    "sarj-python-lint:no-empty-string-absence-default": " and is checked for absence at ",
    "sarj-python-lint:no-guarded-flag-pair": " Because `",
    "sarj-python-lint:no-model-dump-revalidate": " That skips the source's",
    "sarj-python-lint:no-nullable-collaborator": " But outside tests every `",
    "sarj-python-lint:no-permissive-pydantic-input-config": " First check what deployed callers send",
    "sarj-python-lint:prefer-declarative-batch-validation": "; or use a named RootModel[list[",
    "sarj-python-lint:prefer-model-validate-json": " Check ",
    "sarj-python-lint:require-explicit-service-contract": " Name the ABC `",
}
_RATCHET_SEARCH_SPAN = 10_000
_REPLACED_PORT_EVIDENCE = "is typed directly by production classes and replaced in tests by a subclass or mock spec"
_MAX_FORMER_PORT_CONSUMERS = 40
_MAX_FORMER_PORT_DOUBLES = 10
IAC_PROJECT_RULES: Final = frozenset(
    {
        "no-dead-environment-input",
        "no-delayed-module-reads",
        "no-unreachable-environment-default",
        "no-unused-module-default",
        "no-unused-module-inputs",
        "no-unused-module-outputs",
    }
)


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from typing import Self

    from sarj_iac_lint.guard_contracts import GuardContracts
    from sarj_python_lint.rule_base import Fix as PythonFix

    from . import textlint
    from .iac_module_outputs import ModuleOutputSources
    from .policy import Policy


class _DiagnosticKey(NamedTuple):
    source: str
    code: str
    path: str
    line: int
    character: int
    end_line: int
    end_character: int
    severity: str
    message: str


@runtime_checkable
class _NativeDiagnostic(Protocol):
    @property
    def path(self) -> Path: ...

    @property
    def line(self) -> int: ...

    @property
    def col(self) -> int: ...

    @property
    def code(self) -> str: ...

    @property
    def message(self) -> str: ...


@runtime_checkable
class _ColumnEncodingDiagnostic(Protocol):
    @property
    def column_encoding(self) -> object: ...


@runtime_checkable
class _SeverityDiagnostic(Protocol):
    @property
    def severity(self) -> object: ...


@runtime_checkable
class _BaselineDiagnostic(Protocol):
    @property
    def baselineable(self) -> bool: ...


@runtime_checkable
class _ScopedDiagnostic(Protocol):
    @property
    def end_line(self) -> int | None: ...


@runtime_checkable
class _FixDiagnostic(Protocol):
    @property
    def fixes(self) -> tuple[PythonFix, ...]: ...


class _RuleMetadata(Protocol):
    @property
    def code(self) -> str: ...

    @property
    def id(self) -> str: ...

    @property
    def description(self) -> str: ...


class _NativeAnalyzer(Protocol):
    def __call__(
        self, rule_ids: Sequence[str], paths: list[Path], *, sources: SourceCatalog | None = None
    ) -> Sequence[_NativeDiagnostic]: ...


class _LoadedNative(NamedTuple):
    analyze: _NativeAnalyzer
    registry: Mapping[str, type[_RuleMetadata]]


class _NativeRuleMetadata(NamedTuple):
    rule_id: str
    description: str


@final
class _RevisionSources(SourceCatalog):
    def __init__(self, revision: Mapping[Path, bytes]) -> None:
        super().__init__()
        self._revision = revision
        self._captured: dict[Path, SourceSnapshot] = {}

    @override
    def capture(self, path: Path) -> SourceSnapshot:
        if (snapshot := self.get(path)) is not None:
            return snapshot
        raw = self._revision.get(path.resolve())
        if raw is None:
            return super().capture(path)
        snapshot = SourceSnapshot(path, raw)
        self._captured[path] = snapshot
        return snapshot

    @override
    def get(self, path: Path) -> SourceSnapshot | None:
        return self._captured.get(path) or super().get(path)


@dataclass(frozen=True, slots=True)
class _ProjectFindings:
    native: tuple[_NativeDiagnostic, ...]
    issues: tuple[ExecutionIssue, ...]


def analyze(
    files: Sequence[str],
    *,
    root: Path,
    python_baseline: Path | None = None,
    policy: Policy | None = None,
    grouped: GroupedPaths | None = None,
    rule_selection: RuleSelection | None = None,
    python_jobs: int = 1,
    staged: bool = False,
    use_guard_contracts: bool = True,
    module_summaries: bool = False,
    revision: Mapping[Path, bytes] | None = None,
    python_rules: frozenset[RuleId] | None = None,
) -> AnalysisReport:
    root = root.resolve()
    try:
        contained = tuple(_contained_path(item, root) for item in files)
        routed = grouped if grouped is not None else group_paths(contained, policy=policy)
    except (OSError, ValueError) as exc:
        issue = ExecutionIssue("sarj-standards", "invalid-input", str(exc).replace(str(root), "."))
        tool = ToolReport("sarj-standards", Completion.FAILED, issues=(issue,))
        return AnalysisReport(root, Completion.FAILED, Conclusion.INCONCLUSIVE, (tool,))

    sources = SourceCatalog() if revision is None else _RevisionSources(revision)
    reports = _collect_native_reports(
        routed,
        root=root,
        sources=sources,
        python_baseline=python_baseline,
        policy=policy,
        rule_selection=rule_selection,
        python_jobs=python_jobs,
        staged=staged,
        use_guard_contracts=use_guard_contracts,
        module_summaries=module_summaries,
        revision_only=revision is not None,
        python_rules=python_rules,
    )
    report = report_from_tools(root, reports)
    if policy is None:
        return report
    filtered = tuple(
        ToolReport(
            item.name,
            item.completion,
            diagnostics=(
                tuple(
                    diagnostic
                    for diagnostic in item.diagnostics
                    if "required-source-policy" in diagnostic.tags or policy.filter_diagnostics((diagnostic,))
                )
                if item.name == _IAC_OUTPUTS_TOOL
                else policy.filter_diagnostics(item.diagnostics)
            ),
            issues=item.issues,
            analyzer_id=item.analyzer_id,
            invocation_id=item.invocation_id,
            version=item.version,
            duration_ms=item.duration_ms,
            file_count=item.file_count,
            cache_status=item.cache_status,
            rule_executions=item.rule_executions,
        )
        for item in report.tools
    )
    return report_from_tools(root, filtered, coverage=report.coverage)


def _collect_native_reports(
    routed: GroupedPaths,
    *,
    root: Path,
    sources: SourceCatalog,
    python_baseline: Path | None,
    policy: Policy | None,
    rule_selection: RuleSelection | None,
    python_jobs: int,
    staged: bool,
    use_guard_contracts: bool,
    module_summaries: bool,
    revision_only: bool,
    python_rules: frozenset[RuleId] | None,
) -> tuple[ToolReport, ...]:
    iac_rule_ids = _selected_ids(rule_selection, RuleEngine.IAC)
    overlap_outputs = (
        not revision_only
        and not routed.iac
        and (iac_rule_ids is None or not IAC_PROJECT_RULES.isdisjoint(iac_rule_ids))
    )
    pool_context = (
        ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="iac-outputs",
            initializer=initialize_process_cancellation,
            initargs=(current_cancellation(),),
        )
        if overlap_outputs
        else nullcontext()
    )
    with pool_context as outputs_pool:
        outputs_future = (
            outputs_pool.submit(_iac_outputs_report, root, staged=staged, rule_ids=iac_rule_ids, revision_only=False)
            if outputs_pool is not None
            else None
        )
        iac_contracts = _iac_contracts(
            root, staged=staged, enabled=use_guard_contracts and not revision_only, has_sources=bool(routed.iac)
        )
        python_report = _native_report(
            "sarj-python-lint",
            "sarj_python_lint",
            routed.python,
            root,
            sources=sources,
            python_baseline=python_baseline,
            rule_ids=_selected_ids(rule_selection, RuleEngine.PYTHON),
            only_python_rules=python_rules,
            python_jobs=python_jobs,
            use_cache=not revision_only,
        )
        sql_report = _native_report(
            "sarj-sql-lint",
            "sarj_sql_lint",
            routed.sql,
            root,
            sources=sources,
            rule_ids=_selected_ids(rule_selection, RuleEngine.SQL),
        )
        iac_report = _native_report(
            "sarj-iac-lint",
            "sarj_iac_lint",
            routed.iac,
            root,
            sources=sources,
            rule_ids=_iac_file_rules(iac_rule_ids),
            guard_contracts=iac_contracts.contracts,
            module_summaries=module_summaries,
            policy=policy,
            staged=staged,
        )
        text_report = _text_report(
            routed,
            root,
            sources=sources,
            rule_ids=_selected_ids(rule_selection, RuleEngine.TEXT),
            use_cache=not revision_only,
        )
        outputs_report = (
            outputs_future.result()
            if outputs_future is not None
            else _iac_outputs_report(
                root,
                staged=staged,
                rule_ids=iac_rule_ids,
                revision_only=revision_only,
            )
        )
    return tuple(
        report
        for report in (
            iac_contracts.report,
            outputs_report,
            python_report,
            sql_report,
            iac_report,
            text_report,
        )
        if report is not None
    )


def _selected_ids(selection: RuleSelection | None, engine: RuleEngine) -> frozenset[str] | None:
    if selection is None:
        return None
    return frozenset(str(value) for value in selection.ids_for(engine))


def report_from_tools(
    root: Path, reports: Sequence[ToolReport], *, coverage: tuple[CoverageNotice, ...] = ()
) -> AnalysisReport:
    normalized = tuple(
        _normalized_tool_report(report)
        for report in sorted(reports, key=lambda report: (report.name, str(report.invocation_id or "")))
    )
    return AnalysisReport.from_tools(root, normalized, coverage=coverage)


def _normalized_tool_report(report: ToolReport) -> ToolReport:
    return replace(
        report,
        diagnostics=tuple(
            sorted(
                (
                    item
                    if item.fingerprint is not None
                    else replace(item, fingerprint=diagnostic_fingerprint(item, anchor=_fingerprint_anchor(item)))
                    for item in report.diagnostics
                ),
                key=_diagnostic_key,
            )
        ),
        issues=tuple(sorted(report.issues, key=lambda issue: (issue.source, issue.kind, issue.message))),
    )


def _fingerprint_anchor(diagnostic: Diagnostic) -> str:
    if diagnostic.source == "sarj-iac-lint" and diagnostic.rule_id == "prefer-write-only-secret":
        from sarj_iac_lint.rules.prefer_write_only_secret import (  # ruff: ignore[import-outside-top-level] -- Load the IaC registry only for IaC findings.
            ITERATED_COMPUTED_PREFIX,
            WRITE_ONLY_REMEDIATION,
        )

        if diagnostic.message.startswith(ITERATED_COMPUTED_PREFIX):
            return WRITE_ONLY_REMEDIATION
        return diagnostic.message.partition(". An ephemeral value ")[0]
    if (added := _ADDED_TEXT.get(f"{diagnostic.source}:{diagnostic.rule_id}")) is not None:
        return diagnostic.message.partition(added)[0]
    if diagnostic.source == "sarj-python-lint" and diagnostic.rule_id == "no-create-verb-in-post-path":
        return _POST_CREATE_FINGERPRINT_ANCHOR
    if diagnostic.source == "sarj-python-lint" and diagnostic.rule_id == "prefer-exception-propagation":
        return _EXCEPTION_PROPAGATION_FINGERPRINT_ANCHOR
    if (
        diagnostic.source == "sarj-python-lint"
        and diagnostic.rule_id == "no-pydantic-validator-decorator"
        and diagnostic.message.startswith("This field validator rejects blank text.")
    ):
        return _NON_BLANK_VALIDATOR_FINGERPRINT_ANCHOR
    if diagnostic.source == "sarj-text-lint" and diagnostic.rule_id == "agent-instruction-budget":
        return _AGENT_INSTRUCTION_BUDGET_FINGERPRINT_ANCHOR
    if (diagnostic.source, diagnostic.rule_id) in _LINE_REFERENCE_RULES:
        return _LINE_REFERENCE.sub(r"\1N", diagnostic.message)
    if (peers := _PEER_LISTS.get(f"{diagnostic.source}:{diagnostic.rule_id}")) is not None:
        return peers.sub("", diagnostic.message)
    return diagnostic.message


def baseline_alternates(diagnostic: Diagnostic) -> Iterator[str]:
    if (diagnostic.source, diagnostic.rule_id) in _LINE_REFERENCE_RULES:
        yield from _legacy_line_reference_fingerprints(diagnostic)
    rule = f"{diagnostic.source}:{diagnostic.rule_name}"
    if rule in _PEER_LISTS:
        yield diagnostic_fingerprint(diagnostic, anchor=diagnostic.message)
    if (former := _FORMER_MESSAGES.get(rule)) is not None:
        name = diagnostic.message.partition("`")[2].partition("`")[0]
        yield diagnostic_fingerprint(diagnostic, anchor=former.replace("{name}", name))
    if (reworded := _FORMER_WORDING.get(rule)) is not None and reworded[0] in diagnostic.message:
        worded = replace(diagnostic, message=diagnostic.message.replace(*reworded))
        yield diagnostic_fingerprint(worded, anchor=worded.message)
        yield from baseline_alternates(worded)
    if rule == "sarj-python-lint:require-port-for-service" and _REPLACED_PORT_EVIDENCE in diagnostic.message:
        doubles = range(_MAX_FORMER_PORT_DOUBLES + 1)
        for consumers, subclasses, mocks in product(range(1, _MAX_FORMER_PORT_CONSUMERS + 1), doubles, doubles):
            counted = (
                f"is typed directly by {consumers} production classes and has {subclasses} test subclasses "
                f"and {mocks} test mock specs"
            )
            yield diagnostic_fingerprint(
                diagnostic, anchor=diagnostic.message.replace(_REPLACED_PORT_EVIDENCE, counted)
            )
    pattern = _RULE_MEASURES.get(rule)
    found = None if pattern is None else pattern.search(diagnostic.message)
    if found is None:
        return
    start, end = found.span(1)
    measured = int(found[1])
    for value in range(measured + 1, measured + _RATCHET_SEARCH_SPAN):
        anchor = f"{diagnostic.message[:start]}{value}{diagnostic.message[end:]}"
        yield diagnostic_fingerprint(diagnostic, anchor=anchor)


def _legacy_line_reference_fingerprints(diagnostic: Diagnostic) -> Iterator[str]:
    yield diagnostic_fingerprint(diagnostic, anchor=diagnostic.message)
    references = list(_LINE_REFERENCE.finditer(diagnostic.message))
    if len(references) != 1:
        return
    head, tail = diagnostic.message[: references[0].end(1)], diagnostic.message[references[0].end() :]
    line = int(diagnostic.message[references[0].end(1) : references[0].end()])
    for distance in range(1, _RATCHET_SEARCH_SPAN):
        for value in (line - distance, line + distance):
            if value > 0:
                yield diagnostic_fingerprint(diagnostic, anchor=f"{head}{value}{tail}")


def _diagnostic_key(diagnostic: Diagnostic) -> _DiagnosticKey:
    location = diagnostic.location
    position = location.region.start if location.region is not None else location.position
    end = location.region.end if location.region is not None else None
    return _DiagnosticKey(
        diagnostic.source,
        diagnostic.code,
        location.path,
        -1 if position is None else position.line,
        -1 if position is None else position.character,
        -1 if end is None else end.line,
        -1 if end is None else end.character,
        diagnostic.severity.value,
        diagnostic.message,
    )


def _native_report(
    name: str,
    package: NativePackage,
    files: Sequence[str],
    root: Path,
    *,
    sources: SourceCatalog,
    python_baseline: Path | None = None,
    rule_ids: frozenset[str] | None = None,
    python_jobs: int = 1,
    guard_contracts: GuardContracts | None = None,
    module_summaries: bool = False,
    policy: Policy | None = None,
    staged: bool = False,
    use_cache: bool = True,
    only_python_rules: frozenset[RuleId] | None = None,
) -> ToolReport | None:
    if not files or frozenset() in {rule_ids, only_python_rules}:
        return None
    raise_if_cancelled(None)

    def run() -> ToolReport:
        return _run_native(
            name,
            package,
            files,
            root,
            sources=sources,
            python_baseline=python_baseline,
            rule_ids=rule_ids,
            python_jobs=python_jobs,
            guard_contracts=guard_contracts,
            module_summaries=module_summaries,
            policy=policy,
            staged=staged,
            only_python_rules=only_python_rules,
        )

    try:
        if package != "sarj_python_lint" or not use_cache:
            return run()
        daily_parameters = (
            (f"day={datetime.now(UTC).date().isoformat()}",)
            if rule_ids is None or not _DAILY_PYTHON_RULES.isdisjoint(rule_ids)
            else ()
        )
        cached = cached_python_analysis(
            name,
            root,
            selected=files,
            parameters=(
                f"rules={','.join(sorted(rule_ids)) if rule_ids is not None else '*'}",
                f"baseline={python_baseline.read_text(encoding='utf-8') if python_baseline is not None else ''}",
                *daily_parameters,
            ),
            compute=lambda: CachedResult((run(),)),
        )
    except Exception as exc:  # ruff: ignore[catch-exception-or-base-exception] -- one analyzer failure must not erase other tool results.
        issue = ExecutionIssue(name, "analyzer-failure", failure_text(exc))
        return ToolReport(name, Completion.FAILED, issues=(issue,))
    [report] = cached.reports
    return report


def _run_native(
    name: str,
    package: str,
    files: Sequence[str],
    root: Path,
    *,
    sources: SourceCatalog,
    python_baseline: Path | None,
    rule_ids: frozenset[str] | None,
    python_jobs: int = 1,
    guard_contracts: GuardContracts | None = None,
    module_summaries: bool = False,
    policy: Policy | None = None,
    staged: bool = False,
    only_python_rules: frozenset[RuleId] | None = None,
) -> ToolReport:
    started = time.monotonic()
    analyzer, registry = _load_native(package)
    selected_rules = sorted(registry) if rule_ids is None else sorted(rule_ids)
    unknown = sorted(set(selected_rules) - set(registry))
    if unknown:
        msg = f"unknown {package} rule(s): {', '.join(unknown)}"
        raise ValueError(msg)
    metadata = native_metadata(
        registry if rule_ids is None else {rule_id: registry[rule_id] for rule_id in selected_rules}
    )
    paths = [Path(item) for item in files]
    native_result: Sequence[_NativeDiagnostic]
    if package == "sarj_python_lint":
        from sarj_python_lint.__main__ import analyze as analyze_python  # ruff: ignore[import-outside-top-level] -- load sarj_python_lint.__main__ only when this selected operation executes.
        from sarj_python_lint.rules import DEFAULT_REGISTRY  # ruff: ignore[import-outside-top-level] -- load sarj_python_lint.rules only when this selected operation executes.

        if rule_ids is None:
            selected_rules = sorted(DEFAULT_REGISTRY)

        native_result = analyze_python(
            selected_rules,
            paths,
            baseline=python_baseline,
            root=root,
            jobs=python_jobs if len(paths) >= _PARALLEL_PYTHON_FILES else 1,
            sources=sources,
            only=only_python_rules,
        )
    elif package == "sarj_iac_lint":
        from sarj_iac_lint.__main__ import analyze as analyze_iac  # ruff: ignore[import-outside-top-level] -- selected IaC engine only.

        def rule_allowed(path: Path, rule_id: str, code: str) -> bool:
            if rule_id == "no-dead-environment-input" and (root / ".git").exists():
                return False
            return policy is None or policy.allows_rule(
                Diagnostic(code, "", Severity.INFO, name, Location(policy.relative(path)), rule_id)
            )

        inputs = _staged_iac_inputs(root, paths, sources) if staged else {}
        native_result = analyze_iac(
            selected_rules,
            paths,
            sources=sources,
            guard_contracts=guard_contracts,
            module_summaries=module_summaries,
            rule_filter=rule_allowed,
        )
        if inputs:
            from .iac_module_outputs import staged_module_index  # ruff: ignore[import-outside-top-level] -- qualify the captured complete module against the exact index before returning findings.

            staged_module_index(root, inputs)
    else:
        native_result = analyzer(selected_rules, paths, sources=sources)
    raise_if_cancelled(None)
    cache: dict[Path, SourceDocument | PythonSourceDocument | None] = {}
    resolved_paths: dict[Path, Path] = {}
    diagnostics = tuple(
        normalize_native(
            item,
            source=name,
            root=root,
            metadata=metadata,
            documents=cache,
            resolved_paths=resolved_paths,
            sources=sources,
        )
        for item in native_result
    )
    return ToolReport(
        name,
        Completion.COMPLETE,
        diagnostics=diagnostics,
        analyzer_id=AnalyzerId(name),
        invocation_id=InvocationId(name),
        duration_ms=round((time.monotonic() - started) * _MILLISECONDS_PER_SECOND),
        file_count=len(files),
    )


def _staged_iac_inputs(root: Path, paths: Sequence[Path], sources: SourceCatalog) -> dict[Path, bytes]:
    from sarj_iac_lint.terraform import is_terraform  # ruff: ignore[import-outside-top-level] -- only selected Terraform modules require sibling source evidence.

    from sarj_standards.libs.adoption.transaction import validate_targets  # ruff: ignore[import-outside-top-level] -- prevent linked or escaping sibling paths from becoming source evidence.

    directories = {path.parent for path in paths if is_terraform(path)}
    members = tuple(
        path for directory in directories for path in directory.iterdir() if path.is_file() and is_terraform(path)
    )
    validate_targets(root, members)
    return {path: sources.capture(path).raw for path in members}


def _load_native(package: str) -> _LoadedNative:
    match package:
        case "sarj_python_lint":
            from sarj_python_lint.__main__ import analyze as analyze_python  # ruff: ignore[import-outside-top-level] -- bind the actual typed entry point only for the selected Python engine.
            from sarj_python_lint.rules import REGISTRY as PYTHON_RULES  # ruff: ignore[import-outside-top-level] -- retain the selected engine's live registry and constructor metadata.

            return _LoadedNative(analyze_python, PYTHON_RULES)
        case "sarj_sql_lint":
            from sarj_sql_lint.__main__ import analyze as analyze_sql  # ruff: ignore[import-outside-top-level] -- bind the actual typed entry point only for the selected SQL engine.
            from sarj_sql_lint.rules import REGISTRY as SQL_RULES  # ruff: ignore[import-outside-top-level] -- retain the selected engine's live registry and constructor metadata.

            return _LoadedNative(analyze_sql, SQL_RULES)
        case "sarj_iac_lint":
            from sarj_iac_lint.__main__ import analyze as analyze_iac  # ruff: ignore[import-outside-top-level] -- bind the actual typed entry point only for the selected IaC engine.
            from sarj_iac_lint.rules import REGISTRY as IAC_RULES  # ruff: ignore[import-outside-top-level] -- retain the selected engine's live registry and constructor metadata.

            return _LoadedNative(analyze_iac, IAC_RULES)
        case _:
            msg = f"unsupported in-process analysis package: {package}"
            raise ValueError(msg)


def native_metadata(registry: Mapping[str, type[_RuleMetadata]]) -> dict[str, _NativeRuleMetadata]:
    by_code: dict[str, _NativeRuleMetadata] = {}
    for rule_id, rule_type in registry.items():
        rule = rule_type()
        by_code[rule.code] = _NativeRuleMetadata(rule_id, rule.description)
    return by_code


@dataclass(frozen=True, slots=True)
class PythonSourceDocument:
    document: SourceDocument
    raw: bytes
    encoding: str
    utf8_source: bytes
    source_hash: str
    _raw_source_hash: str | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def raw_source_hash(self) -> str:
        digest = self._raw_source_hash
        if digest is None:
            digest = sha256(self.raw).hexdigest()
            object.__setattr__(self, "_raw_source_hash", digest)  # ruff: ignore[unnecessary-dunder-call] -- frozen documents permit only their private lazy cache to change.
        return digest

    @classmethod
    def read(cls, path: Path) -> Self:
        return cls.from_snapshot(SourceSnapshot.read(path))

    @classmethod
    def from_snapshot(cls, snapshot: SourceSnapshot) -> Self:
        from sarj_python_lint import python_source_encoding, python_source_hash  # ruff: ignore[import-outside-top-level] -- only the selected Python engine needs these source contracts.

        raw = snapshot.raw
        encoding = python_source_encoding(raw)
        text = snapshot.decode(encoding).text
        return cls(
            SourceDocument(snapshot.path, text),
            raw,
            encoding,
            raw if encoding == "utf-8" else text.encode("utf-8"),
            python_source_hash(text),
        )

    def point(self, *, line: int, column: int) -> Position | None:
        return self._physical_point(self.document.point(line=line, column=column))

    def byte_point(self, *, line: int, column: int) -> Position | None:
        return self._physical_point(self.document.byte_point(line=line, column=column))

    def _physical_point(self, position: Position | None) -> Position | None:
        if position is None or self.encoding == "utf-8":
            return position
        if self.encoding == "utf-8-sig":
            return replace(position, byte_offset=position.byte_offset + 3)
        prefix = self.utf8_source[: position.byte_offset].decode("utf-8")
        encoded = prefix.encode(self.encoding)
        return replace(position, byte_offset=len(encoded)) if self.raw.startswith(encoded) else None


def normalize_native(
    item: _NativeDiagnostic,
    *,
    source: str,
    root: Path,
    metadata: Mapping[str, _NativeRuleMetadata],
    documents: dict[Path, SourceDocument | PythonSourceDocument | None],
    resolved_paths: dict[Path, Path] | None = None,
    sources: SourceCatalog | None = None,
) -> Diagnostic:
    snapshot = None if sources is None else sources.get(item.path)
    if sources is not None and snapshot is None:
        msg = f"native diagnostic source was not captured: {item.path}"
        raise ValueError(msg)
    resolved = None if resolved_paths is None else resolved_paths.get(item.path)
    if resolved is None:
        resolved = item.path.resolve()
        if resolved_paths is not None:
            resolved_paths[item.path] = resolved
    document_key = item.path if sources is not None else resolved
    document = documents.get(document_key)
    if document_key not in documents:
        try:
            captured = snapshot if snapshot is not None else SourceSnapshot.read(resolved)
            document = _native_document(captured, source)
        except OSError, UnicodeError, SyntaxError:
            document = None
        documents[document_key] = document
    position = _native_position(item, source, document)
    rule_id, help_text = metadata.get(item.code, (None, None))
    tags: tuple[str, ...] = ()
    if source == "sarj-python-lint":
        from sarj_python_lint.suppression_policy import PROTECTED_SUPPRESSION_CODES  # ruff: ignore[import-outside-top-level] -- only the Python engine owns these rule identities.

        if item.code in PROTECTED_SUPPRESSION_CODES:
            tags = ("non-baselineable", "required-source-policy")
    if source == "sarj-iac-lint" and isinstance(item, _BaselineDiagnostic) and not item.baselineable:
        tags = ("non-baselineable", "required-source-policy")
    relative_path = _relative_path(resolved, root)
    return Diagnostic(
        code=item.code,
        rule_id=rule_id,
        message=item.message,
        severity=_severity(item),
        source=source,
        location=_native_location(item, relative_path, position, document),
        help=help_text,
        tags=tags,
        fixes=_python_fixes(item, document, relative_path) if source == "sarj-python-lint" else (),
    )


def _native_location(
    item: _NativeDiagnostic,
    path: str,
    position: Position | None,
    document: SourceDocument | PythonSourceDocument | None,
) -> Location:
    end_line = item.end_line if isinstance(item, _ScopedDiagnostic) else None
    if end_line is None or position is None or document is None:
        return Location(path, position=position)
    end = document.point(line=end_line + 1, column=1)
    return Location(path, position=position) if end is None else Location(path, region=Region(position, end))


def _native_document(snapshot: SourceSnapshot, source: str) -> SourceDocument | PythonSourceDocument:
    if source == "sarj-python-lint":
        return PythonSourceDocument.from_snapshot(snapshot)
    if source in {"sarj-sql-lint", "sarj-iac-lint"}:
        return SourceDocument(snapshot.path, snapshot.decode("utf-8").text)
    return SourceDocument.from_snapshot(snapshot)


def _native_position(
    item: _NativeDiagnostic, source: str, document: SourceDocument | PythonSourceDocument | None
) -> Position | None:
    if source != "sarj-python-lint":
        return None if document is None else document.point(line=item.line, column=item.col)
    if not isinstance(item, _ColumnEncodingDiagnostic):
        msg = "Python diagnostic does not declare its column encoding"
        raise TypeError(msg)
    match str(item.column_encoding):
        case "utf8-bytes":
            return None if document is None else document.byte_point(line=item.line, column=item.col)
        case "codepoints":
            return None if document is None else document.point(line=item.line, column=item.col)
        case _:
            msg = "Python diagnostic column encoding must be utf8-bytes or codepoints"
            raise ValueError(msg)


def _python_fixes(
    item: _NativeDiagnostic, document: SourceDocument | PythonSourceDocument | None, relative: str
) -> tuple[Fix, ...]:
    if not isinstance(document, PythonSourceDocument) or not isinstance(item, _FixDiagnostic) or not item.fixes:
        return ()
    digest = document.source_hash
    fixes: list[Fix] = []
    for fix in item.fixes:
        if str(fix.safety) != "safe" or fix.source_hash != digest:
            continue
        edits: list[TextEdit] = []
        ordered = sorted(fix.edits, key=lambda edit: (edit.start_line, edit.start_col, edit.end_line, edit.end_col))
        for edit in ordered:
            start = document.byte_point(line=edit.start_line, column=edit.start_col)
            end = document.byte_point(line=edit.end_line, column=edit.end_col)
            if start is None or end is None:
                break
            edits.append(
                TextEdit(
                    Location(relative, region=Region(start, end)),
                    edit.replacement,
                    sha256(document.raw[start.byte_offset : end.byte_offset]).hexdigest(),
                    expected_source_hash=document.raw_source_hash,
                )
            )
        else:
            if edits:
                fixes.append(Fix(fix.title, FixSafety.SAFE, tuple(edits)))
    return tuple(fixes)


def _severity(item: _NativeDiagnostic) -> Severity:
    if not isinstance(item, _SeverityDiagnostic):
        return Severity.ERROR
    match str(item.severity):
        case "warning":
            return Severity.WARNING
        case "error":
            return Severity.ERROR
        case _:
            msg = "native diagnostic severity must be error or warning"
            raise ValueError(msg)


def _text_report(
    grouped: GroupedPaths,
    root: Path,
    *,
    sources: SourceCatalog,
    rule_ids: frozenset[str] | None = None,
    use_cache: bool = True,
) -> ToolReport | None:
    skill_rules, kotlin_rules = (
        rules if rule_ids is None else rules & rule_ids for rules in (SKILL_TEXT_RULES, KOTLIN_TEXT_RULES)
    )
    batches = tuple(
        (files, rules)
        for files, rules in (
            (grouped.text, rule_ids),
            (grouped.skills, skill_rules),
            (grouped.kotlin, kotlin_rules),
        )
        if files and rules != frozenset()
    )
    if not batches:
        return None
    raise_if_cancelled(None)
    try:
        reports = [
            _run_text(files, root, sources=sources, rule_ids=rules, use_cache=use_cache) for files, rules in batches
        ]
        return replace(reports[0], diagnostics=tuple(item for report in reports for item in report.diagnostics))
    except Exception as exc:  # ruff: ignore[catch-exception-or-base-exception] -- retain results from independent analyzers.
        issue = ExecutionIssue("sarj-text-lint", "analyzer-failure", failure_text(exc))
        return ToolReport("sarj-text-lint", Completion.FAILED, issues=(issue,))


def _run_text(
    files: Sequence[str], root: Path, *, sources: SourceCatalog, rule_ids: frozenset[str] | None, use_cache: bool
) -> ToolReport:
    from . import textlint  # ruff: ignore[import-outside-top-level] -- defer textlint and text_rules._registry until text or skill files are analyzed.

    selected = frozenset(textlint.REGISTRY) if rule_ids is None else rule_ids
    unknown = sorted(selected - textlint.REGISTRY.keys())
    if unknown:
        msg = f"unknown text rule(s): {', '.join(unknown)}"
        raise ValueError(msg)
    by_code = {meta.code: (rule_id, meta.description, meta.blocking) for rule_id, meta in textlint.REGISTRY.items()}
    documents: dict[Path, SourceDocument] = {}

    def normalized(findings: Iterable[textlint.Finding]) -> tuple[Diagnostic, ...]:
        raw = tuple(
            finding
            for finding in findings
            if any(meta.code == finding.code and rule_id in selected for rule_id, meta in textlint.REGISTRY.items())
        )
        raise_if_cancelled(None)
        return tuple(_normalize_text(item, root, by_code, documents, sources=sources) for item in raw)

    if not use_cache or ResultCache.from_environment() is None:
        diagnostics = normalized(textlint.check_paths(files, root=root, rule_ids=rule_ids, sources=sources))
    else:
        diagnostics = _cached_text_diagnostics(files, root, rule_ids=rule_ids, sources=sources, normalized=normalized)
    return ToolReport("sarj-text-lint", Completion.COMPLETE, diagnostics=diagnostics)


def _cached_text_diagnostics(
    files: Sequence[str],
    root: Path,
    *,
    rule_ids: frozenset[str] | None,
    sources: SourceCatalog,
    normalized: Callable[[Iterable[textlint.Finding]], tuple[Diagnostic, ...]],
) -> tuple[Diagnostic, ...]:
    from . import shell_ast, textlint  # ruff: ignore[import-outside-top-level] -- load textlint and shell_ast only when cached text analysis executes.

    resolved = root.resolve()
    checker = textlint.TextChecker(root=root, rule_ids=rule_ids, sources=sources)
    shared: list[str] = []
    outcomes: list[bool] = []

    def shared_inputs() -> list[str]:
        if not shared:
            try:
                parser = executable_identity(shell_ast.checked_executable())
            except shell_ast.ShellParseError as error:
                raise UnknownInputsError(str(error)) from error
            shared.extend(
                (
                    f"manifest={file_identity(resolved / '.sarj-standards.toml')}",
                    f"rules={','.join(sorted(rule_ids)) if rule_ids is not None else '*'}",
                    f"shell-parser={parser}",
                )
            )
        return shared

    def identity(relative: str) -> str:
        path = Path(os.path.normpath(resolved / relative))
        target = path.resolve()
        if not target.is_relative_to(resolved):
            return "outside"
        return f"{target.relative_to(resolved).as_posix()}:{file_identity(path)}"

    def analyze(raw: str) -> TrackedResult:
        with tracked_reads() as reads:
            diagnostics = normalized(checker.check(raw))
        return TrackedResult(
            CachedResult((ToolReport("sarj-text-lint", Completion.COMPLETE, diagnostics=diagnostics),)),
            tuple(os.path.relpath(path, resolved) for path in reads),
        )

    def inputs(raw: str) -> list[str]:
        path = Path(raw)
        return [
            *shared_inputs(),
            f"path={path.resolve().relative_to(resolved).as_posix()}",
            f"source={file_identity(path)}",
        ]

    diagnostics: list[Diagnostic] = []
    for raw in files:
        result = cached_tracked_analysis(
            "text-lint",
            inputs=lambda raw=raw: inputs(raw),
            compute=lambda raw=raw: analyze(raw),
            identity=identity,
            keep=KEEP_PER_UNIT,
            outcomes=outcomes,
        )
        diagnostics.extend(diagnostic for report in result.reports for diagnostic in report.diagnostics)
    notice_outcomes("text-lint", outcomes)
    return tuple(diagnostics)


def _normalize_text(
    item: textlint.Finding,
    root: Path,
    metadata: Mapping[str, tuple[str, str, bool]],
    documents: dict[Path, SourceDocument],
    *,
    sources: SourceCatalog,
) -> Diagnostic:
    snapshot = sources.get(item.path)
    if snapshot is None:
        msg = f"text diagnostic source was not captured: {item.path}"
        raise ValueError(msg)
    document = documents.get(item.path)
    if document is None:
        document = SourceDocument.from_snapshot(snapshot)
        documents[item.path] = document
    rule_id, help_text, blocking = metadata[item.code]
    location = _text_location(item, root, document)
    return Diagnostic(
        code=item.code,
        rule_id=rule_id,
        message=item.message,
        severity=Severity.ERROR if blocking else Severity.WARNING,
        source="sarj-text-lint",
        location=location,
        help=help_text,
    )


def _text_location(item: textlint.Finding, root: Path, document: SourceDocument) -> Location:
    path = _relative_path(document.path, root)
    start = document.point(line=item.line, column=1)
    if item.end_line is not None and item.end_column is not None:
        end = document.point(line=item.end_line, column=item.end_column)
        return Location(path, region=Region(start, end)) if start is not None and end is not None else Location(path)
    return Location(path, position=start)


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError as exc:
        msg = "analyzer reported a path outside the repository root"
        raise ValueError(msg) from exc


@dataclass(frozen=True)
class _NoGuardContracts:
    kind: ClassVar[Literal["unconfigured"]] = "unconfigured"
    contracts: ClassVar[None] = None
    report: ClassVar[None] = None


@dataclass(frozen=True)
class _GuardContractsReady:
    kind: ClassVar[Literal["ready"]] = "ready"
    report: ClassVar[None] = None
    contracts: GuardContracts


@dataclass(frozen=True)
class _GuardContractsFailed:
    kind: ClassVar[Literal["failed"]] = "failed"
    contracts: ClassVar[None] = None
    issue: ExecutionIssue

    @property
    def report(self) -> ToolReport:
        return ToolReport("sarj-iac-lint", Completion.FAILED, issues=(self.issue,))


type _PreparedIAC = _NoGuardContracts | _GuardContractsReady | _GuardContractsFailed


def _iac_contracts(root: Path, *, staged: bool, enabled: bool, has_sources: bool) -> _PreparedIAC:
    if not enabled:
        return _NoGuardContracts()
    from . import repository_process  # ruff: ignore[import-outside-top-level] -- load the IaC contract adapter only during native analysis.
    from .iac_guard_contracts import CoreIAC  # ruff: ignore[import-outside-top-level] -- load the IaC contract adapter only during native analysis.

    if staged and not has_sources and repository_process.has_guard_proof(root):
        return _NoGuardContracts()
    try:
        contracts = CoreIAC(root, staged=staged).prepare()
        return _NoGuardContracts() if contracts is None else _GuardContractsReady(contracts)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        return _GuardContractsFailed(ExecutionIssue("sarj-iac-lint", "guard-contract-failure", failure_text(exc)))


def _iac_outputs_report(
    root: Path, *, staged: bool, rule_ids: frozenset[str] | None, revision_only: bool = False
) -> ToolReport | None:
    if revision_only or (rule_ids is not None and IAC_PROJECT_RULES.isdisjoint(rule_ids)):
        return None
    try:
        return _iac_project_report(
            root,
            staged=staged,
            rule_ids=IAC_PROJECT_RULES if rule_ids is None else IAC_PROJECT_RULES & rule_ids,
            required=rule_ids is not None,
        )
    except Exception as exc:  # ruff: ignore[catch-exception-or-base-exception] -- incomplete consumer evidence must fail this analysis without erasing other engines.
        issue = ExecutionIssue(_IAC_OUTPUTS_TOOL, "module-output-consumer-failure", failure_text(exc))
        return ToolReport(_IAC_OUTPUTS_TOOL, Completion.FAILED, issues=(issue,))


def _iac_file_rules(rule_ids: frozenset[str] | None) -> frozenset[str] | None:
    return None if rule_ids is None else rule_ids - IAC_PROJECT_RULES


def _iac_project_report(root: Path, *, staged: bool, rule_ids: frozenset[str], required: bool) -> ToolReport | None:
    from .iac_module_outputs import (  # ruff: ignore[import-outside-top-level] -- snapshot acquisition runs only when this rule is selected.
        inspect_sources,
        load_cached_project_report,
        store_cached_project_report,
    )

    snapshot = inspect_sources(root, staged=staged)
    if snapshot is None:
        if required:
            message = "This rule requires the complete Git HEAD or staged index of the selected repository root"
            raise ValueError(message)
        return None
    if not snapshot.paths and not snapshot.has_manifest:
        return ToolReport(_IAC_OUTPUTS_TOOL, Completion.COMPLETE, file_count=0)
    if (cached := load_cached_project_report(snapshot, rule_ids)) is not None:
        return cached
    selected = snapshot.load()
    if not selected.sources and not selected.contracts:
        empty_report = ToolReport(_IAC_OUTPUTS_TOOL, Completion.COMPLETE, file_count=0)
        store_cached_project_report(snapshot, rule_ids, empty_report, evidence_paths=())
        return empty_report
    from sarj_iac_lint.rules.no_dead_environment_input import NoDeadEnvironmentInput  # ruff: ignore[import-outside-top-level] -- selected complete-project assignment analysis.
    from sarj_iac_lint.rules.no_delayed_module_reads import NoDelayedModuleReads  # ruff: ignore[import-outside-top-level] -- selected complete-project ordering analysis.
    from sarj_iac_lint.rules.no_unreachable_environment_default import NoUnreachableEnvironmentDefault  # ruff: ignore[import-outside-top-level] -- selected complete-project environment analysis.
    from sarj_iac_lint.rules.no_unused_module_default import NoUnusedModuleDefault  # ruff: ignore[import-outside-top-level] -- selected complete-project default analysis.
    from sarj_iac_lint.rules.no_unused_module_inputs import NoUnusedModuleInputs  # ruff: ignore[import-outside-top-level] -- selected complete-project input analysis.
    from sarj_iac_lint.rules.no_unused_module_outputs import NoUnusedModuleOutputs  # ruff: ignore[import-outside-top-level] -- selected complete-project semantic analysis.

    source_text = selected.sources
    findings = _iac_consumer_findings(root, selected, rule_ids)
    native = list(findings.native)
    issues = list(findings.issues)
    if NoDeadEnvironmentInput.id in rule_ids:
        try:
            native.extend(NoDeadEnvironmentInput.check_project(root, source_text))
        except (OSError, ValueError) as exc:
            issues.append(ExecutionIssue(_IAC_OUTPUTS_TOOL, "environment-input-incomplete", str(exc)))
    if NoUnreachableEnvironmentDefault.id in rule_ids:
        try:
            native.extend(NoUnreachableEnvironmentDefault.check_project(root, {**source_text, **selected.tests}))
        except (OSError, ValueError, RecursionError) as exc:
            issues.append(ExecutionIssue(_IAC_OUTPUTS_TOOL, "environment-default-incomplete", str(exc)))
    documents: dict[Path, SourceDocument | PythonSourceDocument | None] = {
        root / path: SourceDocument(root / path, source) for path, source in source_text.items()
    }
    metadata = native_metadata(
        {
            rule.id: rule
            for rule in (
                NoUnusedModuleOutputs,
                NoUnusedModuleInputs,
                NoUnusedModuleDefault,
                NoDelayedModuleReads,
                NoDeadEnvironmentInput,
                NoUnreachableEnvironmentDefault,
            )
        }
    )
    resolved_paths = {path: path for path in documents}
    diagnostics = tuple(
        normalize_native(
            item,
            source="sarj-iac-lint",
            root=root,
            metadata=metadata,
            documents=documents,
            resolved_paths=resolved_paths,
        )
        for item in native
    )
    report = ToolReport(
        _IAC_OUTPUTS_TOOL,
        Completion.PARTIAL if issues else Completion.COMPLETE,
        diagnostics=diagnostics,
        issues=tuple(issues),
        file_count=len(source_text),
    )
    store_cached_project_report(
        snapshot,
        rule_ids,
        report,
        evidence_paths=tuple(contract.evidence for contract in selected.contracts),
    )
    return report


def _iac_consumer_findings(root: Path, selected: ModuleOutputSources, rule_ids: frozenset[str]) -> _ProjectFindings:
    from sarj_iac_lint.module_outputs import module_consumers  # ruff: ignore[import-outside-top-level] -- share one complete project graph across input and output rules.
    from sarj_iac_lint.rules.no_delayed_module_reads import NoDelayedModuleReads  # ruff: ignore[import-outside-top-level] -- selected complete-project ordering analysis.
    from sarj_iac_lint.rules.no_unused_module_default import NoUnusedModuleDefault  # ruff: ignore[import-outside-top-level] -- selected complete-project default analysis.
    from sarj_iac_lint.rules.no_unused_module_inputs import NoUnusedModuleInputs  # ruff: ignore[import-outside-top-level] -- selected complete-project input analysis.
    from sarj_iac_lint.rules.no_unused_module_outputs import NoUnusedModuleOutputs  # ruff: ignore[import-outside-top-level] -- preserve the existing required output policy.

    native: list[_NativeDiagnostic] = []
    issues: list[ExecutionIssue] = []
    if rule_ids.isdisjoint(
        {NoUnusedModuleOutputs.id, NoUnusedModuleInputs.id, NoUnusedModuleDefault.id, NoDelayedModuleReads.id}
    ):
        return _ProjectFindings((), ())
    consumers = module_consumers(
        {path.as_posix(): source for path, source in (*selected.sources.items(), *selected.tests.items())},
        external_outputs=tuple((item.module, item.output) for item in selected.contracts),
        internal_modules=selected.internal_modules,
    )
    if NoUnusedModuleOutputs.id in rule_ids:
        native.extend(NoUnusedModuleOutputs.diagnostics(root, consumers.outputs))
    if consumers.inputs is None and not rule_ids.isdisjoint({NoUnusedModuleInputs.id, NoUnusedModuleDefault.id}):
        issues.append(
            ExecutionIssue(
                _IAC_OUTPUTS_TOOL,
                "module-input-consumer-incomplete",
                "Overrides or undeclared variable/argument references prevent complete effective-input analysis.",
            )
        )
    if NoUnusedModuleInputs.id in rule_ids and consumers.inputs is not None:
        native.extend(NoUnusedModuleInputs.diagnostics(root, consumers.inputs, selected.sources))
    if NoUnusedModuleDefault.id in rule_ids and consumers.unused_defaults is not None:
        native.extend(NoUnusedModuleDefault.diagnostics(root, consumers.unused_defaults, selected.sources))
    if NoDelayedModuleReads.id in rule_ids:
        native.extend(NoDelayedModuleReads.diagnostics(root, consumers.delayed_reads, selected.sources))
    return _ProjectFindings(tuple(native), tuple(issues))
