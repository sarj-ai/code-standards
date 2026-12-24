from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_sql_lint.clickhouse_options import MANIFEST_NAME, ClickHouseMigrationFacts
from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    declared_dialect,
    is_dump_file,
    physical_lines,
)


if TYPE_CHECKING:
    from pathlib import Path


_MARKER: Final = re.compile(r"^[ \t]*--[ \t]*migrate:(up|down)\b", re.IGNORECASE)
_MANIFEST: Final = '[sql.clickhouse-single-statement-migration]\nmigration_roots = ["db/clickhouse/migrations"]\n'
_BAD: Final = (
    "-- migrate:up transaction:false\n"
    "CREATE TABLE IF NOT EXISTS events_a (id UUID) ENGINE = MergeTree ORDER BY id;\n"
    "CREATE TABLE IF NOT EXISTS events_b (id UUID) ENGINE = MergeTree ORDER BY id;\n"
    "\n"
    "-- migrate:down transaction:false\n"
    "DROP TABLE IF EXISTS events_a;\n"
)
_GOOD: Final = (
    "-- migrate:up transaction:false\n"
    "CREATE TABLE IF NOT EXISTS events_a (id UUID) ENGINE = MergeTree ORDER BY id;\n"
    "\n"
    "-- migrate:down transaction:false\n"
    "DROP TABLE IF EXISTS events_a;\n"
)
_COMMENT_MARK: Final = re.compile(r"/\*|\*/")
_QUOTES: Final = frozenset({"'", '"', "`"})
_UNESCAPED_LITERAL: Final = re.compile(
    r"(?<![\w$])(?P<tag>\$\w*\$).*?(?P=tag)|\N{LEFT SINGLE QUOTATION MARK}.*?\N{RIGHT SINGLE QUOTATION MARK}|"
    r"\N{LEFT DOUBLE QUOTATION MARK}.*?\N{RIGHT DOUBLE QUOTATION MARK}",
    re.DOTALL,
)


@final
class ClickhouseSingleStatementMigration(Rule):
    id = "clickhouse-single-statement-migration"
    code = "SARJ142"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Keep each ClickHouse dbmate migration section to a single SQL statement.",
        rationale=(
            "The ClickHouse driver executes one statement per query. Putting multiple statements inside a single "
            "dbmate migrate:up or migrate:down section causes migrations to fail or execute only partially."
        ),
        remediation="Split each statement into its own numbered ClickHouse migration file with paired up/down sections.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Treats a file as a ClickHouse migration when a parent directory is named clickhouse, the file "
                "declares -- dialect: clickhouse, or it lies under a [sql.clickhouse-single-statement-migration] "
                "migration_roots entry in .sarj-standards.toml."
            ),
            (
                "Requires explicit dbmate -- migrate:up or -- migrate:down section markers; abstains on init scripts "
                "and files without markers."
            ),
            (
                "Counts statements by splitting on semicolons outside quoted literals, heredocs and SQL comments; "
                "does not validate ClickHouse DDL syntax. Rows written inline after INSERT ... FORMAT count as SQL, so "
                "a semicolon in them needs a suppression."
            ),
        ),
        examples={
            "multiple-statements-in-section": RuleExample(
                title="Two statements in one ClickHouse migrate:up section fail under single-statement execution",
                outcome=ExampleOutcome.MATCH,
                files={MANIFEST_NAME: _MANIFEST, "db/clickhouse/migrations/001_events.sql": _BAD},
                focus_path="db/clickhouse/migrations/001_events.sql",
                expected_count=1,
                public=True,
            ),
            "single-statement-per-section": RuleExample(
                title="Each ClickHouse migration section holds exactly one statement",
                outcome=ExampleOutcome.NO_MATCH,
                files={MANIFEST_NAME: _MANIFEST, "db/clickhouse/migrations/001_events.sql": _GOOD},
                focus_path="db/clickhouse/migrations/001_events.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._facts = ClickHouseMigrationFacts()

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if is_dump_file(source, path) or not self._is_clickhouse_migration(path, source):
            return []
        sections = _dbmate_sections(source)
        if not sections:
            return []
        findings: list[Diagnostic] = []
        for section in sections:
            statement_lines = _statement_start_lines(section.body, base_line=section.start_line + 1)
            if len(statement_lines) > 1:
                findings.append(
                    Diagnostic(
                        path,
                        statement_lines[1],
                        1,
                        self.code,
                        f"ClickHouse migrate:{section.name} section contains {len(statement_lines)} statements; "
                        "split into one statement per migration file.",
                        severity=DefaultLevel.ERROR,
                    )
                )
        return findings

    def _is_clickhouse_migration(self, path: Path, source: str) -> bool:
        binding = self._facts.binding(path)
        return (
            (binding is not None and binding.options.owns(binding.root, path))
            or any(part.casefold() == "clickhouse" for part in path.parent.parts)
            or declared_dialect(source) == "clickhouse"
        )


@dataclass(frozen=True, slots=True)
class _MigrationSection:
    name: str
    start_line: int
    body: str


@dataclass(frozen=True, slots=True)
class _ScanAdvance:
    cursor: int
    line_delta: int


def _dbmate_sections(source: str) -> list[_MigrationSection]:
    lines = physical_lines(source)
    markers = [
        (index + 1, match.group(1).lower())
        for index, line in enumerate(lines)
        if (match := _MARKER.match(line)) is not None
    ]
    if not markers:
        return []
    return [
        _MigrationSection(
            name=kind,
            start_line=line_no,
            body="\n".join(lines[line_no : markers[idx + 1][0] - 1 if idx + 1 < len(markers) else None]),
        )
        for idx, (line_no, kind) in enumerate(markers)
    ]


def _statement_start_lines(body: str, *, base_line: int) -> list[int]:
    starts: list[int] = []
    current_start: int | None = None
    line = base_line
    index = 0
    length = len(body)
    while index < length:
        if (comment_skip := _skip_comment(body, index)) is not None:
            index = comment_skip.cursor
            line += comment_skip.line_delta
            continue
        char = body[index]
        advance = _skip_quoted(body, index, char) if char in _QUOTES else _skip_unescaped_literal(body, index)
        if advance is not None:
            if current_start is None:
                current_start = line
            index = advance.cursor
            line += advance.line_delta
            continue
        if char == ";":
            if current_start is not None:
                starts.append(current_start)
                current_start = None
        elif char == "\n":
            line += 1
        elif not char.isspace() and current_start is None:
            current_start = line
        index += 1
    if current_start is not None:
        starts.append(current_start)
    return starts


def _skip_comment(body: str, index: int) -> _ScanAdvance | None:
    if body.startswith(("--", "//", "# ", "#!"), index):
        newline = body.find("\n", index)
        return _ScanAdvance(len(body), 0) if newline < 0 else _ScanAdvance(newline + 1, 1)
    if body.startswith("/*", index):
        return _ScanAdvance((end := _block_comment_end(body, index)), body.count("\n", index, end))
    return None


def _block_comment_end(body: str, start: int) -> int:
    depth = 0
    for mark in _COMMENT_MARK.finditer(body, start):
        depth += 1 if mark[0] == "/*" else -1
        if depth == 0:
            return mark.end()
    first_close = body.find("*/", start + 2)
    return len(body) if first_close < 0 else first_close + 2


def _skip_unescaped_literal(body: str, start: int) -> _ScanAdvance | None:
    literal = _UNESCAPED_LITERAL.match(body, start)
    return None if literal is None else _ScanAdvance(literal.end(), literal[0].count("\n"))


def _skip_quoted(body: str, start: int, quote: str) -> _ScanAdvance:
    index = start + 1
    length = len(body)
    newlines = 0
    while index < length:
        char = body[index]
        if char == "\\" and index + 1 < length:
            newlines += int(body[index + 1] == "\n")
            index += 2
            continue
        if char == quote:
            if index + 1 < length and body[index + 1] == quote:
                index += 2
                continue
            return _ScanAdvance(index + 1, newlines)
        if char == "\n":
            newlines += 1
        index += 1
    return _ScanAdvance(length, newlines)
