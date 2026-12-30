from __future__ import annotations

from bisect import bisect_right
import re
from typing import TYPE_CHECKING

from sarj_rule_contracts import RuleId, TextEdit, apply_edits
from sarj_rule_contracts.headings import heading_words, is_plain_heading
from sqlglot import exp
from sqlglot.errors import SqlglotError

from sarj_sql_lint._autofix_index_name import repair_index_name
from sarj_sql_lint._autofix_literals import literal_edits
from sarj_sql_lint._postgres import parse_postgres
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    SQL_WHITESPACE,
    dollar_quoted_spans,
    has_file_comment_match,
    is_generated_migration,
    is_mysql,
    is_postgres,
    is_sqlite,
    is_suppressed,
    mask_sql,
    mask_sql_comments,
    physical_lines,
    source_location,
    sql_comments,
)
from sarj_sql_lint.rules import REGISTRY
from sarj_sql_lint.rules._copy_input import sql_before_copy_input
from sarj_sql_lint.rules._migration_narration import migration_narration
from sarj_sql_lint.rules.combine_alter_table import combine_alter_table
from sarj_sql_lint.rules.idempotent_ddl import ddl_checks
from sarj_sql_lint.rules.new_table_inline_constraints import inline_new_table_constraints
from sarj_sql_lint.rules.no_comment_cruft import (
    COMMENT_DIRECTIVE_RE,
    COMMENT_REFERENCE_RE,
    ROLLBACK_CONTEXT_RE,
    comment_cruft,
    is_decorative_banner,
    is_supported_disabled_statement,
    split_disabled_statements,
)
from sarj_sql_lint.rules.no_redundant_nullability import nullability_edits


if TYPE_CHECKING:
    from collections.abc import Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_sql_lint.rule_base import Diagnostic, SourceComment


_GENERATED_HEADER = re.compile(r"generated.{0,80}(?:do not edit|don't edit)", re.IGNORECASE)
_PRESERVED_COMMENT = re.compile(
    r"\b(?:copyright|spdx|licen[cs]e|sarj-noqa|noqa|tflint|checkov|tfsec|trivy|shellcheck|yamllint|markdownlint|prettier-ignore|eslint|ruff|pyright|sqlfluff|squawk-ignore)\b|(?:coding|encoding)\s*[:=]",
    re.IGNORECASE,
)
_STRING_CONTINUATION_GAP = re.compile(r"(?=(?P<gap>'[ \t\r\n\f\v]+'))")
_CONCURRENTLY = re.compile(rf"\s+CONCURRENTLY(?!{POSTGRES_IDENTIFIER_CONTINUATION})", re.IGNORECASE)
_UNNAMED_INDEX = re.compile(rf"\s+ON(?!{POSTGRES_IDENTIFIER_CONTINUATION})", re.IGNORECASE)
_PROCEDURAL_SQL = re.compile(r"\b(?:DO|FUNCTION|PROCEDURE)\b", re.IGNORECASE)


def fix_source(path: Path, source: str, *, rule_ids: Sequence[str] | None = None) -> str:
    selected = tuple(RuleId(rule_id) for rule_id in (REGISTRY if rule_ids is None else rule_ids))
    if unknown := set(selected) - REGISTRY.keys():
        message = f"unknown SQL rules: {', '.join(sorted(unknown))}"
        raise ValueError(message)
    if is_generated_migration(path, source) or has_file_comment_match(source, _GENERATED_HEADER, limit=2048):
        return source
    if "invalid-postgres-ddl" in selected:
        source = repair_index_name(path, source)
    if "new-table-inline-constraints" in selected:
        source = inline_new_table_constraints(path, source, is_parseable=_parseable)
    if _parseable(source):
        edits = _selected_edits(path, source, selected)
        if edits:
            fixed = apply_edits(source, edits)
            if _parseable(fixed):
                source = fixed
    if "combine-alter-table" in selected:
        source = combine_alter_table(path, source)
    return source


def _selected_edits(path: Path, source: str, selected: Sequence[RuleId]) -> list[TextEdit]:
    edits: list[TextEdit] = []
    for rule_id in selected:
        if rule_id == "no-redundant-nullability":
            edits.extend(nullability_edits(path, source))
            continue
        if rule_id not in {
            "idempotent-ddl",
            "no-migration-comment-cruft",
            "no-migration-comments",
            "prefer-text-over-varchar",
            "prefer-jsonb",
            "enforce-timestamptz",
        }:
            continue
        diagnostics = [
            diagnostic
            for diagnostic in REGISTRY[rule_id]().check(path, source)
            if not is_suppressed(source, diagnostic.line, diagnostic.code)
        ]
        if rule_id == "idempotent-ddl" and not (is_mysql(source) or is_sqlite(source)):
            edits.extend(_existence_guards(source, diagnostics))
        elif rule_id == "no-migration-comment-cruft":
            for findings, banners in (
                (comment_cruft(path, source), True),
                (migration_narration(path, source, "SARJ113"), False),
            ):
                edits.extend(_comment_edits(source, findings, banners=banners))
        elif rule_id == "no-migration-comments":
            edits.extend(_migration_comment_edits(path, source, diagnostics))
        else:
            edits.extend(literal_edits(source, diagnostics, rule_id))
    return edits


def _migration_comment_edits(path: Path, source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    if (
        not diagnostics
        or source.startswith("\ufeff")
        or sql_before_copy_input(source) != source
        or dollar_quoted_spans(source)
        or _PROCEDURAL_SQL.search(mask_sql(source, mask_dollar_literals=True)) is not None
    ):
        return []
    locations = {(item.line, item.col) for item in diagnostics}
    proven = [
        item
        for item in comment_cruft(path, source)
        if (item.line, item.col) in locations and not is_suppressed(source, item.line, item.code)
    ]
    edits = _comment_edits(source, proven, banners=True)
    if is_postgres(source):
        edits.extend(_empty_comment_edits(source, locations, edits))
    return edits


def _empty_comment_edits(
    source: str, locations: AbstractSet[tuple[int, int]], existing: Sequence[TextEdit]
) -> list[TextEdit]:
    comments = [
        comment
        for comment in sql_comments(source, mask_dollar_literals=True)
        if not comment.body and (comment.line, comment.column) in locations
    ]
    if not comments:
        return []
    lines = physical_lines(source, keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    masked = mask_sql_comments(source)
    gaps = tuple(_STRING_CONTINUATION_GAP.finditer(masked))
    covered = iter(sorted(existing, key=lambda edit: edit.start))
    current = next(covered, None)
    edits: list[TextEdit] = []
    for comment in comments:
        edit = _empty_comment_edit(source, masked, comment, lines, offsets)
        if edit is None:
            continue
        if comment.block and _string_gap_covers(edit, gaps):
            continue
        while current is not None and current.end <= edit.start:
            current = next(covered, None)
        if current is None or current.start >= edit.end:
            edits.append(edit)
    return edits


def _string_gap_covers(edit: TextEdit, gaps: Sequence[re.Match[str]]) -> bool:
    index = bisect_right(gaps, edit.start, key=lambda match: match.start()) - 1
    return index >= 0 and gaps[index].end("gap") >= edit.end


def _empty_comment_edit(
    source: str, masked: str, comment: SourceComment, lines: Sequence[str], offsets: Sequence[int]
) -> TextEdit | None:
    line_start = offsets[comment.line - 1]
    start = line_start + comment.column - 1
    if comment.block:
        closing = source.find("*/", start + 2)
        if closing < 0:
            return None
        end = closing + 2
    else:
        end = line_start + len(lines[comment.line - 1].rstrip("\r\n"))
        if not source[line_start:start].strip(SQL_WHITESPACE):
            if _would_fuse_line_endings(source, line_start, end):
                return None
            return TextEdit(line_start, end, "")
    return TextEdit(start, end, masked[start:end])


def _would_fuse_line_endings(source: str, line_start: int, end: int) -> bool:
    return source.endswith("\r", 0, line_start) and source.startswith("\n", end)


def _parseable(source: str) -> bool:
    try:
        statements = parse_postgres(source)
    except SqlglotError, RecursionError:
        return False
    return not any(statement is not None and statement.find(exp.Command) is not None for statement in statements)


def _existence_guards(source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    positions = {diagnostic.line for diagnostic in diagnostics}
    masked = mask_sql(sql_before_copy_input(source), mask_dollar_literals=True)
    uncommented = mask_sql_comments(source)
    bodies = dollar_quoted_spans(source)
    edits: list[TextEdit] = []
    for check in ddl_checks(source):
        if not check.autofix_supported:
            continue
        for match in check.pattern.finditer(masked):
            if (
                source_location(source, match.start()).line not in positions
                or not _ddl_statement(masked, match.start())
                or any(start <= match.start() < end for start, end in bodies)
            ):
                continue
            if edit := _guard_edit(masked, uncommented, match):
                edits.append(edit)
    return edits


def _guard_edit(masked: str, uncommented: str, match: re.Match[str]) -> TextEdit | None:
    keywords = match.group().rstrip(SQL_WHITESPACE)
    end = match.start() + len(keywords)
    if keywords.upper().endswith("INDEX"):
        if _UNNAMED_INDEX.match(uncommented, end):
            return None
        if concurrently := _CONCURRENTLY.match(masked, end):
            end = concurrently.end()
    guard = " IF EXISTS" if keywords.upper().startswith("DROP") else " IF NOT EXISTS"
    return TextEdit(end - 1, end, f"{masked[end - 1]}{guard}")


def _ddl_statement(masked: str, position: int) -> bool:
    start = masked.rfind(";", 0, position) + 1
    return re.match(r"\s*(?:CREATE|DROP|ALTER)\b", masked[start:], re.IGNORECASE) is not None


def _comment_edits(source: str, diagnostics: Sequence[Diagnostic], *, banners: bool) -> list[TextEdit]:
    edits: list[TextEdit] = []
    lines = physical_lines(source, keepends=True)
    standalone = _standalone_comment_lines(source, lines)
    code_words = heading_words(mask_sql_comments(source)) if banners and diagnostics else None
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    for diagnostic in diagnostics:
        if is_suppressed(source, diagnostic.line, diagnostic.code) or diagnostic.line - 1 not in standalone:
            continue
        first = diagnostic.line - 1
        last = first + 1
        while first - 1 in standalone:
            first -= 1
        while last in standalone:
            last += 1
        edits.extend(_comment_group_edits(lines, offsets, first, last, code_words=code_words))
    return edits


def _standalone_comment_lines(source: str, lines: Sequence[str]) -> set[int]:
    return {
        comment.line - 1
        for comment in sql_comments(source, mask_dollar_literals=True)
        if not comment.block
        and 0 < comment.line <= len(lines)
        and not lines[comment.line - 1][: comment.column - 1].strip()
    }


def _comment_group_edits(
    lines: Sequence[str], offsets: Sequence[int], first: int, last: int, *, code_words: AbstractSet[str] | None
) -> list[TextEdit]:
    bodies = [line.lstrip()[2:].strip() for line in lines[first:last]]
    protected_lines = {
        index
        for index, body in enumerate(bodies)
        if _PRESERVED_COMMENT.search(body)
        or COMMENT_DIRECTIVE_RE.match(body)
        or COMMENT_REFERENCE_RE.search(body)
        or ROLLBACK_CONTEXT_RE.search(body)
    }
    banner_lines = {
        first + index
        for index, body in enumerate(bodies)
        if code_words is not None
        and is_decorative_banner(body)
        and is_plain_heading(body, code_words)
        and not _PRESERVED_COMMENT.search(body)
        and index not in protected_lines
    }
    payload = "\n".join(body for index, body in enumerate(bodies) if first + index not in banner_lines)
    if _disabled_sql_only(payload, bodies):
        replacement = "".join(re.findall(r"\r\n|\r|\n", "".join(lines[first:last])))
        return [TextEdit(offsets[first], offsets[last], replacement)]
    if any(
        body and index not in protected_lines and not is_decorative_banner(body) for index, body in enumerate(bodies)
    ):
        return []
    return [
        TextEdit(offsets[index], offsets[index] + len(lines[index].rstrip("\r\n")), "")
        for index in sorted(banner_lines)
    ]


def _disabled_sql_only(payload: str, bodies: Sequence[str]) -> bool:
    statements = split_disabled_statements(payload)
    if (
        not payload.rstrip().endswith(";")
        or not statements
        or not all(is_supported_disabled_statement(statement) for statement in statements)
        or not _parseable(payload)
        or _selects_columns_from_nothing(payload)
    ):
        return False
    return not (
        any(COMMENT_DIRECTIVE_RE.match(body) or COMMENT_REFERENCE_RE.search(body) for body in bodies)
        or ROLLBACK_CONTEXT_RE.search(payload)
        or _PRESERVED_COMMENT.search("\n".join(bodies))
    )


def _selects_columns_from_nothing(payload: str) -> bool:
    return any(
        select.find(exp.Column) is not None and select.find(exp.From) is None
        for statement in parse_postgres(payload)
        if statement is not None
        for select in statement.find_all(exp.Select)
    )
