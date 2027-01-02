from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

from sarj_sql_lint.rule_base import (
    dbmate_directives,
    declared_dialect,
    dollar_quoted_spans,
    has_file_comment_match,
    is_dump_file,
    is_explicit_dump_file,
    is_generated_migration,
    is_postgres,
    is_postgres_migration,
    sql_code_matches,
    sql_comments,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path


_SEMICOLON = re.compile(r";")
_GOOSE_COMMENT = re.compile(r"^[ \t]*\+goose[ \t]+(?P<dir>up|down)\b", re.IGNORECASE)
_GENERATED_HEADER = re.compile(r"@generated|\bgenerated\s+by\b|\bdo\s+not\s+edit\b", re.IGNORECASE)
_NON_NEWLINE = re.compile(r"[^\r\n]")


@dataclass(frozen=True, slots=True)
class ForwardSection:
    offset: int
    text: str


@dataclass(frozen=True, slots=True)
class StatementSpan:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class GooseDirective:
    direction: str
    start: int


def goose_directives(body: str) -> tuple[GooseDirective, ...]:
    if "+goose" not in body.lower():
        return ()
    line_starts = [0, *(match.end() for match in re.finditer(r"\r\n|\r|\n", body))]
    dollar_spans = dollar_quoted_spans(body)
    directives: list[GooseDirective] = []
    for comment in sql_comments(body, mask_dollar_literals=True):
        if comment.block or (match := _GOOSE_COMMENT.match(comment.body)) is None:
            continue
        line_start = line_starts[comment.line - 1]
        comment_start = line_start + comment.column - 1
        if body[line_start:comment_start].strip(" \t") or any(
            start <= comment_start < end for start, end in dollar_spans
        ):
            continue
        directives.append(GooseDirective(match.group("dir").lower(), comment_start))
    return tuple(directives)


def is_applicable_postgres_migration(path: Path, body: str, *, has_goose: bool) -> bool:
    if (
        declared_dialect(body) not in {None, "postgresql"}
        or not is_postgres(body)
        or not is_postgres_migration(path, body)
    ):
        return False
    has_directives = bool(dbmate_directives(body)) or has_goose
    if is_explicit_dump_file(body, path) if has_directives else is_dump_file(body, path):
        return False
    return not is_generated_migration(path, body) and not has_file_comment_match(body, _GENERATED_HEADER, limit=1024)


def forward_sections(body: str, goose_marks: Sequence[GooseDirective]) -> tuple[ForwardSection, ...]:
    directives = dbmate_directives(body)
    if directives:
        sections: list[ForwardSection] = []
        for idx, directive in enumerate(directives):
            if directive.section != "up":
                continue
            start = directive.match.start()
            end = directives[idx + 1].match.start() if idx + 1 < len(directives) else len(body)
            sections.append(ForwardSection(start, body[start:end]))
        return tuple(sections)

    if goose_marks:
        sections = []
        for idx, goose in enumerate(goose_marks):
            if goose.direction != "up":
                continue
            start = goose.start
            end = goose_marks[idx + 1].start if idx + 1 < len(goose_marks) else len(body)
            sections.append(ForwardSection(start, body[start:end]))
        return tuple(sections)

    return (ForwardSection(0, body),)


def blank_dollar_spans(text: str, masked: str) -> str:
    spans = dollar_quoted_spans(text)
    if not spans:
        return masked
    chunks: list[str] = []
    cursor = 0
    for start, end in spans:
        chunks.extend((masked[cursor:start], _NON_NEWLINE.sub(" ", masked[start:end])))
        cursor = end
    chunks.append(masked[cursor:])
    return "".join(chunks)


def statement_spans(masked: str) -> Iterator[StatementSpan]:
    start = 0
    for match in sql_code_matches(_SEMICOLON, masked):
        yield StatementSpan(start, match.start())
        start = match.end()
    if start < len(masked):
        yield StatementSpan(start, len(masked))
