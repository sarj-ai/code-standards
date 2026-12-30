from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import chain, starmap
from operator import attrgetter
import re
from typing import TYPE_CHECKING, NamedTuple

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    dbmate_section_boundaries,
    declared_dialect,
    dollar_quoted_spans,
    in_dbmate_down_section,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    sql_comments,
)
from sarj_sql_lint.rules._constraint_analysis import (
    alter_table,
    consume,
    drop_table,
    embedded_alter_tokens,
    identifier,
    matching_paren,
    sequence,
    table_actions,
)
from sarj_sql_lint.rules._copy_input import mask_top_level_sql
from sarj_sql_lint.rules._org_schema import (
    migration_root,
    natural_order,
    relation_key,
    up_statements as top_level_statements,
)
from sarj_sql_lint.rules._schema_invariants import AddedColumn, AlteredDefault
from sarj_sql_lint.rules.require_fk_index import up_statements


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
    from pathlib import Path

    from sarj_sql_lint.rules._constraint_analysis import Token
    from sarj_sql_lint.rules._schema_invariants import TableDef, TableKey


_ALTER = re.compile(r"\bALTER\s+TABLE\b", re.IGNORECASE)
_DROP = re.compile(r"\bDROP\s+TABLE\b", re.IGNORECASE)
_OTHER_DOWN_SECTION = re.compile(r"^[ \t]*--[ \t]*\+(?:goose|migrate)\s+down\b", re.IGNORECASE | re.MULTILINE)
_DOWN_FILE = re.compile(r"(?:^|\.)down\.sql$", re.IGNORECASE)
_DOWN_DIRECTORIES = frozenset({"down", "rollback", "rollbacks"})
_DO_HEAD = re.compile(r"\bDO\s*$", re.IGNORECASE)
_SWEEP_STATEMENT = re.compile(
    r"'ALTER\s+TABLE\s+%I\.%I\s+ALTER\s+(?:COLUMN\s+)?%I\s+SET\s+DEFAULT\s+(?P<new>\w+\(\));?'"
    r"\s*,\s*(?:\w+\.)?table_schema\s*,\s*(?:\w+\.)?table_name\s*,\s*(?:\w+\.)?column_name\s*\)",
    re.IGNORECASE,
)
_SWEEP_FILTER = re.compile(
    r"\bFROM\s+information_schema\.columns\s+WHERE\s+table_schema\s*=\s*'(?P<schema>\w+)'"
    r"\s+AND\s+column_default\s*=\s*'(?P<old>\w+\(\))'\s*(?:;|LOOP\b)",
    re.IGNORECASE,
)
_EXECUTE = re.compile(r"\bEXECUTE\s+\w+\s*[;(]", re.IGNORECASE)
_SWEEP_EXCEPTION = re.compile(r"\b(?:FILTER|CONTINUE|EXIT|RETURN)\b", re.IGNORECASE)
_LIKE = re.compile(r"\bLIKE\b", re.IGNORECASE)
_RESOLUTION_CHANGE = re.compile(
    r'\b(?:ALTER\s+SCHEMA|SET_CONFIG|SEARCH_PATH|PG_TEMP(?:_\d+)?|SET\s+(?:(?:LOCAL|SESSION)\s+)?SCHEMA)\b|\bU&"',
    re.IGNORECASE,
)
_AMBIGUOUS_DROP = re.compile(r"\b(?:ROLLBACK|ABORT|TEMP(?:ORARY)?)\b", re.IGNORECASE)
_MAX_LATER_FILES = 2_000
_MAX_FILE_BYTES = 1_000_000


class _TableStatement(NamedTuple):
    start: int
    tokens: Sequence[Token]


class _DefaultSweep(NamedTuple):
    start: int
    schema: str
    old: str
    new: str


class _DefaultCopy(NamedTuple):
    start: int
    source: str
    target: str


type _Event = _TableStatement | _DefaultSweep | _DefaultCopy


class _AddedCheck(NamedTuple):
    name: str
    condition: Sequence[Token]


@dataclass(slots=True)
class _ColumnHistory:
    table: str
    columns: tuple[str, ...]
    accepts: Callable[[Sequence[Token], tuple[str, ...]], bool]
    default: str = ""
    checks: set[str] = field(default_factory=set)
    dropped: bool = False
    retyped: bool = False
    copies: list[_ColumnHistory] = field(default_factory=list)

    def apply(self, event: _Event) -> None:
        for copy in self.copies:
            copy.apply(event)
        if self.dropped:
            return
        match event:
            case _TableStatement():
                self._apply_statement(event.tokens)
            case _DefaultSweep():
                if self.table.partition(".")[0] == event.schema and self.default == event.old:
                    self.default = event.new
            case _DefaultCopy():
                if self.table == event.source:
                    self.copies.append(replace(self, table=event.target, checks=set(), copies=[]))

    def live_defaults(self) -> Iterator[str]:
        if not self.dropped:
            yield self.default
            return
        for copy in self.copies:
            yield from copy.live_defaults()

    def _apply_statement(self, tokens: Sequence[Token]) -> None:
        if (dropped := drop_table(tokens)) is not None:
            self.dropped |= relation_key(dropped) == self.table
            return
        if (altered := table_actions(tokens)) is None or relation_key(altered[0]) != self.table:
            return
        for action in altered[1]:
            self._apply_action(action)
        if (renamed := alter_table(tokens)) is not None and renamed[3] is not None:
            self.table = relation_key(renamed[3])
        elif len(altered[1]) == 1 and (schema := _new_schema(altered[1][0])) is not None:
            self.table = f"{schema}.{self.table.rpartition('.')[2]}"

    def _apply_action(self, action: Sequence[Token]) -> None:
        if (constraint := _dropped_constraint(action)) is not None:
            self.checks.discard(constraint)
        elif (added := _added_check(action)) is not None:
            if self.accepts(added.condition, self.columns):
                self.checks.add(added.name or self._default_check_name())
        elif any(_drops_column(action, column) for column in self.columns):
            self.dropped = True
        elif any(_changes_type(action, column) for column in self.columns):
            self.retyped = True
        elif (default := _new_default(action, self.columns)) is not None:
            self.default = default

    def _default_check_name(self) -> str:
        table = self.table.rpartition(".")[2]
        return f"{table}_{self.columns[0]}_check" if len(self.columns) == 1 else f"{table}_check"


def is_checked_or_dropped_later(path: Path, source: str, declaration: TableDef | AddedColumn, column: str) -> bool:
    history = _later_history(path, source, declaration, (column,))
    return history.dropped or bool(history.checks)


def is_ordered_or_dropped_later(path: Path, source: str, declaration: TableDef, low: str, high: str) -> bool:
    history = _later_history(path, source, declaration, (low, high), accepts=_orders_pair)
    return history.dropped or bool(history.checks)


def is_retyped_or_dropped_later(path: Path, source: str, declaration: TableDef | AddedColumn, column: str) -> bool:
    history = _later_history(path, source, declaration, (column,))
    return history.dropped or history.retyped


def later_defaults(
    path: Path, source: str, declaration: TableDef | AddedColumn | AlteredDefault, column: str, default: str
) -> tuple[str, ...]:
    return tuple(_later_history(path, source, declaration, (column,), default=default).live_defaults())


@dataclass(frozen=True, slots=True)
class NamedConstraint:
    table: str
    name: str


def dropped_constraints(sources: Sequence[str]) -> frozenset[NamedConstraint]:
    dropped: set[NamedConstraint] = set()
    for table, action in _constraint_actions(sources):
        if (name := _dropped_constraint(action)) is not None:
            dropped.add(NamedConstraint(table, name))
        elif _adds_key(action):
            dropped = {constraint for constraint in dropped if constraint.table != table}
    return frozenset(dropped)


def _adds_key(action: Sequence[Token]) -> bool:
    kind = 1
    if sequence(action, 0, ("ADD", "CONSTRAINT")) and (added := identifier(action, 2)) is not None:
        kind = added[1]
    return sequence(action, 0, ("ADD",)) and (
        sequence(action, kind, ("UNIQUE",)) or sequence(action, kind, ("PRIMARY",))
    )


def _constraint_actions(sources: Sequence[str]) -> Iterator[tuple[str, Sequence[Token]]]:
    for source in sources:
        for event in _table_statements(source):
            if isinstance(event, _TableStatement) and (altered := table_actions(event.tokens)) is not None:
                table = relation_key(altered[0])
                yield from ((table, action) for action in altered[1])


def is_rollback(path: Path, source: str, offset: int) -> bool:
    return (
        _DOWN_FILE.search(path.name) is not None
        or _in_down_directory(path)
        or in_dbmate_down_section(source, offset)
        or offset >= _other_down_start(source)
    )


def _in_down_directory(path: Path) -> bool:
    root = migration_root(path)
    return root is not None and not _DOWN_DIRECTORIES.isdisjoint(
        part.lower() for part in path.relative_to(root).parts[:-1]
    )


def _unquoted(name: str) -> str:
    return name[1:-1].replace('""', '"') if name.startswith('"') else name


@lru_cache(maxsize=8)
def _other_down_start(source: str) -> int:
    return len(source) if (down := _OTHER_DOWN_SECTION.search(source)) is None else down.start()


def _later_history(
    path: Path,
    source: str,
    declaration: TableDef | AddedColumn | AlteredDefault,
    columns: tuple[str, ...],
    *,
    accepts: Callable[[Sequence[Token], tuple[str, ...]], bool] | None = None,
    default: str = "",
) -> _ColumnHistory:
    schema, table = map(_unquoted, declaration.table_key)
    history = _ColumnHistory(
        relation_key((schema, table)), tuple(map(_unquoted, columns)), accepts or _lists_values, default
    )
    following = [statement for statement in _table_statements(source) if statement.start >= declaration.offset]
    match declaration:
        case AddedColumn() if following:
            history.apply(following.pop(0))
            history.dropped = False
        case AlteredDefault() if following:
            following.pop(0)
        case _:
            pass
    for statement in following:
        history.apply(statement)
    for text in later_sources(path):
        if history.dropped and not history.copies:
            break
        for statement in _table_statements(text):
            history.apply(statement)
    return history


@lru_cache(maxsize=_MAX_LATER_FILES)
def _table_statements(source: str) -> tuple[_Event, ...]:
    source = source[: _other_down_start(source)]
    statements: list[_Event] = [
        _TableStatement(start, tokens if table_actions(tokens) is not None else embedded_alter_tokens(tokens))
        for start, tokens in up_statements(source, _ALTER, mask_dollar_literals=False)
    ]
    statements.extend(starmap(_TableStatement, up_statements(source, _DROP, mask_dollar_literals=True)))
    statements.extend(_default_sweeps(source))
    statements.extend(_default_copies(source))
    return tuple(sorted(statements, key=attrgetter("start")))


def _default_sweeps(source: str) -> Iterator[_DefaultSweep]:
    if _SWEEP_FILTER.search(source) is None:
        return
    for start, end in dollar_quoted_spans(source):
        if _DO_HEAD.search(source, max(0, start - 64), start) is None or in_dbmate_down_section(source, start):
            continue
        body = mask_sql_comments(source[start:end].strip("$"))
        statement, condition = _SWEEP_STATEMENT.search(body), _SWEEP_FILTER.search(body)
        code = mask_sql_literals_and_comments(body)
        if (
            statement is not None
            and condition is not None
            and _EXECUTE.search(code) is not None
            and _SWEEP_EXCEPTION.search(code) is None
        ):
            yield _DefaultSweep(start, condition["schema"], condition["old"], statement["new"].lower())


def _default_copies(source: str) -> Iterator[_DefaultCopy]:
    for start, tokens in up_statements(source, _LIKE, mask_dollar_literals=True):
        cursor = 2 if consume(tokens, 1, "UNLOGGED") else 1
        if not consume(tokens, 0, "CREATE") or not consume(tokens, cursor, "TABLE"):
            continue
        cursor += 4 if sequence(tokens, cursor + 1, ("IF", "NOT", "EXISTS")) else 1
        if (target := identifier(tokens, cursor)) is None:
            continue
        for index in range(target[1] + 1, len(tokens)):
            if (
                consume(tokens, index, "LIKE")
                and tokens[index - 1].text in {"(", ","}
                and (copied := identifier(tokens, index + 1)) is not None
                and _copies_defaults(tokens, copied[1])
            ):
                yield _DefaultCopy(start, relation_key(copied[0]), relation_key(target[0]))


def _copies_defaults(tokens: Sequence[Token], cursor: int) -> bool:
    copied = False
    while (included := consume(tokens, cursor, "INCLUDING")) or consume(tokens, cursor, "EXCLUDING"):
        if consume(tokens, cursor + 1, "ALL") or consume(tokens, cursor + 1, "DEFAULTS"):
            copied = included
        cursor += 2
    return copied


def later_sources(path: Path) -> Iterator[str]:
    if (root := migration_root(path)) is None:
        return
    for candidate in _later_paths(path, root, root.rglob("*.sql"))[:_MAX_LATER_FILES]:
        try:
            if candidate.stat().st_size <= _MAX_FILE_BYTES:
                yield candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue


def dropped_columns_later(path: Path, declaration: str, table: TableKey) -> frozenset[str]:
    schema, name = map(_unquoted, table)
    targets: set[tuple[str, ...]] = {(schema, name)}
    if schema == "public":
        targets.add((name,))
    dropped: set[str] = set()
    spelling = name.replace('"', '""').lower()
    for index, raw_source in enumerate(chain((declaration,), _sibling_sources(path))):
        if raw_source is None:
            return frozenset()
        actions = _forward_column_actions(raw_source, targets, spelling, sibling=index > 0)
        if actions is None:
            return frozenset()
        for action in actions:
            if index and (column := _changed_column_name(action)) is not None:
                if consume(action, 0, "ADD"):
                    dropped.discard(column)
                else:
                    dropped.add(column)
    return frozenset(normalize_sql_identifier('"' + item.replace('"', '""') + '"') for item in dropped)


def _sibling_sources(path: Path) -> Iterator[str | None]:
    if (root := migration_root(path)) is None:
        return
    try:
        for index, candidate in enumerate(_later_paths(path, root, path.parent.glob("*.sql"))):
            if index >= _MAX_LATER_FILES or candidate.stat().st_size > _MAX_FILE_BYTES:
                yield None
                return
            yield candidate.read_text(encoding="utf-8")
    except OSError, UnicodeError:
        yield None


def _later_paths(path: Path, root: Path, candidates: Iterable[Path]) -> list[Path]:
    position = natural_order(path.relative_to(root).as_posix())
    later = sorted(
        (order, candidate)
        for candidate in candidates
        if (order := natural_order(candidate.relative_to(root).as_posix())) > position
        and _DOWN_FILE.search(candidate.name) is None
        and _DOWN_DIRECTORIES.isdisjoint(part.lower() for part in candidate.relative_to(root).parts[:-1])
    )
    return [candidate for _, candidate in later]


def _forward_column_actions(
    raw_source: str, targets: Collection[tuple[str, ...]], spelling: str, *, sibling: bool
) -> list[list[Token]] | None:
    if declared_dialect(raw_source) not in {None, "postgresql"} or (
        sibling and not _may_affect_table(raw_source.lower(), spelling)
    ):
        return []
    source = mask_top_level_sql(_forward_ddl(mask_copy_input(raw_source)))
    if _RESOLUTION_CHANGE.search(source):
        return None
    if sibling and spelling not in source.lower():
        return []
    actions = _column_actions(source, targets)
    if (actions or not sibling) and _AMBIGUOUS_DROP.search(source):
        return None
    for action in actions:
        if consume(action, 0, "RENAME") or sequence(action, 0, ("SET", "SCHEMA")):
            return None
    return actions


def _may_affect_table(folded: str, spelling: str) -> bool:
    return ("alter" in folded and spelling in folded) or any(
        marker in folded for marker in ("schema", "set_config", "search_path", "pg_temp", 'u&"')
    )


def _forward_ddl(source: str) -> str:
    boundaries = dbmate_section_boundaries(source)
    parts = [source[: boundaries[0][0]] if boundaries else source]
    for index, (offset, directive) in enumerate(boundaries):
        if directive.group("section") == "up":
            end = boundaries[index + 1][0] if index + 1 < len(boundaries) else len(source)
            parts.append(source[offset:end])
    forward = "\n;\n".join(parts)
    if _OTHER_DOWN_SECTION.search(forward):
        lines = forward.split("\n")
        for comment in sql_comments(forward, mask_dollar_literals=True):
            if not comment.block and _OTHER_DOWN_SECTION.match(lines[comment.line - 1]):
                return "\n".join(lines[: comment.line - 1])
    return forward


def _column_actions(source: str, targets: Collection[tuple[str, ...]]) -> list[list[Token]]:
    return [
        action
        for statement in top_level_statements(source)
        if (altered := table_actions(statement.tokens)) is not None and altered[0][-2:] in targets
        for action in sorted(altered[1], key=lambda segment: consume(segment, 0, "ADD"))
    ]


def _changed_column_name(action: Sequence[Token]) -> str | None:
    adding = consume(action, 0, "ADD")
    if (not adding and not consume(action, 0, "DROP")) or consume(action, 1, "CONSTRAINT"):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    guard = ("IF", "NOT", "EXISTS") if adding else ("IF", "EXISTS")
    if sequence(action, cursor, guard):
        cursor += len(guard)
    parsed = identifier(action, cursor)
    if parsed is None or len(parsed[0]) != 1:
        return None
    name, end = parsed
    if consume(action, end, "CASCADE") or consume(action, end, "RESTRICT"):
        end += 1
    return name[0] if adding or end == len(action) else None


def _drops_column(action: Sequence[Token], column: str) -> bool:
    if not consume(action, 0, "DROP") or consume(action, 1, "CONSTRAINT"):
        return False
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    return _names(action, cursor + 2 if sequence(action, cursor, ("IF", "EXISTS")) else cursor, column)


def _changes_type(action: Sequence[Token], column: str) -> bool:
    if not consume(action, 0, "ALTER"):
        return False
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    return _names(action, cursor, column) and (
        consume(action, cursor + 1, "TYPE") or sequence(action, cursor + 1, ("SET", "DATA", "TYPE"))
    )


def _new_default(action: Sequence[Token], columns: tuple[str, ...]) -> str | None:
    if not consume(action, 0, "ALTER"):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if not any(_names(action, cursor, column) for column in columns):
        return None
    if sequence(action, cursor + 1, ("DROP", "DEFAULT")):
        return ""
    if not sequence(action, cursor + 1, ("SET", "DEFAULT")):
        return None
    return "".join(token.text for token in action[cursor + 3 :]).lower()


def _new_schema(action: Sequence[Token]) -> str | None:
    if not sequence(action, 0, ("SET", "SCHEMA")):
        return None
    name = identifier(action, 2)
    return None if name is None else name[0][0]


def _dropped_constraint(action: Sequence[Token]) -> str | None:
    if not sequence(action, 0, ("DROP", "CONSTRAINT")):
        return None
    name = identifier(action, 4 if sequence(action, 2, ("IF", "EXISTS")) else 2)
    return None if name is None else name[0][0]


def _added_check(action: Sequence[Token]) -> _AddedCheck | None:
    if not consume(action, 0, "ADD"):
        return None
    name, cursor = "", 1
    if consume(action, 1, "CONSTRAINT"):
        if (parsed := identifier(action, 2)) is None:
            return None
        name, cursor = parsed[0][0], parsed[1]
    if not consume(action, cursor, "CHECK") or (closing := matching_paren(action, cursor + 1)) is None:
        return None
    return _AddedCheck(name, action[cursor + 2 : closing])


def _lists_values(condition: Sequence[Token], columns: tuple[str, ...]) -> bool:
    return not _negates(condition, columns) and any(
        _names(condition, index, column)
        and (
            consume(condition, index + 1, "IN")
            or (_symbol(condition, index + 1, "=") and consume(condition, index + 2, "ANY"))
        )
        for index in range(len(condition))
        for column in columns
    )


def _orders_pair(condition: Sequence[Token], columns: tuple[str, ...]) -> bool:
    low, high = columns
    return not _negates(condition, columns) and any(
        _compares(condition, index, low, "<", high) or _compares(condition, index, high, ">", low)
        for index in range(len(condition))
    )


def _compares(tokens: Sequence[Token], cursor: int, left: str, operator: str, right: str) -> bool:
    if not _names(tokens, cursor, left) or not _symbol(tokens, cursor + 1, operator):
        return False
    return _names(tokens, cursor + (3 if _symbol(tokens, cursor + 2, "=") else 2), right)


def _negates(condition: Sequence[Token], columns: tuple[str, ...]) -> bool:
    return any(
        consume(condition, index, "NOT")
        and (_symbol(condition, index + 1, "(") or any(_names(condition, index + 1, column) for column in columns))
        for index in range(len(condition))
    )


def _symbol(tokens: Sequence[Token], cursor: int, text: str) -> bool:
    return cursor < len(tokens) and tokens[cursor].text == text


def _names(tokens: Sequence[Token], cursor: int, column: str) -> bool:
    parsed = identifier(tokens, cursor)
    return parsed is not None and parsed[0] == (column,)
