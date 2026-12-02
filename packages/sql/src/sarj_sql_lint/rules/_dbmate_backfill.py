from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sqlglot import exp
from sqlglot.errors import SqlglotError

from sarj_sql_lint._postgres import parse_postgres
from sarj_sql_lint.rule_base import (
    NON_POSTGRES_SQL_PARTS,
    SQL_ASCII_LOWER,
    DefaultLevel,
    Diagnostic,
    dbmate_directives,
    is_postgres,
    source_location,
)


if TYPE_CHECKING:
    from pathlib import Path


_ALTER = re.compile(r"\bALTER\s+TABLE\b", re.IGNORECASE)
_UPDATE = re.compile(r"\bUPDATE\b", re.IGNORECASE)


def locked_backfill(path: Path, source: str, masked_forward: str, code: str) -> list[Diagnostic]:
    if (
        _ALTER.search(masked_forward) is None
        or _UPDATE.search(masked_forward) is None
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
        if (offset := _locked_update_in_batch(source[start:end])) is not None:
            location = source_location(source, start + offset)
            return [
                Diagnostic(
                    path,
                    location.line,
                    location.column,
                    code,
                    "This backfill runs while ALTER TABLE holds an ACCESS EXCLUSIVE lock on the same table. "
                    "Commit the schema change in its own migration, then backfill in separate bounded transactions.",
                    severity=DefaultLevel.WARNING,
                )
            ]
    return []


def _locked_update_in_batch(section: str) -> int | None:
    try:
        statements = parse_postgres(section)
    except SqlglotError, RecursionError:
        return None

    fresh_tables: set[tuple[str, ...]] = set()
    previous = None
    for statement in statements:
        if statement is None:
            continue
        if (created := _created_table(statement)) is not None:
            fresh_tables.add(_table_key(created))
        if isinstance(previous, exp.Alter) and isinstance(statement, exp.Update):
            target = statement.args.get("this")
            if (
                isinstance(target, exp.Table)
                and target.parts
                and _table_key(target) not in fresh_tables
                and _updates_locked_table(previous, statement, target)
                and isinstance(offset := target.parts[0].meta.get("start"), int)
            ):
                return offset
        previous = statement
    return None


def _created_table(statement: exp.Expr) -> exp.Table | None:
    if not isinstance(statement, exp.Create) or statement.kind != "TABLE" or statement.args.get("exists"):
        return None
    target = statement.args.get("this")
    if isinstance(target, exp.Schema):
        target = target.args.get("this")
    return target if isinstance(target, exp.Table) else None


def _updates_locked_table(alter: exp.Alter, update: exp.Update, target: exp.Table) -> bool:
    locked = alter.args.get("this")
    if (
        alter.kind != "TABLE"
        or not isinstance(locked, exp.Table)
        or _table_key(locked) != _table_key(target)
        or update.args.get("from_") is not None
        or update.args.get("with_") is not None
    ):
        return False
    added = {
        _name(column)
        for action in alter.iter_expressions()
        if isinstance(action, exp.ColumnDef)
        and action.arg_key == "actions"
        and not action.constraints
        and isinstance(column := action.args.get("this"), exp.Identifier)
    }
    where = update.args.get("where")
    if where is None:
        return bool(added)
    predicate = where.args.get("this") if isinstance(where, exp.Where) else None
    guard = predicate.unnest() if isinstance(predicate, exp.Expr) else None
    return (
        isinstance(guard, exp.Is)
        and isinstance(guard.args.get("expression"), exp.Null)
        and isinstance(column := guard.args.get("this"), exp.Column)
        and isinstance(identifier := column.args.get("this"), exp.Identifier)
        and _name(identifier) in added
    )


def _table_key(table: exp.Table) -> tuple[str, ...]:
    return tuple(_name(part) for part in table.parts if isinstance(part, exp.Identifier))


def _name(identifier: exp.Identifier) -> str:
    return identifier.name if identifier.quoted else identifier.name.translate(SQL_ASCII_LOWER)
