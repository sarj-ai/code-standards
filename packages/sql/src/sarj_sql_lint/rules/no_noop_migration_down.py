from __future__ import annotations

from dataclasses import dataclass
from itertools import batched
import re
from typing import TYPE_CHECKING, final, override

from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.tokenizer_core import TokenType

from sarj_sql_lint._postgres import PostgresForLint, parse_postgres
from sarj_sql_lint.rule_base import (
    SQL_WHITESPACE,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_migration_source,
    mask_sql,
    mask_sql_comments,
    redirect_to_model,
    sql_comments,
)


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sqlglot.tokenizer_core import Token


_SECTION = re.compile(r"(?:migrate:|\+(?:goose|migrate)[ \t]+)(up|down)\b", re.IGNORECASE)
_EMPTY_DO = re.compile(
    r"\bDO\s+(?:LANGUAGE\s+plpgsql\s+)?BEGIN\s*(?:(?:NULL|RETURN)\s*;\s*)*END\s*(?:;\s*)?"
    r"(?:LANGUAGE\s+plpgsql\s*)?(?:;|\Z)",
    re.IGNORECASE,
)
_DO_PREFIX = re.compile(r"\s*DO\s+(?:(LANGUAGE\s+plpgsql)\s+)?", re.IGNORECASE | re.ASCII)
_DO_LANGUAGE = re.compile(r"LANGUAGE\s+plpgsql", re.IGNORECASE | re.ASCII)
_DO_BODY_CHARACTERS = re.compile(r"[a-z;\s]*", re.IGNORECASE | re.ASCII)
_EMPTY_DO_STATEMENT_PAIRS = frozenset(
    {
        ((TokenType.NULL, ""), (TokenType.SEMICOLON, "")),
        ((TokenType.VAR, "RETURN"), (TokenType.SEMICOLON, "")),
    }
)
_TRAILING_COMMA_FOLLOWERS = frozenset({TokenType.SEMICOLON, TokenType.R_PAREN})
_NOOP_START = re.compile(r"\s*(?:(?:SELECT|SET|RESET|BEGIN|START|COMMIT|END|ROLLBACK|ABORT)\b|$)", re.IGNORECASE)
_DOWN_FILE = re.compile(r"(?:^|[._-])down\.sql$", re.IGNORECASE)
type _SqlArgument = exp.Expr | list[exp.Expr] | str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class _DownSection:
    line: int
    up: str | None
    body: str


@dataclass(frozen=True, slots=True)
class _NormalizedSql:
    source: str
    masked: str


@final
class NoNoopMigrationDown(Rule):
    id = "no-noop-migration-down"
    code = "SARJ127"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="A migration down section must perform a rollback instead of silently doing nothing.",
        rationale=(
            "An empty or SELECT 1 rollback can be recorded as successfully reverted while its schema and data "
            "changes remain installed, leaving the migration ledger inconsistent with the database."
        ),
        remediation=(
            "Implement the inverse schema/data change using guarded DDL. If reversal cannot be supported, fail "
            "explicitly with an exception instead of recording a successful no-op rollback."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks explicit dbmate, Goose and sql-migrate down sections and conventional .down.sql files; forward-only migration formats are not required to add down sections.",
            "Reports only empty bodies, literal-only SELECT statements, session settings, transaction delimiters and empty PL/pgSQL DO blocks, or combinations of these.",
            "A down section is accepted when the up section before it is itself a no-op, because there is no change to reverse.",
            "Calls, queries reading relations, dynamic SQL, malformed SQL and nonempty procedural blocks are preserved; inverse correctness is not inferred.",
            "SQL strings and comments cannot introduce a down section. Schema dumps and non-migration SQL are excluded.",
        ),
        examples={
            "literal-only-rollback": RuleExample(
                title="A successful SELECT leaves the created table installed",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001.sql": "-- migrate:up\nCREATE TABLE IF NOT EXISTS work (id UUID PRIMARY KEY);\n"
                    "-- migrate:down\nSELECT 1;\n"
                },
                focus_path="migrations/001.sql",
                expected_count=1,
                public=True,
            ),
            "inverse-schema-change": RuleExample(
                title="The rollback reverses the schema change",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001.sql": "-- migrate:up\nCREATE TABLE IF NOT EXISTS work (id UUID PRIMARY KEY);\n"
                    "-- migrate:down\nDROP TABLE IF EXISTS work;\n"
                },
                focus_path="migrations/001.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if is_dump_file(source, path) or not is_migration_source(path, source):
            return []
        findings = [
            Diagnostic(
                path,
                section.line,
                1,
                self.code,
                "Down migration contains only no-op statements; reverse the schema/data change or raise an "
                "explicit error when rollback is unsupported.",
            )
            for section in _down_sections(path, source)
            if _is_noop(section.body) and (section.up is None or not _is_noop(section.up))
        ]
        return redirect_to_model(findings, model_owned=is_generated_migration(path, source))


def _down_sections(path: Path, source: str) -> list[_DownSection]:
    lines = source.splitlines(keepends=True)
    body_lines = {
        line
        for start, end in dollar_quoted_spans(source)
        for line in range(source.count("\n", 0, start) + 1, source.count("\n", 0, max(start, end - 1)) + 2)
    }
    boundaries = [
        (comment.line, match.group(1).lower())
        for comment in sql_comments(source, mask_dollar_literals=True)
        if not comment.block
        and comment.line not in body_lines
        and not lines[comment.line - 1][: comment.column - 1].strip()
        and (match := _SECTION.match(comment.body)) is not None
    ]
    sections: list[_DownSection] = []
    up: str | None = None
    for index, (line, section) in enumerate(boundaries):
        body = "".join(lines[line : boundaries[index + 1][0] - 1 if index + 1 < len(boundaries) else None])
        if section == "up":
            up = body
        else:
            sections.append(_DownSection(line, up, body))
    if not boundaries and _DOWN_FILE.search(path.name) is not None:
        sections.append(_DownSection(1, None, source))
    return sections


def _is_noop(source: str) -> bool:
    if "\x00" in source:
        return False
    masked = mask_sql(source, mask_dollar_literals=True)
    if _DO_PREFIX.match(masked) is not None and _is_empty_do(source):
        return True
    normalized = _blank_empty_do_blocks(source, masked)
    if (
        any(_NOOP_START.match(statement) is None for statement in normalized.masked.split(";"))
        or _mask_complete_comments(normalized.source) is None
    ):
        return False
    try:
        tokens = PostgresForLint().tokenize(normalized.source)
        statements = parse_postgres(normalized.source)
    except ParseError, TokenError:
        return False
    return not _has_trailing_comma(tokens) and all(
        statement is None or _is_noop_statement(statement) for statement in statements
    )


def _blank_empty_do_blocks(source: str, masked: str) -> _NormalizedSql:
    chars: list[str] = []
    masked_chars: list[str] = []
    for match in _EMPTY_DO.finditer(masked):
        start, end = match.span()
        statement_start = masked.rfind(";", 0, start) + 1
        if masked[statement_start:start].strip(SQL_WHITESPACE) or not _is_empty_do(source[start:end]):
            continue
        if not chars:
            chars = list(source)
            masked_chars = list(masked)
        blank = ["\n" if char == "\n" else " " for char in match.group()]
        chars[start:end] = blank
        masked_chars[start:end] = blank
    if not chars:
        return _NormalizedSql(source, masked)
    return _NormalizedSql("".join(chars), "".join(masked_chars))


def _is_noop_statement(statement: exp.Expr) -> bool:
    if isinstance(statement, (exp.Set, exp.Transaction, exp.Commit, exp.Rollback)):
        return True
    arguments: Mapping[str, _SqlArgument] = statement.args
    if isinstance(statement, exp.Select):
        return _is_noop_select(arguments, statement.expressions)
    command = arguments.get("this")
    return isinstance(statement, exp.Command) and isinstance(command, str) and command.upper() == "RESET"


def _is_empty_do(source: str) -> bool:
    spans = dollar_quoted_spans(source)
    if len(spans) != 1:
        return False
    [(start, _)] = spans
    opening_end = source.index("$", start + 1) + 1
    tag = source[start:opening_end]
    closing_start = source.find(tag, opening_end)
    if closing_start < 0:
        return False
    end = closing_start + len(tag)
    masked_prefix = _mask_complete_comments(source[:start])
    masked_suffix = _mask_complete_comments(source[end:])
    if masked_prefix is None or masked_suffix is None:
        return False
    prefix = _DO_PREFIX.fullmatch(masked_prefix)
    if prefix is None:
        return False
    suffix_language = masked_suffix.strip(SQL_WHITESPACE).removesuffix(";").rstrip(SQL_WHITESPACE)
    if suffix_language and (prefix[1] or _DO_LANGUAGE.fullmatch(suffix_language) is None):
        return False
    try:
        statements = parse_postgres(source)
    except ParseError, TokenError:
        return False
    return (
        bool(statements)
        and isinstance(statements[0], exp.Command)
        and all(isinstance(statement, exp.Semicolon) for statement in statements[1:])
        and _is_empty_block(source[opening_end:closing_start])
    )


def _mask_complete_comments(source: str) -> str | None:
    next_statement = "\n;"
    masked = mask_sql_comments(source + next_statement)
    return masked.removesuffix(next_statement) if masked.endswith(next_statement) else None


def _is_empty_block(body: str) -> bool:
    masked = _mask_complete_comments(body)
    if masked is None or _DO_BODY_CHARACTERS.fullmatch(masked) is None:
        return False
    try:
        tokens = PostgresForLint().tokenize(body)
    except TokenError:
        return False
    if tokens and tokens[-1].token_type is TokenType.SEMICOLON:
        tokens = tokens[:-1]
    if not tokens or tokens[0].token_type is not TokenType.BEGIN or tokens[-1].token_type is not TokenType.END:
        return False
    body_tokens = [
        (token.token_type, token.text.upper() if token.token_type is TokenType.VAR else "") for token in tokens[1:-1]
    ]
    return all(pair in _EMPTY_DO_STATEMENT_PAIRS for pair in batched(body_tokens, 2, strict=False))


def _has_trailing_comma(tokens: Sequence[Token]) -> bool:
    for index, token in enumerate(tokens):
        if token.token_type is not TokenType.COMMA:
            continue
        if index + 1 >= len(tokens) or tokens[index + 1].token_type in _TRAILING_COMMA_FOLLOWERS:
            return True
    return False


def _is_noop_select(arguments: Mapping[str, _SqlArgument], expressions: Sequence[exp.Expr]) -> bool:
    if any(value for name, value in arguments.items() if name != "expressions"):
        return False
    return bool(expressions) and all(_is_literal(item) for item in expressions)


def _is_literal(expression: exp.Expr) -> bool:
    if isinstance(expression, (exp.Literal, exp.Boolean, exp.Null)):
        return True
    if isinstance(expression, (exp.Alias, exp.Paren, exp.Neg)):
        arguments: Mapping[str, _SqlArgument] = expression.args
        inner = arguments.get("this")
        return isinstance(inner, exp.Expr) and _is_literal(inner)
    return False
