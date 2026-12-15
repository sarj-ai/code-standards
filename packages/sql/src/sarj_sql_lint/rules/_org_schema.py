from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
import re
from typing import TYPE_CHECKING, NamedTuple

from sarj_sql_lint.rule_base import (
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_postgres_migration,
    mask_sql,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    source_location,
    sql_comments,
)
from sarj_sql_lint.rules._constraint_analysis import (
    TableKey,
    Token,
    consume,
    identifier,
    matching_paren,
    sequence,
    split_actions,
    table_actions,
    tokenize,
    top_level_tokens,
)
from sarj_sql_lint.rules._index_analysis import parse_indexes


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


ORG_COLUMN = "organization_id"

_NON_NEWLINE = re.compile(r"[^\r\n]")
_DOWN_SECTION = re.compile(r"^\s*(?:migrate:down\b|\+goose\s+down\b)", re.IGNORECASE)
_MIGRATION_ROOT_NAMES = frozenset({"migrations", "migration", "migrate", "drizzle", "changesets"})
_NON_PRODUCTION = frozenset({"test", "tests", "testing", "__tests__", "fixtures", "vendor", "node_modules"})
_MAX_TREE_FILES = 2_000
_MAX_FILE_BYTES = 1_000_000
_COMPOSITE_KEY_SIZE = 2
_QUALIFIED_PARTS = 2
_DIGIT_WIDTH = 20
_DIGITS = re.compile(r"(\d+)")
_LEADING_COLUMN = re.compile(r'\s*("(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)')
_BODY_KEY = re.compile(
    r"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?P<table>[\w.\"]+)\s+ADD\s+(?:CONSTRAINT\s+[\w\"]+\s+)?"
    r"UNIQUE\s*\(\s*(?P<first>\w+)\s*,\s*(?P<second>\w+)\s*\)",
    re.IGNORECASE,
)
_NOT_COLUMNS = frozenset({"CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK", "EXCLUDE", "LIKE"})


class ForeignKey(NamedTuple):
    columns: tuple[str, ...]
    target: TableKey
    referenced_columns: tuple[str, ...]
    start: int
    set_null: bool = False


class Statement(NamedTuple):
    tokens: tuple[Token, ...]
    start: int


@dataclass(frozen=True, slots=True)
class TableFacts:
    table: TableKey
    created: bool
    columns: tuple[str, ...]
    not_null: frozenset[str]
    foreign_keys: tuple[ForeignKey, ...]
    start: int
    unique_keys: tuple[tuple[str, ...], ...] = ()
    copies_columns: bool = False
    primary_key: tuple[str, ...] = ()
    temporary: bool = False


@dataclass(frozen=True, slots=True)
class OrgTables:
    declared: frozenset[str]
    required: frozenset[str]
    keyed: frozenset[str]

    def union(self, other: OrgTables) -> OrgTables:
        return OrgTables(self.declared | other.declared, self.required | other.required, self.keyed | other.keyed)


def is_authored_migration(path: Path, source: str) -> bool:
    return (
        _NON_PRODUCTION.isdisjoint(part.casefold() for part in path.parts)
        and not is_dump_file(source, path)
        and not is_generated_migration(path, source)
        and is_postgres_migration(path, source)
    )


def up_statements(source: str) -> Iterator[Statement]:
    masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
    for start, end in dollar_quoted_spans(source):
        masked = masked[:start] + _NON_NEWLINE.sub(" ", masked[start:end]) + masked[end:]
    down_line = next(
        (comment.line for comment in sql_comments(source) if not comment.block and _DOWN_SECTION.match(comment.body)),
        None,
    )
    start = 0
    for end in (*[match.start() for match in re.finditer(r";", mask_sql(masked))], len(masked)):
        tokens = tokenize(masked[start:end])
        if tokens:
            offset = start + tokens[0].start
            if down_line is not None and source_location(source, offset).line >= down_line:
                return
            yield Statement(tuple(tokens), start)
        start = end + 1


def table_facts(source: str) -> Iterator[TableFacts]:
    for statement in up_statements(source):
        if (facts := _create_facts(statement)) is not None or (facts := _alter_facts(statement)) is not None:
            yield facts


def column_names(tokens: Sequence[Token]) -> tuple[str, ...] | None:
    if not tokens or tokens[0].text != "(":
        return None
    closing = matching_paren(tokens, 0)
    if closing is None or closing != len(tokens) - 1:
        return None
    names: list[str] = []
    cursor = 1
    while cursor < closing:
        parsed = identifier(tokens, cursor)
        if parsed is None or len(parsed[0]) != 1:
            return None
        names.append(parsed[0][0])
        cursor = parsed[1]
        if cursor < closing:
            if tokens[cursor].text != "," or cursor + 1 == closing:
                return None
            cursor += 1
    return tuple(names) if names and cursor == closing else None


def _create_facts(statement: Statement) -> TableFacts | None:
    tokens = statement.tokens
    if not consume(tokens, 0, "CREATE"):
        return None
    cursor = 1
    if any(consume(tokens, cursor, word) for word in ("GLOBAL", "LOCAL")):
        cursor += 1
    temporary = any(consume(tokens, cursor, word) for word in ("TEMP", "TEMPORARY"))
    if temporary or consume(tokens, cursor, "UNLOGGED"):
        cursor += 1
    if not consume(tokens, cursor, "TABLE"):
        return None
    cursor += 1
    if sequence(tokens, cursor, ("IF", "NOT", "EXISTS")):
        cursor += 3
    parsed = identifier(tokens, cursor)
    if parsed is None or parsed[1] >= len(tokens) or tokens[parsed[1]].text != "(":
        return None
    table, opening = parsed
    closing = matching_paren(tokens, opening)
    if closing is None or any(
        token.text.upper() in {"INHERITS", "PARTITION"} for token in top_level_tokens(tokens[closing + 1 :])
    ):
        return None
    if (items := split_actions(tokens[opening + 1 : closing])) is None:
        return None
    return replace(_facts_from_items(table, items, statement, created=True), temporary=temporary)


def _alter_facts(statement: Statement) -> TableFacts | None:
    if (altered := table_actions(statement.tokens)) is None:
        return None
    table, actions = altered
    items = [action[1:] for action in actions if consume(action, 0, "ADD") and len(action) > 1]
    facts = _facts_from_items(table, items, statement, created=False)
    required = {name for action in actions if (name := _set_not_null_column(action)) is not None}
    return replace(facts, not_null=facts.not_null | required)


def _set_not_null_column(action: Sequence[Token]) -> str | None:
    if not consume(action, 0, "ALTER"):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    parsed = identifier(action, cursor)
    if parsed is None or len(parsed[0]) != 1 or not sequence(action, parsed[1], ("SET", "NOT", "NULL")):
        return None
    return parsed[0][0]


def _facts_from_items(
    table: TableKey, items: Sequence[list[Token]], statement: Statement, *, created: bool
) -> TableFacts:
    columns: list[str] = []
    not_null: set[str] = set()
    foreign_keys: list[ForeignKey] = []
    unique_keys: list[tuple[str, ...]] = []
    for item in items:
        unique_keys.extend(_unique_keys(item))
        if (column := _column_definition(item)) is not None:
            columns.append(column)
            if _requires_value(item):
                not_null.add(column)
            foreign_keys.extend(_inline_foreign_keys(item, column, statement.start))
        else:
            foreign_keys.extend(_table_foreign_keys(item, statement.start))
    return TableFacts(
        table,
        created,
        tuple(columns),
        frozenset(not_null),
        tuple(foreign_keys),
        statement.start + statement.tokens[0].start,
        tuple(unique_keys),
        copies_columns=any(consume(item, 0, "LIKE") for item in items),
        primary_key=next((key for item in items for key in _primary_keys(item)), ()),
    )


def _column_definition(item: list[Token]) -> str | None:
    start = 0
    if consume(item, 0, "COLUMN"):
        start = 1
    if sequence(item, start, ("IF", "NOT", "EXISTS")):
        start += 3
    if start >= len(item) or any(consume(item, start, word) for word in _NOT_COLUMNS):
        return None
    parsed = identifier(item, start)
    if parsed is None or len(parsed[0]) != 1 or parsed[1] >= len(item):
        return None
    return parsed[0][0]


def _primary_keys(item: list[Token]) -> Iterator[tuple[str, ...]]:
    column = _column_definition(item)
    if column is not None:
        top = top_level_tokens(item)
        if any(sequence(top, index, ("PRIMARY", "KEY")) for index in range(len(top))):
            yield (column,)
        return
    cursor = 0
    if consume(item, cursor, "CONSTRAINT") and (name := identifier(item, 1)) is not None:
        cursor = name[1]
    if sequence(item, cursor, ("PRIMARY", "KEY")):
        end = matching_paren(item, cursor + 2) if cursor + 2 < len(item) else None
        columns = column_names(item[cursor + 2 : end + 1]) if end is not None else None
        if columns is not None:
            yield columns


def _unique_keys(item: list[Token]) -> Iterator[tuple[str, ...]]:
    column = _column_definition(item)
    if column is not None:
        top = top_level_tokens(item)
        if any(consume(top, index, "UNIQUE") or sequence(top, index, ("PRIMARY", "KEY")) for index in range(len(top))):
            yield (column,)
        return
    cursor = 0
    if consume(item, cursor, "CONSTRAINT") and (name := identifier(item, 1)) is not None:
        cursor = name[1]
    if sequence(item, cursor, ("PRIMARY", "KEY")):
        cursor += 2
    elif consume(item, cursor, "UNIQUE"):
        cursor += 1
        if sequence(item, cursor, ("NULLS", "NOT", "DISTINCT")):
            cursor += 3
        elif sequence(item, cursor, ("NULLS", "DISTINCT")):
            cursor += 2
    else:
        return
    end = matching_paren(item, cursor) if cursor < len(item) and item[cursor].text == "(" else None
    columns = column_names(item[cursor : end + 1]) if end is not None else None
    if columns is not None:
        yield columns


def _requires_value(item: Sequence[Token]) -> bool:
    top = top_level_tokens(item)
    return any(
        sequence(top, index, ("NOT", "NULL")) or sequence(top, index, ("PRIMARY", "KEY")) for index in range(len(top))
    )


def _foreign_key(tokens: Sequence[Token], index: int, columns: tuple[str, ...], start: int) -> ForeignKey | None:
    if (parsed := identifier(tokens, index + 1)) is None:
        return None
    target, opening = parsed
    referenced_columns: tuple[str, ...] = ()
    if opening < len(tokens) and tokens[opening].text == "(":
        closing = matching_paren(tokens, opening)
        if (
            closing is None
            or (names := column_names(tokens[opening : closing + 1])) is None
            or len(names) != len(columns)
        ):
            return None
        referenced_columns = names
    return ForeignKey(columns, target, referenced_columns, start, _sets_null_on_delete(tokens, index))


def _sets_null_on_delete(tokens: Sequence[Token], start: int) -> bool:
    tail = top_level_tokens(tokens[start:])
    return any(sequence(tail, index, ("ON", "DELETE", "SET", "NULL")) for index in range(len(tail)))


def _inline_foreign_keys(item: Sequence[Token], column: str, base: int) -> Iterator[ForeignKey]:
    depth = 0
    for index, token in enumerate(item):
        if token.text == "(":
            depth += 1
        elif token.text == ")":
            depth -= 1
        elif (
            depth == 0
            and consume(item, index, "REFERENCES")
            and (key := _foreign_key(item, index, (column,), base + token.start)) is not None
        ):
            yield key


def _table_foreign_keys(item: Sequence[Token], base: int) -> Iterator[ForeignKey]:
    cursor = 0
    if consume(item, cursor, "CONSTRAINT"):
        if (name := identifier(item, 1)) is None:
            return
        cursor = name[1]
    if not sequence(item, cursor, ("FOREIGN", "KEY")):
        return
    closing = matching_paren(item, cursor + 2) if cursor + 2 < len(item) else None
    if closing is None:
        return
    columns = column_names(item[cursor + 2 : closing + 1])
    if columns is None or not consume(item, closing + 1, "REFERENCES"):
        return
    if (key := _foreign_key(item, closing + 1, columns, base + item[cursor].start)) is not None:
        yield key


def relation_name(table: TableKey) -> str:
    return table[len(table) - 1]


def relation_key(table: TableKey) -> str:
    parts = table[-2:]
    return ".".join(parts) if len(parts) == _QUALIFIED_PARTS else f"public.{parts[0]}"


def org_scoped_tables(source: str) -> OrgTables:
    declared: set[str] = set()
    required: set[str] = set()
    keyed: set[str] = set()
    for facts in table_facts(source):
        name = relation_key(facts.table)
        if ORG_COLUMN in facts.columns:
            declared.add(name)
        if ORG_COLUMN in facts.not_null:
            required.add(name)
        if any(_is_org_id_key(key) for key in facts.unique_keys):
            keyed.add(name)
    if "unique" in source.casefold():
        keyed.update(
            relation_of(index.table)
            for index in parse_indexes(source)
            if index.unique and not index.predicate and _is_org_id_key(tuple(leading_column(key) for key in index.keys))
        )
    keyed.update(_body_keyed_tables(source))
    return OrgTables(frozenset(declared), frozenset(required), frozenset(keyed))


def _body_keyed_tables(source: str) -> Iterator[str]:
    code = mask_sql_literals_and_comments(source)
    for start, end in dollar_quoted_spans(source):
        for match in _BODY_KEY.finditer(code[start:end]):
            if _is_org_id_key((match.group("first").casefold(), match.group("second").casefold())):
                yield relation_of(match.group("table"))


def _is_org_id_key(columns: tuple[str, ...]) -> bool:
    return len(columns) == _COMPOSITE_KEY_SIZE and set(columns) == {ORG_COLUMN, "id"}


def relation_of(table: str) -> str:
    return relation_key(tuple(normalize_sql_identifier(part) for part in table.split(".")))


def leading_column(key: str) -> str:
    match = _LEADING_COLUMN.match(key)
    return normalize_sql_identifier(match.group(1)) if match is not None else key.strip().casefold()


@dataclass(frozen=True, slots=True)
class _FileVersion:
    path: Path
    ctime_ns: int
    mtime_ns: int


@lru_cache(maxsize=4_096)
def _file_org_tables(version: _FileVersion) -> OrgTables:
    try:
        return org_scoped_tables(version.path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return OrgTables(frozenset(), frozenset(), frozenset())


def natural_order(relative: str) -> tuple[str, ...]:
    return tuple(
        chunk.zfill(_DIGIT_WIDTH) if chunk.isdigit() else chunk.casefold() for chunk in _DIGITS.split(relative) if chunk
    )


def migration_root(path: Path) -> Path | None:
    return next((parent for parent in path.parents if parent.name.lower() in _MIGRATION_ROOT_NAMES), None)


def known_org_tables(path: Path, source: str) -> OrgTables:
    tables = org_scoped_tables(source)
    if (root := migration_root(path)) is None:
        return tables
    try:
        current = path.resolve()
        candidates = sorted(root.rglob("*.sql"))[:_MAX_TREE_FILES]
        position = natural_order(path.relative_to(root).as_posix())
    except OSError:
        return tables
    for candidate in candidates:
        try:
            stat = candidate.stat()
            if (
                candidate.resolve() == current
                or candidate.name.casefold().endswith(".down.sql")
                or natural_order(candidate.relative_to(root).as_posix()) > position
                or stat.st_size > _MAX_FILE_BYTES
            ):
                continue
        except OSError, ValueError:
            continue
        tables = tables.union(_file_org_tables(_FileVersion(candidate, stat.st_ctime_ns, stat.st_mtime_ns)))
    return tables
