from __future__ import annotations

from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_migration_source,
    mask_sql,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    source_location,
    split_statements,
    sql_relation_key,
)
from sarj_sql_lint.rules._dbmate_backfill import locked_backfill
from sarj_sql_lint.rules._dbmate_validation import locked_validation


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


_NON_PRODUCTION_PARTS = frozenset({"test", "tests", "testing", "__tests__"})
_SECTION_DIRECTIVE = re.compile(r"^\s*--\s*(?:migrate:|\+goose\s+)(up|down)\b", re.IGNORECASE)
_IDENT = (
    r'(?:(?:"(?:""|[^"\n])+")|[A-Za-z_][A-Za-z0-9_$]*)(?:\s*\.\s*(?:(?:"(?:""|[^"\n])+")|[A-Za-z_][A-Za-z0-9_$]*))*'
)
_CREATE_TABLE = re.compile(
    rf"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<table>{_IDENT})(?=\s|\(|;|$)",
    re.IGNORECASE,
)
_INSERT = re.compile(rf"^\s*(?:INSERT\s+INTO|COPY)\s+(?P<table>{_IDENT})(?=\s|\(|;|$)", re.IGNORECASE)
_ALTER_TABLE = re.compile(
    rf"^\s*ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?P<table>{_IDENT})(?=\s|\(|;|$)(?P<body>[\s\S]*)",
    re.IGNORECASE,
)
_ADDED_CONSTRAINT = re.compile(
    rf"\bADD\s+CONSTRAINT\s+(?P<name>{_IDENT})\s+(?:CHECK|FOREIGN\s+KEY)(?=\s|\()", re.IGNORECASE
)
_DROPPED_CONSTRAINT = re.compile(
    rf"\bDROP\s+CONSTRAINT\s+(?:IF\s+EXISTS\s+)?(?P<name>{_IDENT})(?![\w$])(?:\s+RESTRICT\b|(?P<cascade>\s+CASCADE\b))?",
    re.IGNORECASE,
)
_CREATED_INDEX = re.compile(
    rf"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?P<name>{_IDENT})\s+ON\b",
    re.IGNORECASE,
)
_DROPPED_INDEX = re.compile(
    rf"\s*+DROP\s++INDEX\s++(?:CONCURRENTLY\s++)?(?:IF\s++EXISTS\s++)?(?P<name>{_IDENT})(?:\s++RESTRICT)?+\s*+;?+\s*+",
    re.IGNORECASE,
)
_SWAP_BOUNDARY = re.compile(r"\s*(?:ABORT|COMMIT|END|ROLLBACK|COPY|DELETE|INSERT|MERGE|UPDATE|WITH)\b", re.IGNORECASE)
_CONTRACT_ACTION = re.compile(
    r"\bDROP\b(?!\s+NOT\s+NULL\b)|\bRENAME\b"
    r"|\bALTER\s+(?:COLUMN\s+)?(?:\S+\s+)?(?:SET\s+DATA\s+)?TYPE\b(?!\s+(?:ADD|DROP|RESET|RESTART|SET)\b)"
)
_NORMALIZE_SPACE = re.compile(r"\s+")
_PHASE_REVIEW_LIMIT = 3


class _Phase(StrEnum):
    EXPAND = "EXPAND"
    BACKFILL = "BACKFILL"
    ENFORCE = "ENFORCE"
    CONTRACT = "CONTRACT"


@dataclass(frozen=True, slots=True)
class _Constraint:
    table: str
    name: str


@final
class MixedMigrationPhases(Rule):
    id = "mixed-migration-phases"
    code = "SARJ119"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Review mixed migration phases and PostgreSQL scans under an exclusive schema lock.",
        rationale=(
            "Combining data movement with destructive or enforcing schema changes removes deployment checkpoints and "
            "makes lock duration, rollback, and compatibility harder to control. PostgreSQL holds an exclusive "
            "schema lock through an adjacent backfill or CHECK validation in the same dbmate batch."
        ),
        remediation=(
            "Split expand, backfill, enforcement, and contract work into independently deployable migrations. "
            "Review atomicity, locking, runtime and rollback requirements in the change description."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only authored production migration forward sections are checked; generated migrations, dumps, tests, fixtures, schemas, and rollback sections are excluded.",
            "Fresh-table seed data, indexes, and constraints are folded into the table's expand phase.",
            "Dropping a CHECK or foreign key that is added back under the same name, with no data statement or transaction end between them, counts only as the addition; the rule does not compare the old and new definitions.",
            "Dropping one index that is created again under the same name, with no data statement or transaction end between them, counts only as the creation; the rule compares neither the definitions nor the schemas.",
            "Dollar-quoted procedure and anonymous-block bodies and dynamically executed SQL are intentionally ignored.",
            "The general phase check reports BACKFILL plus CONTRACT or three distinct phases.",
            "In a PostgreSQL dbmate up section, the rule also reports a plain UPDATE immediately after adding an unconstrained column to the same existing table when the UPDATE has no WHERE clause or only checks that an added column IS NULL. Joins, CTEs, other predicates and intervening statements are outside this check.",
            "The rule reports a standalone VALIDATE CONSTRAINT after adding the same named CHECK NOT VALID on an existing table in a PostgreSQL dbmate up section when only ALTER TABLE statements separate them. Sections with SQL-standard BEGIN ATOMIC routine bodies are excluded from this lock check.",
            "dbmate sends a section as a single SQL batch even with transaction:false. Separate sections or files are evaluated separately.",
            "Header comments cannot waive phase findings; operational review belongs in the change description.",
        ),
        examples={
            "rename-backfill-contract": RuleExample(
                title="An existing-table backfill immediately removes its legacy column",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/004_credentials.sql": "ALTER TABLE credential ADD COLUMN token TEXT;\n"
                    "UPDATE credential SET token = legacy_token;\n"
                    "ALTER TABLE credential DROP COLUMN legacy_token;\n"
                },
                focus_path="migrations/004_credentials.sql",
                expected_count=1,
                public=True,
            ),
            "add-column-and-backfill": RuleExample(
                scenario="dbmate-lock-lifetime",
                title="A dbmate backfill extends the exclusive lock from adding a column",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/005_normalized_name.sql": "-- migrate:up\n"
                    "ALTER TABLE account ADD COLUMN normalized_name TEXT;\n"
                    "UPDATE account SET normalized_name = LOWER(name) WHERE normalized_name IS NULL;\n"
                },
                focus_path="migrations/005_normalized_name.sql",
                expected_count=1,
                public=True,
            ),
            "add-column-before-separate-backfill": RuleExample(
                scenario="dbmate-lock-lifetime",
                title="The schema migration commits before the backfill",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/005_normalized_name.sql": "-- migrate:up\nALTER TABLE account ADD COLUMN normalized_name TEXT;\n",
                    "migrations/006_backfill_normalized_name.sql": "-- migrate:up\n"
                    "UPDATE account SET normalized_name = LOWER(name)\n"
                    "WHERE id >= 1000 AND id < 2000 AND normalized_name IS NULL;\n",
                },
                focus_path="migrations/005_normalized_name.sql",
                expected_count=0,
                public=True,
            ),
            "add-check-and-validate": RuleExample(
                scenario="dbmate-check-lock-lifetime",
                title="An adjacent CHECK validation retains the exclusive lock from adding the constraint",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/007_limit.sql": "-- migrate:up\n"
                    "ALTER TABLE account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) NOT VALID;\n"
                    "ALTER TABLE account VALIDATE CONSTRAINT positive_limit;\n",
                },
                focus_path="migrations/007_limit.sql",
                expected_count=1,
                public=True,
            ),
            "add-check-before-separate-validation": RuleExample(
                scenario="dbmate-check-lock-lifetime",
                title="The schema migration commits before CHECK validation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/007_limit.sql": "-- migrate:up\n"
                    "ALTER TABLE account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) NOT VALID;\n",
                    "migrations/008_validate_limit.sql": "-- migrate:up\n"
                    "ALTER TABLE account VALIDATE CONSTRAINT positive_limit;\n",
                },
                focus_path="migrations/008_validate_limit.sql",
                expected_count=0,
                public=True,
            ),
            "fresh-table-bootstrap": RuleExample(
                title="A fresh lookup table is created, seeded, and indexed atomically",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/004_status.sql": "CREATE TABLE status (id UUID PRIMARY KEY, name TEXT NOT NULL);\n"
                    "INSERT INTO status VALUES ('00000000-0000-0000-0000-000000000001', 'ready');\n"
                    "CREATE INDEX status_name_idx ON status(name);\n"
                },
                focus_path="migrations/004_status.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        parts = {part.casefold() for part in path.parts}
        if (
            not _NON_PRODUCTION_PARTS.isdisjoint(parts)
            or not is_migration_source(path, source)
            or is_dump_file(source, path)
            or is_generated_migration(path, source)
        ):
            return []
        forward = _forward_section(source)
        masked = _mask_dollar_bodies(forward, mask_sql_literals_and_comments(forward, mask_dollar_literals=True))
        return (
            _find_mixed_phase_diagnostic(path, masked, self.code)
            or locked_backfill(path, source, masked, self.code)
            or locked_validation(path, source, masked, self.code)
        )


def _find_mixed_phase_diagnostic(path: Path, masked: str, code: str) -> list[Diagnostic]:
    phases: set[_Phase] = set()
    first_lines: dict[_Phase, int] = {}
    fresh_tables: set[str] = set()
    statements = split_statements(masked)
    texts = ["\n".join(fragment.text for fragment in statement).strip() for statement in statements]
    for statement, text, readded, rebuilt in zip(
        statements, texts, _readded_constraints(texts), _rebuilt_indexes(texts), strict=True
    ):
        if not text or ((dropped := _DROPPED_INDEX.fullmatch(text)) and _index_name(dropped) in rebuilt):
            continue
        phase = _classify(text, fresh_tables, readded)
        if phase is None:
            continue
        line = next((fragment.line for fragment in statement if fragment.text.strip()), statement[0].line)
        phases.add(phase)
        first_lines.setdefault(phase, line)
        if _requires_phase_review(phases):
            ordered = sorted(phases, key=lambda item: first_lines[item])
            detail = ", ".join(f"{item.value} at line {first_lines[item]}" for item in ordered)
            return [
                Diagnostic(
                    path,
                    line,
                    max(1, len(statement[0].text) - len(statement[0].text.lstrip()) + 1),
                    code,
                    f"Forward migration mixes deployment phases ({detail}). Split independently deployable "
                    "phases and review atomicity, locking, runtime and rollback in the change description.",
                    severity=DefaultLevel.WARNING,
                )
            ]
    return []


def _forward_section(source: str) -> str:
    dollar_lines = {
        line
        for start, end in dollar_quoted_spans(source)
        for line in range(source_location(source, start).line, source_location(source, max(start, end - 1)).line + 1)
    }
    lines = source.splitlines(keepends=True)
    has_up = any(
        line_number not in dollar_lines
        and (match := _SECTION_DIRECTIVE.match(line)) is not None
        and match.group(1).casefold() == "up"
        for line_number, line in enumerate(lines, start=1)
    )
    active = not has_up
    output: list[str] = []
    for line_number, line in enumerate(lines, start=1):
        match = None if line_number in dollar_lines else _SECTION_DIRECTIVE.match(line)
        if match is not None:
            active = match.group(1).casefold() == "up"
        output.append(line if active else re.sub(r"[^\r\n]", " ", line))
    return "".join(output)


def _mask_dollar_bodies(source: str, masked: str) -> str:
    output = list(masked)
    for start, end in dollar_quoted_spans(source):
        for position in range(start, end):
            if output[position] not in "\r\n":
                output[position] = " "
    return "".join(output)


def _readded_constraints(statements: Sequence[str]) -> list[frozenset[_Constraint]]:
    pending: frozenset[_Constraint] = frozenset()
    readded: list[frozenset[_Constraint]] = []
    for statement in reversed(statements):
        if _SWAP_BOUNDARY.match(statement):
            pending = frozenset()
        elif match := _ALTER_TABLE.match(statement):
            table = normalize_sql_identifier(match.group("table"))
            pending |= {
                _Constraint(table, normalize_sql_identifier(added.group("name")))
                for added in _ADDED_CONSTRAINT.finditer(match.group("body"))
            }
        readded.append(pending)
    readded.reverse()
    return readded


def _rebuilt_indexes(statements: Sequence[str]) -> list[frozenset[str]]:
    pending: frozenset[str] = frozenset()
    rebuilt: list[frozenset[str]] = []
    for statement in reversed(statements):
        if _SWAP_BOUNDARY.match(statement):
            pending = frozenset()
        elif match := _CREATED_INDEX.match(statement):
            pending |= {_index_name(match)}
        rebuilt.append(pending)
    rebuilt.reverse()
    return rebuilt


def _index_name(match: re.Match[str]) -> str:
    return sql_relation_key(match.group("name"))[-1]


def _classify(statement: str, fresh_tables: set[str], readded: AbstractSet[_Constraint]) -> _Phase | None:
    normalized = statement.strip()
    upper = _NORMALIZE_SPACE.sub(" ", normalized).upper()
    if match := _CREATE_TABLE.match(normalized):
        if "IF NOT EXISTS" not in _NORMALIZE_SPACE.sub(" ", normalized[: match.start("table")]).upper():
            fresh_tables.add(normalize_sql_identifier(match.group("table")))
        return _Phase.EXPAND
    if match := _INSERT.match(normalized):
        return _Phase.EXPAND if normalize_sql_identifier(match.group("table")) in fresh_tables else _Phase.BACKFILL
    if upper.startswith(("UPDATE ", "DELETE ", "MERGE ")):
        return _Phase.BACKFILL
    if upper.startswith(("EXCHANGE TABLES ", "RENAME TABLE ")):
        return _Phase.CONTRACT
    if upper.startswith("DROP "):
        return (
            None
            if re.match(r"DROP\s+(?:TABLE|FUNCTION)\s+(?:IF\s+EXISTS\s+)?(?:PG_TEMP\.)", upper)
            else _Phase.CONTRACT
        )
    if match := _ALTER_TABLE.match(normalized):
        return _alter_phase(match, fresh_tables, readded)
    if upper.startswith(("CREATE ", "COMMENT ON ")):
        return _Phase.EXPAND
    return None


def _alter_phase(
    match: re.Match[str], fresh_tables: AbstractSet[str], readded: AbstractSet[_Constraint]
) -> _Phase | None:
    table = normalize_sql_identifier(match.group("table"))
    if table in fresh_tables:
        return _Phase.EXPAND

    def keep_drop(drop: re.Match[str]) -> str:
        replaced = _Constraint(table, normalize_sql_identifier(drop.group("name"))) in readded
        return " " if replaced and drop.group("cascade") is None else drop.group(0)

    body = _NORMALIZE_SPACE.sub(" ", mask_sql(_DROPPED_CONSTRAINT.sub(keep_drop, match.group("body")))).upper()
    if not body.strip(" ,"):
        return None
    if _CONTRACT_ACTION.search(body):
        return _Phase.CONTRACT
    if re.search(r"\bVALIDATE\s+CONSTRAINT\b|\bSET\s+NOT\s+NULL\b", body) or (
        "ADD CONSTRAINT" in body and "NOT VALID" not in body
    ):
        return _Phase.ENFORCE
    return _Phase.EXPAND


def _requires_phase_review(phases: AbstractSet[_Phase]) -> bool:
    return (_Phase.BACKFILL in phases and _Phase.CONTRACT in phases) or len(phases) >= _PHASE_REVIEW_LIMIT
