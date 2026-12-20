import ast
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
import sqlite3
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.diagnostics import Completion, Diagnostic, Location, Severity, ToolReport
from sarj_standards.libs.typed_containers import is_object_tuple


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from pydantic import NonNegativeInt


_TOOL: Final = "pytest-coverage"
_COVERAGE_SCHEMA: Final = (7, "integer")
_ARC_COLUMNS: Final = 3
_CONTEXT_COLUMNS: Final = 2
_FILE_COLUMNS: Final = 2
_COVERAGE_KEYS: Final = (
    ("file", ("path",)),
    ("context", ("context",)),
    ("arc", ("file_id", "context_id", "fromno", "tono")),
)


@dataclass(frozen=True, slots=True)
class CoverageInput:
    artifact: Path
    source: Path
    pytest_root: Path
    text_snapshot: Path | None


@dataclass(frozen=True, slots=True)
class _Case:
    path: str
    test: str
    parameter: str

    @property
    def node(self) -> str:
        return self.test + self.parameter


@dataclass(frozen=True, slots=True)
class _Arc:
    phase: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class _Context:
    case: _Case
    phase: str


def observe_coverage(root: Path, request: CoverageInput, scopes: Sequence[str]) -> ToolReport:
    if not request.source.is_file():
        msg = "--coverage-source must be a Python source file"
        raise ValueError(msg)
    if not request.pytest_root.is_dir():
        msg = "--pytest-root must be a directory"
        raise ValueError(msg)
    traces = _read_traces(root, request, tuple(map(Path, scopes)))
    return ToolReport(
        _TOOL, Completion.COMPLETE, tuple(_advisories(request.source.relative_to(root).as_posix(), traces))
    )


def _read_traces(root: Path, request: CoverageInput, scopes: Sequence[Path]) -> dict[_Case, set[_Arc]]:
    line_count = _source_line_count(request.source, request.text_snapshot)
    uri = f"{request.artifact.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as database:
            database.execute("PRAGMA trusted_schema = OFF")
            database.execute("BEGIN")
            rows = _query_arc_rows(database, request.source)
            contexts = _selected_contexts(
                database.execute("SELECT id, context FROM context"),
                root,
                pytest_root=request.pytest_root,
                scopes=scopes,
            )
            return _test_traces(rows, contexts, line_count, require_test_arcs=bool(scopes))
    except sqlite3.Error as exc:
        msg = f"could not read pytest coverage data: {exc}"
        raise ValueError(msg) from exc


def _source_line_count(source: Path, text_snapshot: Path | None) -> NonNegativeInt:
    if text_snapshot is not None:
        return _snapshot_line_count(text_snapshot)
    try:
        module = ast.parse(source.read_bytes(), filename=str(source))
    except (LookupError, SyntaxError, UnicodeError) as exc:
        msg = f"cannot parse selected Python coverage source: {source}. Supply --coverage-source-text for an alternate loader."
        raise ValueError(msg) from exc
    return max(
        (node.end_lineno or node.lineno for node in ast.walk(module) if isinstance(node, (ast.stmt, ast.expr))),
        default=1,
    )


def _snapshot_line_count(snapshot: Path) -> NonNegativeInt:
    if not snapshot.is_file():
        msg = f"--coverage-source-text must be a UTF-8 file: {snapshot}"
        raise ValueError(msg)
    try:
        with snapshot.open(encoding="utf-8") as lines:
            return sum(1 for _ in lines)
    except UnicodeError as exc:
        msg = f"cannot decode --coverage-source-text as UTF-8: {snapshot}"
        raise ValueError(msg) from exc


def _query_arc_rows(database: sqlite3.Connection, source: Path) -> Iterator[object]:
    if database.execute("SELECT version, typeof(version) FROM coverage_schema").fetchmany(2) != [_COVERAGE_SCHEMA]:
        msg = "unsupported coverage.py database schema (expected schema 7)"
        raise ValueError(msg)
    if database.execute("SELECT value FROM meta WHERE key = 'has_arcs'").fetchmany(2) != [("1",)]:
        msg = "pytest coverage data must record branch arcs"
        raise ValueError(msg)
    _validate_coverage_rows(database)
    return database.execute(
        "SELECT context_id, fromno, tono FROM arc WHERE file_id = ?",
        (_source_id(database.execute("SELECT id, path FROM file"), source),),
    )


def _validate_coverage_rows(database: sqlite3.Connection) -> None:
    for table, columns in _COVERAGE_KEYS:
        if not _has_unique_coverage_key(
            database,
            database.execute('SELECT name FROM pragma_index_list(?) WHERE "unique" = 1 AND partial = 0', (table,)),
            columns,
        ):
            msg = f"pytest coverage database is missing the unique key for {table} records"
            raise ValueError(msg)
    if database.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",):
        msg = "pytest coverage database failed its SQLite integrity check"
        raise ValueError(msg)
    references = database.execute(
        """
        SELECT "from", "table", "to" FROM pragma_foreign_key_list('arc') ORDER BY "from"
        """
    ).fetchmany(3)
    if references != [("context_id", "context", "id"), ("file_id", "file", "id")]:
        msg = "pytest coverage database is missing the branch arc references"
        raise ValueError(msg)
    if (
        database.execute("PRAGMA foreign_key_check(arc)").fetchone() is not None
        or database.execute("SELECT 1 FROM arc WHERE context_id IS NULL OR file_id IS NULL LIMIT 1").fetchone()
        is not None
    ):
        msg = "pytest coverage database contains arcs with missing file or context references"
        raise ValueError(msg)
    if (
        database.execute(
            """
        SELECT 1 FROM arc
        WHERE typeof(file_id) != 'integer' OR typeof(context_id) != 'integer'
           OR typeof(fromno) != 'integer' OR typeof(tono) != 'integer'
        LIMIT 1
        """
        ).fetchone()
        is not None
    ):
        msg = "invalid pytest coverage arc values"
        raise TypeError(msg)


def _has_unique_coverage_key(database: sqlite3.Connection, indexes: Iterator[object], columns: tuple[str, ...]) -> bool:
    expected = [(column,) for column in columns]
    for row in indexes:
        if not is_object_tuple(row) or len(row) != 1:
            continue
        (name,) = row
        if (
            isinstance(name, str)
            and database.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (name,)).fetchall() == expected
        ):
            return True
    return False


def _source_id(rows: Iterator[object], source: Path) -> int:
    workdir = Path.cwd()
    matched: list[int] = []
    for row in rows:
        if not is_object_tuple(row) or len(row) != _FILE_COLUMNS:
            msg = "invalid pytest coverage source row"
            raise ValueError(msg)
        file_id, recorded = row
        if not isinstance(file_id, int) or not isinstance(recorded, str):
            msg = "invalid pytest coverage source values"
            raise TypeError(msg)
        path = Path(recorded)
        if "\x00" in recorded or ".." in path.parts or recorded not in {str(path), path.as_posix()}:
            msg = "pytest coverage data contains a noncanonical measured file path"
            raise ValueError(msg)
        if (workdir / path).resolve().as_posix() == source.as_posix():
            matched.append(file_id)
    if len(matched) != 1:
        msg = "coverage source must match one measured path. Run the observer from the pytest working directory."
        raise ValueError(msg)
    return matched[0]


def _selected_contexts(
    rows: Iterator[object], root: Path, *, pytest_root: Path, scopes: Sequence[Path]
) -> dict[int, _Context]:
    contexts: dict[int, _Context] = {}
    for row in rows:
        if not is_object_tuple(row) or len(row) != _CONTEXT_COLUMNS:
            msg = "invalid pytest coverage context row"
            raise ValueError(msg)
        context_id, label = row
        if not isinstance(context_id, int) or not isinstance(label, str):
            msg = "invalid pytest coverage context values"
            raise TypeError(msg)
        if label:
            contexts[context_id] = _parse_context(label)
    if not contexts:
        msg = "pytest coverage data must record test contexts. Run with --cov-context=test."
        raise ValueError(msg)
    paths: dict[str, str] = {}
    for name in {context.case.path for context in contexts.values()}:
        path = pytest_root / name
        if (
            any(path.is_relative_to(scope) for scope in scopes)
            and (target := path.resolve()).is_relative_to(root)
            and target.is_file()
        ):
            paths[name] = path.relative_to(root).as_posix()
    return {
        context_id: _Context(replace(context.case, path=paths[context.case.path]), context.phase)
        for context_id, context in contexts.items()
        if context.case.path in paths
    }


def _parse_context(label: str) -> _Context:
    node, _, phase = label.rpartition("|")
    if phase not in {"setup", "run", "teardown"}:
        msg = "invalid pytest coverage phase. Run with --cov-context=test and leave the static context unset."
        raise ValueError(msg)
    if "|" in node:
        msg = "pytest coverage needs single test contexts. Leave the static context unset and omit pipes from test IDs."
        raise ValueError(msg)
    path, separator, qualified = node.partition(".py::")
    if ".py::" in qualified:
        msg = "ambiguous pytest coverage node ID"
        raise ValueError(msg)
    test, bracket, parameter = qualified.partition("[")
    if (
        not separator
        or "\x00" in node
        or not all(name.isidentifier() for part in test.split("::") for name in part.split("."))
        or (bracket and not parameter.endswith("]"))
    ):
        msg = "invalid pytest coverage node ID"
        raise ValueError(msg)
    filename = f"{path}.py"
    relative = PurePosixPath(filename)
    if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != filename:
        msg = "pytest coverage node paths must be canonical paths relative to pytest's rootdir"
        raise ValueError(msg)
    return _Context(_Case(filename, test, bracket + parameter), phase)


def _test_traces(
    rows: Iterator[object], contexts: Mapping[int, _Context], line_count: NonNegativeInt, *, require_test_arcs: bool
) -> dict[_Case, set[_Arc]]:
    traces: dict[_Case, set[_Arc]] = defaultdict(set)
    run_cases: set[_Case] = set()
    has_test_execution = False
    for row in rows:
        if not is_object_tuple(row) or len(row) != _ARC_COLUMNS:
            msg = "invalid pytest coverage arc row"
            raise ValueError(msg)
        context_id, start, end = row
        if not isinstance(context_id, int) or not isinstance(start, int) or not isinstance(end, int):
            msg = "invalid pytest coverage arc values"
            raise TypeError(msg)
        if max(abs(start), abs(end)) > line_count:
            msg = "pytest coverage contains an arc outside the selected source's lines"
            raise ValueError(msg)
        context = contexts.get(context_id)
        if context is None:
            continue
        traces[context.case].add(_Arc(context.phase, start, end))
        if max(start, end) <= 0:
            continue
        has_test_execution = True
        if context.phase == "run":
            run_cases.add(context.case)
    if not has_test_execution and require_test_arcs:
        msg = "no pytest run arcs in the selected source for the selected tests. Run with --cov-context=test --cov-branch."
        raise ValueError(msg)
    return {case: traces[case] for case in run_cases}


def _advisories(source: str, traces: Mapping[_Case, set[_Arc]]) -> Iterator[Diagnostic]:
    maxima: dict[str, dict[str, list[_Case]]] = defaultdict(dict)
    for case in sorted(traces, key=lambda item: (item.path, item.parameter, -len(traces[item]), item.test)):
        group = maxima[case.path].setdefault(case.parameter, [])
        arcs = traces[case]
        witness = next((peer for peer in group if arcs <= traces[peer]), None)
        if witness is None:
            group.append(case)
            continue
        message = (
            f"{witness.node!r} and {case.node!r} share all {len(arcs)} recorded phase-tagged arcs in {source}"
            if len(arcs) == len(traces[witness])
            else f"{case.node!r} has all {len(arcs)} recorded phase-tagged arcs in {source} also covered by {witness.node!r}"
        )
        yield Diagnostic(
            code="pytest-coverage-overlap",
            message=message,
            severity=Severity.WARNING,
            source=_TOOL,
            location=Location(case.path),
            help="Compare inputs and assertions, then verify coverage and mutation results before removing a test.",
        )
