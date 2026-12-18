from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final

from sarj_python_lint.rules._sql import strip_sql_noise


SELECT_SHAPE: Final = re.compile(r"\bSELECT\b[\s\S]*?\bFROM\b", re.IGNORECASE)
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
_WINDOW: Final = re.compile(r"\bOVER\s*[(\w]", re.IGNORECASE)
_PARAMETER: Final = r"(?:%s|%\([A-Za-z_]\w*\)s|\$\d+|:[A-Za-z_]\w*|\?|@[A-Za-z_]\w*)"
_COLUMN_PREFIX: Final = r"(?:[A-Za-z_][A-Za-z0-9_]*\s*\.\s*)*"
_ARRAY_PARAMETER: Final = r"(?:%s|%\([A-Za-z_]\w*\)s|\$\d+|:[A-Za-z_]\w*|@[A-Za-z_]\w*)"
_LIMIT_OR_FETCH: Final = re.compile(r"\bLIMIT\s+(?!0\b|ALL\b)|\bFETCH\s+(?:FIRST|NEXT)\b", re.IGNORECASE)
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
    return strip_sql_noise(text, preserve_quoted_tokens=True)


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

    def pins_key_like(self) -> bool:
        if (clause := self.where_clause()) is None:
            return False
        start, end = clause
        if any(m.group(0).upper() == "OR" for m in self.top_level(start, end)):
            return False
        return any(
            self.depths[m.start()] == 0 and _KEY_LIKE.fullmatch(m.group("column")) is not None
            for m in _EQUALITY.finditer(self.sql, start, end)
        )
