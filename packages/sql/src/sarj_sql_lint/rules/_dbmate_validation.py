from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby
import re
from typing import TYPE_CHECKING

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
)


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_sql_lint.rules._constraint_analysis import TableKey


_VALIDATION = re.compile(r"\bVALIDATE\s+CONSTRAINT\b", re.IGNORECASE)
_BEGIN_ATOMIC = re.compile(r"\bBEGIN\s+ATOMIC\b", re.IGNORECASE)
_NOT_VALID = ("NOT", "VALID")


@dataclass(frozen=True, slots=True)
class _Alter:
    table: TableKey
    actions: tuple[tuple[Token, ...], ...]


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
        if (offset := _locked_validation_in_batch(source[start:end])) is not None:
            location = source_location(source, start + offset)
            return [
                Diagnostic(
                    path,
                    location.line,
                    location.column,
                    code,
                    "This CHECK validation scans the existing table while its ADD CONSTRAINT still holds an "
                    "ACCESS EXCLUSIVE lock. Commit the NOT VALID addition before running VALIDATE CONSTRAINT.",
                    severity=DefaultLevel.WARNING,
                )
            ]
    return []


def _locked_validation_in_batch(section: str) -> int | None:
    fresh_tables: set[TableKey] = set()
    preceding: list[_Alter] = []
    for tokens in _batch_statements(section):
        altered = _alter_statement(tokens)
        if (
            altered is not None
            and altered.table not in fresh_tables
            and (offset := _matching_validation(preceding, altered, section)) is not None
        ):
            return offset
        if (created := fresh_create_table(tokens)) is not None:
            fresh_tables.add(created)
        elif (dropped := drop_table(tokens)) is not None:
            fresh_tables.discard(dropped)
        elif consume(tokens, 0, "ABORT") or (
            consume(tokens, 0, "ROLLBACK") and not any(consume(tokens, index, "TO") for index in (1, 2))
        ):
            fresh_tables.clear()
        if altered is None:
            preceding.clear()
        else:
            preceding.append(altered)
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
            yield [
                Token(section[token.start : token.end + 1], token.start, token.token_type is TokenType.IDENTIFIER)
                for token in statement
            ]


def _matching_validation(preceding: Sequence[_Alter], altered: _Alter, section: str) -> int | None:
    if len(altered.actions) != 1:
        return None
    validate = altered.actions[0]
    name = _validation_name(validate)
    return (
        validate[0].start
        if name is not None
        and any(
            _is_deferred_check(action, name, section)
            for previous in preceding
            if previous.table == altered.table
            for action in previous.actions
        )
        else None
    )


def _validation_name(action: Sequence[Token]) -> str | None:
    if not sequence(action, 0, ("VALIDATE", "CONSTRAINT")):
        return None
    match identifier(action, 2):
        case ((name,), end) if end == len(action):
            return name
        case _:
            return None


def _is_deferred_check(action: Sequence[Token], name: str, section: str) -> bool:
    if not sequence(action, 0, ("ADD", "CONSTRAINT")) or (parsed := identifier(action, 2)) is None:
        return False
    constraint, end = parsed
    opening = end + 1
    if constraint != (name,) or not consume(action, end, "CHECK") or not consume(action, opening, "("):
        return False
    close = matching_paren(action, opening)
    if close is None or close == opening + 1:
        return False
    suffix = action[close + 1 :]
    if sequence(suffix, 0, ("NO", "INHERIT")):
        suffix = suffix[2:]
    if len(suffix) != len(_NOT_VALID) or not sequence(suffix, 0, _NOT_VALID):
        return False
    check = section[action[opening].start : action[close].start + 1]
    try:
        parse_postgres(f"SELECT {check}")
    except SqlglotError, RecursionError:
        return False
    return True
