from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import groupby
import re
from typing import TYPE_CHECKING, Final

from sqlglot.errors import SqlglotError
from sqlglot.tokenizer_core import TokenType

from sarj_sql_lint._postgres import PostgresForLint, parse_postgres
from sarj_sql_lint.rule_base import (
    NON_POSTGRES_SQL_PARTS,
    DefaultLevel,
    Diagnostic,
    dbmate_directives,
    is_postgres,
    source_location,
)
from sarj_sql_lint.rules._constraint_analysis import (
    Token,
    consume,
    drop_table,
    fresh_create_table,
    identifier,
    matching_paren,
    sequence,
    table_actions,
    valid_identifier_list,
)


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_sql_lint.rules._constraint_analysis import TableKey


_VALIDATION = re.compile(r"\bVALIDATE\s+CONSTRAINT\b", re.IGNORECASE)
_BEGIN_ATOMIC = re.compile(r"\bBEGIN\s+ATOMIC\b", re.IGNORECASE)
_NOT_VALID = ("NOT", "VALID")


class _ConstraintKind(StrEnum):
    CHECK = "check"
    FOREIGN_KEY = "fk"
    NOT_NULL = "not_null"


_MESSAGES: Final[Mapping[_ConstraintKind, str]] = {
    _ConstraintKind.CHECK: (
        "This CHECK validation scans the existing table while its ADD CONSTRAINT still holds an "
        "ACCESS EXCLUSIVE lock. Commit the NOT VALID addition before running VALIDATE CONSTRAINT."
    ),
    _ConstraintKind.FOREIGN_KEY: (
        "This foreign-key validation scans the existing table while its ADD CONSTRAINT still holds a "
        "SHARE ROW EXCLUSIVE lock on both tables. Commit the NOT VALID addition before running VALIDATE CONSTRAINT."
    ),
    _ConstraintKind.NOT_NULL: (
        "This NOT NULL validation scans the existing table while its ADD CONSTRAINT still holds an "
        "ACCESS EXCLUSIVE lock. Commit the NOT VALID addition before running VALIDATE CONSTRAINT."
    ),
}


@dataclass(frozen=True, slots=True)
class _Alter:
    table: TableKey
    actions: tuple[tuple[Token, ...], ...]


@dataclass(frozen=True, slots=True)
class _PendingKey:
    table: TableKey
    name: str


@dataclass(frozen=True, slots=True)
class _ValidationMatch:
    offset: int
    kind: _ConstraintKind


@dataclass(frozen=True, slots=True)
class _DeferredConstraint:
    name: str
    kind: _ConstraintKind


def locked_validation(path: Path, source: str, masked_forward: str, code: str) -> list[Diagnostic]:
    if (
        _VALIDATION.search(masked_forward) is None
        or not NON_POSTGRES_SQL_PARTS.isdisjoint(part.casefold() for part in path.parts)
        or not is_postgres(source)
    ):
        return []
    directives = dbmate_directives(source)
    for index, directive in enumerate(directives):
        if directive.section != "up":
            continue
        start = directive.match.start()
        end = directives[index + 1].match.start() if index + 1 < len(directives) else len(source)
        if (
            _VALIDATION.search(masked_forward, start, end) is None
            or _BEGIN_ATOMIC.search(masked_forward, start, end) is not None
        ):
            continue
        if (match := _locked_validation_in_batch(source[start:end])) is not None:
            location = source_location(source, start + match.offset)
            return [
                Diagnostic(
                    path,
                    location.line,
                    location.column,
                    code,
                    _MESSAGES[match.kind],
                    severity=DefaultLevel.WARNING,
                )
            ]
    return []


def _locked_validation_in_batch(section: str) -> _ValidationMatch | None:
    fresh_tables: set[TableKey] = set()
    pending: dict[_PendingKey, _ConstraintKind] = {}
    for tokens in _batch_statements(section):
        if _ends_transaction(tokens):
            pending.clear()
            if _aborts_transaction(tokens):
                fresh_tables.clear()
            continue
        if (created := fresh_create_table(tokens)) is not None:
            fresh_tables.add(created)
            continue
        if (dropped := drop_table(tokens)) is not None:
            fresh_tables.discard(dropped)
            _discard_table(pending, dropped)
            continue
        if (altered := _alter_statement(tokens)) is None:
            continue
        if (renamed_to := _renamed_table(altered)) is not None:
            _rename_table(fresh_tables, pending, altered.table, renamed_to)
            continue
        if (match := _apply_alter(altered, section, fresh_tables, pending)) is not None:
            return match
    return None


def _ends_transaction(tokens: Sequence[Token]) -> bool:
    return consume(tokens, 0, "COMMIT") or consume(tokens, 0, "END") or _aborts_transaction(tokens)


def _aborts_transaction(tokens: Sequence[Token]) -> bool:
    return consume(tokens, 0, "ABORT") or (
        consume(tokens, 0, "ROLLBACK") and not any(consume(tokens, index, "TO") for index in (1, 2))
    )


def _discard_table(pending: dict[_PendingKey, _ConstraintKind], table: TableKey) -> None:
    for key in [key for key in pending if key.table == table]:
        pending.pop(key, None)


def _renamed_table(altered: _Alter) -> TableKey | None:
    if len(altered.actions) != 1:
        return None
    action = altered.actions[0]
    if sequence(action, 0, ("RENAME", "TO")):
        match identifier(action, 2):
            case ((name,), end) if end == len(action):
                return (*altered.table[:-1], name)
            case _:
                return None
    if sequence(action, 0, ("SET", "SCHEMA")):
        match identifier(action, 2):
            case ((schema,), end) if end == len(action):
                return (*altered.table[:-2], schema, altered.table[-1])
            case _:
                return None
    return None


def _rename_table(
    fresh_tables: set[TableKey],
    pending: dict[_PendingKey, _ConstraintKind],
    old: TableKey,
    new: TableKey,
) -> None:
    if old in fresh_tables:
        fresh_tables.discard(old)
        fresh_tables.add(new)
    moved = [(key.name, pending.pop(key)) for key in list(pending) if key.table == old]
    for name, kind in moved:
        pending[_PendingKey(new, name)] = kind


def _apply_alter(
    altered: _Alter,
    section: str,
    fresh_tables: Collection[TableKey],
    pending: dict[_PendingKey, _ConstraintKind],
) -> _ValidationMatch | None:
    for action in altered.actions:
        if (name := _validation_name(action)) is not None:
            if (
                altered.table not in fresh_tables
                and (kind := pending.get(_PendingKey(altered.table, name))) is not None
            ):
                return _ValidationMatch(action[0].start, kind)
        elif (dropped := _dropped_constraint_name(action)) is not None:
            pending.pop(_PendingKey(altered.table, dropped), None)
        elif altered.table not in fresh_tables and (added := _deferred_constraint(action, section)) is not None:
            pending[_PendingKey(altered.table, added.name)] = added.kind
    return None


def _alter_statement(tokens: Sequence[Token]) -> _Alter | None:
    if (parsed := table_actions(tokens)) is None:
        return None
    table, actions = parsed
    return _Alter(table, tuple(tuple(action) for action in actions))


def _batch_statements(section: str) -> Iterator[list[Token]]:
    try:
        lexed = PostgresForLint().tokenize(section)
    except SqlglotError:
        return
    for separator, statement in groupby(lexed, key=lambda token: token.token_type is TokenType.SEMICOLON):
        if not separator:
            tokens: list[Token] = []
            for token in statement:
                if token.token_type is TokenType.FOREIGN_KEY:
                    tokens.extend((Token("FOREIGN", token.start), Token("KEY", token.start)))
                else:
                    tokens.append(
                        Token(
                            section[token.start : token.end + 1], token.start, token.token_type is TokenType.IDENTIFIER
                        )
                    )
            yield tokens


def _validation_name(action: Sequence[Token]) -> str | None:
    if not sequence(action, 0, ("VALIDATE", "CONSTRAINT")):
        return None
    match identifier(action, 2):
        case ((name,), end) if end == len(action):
            return name
        case _:
            return None


def _dropped_constraint_name(action: Sequence[Token]) -> str | None:
    if not sequence(action, 0, ("DROP", "CONSTRAINT")):
        return None
    cursor = 2
    if sequence(action, cursor, ("IF", "EXISTS")):
        cursor += 2
    match identifier(action, cursor):
        case ((name,), end) if end == len(action) or (
            end + 1 == len(action) and (consume(action, end, "RESTRICT") or consume(action, end, "CASCADE"))
        ):
            return name
        case _:
            return None


def _deferred_constraint(action: Sequence[Token], section: str) -> _DeferredConstraint | None:
    if not sequence(action, 0, ("ADD", "CONSTRAINT")):
        return None
    match identifier(action, 2):
        case ((name,), end):
            pass
        case _:
            return None
    if consume(action, end, "CHECK"):
        return _DeferredConstraint(name, _ConstraintKind.CHECK) if _is_deferred_check(action, end, section) else None
    if sequence(action, end, ("FOREIGN", "KEY")):
        return _DeferredConstraint(name, _ConstraintKind.FOREIGN_KEY) if _is_deferred_foreign_key(action, end) else None
    if sequence(action, end, ("NOT", "NULL")):
        return _DeferredConstraint(name, _ConstraintKind.NOT_NULL) if _is_deferred_not_null(action, end) else None
    return None


def _is_deferred_check(action: Sequence[Token], cursor: int, section: str) -> bool:
    opening = cursor + 1
    if not consume(action, opening, "("):
        return False
    close = matching_paren(action, opening)
    if close is None or close == opening + 1 or not _check_tail_has_not_valid(action[close + 1 :]):
        return False
    check = section[action[opening].start : action[close].start + 1]
    try:
        parse_postgres(f"SELECT {check}")
    except SqlglotError, RecursionError:
        return False
    return True


def _is_deferred_not_null(action: Sequence[Token], cursor: int) -> bool:
    match identifier(action, cursor + 2):
        case ((_,), end):
            pass
        case _:
            return False
    return _check_tail_has_not_valid(action[end:])


def _check_tail_has_not_valid(suffix: Sequence[Token]) -> bool:
    cursor = 0
    not_valid = False
    while cursor < len(suffix):
        if sequence(suffix, cursor, _NOT_VALID):
            not_valid = True
            cursor += 2
        elif sequence(suffix, cursor, ("NO", "INHERIT")):
            cursor += 2
        elif sequence(suffix, cursor, ("NOT", "ENFORCED")):
            return False
        elif consume(suffix, cursor, "ENFORCED"):
            cursor += 1
        else:
            return False
    return not_valid


def _is_deferred_foreign_key(action: Sequence[Token], cursor: int) -> bool:
    cols_open = cursor + 2
    if cols_open >= len(action) or action[cols_open].text != "(":
        return False
    cols_close = matching_paren(action, cols_open)
    if (
        cols_close is None
        or not valid_identifier_list(action[cols_open + 1 : cols_close])
        or not consume(action, cols_close + 1, "REFERENCES")
        or (referenced := identifier(action, cols_close + 2)) is None
    ):
        return False
    _, tail = referenced
    if tail < len(action) and action[tail].text == "(":
        ref_close = matching_paren(action, tail)
        if ref_close is None or not valid_identifier_list(action[tail + 1 : ref_close]):
            return False
        tail = ref_close + 1
    return _fk_tail_has_not_valid(action, tail)


def _fk_tail_has_not_valid(action: Sequence[Token], cursor: int) -> bool:
    not_valid = False
    while cursor < len(action):
        if sequence(action, cursor, _NOT_VALID):
            not_valid = True
            cursor += 2
        elif sequence(action, cursor, ("NOT", "ENFORCED")):
            return False
        elif consume(action, cursor, "ENFORCED"):
            cursor += 1
        elif consume(action, cursor, "MATCH") and (
            consume(action, cursor + 1, "FULL")
            or consume(action, cursor + 1, "PARTIAL")
            or consume(action, cursor + 1, "SIMPLE")
        ):
            cursor += 2
        elif consume(action, cursor, "ON") and (
            consume(action, cursor + 1, "DELETE") or consume(action, cursor + 1, "UPDATE")
        ):
            if (next_cursor := _consume_referential_action(action, cursor + 2)) is None:
                return False
            cursor = next_cursor
        elif sequence(action, cursor, ("NOT", "DEFERRABLE")):
            cursor += 2
        elif consume(action, cursor, "DEFERRABLE"):
            cursor += 1
        elif consume(action, cursor, "INITIALLY") and (
            consume(action, cursor + 1, "DEFERRED") or consume(action, cursor + 1, "IMMEDIATE")
        ):
            cursor += 2
        else:
            return False
    return not_valid


def _consume_referential_action(action: Sequence[Token], cursor: int) -> int | None:
    if sequence(action, cursor, ("NO", "ACTION")):
        return cursor + 2
    if consume(action, cursor, "RESTRICT") or consume(action, cursor, "CASCADE"):
        return cursor + 1
    if sequence(action, cursor, ("SET", "NULL")) or sequence(action, cursor, ("SET", "DEFAULT")):
        cursor += 2
        if cursor < len(action) and action[cursor].text == "(":
            close = matching_paren(action, cursor)
            if close is None or not valid_identifier_list(action[cursor + 1 : close]):
                return None
            return close + 1
        return cursor
    return None
