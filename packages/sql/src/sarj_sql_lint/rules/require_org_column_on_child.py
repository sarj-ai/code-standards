from __future__ import annotations

from collections import deque
from dataclasses import dataclass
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
    source_location,
)
from sarj_sql_lint.rules._org_schema import (
    ORG_COLUMN,
    AddOrgColumn,
    AddOrgKey,
    CreateOrgTable,
    DropOrgColumn,
    DropOrgTable,
    ForeignKey,
    OrgEvent,
    RenameOrgTable,
    SetOrgNotNull,
    TableFacts,
    is_authored_migration,
    org_events,
    relation_key,
    relation_name,
    sibling_migrations,
    state_from_events,
    table_facts,
)


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence
    from pathlib import Path


@final
class RequireOrgColumnOnChild(Rule):
    id = "require-org-column-on-child"
    code = "SARJ136"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A new table referencing an organization-scoped table should declare organization_id itself.",
        rationale=(
            "A child table without its own organization column can only be scoped to a tenant by joining through its "
            "parent, so queries and policies that filter by organization either skip the filter or pay for the join, "
            "and a missed join leaks rows across organizations."
        ),
        remediation=(
            "Add a NOT NULL organization_id column to the new table and reference the parent with a composite "
            "foreign key (organization_id, parent_id). For an already-applied migration, leave it unchanged and "
            "add organization_id in a forward migration."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only CREATE TABLE in authored PostgreSQL migrations is checked (including foreign keys added to that table by ALTER TABLE in the same migration); dumps, generated migrations, rollback files and fixtures are excluded.",
            "The referenced table must be known to declare a NOT NULL organization_id in the same file or a sibling migration under the same migrations directory, and not have organization_id made nullable or dropped later; unknown or shared-row parents are silent.",
            "References made by the whole primary key are skipped: one-to-one extension tables need no organization column of their own; join and item tables whose key merely includes the parent column are still checked. Temporary tables, tables defined with LIKE, tables dropped in a later statement or migration, and tables that gain organization_id through a later ALTER TABLE (including after a table rename or schema move) are skipped. The column name organization_id is fixed. Tables that are deliberately organization-agnostic need a suppression with a reason.",
        ),
        examples={
            "child-without-organization": RuleExample(
                title="New table references an organization-scoped table but has no organization column",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_notes.sql": "-- migrate:up\n"
                    "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
                    "CREATE TABLE note_tag (note_id UUID NOT NULL REFERENCES note (id), tag TEXT NOT NULL);\n"
                },
                focus_path="migrations/001_notes.sql",
                expected_count=1,
                public=True,
            ),
            "child-with-organization": RuleExample(
                title="New table declares its own organization column",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_notes.sql": "-- migrate:up\n"
                    "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
                    "CREATE TABLE note_tag (\n"
                    "  organization_id UUID NOT NULL,\n"
                    "  note_id UUID NOT NULL REFERENCES note (id),\n"
                    "  tag TEXT NOT NULL\n"
                    ");\n"
                },
                focus_path="migrations/001_notes.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if "references" not in source.casefold() or not is_authored_migration(path, source):
            return []
        facts = tuple(table_facts(source))
        if not any(_is_unchecked_new_child(fact) for fact in facts):
            return []
        siblings = sibling_migrations(path)
        earlier_required = frozenset(state_from_events(siblings.earlier_events()).required)
        same_file_events = org_events(source)
        later_events: tuple[tuple[OrgEvent, ...], ...] | None = None
        findings: list[Diagnostic] = []
        for index, fact in enumerate(facts):
            if not _is_unchecked_new_child(fact):
                continue
            tracked = _same_file_org_parents(
                _non_pk_foreign_keys(fact, _table_constraints(fact, facts[index + 1 :], same_file_events)),
                earlier_required,
                same_file_events,
            )
            if not tracked:
                continue
            if later_events is None:
                later_events = tuple(siblings.later_events())
            if (parent := _live_org_parent(fact, tracked, same_file_events, later_events)) is not None:
                location = source_location(source, fact.start)
                findings.append(
                    Diagnostic(
                        path,
                        location.line,
                        location.column,
                        self.code,
                        f"New table `{relation_name(fact.table)}` references organization-scoped `{parent}` but "
                        f"declares no `{ORG_COLUMN}` column; add it and use a composite foreign key so the table is "
                        "scoped to its organization directly.",
                        DefaultLevel.WARNING,
                    )
                )
        return findings


def _is_unchecked_new_child(fact: TableFacts) -> bool:
    return fact.created and not fact.temporary and not fact.copies_columns and ORG_COLUMN not in fact.columns


def _non_pk_foreign_keys(fact: TableFacts, constraints: _TableConstraints) -> list[ForeignKey]:
    table_key = relation_key(fact.table)
    pk_columns = set(constraints.primary_key)
    return [
        key
        for key in constraints.foreign_keys
        if set(key.columns) != pk_columns and relation_key(key.target) != table_key
    ]


@dataclass(slots=True)
class _TrackedParent:
    label: str
    table: str | None
    required: bool

    def apply(self, event: OrgEvent) -> None:
        if self.table is None or event.table != self.table:
            return
        match event:
            case DropOrgTable():
                self.required = False
                self.table = None
            case RenameOrgTable(target=target):
                self.table = target
            case AddOrgColumn(required=True):
                self.required = True
            case SetOrgNotNull(required=required):
                self.required = required
            case DropOrgColumn():
                self.required = False
            case CreateOrgTable() | AddOrgColumn() | AddOrgKey():
                pass


def _same_file_org_parents(
    foreign_keys: Sequence[ForeignKey],
    earlier_required: Collection[str],
    same_file_events: Sequence[OrgEvent],
) -> list[_TrackedParent]:
    return [
        parent
        for key in foreign_keys
        if (parent := _evaluate_fk_in_file(key, earlier_required, same_file_events)) is not None
    ]


def _evaluate_fk_in_file(
    key: ForeignKey, earlier_required: Collection[str], same_file_events: Sequence[OrgEvent]
) -> _TrackedParent | None:
    required = set(earlier_required)
    index = 0
    while index < len(same_file_events) and same_file_events[index].start <= key.start:
        _apply_required_event(same_file_events[index], required)
        index += 1
    target_key = relation_key(key.target)
    required_at_fk = target_key in required
    parent = _TrackedParent(relation_name(key.target), target_key, required_at_fk)
    for event in same_file_events[index:]:
        parent.apply(event)
    return parent if (required_at_fk or parent.required) else None


def _apply_required_event(event: OrgEvent, required: set[str]) -> None:
    match event:
        case CreateOrgTable(required=True) | AddOrgColumn(required=True):
            required.add(event.table)
        case SetOrgNotNull(required=is_required):
            if is_required:
                required.add(event.table)
            else:
                required.discard(event.table)
        case DropOrgTable() | DropOrgColumn():
            required.discard(event.table)
        case RenameOrgTable(table=old, target=new):
            if old in required:
                required.discard(old)
                required.add(new)
        case CreateOrgTable() | AddOrgColumn() | AddOrgKey():
            pass


@dataclass(frozen=True, slots=True)
class _TableConstraints:
    foreign_keys: tuple[ForeignKey, ...]
    primary_key: tuple[str, ...]


@dataclass(slots=True)
class _TableIdentity:
    table: str
    pending: deque[OrgEvent]
    dropped: bool = False

    def advance_before(self, next_start: int) -> None:
        while self.pending and self.pending[0].start < next_start:
            match self.pending.popleft():
                case DropOrgTable(table=name) if name == self.table:
                    self.dropped = True
                    return
                case RenameOrgTable(table=name, target=target) if name == self.table:
                    self.table = target
                case (
                    DropOrgTable()
                    | RenameOrgTable()
                    | CreateOrgTable()
                    | AddOrgColumn()
                    | SetOrgNotNull()
                    | DropOrgColumn()
                    | AddOrgKey()
                ):
                    pass


def _table_constraints(
    fact: TableFacts, following_facts: Sequence[TableFacts], same_file_events: Sequence[OrgEvent]
) -> _TableConstraints:
    identity = _TableIdentity(
        relation_key(fact.table),
        deque(event for event in same_file_events if event.start > fact.start),
    )
    foreign_keys = list(fact.foreign_keys)
    primary_key = fact.primary_key
    for later in following_facts:
        identity.advance_before(later.start)
        if identity.dropped:
            break
        if relation_key(later.table) != identity.table:
            continue
        if later.created:
            break
        foreign_keys.extend(later.foreign_keys)
        if not primary_key and later.primary_key:
            primary_key = later.primary_key
    return _TableConstraints(tuple(foreign_keys), primary_key)


@dataclass(slots=True)
class _ChildState:
    table: str
    has_org: bool = False
    dropped: bool = False

    def apply(self, event: OrgEvent) -> None:
        if event.table != self.table:
            return
        match event:
            case DropOrgTable():
                self.dropped = True
            case RenameOrgTable():
                self.table = event.target
            case AddOrgColumn():
                self.has_org = True
            case SetOrgNotNull() if event.required:
                self.has_org = True
            case DropOrgColumn():
                self.has_org = False
            case _:
                pass


def _live_org_parent(
    fact: TableFacts,
    tracked_parents: Sequence[_TrackedParent],
    same_file_events: Sequence[OrgEvent],
    later_files_events: Iterable[tuple[OrgEvent, ...]],
) -> str | None:
    state = _ChildState(relation_key(fact.table))
    for event in same_file_events:
        if event.start <= fact.start:
            continue
        state.apply(event)
        if state.dropped:
            return None
    for file_events in later_files_events:
        for event in file_events:
            state.apply(event)
            if state.dropped:
                return None
            for parent in tracked_parents:
                parent.apply(event)
    if state.has_org:
        return None
    return next((parent.label for parent in tracked_parents if parent.required), None)
