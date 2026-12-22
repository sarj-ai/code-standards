from __future__ import annotations

from collections import deque
from itertools import chain, combinations, islice, product
import re
from typing import TYPE_CHECKING, final, override

from sqlglot import exp

from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    is_dump_file,
    is_generated_migration,
    is_postgres_migration,
    source_location,
)
from sarj_sql_lint.rules._column_contracts import child, column_key, column_offset, table_contracts, unparenthesize


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_sql_lint.rules._column_contracts import TableContract


_BOOLEAN = re.compile(r"\bBOOL(?:EAN)?\b", re.IGNORECASE)
_MAX_FLAGS = 6
_MIN_FLAGS = 2
_MAX_CHECKS = 32
_MAX_PREDICATE_NODES = 512
_MIN_UNGUARDED_LIFECYCLE_FLAGS = 3
_LIFECYCLE_PREFIX = re.compile(r"^(?:has_been|is|was|has|been)_(.+)$")
_LIFECYCLE_STAGES = frozenset(
    {
        "aborted",
        "accepted",
        "acknowledged",
        "activated",
        "aligned",
        "annotated",
        "approved",
        "archived",
        "assigned",
        "audited",
        "authenticated",
        "authorized",
        "built",
        "canceled",
        "cancelled",
        "chunked",
        "claimed",
        "classified",
        "closed",
        "compiled",
        "completed",
        "confirmed",
        "deactivated",
        "declined",
        "decoded",
        "deleted",
        "delivered",
        "diarized",
        "dispatched",
        "downloaded",
        "drafted",
        "embedded",
        "encoded",
        "enriched",
        "errored",
        "escalated",
        "evaluated",
        "expired",
        "exported",
        "extracted",
        "failed",
        "finalized",
        "finished",
        "frozen",
        "fulfilled",
        "imported",
        "indexed",
        "ingested",
        "initiated",
        "labeled",
        "locked",
        "migrated",
        "normalized",
        "onboarded",
        "opened",
        "paid",
        "parsed",
        "paused",
        "preprocessed",
        "processed",
        "provisioned",
        "published",
        "purged",
        "queued",
        "received",
        "refunded",
        "rejected",
        "rendered",
        "reopened",
        "replicated",
        "requested",
        "resolved",
        "resumed",
        "retired",
        "reviewed",
        "revoked",
        "scheduled",
        "scored",
        "sent",
        "settled",
        "shipped",
        "signed",
        "started",
        "submitted",
        "suspended",
        "synced",
        "timed_out",
        "tokenized",
        "transcoded",
        "transcribed",
        "unlocked",
        "unpublished",
        "uploaded",
        "validated",
        "verified",
        "viewed",
    }
)


@final
class PreferConstrainedStatus(Rule):
    id = "prefer-constrained-status"
    code = "SARJ129"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Review CHECK-constrained or multi-boolean lifecycle flags for a single status column.",
        rationale=(
            "A CHECK that rules out combinations of multiple required booleans exposes a shared state contract, and "
            "three or more unguarded lifecycle-stage boolean columns on one table allow impossible state combinations. "
            "A single constrained status column represents the permitted states explicitly and eliminates invalid flag combinations."
        ),
        remediation=(
            "Review whether these booleans represent one lifecycle. Retain an authoritative Boolean "
            "when one bit determines the rest; use one constrained status TEXT NOT NULL CHECK (status IN (...)) "
            "column for a multiway lifecycle. Preserve every valid combination, independent field, external contract "
            "and application transition."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Advisory only: SQL proves CHECK dependence or identifies three or more unguarded lifecycle-stage boolean columns, not that every flag belongs to one domain workflow. Independent feature, preference, and mode toggles never produce findings.",
            "Checks only authored PostgreSQL migration CREATE TABLE definitions. For CHECK-based analysis, checks two to six NOT NULL BOOLEAN columns in each connected CHECK group; nullable flags, unknown expressions, functions and generated columns exclude their group. Duplicate columns, empty delimited identifiers, dumps and generated migrations are excluded.",
            "Truth tables conjoin every CHECK sharing a participating column. Supported predicates include AND, OR, NOT, boolean equality/inequality, IS TRUE/FALSE and IS [NOT] DISTINCT FROM between known boolean operands. Constant false CHECKs and opaque column-free CHECKs exclude the table. Tautologies, contradictions and restrictions equivalent to independent fields are excluded.",
            "For unguarded tables, matches three or more distinct curated lifecycle-stage boolean columns (bare or prefixed with is_/was_/has_/been_/has_been_) that do not participate in any table CHECK constraint.",
            "Tables exceeding 32 CHECKs or 512 CHECK expression nodes abstain from truth-table analysis. Connected groups exceeding six referenced columns abstain. No automatic schema rewrite is offered; DML, later ALTER statements, defaults, serialized interfaces and transition ordering require review.",
        ),
        examples={
            "dependent-lifecycle-flags": RuleExample(
                title="A CHECK makes two required flags dependent",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_job.sql": "CREATE TABLE job (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, CHECK (NOT confirmed OR requested));\n"
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=1,
                public=True,
            ),
            "joint-lifecycle-constraints": RuleExample(
                scenario="joint-lifecycle",
                title="Multiple CHECKs jointly restrict three lifecycle observations",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_job.sql": "CREATE TABLE job (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, archived BOOLEAN NOT NULL, "
                    "CHECK (NOT confirmed OR requested), CHECK (NOT archived OR confirmed));\n"
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=1,
                public=True,
            ),
            "explicit-joint-status-domain": RuleExample(
                scenario="joint-lifecycle",
                title="A reviewed status preserves all four outcomes allowed by the implication chain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_job.sql": "CREATE TABLE job (status TEXT NOT NULL CHECK (status IN ('new', 'requested', 'confirmed', 'archived')));\n"
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=0,
                public=True,
            ),
            "independent-axis-is-preserved": RuleExample(
                scenario="independent-axis",
                title="A tautological flag does not join the dependent lifecycle factor",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_job.sql": "CREATE TABLE job (requested BOOLEAN NOT NULL, confirmed BOOLEAN NOT NULL, muted BOOLEAN NOT NULL, "
                    "CHECK ((NOT confirmed OR requested) AND (muted OR NOT muted)));\n"
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=1,
                public=True,
            ),
            "explicit-status-preserves-independent-flag": RuleExample(
                scenario="independent-axis",
                title="A reviewed status models three outcomes while muted remains independent",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_job.sql": "CREATE TABLE job (status TEXT NOT NULL CHECK (status IN ('new', 'requested', 'confirmed')), "
                    "muted BOOLEAN NOT NULL);\n"
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=0,
                public=True,
            ),
            "independent-flags": RuleExample(
                title="Unrelated flags retain their independent values",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_job.sql": "CREATE TABLE job (enabled BOOLEAN NOT NULL, archived BOOLEAN NOT NULL);\n"
                },
                focus_path="supabase/migrations/001_job.sql",
                expected_count=0,
                public=True,
            ),
            "unguarded-lifecycle-booleans": RuleExample(
                scenario="unguarded-lifecycle",
                title="Three unguarded lifecycle-stage booleans allow impossible stage combinations",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_pipeline.sql": (
                        "CREATE TABLE media_item (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  is_preprocessed BOOLEAN NOT NULL DEFAULT FALSE,\n"
                        "  is_transcribed BOOLEAN NOT NULL DEFAULT FALSE,\n"
                        "  is_aligned BOOLEAN NOT NULL DEFAULT FALSE\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_pipeline.sql",
                expected_count=1,
                public=True,
            ),
            "single-pipeline-status": RuleExample(
                scenario="unguarded-lifecycle",
                title="A constrained status column replaces multi-boolean pipeline flags",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_pipeline.sql": (
                        "CREATE TABLE media_item (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'preprocessed', 'transcribed', 'aligned'))\n"
                        ");\n"
                    )
                },
                focus_path="supabase/migrations/001_pipeline.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if (
            _BOOLEAN.search(source) is None
            or not is_postgres_migration(path, source)
            or is_dump_file(source, path)
            or is_generated_migration(path, source)
        ):
            return []
        findings: list[Diagnostic] = []
        for table in table_contracts(source):
            columns = table.columns
            booleans = tuple(column for column in columns if _is_plain_boolean(column))
            if len(booleans) < _MIN_FLAGS or not _has_valid_table_identifiers(table, columns):
                continue
            checks = table.checks
            for column, names in _status_candidates(booleans, checks):
                location = source_location(source, table.offset + column_offset(column))
                findings.append(
                    Diagnostic(
                        path,
                        location.line,
                        location.column,
                        self.code,
                        f"CHECK restricts combinations of required booleans {', '.join(sorted(names))}. "
                        "Review one constrained status column for this shared state contract; preserve every valid state.",
                        DefaultLevel.WARNING,
                    )
                )
            unguarded = _unguarded_lifecycle_candidate(booleans, checks)
            if unguarded is not None:
                column, names = unguarded
                location = source_location(source, table.offset + column_offset(column))
                findings.append(
                    Diagnostic(
                        path,
                        location.line,
                        location.column,
                        self.code,
                        f"Table declares {len(names)} unguarded lifecycle booleans ({', '.join(sorted(names))}) "
                        "without a CHECK constraint. Consider a single status TEXT NOT NULL CHECK (...) column.",
                        DefaultLevel.WARNING,
                    )
                )
        return findings


def _status_candidates(
    booleans: tuple[exp.ColumnDef, ...], checks: tuple[exp.Expr, ...]
) -> Iterator[tuple[exp.ColumnDef, frozenset[str]]]:
    flags = {column_key(column): column for column in booleans if _is_not_null(column)}
    if len(flags) < _MIN_FLAGS:
        return
    candidates: list[tuple[exp.ColumnDef, frozenset[str]]] = []
    for names, guards in _check_components(checks):
        if len(names) > _MAX_FLAGS or not names <= flags.keys():
            continue
        ordered = tuple(sorted(names))
        accepted = _accepted_states(guards, ordered)
        if accepted == frozenset():
            return
        if accepted is None:
            continue
        candidates.extend(
            (column, factor)
            for factor in _dependent_factors(accepted, ordered)
            if (column := min((flags[name] for name in factor), key=column_offset, default=None)) is not None
        )
    yield from sorted(candidates, key=lambda candidate: column_offset(candidate[0]))


def _check_components(checks: tuple[exp.Expr, ...]) -> Iterator[tuple[frozenset[str], tuple[exp.Expr, ...]]]:
    nodes = chain.from_iterable(check.walk() for check in checks)
    if len(checks) > _MAX_CHECKS or sum(1 for _ in islice(nodes, _MAX_PREDICATE_NODES + 1)) > _MAX_PREDICATE_NODES:
        return
    referenced = [frozenset(column_key(column) for column in check.find_all(exp.Column)) for check in checks]
    if any(
        not names and _boolean_value(check, {}) is not True for check, names in zip(checks, referenced, strict=True)
    ):
        return
    yield from _connected_checks(checks, referenced)


def _connected_checks(
    checks: tuple[exp.Expr, ...], referenced: Sequence[frozenset[str]]
) -> Iterator[tuple[frozenset[str], tuple[exp.Expr, ...]]]:
    pending = deque((names, (check,)) for check, names in zip(checks, referenced, strict=True) if names)
    while pending:
        names, guards = pending.popleft()
        changed = True
        while changed:
            changed = False
            remaining: deque[tuple[frozenset[str], tuple[exp.Expr, ...]]] = deque()
            while pending:
                other, related = pending.popleft()
                if names & other:
                    names |= other
                    guards += related
                    changed = True
                else:
                    remaining.append((other, related))
            pending = remaining
        yield names, guards


def _accepted_states(checks: tuple[exp.Expr, ...], names: tuple[str, ...]) -> frozenset[tuple[bool, ...]] | None:
    accepted: set[tuple[bool, ...]] = set()
    for values in product((False, True), repeat=len(names)):
        bindings = dict(zip(names, values, strict=True))
        outcomes = tuple(_boolean_value(check, bindings) for check in checks)
        if any(outcome is None for outcome in outcomes):
            return None
        if all(outcomes):
            accepted.add(values)
    return frozenset(accepted)


def _is_not_null(column: exp.ColumnDef) -> bool:
    return any(
        isinstance(item.kind, exp.NotNullColumnConstraint) and item.kind.args.get("allow_null") is not True
        for item in column.constraints
    )


def _unguarded_lifecycle_candidate(
    booleans: tuple[exp.ColumnDef, ...], checks: tuple[exp.Expr, ...]
) -> tuple[exp.ColumnDef, frozenset[str]] | None:
    if len(booleans) < _MIN_UNGUARDED_LIFECYCLE_FLAGS:
        return None
    checked_columns = frozenset(
        column_key(col) for check in checks for col in check.find_all(exp.Column) if not col.table
    )
    matched: list[tuple[exp.ColumnDef, str]] = []
    seen_stages: set[str] = set()
    for column in booleans:
        entry = _unguarded_stage_entry(column, checked_columns, seen_stages)
        if entry is None:
            continue
        stage, name = entry
        seen_stages.add(stage)
        matched.append((column, name))
    if len(matched) < _MIN_UNGUARDED_LIFECYCLE_FLAGS:
        return None
    first_column = min((item[0] for item in matched), key=column_offset)
    return first_column, frozenset(item[1] for item in matched)


def _has_valid_table_identifiers(table: TableContract, columns: tuple[exp.ColumnDef, ...]) -> bool:
    return len({column_key(column) for column in columns}) == len(columns) and not any(
        not identifier.name for identifier in table.schema.find_all(exp.Identifier)
    )


def _unguarded_stage_entry(
    column: exp.ColumnDef,
    checked_columns: frozenset[str],
    seen_stages: Collection[str],
) -> tuple[str, str] | None:
    name = column_key(column)
    if name in checked_columns:
        return None
    if (stage := _lifecycle_stage(name)) is None or stage in seen_stages:
        return None
    return stage, name


def _is_plain_boolean(column: exp.ColumnDef) -> bool:
    return (
        isinstance(column.kind, exp.DataType)
        and column.kind.is_type(exp.DataType.Type.BOOLEAN)
        and not any(isinstance(item.kind, exp.ComputedColumnConstraint) for item in column.constraints)
    )


def _lifecycle_stage(col_name: str) -> str | None:
    bare = col_name.strip('"').lower()
    if bare in _LIFECYCLE_STAGES:
        return bare
    match = _LIFECYCLE_PREFIX.match(bare)
    if match is not None and match.group(1) in _LIFECYCLE_STAGES:
        return match.group(1)
    return None


def _dependent_factors(accepted: frozenset[tuple[bool, ...]], names: tuple[str, ...]) -> Iterator[frozenset[str]]:
    if len(names) < _MIN_FLAGS:
        return
    for left, right in _bipartitions(len(names)):
        left_states = _project(accepted, left)
        right_states = _project(accepted, right)
        if len(accepted) == len(left_states) * len(right_states):
            yield from _dependent_factors(left_states, tuple(names[index] for index in left))
            yield from _dependent_factors(right_states, tuple(names[index] for index in right))
            return
    yield frozenset(names)


def _bipartitions(width: int) -> Iterator[tuple[tuple[int, ...], tuple[int, ...]]]:
    for size in range(1, width):
        for tail in combinations(range(1, width), size - 1):
            left = (0, *tail)
            yield left, tuple(index for index in range(width) if index not in left)


def _project(states: frozenset[tuple[bool, ...]], indices: tuple[int, ...]) -> frozenset[tuple[bool, ...]]:
    return frozenset(tuple(state[index] for index in indices) for state in states)


def _boolean_value(node: exp.Expr | None, values: Mapping[str, bool]) -> bool | None:
    if node is None:
        return None
    node = unparenthesize(node)
    if isinstance(node, exp.Boolean):
        return node.sql(comments=False).upper() == "TRUE"
    if isinstance(node, exp.Column):
        return None if node.table else values.get(column_key(node))
    if isinstance(node, exp.Not):
        value = _boolean_value(child(node, "this"), values)
        return None if value is None else not value
    if isinstance(node, exp.And | exp.Or | exp.EQ | exp.NEQ | exp.Is | exp.NullSafeEQ | exp.NullSafeNEQ):
        left = _boolean_value(child(node, "this"), values)
        right = _boolean_value(child(node, "expression"), values)
        if left is None or right is None:
            return None
        if isinstance(node, exp.And):
            return left and right
        if isinstance(node, exp.Or):
            return left or right
        return left != right if isinstance(node, exp.NEQ | exp.NullSafeNEQ) else left == right
    return None
