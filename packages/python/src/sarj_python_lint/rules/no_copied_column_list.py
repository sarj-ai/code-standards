import ast
from itertools import groupby
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import splices_sql, sql_string_value
from sarj_python_lint.rules._store_sql import (
    imports_postgres_driver,
    relation_key,
    sql_child,
    sql_children,
    string_expressions,
)


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


_UNKNOWN_SQL: Final = "__sarj_unknown_sql__"
_MIN_COLUMNS: Final = 6
_PATH: Final = "app/job_store.py"
_STORE: Final = '''\
from psycopg_pool import AsyncConnectionPool


class JobStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, job_id):
        async with self._pool.connection() as conn:
            return await conn.execute(
                """
                SELECT id, name, status, attempts, created_at, updated_at
                FROM job WHERE id = %s
                """,
                (job_id,),
            )

    async def finish(self, job_id):
        async with self._pool.connection() as conn:
            return await conn.execute(
                """
                UPDATE job SET status = 'done' WHERE id = %s
                RETURNING COLUMNS
                """,
                (job_id,),
            )
'''
_SHARED: Final = """\
from psycopg.sql import SQL
from psycopg_pool import AsyncConnectionPool

_FIELDS = SQL("job.id, job.name, job.status, job.attempts, job.created_at, job.updated_at")


class JobStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, job_id):
        async with self._pool.connection() as conn:
            return await conn.execute(t"SELECT {_FIELDS:q} FROM job WHERE id = {job_id}")

    async def finish(self, job_id):
        async with self._pool.connection() as conn:
            return await conn.execute(
                t"UPDATE job SET status = 'done' WHERE id = {job_id} RETURNING {_FIELDS:q}"
            )
"""


class _ColumnList(NamedTuple):
    columns: tuple[str, ...]
    table: tuple[str, ...] | None
    fragment_qualifier: str = ""

    def repeats(self, earlier: _ColumnList) -> bool:
        return self.columns == earlier.columns and (
            self.table is None or earlier.table is None or self.table == earlier.table
        )

    def with_named_table(self, source: str) -> _ColumnList:
        qualifier = self.fragment_qualifier
        return self._replace(table=(qualifier,)) if _names_a_table(qualifier, source) else self


@final
class NoCopiedColumnList(Rule):
    id = "no-copied-column-list"
    code = "SARJ833"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write the list of columns that several queries return once.",
        rationale=(
            "Queries that return the same columns fill the same row type, so a new column has to reach every copy of "
            "the list. A copy that is missed fails only when that query runs, or quietly returns the default of an "
            "optional field."
        ),
        remediation=(
            'Put the list in one constant, such as `_FIELDS = SQL("job.id, job.name, ...")`, and insert it in each '
            "query with `{_FIELDS:q}` in a template string or with `SQL(...).format(fields=_FIELDS)`. Qualify the "
            "columns with the table name so that the same list also works in a join or in `UPDATE ... FROM`, without "
            "a second list for a table alias."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares the string literals, f-strings and template strings of one module that imports psycopg, "
                "psycopg2, psycopg_pool or asyncpg, outside tests. Copies in different modules are not found."
            ),
            (
                "A list is what a whole statement returns: the select list of a `SELECT` or the `RETURNING` list of "
                "an `INSERT`, `UPDATE` or `DELETE`. Lists inside a CTE, a subquery or `INSERT ... SELECT`, and the "
                "target columns of an `INSERT`, stay silent."
            ),
            (
                "A string that holds only columns counts as a list when it is the argument of `SQL(...)` or its name is "
                "inserted in a query."
            ),
            (
                "Only lists of at least six columns with the same expressions in the same order are the same list. One "
                "table alias or table name in front of every column is ignored. A list with a parameter, a star or an "
                "inserted fragment stays silent."
            ),
            (
                "In a list that reads several tables, the columns written in a row from one of them also count as a "
                "list of their own."
            ),
            (
                "Lists that are known to read different tables stay silent. The qualifier of a list that holds only "
                "columns counts as its table when a query in the module reads or writes a table of that name. Each "
                "later copy gets one finding."
            ),
        ),
        examples={
            "read-and-update": RuleExample(
                title="Two queries spell out the same columns",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _STORE.replace("COLUMNS", "id, name, status, attempts, created_at, updated_at")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "shared-list": RuleExample(
                title="Both queries use one list",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SHARED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "joined-list": RuleExample(
                title="A join spells out the columns of one table before a column of another",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: _STORE.replace(
                        "UPDATE job SET status = 'done' WHERE id = %s\n                RETURNING COLUMNS",
                        "SELECT job.id, job.name, job.status, job.attempts, job.created_at, job.updated_at,\n"
                        "                       team.name AS team_name\n"
                        "                FROM job JOIN team ON team.id = job.team_id WHERE job.id = %s",
                    ).replace("finish", "get_with_team")
                },
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "different-list": RuleExample(
                title="A query that returns fewer columns has its own list",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _STORE.replace("COLUMNS", "id, name, status, attempts, updated_at")},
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
            or not imports_postgres_driver(context)
        ):
            return []
        inserted = _inserted_names(context)
        seen: list[_ColumnList] = []
        findings: list[Diagnostic] = []
        for node in sorted(string_expressions(context), key=lambda item: (item.lineno, item.col_offset)):
            text = sql_string_value(node, interpolation_placeholder=_UNKNOWN_SQL)
            if text is None or text.count(",") < _MIN_COLUMNS - 1:
                continue
            lists = [
                found.with_named_table(context.source)
                for found in _column_lists(text, is_fragment=_is_fragment(node, inserted, context))
            ]
            copied = next((found for found in lists if any(found.repeats(earlier) for earlier in seen)), None)
            if copied is not None and not context.suppressions.is_suppressed(node.lineno, self.code):
                findings.append(
                    Diagnostic(
                        context.path,
                        node.lineno,
                        node.col_offset + 1,
                        self.code,
                        f"This list of {len(copied.columns)} columns is already written out for another query in this "
                        "module; put it in one SQL constant that every query inserts, so a new column reaches all of "
                        "them.",
                        severity=Severity.WARNING,
                    )
                )
            seen += lists
        return findings


def _inserted_names(context: PythonFileContext) -> frozenset[str]:
    inserted: list[ast.expr] = [
        node.value
        for node in context.nodes(ast.FormattedValue, ast.Interpolation)
        if isinstance(node, ast.FormattedValue) or splices_sql(node)
    ]
    for call in context.nodes(ast.Call):
        if terminal_name(call.func) in {"SQL", "format"}:
            inserted += [*call.args, *(keyword.value for keyword in call.keywords)]
    return frozenset(
        name
        for expression in inserted
        for node in walk(expression)
        if isinstance(node, ast.expr) and (name := terminal_name(node))
    )


def _names_a_table(qualifier: str, source: str) -> bool:
    return (
        bool(qualifier)
        and re.search(rf"\b(?:FROM|JOIN|INTO|UPDATE)\s+(?:\w+\.)?{re.escape(qualifier)}\b", source, re.IGNORECASE)
        is not None
    )


def _is_fragment(node: ast.expr, inserted: frozenset[str], context: PythonFileContext) -> bool:
    match context.parents.get(node):
        case ast.Call(func=function):
            return terminal_name(function) == "SQL"
        case ast.Assign(targets=[target]) | ast.AnnAssign(target=target):
            return terminal_name(target) in inserted
        case _:
            return False


def _column_lists(text: str, *, is_fragment: bool) -> tuple[_ColumnList, ...]:
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- malformed SQL abstains.

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- preserve private SQL logging policy.

    for candidate in (text, f"SELECT {text}")[: 1 + is_fragment]:
        try:
            match parse_postgres(candidate):
                case [statement] if statement is not None and (found := _returned_columns(statement)):
                    return found
                case _:
                    pass
        except SqlglotError, RecursionError:
            pass
    return ()


def _returned_columns(statement: exp.Expr) -> tuple[_ColumnList, ...]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    match statement:
        case exp.Select():
            returned = sql_children(statement, "expressions")
        case exp.Insert() | exp.Update() | exp.Delete():
            returning = sql_child(statement, "returning")
            returned = () if returning is None else sql_children(returning, "expressions")
        case _:
            return ()
    if (whole := _shareable(statement, returned)) is None:
        return ()
    if len(_qualifiers(returned)) == 1:
        return (whole,)
    of_one_table = (
        _shareable(statement, tuple(run))
        for qualifiers, run in groupby(returned, key=lambda item: _qualifiers((item,)))
        if len(qualifiers) == 1
    )
    return (whole, *(found for found in of_one_table if found is not None))


def _qualifiers(items: Iterable[exp.Expr]) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return frozenset(column.table for item in items for column in item.find_all(exp.Column))


def _shareable(statement: exp.Expr, items: Sequence[exp.Expr]) -> _ColumnList | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    unshareable = (exp.Star, exp.Placeholder, exp.Parameter, exp.Struct, exp.Query)
    if len(items) < _MIN_COLUMNS or any(item.find(*unshareable) is not None for item in items):
        return None
    copies = [item.copy() for item in items]
    read = [column for item in copies for column in item.find_all(exp.Column)]
    if len(read) < _MIN_COLUMNS:
        return None
    qualifiers = _qualifiers(items)
    fragment_qualifier = ""
    if len(qualifiers) == 1:
        if not [*_sources(statement)]:
            [fragment_qualifier] = qualifiers
        for column in read:
            column.set("table", None)
    columns = tuple(item.sql(dialect="postgres", comments=False) for item in copies)
    if _UNKNOWN_SQL in "".join(columns):
        return None
    return _ColumnList(columns, _table(statement, qualifiers), fragment_qualifier)


def _table(statement: exp.Expr, qualifiers: frozenset[str]) -> tuple[str, ...] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    named = [
        source for source in _sources(statement) if qualifiers <= {"", source.alias_or_name} and len(qualifiers) == 1
    ]
    match named:
        case [source]:
            table = relation_key(source)
            return None if table is None or table[-1] in {cte.alias for cte in statement.find_all(exp.CTE)} else table
        case _:
            return None


def _sources(statement: exp.Expr) -> Iterator[exp.Expr]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if not isinstance(statement, exp.Select) and (target := sql_child(statement, "this")) is not None:
        yield sql_child(target, "this") or target if isinstance(target, exp.Schema) else target
    for key in ("from_", "joins"):
        for clause in sql_children(statement, key):
            if (source := sql_child(clause, "this")) is not None:
                yield source
