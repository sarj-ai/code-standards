from __future__ import annotations

from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from functools import lru_cache
import re
from typing import TYPE_CHECKING, NamedTuple

from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    POSTGRES_IDENTIFIER_PART,
    SQL_ASCII_LOWER,
    SQL_WHITESPACE,
    declared_dialect,
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_migration_source,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    quoted_identifier_spans,
    source_location,
)


if TYPE_CHECKING:
    from pathlib import Path


_ORDER_KEYWORD_BOUNDARY = r'(?: |(?<="))'
_MODIFIER_BOUNDARY = r'(?: |(?<=")(?!")|(?<!")(?="))'
_MODIFIER_NAME = rf"{POSTGRES_IDENTIFIER_PART}(?: *\. *{POSTGRES_IDENTIFIER_PART}){{0,2}}"
_NON_ORDERING_OPCLASS_NAME = rf"(?!(?:asc|desc|collate|nulls)(?!{POSTGRES_IDENTIFIER_CONTINUATION})){_MODIFIER_NAME}"
_BTREE_COLUMN_ORDER = re.compile(
    rf"(?P<column>{POSTGRES_IDENTIFIER_PART})"
    rf"(?:{_ORDER_KEYWORD_BOUNDARY}collate{_MODIFIER_BOUNDARY}(?P<collation>{_MODIFIER_NAME}))?"
    rf"(?:{_MODIFIER_BOUNDARY}(?P<opclass>{_NON_ORDERING_OPCLASS_NAME}))?"
    rf"(?:{_ORDER_KEYWORD_BOUNDARY}(?P<direction>asc|desc))?"
    rf"(?:{_ORDER_KEYWORD_BOUNDARY}nulls (?P<nulls>first|last))?"
)
_SIMPLE_COLUMN = re.compile(POSTGRES_IDENTIFIER_PART)
_COLUMN_WITH_MODIFIERS = re.compile(rf"(?P<column>{POSTGRES_IDENTIFIER_PART})(?P<tail> [^(.].*)?", re.DOTALL)

_IDENTIFIER_PART = POSTGRES_IDENTIFIER_PART
_QUALIFIED_IDENTIFIER = rf"{_IDENTIFIER_PART}(?:\s*\.\s*{_IDENTIFIER_PART})*"
_IDENTIFIER_PART_RE = re.compile(_IDENTIFIER_PART)
_CREATE_INDEX_RE = re.compile(
    rf"\bCREATE\s+(?P<unique>UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?"
    rf"(?:IF\s+NOT\s+EXISTS\s+)?(?:(?P<name>{_QUALIFIED_IDENTIFIER})\s+)?ON\s+"
    rf"(?P<only>ONLY\s+)?(?P<table>{_QUALIFIED_IDENTIFIER})\s*"
    rf"(?:USING\s+(?P<method>{_IDENTIFIER_PART})\s*)?\(",
    re.IGNORECASE,
)
_INCLUDE_RE = re.compile(r"\bINCLUDE\s*\(", re.IGNORECASE)
_WITH_RE = re.compile(r"\bWITH\s*\(", re.IGNORECASE)
_WHERE_RE = re.compile(r"\bWHERE\b", re.IGNORECASE)
_NON_PRODUCTION_INDEX_PARTS = frozenset({"test", "tests", "testing", "__tests__"})
_NULLS_DISTINCT_RE = re.compile(r"NULLS\s+(?:NOT\s+)?DISTINCT\b", re.IGNORECASE)
_TABLESPACE_RE = re.compile(rf"TABLESPACE\s+(?P<tablespace>{_QUALIFIED_IDENTIFIER})", re.IGNORECASE)
_DROP_INDEX_RE = re.compile(
    r"\bDROP\s+INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+EXISTS\s+)?",
    re.IGNORECASE,
)
_DOLLAR_QUOTE_START_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
_AFTER_NULLS_STAGE = 2
_AFTER_WITH_STAGE = 3
_APP_READ_JUSTIFICATION_RE = re.compile(
    r"^\s*--\s*index-justification:\s*app-read:\s*[^\s;\n](?:[^;\n]*[^\s;\n])?;\s*"
    r"query:\s*(?!/)(?![^;\n]*(?:^|/)\.\.(?:/|#))[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*"
    r"#[A-Za-z_][A-Za-z0-9_.-]*;\s*explain:\s*https?://\S+\s*$",
    re.IGNORECASE,
)
_REFERENTIAL_JUSTIFICATION_RE = re.compile(
    r"^\s*--\s*index-justification:\s*referential-action:\s*"
    r"(?:ON\s+(?:DELETE|UPDATE)\s+)?(?:CASCADE|SET\s+NULL|SET\s+DEFAULT)\s*$",
    re.IGNORECASE,
)
_UNIQUENESS_JUSTIFICATION_RE = re.compile(
    r"^\s*--\s*index-justification:\s*uniqueness-constraint:\s*[^\s;\n](?:[^;\n]*[^\s;\n])?;\s*"
    r"(?:evidence:\s*https?://\S+|ticket:\s*(?-i:[A-Z][A-Z0-9]+-\d+))\s*$",
    re.IGNORECASE,
)


class IndexSignature(NamedTuple):
    unique: bool
    only: bool
    table: str
    method: str
    keys: tuple[str, ...]
    include: tuple[str, ...]
    nulls_distinct: str
    storage_parameters: tuple[str, ...]
    tablespace: str
    predicate: str


class IndexSuffix(NamedTuple):
    include_open: int | None
    include_close: int | None
    nulls_distinct: str
    storage_open: int | None
    storage_close: int | None
    tablespace: str
    where_start: int | None


@dataclass(frozen=True, slots=True)
class IndexDefinition:
    start: int
    line: int
    column: int
    name: str
    table: str
    method: str
    only: bool
    keys: tuple[str, ...]
    include: tuple[str, ...]
    nulls_distinct: str
    storage_parameters: tuple[str, ...]
    tablespace: str
    predicate: str
    unique: bool
    justified: bool

    @property
    def signature(self) -> IndexSignature:
        return IndexSignature(
            self.unique,
            self.only,
            self.table,
            self.method,
            self.keys,
            self.include,
            self.nulls_distinct,
            self.storage_parameters,
            self.tablespace,
            self.predicate,
        )


def normalize_column_spelling(index: IndexDefinition) -> IndexDefinition:
    normalize_key = _normalize_btree_key if index.method == "btree" else _normalize_key_column
    keys = tuple(normalize_key(key) for key in index.keys)
    include = tuple(_normalize_simple_column(column) for column in index.include)
    if keys == index.keys and include == index.include:
        return index
    return replace(index, keys=keys, include=include)


def _normalize_simple_column(column: str) -> str:
    return normalize_sql_identifier(column) if _SIMPLE_COLUMN.fullmatch(column) else column


def _normalize_key_column(key: str) -> str:
    if not key.startswith('"'):
        return key
    match = _COLUMN_WITH_MODIFIERS.fullmatch(key)
    if match is None:
        return key
    return normalize_sql_identifier(match["column"]) + (match["tail"] or "")


def _normalize_btree_key(key: str) -> str:
    if '"' not in key and not key.endswith(("asc", "desc", " first", " last")):
        return key
    match = _BTREE_COLUMN_ORDER.fullmatch(key)
    if match is None:
        return _normalize_key_column(key)
    column = normalize_sql_identifier(match["column"])
    if collation := match["collation"]:
        column = f"{column} collate {collation}"
    if opclass := match["opclass"]:
        column = f"{column} {opclass}"
    descending = match["direction"] == "desc"
    nulls = match["nulls"]
    default_nulls = "first" if descending else "last"
    ordered = f"{column} desc" if descending else column
    return f"{ordered} nulls {nulls}" if nulls and nulls != default_nulls else ordered


@dataclass(frozen=True, slots=True)
class IndexDrop:
    start: int
    names: tuple[str, ...]


type IndexOperation = IndexDefinition | IndexDrop


def authored_indexes(path: Path, source: str) -> tuple[IndexDefinition, ...]:
    if not _is_authored_index_source(path, source):
        return ()
    return parse_indexes(source)


def authored_index_operations(path: Path, source: str) -> tuple[IndexOperation, ...]:
    if not _is_authored_index_source(path, source):
        return ()
    masked = _mask_dollar_quoted_bodies(
        source, mask_sql_literals_and_comments(source, mask_dollar_literals="$" in source)
    )
    return tuple(sorted((*parse_indexes(source), *_parse_drops(masked)), key=lambda operation: operation.start))


def _is_authored_index_source(path: Path, source: str) -> bool:
    parts = {part.lower() for part in path.parts}
    return not (
        parts & _NON_PRODUCTION_INDEX_PARTS
        or (declared_dialect(source) not in {None, "postgresql"})
        or is_dump_file(source, path)
        or not is_migration_source(path, source)
        or is_generated_migration(path, source)
    )


def authored_secondary_indexes(path: Path, source: str) -> tuple[IndexDefinition, ...]:
    return tuple(index for index in authored_indexes(path, source) if not index.unique)


@lru_cache(maxsize=32)
def parse_indexes(source: str, *, include_executable_bodies: bool = False) -> tuple[IndexDefinition, ...]:
    masked = _index_source(source, include_executable_bodies=include_executable_bodies)
    uncommented = mask_sql_comments(source)
    identifier_spans = quoted_identifier_spans(masked)
    indexes: list[IndexDefinition] = []
    for match in _CREATE_INDEX_RE.finditer(masked):
        if _inside_spans(match.start(), identifier_spans):
            continue
        unique = match.group("unique") is not None
        opening = match.end() - 1
        closing = _matching_paren(masked, opening)
        if closing is None:
            continue
        statement_end = _statement_end(masked, closing)
        suffix = _parse_index_suffix(masked, closing + 1, statement_end)
        if suffix is None:
            continue
        include: tuple[str, ...] = ()
        if suffix.include_open is not None and suffix.include_close is not None:
            include = _split_elements(uncommented[suffix.include_open + 1 : suffix.include_close])
        storage_parameters: tuple[str, ...] = ()
        if suffix.storage_open is not None and suffix.storage_close is not None:
            storage_parameters = _split_elements(uncommented[suffix.storage_open + 1 : suffix.storage_close])
        predicate = ""
        if suffix.where_start is not None:
            predicate = _normalize_sql(uncommented[suffix.where_start : statement_end])
        location = source_location(source, match.start())
        indexes.append(
            IndexDefinition(
                start=match.start(),
                line=location.line,
                column=location.column,
                name=normalize_sql_identifier(match.group("name") or "<unnamed>"),
                table=normalize_sql_identifier(match.group("table")),
                method=normalize_sql_identifier(match.group("method") or "btree"),
                only=match.group("only") is not None,
                keys=_split_elements(uncommented[opening + 1 : closing]),
                include=include,
                nulls_distinct=suffix.nulls_distinct or ("nulls distinct" if unique else ""),
                storage_parameters=storage_parameters,
                tablespace=suffix.tablespace,
                predicate=predicate,
                unique=unique,
                justified=_has_local_justification(source, match.start(), unique=unique),
            )
        )
    return tuple(indexes)


def _index_source(source: str, *, include_executable_bodies: bool) -> str:
    masked = mask_sql_literals_and_comments(source, mask_dollar_literals="$" in source)
    return masked if include_executable_bodies else _mask_dollar_quoted_bodies(source, masked)


def _mask_dollar_quoted_bodies(source: str, masked: str) -> str:
    output = list(masked)
    for start, end in dollar_quoted_spans(source):
        if start > 0 and _is_identifier_character(source[start - 1]):
            output[start:end] = source[start:end]
            continue
        for position in range(start, end):
            if output[position] != "\n":
                output[position] = " "
    return "".join(output)


def _parse_drops(masked: str) -> tuple[IndexDrop, ...]:
    identifier_spans = quoted_identifier_spans(masked)
    drops: list[IndexDrop] = []
    for match in _DROP_INDEX_RE.finditer(masked):
        if _inside_spans(match.start(), identifier_spans):
            continue
        statement_end = _statement_end(masked, match.end())
        body = re.sub(
            r"[ \t\r\n\v\f]+(?:CASCADE|RESTRICT)[ \t\r\n\v\f]*$",
            "",
            masked[match.end() : statement_end],
            flags=re.IGNORECASE,
        )
        raw_names = _split_identifier_list(body)
        if not raw_names or any(re.fullmatch(_QUALIFIED_IDENTIFIER, name) is None for name in raw_names):
            continue
        drops.append(IndexDrop(match.start(), tuple(normalize_sql_identifier(name) for name in raw_names)))
    return tuple(drops)


def index_namespace_key(index: IndexDefinition) -> str | None:
    if index.name == "<unnamed>":
        return None
    name_parts = _identifier_components(index.name)
    name_part = next(iter(name_parts), None)
    if name_part is None:
        return None
    if len(name_parts) > 1:
        return ".".join(name_parts)
    table_parts = _identifier_components(index.table)
    return ".".join((*table_parts[:-1], name_part))


def drop_namespace_keys(drop: IndexDrop, active_keys: AbstractSet[str]) -> frozenset[str]:
    resolved: set[str] = set()
    for name in drop.names:
        parts = _identifier_components(name)
        part = next(iter(parts), None)
        if part is None:
            continue
        if len(parts) > 1:
            resolved.add(".".join(parts))
            continue
        candidates: set[str] = set()
        for key in active_keys:
            key_parts = _identifier_components(key)
            if next(reversed(key_parts), None) == part:
                candidates.add(key)
        if len(candidates) == 1:
            resolved.update(candidates)
    return frozenset(resolved)


def drops_index(drop: IndexDrop, index: IndexDefinition) -> bool:
    if (key := index_namespace_key(index)) is None:
        return False
    created = _identifier_components(key)
    return any(
        dropped[-1:] == created[-1:] and (len(dropped) == 1 or dropped[:-1] == (created[:-1] or ("public",)))
        for dropped in map(_identifier_components, drop.names)
    )


def _parse_index_suffix(masked: str, start: int, end: int) -> IndexSuffix | None:
    parser = _IndexSuffixParser(start)
    while True:
        parser.cursor = _skip_space(masked, parser.cursor, end)
        if parser.cursor == end:
            return parser.result(None)
        if (match := _WHERE_RE.match(masked, parser.cursor, end)) is not None:
            predicate = masked[match.end() : end]
            if not predicate.strip(SQL_WHITESPACE) or not _has_balanced_parentheses(predicate):
                return None
            return parser.result(match.end())
        if not parser.consume(masked, end):
            return None


def _skip_space(value: str, start: int, end: int) -> int:
    while start < end and value[start] in SQL_WHITESPACE:
        start += 1
    return start


def _matching_paren(masked: str, opening: int, end: int | None = None) -> int | None:
    depth = 0
    position = opening
    limit = len(masked) if end is None else end
    while position < limit:
        char = masked[position]
        if char == '"':
            position = _quoted_identifier_end(masked, position, limit)
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return position
        position += 1
    return None


def _quoted_identifier_end(value: str, start: int, end: int) -> int:
    cursor = start + 1
    while cursor < end:
        if value[cursor] != '"':
            cursor += 1
            continue
        if cursor + 1 < end and value[cursor + 1] == '"':
            cursor += 2
            continue
        return cursor + 1
    return end


def _has_balanced_parentheses(value: str) -> bool:
    depth = 0
    cursor = 0
    while cursor < len(value):
        if value[cursor] == '"':
            quoted_end = _closed_quoted_identifier_end(value, cursor, len(value))
            if quoted_end is None:
                return False
            cursor = quoted_end
            continue
        if value[cursor] == "(":
            depth += 1
        elif value[cursor] == ")":
            depth -= 1
            if depth < 0:
                return False
        cursor += 1
    return depth == 0


def _closed_quoted_identifier_end(value: str, start: int, end: int) -> int | None:
    cursor = start + 1
    while cursor < end:
        if value[cursor] != '"':
            cursor += 1
            continue
        if cursor + 1 < end and value[cursor + 1] == '"':
            cursor += 2
            continue
        return cursor + 1
    return None


def _inside_spans(position: int, spans: tuple[tuple[int, int], ...]) -> bool:
    return any(start < position < end for start, end in spans)


def _statement_end(masked: str, start: int) -> int:
    cursor = start
    while cursor < len(masked):
        if masked[cursor] == '"':
            cursor = _quoted_identifier_end(masked, cursor, len(masked))
            continue
        if masked[cursor] == ";":
            return cursor
        cursor += 1
    return len(masked)


def _split_identifier_list(value: str) -> tuple[str, ...]:
    parts: list[str] = []
    start = 0
    cursor = 0
    while cursor < len(value):
        if value[cursor] == '"':
            cursor = _quoted_identifier_end(value, cursor, len(value))
            continue
        if value[cursor] == ",":
            parts.append(value[start:cursor].strip(SQL_WHITESPACE))
            start = cursor + 1
        cursor += 1
    parts.append(value[start:].strip(SQL_WHITESPACE))
    return tuple(parts)


def _split_elements(value: str) -> tuple[str, ...]:
    elements: list[str] = []
    start = 0
    depth = 0
    quote: str | None = None
    position = 0
    while position < len(value):
        char = value[position]
        if quote is not None:
            advanced = _advance_quoted_text(value, position, quote)
            position = advanced.position
            quote = advanced.quote
            continue
        if char == "$" and (dollar_end := _dollar_quoted_literal_end(value, position)) is not None:
            position = dollar_end
            continue
        match char:
            case "'" | '"':
                quote = char
            case "(":
                depth += 1
            case ")":
                depth = max(0, depth - 1)
            case "," if depth == 0:
                if normalized := _normalize_sql(value[start:position]):
                    elements.append(normalized)
                start = position + 1
            case _:
                pass
        position += 1
    if normalized := _normalize_sql(value[start:]):
        elements.append(normalized)
    return tuple(elements)


def _normalize_sql(value: str) -> str:
    output: list[str] = []
    quote: str | None = None
    pending_space = False
    position = 0
    while position < len(value):
        char = value[position]
        if quote is not None:
            advanced = _advance_quoted_text(value, position, quote)
            output.append(value[position : advanced.position])
            position = advanced.position
            quote = advanced.quote
            continue
        if char == "$" and (dollar_end := _dollar_quoted_literal_end(value, position)) is not None:
            _append_normalizing_space(output, pending_space=pending_space)
            pending_space = False
            output.append(value[position:dollar_end])
            position = dollar_end
            continue
        if char in {"'", '"'}:
            _append_normalizing_space(output, pending_space=pending_space)
            pending_space = False
            quote = char
            output.append(char)
        elif char in SQL_WHITESPACE:
            pending_space = True
        else:
            _append_normalizing_space(output, pending_space=pending_space)
            pending_space = False
            output.append(char.translate(SQL_ASCII_LOWER))
        position += 1
    return "".join(output).strip(SQL_WHITESPACE)


def _dollar_quoted_literal_end(value: str, start: int) -> int | None:
    if start > 0 and _is_identifier_character(value[start - 1]):
        return None
    delimiter_match = _DOLLAR_QUOTE_START_RE.match(value, start)
    if delimiter_match is None:
        return None
    delimiter = delimiter_match.group(0)
    closing = value.find(delimiter, delimiter_match.end())
    return None if closing < 0 else closing + len(delimiter)


def _is_identifier_character(char: str) -> bool:
    return char.isalnum() or char in {"_", "$"}


def _identifier_components(value: str) -> tuple[str, ...]:
    return tuple(match.group(0) for match in _IDENTIFIER_PART_RE.finditer(value))


def _has_local_justification(source: str, start: int, *, unique: bool) -> bool:
    line_start = start - source_location(source, start).column + 1
    if line_start == 0:
        return False
    previous_end = line_start - 1
    if source[previous_end] == "\n" and previous_end > 0 and source[previous_end - 1] == "\r":
        previous_end -= 1
    previous_start = previous_end - source_location(source, previous_end).column + 1
    previous = source[previous_start:previous_end]
    return (
        _APP_READ_JUSTIFICATION_RE.fullmatch(previous) is not None
        or _REFERENTIAL_JUSTIFICATION_RE.fullmatch(previous) is not None
        or (unique and _UNIQUENESS_JUSTIFICATION_RE.fullmatch(previous) is not None)
    )


@dataclass(frozen=True, slots=True)
class _QuoteAdvance:
    position: int
    quote: str | None


def _advance_quoted_text(value: str, position: int, quote: str) -> _QuoteAdvance:
    if value[position] != quote:
        return _QuoteAdvance(position=position + 1, quote=quote)
    if position + 1 < len(value) and value[position + 1] == quote:
        return _QuoteAdvance(position=position + 2, quote=quote)
    return _QuoteAdvance(position=position + 1, quote=None)


class _IndexSuffixParser:
    def __init__(self, cursor: int) -> None:
        self.cursor: int = cursor
        self.stage: int = 0
        self.include_open: int | None = None
        self.include_close: int | None = None
        self.nulls_distinct: str = ""
        self.storage_open: int | None = None
        self.storage_close: int | None = None
        self.tablespace: str = ""

    def result(self, predicate_start: int | None) -> IndexSuffix:
        return IndexSuffix(
            self.include_open,
            self.include_close,
            self.nulls_distinct,
            self.storage_open,
            self.storage_close,
            self.tablespace,
            predicate_start,
        )

    def consume(self, masked: str, end: int) -> bool:
        include = _INCLUDE_RE.match(masked, self.cursor, end)
        storage = _WITH_RE.match(masked, self.cursor, end)
        if include is not None:
            span = _suffix_parentheses(masked, include, end, self.stage, 0)
            if span is None:
                return False
            self.include_open, self.include_close = span
            self.cursor = self.include_close + 1
            self.stage = 1
            return True
        if (match := _NULLS_DISTINCT_RE.match(masked, self.cursor, end)) is not None:
            if self.stage > 1:
                return False
            self.cursor = match.end()
            self.nulls_distinct = _normalize_sql(match.group(0))
            self.stage = 2
            return True
        if storage is not None:
            span = _suffix_parentheses(masked, storage, end, self.stage, _AFTER_NULLS_STAGE)
            if span is None:
                return False
            self.storage_open, self.storage_close = span
            self.cursor = self.storage_close + 1
            self.stage = _AFTER_WITH_STAGE
            return True
        if (match := _TABLESPACE_RE.match(masked, self.cursor, end)) is not None:
            if self.stage > _AFTER_WITH_STAGE:
                return False
            self.cursor = match.end()
            self.tablespace = normalize_sql_identifier(match.group("tablespace"))
            self.stage = 4
            return True
        return False


def _suffix_parentheses(
    masked: str, match: re.Match[str], end: int, stage: int, maximum_stage: int
) -> tuple[int, int] | None:
    if stage > maximum_stage:
        return None
    opening = match.end() - 1
    closing = _matching_paren(masked, opening, end)
    return None if closing is None else (opening, closing)


def _append_normalizing_space(output: list[str], *, pending_space: bool) -> None:
    if pending_space and output:
        output.append(" ")
