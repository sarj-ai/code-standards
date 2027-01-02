from collections import defaultdict
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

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
    in_dbmate_down_section,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    source_location,
)
from sarj_sql_lint.rules._column_contracts import child, column_key, unparenthesize
from sarj_sql_lint.rules._constraint_analysis import (
    Token,
    consume,
    identifier,
    matching_paren,
    sequence,
    tokenize,
)
from sarj_sql_lint.rules._migration_sections import (
    blank_dollar_spans,
    forward_sections,
    goose_directives,
    is_applicable_postgres_migration,
    statement_spans,
)
from sarj_sql_lint.rules._schema_invariants import unwrap_cast_and_parens


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from pathlib import Path


_FAST_TYPE = re.compile(r"\b(?:numeric|decimal|real|double\s+precision|float4|float8|float)\b", re.IGNORECASE)
_FAST_CHECK = re.compile(r"\bcheck\b", re.IGNORECASE)
_DOWN_FILE_RE = re.compile(r"\.down\.sql$", re.IGNORECASE)
_EXCLUDED_PARTS = frozenset(
    {"test", "tests", "testing", "__tests__", "fixtures", "__fixtures__", "testdata", "generated"}
)
_TABLE_PREFIXES = frozenset({"GLOBAL", "LOCAL", "TEMP", "TEMPORARY", "UNLOGGED"})
_CONSTRAINT_STARTERS = frozenset({"CONSTRAINT", "PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "LIKE"})
_NAN_STRINGS = frozenset({"nan"})
_POS_INF_STRINGS = frozenset({"infinity", "+infinity", "inf", "+inf"})
_NEG_INF_STRINGS = frozenset({"-infinity", "-inf"})
_NON_FINITE_STRINGS = _NAN_STRINGS | _POS_INF_STRINGS | _NEG_INF_STRINGS
_MAX_FLOAT4_PRECISION = 24
_MIN_QUOTED_IDENTIFIER_LEN = 2


@dataclass(frozen=True, slots=True)
class _TokenRange:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class _NanTypeInfo:
    label: str
    allows_infinity: bool


@dataclass(frozen=True, slots=True)
class _ParsedCheck:
    offset: int
    expression: exp.Expr


@dataclass(frozen=True, slots=True)
class _AlterHeader:
    table_key: tuple[str, ...]
    cursor: int


@dataclass(frozen=True, slots=True)
class _CheckFinding:
    offset: int
    columns: tuple[str, ...]
    type_info: _NanTypeInfo


@dataclass(frozen=True, slots=True)
class _ColumnFacts:
    vulnerable_lower: bool = False
    guards_nan: bool = False
    unknown_ref: bool = False
    upper_partners: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _EvaluatedCheck:
    check: _ParsedCheck
    facts_by_column: Mapping[str, _ColumnFacts]


@dataclass(slots=True)
class _TableModel:
    nan_columns: dict[str, _NanTypeInfo]
    non_nan_columns: set[str]
    not_null_columns: set[str]
    checks: list[_ParsedCheck]


@dataclass(frozen=True, slots=True)
class _ColumnContext:
    nan_columns: Mapping[str, _NanTypeInfo]
    non_nan_columns: Collection[str]
    not_null_columns: Collection[str]


@final
class NoNanVulnerableNumericCheck(Rule):
    id = "no-nan-vulnerable-numeric-check"
    code = "SARJ154"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Guard PostgreSQL NUMERIC/REAL/DOUBLE PRECISION lower-bound CHECK constraints against NaN.",
        rationale=(
            "In PostgreSQL total ordering, 'NaN' sorts greater than all finite numbers (and greater than 'Infinity'). "
            "A lower-bound CHECK constraint such as CHECK (amount >= 0) or an ordering CHECK such as "
            "CHECK (min_val <= max_val) on NUMERIC, DECIMAL, REAL, or DOUBLE PRECISION columns silently accepts 'NaN' "
            "(and 'Infinity' on floating-point or unbounded NUMERIC columns)."
        ),
        remediation=(
            "Add a finite upper bound (for example, CHECK (amount >= 0 AND amount <= 1000000)), "
            "bound floating-point/unbounded NUMERIC columns below 'Infinity' (col < 'Infinity'::double precision), "
            "or explicitly reject 'NaN' (col <> 'NaN'::numeric)."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks CREATE TABLE, ALTER TABLE (ADD COLUMN / ADD CONSTRAINT / ALTER COLUMN TYPE / SET NOT NULL / "
                "DROP COLUMN / RENAME), CREATE DOMAIN, and ALTER DOMAIN CHECK constraints in forward sections of "
                "authored PostgreSQL migrations; dumps, generated migrations, rollback sections (-- migrate:down, "
                "-- +goose Down, *.down.sql), test/fixture directories, non-PostgreSQL dialects, dollar-quoted bodies, "
                "and COPY FROM STDIN payloads are excluded."
            ),
            (
                "Covers scalar NUMERIC, DECIMAL, REAL, FLOAT4, DOUBLE PRECISION, FLOAT8, and FLOAT columns; integer, "
                "serial, array, and user-defined domain types are excluded. Unrecognized or complex CHECK expressions "
                "referencing a column cause abstention to avoid false positives."
            ),
            (
                "A table-level or sibling CHECK in the same migration with a finite upper bound, BETWEEN with a finite "
                "upper bound, < 'Infinity', explicit <> 'NaN' / IS DISTINCT FROM 'NaN' / NOT (col = 'NaN'), or "
                "comparison <= a NOT NULL already-bounded or integer column satisfies the guard."
            ),
        ),
        examples={
            "unbounded-numeric-lower-check": RuleExample(
                title="Lower-bound-only CHECK on NUMERIC accepts 'NaN'",
                outcome=ExampleOutcome.MATCH,
                scenario="numeric-nan-check",
                files={
                    "migrations/001_billing.sql": (
                        "CREATE TABLE charges (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  amount_usd NUMERIC(10, 2) NOT NULL CHECK (amount_usd >= 0)\n"
                        ");\n"
                    )
                },
                focus_path="migrations/001_billing.sql",
                expected_count=1,
                public=True,
            ),
            "guarded-numeric-check": RuleExample(
                title="Rejecting 'NaN' or adding a finite upper bound blocks 'NaN'",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="numeric-nan-check",
                files={
                    "migrations/001_billing.sql": (
                        "CREATE TABLE charges (\n"
                        "  id UUID PRIMARY KEY,\n"
                        "  amount_usd NUMERIC(10, 2) NOT NULL CHECK (amount_usd >= 0 AND amount_usd <> 'NaN'::numeric)\n"
                        ");\n"
                    )
                },
                focus_path="migrations/001_billing.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if (
            _FAST_TYPE.search(source) is None
            or _FAST_CHECK.search(source) is None
            or not _EXCLUDED_PARTS.isdisjoint(part.casefold() for part in path.parts)
            or _DOWN_FILE_RE.search(path.name) is not None
            or path.name.lower().endswith(".generated.sql")
        ):
            return []

        bom_offset = 1 if source.startswith("\ufeff") else 0
        body = mask_copy_input(source[bom_offset:])
        goose_marks = goose_directives(body)
        if not is_applicable_postgres_migration(path, body, has_goose=bool(goose_marks)):
            return []

        findings: list[Diagnostic] = []
        for section in forward_sections(body, goose_marks):
            if _FAST_TYPE.search(section.text) is None or _FAST_CHECK.search(section.text) is None:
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
                        message=_format_message(hit),
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings


def _format_message(hit: _CheckFinding) -> str:
    cols = ", ".join(f"`{col}`" for col in hit.columns)
    guard_col = hit.columns[-1]
    cast_type = hit.type_info.label.lower() if hit.type_info.allows_infinity else "numeric"
    if hit.type_info.allows_infinity:
        if len(hit.columns) > 1:
            return (
                f"PostgreSQL `{hit.type_info.label}` permits `'NaN'` and `'Infinity'`, which sort greater than "
                f"all finite numbers and pass this CHECK constraint on {cols}; add finite upper bounds "
                f"(for example, `< 'Infinity'::{cast_type}`) or reject `'NaN'` on each column."
            )
        return (
            f"PostgreSQL `{hit.type_info.label}` permits `'NaN'` and `'Infinity'`, which sort greater than "
            f"all finite numbers and pass this CHECK constraint on {cols}; add a finite upper bound "
            f"(or `{guard_col} < 'Infinity'::{cast_type}`) or reject `'NaN'` explicitly."
        )
    if len(hit.columns) > 1:
        return (
            f"PostgreSQL `{hit.type_info.label}` permits `'NaN'`, which sorts greater than all finite numbers "
            f"and passes this CHECK constraint on {cols}; add upper bounds or reject `'NaN'` on each column "
            f"(for example, `{guard_col} <> 'NaN'::numeric`)."
        )
    return (
        f"PostgreSQL `{hit.type_info.label}` permits `'NaN'`, which sorts greater than all finite numbers "
        f"and passes this CHECK constraint on {cols}; add an upper bound or `{guard_col} <> 'NaN'::numeric`."
    )


def _scan_section(section_text: str) -> list[_CheckFinding]:
    masked = blank_dollar_spans(section_text, mask_sql_literals_and_comments(section_text, mask_dollar_literals=True))
    comment_masked = mask_sql_comments(section_text)
    tables: dict[tuple[str, ...], _TableModel] = {}
    domains: dict[tuple[str, ...], _TableModel] = {}

    for stmt in statement_spans(masked):
        tokens = tokenize(masked[stmt.start : stmt.end])
        if not tokens:
            continue
        if consume(tokens, 0, "CREATE"):
            _collect_create(tokens, stmt.start, comment_masked, tables, domains)
        elif consume(tokens, 0, "ALTER"):
            _collect_alter(tokens, stmt.start, comment_masked, tables, domains)

    findings: list[_CheckFinding] = []
    for model in (*tables.values(), *domains.values()):
        if model.nan_columns and model.checks:
            findings.extend(_evaluate_table(model))
    findings.sort(key=lambda item: item.offset)
    return findings


def _canonical_relation_key(raw_key: tuple[str, ...]) -> tuple[str, ...]:
    return ("public", raw_key[0]) if len(raw_key) == 1 else raw_key


def _new_table_model() -> _TableModel:
    return _TableModel(nan_columns={}, non_nan_columns=set(), not_null_columns=set(), checks=[])


def _collect_create(
    tokens: Sequence[Token],
    stmt_start: int,
    comment_masked: str,
    tables: dict[tuple[str, ...], _TableModel],
    domains: dict[tuple[str, ...], _TableModel],
) -> None:
    if consume(tokens, 1, "DOMAIN"):
        _collect_create_domain(tokens, stmt_start, comment_masked, domains)
        return
    cursor = 1
    while cursor < len(tokens) and not tokens[cursor].quoted and tokens[cursor].text.upper() in _TABLE_PREFIXES:
        cursor += 1
    if not consume(tokens, cursor, "TABLE"):
        return
    cursor += 1
    if sequence(tokens, cursor, ("IF", "NOT", "EXISTS")):
        cursor += 3
    if (
        (parsed := identifier(tokens, cursor)) is None
        or parsed[1] >= len(tokens)
        or tokens[parsed[1]].text != "("
        or (close_idx := matching_paren(tokens, parsed[1])) is None
    ):
        return

    raw_key, open_idx = parsed
    model = tables.setdefault(_canonical_relation_key(raw_key), _new_table_model())
    for item in _split_commas(tokens, open_idx + 1, close_idx):
        if item.start >= item.end:
            continue
        _record_table_item(tokens, item, model)
        model.checks.extend(_extract_checks(tokens, item.start, item.end, stmt_start, comment_masked))


def _record_table_item(tokens: Sequence[Token], item: _TokenRange, model: _TableModel) -> None:
    if _is_table_constraint(tokens, item.start, item.end):
        _record_table_primary_key(tokens, item.start, item.end, model)
        return
    _record_column_definition(tokens, item.start, item.end, model)


def _is_table_constraint(tokens: Sequence[Token], start: int, end: int) -> bool:
    first = tokens[start]
    if first.quoted:
        return False
    upper = first.text.upper()
    if upper in _CONSTRAINT_STARTERS:
        return True
    return (
        upper == "EXCLUDE"
        and start + 1 < end
        and (consume(tokens, start + 1, "USING") or tokens[start + 1].text == "(")
    )


def _record_table_primary_key(tokens: Sequence[Token], start: int, end: int, model: _TableModel) -> None:
    idx = start
    if consume(tokens, idx, "CONSTRAINT"):
        idx += 2
    if (
        not sequence(tokens, idx, ("PRIMARY", "KEY"))
        or idx + 2 >= end
        or tokens[idx + 2].text != "("
        or (close := matching_paren(tokens, idx + 2)) is None
        or close >= end
    ):
        return
    for col_range in _split_commas(tokens, idx + 3, close):
        if col_range.start < col_range.end:
            model.not_null_columns.add(normalize_sql_identifier(tokens[col_range.start].text))


def _record_column_definition(tokens: Sequence[Token], col_idx: int, end: int, model: _TableModel) -> None:
    col_name = normalize_sql_identifier(tokens[col_idx].text)
    if (type_info := _parse_nan_type(tokens, col_idx + 1)) is not None:
        model.nan_columns[col_name] = type_info
        model.non_nan_columns.discard(col_name)
    else:
        model.nan_columns.pop(col_name, None)
        model.non_nan_columns.add(col_name)
    if _has_inline_not_null(tokens, col_idx + 1, end):
        model.not_null_columns.add(col_name)


def _has_inline_not_null(tokens: Sequence[Token], start: int, end: int) -> bool:
    depth = 0
    for idx in range(start, end):
        match tokens[idx].text:
            case "(" | "[":
                depth += 1
            case ")" | "]":
                depth -= 1
            case _ if depth == 0 and (
                sequence(tokens, idx, ("NOT", "NULL")) or sequence(tokens, idx, ("PRIMARY", "KEY"))
            ):
                return True
            case _:
                pass
    return False


def _collect_create_domain(
    tokens: Sequence[Token],
    stmt_start: int,
    comment_masked: str,
    domains: dict[tuple[str, ...], _TableModel],
) -> None:
    if (parsed := identifier(tokens, 2)) is None:
        return
    raw_key, cursor = parsed
    if consume(tokens, cursor, "AS"):
        cursor += 1
    if (type_info := _parse_nan_type(tokens, cursor)) is None:
        return
    model = domains.setdefault(_canonical_relation_key(raw_key), _new_table_model())
    model.nan_columns["value"] = type_info
    if _has_inline_not_null(tokens, cursor, len(tokens)):
        model.not_null_columns.add("value")
    model.checks.extend(_extract_checks(tokens, cursor, len(tokens), stmt_start, comment_masked))


def _collect_alter(
    tokens: Sequence[Token],
    stmt_start: int,
    comment_masked: str,
    tables: dict[tuple[str, ...], _TableModel],
    domains: Mapping[tuple[str, ...], _TableModel],
) -> None:
    if consume(tokens, 1, "DOMAIN"):
        _collect_alter_domain(tokens, stmt_start, comment_masked, domains)
        return
    if (header := _parse_alter_table_header(tokens)) is None:
        return
    model = tables.setdefault(header.table_key, _new_table_model())
    for action in _split_commas(tokens, header.cursor, len(tokens)):
        _collect_alter_action(
            tokens,
            action,
            header.table_key,
            stmt_start=stmt_start,
            comment_masked=comment_masked,
            model=model,
            tables=tables,
        )


def _collect_alter_domain(
    tokens: Sequence[Token],
    stmt_start: int,
    comment_masked: str,
    domains: Mapping[tuple[str, ...], _TableModel],
) -> None:
    if (parsed := identifier(tokens, 2)) is None:
        return
    raw_key, cursor = parsed
    if (model := domains.get(_canonical_relation_key(raw_key))) is None:
        return
    if consume(tokens, cursor, "ADD"):
        model.checks.extend(_extract_checks(tokens, cursor + 1, len(tokens), stmt_start, comment_masked))


def _parse_alter_table_header(tokens: Sequence[Token]) -> _AlterHeader | None:
    if not consume(tokens, 1, "TABLE"):
        return None
    cursor = 2
    if sequence(tokens, cursor, ("IF", "EXISTS")):
        cursor += 2
    if consume(tokens, cursor, "ONLY"):
        cursor += 1
    if (parsed := identifier(tokens, cursor)) is None:
        return None
    raw_key, cursor = parsed
    if cursor < len(tokens) and tokens[cursor].text == "*":
        cursor += 1
    return _AlterHeader(_canonical_relation_key(raw_key), cursor)


def _collect_alter_action(
    tokens: Sequence[Token],
    action: _TokenRange,
    table_key: tuple[str, ...],
    *,
    stmt_start: int,
    comment_masked: str,
    model: _TableModel,
    tables: dict[tuple[str, ...], _TableModel],
) -> None:
    if action.start >= action.end:
        return
    if consume(tokens, action.start, "ADD"):
        _collect_alter_add(tokens, action, stmt_start, comment_masked, model)
    elif consume(tokens, action.start, "ALTER"):
        _collect_alter_column(tokens, action, model)
    elif consume(tokens, action.start, "DROP"):
        _collect_alter_drop(tokens, action, model)
    elif consume(tokens, action.start, "RENAME"):
        _collect_alter_rename(tokens, action, table_key, model, tables)


def _collect_alter_add(
    tokens: Sequence[Token],
    action: _TokenRange,
    stmt_start: int,
    comment_masked: str,
    model: _TableModel,
) -> None:
    idx = action.start + 1
    if consume(tokens, idx, "CONSTRAINT") or consume(tokens, idx, "CHECK") or sequence(tokens, idx, ("PRIMARY", "KEY")):
        _record_table_primary_key(tokens, idx, action.end, model)
        model.checks.extend(_extract_checks(tokens, idx, action.end, stmt_start, comment_masked))
        return
    explicit_column = consume(tokens, idx, "COLUMN")
    if explicit_column:
        idx += 1
    if sequence(tokens, idx, ("IF", "NOT", "EXISTS")):
        idx += 3
    if idx >= action.end:
        return
    if explicit_column or not _is_table_constraint(tokens, idx, action.end):
        _record_column_definition(tokens, idx, action.end, model)
    model.checks.extend(_extract_checks(tokens, idx, action.end, stmt_start, comment_masked))


def _collect_alter_column(tokens: Sequence[Token], action: _TokenRange, model: _TableModel) -> None:
    idx = action.start + 1
    if consume(tokens, idx, "COLUMN"):
        idx += 1
    if idx >= action.end:
        return
    col_name = normalize_sql_identifier(tokens[idx].text)
    idx += 1
    if sequence(tokens, idx, ("SET", "NOT", "NULL")):
        model.not_null_columns.add(col_name)
    elif sequence(tokens, idx, ("DROP", "NOT", "NULL")):
        model.not_null_columns.discard(col_name)
    elif sequence(tokens, idx, ("SET", "DATA", "TYPE")) or consume(tokens, idx, "TYPE"):
        type_idx = idx + 3 if consume(tokens, idx, "SET") else idx + 1
        if (type_info := _parse_nan_type(tokens, type_idx)) is not None:
            model.nan_columns[col_name] = type_info
            model.non_nan_columns.discard(col_name)
        else:
            model.nan_columns.pop(col_name, None)
            model.non_nan_columns.add(col_name)


def _collect_alter_drop(tokens: Sequence[Token], action: _TokenRange, model: _TableModel) -> None:
    idx = action.start + 1
    if not consume(tokens, idx, "COLUMN"):
        return
    idx += 1
    if sequence(tokens, idx, ("IF", "EXISTS")):
        idx += 2
    if idx >= action.end:
        return
    col_name = normalize_sql_identifier(tokens[idx].text)
    model.nan_columns.pop(col_name, None)
    model.non_nan_columns.discard(col_name)
    model.not_null_columns.discard(col_name)


def _collect_alter_rename(
    tokens: Sequence[Token],
    action: _TokenRange,
    table_key: tuple[str, ...],
    model: _TableModel,
    tables: dict[tuple[str, ...], _TableModel],
) -> None:
    idx = action.start + 1
    if consume(tokens, idx, "TO"):
        if (parsed := identifier(tokens, idx + 1)) is not None and table_key:
            tables.pop(table_key, None)
            tables[*table_key[:-1], *parsed[0]] = model
        return
    if consume(tokens, idx, "COLUMN"):
        idx += 1
    if idx + 2 < action.end and consume(tokens, idx + 1, "TO"):
        _rename_column_in_model(
            model,
            old_col=normalize_sql_identifier(tokens[idx].text),
            new_col=normalize_sql_identifier(tokens[idx + 2].text),
        )


def _rename_column_in_model(model: _TableModel, *, old_col: str, new_col: str) -> None:
    if old_col in model.nan_columns:
        model.nan_columns[new_col] = model.nan_columns.pop(old_col)
    if old_col in model.non_nan_columns:
        model.non_nan_columns.discard(old_col)
        model.non_nan_columns.add(new_col)
    if old_col in model.not_null_columns:
        model.not_null_columns.discard(old_col)
        model.not_null_columns.add(new_col)
    is_quoted = len(new_col) >= _MIN_QUOTED_IDENTIFIER_LEN and new_col.startswith('"') and new_col.endswith('"')
    raw_name = new_col[1:-1].replace('""', '"') if is_quoted else new_col
    for check in model.checks:
        for col_node in check.expression.find_all(exp.Column):
            if not col_node.table and column_key(col_node) == old_col:
                col_node.set("this", exp.Identifier(this=raw_name, quoted=is_quoted))


def _parse_nan_type(tokens: Sequence[Token], start: int) -> _NanTypeInfo | None:
    if start >= len(tokens):
        return None
    idx = start
    if (
        idx + 2 < len(tokens)
        and tokens[idx + 1].text == "."
        and normalize_sql_identifier(tokens[idx].text) == "pg_catalog"
    ):
        idx += 2
    name = normalize_sql_identifier(tokens[idx].text)
    if name in {"numeric", "decimal"}:
        return _parse_numeric_type(tokens, idx)
    if name == "double" and consume(tokens, idx + 1, "PRECISION"):
        return None if _is_array_suffix(tokens, idx + 2) else _NanTypeInfo("DOUBLE PRECISION", allows_infinity=True)
    if name in {"real", "float4", "float8", "float"}:
        return _parse_float_type(tokens, idx, name)
    return None


def _parse_float_type(tokens: Sequence[Token], idx: int, name: str) -> _NanTypeInfo | None:
    nxt = idx + 1
    label = "DOUBLE PRECISION" if name in {"float8", "float"} else "REAL"
    if name == "float" and nxt < len(tokens) and tokens[nxt].text == "(":
        if (close := matching_paren(tokens, nxt)) is None:
            return None
        precision_text = "".join(tok.text for tok in tokens[nxt + 1 : close])
        if precision_text.isdecimal() and int(precision_text) <= _MAX_FLOAT4_PRECISION:
            label = "REAL"
        nxt = close + 1
    if _is_array_suffix(tokens, nxt):
        return None
    return _NanTypeInfo(label, allows_infinity=True)


def _parse_numeric_type(tokens: Sequence[Token], idx: int) -> _NanTypeInfo | None:
    nxt = idx + 1
    has_precision = False
    if nxt < len(tokens) and tokens[nxt].text == "(":
        if (close := matching_paren(tokens, nxt)) is None:
            return None
        has_precision = True
        nxt = close + 1
    if _is_array_suffix(tokens, nxt):
        return None
    return _NanTypeInfo("NUMERIC(p, s)" if has_precision else "NUMERIC", allows_infinity=not has_precision)


def _is_array_suffix(tokens: Sequence[Token], idx: int) -> bool:
    return idx < len(tokens) and (tokens[idx].text == "[" or consume(tokens, idx, "ARRAY"))


def _split_commas(tokens: Sequence[Token], start: int, end: int) -> list[_TokenRange]:
    items: list[_TokenRange] = []
    cur = start
    depth = 0
    for idx in range(start, end):
        match tokens[idx].text:
            case "(" | "[":
                depth += 1
            case ")" | "]":
                depth -= 1
            case "," if depth == 0:
                items.append(_TokenRange(cur, idx))
                cur = idx + 1
            case _:
                pass
    if cur < end:
        items.append(_TokenRange(cur, end))
    return items


def _extract_checks(
    tokens: Sequence[Token],
    start: int,
    end: int,
    stmt_start: int,
    comment_masked: str,
) -> list[_ParsedCheck]:
    checks: list[_ParsedCheck] = []
    idx = start
    while idx < end:
        if (
            consume(tokens, idx, "CHECK")
            and idx + 1 < end
            and tokens[idx + 1].text == "("
            and (idx == start or tokens[idx - 1].text != ".")
        ):
            if (close := matching_paren(tokens, idx + 1)) is None or close >= end:
                return checks
            expr_text = comment_masked[
                stmt_start + tokens[idx + 1].start + 1 : stmt_start + tokens[close].start
            ].strip()
            if expr_text and (parsed := _parse_check_expr(expr_text)) is not None:
                checks.append(_ParsedCheck(stmt_start + tokens[idx].start, parsed))
            idx = close + 1
            continue
        idx += 1
    return checks


def _parse_check_expr(expr_text: str) -> exp.Expr | None:
    try:
        return sqlglot.parse_one(expr_text, read="postgres", max_nodes=256)
    except SqlglotError, RecursionError:
        return None


def _evaluate_table(model: _TableModel) -> list[_CheckFinding]:
    not_null = set(model.not_null_columns)
    for check in model.checks:
        not_null.update(_extract_check_not_null_columns(check.expression))
    col_ctx = _ColumnContext(model.nan_columns, model.non_nan_columns, not_null)

    per_check: list[_EvaluatedCheck] = []
    guarded_nan: set[str] = set(model.non_nan_columns)
    unknown_cols: set[str] = set()
    upper_links: dict[str, set[str]] = {col: set() for col in model.nan_columns}

    for check in model.checks:
        col_facts = {col: _analyze_check_for_column(check.expression, col, col_ctx) for col in model.nan_columns}
        _merge_table_facts(col_facts, guarded_nan, unknown_cols, upper_links)
        per_check.append(_EvaluatedCheck(check, col_facts))

    _propagate_upper_guards(guarded_nan, upper_links)
    return _collect_vulnerable_findings(model.nan_columns, per_check, guarded_nan, unknown_cols)


def _extract_check_not_null_columns(expr: exp.Expr) -> set[str]:
    result: set[str] = set()
    for conjunct in _flatten_and(unparenthesize(expr)):
        match conjunct:
            case exp.Not():
                if (
                    (inner := child(conjunct, "this")) is not None
                    and _is_simple_is_null(unparenthesize(inner))
                    and (lhs := child(unparenthesize(inner), "this")) is not None
                    and (col := _bare_column(lhs))
                ):
                    result.add(col)
            case exp.Is() if bool(conjunct.args.get("negate")) and isinstance(child(conjunct, "expression"), exp.Null):
                if (lhs := child(conjunct, "this")) is not None and (col := _bare_column(lhs)):
                    result.add(col)
            case _:
                pass
    return result


def _merge_table_facts(
    col_facts: Mapping[str, _ColumnFacts],
    guarded_nan: set[str],
    unknown_cols: set[str],
    upper_links: Mapping[str, set[str]],
) -> None:
    for col, facts in col_facts.items():
        if facts.guards_nan:
            guarded_nan.add(col)
        if facts.unknown_ref:
            unknown_cols.add(col)
        if facts.upper_partners:
            upper_links[col].update(facts.upper_partners)


def _propagate_upper_guards(guarded_nan: set[str], upper_links: Mapping[str, set[str]]) -> None:
    changed = True
    while changed:
        changed = False
        for col, partners in upper_links.items():
            if col not in guarded_nan and not partners.isdisjoint(guarded_nan):
                guarded_nan.add(col)
                changed = True


def _collect_vulnerable_findings(
    nan_columns: Mapping[str, _NanTypeInfo],
    per_check: Sequence[_EvaluatedCheck],
    guarded_nan: Collection[str],
    unknown_cols: Collection[str],
) -> list[_CheckFinding]:
    findings: list[_CheckFinding] = []
    for item in per_check:
        by_type: defaultdict[_NanTypeInfo, list[str]] = defaultdict(list)
        for col, type_info in nan_columns.items():
            if item.facts_by_column[col].vulnerable_lower and col not in guarded_nan and col not in unknown_cols:
                by_type[type_info].append(col)
        for type_info, cols in by_type.items():
            findings.append(_CheckFinding(item.check.offset, tuple(cols), type_info))
    return findings


def _analyze_check_for_column(expr: exp.Expr, target: str, ctx: _ColumnContext) -> _ColumnFacts:
    expr = unparenthesize(expr)
    if isinstance(expr, exp.Or):
        return _analyze_or_branches(expr, target, ctx)

    vulnerable = False
    guards = False
    unknown = False
    partners: set[str] = set()
    for conjunct in _flatten_and(expr):
        if not _references_column(conjunct, target):
            continue
        c_facts = _analyze_conjunct(conjunct, target, ctx)
        vulnerable = vulnerable or c_facts.vulnerable_lower
        guards = guards or c_facts.guards_nan
        unknown = unknown or c_facts.unknown_ref
        partners.update(c_facts.upper_partners)
    return _ColumnFacts(vulnerable, guards, unknown, frozenset(partners))


def _analyze_or_branches(expr: exp.Or, target: str, ctx: _ColumnContext) -> _ColumnFacts:
    branches = _flatten_or(expr)
    null_branches = [branch for branch in branches if _is_simple_is_null(branch)]
    non_null = [branch for branch in branches if not _is_simple_is_null(branch)]
    if len(non_null) == 1:
        sub = _analyze_check_for_column(non_null[0], target, ctx)
        nulls_safe = all(_is_safe_null_branch(branch, target, ctx.not_null_columns) for branch in null_branches)
        return _ColumnFacts(
            vulnerable_lower=sub.vulnerable_lower,
            guards_nan=sub.guards_nan and nulls_safe,
            unknown_ref=sub.unknown_ref,
            upper_partners=sub.upper_partners if nulls_safe else frozenset(),
        )
    if any(_references_column(branch, target) for branch in non_null):
        return _ColumnFacts(unknown_ref=True)
    return _ColumnFacts()


def _is_safe_null_branch(branch: exp.Expr, target: str, not_null_columns: Collection[str]) -> bool:
    inner = unparenthesize(branch)
    if not isinstance(inner, exp.Is) or not isinstance(child(inner, "expression"), exp.Null):
        return False
    lhs = child(inner, "this")
    col = _bare_column(lhs) if lhs is not None else None
    return col == target or (col is not None and col in not_null_columns)


def _analyze_conjunct(conjunct: exp.Expr, target: str, ctx: _ColumnContext) -> _ColumnFacts:
    match conjunct:
        case exp.Is() if isinstance(child(conjunct, "expression"), exp.Null):
            return _ColumnFacts()
        case exp.Between():
            return _analyze_between(conjunct, target, ctx)
        case exp.GT() | exp.GTE() | exp.LT() | exp.LTE():
            return _analyze_comparison(conjunct, target, ctx)
        case exp.NEQ() | exp.NullSafeNEQ():
            return _analyze_neq(conjunct, target)
        case exp.EQ():
            return _analyze_eq(conjunct, target)
        case exp.In():
            return _analyze_in(conjunct, target)
        case exp.Not():
            return _analyze_not(conjunct, target)
        case _:
            return _ColumnFacts(unknown_ref=True)


def _analyze_between(conjunct: exp.Between, target: str, ctx: _ColumnContext) -> _ColumnFacts:
    this_expr = child(conjunct, "this")
    low_expr = child(conjunct, "low")
    high_expr = child(conjunct, "high")
    if bool(conjunct.args.get("symmetric")):
        return _analyze_symmetric_between(this_expr, low_expr, high_expr, target)
    if _is_target_col(this_expr, target):
        low_col = _bare_column(low_expr) if low_expr is not None else None
        high_col = _bare_column(high_expr) if high_expr is not None else None
        high_facts = _analyze_as_lower(high_expr, high_col, target, is_strict=False, ctx=ctx)
        if high_facts.guards_nan:
            return _ColumnFacts(guards_nan=True)
        low_facts = _analyze_as_upper(low_expr, low_col, target)
        return _ColumnFacts(
            vulnerable_lower=low_facts.vulnerable_lower or high_facts.vulnerable_lower,
            guards_nan=False,
            unknown_ref=low_facts.unknown_ref or high_facts.unknown_ref,
            upper_partners=high_facts.upper_partners,
        )
    this_col = _bare_column(this_expr) if this_expr is not None else None
    if (
        _is_target_col(high_expr, target)
        and not _references_column_opt(low_expr, target)
        and not _references_column_opt(this_expr, target)
    ):
        return _analyze_as_upper(this_expr, this_col, target)
    if (
        _is_target_col(low_expr, target)
        and not _references_column_opt(high_expr, target)
        and not _references_column_opt(this_expr, target)
    ):
        return _analyze_as_lower(this_expr, this_col, target, is_strict=False, ctx=ctx)
    return _ColumnFacts(unknown_ref=True)


def _analyze_symmetric_between(
    this_expr: exp.Expr | None,
    low_expr: exp.Expr | None,
    high_expr: exp.Expr | None,
    target: str,
) -> _ColumnFacts:
    if not _is_target_col(this_expr, target):
        return _ColumnFacts(unknown_ref=True)
    if _is_finite_literal(high_expr) and _is_finite_literal(low_expr):
        return _ColumnFacts(guards_nan=True)
    if _is_nan_literal(high_expr) or _is_nan_literal(low_expr):
        return _ColumnFacts(vulnerable_lower=True)
    return _ColumnFacts(unknown_ref=True)


def _references_column_opt(expr: exp.Expr | None, target: str) -> bool:
    return expr is not None and _references_column(expr, target)


def _analyze_in(conjunct: exp.In, target: str) -> _ColumnFacts:
    items = _list_children(conjunct, "expressions")
    if _is_target_col(child(conjunct, "this"), target) and items and all(_is_finite_literal(item) for item in items):
        return _ColumnFacts(guards_nan=True)
    return _ColumnFacts(unknown_ref=True)


def _analyze_comparison(node: exp.Binary, target: str, ctx: _ColumnContext) -> _ColumnFacts:
    left_expr = child(node, "this")
    right_expr = child(node, "expression")
    is_strict = isinstance(node, (exp.GT, exp.LT))
    if isinstance(node, (exp.GT, exp.GTE)):
        low_expr, high_expr = right_expr, left_expr
    else:
        low_expr, high_expr = left_expr, right_expr

    low_col = _bare_column(low_expr) if low_expr is not None else None
    high_col = _bare_column(high_expr) if high_expr is not None else None
    if high_col == target:
        return _analyze_as_upper(low_expr, low_col, target)
    if low_col == target:
        return _analyze_as_lower(high_expr, high_col, target, is_strict=is_strict, ctx=ctx)
    return _ColumnFacts(unknown_ref=True)


def _analyze_as_upper(low_expr: exp.Expr | None, low_col: str | None, target: str) -> _ColumnFacts:
    if _is_finite_literal(low_expr) or _is_neg_inf_literal(low_expr) or (low_col is not None and low_col != target):
        return _ColumnFacts(vulnerable_lower=True)
    return _ColumnFacts(unknown_ref=True)


def _analyze_as_lower(
    high_expr: exp.Expr | None,
    high_col: str | None,
    target: str,
    *,
    is_strict: bool,
    ctx: _ColumnContext,
) -> _ColumnFacts:
    if _is_finite_literal(high_expr) or _is_pos_inf_literal(high_expr) or (is_strict and _is_nan_literal(high_expr)):
        return _ColumnFacts(guards_nan=True)
    if not is_strict and _is_nan_literal(high_expr):
        return _ColumnFacts(vulnerable_lower=True)
    if high_col is not None and high_col != target:
        partner_not_null = high_col in ctx.not_null_columns
        if partner_not_null and (is_strict or high_col in ctx.non_nan_columns):
            return _ColumnFacts(guards_nan=True)
        if high_col in ctx.nan_columns:
            partners: frozenset[str] = frozenset({high_col}) if partner_not_null else frozenset()
            return _ColumnFacts(vulnerable_lower=not is_strict, upper_partners=partners)
        return _ColumnFacts()
    return _ColumnFacts(unknown_ref=True)


def _analyze_neq(node: exp.Binary, target: str) -> _ColumnFacts:
    left_expr = child(node, "this")
    right_expr = child(node, "expression")
    if _matches_pair(left_expr, right_expr, target, _is_nan_literal) or (
        _is_target_col(left_expr, target) and _is_all_array_excluding_nan(right_expr)
    ):
        return _ColumnFacts(guards_nan=True)
    if _matches_pair(left_expr, right_expr, target, _is_finite_literal):
        return _ColumnFacts()
    return _ColumnFacts(unknown_ref=True)


def _analyze_eq(node: exp.EQ, target: str) -> _ColumnFacts:
    left_expr = child(node, "this")
    right_expr = child(node, "expression")
    if _matches_pair(left_expr, right_expr, target, _is_finite_literal) or (
        _is_target_col(left_expr, target) and _is_any_finite_array(right_expr)
    ):
        return _ColumnFacts(guards_nan=True)
    return _ColumnFacts(unknown_ref=True)


def _analyze_not(node: exp.Not, target: str) -> _ColumnFacts:
    if (raw_inner := child(node, "this")) is None:
        return _ColumnFacts(unknown_ref=True)
    match unparenthesize(raw_inner):
        case exp.Is() as inner if _is_target_is_null(inner, target):
            return _ColumnFacts()
        case exp.EQ() | exp.NullSafeEQ() as inner:
            return _analyze_not_eq(inner, target)
        case exp.In() as inner if _is_target_col(child(inner, "this"), target):
            return _ColumnFacts(guards_nan=any(_is_nan_literal(item) for item in _list_children(inner, "expressions")))
        case exp.Between() as inner if _is_target_col(child(inner, "this"), target) and _is_finite_literal(
            child(inner, "high")
        ):
            return _ColumnFacts()
        case exp.LT() | exp.LTE() | exp.GT() | exp.GTE() as inner:
            return _analyze_not_ordering(inner, target)
        case _:
            return _ColumnFacts(unknown_ref=True)


def _analyze_not_eq(inner: exp.Binary, target: str) -> _ColumnFacts:
    left_expr = child(inner, "this")
    right_expr = child(inner, "expression")
    if _matches_pair(left_expr, right_expr, target, _is_nan_literal):
        return _ColumnFacts(guards_nan=True)
    if _matches_pair(left_expr, right_expr, target, _is_finite_literal):
        return _ColumnFacts()
    return _ColumnFacts(unknown_ref=True)


def _analyze_not_ordering(inner: exp.Binary, target: str) -> _ColumnFacts:
    left_expr = child(inner, "this")
    right_expr = child(inner, "expression")
    if isinstance(inner, (exp.GT, exp.GTE)):
        low_expr, high_expr = right_expr, left_expr
    else:
        low_expr, high_expr = left_expr, right_expr
    if _is_target_col(low_expr, target) and _is_finite_literal(high_expr):
        return _ColumnFacts(vulnerable_lower=True)
    return _ColumnFacts(unknown_ref=True)


def _matches_pair(
    left_expr: exp.Expr | None,
    right_expr: exp.Expr | None,
    target: str,
    predicate: Callable[[exp.Expr | None], bool],
) -> bool:
    return (_is_target_col(left_expr, target) and predicate(right_expr)) or (
        _is_target_col(right_expr, target) and predicate(left_expr)
    )


def _is_target_col(node: exp.Expr | None, target: str) -> bool:
    return node is not None and _bare_column(node) == target


def _flatten_and(expr: exp.Expr) -> list[exp.Expr]:
    result: list[exp.Expr] = []
    stack = [expr]
    while stack:
        current = unparenthesize(stack.pop())
        if isinstance(current, exp.And):
            right = child(current, "expression")
            left = child(current, "this")
            if right is not None:
                stack.append(right)
            if left is not None:
                stack.append(left)
        else:
            result.append(current)
    return result


def _flatten_or(expr: exp.Expr) -> list[exp.Expr]:
    result: list[exp.Expr] = []
    stack = [expr]
    while stack:
        current = unparenthesize(stack.pop())
        if isinstance(current, exp.Or):
            right = child(current, "expression")
            left = child(current, "this")
            if right is not None:
                stack.append(right)
            if left is not None:
                stack.append(left)
        else:
            result.append(current)
    return result


def _list_children(node: exp.Expr, key: str) -> list[exp.Expr]:
    return [item for item in node.iter_expressions() if item.arg_key == key]


def _is_simple_is_null(node: exp.Expr) -> bool:
    return (
        isinstance(node, exp.Is)
        and not node.args.get("negate")
        and isinstance(child(node, "expression"), exp.Null)
        and (lhs := child(node, "this")) is not None
        and _bare_column(lhs) is not None
    )


def _is_target_is_null(node: exp.Expr, target: str) -> bool:
    return _is_simple_is_null(node) and _is_target_col(child(node, "this"), target)


def _references_column(node: exp.Expr, target: str) -> bool:
    return any(not col.table and column_key(col) == target for col in node.find_all(exp.Column))


def _bare_column(node: exp.Expr) -> str | None:
    unwrapped = unparenthesize(node)
    if isinstance(unwrapped, exp.Column) and not unwrapped.table:
        return column_key(unwrapped)
    return None


def _string_literal_value(node: exp.Expr) -> str | None:
    unwrapped = unwrap_cast_and_parens(node)
    if isinstance(unwrapped, exp.Literal) and unwrapped.is_string:
        return unwrapped.name.strip().lower()
    return None


def _is_nan_literal(node: exp.Expr | None) -> bool:
    return node is not None and _string_literal_value(node) in _NAN_STRINGS


def _is_pos_inf_literal(node: exp.Expr | None) -> bool:
    return node is not None and _string_literal_value(node) in _POS_INF_STRINGS


def _is_neg_inf_literal(node: exp.Expr | None) -> bool:
    if node is None:
        return False
    unwrapped = unwrap_cast_and_parens(node)
    if isinstance(unwrapped, exp.Neg):
        return _is_pos_inf_literal(child(unwrapped, "this"))
    return _string_literal_value(node) in _NEG_INF_STRINGS


def _is_finite_literal(node: exp.Expr | None) -> bool:
    if node is None:
        return False
    unwrapped = unwrap_cast_and_parens(node)
    if isinstance(unwrapped, exp.Neg):
        return _is_finite_literal(child(unwrapped, "this"))
    if not isinstance(unwrapped, exp.Literal):
        return False
    if not unwrapped.is_string:
        return True
    lowered = unwrapped.name.strip().lower()
    if lowered in _NON_FINITE_STRINGS:
        return False
    try:
        float(lowered)
    except ValueError:
        return False
    return True


def _is_all_array_excluding_nan(node: exp.Expr | None) -> bool:
    if isinstance(node, exp.Anonymous) and node.name.upper() == "ALL":
        items = _list_children(node, "expressions")
        if len(items) == 1 and isinstance(inner := unwrap_cast_and_parens(items[0]), exp.Array):
            return any(_is_nan_literal(elem) for elem in _list_children(inner, "expressions"))
    return False


def _is_any_finite_array(node: exp.Expr | None) -> bool:
    if isinstance(node, exp.Any) and (arg := child(node, "this")) is not None:
        inner = unwrap_cast_and_parens(arg)
        if isinstance(inner, exp.Array) and (elems := _list_children(inner, "expressions")):
            return all(_is_finite_literal(elem) for elem in elems)
    return False
