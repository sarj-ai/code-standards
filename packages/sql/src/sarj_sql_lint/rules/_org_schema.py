from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
import re
from typing import TYPE_CHECKING, NamedTuple

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    MIGRATION_ROOT_NAMES,
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_postgres_migration,
    mask_sql,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    sql_comments,
)
from sarj_sql_lint.rules._constraint_analysis import (
    TableKey,
    Token,
    consume,
    embedded_alter_tokens,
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
_SEMICOLON = re.compile(r";")
_DOWN_SECTION = re.compile(r"^\s*(?:migrate:down\b|\+(?:goose|migrate)\s+down\b)", re.IGNORECASE)
_DOWN_DIRECTORIES = frozenset({"down", "rollback", "rollbacks"})
_NON_PRODUCTION = frozenset({"test", "tests", "testing", "__tests__", "fixtures", "vendor", "node_modules"})
_MAX_TREE_FILES = 2_000
_MAX_FILE_BYTES = 1_000_000
_COMPOSITE_KEY_SIZE = 2
_QUALIFIED_PARTS = 2
_DIGIT_WIDTH = 20
_DIGITS = re.compile(r"(\d+)")
_LEADING_COLUMN = re.compile(r'\s*("(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)')
_DO_HEAD = re.compile(r"""\bDO(?:\s+LANGUAGE\s+(?:'[^']*'|"[^"]*"|\w+))?\s*$""", re.IGNORECASE)
_AMBIGUOUS_BLOCK = re.compile(r"\b(?:ROLLBACK|ABORT)\b", re.IGNORECASE)
_NOT_COLUMNS = frozenset({"CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK", "EXCLUDE", "LIKE"})


class CreateOrgTable(NamedTuple):
    table: str
    declared: bool
    required: bool
    keyed: bool
    start: int


class DropOrgTable(NamedTuple):
    table: str
    start: int


class AddOrgColumn(NamedTuple):
    table: str
    required: bool
    start: int


class SetOrgNotNull(NamedTuple):
    table: str
    required: bool
    start: int


class DropOrgColumn(NamedTuple):
    table: str
    start: int


class AddOrgKey(NamedTuple):
    table: str
    start: int


class RenameOrgTable(NamedTuple):
    table: str
    target: str
    start: int


type OrgEvent = (
    CreateOrgTable | DropOrgTable | AddOrgColumn | SetOrgNotNull | DropOrgColumn | AddOrgKey | RenameOrgTable
)


class ReferentialEvent(StrEnum):
    DELETE = "DELETE"
    UPDATE = "UPDATE"


class ReferentialAction(StrEnum):
    SET_NULL = "SET NULL"
    SET_DEFAULT = "SET DEFAULT"


class ReferentialSetAction(NamedTuple):
    event: ReferentialEvent
    action: ReferentialAction
    columns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ParsedSetAction:
    action: ReferentialSetAction | None
    next_cursor: int


class ForeignKey(NamedTuple):
    columns: tuple[str, ...]
    target: TableKey
    referenced_columns: tuple[str, ...]
    start: int
    set_null: bool = False
    set_actions: tuple[ReferentialSetAction, ...] = ()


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


def is_down_migration_path(path: Path) -> bool:
    name = path.name.casefold()
    if name == "down.sql" or name.endswith(".down.sql"):
        return True
    root = migration_root(path)
    return root is not None and not _DOWN_DIRECTORIES.isdisjoint(
        part.casefold() for part in path.relative_to(root).parts[:-1]
    )


def is_authored_migration(path: Path, source: str) -> bool:
    return (
        _NON_PRODUCTION.isdisjoint(part.casefold() for part in path.parts)
        and not is_down_migration_path(path)
        and not is_dump_file(source, path)
        and not is_generated_migration(path, source)
        and is_postgres_migration(path, source)
    )


def _forward_source(source: str) -> str:
    down_line = next(
        (
            comment.line
            for comment in sql_comments(source, mask_dollar_literals=True)
            if not comment.block and _DOWN_SECTION.match(comment.body)
        ),
        None,
    )
    if down_line is None:
        return source
    return "".join(source.splitlines(keepends=True)[: down_line - 1])


def up_statements(source: str) -> Iterator[Statement]:
    yield from _up_statements_from_forward(_forward_source(source))


def _up_statements_from_forward(forward: str) -> Iterator[Statement]:
    masked = mask_sql_literals_and_comments(forward, mask_dollar_literals=True)
    for start, end in dollar_quoted_spans(forward):
        masked = masked[:start] + _NON_NEWLINE.sub(" ", masked[start:end]) + masked[end:]
    start = 0
    for end in (*[match.start() for match in _SEMICOLON.finditer(mask_sql(masked))], len(masked)):
        tokens = tokenize(masked[start:end])
        if tokens:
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
    after_target = opening
    if opening < len(tokens) and tokens[opening].text == "(":
        closing = matching_paren(tokens, opening)
        if (
            closing is None
            or (names := column_names(tokens[opening : closing + 1])) is None
            or len(names) != len(columns)
        ):
            return None
        referenced_columns = names
        after_target = closing + 1
    set_actions = _referential_set_actions(tokens, after_target)
    set_null = any(
        item.event is ReferentialEvent.DELETE and item.action is ReferentialAction.SET_NULL for item in set_actions
    )
    return ForeignKey(columns, target, referenced_columns, start, set_null, set_actions)


_FK_BOUNDARY_KEYWORDS = frozenset({"REFERENCES", "CONSTRAINT", "CHECK", "UNIQUE"})


def _referential_set_actions(tokens: Sequence[Token], start: int) -> tuple[ReferentialSetAction, ...]:
    actions: list[ReferentialSetAction] = []
    depth = 0
    cursor = start
    while cursor < len(tokens):
        text = tokens[cursor].text
        if text == "(":
            depth += 1
            cursor += 1
            continue
        if text == ")":
            depth = max(0, depth - 1)
            cursor += 1
            continue
        if depth != 0:
            cursor += 1
            continue
        if (
            text.upper() in _FK_BOUNDARY_KEYWORDS
            or sequence(tokens, cursor, ("PRIMARY", "KEY"))
            or sequence(tokens, cursor, ("FOREIGN", "KEY"))
        ):
            break
        if (parsed := _parse_referential_set_action(tokens, cursor)) is not None:
            if parsed.action is not None:
                actions.append(parsed.action)
            cursor = parsed.next_cursor
            continue
        cursor += 1
    return tuple(actions)


def _parse_referential_set_action(tokens: Sequence[Token], cursor: int) -> _ParsedSetAction | None:
    if not consume(tokens, cursor, "ON") or cursor + 3 >= len(tokens):
        return None
    event_word = tokens[cursor + 1].text.upper()
    if event_word not in {"DELETE", "UPDATE"} or not consume(tokens, cursor + 2, "SET"):
        return None
    action_word = tokens[cursor + 3].text.upper()
    if action_word not in {"NULL", "DEFAULT"}:
        return None
    event = ReferentialEvent.DELETE if event_word == "DELETE" else ReferentialEvent.UPDATE
    action = ReferentialAction.SET_NULL if action_word == "NULL" else ReferentialAction.SET_DEFAULT
    after = cursor + 4
    if after < len(tokens) and tokens[after].text == "(":
        if (closing := matching_paren(tokens, after)) is None:
            return _ParsedSetAction(None, len(tokens))
        cols = column_names(tokens[after : closing + 1])
        return _ParsedSetAction(ReferentialSetAction(event, action, cols) if cols is not None else None, closing + 1)
    return _ParsedSetAction(ReferentialSetAction(event, action, ()), after)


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


def org_events(source: str) -> tuple[OrgEvent, ...]:
    forward = _forward_source(source)
    events: list[OrgEvent] = []
    for statement in _up_statements_from_forward(forward):
        events.extend(_statement_org_events(statement))
    if "unique" in forward.casefold():
        events.extend(
            AddOrgKey(relation_of(index.table), index.start)
            for index in parse_indexes(forward)
            if index.unique and not index.predicate and _is_org_id_key(tuple(leading_column(key) for key in index.keys))
        )
    events.extend(_do_block_events(forward))
    events.sort(key=lambda event: event.start)
    return tuple(events)


def _statement_org_events(statement: Statement) -> Iterator[OrgEvent]:
    if (created := _create_facts(statement)) is not None:
        if not created.temporary:
            yield CreateOrgTable(
                relation_key(created.table),
                ORG_COLUMN in created.columns,
                ORG_COLUMN in created.not_null,
                any(_is_org_id_key(key) for key in created.unique_keys),
                created.start,
            )
        return
    if dropped := _dropped_tables(statement.tokens):
        offset = statement.start + statement.tokens[0].start
        for table in dropped:
            yield DropOrgTable(relation_key(table), offset)
        return
    yield from _alter_org_events(statement.tokens, statement.start)


def _dropped_tables(tokens: Sequence[Token]) -> tuple[TableKey, ...]:
    if not sequence(tokens, 0, ("DROP", "TABLE")):
        return ()
    cursor = 4 if sequence(tokens, 2, ("IF", "EXISTS")) else 2
    tables: list[TableKey] = []
    while cursor < len(tokens):
        if (parsed := identifier(tokens, cursor)) is None:
            return ()
        tables.append(parsed[0])
        cursor = parsed[1]
        if cursor >= len(tokens):
            break
        if tokens[cursor].text == ",":
            cursor += 1
            continue
        if consume(tokens, cursor, "CASCADE") or consume(tokens, cursor, "RESTRICT"):
            break
        return ()
    return tuple(tables)


@dataclass(frozen=True, slots=True)
class _ColumnRename:
    old: str
    new: str


def _alter_org_events(tokens: Sequence[Token], base: int) -> Iterator[OrgEvent]:
    if not tokens or (altered := table_actions(tokens)) is None:
        return
    table, actions = altered
    name = relation_key(table)
    offset = base + tokens[0].start
    if len(actions) == 1:
        if (renamed := _renamed_table(table, actions[0])) is not None:
            yield RenameOrgTable(name, renamed, offset)
            return
        if (column_rename := _renamed_column(actions[0])) is not None:
            if column_rename.old == ORG_COLUMN and column_rename.new != ORG_COLUMN:
                yield DropOrgColumn(name, offset)
            elif column_rename.new == ORG_COLUMN and column_rename.old != ORG_COLUMN:
                yield AddOrgColumn(name, required=False, start=offset)
            return
    for action in actions:
        yield from _alter_action_org_events(name, action, offset)


def _alter_action_org_events(name: str, action: list[Token], offset: int) -> Iterator[OrgEvent]:
    if consume(action, 0, "ADD") and len(action) > 1:
        item = action[1:]
        if _column_definition(item) == ORG_COLUMN:
            yield AddOrgColumn(name, _requires_value(item), offset)
        if any(_is_org_id_key(key) for key in _unique_keys(item)):
            yield AddOrgKey(name, offset)
        return
    if (nullability := _org_nullability_change(action)) is not None:
        yield SetOrgNotNull(name, nullability, offset)
        return
    if _drops_org_column(action):
        yield DropOrgColumn(name, offset)


def _renamed_table(table: TableKey, action: Sequence[Token]) -> str | None:
    if sequence(action, 0, ("RENAME", "TO")):
        parsed = identifier(action, 2)
        if parsed is not None and len(parsed[0]) == 1 and parsed[1] == len(action):
            return relation_key((*table[:-1], *parsed[0]))
    if sequence(action, 0, ("SET", "SCHEMA")):
        parsed = identifier(action, 2)
        if parsed is not None and len(parsed[0]) == 1 and parsed[1] == len(action):
            return f"{parsed[0][0]}.{relation_name(table)}"
    return None


def _renamed_column(action: Sequence[Token]) -> _ColumnRename | None:
    if not consume(action, 0, "RENAME"):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if (old := identifier(action, cursor)) is None or len(old[0]) != 1 or not consume(action, old[1], "TO"):
        return None
    new = identifier(action, old[1] + 1)
    if new is not None and len(new[0]) == 1 and new[1] == len(action):
        return _ColumnRename(old[0][0], new[0][0])
    return None


def _org_nullability_change(action: Sequence[Token]) -> bool | None:
    if not consume(action, 0, "ALTER"):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if (parsed := identifier(action, cursor)) is None or parsed[0] != (ORG_COLUMN,):
        return None
    if sequence(action, parsed[1], ("SET", "NOT", "NULL")):
        return True
    if sequence(action, parsed[1], ("DROP", "NOT", "NULL")):
        return False
    return None


def _drops_org_column(action: Sequence[Token]) -> bool:
    if not consume(action, 0, "DROP") or consume(action, 1, "CONSTRAINT"):
        return False
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if sequence(action, cursor, ("IF", "EXISTS")):
        cursor += 2
    parsed = identifier(action, cursor)
    return parsed is not None and parsed[0] == (ORG_COLUMN,)


def _do_block_events(forward: str) -> Iterator[OrgEvent]:
    spans = dollar_quoted_spans(forward)
    if not spans:
        return
    uncommented = mask_sql_comments(forward)
    for start, end in spans:
        statement_start = uncommented.rfind(";", 0, start) + 1
        if _DO_HEAD.search(uncommented, statement_start, start) is None:
            continue
        raw = forward[start:end]
        tag_end = raw.find("$", 1) + 1
        inner = raw[tag_end : len(raw) - tag_end]
        masked = mask_sql_literals_and_comments(inner, mask_dollar_literals=True)
        for inner_start, inner_end in dollar_quoted_spans(inner):
            masked = masked[:inner_start] + _NON_NEWLINE.sub(" ", masked[inner_start:inner_end]) + masked[inner_end:]
        if _AMBIGUOUS_BLOCK.search(masked) is not None:
            continue
        yield from _chunked_do_events(masked, start + tag_end)


def _chunked_do_events(masked: str, body_offset: int) -> Iterator[OrgEvent]:
    chunk_start = 0
    for chunk_end in (*[match.start() for match in _SEMICOLON.finditer(mask_sql(masked))], len(masked)):
        if tokens := tokenize(masked[chunk_start:chunk_end]):
            yield from _do_statement_events(tokens, body_offset + chunk_start)
        chunk_start = chunk_end + 1


def _do_statement_events(tokens: list[Token], base: int) -> Iterator[OrgEvent]:
    if not tokens:
        return
    if table_actions(tokens) is not None:
        yield from _alter_org_events(tokens, base)
        return
    if embedded := embedded_alter_tokens(tokens):
        yield from _alter_org_events(embedded, base)
        return
    if dropped := _dropped_tables(tokens) or _dropped_tables(_embedded_drop_tokens(tokens)):
        offset = base + tokens[0].start
        for table in dropped:
            yield DropOrgTable(relation_key(table), offset)


def _embedded_drop_tokens(tokens: Sequence[Token]) -> Sequence[Token]:
    depth = 0
    for index, token in enumerate(tokens):
        if token.text == "(":
            depth += 1
        elif token.text == ")":
            depth -= 1
        elif (
            depth == 0
            and index >= 1
            and sequence(tokens, index, ("DROP", "TABLE"))
            and tokens[index - 1].text.upper() in {"BEGIN", "THEN", "ELSE", "LOOP"}
        ):
            return tokens[index:]
    return ()


@dataclass(slots=True)
class OrgTableState:
    declared: set[str]
    required: set[str]
    keyed: set[str]

    def apply(self, event: OrgEvent) -> None:
        match event:
            case CreateOrgTable():
                if event.declared:
                    self.declared.add(event.table)
                if event.required:
                    self.required.add(event.table)
                if event.keyed:
                    self.keyed.add(event.table)
            case DropOrgTable():
                self.declared.discard(event.table)
                self.required.discard(event.table)
                self.keyed.discard(event.table)
            case AddOrgColumn():
                self.declared.add(event.table)
                if event.required:
                    self.required.add(event.table)
            case SetOrgNotNull():
                if event.required:
                    self.declared.add(event.table)
                    self.required.add(event.table)
                else:
                    self.required.discard(event.table)
            case DropOrgColumn():
                self.declared.discard(event.table)
                self.required.discard(event.table)
                self.keyed.discard(event.table)
            case AddOrgKey():
                self.keyed.add(event.table)
            case RenameOrgTable():
                for bucket in (self.declared, self.required, self.keyed):
                    if event.table in bucket:
                        bucket.discard(event.table)
                        bucket.add(event.target)

    def apply_preserving_names(self, event: OrgEvent) -> None:
        match event:
            case DropOrgTable() | DropOrgColumn():
                return
            case RenameOrgTable():
                for bucket in (self.declared, self.required, self.keyed):
                    if event.table in bucket:
                        bucket.add(event.target)
            case CreateOrgTable() | AddOrgColumn() | SetOrgNotNull() | AddOrgKey():
                self.apply(event)

    def snapshot(self) -> OrgTables:
        return OrgTables(frozenset(self.declared), frozenset(self.required), frozenset(self.keyed))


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
def _file_org_events(version: _FileVersion) -> tuple[OrgEvent, ...]:
    try:
        source = version.path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    if (
        is_dump_file(source, version.path)
        or is_generated_migration(version.path, source)
        or not is_postgres_migration(version.path, source)
    ):
        return ()
    return org_events(mask_copy_input(source))


def natural_order(relative: str) -> tuple[str, ...]:
    return tuple(
        chunk.zfill(_DIGIT_WIDTH) if chunk.isdigit() else chunk.casefold() for chunk in _DIGITS.split(relative) if chunk
    )


def migration_root(path: Path) -> Path | None:
    return next((parent for parent in path.parents if parent.name.lower() in MIGRATION_ROOT_NAMES), None)


@dataclass(frozen=True, slots=True)
class _OrderedFile:
    order: tuple[str, ...]
    version: _FileVersion
    resolved: Path
    skipped: bool


@dataclass(frozen=True, slots=True)
class SiblingMigrations:
    earlier_versions: tuple[_FileVersion, ...]
    later_versions: tuple[_FileVersion, ...]

    def earlier_events(self) -> Iterator[tuple[OrgEvent, ...]]:
        for version in self.earlier_versions:
            yield _file_org_events(version)

    def later_events(self) -> Iterator[tuple[OrgEvent, ...]]:
        for version in self.later_versions:
            yield _file_org_events(version)


def sibling_migrations(path: Path) -> SiblingMigrations:
    if (root := migration_root(path)) is None:
        return SiblingMigrations((), ())
    try:
        current = path.resolve()
        position = natural_order(path.relative_to(root).as_posix())
        candidates = sorted(root.rglob("*.sql"))[:_MAX_TREE_FILES]
    except OSError:
        return SiblingMigrations((), ())
    earlier: list[_OrderedFile] = []
    later: list[_OrderedFile] = []
    for candidate in candidates:
        if (entry := _read_sibling_meta(candidate, root)) is None or entry.skipped or entry.resolved == current:
            continue
        if entry.order > position:
            later.append(entry)
        else:
            earlier.append(entry)
    earlier.sort(key=lambda item: item.order)
    later.sort(key=lambda item: item.order)
    return SiblingMigrations(
        tuple(item.version for item in earlier),
        tuple(item.version for item in later),
    )


def _read_sibling_meta(candidate: Path, root: Path) -> _OrderedFile | None:
    try:
        relative = candidate.relative_to(root)
        resolved = candidate.resolve()
        stat = candidate.stat()
    except OSError, ValueError:
        return None
    name = candidate.name.casefold()
    parent_parts = {part.casefold() for part in relative.parts[:-1]}
    skipped = (
        name == "down.sql"
        or name.endswith(".down.sql")
        or not _DOWN_DIRECTORIES.isdisjoint(parent_parts)
        or not _NON_PRODUCTION.isdisjoint(parent_parts)
        or stat.st_size > _MAX_FILE_BYTES
    )
    return _OrderedFile(
        natural_order(relative.as_posix()),
        _FileVersion(candidate, stat.st_ctime_ns, stat.st_mtime_ns),
        resolved,
        skipped,
    )


def state_from_events(file_events: Iterator[tuple[OrgEvent, ...]]) -> OrgTableState:
    state = OrgTableState(set(), set(), set())
    for events in file_events:
        for event in events:
            state.apply(event)
    return state


def known_org_tables(path: Path, source: str) -> OrgTables:
    state = state_from_events(sibling_migrations(path).earlier_events())
    for event in org_events(source):
        state.apply_preserving_names(event)
    return state.snapshot()
