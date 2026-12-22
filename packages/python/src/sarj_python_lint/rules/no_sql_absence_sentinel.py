import ast
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import sql_string_value
from sarj_python_lint.rules._store_sql import sql_child, sql_children


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


_POSTGRES_DRIVERS: Final = frozenset({"asyncpg", "psycopg", "psycopg2", "psycopg_pool"})
_FORMAT_HOLE: Final = re.compile(r"(?<!\{)\{(?:[A-Za-z_]\w*|\d*)\}(?!\})")
_HOLE: Final = "__sarj_sql_hole__"
_PAIR: Final = 2

_MATCH = '''\
from psycopg import AsyncConnection

_AUTHOR_SQL = """
    SELECT draft.content, COALESCE(author.email, '') AS author_email
    FROM draft
    LEFT JOIN account author ON author.id = draft.author_id
    WHERE draft.id = %s
"""


async def author_email(conn: AsyncConnection, draft_id: str) -> str:
    cursor = await conn.execute(_AUTHOR_SQL, (draft_id,))
    row = await cursor.fetchone()
    return row[1]
'''

_NO_MATCH = '''\
from psycopg import AsyncConnection

_AUTHOR_SQL = """
    SELECT draft.content, author.email AS author_email
    FROM draft
    LEFT JOIN account author ON author.id = draft.author_id
    WHERE draft.id = %s
"""


async def author_email(conn: AsyncConnection, draft_id: str) -> str | None:
    cursor = await conn.execute(_AUTHOR_SQL, (draft_id,))
    row = await cursor.fetchone()
    return row[1]
'''


@final
class NoSqlAbsenceSentinel(Rule):
    id = "no-sql-absence-sentinel"
    code = "SARJ735"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Return NULL from a Postgres result column instead of folding it into '' or -1 with COALESCE.",
        rationale=(
            "`COALESCE(author.email, '') AS author_email` turns a missing value into one that looks real. The "
            "Python row then holds a plain `str` (or `int`), so callers cannot tell an absent author from an empty "
            "one, the type checker no longer asks them to handle absence, and the sentinel leaks into models, logs "
            "and API responses as if it were data."
        ),
        remediation=(
            "Select the nullable expression itself and type the row field as `T | None`; decide what absence means "
            "where the value is used. When the consumer has a real default, name it there rather than in SQL."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks string literals and f-strings that parse as PostgreSQL in modules that import psycopg, "
                "psycopg2, psycopg_pool or asyncpg; format placeholders are treated as opaque identifiers and "
                "malformed or non-Postgres SQL is skipped."
            ),
            (
                "Reports only result columns of the outermost query (each UNION arm and RETURNING list) that are a "
                "COALESCE whose last argument is `''` or `-1` and whose other arguments are not all literals. "
                "Predicates, joins, CTE and subquery columns, string concatenation and numeric `0`, boolean or "
                "JSON fallbacks are not inspected; a total of nothing is a real zero."
            ),
            "Tests and generated files are skipped.",
        ),
        examples={
            "folded-null": RuleExample(
                scenario="sql-absence-sentinel",
                title="A LEFT JOIN column is folded into an empty string",
                outcome=ExampleOutcome.MATCH,
                files={"app/draft_store.py": _MATCH},
                focus_path="app/draft_store.py",
                expected_count=1,
                public=True,
            ),
            "nullable-column": RuleExample(
                scenario="sql-absence-sentinel",
                title="The column stays NULL and the row field is optional",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/draft_store.py": _NO_MATCH},
                focus_path="app/draft_store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or not _imports_postgres_driver(context)
        ):
            return []
        diagnostics: list[Diagnostic] = []
        for node in _sql_strings(context):
            text = sql_string_value(node, interpolation_placeholder=_HOLE)
            if text is None or "coalesce" not in text.lower() or not _may_have_sentinel_fallback(text):
                continue
            columns = list(_sentinel_columns(text))
            if not columns or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            names = ", ".join(f"`{name}`" for name in columns)
            diagnostics.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    f"Result column {names} folds NULL into a sentinel with COALESCE, so the row cannot tell an "
                    "absent value from a real one. Select the nullable value and type the field `T | None`.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _imports_postgres_driver(context: PythonFileContext) -> bool:
    for node in context.nodes(ast.Import, ast.ImportFrom):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        else:
            modules = [node.module] if node.module is not None and node.level == 0 else []
        if any(module.split(".", 1)[0] in _POSTGRES_DRIVERS for module in modules):
            return True
    return False


def _sql_strings(context: PythonFileContext) -> Iterator[ast.expr]:
    for node in context.nodes(ast.Constant, ast.JoinedStr, ast.TemplateStr):
        if isinstance(node, ast.Constant) and (
            not isinstance(node.value, str) or isinstance(context.parents.get(node), ast.JoinedStr | ast.TemplateStr)
        ):
            continue
        yield node


_NEG_ONE_FALLBACK_RE = re.compile(r"-\s*\(?\s*1\b")
_EMPTY_DOLLAR_QUOTE_RE = re.compile(r"\$[A-Za-z0-9_]*\$\$[A-Za-z0-9_]*\$")


def _may_have_sentinel_fallback(text: str) -> bool:
    return (
        "''" in text or _NEG_ONE_FALLBACK_RE.search(text) is not None or _EMPTY_DOLLAR_QUOTE_RE.search(text) is not None
    )


def _sentinel_columns(text: str) -> Iterator[str]:
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- malformed SQL abstains.

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- preserve private SQL logging policy.

    try:
        statements = parse_postgres(_FORMAT_HOLE.sub(_HOLE, text))
    except SqlglotError, RecursionError:
        return
    for statement in statements:
        if statement is None:
            continue
        for column in _result_columns(statement):
            if _is_sentinel_coalesce(column):
                yield column.alias_or_name or column.sql(dialect="postgres")


def _result_columns(statement: exp.Expr) -> Iterator[exp.Expr]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    pending = [statement]
    while pending:
        node = pending.pop()
        match node:
            case exp.SetOperation() | exp.Subquery():
                pending.extend(arm for key in ("expression", "this") if (arm := sql_child(node, key)) is not None)
            case exp.Select():
                yield from sql_children(node, "expressions")
            case _:
                pass
        if (returning := sql_child(node, "returning")) is not None:
            yield from sql_children(returning, "expressions")


def _is_sentinel_coalesce(column: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    value = _unwrapped((sql_child(column, "this") or column) if isinstance(column, exp.Alias) else column)
    if not isinstance(value, exp.Coalesce):
        return False
    arguments = [_unwrapped(argument) for argument in value.iter_expressions()]
    if len(arguments) < _PAIR:
        return False
    *sources, fallback = arguments
    return _sentinel(fallback) and not all(_constant(source) for source in sources)


def _unwrapped(node: exp.Expr) -> exp.Expr:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    while isinstance(node, exp.Cast | exp.Paren) and (inner := sql_child(node, "this")) is not None:
        node = inner
    return node


def _sentinel(node: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if isinstance(node, exp.Neg):
        operand = sql_child(node, "this")
        return isinstance(operand, exp.Literal) and not operand.is_string and operand.name == "1"
    return isinstance(node, exp.Literal) and node.is_string and not node.name


def _constant(node: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return isinstance(node, exp.Literal | exp.Null | exp.Boolean) or (
        isinstance(node, exp.Neg) and isinstance(sql_child(node, "this"), exp.Literal)
    )
