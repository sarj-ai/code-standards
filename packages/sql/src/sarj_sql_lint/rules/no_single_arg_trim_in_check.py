from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dbmate_directives,
    declared_dialect,
    dollar_quoted_spans,
    has_file_comment_match,
    in_dbmate_down_section,
    is_dump_file,
    is_explicit_dump_file,
    is_generated_migration,
    is_postgres,
    is_postgres_migration,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    source_location,
    sql_code_matches,
    sql_comments,
)
from sarj_sql_lint.rules._constraint_analysis import Token, consume, matching_paren, tokenize


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path


_FAST_TRIM = re.compile(r"\b(?:b?trim|ltrim|rtrim)\b", re.IGNORECASE)
_FAST_CHECK = re.compile(r"\bcheck\b", re.IGNORECASE)
_SEMICOLON = re.compile(r";")
_GOOSE_COMMENT = re.compile(r"^[ \t]*\+goose[ \t]+(?P<dir>up|down)\b", re.IGNORECASE)
_DOWN_FILE = re.compile(r"\.down\.sql$", re.IGNORECASE)
_GENERATED_HEADER = re.compile(r"@generated|\bgenerated\s+by\b|\bdo\s+not\s+edit\b", re.IGNORECASE)
_NON_NEWLINE = re.compile(r"[^\r\n]")
_EXCLUDED_DIRS = frozenset(
    {"test", "tests", "testing", "__tests__", "fixtures", "__fixtures__", "testdata", "generated"}
)
_TRIM_FUNCTIONS = frozenset({"btrim", "ltrim", "rtrim"})
_TRIM_DIRECTIONS = frozenset({"BOTH", "LEADING", "TRAILING"})
_TABLE_MODIFIERS = frozenset({"GLOBAL", "LOCAL", "TEMP", "TEMPORARY", "UNLOGGED"})


@dataclass(frozen=True, slots=True)
class _Section:
    offset: int
    text: str


@dataclass(frozen=True, slots=True)
class _StatementSpan:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class _TrimHit:
    offset: int
    label: str


@dataclass(frozen=True, slots=True)
class _TrimTarget:
    canonical: str
    is_pg_qualified: bool


@dataclass(frozen=True, slots=True)
class _CheckScanContext:
    tokens: Sequence[Token]
    bound_start: int
    stmt_start: int
    stmt_masked: str
    comment_masked: str


@dataclass(frozen=True, slots=True)
class _GooseDirective:
    direction: str
    start: int


@final
class NoSingleArgTrimInCheck(Rule):
    id = "no-single-arg-trim-in-check"
    code = "SARJ153"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Pass an explicit whitespace character set to TRIM/BTRIM/LTRIM/RTRIM in PostgreSQL CHECK constraints.",
        rationale=(
            "In PostgreSQL, single-argument BTRIM(col), LTRIM(col), RTRIM(col), and TRIM(col) "
            "(including TRIM(BOTH|LEADING|TRAILING FROM col)) strip only ASCII space (0x20). "
            "Tabs, newlines, and carriage returns remain untouched and silently pass non-blank CHECK constraints."
        ),
        remediation=(
            "Pass an explicit whitespace character set such as E' \\t\\r\\n' to BTRIM/LTRIM/RTRIM/TRIM "
            "(for example, CHECK (btrim(col, E' \\t\\r\\n') <> '') or CHECK (trim(BOTH E' \\t\\r\\n' FROM col) <> ''))."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks CHECK constraints inside top-level CREATE TABLE, ALTER TABLE, CREATE DOMAIN, and ALTER DOMAIN "
                "statements in forward sections of authored PostgreSQL migrations; dumps, generated migrations, "
                "rollback sections (-- migrate:down, -- +goose Down, *.down.sql), test/fixture directories, "
                "non-PostgreSQL dialects, dollar-quoted bodies, and COPY FROM STDIN payloads are excluded."
            ),
            (
                "Reports unqualified or pg_catalog-qualified single-argument btrim, ltrim, and rtrim calls (plus "
                "unqualified SQL trim calls without a characters argument or second comma argument); calls with an "
                "explicit character set, VARIADIC arguments, custom schema-qualified functions, and non-CHECK "
                "expressions are excluded."
            ),
            (
                "Autofix is omitted because schemas choose different whitespace definitions (ASCII whitespace versus "
                "full Unicode whitespace) depending on domain requirements."
            ),
        ),
        examples={
            "single-arg-btrim-check": RuleExample(
                title="Single-argument BTRIM in CHECK lets tabs and newlines pass",
                outcome=ExampleOutcome.MATCH,
                scenario="check-trim-whitespace",
                files={
                    "migrations/001_customers.sql": (
                        "CREATE TABLE customers (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  display_name TEXT NOT NULL CHECK (btrim(display_name) <> '')\n"
                        ");\n"
                    )
                },
                focus_path="migrations/001_customers.sql",
                expected_count=1,
                public=True,
            ),
            "explicit-whitespace-btrim-check": RuleExample(
                title="Explicit whitespace characters reject tabs and newlines",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="check-trim-whitespace",
                files={
                    "migrations/001_customers.sql": (
                        "CREATE TABLE customers (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  display_name TEXT NOT NULL CHECK (btrim(display_name, E' \\t\\r\\n') <> '')\n"
                        ");\n"
                    )
                },
                focus_path="migrations/001_customers.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if (
            _FAST_TRIM.search(source) is None
            or _FAST_CHECK.search(source) is None
            or not _EXCLUDED_DIRS.isdisjoint(part.casefold() for part in path.parts)
            or _DOWN_FILE.search(path.name) is not None
            or path.name.lower().endswith(".generated.sql")
        ):
            return []

        bom_offset = 1 if source.startswith("\ufeff") else 0
        body = mask_copy_input(source[bom_offset:])
        goose_directives = _goose_directives(body)
        if not _is_applicable_postgres_migration(path, body, has_goose=bool(goose_directives)):
            return []

        findings: list[Diagnostic] = []
        for section in _forward_sections(body, goose_directives):
            if _FAST_TRIM.search(section.text) is None or _FAST_CHECK.search(section.text) is None:
                continue
            for hit in _scan_section(section.text):
                body_offset = section.offset + hit.offset
                if in_dbmate_down_section(body, body_offset):
                    continue
                location = source_location(source, bom_offset + body_offset)
                findings.append(
                    Diagnostic(
                        path=path,
                        line=location.line,
                        col=location.column,
                        code=self.code,
                        message=(
                            f"`{hit.label}` without a character set only strips ASCII spaces (0x20), "
                            "allowing tabs and newlines to pass this CHECK constraint; pass an explicit "
                            "whitespace set such as `E' \\t\\r\\n'`."
                        ),
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings


def _goose_directives(body: str) -> tuple[_GooseDirective, ...]:
    if "+goose" not in body.lower():
        return ()
    line_starts = [0, *(match.end() for match in re.finditer(r"\r\n|\r|\n", body))]
    dollar_spans = dollar_quoted_spans(body)
    directives: list[_GooseDirective] = []
    for comment in sql_comments(body, mask_dollar_literals=True):
        if comment.block or (match := _GOOSE_COMMENT.match(comment.body)) is None:
            continue
        line_start = line_starts[comment.line - 1]
        comment_start = line_start + comment.column - 1
        if body[line_start:comment_start].strip(" \t") or any(
            start <= comment_start < end for start, end in dollar_spans
        ):
            continue
        directives.append(_GooseDirective(match.group("dir").lower(), comment_start))
    return tuple(directives)


def _is_applicable_postgres_migration(path: Path, body: str, *, has_goose: bool) -> bool:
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


def _forward_sections(body: str, goose_directives: Sequence[_GooseDirective]) -> tuple[_Section, ...]:
    directives = dbmate_directives(body)
    if directives:
        sections: list[_Section] = []
        for idx, directive in enumerate(directives):
            if directive.section != "up":
                continue
            start = directive.match.start()
            end = directives[idx + 1].match.start() if idx + 1 < len(directives) else len(body)
            sections.append(_Section(start, body[start:end]))
        return tuple(sections)

    if goose_directives:
        sections = []
        for idx, goose in enumerate(goose_directives):
            if goose.direction != "up":
                continue
            start = goose.start
            end = goose_directives[idx + 1].start if idx + 1 < len(goose_directives) else len(body)
            sections.append(_Section(start, body[start:end]))
        return tuple(sections)

    return (_Section(0, body),)


def _scan_section(section_text: str) -> list[_TrimHit]:
    masked = _blank_dollar_spans(section_text, mask_sql_literals_and_comments(section_text, mask_dollar_literals=True))
    comment_masked = mask_sql_comments(section_text)
    hits: list[_TrimHit] = []
    for span in _statement_spans(masked):
        stmt_masked = masked[span.start : span.end]
        if _FAST_TRIM.search(stmt_masked) is None or _FAST_CHECK.search(stmt_masked) is None:
            continue
        tokens = tokenize(stmt_masked)
        if not tokens or not _is_table_or_domain_ddl(tokens):
            continue
        hits.extend(_scan_ddl_tokens(tokens, span.start, stmt_masked, comment_masked))
    return hits


def _blank_dollar_spans(text: str, masked: str) -> str:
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


def _statement_spans(masked: str) -> Iterator[_StatementSpan]:
    start = 0
    for match in sql_code_matches(_SEMICOLON, masked):
        yield _StatementSpan(start, match.start())
        start = match.end()
    if start < len(masked):
        yield _StatementSpan(start, len(masked))


def _is_table_or_domain_ddl(tokens: Sequence[Token]) -> bool:
    if consume(tokens, 0, "ALTER"):
        return consume(tokens, 1, "TABLE") or consume(tokens, 1, "DOMAIN")
    if not consume(tokens, 0, "CREATE"):
        return False
    cursor = 1
    while cursor < len(tokens) and not tokens[cursor].quoted and tokens[cursor].text.upper() in _TABLE_MODIFIERS:
        cursor += 1
    if consume(tokens, cursor, "TABLE"):
        return not _is_create_table_as(tokens, cursor + 1)
    return cursor == 1 and consume(tokens, 1, "DOMAIN")


def _is_create_table_as(tokens: Sequence[Token], start: int) -> bool:
    depth = 0
    for idx in range(start, len(tokens)):
        match tokens[idx].text:
            case "(":
                depth += 1
            case ")":
                depth -= 1
            case _ if depth == 0 and consume(tokens, idx, "AS"):
                return idx + 1 < len(tokens) and (
                    consume(tokens, idx + 1, "SELECT")
                    or consume(tokens, idx + 1, "WITH")
                    or consume(tokens, idx + 1, "TABLE")
                    or consume(tokens, idx + 1, "VALUES")
                    or consume(tokens, idx + 1, "EXECUTE")
                    or tokens[idx + 1].text == "("
                )
            case _:
                pass
    return False


def _scan_ddl_tokens(
    tokens: Sequence[Token],
    stmt_start: int,
    stmt_masked: str,
    comment_masked: str,
) -> list[_TrimHit]:
    hits: list[_TrimHit] = []
    cursor = 0
    while cursor < len(tokens):
        if _is_check_clause_start(tokens, cursor):
            if (close := matching_paren(tokens, cursor + 1)) is None:
                return hits
            context = _CheckScanContext(tokens, cursor + 2, stmt_start, stmt_masked, comment_masked)
            hits.extend(_scan_check_expression(context, close))
            cursor = close + 1
            continue
        cursor += 1
    return hits


def _is_check_clause_start(tokens: Sequence[Token], index: int) -> bool:
    if not consume(tokens, index, "CHECK") or index + 1 >= len(tokens) or tokens[index + 1].text != "(":
        return False
    return index == 0 or (tokens[index - 1].text != "." and not consume(tokens, index - 1, "WITH"))


def _scan_check_expression(context: _CheckScanContext, end: int) -> list[_TrimHit]:
    hits: list[_TrimHit] = []
    for idx in range(context.bound_start, end):
        if (
            idx + 1 >= end
            or context.tokens[idx + 1].text != "("
            or _canonical_builtin_name(context.tokens[idx]) is None
        ):
            continue
        close = matching_paren(context.tokens, idx + 1)
        if close is None or close >= end:
            continue
        hit = _classify_trim_call(context, idx, idx + 1, close)
        if hit is not None:
            hits.append(hit)
    return hits


def _classify_trim_call(
    context: _CheckScanContext,
    name_idx: int,
    open_idx: int,
    close_idx: int,
) -> _TrimHit | None:
    tokens = context.tokens
    if (target := _resolve_trim_target(context, name_idx)) is None:
        return None

    inner_start = context.stmt_start + tokens[open_idx].start + 1
    inner_end = context.stmt_start + tokens[close_idx].start
    if (
        not context.comment_masked[inner_start:inner_end].strip()
        or _has_top_level_comma(tokens, open_idx + 1, close_idx)
        or (open_idx + 1 < close_idx and consume(tokens, open_idx + 1, "VARIADIC"))
    ):
        return None

    name_token = tokens[name_idx]
    if target.canonical == "trim":
        if not _is_charless_sql_trim(context, open_idx, close_idx):
            return None
        return _TrimHit(context.stmt_start + name_token.start, f"{name_token.text}(...)")

    start_offset = context.stmt_start + (tokens[name_idx - 2].start if target.is_pg_qualified else name_token.start)
    label = f"pg_catalog.{target.canonical}(...)" if target.is_pg_qualified else f"{target.canonical}(...)"
    return _TrimHit(start_offset, label)


def _resolve_trim_target(context: _CheckScanContext, name_idx: int) -> _TrimTarget | None:
    tokens = context.tokens
    name_token = tokens[name_idx]
    if not name_token.quoted and name_token.start > 0:
        prev_char = context.stmt_masked[name_token.start - 1]
        if prev_char.isalnum() or prev_char in {"_", "$"}:
            return None
    is_pg_qualified = _has_pg_catalog_qualifier(tokens, name_idx, context.bound_start)
    if not is_pg_qualified and name_idx > context.bound_start and tokens[name_idx - 1].text == ".":
        return None
    canonical = _canonical_builtin_name(name_token)
    if canonical is None or (canonical == "trim" and (is_pg_qualified or name_token.quoted)):
        return None
    return _TrimTarget(canonical, is_pg_qualified)


def _canonical_builtin_name(token: Token) -> str | None:
    if token.quoted:
        unquoted = token.text[1:-1].replace('""', '"')
        return unquoted if unquoted in _TRIM_FUNCTIONS else None
    lowered = token.text.lower()
    if lowered == "trim" or lowered in _TRIM_FUNCTIONS:
        return lowered
    return None


def _has_pg_catalog_qualifier(tokens: Sequence[Token], name_idx: int, bound_start: int) -> bool:
    if (
        name_idx - 2 < bound_start
        or tokens[name_idx - 1].text != "."
        or (name_idx - 3 >= bound_start and tokens[name_idx - 3].text == ".")
    ):
        return False
    schema = tokens[name_idx - 2]
    if schema.quoted:
        return schema.text[1:-1].replace('""', '"') == "pg_catalog"
    return schema.text.lower() == "pg_catalog"


def _has_top_level_comma(tokens: Sequence[Token], start: int, end: int) -> bool:
    depth = 0
    for idx in range(start, end):
        match tokens[idx].text:
            case "(" | "[":
                depth += 1
            case ")" | "]":
                depth -= 1
            case "," if depth == 0:
                return True
            case _:
                pass
    return False


def _is_charless_sql_trim(context: _CheckScanContext, open_idx: int, close_idx: int) -> bool:
    tokens = context.tokens
    if (from_idx := _find_trim_from_index(tokens, open_idx + 1, close_idx)) is None:
        return True

    after_from = context.stmt_start + tokens[from_idx].start + len(tokens[from_idx].text)
    close_offset = context.stmt_start + tokens[close_idx].start
    if not context.comment_masked[after_from:close_offset].strip():
        return False

    prefix_start = context.stmt_start + tokens[open_idx].start + 1
    first = open_idx + 1
    if first < from_idx and not tokens[first].quoted and tokens[first].text.upper() in _TRIM_DIRECTIONS:
        if context.comment_masked[prefix_start : context.stmt_start + tokens[first].start].strip():
            return False
        prefix_start = context.stmt_start + tokens[first].start + len(tokens[first].text)
    return not context.comment_masked[prefix_start : context.stmt_start + tokens[from_idx].start].strip()


def _find_trim_from_index(tokens: Sequence[Token], start: int, end: int) -> int | None:
    depth = 0
    case_depth = 0
    for idx in range(start, end):
        token = tokens[idx]
        if token.text in {"(", "["}:
            depth += 1
        elif token.text in {")", "]"}:
            depth -= 1
        elif depth == 0 and not token.quoted:
            upper = token.text.upper()
            if upper == "CASE":
                case_depth += 1
            elif upper == "END" and case_depth > 0:
                case_depth -= 1
            elif upper == "FROM" and case_depth == 0 and not (idx > start and consume(tokens, idx - 1, "DISTINCT")):
                return idx
    return None
