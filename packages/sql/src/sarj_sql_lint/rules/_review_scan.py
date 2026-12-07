from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sarj_sql_lint.rule_base import POSTGRES_IDENTIFIER_PART, normalize_sql_identifier


if TYPE_CHECKING:
    from collections.abc import Iterator


QUALIFIED_NAME = rf"{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*"
_PLAIN_IDENTIFIER = re.compile(rf"\s*(?P<name>{POSTGRES_IDENTIFIER_PART})\s*\Z")
_STATEMENT_BOUNDARY = re.compile(r";")


def depth_zero_matches(masked: str, start: int, pattern: re.Pattern[str]) -> Iterator[re.Match[str]]:
    tokens = re.compile(rf"(?P<_edge>[();])|(?:{pattern.pattern})", pattern.flags)
    depth = 0
    for token in tokens.finditer(masked, start):
        edge = token.group("_edge")
        if edge is None:
            if depth == 0:
                yield token
        elif edge == "(":
            depth += 1
        elif edge == ";" or depth == 0:
            return
        else:
            depth -= 1


def scope_end(masked: str, start: int) -> int:
    depth = 0
    for index in range(start, len(masked)):
        char = masked[index]
        if char == "(":
            depth += 1
        elif char == ";" or (char == ")" and depth == 0):
            return index
        elif char == ")":
            depth -= 1
    return len(masked)


def matching_paren(masked: str, open_index: int) -> int | None:
    depth = 0
    for index in range(open_index, len(masked)):
        char = masked[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        elif char == ";":
            return None
    return None


def split_commas(text: str) -> list[str]:
    items: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            items.append(text[start:index])
            start = index + 1
    items.append(text[start:])
    return items


def plain_identifier(text: str) -> str | None:
    match = _PLAIN_IDENTIFIER.match(text)
    return None if match is None else normalize_sql_identifier(match.group("name"))


def statement_spans(masked: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = 0
    for boundary in _STATEMENT_BOUNDARY.finditer(masked):
        spans.append((cursor, boundary.start()))
        cursor = boundary.end()
    spans.append((cursor, len(masked)))
    return spans
