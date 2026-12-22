from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._sql import strip_sql_noise


if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


SELECT_SHAPE: Final = re.compile(r"\bSELECT\b[\s\S]*?\bFROM\b", re.IGNORECASE)
UNIQUE_COLUMNS: Final = frozenset({"id", "uuid"})
_QUOTED_IDENTIFIER: Final = re.compile(r'"(?:[^"]|"")*(?:"|\Z)')
_KEYWORD: Final = re.compile(
    r"\b(?:SELECT|FROM|WHERE|GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT|OFFSET|FETCH\s+(?:FIRST|NEXT)|FOR|UNION|INTERSECT|"
    r"EXCEPT|RETURNING|WINDOW|QUALIFY|INSERT|UPDATE|DELETE|OR)\b",
    re.IGNORECASE,
)
_WHERE_END: Final = re.compile(
    r"GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT|OFFSET|FETCH\s+(?:FIRST|NEXT)|FOR|UNION|INTERSECT|EXCEPT|RETURNING|WINDOW|QUALIFY",
    re.IGNORECASE,
)
_AGGREGATE: Final = re.compile(
    r"\b(?:COUNT|SUM|AVG|MIN|MAX|BOOL_AND|BOOL_OR|EVERY|ARRAY_AGG|JSON_AGG|JSONB_AGG|STRING_AGG)\s*\(", re.IGNORECASE
)
_PROBE_PROJECTION: Final = re.compile(r"SELECT\s+(?:1|TRUE|NULL|\?)(?:\s+AS\s+\w+)?\s+FROM\b", re.IGNORECASE)
_JOIN: Final = re.compile(r"\bJOIN\b", re.IGNORECASE)
_WINDOW: Final = re.compile(r"\bOVER\s*[(\w]", re.IGNORECASE)
_PARAMETER: Final = r"(?:%s|%\([A-Za-z_]\w*\)s|\$\d+|:[A-Za-z_]\w*|\?|@[A-Za-z_]\w*)"
_COLUMN_PREFIX: Final = r"(?:[A-Za-z_][A-Za-z0-9_]*\s*\.\s*)*"
_ARRAY_PARAMETER: Final = r"(?:%s|%\([A-Za-z_]\w*\)s|\$\d+|:[A-Za-z_]\w*|@[A-Za-z_]\w*)"
_LIMIT_OR_FETCH: Final = re.compile(r"\bLIMIT(?!\s+(?:ALL|NULL)\b)\s+\S|\bFETCH\s+(?:FIRST|NEXT)\b", re.IGNORECASE)
_NOT_IN: Final = re.compile(r"\bNOT\s+IN\b", re.IGNORECASE)
_INPUT_BOUNDED: Final = re.compile(
    rf"(?:=\s*ANY\s*\(|\bIN\s*\()\s*{_ARRAY_PARAMETER}|"
    rf"\b(?:UNNEST|JSONB?_TO_RECORDSET|JSONB?_ARRAY_ELEMENTS(?:_TEXT)?)\s*\(\s*{_ARRAY_PARAMETER}",
    re.IGNORECASE,
)
_KEY_LIKE: Final = re.compile(r"(?:id|uuid|slug|[a-z0-9_]*_(?:id|uuid|key))\Z", re.IGNORECASE)
_EQUALITY: Final = re.compile(
    rf"(?<![\w.])(?P<left>{_COLUMN_PREFIX}(?P<column>[A-Za-z_][A-Za-z0-9_]*))\s*"
    rf"(?:=\s*(?:{_PARAMETER}|\(\s*{_PARAMETER}\s*\))|(?:=\s*ANY\s*\(|IN\s*\()\s*{_PARAMETER}"
    rf"|IS\s+NOT\s+DISTINCT\s+FROM\s+{_PARAMETER})",
    re.IGNORECASE,
)


def clean_sql(text: str) -> str:
    return strip_sql_noise(text, preserve_quoted_tokens=True, mask_hash_comments=False)


def clean_sql_with_key_names(text: str) -> str:
    sql = strip_sql_noise(text, preserve_quoted_tokens=True, mask_double_quotes=False, mask_hash_comments=False)
    return _QUOTED_IDENTIFIER.sub(_normalize_quoted_identifier, sql)


def _normalize_quoted_identifier(match: re.Match[str]) -> str:
    token = match.group(0)
    identifier = token[1:-1]
    normalized = identifier if token.endswith('"') and identifier in UNIQUE_COLUMNS else "_"
    return normalized.ljust(len(token))


@dataclass(frozen=True, slots=True)
class QueryShape:
    sql: str
    depths: tuple[int, ...]

    @staticmethod
    def of(sql: str) -> QueryShape:
        depths: list[int] = []
        depth = 0
        for character in sql:
            depths.append(depth)
            if character == "(":
                depth += 1
            elif character == ")" and depth:
                depth -= 1
        return QueryShape(sql, tuple(depths))

    def top_level(self, start: int = 0, end: int | None = None) -> list[re.Match[str]]:
        stop = len(self.sql) if end is None else end
        return [m for m in _KEYWORD.finditer(self.sql, start, stop) if self.depths[m.start()] == 0]

    def top_level_keywords(self) -> list[str]:
        return [re.sub(r"\s+", " ", m.group(0).upper()) for m in self.top_level()]

    def main_verb(self) -> str | None:
        for keyword in self.top_level_keywords():
            if keyword in {"SELECT", "INSERT", "UPDATE", "DELETE"}:
                return keyword
        return None

    def has_bound(self) -> bool:
        return _LIMIT_OR_FETCH.search(self.sql) is not None

    def is_input_bounded(self) -> bool:
        return _INPUT_BOUNDED.search(_NOT_IN.sub("NOT_IN", self.sql)) is not None

    def is_single_row(self) -> bool:
        keywords = self.top_level_keywords()
        if "FROM" not in keywords:
            return True
        if "GROUP BY" in keywords:
            return False
        select = next((m for m in self.top_level() if m.group(0).upper() == "SELECT"), None)
        from_ = next((m for m in self.top_level() if m.group(0).upper() == "FROM"), None)
        if select is None or from_ is None or from_.start() < select.end():
            return False
        projection = self.sql[select.end() : from_.start()]
        top_level_aggregate = any(self.depths[select.end() + m.start()] == 0 for m in _AGGREGATE.finditer(projection))
        return top_level_aggregate and _WINDOW.search(projection) is None

    def where_clause(self) -> tuple[int, int] | None:
        matches = self.top_level()
        where = next((m for m in matches if m.group(0).upper() == "WHERE"), None)
        if where is None:
            return None
        end = len(self.sql)
        for match in matches:
            if match.start() > where.end() and _WHERE_END.fullmatch(re.sub(r"\s+", " ", match.group(0))):
                end = match.start()
                break
        return where.end(), end

    def is_existence_probe(self) -> bool:
        return _PROBE_PROJECTION.match(self.sql.lstrip(" \t\r\n(")) is not None

    def pins_unique_key(self) -> bool:
        if any(self.depths[m.start()] == 0 for m in _JOIN.finditer(self.sql)):
            return False
        return self._pins(lambda column: column.lower() in UNIQUE_COLUMNS)

    def pins_key_like(self) -> bool:
        return self._pins(lambda column: _KEY_LIKE.fullmatch(column) is not None)

    def _pins(self, accepts: Callable[[str], bool]) -> bool:
        if (clause := self.where_clause()) is None:
            return False
        start, end = clause
        if any(m.group(0).upper() == "OR" for m in self.top_level(start, end)):
            return False
        return any(
            self.depths[m.start()] == 0 and accepts(m.group("column")) for m in _EQUALITY.finditer(self.sql, start, end)
        )


@dataclass(frozen=True, slots=True)
class Block:
    start: int
    end: int


def block_bounds(depths: Sequence[int], position: int) -> Block:
    depth = depths[position]
    start = position
    while start > 0 and depths[start - 1] >= depth:
        start -= 1
    end = position
    while end < len(depths) and depths[end] >= depth:
        end += 1
    return Block(start, end)


def has_order_by_in_block(sql: str, depths: Sequence[int], limit_start: int) -> bool:
    start = block_bounds(depths, limit_start).start
    depth = depths[limit_start]
    return any(
        depths[m.start()] == depth and re.fullmatch(r"ORDER\s+BY", m.group(0), re.IGNORECASE)
        for m in _KEYWORD.finditer(sql, start, limit_start)
    )
