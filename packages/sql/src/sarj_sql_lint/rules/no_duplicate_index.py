from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    source_location,
    sql_comments,
    sql_relation_key,
)
from sarj_sql_lint.rules._constraint_analysis import migration_section_lines
from sarj_sql_lint.rules._index_analysis import (
    IndexDefinition,
    IndexDrop,
    IndexSignature,
    authored_index_operations,
    drop_namespace_keys,
    index_namespace_key,
)
from sarj_sql_lint.rules.require_fk_index import constraint_index_keys


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


_ORDER_KEYWORD_BOUNDARY = r'(?: |(?<="))'
_MODIFIER_BOUNDARY = r'(?: |(?<=")(?!")|(?<!")(?="))'
_MODIFIER_NAME = rf"{POSTGRES_IDENTIFIER_PART}(?: *\. *{POSTGRES_IDENTIFIER_PART}){{0,2}}"
_NON_ORDERING_OPCLASS_NAME = rf"(?!(?:asc|desc|collate|nulls)(?!{POSTGRES_IDENTIFIER_CONTINUATION})){_MODIFIER_NAME}"
_BTREE_COLUMN_ORDER = re.compile(
    rf"(?P<column>{POSTGRES_IDENTIFIER_PART})"
    rf"(?:{_ORDER_KEYWORD_BOUNDARY}collate{_MODIFIER_BOUNDARY}(?P<collation>{_MODIFIER_NAME}))?"
    rf"(?:{_MODIFIER_BOUNDARY}(?P<opclass>{_NON_ORDERING_OPCLASS_NAME}))?"
    rf"(?:{_ORDER_KEYWORD_BOUNDARY}(?P<direction>asc|desc))?"
    rf"(?:{_ORDER_KEYWORD_BOUNDARY}nulls (?P<nulls>first|last))?"
)
_SIMPLE_COLUMN = re.compile(POSTGRES_IDENTIFIER_PART)
_COLUMN_WITH_MODIFIERS = re.compile(rf"(?P<column>{POSTGRES_IDENTIFIER_PART})(?P<tail> [^(.].*)?", re.DOTALL)
_MIGRATION_DIRECTION = re.compile(r"^\s*(?:migrate:|\+goose\s+)(up|down)\b", re.IGNORECASE)


@final
class NoDuplicateIndex(Rule):
    id = "no-duplicate-index"
    code = "SARJ117"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Report duplicate and conservatively covered indexes that remain active in one authored migration.",
        rationale=(
            "Duplicate definitions, non-unique copies of unique access paths, and strict B-tree prefixes can add "
            "write amplification, storage, vacuum work, and planner choices without a distinct measured read path."
        ),
        remediation=(
            "Remove the repeated definition or verify the exact query plan before retaining a potentially covered "
            "index. Preserve an index when uniqueness, key order, operator class, collation, predicate, included "
            "columns, partition scope, access method, tablespace, or storage parameters give it distinct behavior."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only explicit indexes in one authored production migration are checked; PRIMARY KEY / UNIQUE constraints declared earlier in the same migration section are compared as unique access paths at WARNING; tests, dumps, fixtures, recognized generator-owned migrations, and indexes that exist only outside the file are excluded.",
            "Apply and rollback sections in dbmate and Goose migrations are checked independently. A DROP INDEX removes a definition from its own direction before comparisons.",
            "The normalized definition includes uniqueness, table and ONLY scope, access method, ordered key expressions and operator classes, INCLUDE columns, NULLS DISTINCT treatment, storage parameters, tablespace, and WHERE predicate.",
            "Semantically equivalent expressions with different normalized source spelling are intentionally not inferred.",
            "Left-prefix review is limited to ordinary non-unique B-tree indexes with identical physical options and compatible INCLUDE coverage.",
            "Only exact normalized active duplicates block; unique/nonunique access-path comparisons and strict left-prefix advice retain WARNING because query-plan value is unresolved.",
        ),
        examples={
            "duplicate-index-shape": RuleExample(
                title="Two active indexes repeat the same normalized definition",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/002_indexes.sql": "CREATE INDEX event_owner_a ON event(owner_id DESC);\n"
                    "CREATE INDEX event_owner_b ON event ( owner_id DESC );\n"
                },
                focus_path="migrations/002_indexes.sql",
                expected_count=1,
                public=True,
            ),
            "distinct-index-predicates": RuleExample(
                title="Different partial-index predicates remain distinct",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/002_indexes.sql": "CREATE INDEX event_open ON event(owner_id) WHERE status = 'open';\n"
                    "CREATE INDEX event_closed ON event(owner_id) WHERE status = 'closed';\n"
                },
                focus_path="migrations/002_indexes.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        findings = [
            finding
            for indexes in _active_indexes_by_direction(path, source)
            for finding in self._check_active(path, source, [_normalize_column_spelling(index) for index in indexes])
        ]
        findings.sort(key=lambda diagnostic: (diagnostic.line, diagnostic.col))
        return findings

    def _check_active(self, path: Path, source: str, indexes: Sequence[IndexDefinition]) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        reported: set[int] = set()
        seen: dict[IndexSignature, IndexDefinition] = {}
        for index in indexes:
            first = seen.setdefault(index.signature, index)
            if first is index:
                continue
            reported.add(index.start)
            findings.append(
                Diagnostic(
                    path,
                    index.line,
                    index.column,
                    self.code,
                    f"Index `{index.name}` duplicates `{first.name}` on table `{index.table}`; remove the later index.",
                )
            )
        _find_repeated_access_paths(indexes, reported, findings, path, self.code)
        contexts: dict[_IndexContext, list[IndexDefinition]] = {}
        for later in indexes:
            if later.start in reported or later.unique or later.method != "btree":
                continue
            previous = contexts.setdefault(_prefix_context(later), [])
            earlier = next(
                (
                    candidate
                    for candidate in previous
                    if candidate.start not in reported
                    and (_strict_prefix_pair(candidate, later) or _strict_prefix_pair(later, candidate))
                ),
                None,
            )
            if earlier is None:
                previous.append(later)
                continue
            shorter, longer = (earlier, later) if _strict_prefix_pair(earlier, later) else (later, earlier)
            reported.add(later.start)
            findings.append(
                Diagnostic(
                    path,
                    later.line,
                    later.column,
                    self.code,
                    f"Index `{shorter.name}` is a strict left prefix of `{longer.name}` on table `{later.table}`; "
                    "the pair may overlap, so verify the exact query plan before retaining both.",
                    severity=DefaultLevel.WARNING,
                )
            )
        _find_constraint_backed_copies(source, indexes, reported, findings, path, code=self.code)
        return findings


def _normalize_column_spelling(index: IndexDefinition) -> IndexDefinition:
    normalize_key = _normalize_btree_key if index.method == "btree" else _normalize_key_column
    keys = tuple(normalize_key(key) for key in index.keys)
    include = tuple(_normalize_simple_column(column) for column in index.include)
    if keys == index.keys and include == index.include:
        return index
    return replace(index, keys=keys, include=include)


def _normalize_simple_column(column: str) -> str:
    return normalize_sql_identifier(column) if _SIMPLE_COLUMN.fullmatch(column) else column


def _normalize_key_column(key: str) -> str:
    if not key.startswith('"'):
        return key
    match = _COLUMN_WITH_MODIFIERS.fullmatch(key)
    if match is None:
        return key
    return normalize_sql_identifier(match["column"]) + (match["tail"] or "")


def _normalize_btree_key(key: str) -> str:
    if '"' not in key and not key.endswith(("asc", "desc", " first", " last")):
        return key
    match = _BTREE_COLUMN_ORDER.fullmatch(key)
    if match is None:
        return _normalize_key_column(key)
    column = normalize_sql_identifier(match["column"])
    if collation := match["collation"]:
        column = f"{column} collate {collation}"
    if opclass := match["opclass"]:
        column = f"{column} {opclass}"
    descending = match["direction"] == "desc"
    nulls = match["nulls"]
    default_nulls = "first" if descending else "last"
    ordered = f"{column} desc" if descending else column
    return f"{ordered} nulls {nulls}" if nulls and nulls != default_nulls else ordered


def _find_constraint_backed_copies(
    source: str,
    indexes: Sequence[IndexDefinition],
    reported: set[int],
    findings: list[Diagnostic],
    path: Path,
    *,
    code: str,
) -> None:
    if not indexes:
        return
    masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
    sections = migration_section_lines(source)
    for constraint in constraint_index_keys(masked):
        section = bisect_right(sections, source_location(masked, constraint.start).line)
        for index in indexes:
            if index.start in reported or index.start <= constraint.start or index.unique or index.method != "btree":
                continue
            if any((index.only, index.predicate, index.include, index.storage_parameters, index.tablespace)):
                continue
            if bisect_right(sections, index.line) != section or index.keys not in constraint.keys.get(
                sql_relation_key(index.table), ()
            ):
                continue
            reported.add(index.start)
            findings.append(
                Diagnostic(
                    path,
                    index.line,
                    index.column,
                    code,
                    f"Non-unique index `{index.name}` repeats a PRIMARY KEY or UNIQUE constraint access path "
                    f"on table `{index.table}`; remove the non-unique copy unless an exact query plan proves distinct value.",
                    severity=DefaultLevel.WARNING,
                )
            )


class _IndexAccessSignature(NamedTuple):
    only: bool
    table: str
    method: str
    keys: tuple[str, ...]
    include: tuple[str, ...]
    storage_parameters: tuple[str, ...]
    tablespace: str
    predicate: str


def index_access_signature(index: IndexDefinition) -> _IndexAccessSignature:
    return _IndexAccessSignature(
        index.only,
        index.table,
        index.method,
        index.keys,
        index.include,
        index.storage_parameters,
        index.tablespace,
        index.predicate,
    )


def _strict_prefix_pair(shorter: IndexDefinition, longer: IndexDefinition) -> bool:
    if shorter.unique or longer.unique or shorter.method != "btree" or longer.method != "btree":
        return False
    if (
        _prefix_context(shorter) != _prefix_context(longer)
        or not shorter.keys
        or len(shorter.keys) >= len(longer.keys)
        or longer.keys[: len(shorter.keys)] != shorter.keys
    ):
        return False
    available = frozenset((*longer.keys, *longer.include))
    return all(column in available for column in shorter.include)


@dataclass(frozen=True, slots=True)
class _IndexContext:
    table: str
    only: bool
    predicate: str
    storage_parameters: tuple[str, ...]
    tablespace: str


def _prefix_context(index: IndexDefinition) -> _IndexContext:
    return _IndexContext(
        table=index.table,
        only=index.only,
        predicate=index.predicate,
        storage_parameters=index.storage_parameters,
        tablespace=index.tablespace,
    )


def _active_indexes_by_direction(path: Path, source: str) -> tuple[list[IndexDefinition], ...]:
    operations = authored_index_operations(path, source)
    if not operations:
        return ()
    direction_by_line = {0: "up"}
    direction_by_line.update(
        (comment.line, direction[1].lower())
        for comment in sql_comments(source, mask_dollar_literals=True)
        if not comment.block and (direction := _MIGRATION_DIRECTION.match(comment.body))
    )
    section_lines = tuple(direction_by_line)
    active_by_direction: dict[str, dict[str, IndexDefinition]] = {"up": {}, "down": {}}
    section_indexes = tuple(active_by_direction[direction] for direction in direction_by_line.values())
    for operation in operations:
        line = source_location(source, operation.start).line if isinstance(operation, IndexDrop) else operation.line
        active = section_indexes[bisect_right(section_lines, line) - 1]
        if isinstance(operation, IndexDrop):
            for key in drop_namespace_keys(operation, set(active)):
                active.pop(key, None)
        else:
            key = index_namespace_key(operation) or f"<unnamed>@{operation.start}"
            active.setdefault(key, operation)
    return tuple(list(active.values()) for active in active_by_direction.values() if active)


def _find_repeated_access_paths(
    indexes: Sequence[IndexDefinition], reported: set[int], findings: list[Diagnostic], path: Path, code: str
) -> None:
    seen: dict[tuple[_IndexAccessSignature, bool], IndexDefinition] = {}
    for index in indexes:
        if index.start in reported:
            continue
        signature = index_access_signature(index)
        counterpart = seen.get((signature, not index.unique))
        if counterpart is None:
            seen.setdefault((signature, index.unique), index)
            continue
        nonunique, unique = (counterpart, index) if index.unique else (index, counterpart)
        reported.add(index.start)
        findings.append(
            Diagnostic(
                path,
                index.line,
                index.column,
                code,
                f"Non-unique index `{nonunique.name}` repeats unique access path `{unique.name}` on table "
                f"`{index.table}`; remove the non-unique copy unless an exact query plan proves distinct value.",
                severity=DefaultLevel.WARNING,
            )
        )
