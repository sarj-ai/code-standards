from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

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
from sarj_sql_lint.rules._later_checks import is_rollback
from sarj_sql_lint.rules._org_schema import (
    is_authored_migration,
    relation_key,
    relation_name,
    sibling_migrations,
)
from sarj_sql_lint.rules.require_fk_index import up_statements


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path


_ALTER = re.compile(r"\bALTER\s+TABLE\b", re.IGNORECASE)
_CREATE = re.compile(r"\bCREATE\s+(?:(?:GLOBAL|LOCAL|TEMP|TEMPORARY|UNLOGGED)\s+)*TABLE\b", re.IGNORECASE)
_REQUIRES = re.compile(rf"\b(?:SET|ADD(?:\s+CONSTRAINT\s+{POSTGRES_IDENTIFIER_PART})?)\s+NOT\s+NULL\b", re.IGNORECASE)
_PROOF_STEP = re.compile(r"\bCONSTRAINT\b|\bNOT\s+VALID\b|\bADD\s+CHECK\b", re.IGNORECASE)
_PLAIN_NAME = re.compile(r"[a-z_][a-z0-9_$]*")
_UNNAMED = ""
_WRITTEN_TABLE = re.compile(
    rf"\b(?:UPDATE|MERGE\s+INTO)\s+(?:ONLY\s+)?(?P<table>{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*)",
    re.IGNORECASE,
)


class _Alteration(NamedTuple):
    table: str
    actions: Sequence[Sequence[Token]]
    start: int


class _Write(NamedTuple):
    table: str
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
            "NULL. Drop the CHECK in a separate statement after that, because one ALTER TABLE runs its DROP actions "
            "first. On PostgreSQL 18, add CONSTRAINT name NOT NULL column NOT VALID and validate it "
            "in a later migration; no SET NOT NULL is needed. For a column that the same migration adds with a "
            "DEFAULT or a generated value, write NOT NULL in ADD COLUMN."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only forward sections of authored PostgreSQL migrations are checked. Dumps, generated migrations and rollbacks are excluded.",
            "Tables that the same migration creates are excluded, because no other session uses them yet.",
            "A column that the same migration adds without a value, and does not fill with UPDATE or MERGE, is excluded, because SET NOT NULL would normally fail unless the table is empty. A column filled in another way is missed.",
            "Proof is a CHECK or NOT NULL constraint that ALTER TABLE added and validated in an earlier statement of this or an earlier migration. Constraints declared inside CREATE TABLE or ADD COLUMN, and renamed tables, columns or constraints, are not followed.",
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
                        "ALTER TABLE account ALTER COLUMN email SET NOT NULL;\n"
                        "ALTER TABLE account DROP CONSTRAINT IF EXISTS email_present;\n"
                    ),
                },
                focus_path="supabase/migrations/004_require.sql",
                expected_count=0,
                public=True,
            ),
            "check-dropped-in-the-same-statement": RuleExample(
                title="Dropping the CHECK in the same statement removes the proof before it is used",
                outcome=ExampleOutcome.MATCH,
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
                expected_count=1,
                public=False,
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
        alterations = tuple(_alterations(path, source))
        created = _created_tables(source, alterations)
        requirements = [
            (index, action, column)
            for index, altered in enumerate(alterations)
            if altered.table not in created
            for action in altered.actions
            if (column := _required_column(action)) is not None
        ]
        if not requirements:
            return []
        earlier = tuple(_earlier_alterations(path))
        writes = _writes(source)
        findings: list[Diagnostic] = []
        for index, action, column in requirements:
            altered = alterations[index]
            offset = altered.start + action[0].start
            before = _on_table(alterations[:index], altered.table)
            added = _addition((*before, altered), column)
            if (added is not None and _has_no_values(added, offset, writes)) or _is_proven(
                (*_on_table(earlier, altered.table), *before), altered, column
            ):
                continue
            location = source_location(source, offset)
            findings.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=_message(
                        altered.table, column, is_filled=added is not None and _is_filled(added.actions[0])
                    ),
                    severity=DefaultLevel.WARNING,
                )
            )
        return findings


def _message(table: str, column: str, *, is_filled: bool) -> str:
    name = column if _PLAIN_NAME.fullmatch(column) else '"' + column.replace('"', '""') + '"'
    scan = f"Requiring `{name}` here scans all of `{table.removeprefix('public.')}` while it blocks every read and write of it."
    if is_filled:
        return f"{scan} Write NOT NULL in ADD COLUMN instead, which skips this scan."
    return (
        f"{scan} Add `CHECK ({name} IS NOT NULL) NOT VALID`, or `NOT NULL {name} NOT VALID` on PostgreSQL 18, and "
        "run `VALIDATE CONSTRAINT` in a later migration first. Drop the CHECK in a separate statement afterwards."
    )


def _alterations(path: Path, source: str) -> Iterator[_Alteration]:
    for offset, tokens in up_statements(source, _ALTER, mask_dollar_literals=False):
        altered = table_actions(tokens) or table_actions(embedded_alter_tokens(tokens))
        if altered is not None and not is_rollback(path, source, offset):
            yield _Alteration(relation_key(altered[0]), altered[1], offset - tokens[0].start)


def _on_table(alterations: Iterable[_Alteration], table: str) -> tuple[_Alteration, ...]:
    return tuple(item for item in alterations if item.table == table)


def _addition(alterations: Sequence[_Alteration], column: str) -> _Alteration | None:
    return next(
        (
            item._replace(actions=(action,))
            for item in reversed(alterations)
            for action in item.actions
            if _added_column(action) == column
        ),
        None,
    )


def _created_tables(source: str, alterations: Iterable[_Alteration]) -> frozenset[str]:
    created: set[str] = set()
    for _, tokens in up_statements(source, _CREATE, mask_dollar_literals=False):
        table = next((index for index in range(1, len(tokens)) if consume(tokens, index, "TABLE")), len(tokens))
        name = table + 4 if sequence(tokens, table + 1, ("IF", "NOT", "EXISTS")) else table + 1
        if (parsed := identifier(tokens, name)) is not None:
            created.add(relation_key(parsed[0]))
    for table, (action, *_), _ in alterations:
        if table in created and sequence(action, 0, ("RENAME", "TO")) and (name := identifier(action, 2)) is not None:
            created.add(f"{table.rpartition('.')[0]}.{relation_name(name[0])}")
    return frozenset(created)


def _earlier_alterations(path: Path) -> Iterator[_Alteration]:
    for version in sibling_migrations(path).earlier_versions:
        try:
            source = version.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _PROOF_STEP.search(source) is not None:
            yield from _alterations(version.path, mask_copy_input(source))


def _writes(source: str) -> tuple[_Write, ...]:
    return tuple(
        _Write(relation_key(sql_relation_key(match["table"])), match.start())
        for match in _WRITTEN_TABLE.finditer(mask_sql_literals_and_comments(source))
    )


def _has_no_values(added: _Alteration, before: int, writes: Iterable[_Write]) -> bool:
    (action,) = added.actions
    if any(consume(action, at, "IDENTITY") for at in range(len(action))):
        return True
    return not _is_filled(action) and not any(
        table == added.table and added.start <= offset < before for table, offset in writes
    )


def _is_filled(action: Sequence[Token]) -> bool:
    return any(
        consume(action, at, "GENERATED")
        or (
            consume(action, at, "DEFAULT")
            and not consume(action, at - 1, "SET")
            and not consume(action, at + 1, "NULL")
        )
        for at in range(1, len(action))
    )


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


def _is_proven(before: Iterable[_Alteration], altered: _Alteration, column: str) -> bool:
    validated: dict[str, bool] = {}
    for item in before:
        _drop_constraints(validated, item)
        for action in item.actions:
            if (added := _added_constraint(action)) is not None and _requires(added.body, column):
                validated[added.name] = not _is_deferred(added.body)
            elif (name := _constraint_name(validated, item, action, "VALIDATE")) is not None:
                validated[name] = True
    _drop_constraints(validated, altered)
    return any(validated.values())


def _drop_constraints(validated: dict[str, bool], altered: _Alteration) -> None:
    for action in altered.actions:
        if (name := _constraint_name(validated, altered, action, "DROP")) is not None:
            validated.pop(name)


def _constraint_name(known: Mapping[str, bool], altered: _Alteration, action: Sequence[Token], verb: str) -> str | None:
    if not sequence(action, 0, (verb, "CONSTRAINT")):
        return None
    parsed = identifier(action, 4 if sequence(action, 2, ("IF", "EXISTS")) else 2)
    if parsed is None:
        return None
    name = parsed[0][0]
    if name not in known and name.startswith(f"{altered.table.rpartition('.')[2]}_"):
        name = _UNNAMED
    return name if name in known else None


def _requires(body: Sequence[Token], column: str) -> bool:
    if _not_null_column(body) == column:
        return True
    if not consume(body, 0, "CHECK") or (closing := matching_paren(body, 1)) is None:
        return False
    return _implies_presence(body[2:closing], column)


def _added_constraint(action: Sequence[Token]) -> _Constraint | None:
    if not consume(action, 0, "ADD"):
        return None
    if not consume(action, 1, "CONSTRAINT"):
        return _Constraint(_UNNAMED, action[1:])
    parsed = identifier(action, 2)
    return None if parsed is None else _Constraint(parsed[0][0], action[parsed[1] :])


def _not_null_column(body: Sequence[Token]) -> str | None:
    if not sequence(body, 0, ("NOT", "NULL")) or (parsed := identifier(body, 2)) is None:
        return None
    return parsed[0][0]


def _is_deferred(body: Sequence[Token]) -> bool:
    top = top_level_tokens(body)
    return any(sequence(top, at, ("NOT", word)) for at in range(len(top)) for word in ("VALID", "ENFORCED"))


def _implies_presence(condition: Sequence[Token], column: str) -> bool:
    condition = _unwrapped(condition)
    if any(consume(condition, at, "CASE") for at in range(len(condition))):
        return False
    if len(branches := _split(condition, "OR")) > 1:
        return all(_implies_presence(branch, column) for branch in branches)
    if len(terms := _split(condition, "AND")) > 1:
        return any(_implies_presence(term, column) for term in terms)
    if consume(condition, 0, "NOT"):
        return _tests(_unwrapped(condition[1:]), column, ("IS", "NULL"))
    return _tests(condition, column, ("IS", "NOT", "NULL")) or _tests(condition, column, ("NOTNULL",))


def _tests(condition: Sequence[Token], column: str, test: tuple[str, ...]) -> bool:
    operand = _unwrapped(condition[: -len(test)])
    parsed = identifier(operand, 0)
    return (
        sequence(condition, len(condition) - len(test), test)
        and parsed is not None
        and parsed[1] == len(operand)
        and relation_name(parsed[0]) == column
    )


def _unwrapped(tokens: Sequence[Token]) -> Sequence[Token]:
    while tokens and tokens[0].text == "(" and matching_paren(tokens, 0) == len(tokens) - 1:
        tokens = tokens[1:-1]
    return tokens


def _split(tokens: Sequence[Token], operator: str) -> list[Sequence[Token]]:
    parts: list[Sequence[Token]] = []
    depth = start = 0
    for index, token in enumerate(tokens):
        depth += {"(": 1, ")": -1}.get(token.text, 0)
        if depth == 0 and consume(tokens, index, operator):
            parts.append(tokens[start:index])
            start = index + 1
    return [*parts, tokens[start:]]
