from __future__ import annotations

from dataclasses import dataclass, replace
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- catch bounded native runner failures.
import sys
from time import monotonic
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.sql_literals import SQLLiteral, extract_sql_literals

from sarj_standards.libs.diagnostics import (
    AnalysisReport,
    AnalyzerId,
    Completion,
    CoverageDisposition,
    CoverageNotice,
    Diagnostic,
    ExecutionIssue,
    Location,
    Severity,
    ToolReport,
)
from sarj_standards.libs.json_boundary import parse_unique_json

from .analysis import PythonSourceDocument, report_from_tools
from .external import DEFAULT_EXECUTOR, process_request
from .result_cache import KEEP_PER_UNIT, CachedResult, cached_python_analysis, cached_value, notice_outcomes
from .sqlfluff_protocol import MAX_INPUT_BYTES, MAX_QUERIES, SQLFLUFF_VERSION, SQLRequest, SQLResponse, SQLViolation


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path

    from pydantic import PositiveInt

    from sarj_standards.libs.adoption.manifest import Manifest

    from .policy import Policy
    from .process import ProcessExecutor


_MAX_BATCH_BYTES: Final = MAX_INPUT_BYTES // 2
_TIMEOUT_SECONDS: Final = 60
_ANALYSIS_SECONDS: Final = 300


@dataclass(frozen=True, slots=True)
class _Query:
    literal: SQLLiteral
    document: PythonSourceDocument
    relative: str


@dataclass(frozen=True, slots=True)
class _BatchReport:
    response: SQLResponse
    diagnostics: tuple[Diagnostic, ...]
    unsupported_paths: frozenset[str]


def with_embedded_sql(
    report: AnalysisReport, *, files: Sequence[str], adopted: Manifest | None, policy: Policy
) -> AnalysisReport:
    return merge_embedded_sql(report, embedded_sql_result(report.root, files=files, adopted=adopted), policy=policy)


def embedded_sql_result(root: Path, *, files: Sequence[str], adopted: Manifest | None) -> CachedResult | None:
    if adopted is None or "sqlfluff" not in adopted.enabled_capabilities or not files:
        return None

    def run() -> CachedResult:
        analyzed = analyze_sources(files, root=root)
        return CachedResult(analyzed.tools, analyzed.coverage)

    return cached_python_analysis("sqlfluff-embedded", root, selected=files, parameters=(), compute=run)


def analyze_embedded_sql(root: Path, files: Sequence[str], adopted: Manifest | None) -> CachedResult | None:
    return embedded_sql_result(root, files=files, adopted=adopted)


@final
class EmbeddedSQLPass:
    def __init__(
        self,
        root: Path,
        *,
        files: Sequence[str],
        adopted: Manifest | None,
        enabled: bool,
        analyze: Callable[[Path, Sequence[str], Manifest | None], CachedResult | None],
    ) -> None:
        self._root = root
        self._files = files
        self._adopted = adopted
        self._enabled = enabled
        self._analyze = analyze
        self._outcome: list[CachedResult | Exception | None] = []

    def run(self) -> None:
        if not self._enabled or self._outcome:
            return
        try:
            self._outcome.append(self._analyze(self._root, self._files, self._adopted))
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] -- re-raised by merge, after both groups.
            self._outcome.append(error)

    def merge(self, report: AnalysisReport, *, policy: Policy) -> AnalysisReport:
        if not self._enabled:
            return report
        self.run()
        [outcome] = self._outcome
        if isinstance(outcome, Exception):
            raise outcome
        return merge_embedded_sql(report, outcome, policy=policy)


def merge_embedded_sql(report: AnalysisReport, embedded: CachedResult | None, *, policy: Policy) -> AnalysisReport:
    if embedded is None:
        return report
    filtered = tuple(
        ToolReport(
            tool.name,
            tool.completion,
            diagnostics=policy.filter_diagnostics(tool.diagnostics),
            issues=tool.issues,
            analyzer_id=tool.analyzer_id,
            version=tool.version,
            file_count=tool.file_count,
        )
        for tool in embedded.reports
    )
    return report_from_tools(report.root, (*report.tools, *filtered), coverage=(*report.coverage, *embedded.coverage))


def analyze_sources(files: Sequence[str], *, root: Path, runner: ProcessExecutor = DEFAULT_EXECUTOR) -> AnalysisReport:
    root = root.resolve()
    diagnostics: list[Diagnostic] = []
    issues: list[ExecutionIssue] = []
    uncovered: set[str] = set()
    queries: list[_Query] = []
    for name in files:
        try:
            _collect_queries(root, name, queries, uncovered)
        except (OSError, UnicodeError, ValueError, RecursionError) as error:
            issues.append(
                ExecutionIssue("sqlfluff", "source-failure", f"Cannot extract SQL from {name}: {type(error).__name__}")
            )
    deadline = monotonic() + _ANALYSIS_SECONDS
    outcomes: list[bool] = []
    try:
        for batch in _batches(queries):
            result = _analyze_batch(batch, root=root, deadline=deadline, runner=runner, outcomes=outcomes)
            diagnostics.extend(result.diagnostics)
            uncovered.update(result.unsupported_paths)
    except (OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        issues.append(ExecutionIssue("sqlfluff", "tool-failure", f"SQL parser failed: {type(error).__name__}"))
    notice_outcomes("sqlfluff-embedded-batch", outcomes)
    notices = (
        (
            CoverageNotice(
                "sqlfluff",
                "Dynamic, escaped, concatenated, oversized or unparseable SQL remains uncovered; only proven static psycopg queries were linted.",
                len(uncovered),
                CoverageDisposition.UNSUPPORTED,
            ),
        )
        if uncovered
        else ()
    )
    tool = ToolReport(
        "sqlfluff",
        Completion.PARTIAL if issues else Completion.COMPLETE,
        diagnostics=tuple(diagnostics),
        issues=tuple(issues),
        analyzer_id=AnalyzerId("sqlfluff"),
        version=SQLFLUFF_VERSION,
        file_count=len(files),
    )
    return report_from_tools(root, (tool,), coverage=notices)


def _collect_queries(root: Path, name: str, queries: list[_Query], uncovered: set[str]) -> None:
    path = (root / name).resolve()
    relative = path.relative_to(root).as_posix()
    document = PythonSourceDocument.read(path)
    extracted = extract_sql_literals(path, document.document.text)
    if extracted.gaps:
        uncovered.add(relative)
    for literal in extracted.literals:
        size = len(SQLRequest(queries=(literal.text,)).model_dump_json().encode("utf-8"))
        if size > _MAX_BATCH_BYTES:
            uncovered.add(relative)
        else:
            queries.append(_Query(literal, document, relative))


def _batches(queries: Sequence[_Query]) -> Iterator[tuple[_Query, ...]]:
    batch: list[_Query] = []
    size = 0
    for query in queries:
        query_size = len(SQLRequest(queries=(query.literal.text,)).model_dump_json().encode("utf-8"))
        if batch and (size + query_size > _MAX_BATCH_BYTES or len(batch) >= MAX_QUERIES):
            yield tuple(batch)
            batch = []
            size = 0
        batch.append(query)
        size += query_size
    if batch:
        yield tuple(batch)


def _analyze_batch(
    batch: tuple[_Query, ...], *, root: Path, deadline: float, runner: ProcessExecutor, outcomes: list[bool]
) -> _BatchReport:
    request = SQLRequest(queries=tuple(query.literal.text for query in batch))

    def compute() -> _BatchReport:
        return _map_response(batch, _run_worker(request, root=root, deadline=deadline, runner=runner))

    if runner is not DEFAULT_EXECUTOR:
        return compute()
    return cached_value(
        "sqlfluff-embedded-batch",
        inputs=lambda: (SQLFLUFF_VERSION, *request.queries),
        compute=compute,
        encode=lambda value: parse_unique_json(value.response.model_dump_json()),
        decode=lambda payload: _map_response(batch, _worker_response(json.dumps(payload), len(request.queries))),
        keep=KEEP_PER_UNIT,
        outcomes=outcomes,
    )


def _map_response(batch: tuple[_Query, ...], response: SQLResponse) -> _BatchReport:
    diagnostics: list[Diagnostic] = []
    uncovered: set[str] = set()
    for query, result in zip(batch, response.results, strict=True):
        if result.unsupported:
            uncovered.add(query.relative)
        else:
            diagnostics.extend(_diagnostic(item, query) for item in result.violations)
    return _BatchReport(response, tuple(diagnostics), frozenset(uncovered))


def _run_worker(request: SQLRequest, *, root: Path, deadline: float, runner: ProcessExecutor) -> SQLResponse:
    limited = process_request(
        (sys.executable, "-I", "-m", "sarj_standards.libs.linting.sqlfluff_worker"),
        cwd=root,
        input_bytes=request.model_dump_json().encode("utf-8"),
        max_input_bytes=MAX_INPUT_BYTES,
        timeout_seconds=_TIMEOUT_SECONDS,
        deadline=deadline,
    )
    output = runner.run(replace(limited, max_wall_seconds=_ANALYSIS_SECONDS))
    if output.returncode or output.stderr.strip():
        message = "SQL worker returned an execution failure"
        raise ValueError(message)
    return _worker_response(output.stdout, len(request.queries))


def _worker_response(data: str, query_count: PositiveInt) -> SQLResponse:
    parse_unique_json(data)
    response = SQLResponse.model_validate_json(data)
    if response.version != SQLFLUFF_VERSION or len(response.results) != query_count:
        message = "SQL worker version or query count does not match the request"
        raise ValueError(message)
    return response


def _diagnostic(violation: SQLViolation, query: _Query) -> Diagnostic:
    source = query.literal.source_point(line=violation.line, column=violation.column)
    point = query.document.point(line=source.line, column=source.column)
    if point is None:
        message = "SQLFluff diagnostic could not be mapped to Python source"
        raise ValueError(message)
    return Diagnostic(
        code=violation.code,
        rule_id=violation.code,
        message=violation.description,
        severity=Severity.ERROR,
        source="sqlfluff",
        location=Location(query.relative, position=point),
    )
