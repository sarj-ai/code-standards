import ast
from collections.abc import Sequence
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
from sarj_python_lint.rules._sql import splices_sql
from sarj_python_lint.rules._store_sql import (
    imports_postgres_driver,
    relation_key,
    sql_child,
    sql_children,
    string_expressions,
)


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


_CLOCK: Final = re.compile(
    r"\b(?:now|clock_timestamp|statement_timestamp|transaction_timestamp)\s*\(|\bcurrent_timestamp\b", re.IGNORECASE
)
_CLOCK_FUNCTIONS: Final = frozenset({"clock_timestamp", "statement_timestamp", "transaction_timestamp"})
_FORMAT_FIELD: Final = re.compile(r"(?<!\{)\{(?:[A-Za-z_]\w*|\d*)\}(?!\})")
_UNKNOWN_SQL: Final = "__sarj_unknown_sql__"
_MIN_COLUMN_USES: Final = 2
_MIN_QUERIES: Final = 2
_PATH: Final = "app/job_store.py"
_STORE: Final = '''\
from psycopg_pool import AsyncConnectionPool


class JobStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def count_due(self, lease) -> int:
        async with self._pool.connection() as conn:
            rows = await conn.execute(
                """
                SELECT id FROM job
                WHERE claimed_at IS NULL OR claimed_at < NOW() - %(lease)s
                """,
                {"lease": lease},
            )
            return rows.rowcount

    async def claim_due(self, lease) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                UPDATE job SET claimed_at = NOW()
                WHERE CONDITION
                """,
                {"lease": lease},
            )
'''
_SHARED: Final = """\
from psycopg_pool import AsyncConnectionPool

_LEASE = 60
_IS_DUE = t"(job.claimed_at IS NULL OR job.claimed_at < NOW() - make_interval(secs => {_LEASE}))"


class JobStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def count_due(self) -> int:
        async with self._pool.connection() as conn:
            return (await conn.execute(t"SELECT id FROM job WHERE {_IS_DUE:q}")).rowcount

    async def claim_due(self) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(t"UPDATE job SET claimed_at = NOW() WHERE {_IS_DUE:q}")
"""


@final
class NoCopiedTimeCondition(Rule):
    id = "no-copied-time-condition"
    code = "SARJ830"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write a time condition that several queries share once.",
        rationale=(
            "Whether a row is due, leased, stale or expired is a rule about the table. When one query lists the rows "
            "and another claims, updates or counts them, both must apply the same rule. A copy that changes alone "
            "makes a worker visit rows it never claims, or skip rows that are waiting, and neither query fails."
        ),
        remediation=(
            'Put the condition in one constant, such as `_IS_DUE = t"(job.claimed_at IS NULL OR ...)"`, and insert it '
            "in each query with `{_IS_DUE:q}`; without template strings, use a `psycopg.sql.SQL` constant. Qualify its "
            "columns with the table name so it reads the same everywhere. When the queries are meant to differ later, "
            "suppress the finding and say why."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares the string literals, f-strings and template strings that parse as PostgreSQL in one module "
                "that imports psycopg, psycopg2, psycopg_pool or asyncpg, outside tests. Copies in different modules "
                "are not found."
            ),
            (
                "A condition is one part of an AND that reads the database clock and uses columns at least twice, as "
                "in `claimed_at IS NULL OR claimed_at < NOW() - %(lease)s`. A `SET` assignment, a single comparison such as "
                "`expires_at > NOW()` and a condition that contains a subquery stay silent."
            ),
            (
                "Two conditions are the same when their parsed SQL is equal after each column is resolved to its "
                "table. A column that cannot be tied to one table, or that comes from a CTE, a subquery or a function, "
                "stays silent."
            ),
            (
                "Values are compared by parameter name or by the interpolated expression, not by what they hold. "
                "Conditions with a positional `%s` or a `str.format` field stay silent, because the two values can "
                "differ."
            ),
            "Repeats inside one query are not reported. Each later query gets one finding, whatever it repeats.",
        ),
        examples={
            "listed-and-claimed": RuleExample(
                title="Two queries decide separately which rows are due",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _STORE.replace("CONDITION", "claimed_at IS NULL OR claimed_at < NOW() - %(lease)s")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "shared-condition": RuleExample(
                title="Both queries use one condition",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SHARED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "different-condition": RuleExample(
                title="A different limit is a different rule",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _STORE.replace("CONDITION", "claimed_at IS NULL OR claimed_at < NOW() - %(grace)s")},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or is_test_path(context.path)
            or _CLOCK.search(context.source) is None
            or not imports_postgres_driver(context)
        ):
            return []
        queries = [(node, text) for node in string_expressions(context) if _CLOCK.search(text := _query_text(node))]
        if len(queries) < _MIN_QUERIES:
            return []
        seen: set[str] = set()
        findings: list[Diagnostic] = []
        for node, text in sorted(queries, key=lambda query: (query[0].lineno, query[0].col_offset)):
            conditions = _time_conditions(text)
            repeated = next((columns for condition, columns in conditions.items() if condition in seen), None)
            seen.update(conditions)
            if repeated is not None and not context.suppressions.is_suppressed(node.lineno, self.code):
                findings.append(
                    Diagnostic(
                        context.path,
                        node.lineno,
                        node.col_offset + 1,
                        self.code,
                        f"This query repeats a time condition on {', '.join(f'`{column}`' for column in repeated)} that "
                        "an earlier query in this module already has; put the condition in one SQL constant that both "
                        "queries use, so they keep choosing the same rows.",
                        severity=Severity.WARNING,
                    )
                )
        return findings


def _query_text(node: ast.expr) -> str:
    match node:
        case ast.Constant(value=str(text)):
            return _FORMAT_FIELD.sub(_UNKNOWN_SQL, text)
        case ast.TemplateStr() | ast.JoinedStr():
            return "".join(_part_text(part) for part in node.values)
        case _:
            return ""


def _part_text(part: ast.expr) -> str:
    match part:
        case ast.Constant(value=str(text)):
            return text
        case ast.Interpolation():
            source = "sarj_" + ast.unparse(part.value).encode().hex()
            return source if splices_sql(part) else f"%({source})s"
        case _:
            return _UNKNOWN_SQL


def _time_conditions(text: str) -> dict[str, tuple[str, ...]]:
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- malformed SQL abstains.

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- preserve private SQL logging policy.

    try:
        statements = parse_postgres(text)
        return {
            key: tuple(sorted({column.name.lower() for column in _columns(condition)}))
            for statement in statements
            if statement is not None
            for condition in _conditions(statement)
            if (key := _comparable(condition)) is not None
        }
    except SqlglotError, RecursionError:
        return {}


def _conditions(statement: exp.Expr) -> Iterator[exp.Expr]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    for node in statement.find_all(exp.Or, exp.Predicate):
        parent = node.parent
        while isinstance(parent, exp.Paren | exp.And):
            parent = parent.parent
        assigned = isinstance(node, exp.EQ) and isinstance(node.parent, exp.Update | exp.OnConflict)
        if not assigned and not isinstance(parent, exp.Or | exp.Not | exp.Predicate):
            yield node


def _comparable(condition: exp.Expr) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if (
        not any(_reads_clock(node) for node in condition.walk())
        or len(_columns(condition)) < _MIN_COLUMN_USES
        or condition.find(exp.Query) is not None
        or any(sql_child(value, "this") is None for value in condition.find_all(exp.Placeholder))
        or any(_UNKNOWN_SQL in identifier.name for identifier in condition.find_all(exp.Identifier))
    ):
        return None
    tables = [_table_of(column) for column in _columns(condition)]
    compared = condition.copy()
    for column, table in zip(_columns(compared), tables, strict=True):
        if table is None:
            return None
        column.set("table", exp.to_identifier(".".join(table), quoted=True))
        column.set("this", exp.to_identifier(column.name.lower(), quoted=True))
    return compared.sql(dialect="postgres", comments=False)


def _reads_clock(node: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return isinstance(node, exp.CurrentTimestamp) or (
        isinstance(node, exp.Anonymous) and node.name.lower() in _CLOCK_FUNCTIONS
    )


def _columns(condition: exp.Expr) -> list[exp.Column]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return list(condition.find_all(exp.Column))


def _table_of(column: exp.Column) -> tuple[str, ...] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    scope = column.find_ancestor(exp.Select, exp.Update, exp.Delete, exp.Insert)
    while scope is not None:
        named = [source for source in _sources(scope) if column.table in {"", source.alias_or_name}]
        if named or not column.table:
            return _only_table(named)
        scope = scope.find_ancestor(exp.Select, exp.Update, exp.Delete, exp.Insert)
    return None


def _only_table(sources: Sequence[exp.Expr]) -> tuple[str, ...] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    match sources:
        case [source]:
            table = relation_key(source)
            ctes = {cte.alias for cte in source.root().find_all(exp.CTE)}
            return None if table is None or table[-1] in ctes else table
        case _:
            return None


def _sources(scope: exp.Expr) -> list[exp.Expr]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    clauses = [clause for key in ("from_", "joins") for clause in sql_children(scope, key)]
    sources = [source for clause in clauses if (source := sql_child(clause, "this")) is not None]
    sources += sql_children(scope, "using")
    if not isinstance(scope, exp.Select) and (target := sql_child(scope, "this")) is not None:
        sources.append(sql_child(target, "this") or target if isinstance(target, exp.Schema) else target)
    return [*sources, *(join for source in sources for join in _joined(source))]


def _joined(source: exp.Expr) -> list[exp.Expr]:
    return [joined for join in sql_children(source, "joins") if (joined := sql_child(join, "this")) is not None]
