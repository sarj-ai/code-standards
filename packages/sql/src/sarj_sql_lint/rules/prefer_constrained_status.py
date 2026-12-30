from __future__ import annotations

from collections import deque
from dataclasses import dataclass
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
    normalize_sql_identifier,
    source_location,
)
from sarj_sql_lint.rules._column_contracts import child, column_key, column_offset, table_contracts, unparenthesize
from sarj_sql_lint.rules._later_checks import dropped_columns_later, is_rollback
from sarj_sql_lint.rules._schema_invariants import table_key


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_sql_lint.rules._column_contracts import TableContract


_BOOLEAN = re.compile(r"\bBOOL(?:EAN)?\b", re.IGNORECASE)
_BOOLEAN_TYPES = frozenset({"bool", "boolean"})
_BUILTIN_SCALAR_TYPES = frozenset(
    {
        "bigint",
        "bigserial",
        "bit",
        "bool",
        "boolean",
        "box",
        "bpchar",
        "bytea",
        "char",
        "character",
        "cidr",
        "circle",
        "date",
        "datemultirange",
        "daterange",
        "decimal",
        "float",
        "float4",
        "float8",
        "inet",
        "int",
        "int2",
        "int4",
        "int4multirange",
        "int4range",
        "int8",
        "int8multirange",
        "int8range",
        "integer",
        "interval",
        "json",
        "jsonb",
        "line",
        "lseg",
        "macaddr",
        "macaddr8",
        "money",
        "name",
        "numeric",
        "nummultirange",
        "numrange",
        "oid",
        "path",
        "pg_lsn",
        "point",
        "polygon",
        "real",
        "regclass",
        "regconfig",
        "regdictionary",
        "regnamespace",
        "regoper",
        "regoperator",
        "regproc",
        "regprocedure",
        "regrole",
        "regtype",
        "serial",
        "serial2",
        "serial4",
        "serial8",
        "smallint",
        "smallserial",
        "text",
        "time",
        "timestamp",
        "timestamptz",
        "timetz",
        "tsmultirange",
        "tsquery",
        "tsrange",
        "tstzmultirange",
        "tstzrange",
        "tsvector",
        "uuid",
        "varbit",
        "varchar",
        "xml",
    }
)
_INTERVAL_UNITS = frozenset({"year", "month", "day", "hour", "minute", "second"})
_UNQUOTED_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_$\u0080-\U0010ffff]*")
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
            "Checks only authored PostgreSQL forward migration CREATE TABLE definitions (rollback sections and down migrations are skipped). For CHECK-based analysis, top-level AND conjuncts (including De Morgan NOT (A OR B) splits) whose non-constant column references are all NOT NULL or PRIMARY KEY BOOLEAN columns are grouped into connected components of two to six flags; conjuncts referencing nullable flags, non-boolean columns (other than IS [NOT] NULL on built-in non-composite NOT NULL or PRIMARY KEY columns or IS [NOT] DISTINCT FROM NULL on any NOT NULL or PRIMARY KEY columns) or generated columns are excluded without poisoning sibling pure-boolean conjuncts, so cross-type, nullable-flag, or generated-column constraints that indirectly pin a boolean constant are not solved. Unknown expressions or functions within pure-boolean conjuncts referencing participating flags exclude their group. Duplicate columns, empty delimited identifiers, dumps and generated migrations are excluded.",
            "Truth tables conjoin every pure-boolean CHECK conjunct sharing a participating column. Supported predicates include AND, OR, NOT, boolean equality/inequality, IN, IS [NOT] TRUE/FALSE/NULL and IS [NOT] DISTINCT FROM between known boolean operands. Constant false CHECKs and opaque column-free CHECKs exclude the table. Tautologies, contradictions and restrictions equivalent to independent fields are excluded.",
            "For unguarded tables, matches three or more distinct curated lifecycle-stage boolean columns (bare or prefixed with is_/was_/has_/been_/has_been_) that are not guarded by any non-tautological multi-column CHECK conjunct.",
            "Skips groups whose flags are all dropped by direct ALTER TABLE statements in later sibling migrations. Unqualified names assume public. Partial removals, renames and dynamic SQL require review.",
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
            booleans = tuple(column for column in columns if _is_plain_boolean(source, table.offset, column))
            if (
                len(booleans) < _MIN_FLAGS
                or not _has_valid_table_identifiers(table, columns)
                or is_rollback(path, source, table.offset + column_offset(booleans[0]))
            ):
                continue
            findings.extend(self._table_findings(path, source, table, booleans))
        return findings

    def _table_findings(
        self, path: Path, source: str, table: TableContract, booleans: tuple[exp.ColumnDef, ...]
    ) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        checks = table.checks
        non_null = _non_null_columns(source, table, table.columns)
        candidates = tuple(_status_candidates(booleans, checks, non_null))
        unguarded = _unguarded_lifecycle_candidate(booleans, checks, non_null)
        if not candidates and unguarded is None:
            return []
        key = table_key(child(table.schema, "this"))
        dropped: frozenset[str] = dropped_columns_later(path, source, key) if key is not None else frozenset()
        for column, names in candidates:
            if names <= dropped:
                continue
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
        if unguarded is not None and unguarded[1] <= dropped:
            remaining = tuple(column for column in booleans if column_key(column) not in dropped)
            unguarded = _unguarded_lifecycle_candidate(remaining, checks, non_null)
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


@dataclass(frozen=True, slots=True)
class _SplitItem:
    node: exp.Expr
    negated: bool


@dataclass(frozen=True, slots=True)
class _NonNullColumns:
    all: frozenset[str]
    scalar: frozenset[str]


def _status_candidates(
    booleans: tuple[exp.ColumnDef, ...],
    checks: tuple[exp.Expr, ...],
    non_null: _NonNullColumns,
) -> Iterator[tuple[exp.ColumnDef, frozenset[str]]]:
    flags = {name: column for column in booleans if (name := column_key(column)) in non_null.all}
    if len(flags) < _MIN_FLAGS:
        return
    candidates: list[tuple[exp.ColumnDef, frozenset[str]]] = []
    for names, guards in _check_components(checks, flags.keys(), non_null):
        if len(names) > _MAX_FLAGS:
            continue
        ordered = tuple(sorted(names))
        accepted = _accepted_states(guards, ordered, non_null)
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


def _split_conjuncts(checks: tuple[exp.Expr, ...]) -> tuple[exp.Expr, ...]:
    result: list[exp.Expr] = []
    stack = [_SplitItem(check, negated=False) for check in reversed(checks)]
    while stack:
        item = stack.pop()
        node = unparenthesize(item.node)
        if isinstance(node, exp.Not) and (inner := child(node, "this")) is not None:
            stack.append(_SplitItem(inner, negated=not item.negated))
        elif (not item.negated and isinstance(node, exp.And)) or (item.negated and isinstance(node, exp.Or)):
            right = child(node, "expression")
            left = child(node, "this")
            if right is not None:
                stack.append(_SplitItem(right, negated=item.negated))
            if left is not None:
                stack.append(_SplitItem(left, negated=item.negated))
        else:
            result.append(exp.Not(this=node.copy()) if item.negated else node)
    return tuple(result)


def _check_components(
    checks: tuple[exp.Expr, ...],
    flag_names: AbstractSet[str],
    non_null: _NonNullColumns,
) -> Iterator[tuple[frozenset[str], tuple[exp.Expr, ...]]]:
    nodes = chain.from_iterable(check.walk() for check in checks)
    if len(checks) > _MAX_CHECKS or sum(1 for _ in islice(nodes, _MAX_PREDICATE_NODES + 1)) > _MAX_PREDICATE_NODES:
        return
    conjuncts = _split_conjuncts(checks)
    referenced = [_effective_columns(conjunct, non_null) for conjunct in conjuncts]
    if any(
        not names and _boolean_value(conjunct, {}, non_null) is not True
        for conjunct, names in zip(conjuncts, referenced, strict=True)
    ):
        return
    pure_checks: list[exp.Expr] = []
    pure_referenced: list[frozenset[str]] = []
    for conjunct, names in zip(conjuncts, referenced, strict=True):
        if names and names <= flag_names:
            pure_checks.append(conjunct)
            pure_referenced.append(names)
    yield from _connected_checks(tuple(pure_checks), pure_referenced)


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


def _accepted_states(
    checks: tuple[exp.Expr, ...],
    names: tuple[str, ...],
    non_null: _NonNullColumns,
) -> frozenset[tuple[bool, ...]] | None:
    accepted: set[tuple[bool, ...]] = set()
    for values in product((False, True), repeat=len(names)):
        bindings = dict(zip(names, values, strict=True))
        outcomes = tuple(_boolean_value(check, bindings, non_null) for check in checks)
        if any(outcome is None for outcome in outcomes):
            return None
        if all(outcomes):
            accepted.add(values)
    return frozenset(accepted)


def _non_null_columns(source: str, table: TableContract, columns: tuple[exp.ColumnDef, ...]) -> _NonNullColumns:
    names = {
        column_key(column)
        for column in columns
        if _is_not_null(column)
        or any(isinstance(item.kind, exp.PrimaryKeyColumnConstraint) for item in column.constraints)
    }
    names.update(_table_pk_columns(table))
    all_non_null = frozenset(names)
    scalar = frozenset(
        name
        for column in columns
        if (name := column_key(column)) in all_non_null
        and _builtin_scalar_type(source, table.offset, column) is not None
    )
    return _NonNullColumns(all=all_non_null, scalar=scalar)


def _table_pk_columns(table: TableContract) -> Iterator[str]:
    for pk in table.schema.find_all(exp.PrimaryKey):
        for item in pk.iter_expressions():
            if item.arg_key != "expressions":
                continue
            identifier = child(item, "this") if isinstance(item, exp.Column) else item
            if isinstance(identifier, exp.Identifier):
                yield normalize_sql_identifier(identifier.sql(dialect="postgres", comments=False))


def _builtin_scalar_type(source: str, table_offset: int, column: exp.ColumnDef) -> str | None:
    if column.kind is None:
        return None
    identifier = child(column, "this")
    if (
        identifier is None
        or not isinstance(ident_end := identifier.meta.get("end"), int)
        or (parsed := _parse_unqualified_type_name(source, table_offset + ident_end + 1)) is None
        or (matched := _consume_builtin_type_tail(source, *parsed)) is None
    ):
        return None
    canonical, end = matched
    tail = _skip_ws_and_comments(source, end)
    if (tail < len(source) and source[tail] in {"[", "."}) or (
        (next_word := _read_unquoted_word(source, tail)) is not None and next_word[0] == "array"
    ):
        return None
    return canonical


def _parse_unqualified_type_name(source: str, pos: int) -> tuple[str, int] | None:
    if (first := _read_unquoted_word(source, pos)) is None:
        return None
    word, pos = first
    dot_pos = _skip_ws_and_comments(source, pos)
    if dot_pos < len(source) and source[dot_pos] == ".":
        if word != "pg_catalog" or (second := _read_unquoted_word(source, dot_pos + 1)) is None:
            return None
        word, pos = second
    return word, pos


def _consume_builtin_type_tail(source: str, word: str, pos: int) -> tuple[str, int] | None:
    if word == "double":
        end = _consume_words(source, pos, ("precision",))
        return None if end is None else ("double precision", end)
    if word in {"char", "character", "bit"}:
        if (varying := _consume_words(source, pos, ("varying",))) is not None:
            word = f"{word} varying"
            pos = varying
        end = _skip_optional_parens(source, pos)
        return None if end is None else (word, end)
    if word in {"time", "timestamp"}:
        return _consume_temporal_tail(source, word, pos)
    if word == "interval":
        end = _consume_interval_tail(source, pos)
        return None if end is None else ("interval", end)
    if word not in _BUILTIN_SCALAR_TYPES:
        return None
    end = _skip_optional_parens(source, pos)
    return None if end is None else (word, end)


def _consume_temporal_tail(source: str, word: str, pos: int) -> tuple[str, int] | None:
    if (pos_after_parens := _skip_optional_parens(source, pos)) is None:
        return None
    for tz_words in (("with", "time", "zone"), ("without", "time", "zone")):
        if (after_tz := _consume_words(source, pos_after_parens, tz_words)) is not None:
            return f"{word} {' '.join(tz_words)}", after_tz
    return word, pos_after_parens


def _consume_interval_tail(source: str, pos: int) -> int | None:
    if (pos_after_parens := _skip_optional_parens(source, pos)) is None:
        return None
    first_unit = _read_unquoted_word(source, pos_after_parens)
    if first_unit is None or first_unit[0] not in _INTERVAL_UNITS:
        return pos_after_parens
    pos = first_unit[1]
    if (after_to := _consume_words(source, pos, ("to",))) is not None:
        second_unit = _read_unquoted_word(source, after_to)
        if second_unit is not None and second_unit[0] in _INTERVAL_UNITS:
            pos = second_unit[1]
    return _skip_optional_parens(source, pos)


def _skip_ws_and_comments(source: str, pos: int) -> int:
    length = len(source)
    while pos < length:
        if source[pos].isspace():
            pos += 1
        elif source.startswith("--", pos):
            newline = source.find("\n", pos + 2)
            pos = length if newline == -1 else newline + 1
        elif source.startswith("/*", pos):
            pos = _skip_block_comment(source, pos + 2)
        else:
            break
    return pos


def _skip_block_comment(source: str, pos: int) -> int:
    depth = 1
    length = len(source)
    while pos < length and depth > 0:
        if source.startswith("/*", pos):
            depth += 1
            pos += 2
        elif source.startswith("*/", pos):
            depth -= 1
            pos += 2
        else:
            pos += 1
    return pos if depth == 0 else length


def _read_unquoted_word(source: str, pos: int) -> tuple[str, int] | None:
    pos = _skip_ws_and_comments(source, pos)
    match = _UNQUOTED_WORD.match(source, pos)
    return None if match is None else (match.group(0).lower(), match.end())


def _consume_words(source: str, pos: int, expected: tuple[str, ...]) -> int | None:
    for word in expected:
        token = _read_unquoted_word(source, pos)
        if token is None or token[0] != word:
            return None
        pos = token[1]
    return pos


def _skip_optional_parens(source: str, pos: int) -> int | None:
    pos = _skip_ws_and_comments(source, pos)
    if pos >= len(source) or source[pos] != "(":
        return pos
    depth = 1
    pos += 1
    length = len(source)
    while pos < length and depth > 0:
        pos = _skip_ws_and_comments(source, pos)
        if pos >= length:
            return None
        char = source[pos]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        pos += 1
    return pos if depth == 0 else None


def _is_not_null(column: exp.ColumnDef) -> bool:
    return any(
        isinstance(item.kind, exp.NotNullColumnConstraint) and item.kind.args.get("allow_null") is not True
        for item in column.constraints
    )


def _effective_columns(node: exp.Expr, non_null: _NonNullColumns) -> frozenset[str]:
    return frozenset(column_key(column) for column in _iter_effective_columns(node, non_null))


def _unguarded_lifecycle_candidate(
    booleans: tuple[exp.ColumnDef, ...],
    checks: tuple[exp.Expr, ...],
    non_null: _NonNullColumns,
) -> tuple[exp.ColumnDef, frozenset[str]] | None:
    if len(booleans) < _MIN_UNGUARDED_LIFECYCLE_FLAGS:
        return None
    flags = {name: column for column in booleans if (name := column_key(column)) in non_null.all}
    checked_columns = _guarded_lifecycle_columns(checks, flags.keys(), non_null)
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


def _guarded_lifecycle_columns(
    checks: tuple[exp.Expr, ...],
    flag_names: AbstractSet[str],
    non_null: _NonNullColumns,
) -> frozenset[str]:
    guarded: set[str] = set()
    for conjunct in _split_conjuncts(checks):
        guarded.update(_conjunct_guarded_columns(conjunct, flag_names, non_null))
    return frozenset(guarded)


def _conjunct_guarded_columns(
    conjunct: exp.Expr,
    flag_names: AbstractSet[str],
    non_null: _NonNullColumns,
) -> frozenset[str]:
    cols = _effective_unqualified_columns(conjunct, non_null)
    if len(cols) < _MIN_FLAGS:
        return frozenset()
    known_bools = tuple(sorted(cols & flag_names))
    if (
        len(known_bools) > _MAX_FLAGS
        or sum(1 for _ in islice(conjunct.walk(), _MAX_PREDICATE_NODES + 1)) > _MAX_PREDICATE_NODES
    ):
        return cols
    outcomes = [
        (values, _boolean_value(conjunct, dict(zip(known_bools, values, strict=True)), non_null))
        for values in product((False, True), repeat=len(known_bools))
    ]
    if all(outcome is True for _, outcome in outcomes):
        return frozenset()
    if cols <= flag_names and all(outcome is not None for _, outcome in outcomes):
        accepted = frozenset(values for values, outcome in outcomes if outcome is True)
        return frozenset(chain.from_iterable(_dependent_factors(accepted, known_bools)))
    return cols


def _effective_unqualified_columns(node: exp.Expr, non_null: _NonNullColumns) -> frozenset[str]:
    return frozenset(column_key(column) for column in _iter_effective_columns(node, non_null) if not column.table)


def _iter_effective_columns(node: exp.Expr, non_null: _NonNullColumns) -> Iterator[exp.Column]:
    stack: list[exp.Expr] = [node]
    while stack:
        current = stack.pop()
        if _non_null_literal(current, non_null) is not None:
            continue
        if isinstance(current, exp.Column):
            yield current
        else:
            stack.extend(current.iter_expressions())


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


def _is_plain_boolean(source: str, table_offset: int, column: exp.ColumnDef) -> bool:
    return _builtin_scalar_type(source, table_offset, column) in _BOOLEAN_TYPES and not any(
        isinstance(item.kind, exp.ComputedColumnConstraint) for item in column.constraints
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


def _non_null_literal(node: exp.Expr, non_null: _NonNullColumns) -> bool | None:
    node = unparenthesize(node)
    if isinstance(node, exp.Is):
        subject = child(node, "this")
        right = child(node, "expression")
        if (
            subject is not None
            and right is not None
            and isinstance(unparenthesize(right), exp.Null)
            and _is_bare_non_null_column(subject, non_null.scalar)
        ):
            return bool(node.args.get("negate"))
    if isinstance(node, exp.NullSafeEQ | exp.NullSafeNEQ):
        left = child(node, "this")
        right = child(node, "expression")
        if left is None or right is None:
            return None
        if (isinstance(unparenthesize(right), exp.Null) and _is_bare_non_null_column(left, non_null.all)) or (
            isinstance(unparenthesize(left), exp.Null) and _is_bare_non_null_column(right, non_null.all)
        ):
            return isinstance(node, exp.NullSafeNEQ)
    return None


def _is_bare_non_null_column(node: exp.Expr, non_null: AbstractSet[str]) -> bool:
    node = unparenthesize(node)
    return isinstance(node, exp.Column) and not node.table and column_key(node) in non_null


def _boolean_value(
    node: exp.Expr | None,
    values: Mapping[str, bool],
    non_null: _NonNullColumns,
) -> bool | None:
    if node is None:
        return None
    node = unparenthesize(node)
    if (resolved := _non_null_literal(node, non_null)) is not None:
        return resolved
    if isinstance(node, exp.Boolean):
        return node.sql(comments=False).upper() == "TRUE"
    if isinstance(node, exp.Column):
        return None if node.table else values.get(column_key(node))
    if isinstance(node, exp.Not):
        value = _boolean_value(child(node, "this"), values, non_null)
        return None if value is None else not value
    if isinstance(node, exp.And | exp.Or):
        return _connective_value(node, values, non_null)
    if isinstance(node, exp.Is):
        return _is_value(node, values, non_null)
    if isinstance(node, exp.EQ | exp.NEQ | exp.NullSafeEQ | exp.NullSafeNEQ):
        return _comparison_value(node, values, non_null)
    if isinstance(node, exp.In) and not node.args.get("query") and node.expressions:
        return _in_value(node, values, non_null)
    return None


def _connective_value(
    node: exp.And | exp.Or,
    values: Mapping[str, bool],
    non_null: _NonNullColumns,
) -> bool | None:
    short_circuit = isinstance(node, exp.Or)
    left = _boolean_value(child(node, "this"), values, non_null)
    right = _boolean_value(child(node, "expression"), values, non_null)
    if left is short_circuit or right is short_circuit:
        return short_circuit
    if left is None or right is None:
        return None
    return not short_circuit


def _is_value(
    node: exp.Is,
    values: Mapping[str, bool],
    non_null: _NonNullColumns,
) -> bool | None:
    negate = bool(node.args.get("negate"))
    left = _boolean_value(child(node, "this"), values, non_null)
    right_node = child(node, "expression")
    if right_node is not None and isinstance(unparenthesize(right_node), exp.Null):
        return None if left is None else negate
    right = _boolean_value(right_node, values, non_null)
    if left is None or right is None:
        return None
    return (left != right) if negate else (left == right)


def _comparison_value(
    node: exp.EQ | exp.NEQ | exp.NullSafeEQ | exp.NullSafeNEQ,
    values: Mapping[str, bool],
    non_null: _NonNullColumns,
) -> bool | None:
    left_node = child(node, "this")
    right_node = child(node, "expression")
    left = _boolean_value(left_node, values, non_null)
    right = _boolean_value(right_node, values, non_null)
    if isinstance(node, exp.NullSafeEQ | exp.NullSafeNEQ):
        left_null = left_node is not None and isinstance(unparenthesize(left_node), exp.Null)
        right_null = right_node is not None and isinstance(unparenthesize(right_node), exp.Null)
        if (left is not None and right_null) or (right is not None and left_null):
            return isinstance(node, exp.NullSafeNEQ)
    if left is None or right is None:
        return None
    return left != right if isinstance(node, exp.NEQ | exp.NullSafeNEQ) else left == right


def _in_value(
    node: exp.In,
    values: Mapping[str, bool],
    non_null: _NonNullColumns,
) -> bool | None:
    target = _boolean_value(child(node, "this"), values, non_null)
    if target is None:
        return None
    options = tuple(
        _boolean_value(item, values, non_null) for item in node.iter_expressions() if item.arg_key == "expressions"
    )
    if not options:
        return None
    if any(option == target for option in options):
        return True
    return None if any(option is None for option in options) else False
