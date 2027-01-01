from dataclasses import dataclass
from itertools import chain, pairwise
import re
from typing import TYPE_CHECKING, Literal, NamedTuple, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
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
    source_location,
    sql_relation_key,
)
from sarj_sql_lint.rules._constraint_analysis import (
    Token,
    consume,
    embedded_alter_tokens,
    identifier,
    matching_paren,
    sequence,
    table_actions,
    top_level_tokens,
)
from sarj_sql_lint.rules._org_schema import (
    is_authored_migration,
    relation_key,
    relation_name,
    sibling_migrations,
)
from sarj_sql_lint.rules.require_fk_index import up_statements


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from pathlib import Path


_ALTER = re.compile(r"\bALTER\s+TABLE\b", re.IGNORECASE)
_CREATE = re.compile(r"\bCREATE\s+(?:(?:GLOBAL|LOCAL|TEMP|TEMPORARY|UNLOGGED)\s+)*TABLE\b", re.IGNORECASE)
_REQUIRES = re.compile(rf"\b(?:SET|ADD(?:\s+CONSTRAINT\s+{POSTGRES_IDENTIFIER_PART})?)\s+NOT\s+NULL\b", re.IGNORECASE)
_WRITTEN_TABLE = re.compile(
    rf"\b(?:UPDATE|MERGE\s+INTO)\s+(?:ONLY\s+)?(?P<table>{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*)",
    re.IGNORECASE,
)


class _Alteration(NamedTuple):
    table: str
    action: Sequence[Token]
    offset: int


@dataclass(frozen=True, slots=True)
class _Constraint:
    name: str
    body: Sequence[Token]


@final
class SetNotNullRequiresValidatedConstraint(Rule):
    id = "set-not-null-requires-validated-constraint"
    code = "SARJ150"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="SET NOT NULL on an existing PostgreSQL table should use a constraint that is already validated.",
        rationale=(
            "SET NOT NULL reads the whole table to look for nulls while it holds an ACCESS EXCLUSIVE lock, so every "
            "read and write of that table waits for the scan. PostgreSQL 12 and later skip the scan when a validated "
            "CHECK constraint already proves that the column has no nulls, and validating that constraint does not "
            "block reads or writes."
        ),
        remediation=(
            "Add CHECK (column IS NOT NULL) NOT VALID, run VALIDATE CONSTRAINT in a later migration, and then set NOT "
            "NULL and drop the CHECK. On PostgreSQL 18, add CONSTRAINT name NOT NULL column NOT VALID and validate it "
            "in a later migration; no SET NOT NULL is needed. For a column that the same migration adds with a "
            "DEFAULT, write NOT NULL in ADD COLUMN."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only forward sections of authored PostgreSQL migrations are checked. Dumps, generated migrations and rollbacks are excluded.",
            "Tables that the same migration creates are excluded, because no other session uses them yet.",
            "A column that the same migration adds without a DEFAULT, and does not fill with UPDATE or MERGE, is excluded: SET NOT NULL can only succeed there when the table is empty.",
            "A constraint counts as proof when this or an earlier migration in the same tree validated it. The rule does not follow renamed tables, columns or constraints.",
            "The rule cannot see table sizes. For a table that stays small, suppress the finding with that reason.",
        ),
        examples={
            "scan-under-exclusive-lock": RuleExample(
                title="SET NOT NULL scans an existing table while nobody can use it",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/002_email.sql": (
                        "UPDATE account SET email = '' WHERE email IS NULL;\n"
                        "ALTER TABLE account ALTER COLUMN email SET NOT NULL;\n"
                    )
                },
                focus_path="supabase/migrations/002_email.sql",
                expected_count=1,
                public=True,
            ),
            "validated-check-proves-presence": RuleExample(
                title="A validated CHECK lets SET NOT NULL skip the scan",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/002_check.sql": (
                        "ALTER TABLE account ADD CONSTRAINT email_present CHECK (email IS NOT NULL) NOT VALID;\n"
                    ),
                    "supabase/migrations/003_validate.sql": "ALTER TABLE account VALIDATE CONSTRAINT email_present;\n",
                    "supabase/migrations/004_require.sql": (
                        "ALTER TABLE account ALTER COLUMN email SET NOT NULL, DROP CONSTRAINT email_present;\n"
                    ),
                },
                focus_path="supabase/migrations/004_require.sql",
                expected_count=0,
                public=True,
            ),
            "default-added-then-required": RuleExample(
                title="A column added with a DEFAULT is made required by a second, scanning statement",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/002_retries.sql": (
                        "ALTER TABLE job ADD COLUMN retries INTEGER DEFAULT 0;\n"
                        "ALTER TABLE job ALTER COLUMN retries SET NOT NULL;\n"
                    )
                },
                focus_path="supabase/migrations/002_retries.sql",
                expected_count=1,
                public=True,
                scenario="column-added-with-default",
            ),
            "default-and-required-together": RuleExample(
                title="ADD COLUMN with NOT NULL and a constant DEFAULT needs no scan",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/002_retries.sql": (
                        "ALTER TABLE job ADD COLUMN retries INTEGER NOT NULL DEFAULT 0;\n"
                    )
                },
                focus_path="supabase/migrations/002_retries.sql",
                expected_count=0,
                public=True,
                scenario="column-added-with-default",
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _ALTER.search(source) is None or _REQUIRES.search(source) is None or not is_authored_migration(path, source):
            return []
        source = mask_copy_input(source)
        alterations = tuple(_alterations(source))
        created = _created_tables(source, alterations)
        findings: list[Diagnostic] = []
        for index, (table, action, offset) in enumerate(alterations):
            if (column := _required_column(action)) is None or table in created:
                continue
            before = _on_table(alterations[:index], table)
            added = _addition(before, column)
            if (added is not None and _has_no_rows(added, source[added.offset : offset])) or _is_proven(
                chain(_earlier_alterations(path, table), before), column
            ):
                continue
            location = source_location(source, offset)
            findings.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=_message(table, column, has_default=added is not None and _has_default(added)),
                    severity=DefaultLevel.WARNING,
                )
            )
        return findings


def _message(table: str, column: str, *, has_default: bool) -> str:
    scan = f"Requiring `{column}` here scans all of `{table.removeprefix('public.')}` while it blocks every read and write of it."
    if has_default:
        return f"{scan} Write NOT NULL next to the DEFAULT in ADD COLUMN instead, which skips this scan."
    return (
        f"{scan} Add `CHECK ({column} IS NOT NULL) NOT VALID`, or `NOT NULL {column} NOT VALID` on PostgreSQL 18, and "
        "run `VALIDATE CONSTRAINT` in a later migration first."
    )


def _alterations(source: str) -> Iterator[_Alteration]:
    for offset, tokens in up_statements(source, _ALTER, mask_dollar_literals=False):
        altered = table_actions(tokens) or table_actions(embedded_alter_tokens(tokens))
        if altered is None:
            continue
        table = relation_key(altered[0])
        for action in altered[1]:
            yield _Alteration(table, action, offset - tokens[0].start + action[0].start)


def _on_table(alterations: Iterable[_Alteration], table: str) -> tuple[_Alteration, ...]:
    return tuple(item for item in alterations if item.table == table)


def _addition(alterations: Sequence[_Alteration], column: str) -> _Alteration | None:
    return next((item for item in reversed(alterations) if _added_column(item.action) == column), None)


def _created_tables(source: str, alterations: Iterable[_Alteration]) -> frozenset[str]:
    created: set[str] = set()
    for _, tokens in up_statements(source, _CREATE, mask_dollar_literals=False):
        for index in range(1, len(tokens)):
            if not consume(tokens, index, "TABLE"):
                continue
            name = index + 4 if sequence(tokens, index + 1, ("IF", "NOT", "EXISTS")) else index + 1
            if (parsed := identifier(tokens, name)) is not None:
                created.add(relation_key(parsed[0]))
            break
    for table, action, _ in alterations:
        if table in created and sequence(action, 0, ("RENAME", "TO")) and (name := identifier(action, 2)) is not None:
            created.add(f"{table.rpartition('.')[0]}.{relation_name(name[0])}")
    return frozenset(created)


def _earlier_alterations(path: Path, table: str) -> Iterator[_Alteration]:
    name = table.rpartition(".")[2].casefold()
    for version in sibling_migrations(path).earlier_versions:
        try:
            source = version.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if name in source.casefold():
            yield from _on_table(_alterations(mask_copy_input(source)), table)


def _has_no_rows(added: _Alteration, following: str) -> bool:
    return not _has_default(added) and not any(
        relation_key(sql_relation_key(match["table"])) == added.table
        for match in _WRITTEN_TABLE.finditer(mask_sql_literals_and_comments(following))
    )


def _has_default(added: _Alteration) -> bool:
    return any(consume(added.action, at, "DEFAULT") for at in range(len(added.action)))


def _required_column(action: Sequence[Token]) -> str | None:
    if consume(action, 0, "ALTER"):
        parsed = identifier(action, 2 if consume(action, 1, "COLUMN") else 1)
        return parsed[0][0] if parsed is not None and sequence(action, parsed[1], ("SET", "NOT", "NULL")) else None
    constraint = _added_constraint(action)
    if constraint is None or _is_deferred(constraint.body):
        return None
    return _not_null_column(constraint.body)


def _added_column(action: Sequence[Token]) -> str | None:
    if not consume(action, 0, "ADD") or any(consume(action, 1, word) for word in ("CONSTRAINT", "CHECK", "NOT")):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    parsed = identifier(action, cursor + 3 if sequence(action, cursor, ("IF", "NOT", "EXISTS")) else cursor)
    return None if parsed is None else parsed[0][0]


def _is_proven(alterations: Iterable[_Alteration], column: str) -> bool:
    validated: dict[str, bool] = {}
    for table, action, _ in alterations:
        if (added := _added_constraint(action)) is not None:
            if (kind := _presence_kind(added.body, column)) is not None:
                name = added.name or f"{table.rpartition('.')[2]}_{column}_{kind}"
                validated[name] = not _is_deferred(added.body)
        elif (name := _named(action, "VALIDATE")) is not None and name in validated:
            validated[name] = True
        elif (name := _named(action, "DROP")) is not None:
            validated.pop(name, None)
    return any(validated.values())


def _presence_kind(body: Sequence[Token], column: str) -> Literal["check", "not_null"] | None:
    if _not_null_column(body) == column:
        return "not_null"
    if not consume(body, 0, "CHECK") or (closing := matching_paren(body, 1)) is None:
        return None
    return "check" if _implies_presence(body[2:closing], column) else None


def _added_constraint(action: Sequence[Token]) -> _Constraint | None:
    if not consume(action, 0, "ADD"):
        return None
    if not consume(action, 1, "CONSTRAINT"):
        return _Constraint("", action[1:])
    parsed = identifier(action, 2)
    return None if parsed is None else _Constraint(parsed[0][0], action[parsed[1] :])


def _not_null_column(body: Sequence[Token]) -> str | None:
    if not sequence(body, 0, ("NOT", "NULL")) or (parsed := identifier(body, 2)) is None:
        return None
    return parsed[0][0]


def _is_deferred(body: Sequence[Token]) -> bool:
    top = top_level_tokens(body)
    return any(sequence(top, at, ("NOT", word)) for at in range(len(top)) for word in ("VALID", "ENFORCED"))


def _named(action: Sequence[Token], verb: str) -> str | None:
    if not sequence(action, 0, (verb, "CONSTRAINT")):
        return None
    parsed = identifier(action, 4 if sequence(action, 2, ("IF", "EXISTS")) else 2)
    return None if parsed is None else parsed[0][0]


def _implies_presence(condition: Sequence[Token], column: str) -> bool:
    while condition and condition[0].text == "(" and matching_paren(condition, 0) == len(condition) - 1:
        condition = condition[1:-1]
    top = top_level_tokens(condition)
    if any(consume(top, at, "OR") for at in range(len(top))):
        return False
    ands = [at for at in _top_level_positions(condition) if consume(condition, at, "AND")]
    if ands:
        edges = [-1, *ands, len(condition)]
        return any(_implies_presence(condition[left + 1 : right], column) for left, right in pairwise(edges))
    parsed = identifier(condition, 0)
    return (
        parsed is not None
        and relation_name(parsed[0]) == column
        and sequence(condition, parsed[1], ("IS", "NOT", "NULL"))
        and len(condition) == parsed[1] + 3
    )


def _top_level_positions(tokens: Sequence[Token]) -> Iterator[int]:
    depth = 0
    for index, token in enumerate(tokens):
        depth += {"(": 1, ")": -1}.get(token.text, 0)
        if depth == 0:
            yield index
