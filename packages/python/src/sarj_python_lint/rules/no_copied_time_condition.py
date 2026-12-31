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
from sarj_python_lint.rules._sql import splices_sql
from sarj_python_lint.rules._store_sql import (
    imports_postgres_driver,
    parse_store_sql,
    relation_key,
    sql_child,
    sql_children,
    string_expressions,
)


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


_CLOCK: Final = re.compile(
    r"\b(?:now|clock_timestamp|statement_timestamp|transaction_timestamp)\s*\(|\bcurrent_timestamp\b", re.IGNORECASE
)
_EXISTS: Final = re.compile(r"\bEXISTS\s*\(", re.IGNORECASE)
_CONDITION_LINK: Final = re.compile(r"\b(?:AND|ON)\b", re.IGNORECASE)
_SUBQUERY: Final = re.compile(r"\(\s*SELECT\b", re.IGNORECASE)
_UPDATE: Final = re.compile(r"\bUPDATE\b.*\bSET\b", re.IGNORECASE | re.DOTALL)
_KEY_NAME: Final = re.compile(r"(?:^|_)id$", re.IGNORECASE)
_BRACKETED_UPDATE: Final = re.compile(r"\(\s*UPDATE\b", re.IGNORECASE)
_NAMED_TABLE: Final = re.compile(
    r"""\b(?:FROM|JOIN|UPDATE(?!\s+(?:OF|SET)\b)|INTO|USING)\s+(?P<table>[\w."]+)(?=(?:\s+(?:AS\s+)?(?P<alias>\w+))?)""",
    re.IGNORECASE,
)
_BRACKET: Final = re.compile(r"""'(?:[^']|'')*'|"[^"]*"|--[^\n]*|/\*.*?\*/|(?P<bracket>[()])""", re.DOTALL)
_CLOCK_FUNCTIONS: Final = frozenset({"clock_timestamp", "statement_timestamp", "transaction_timestamp"})
_FORMAT_FIELD: Final = re.compile(r"(?<!\{)\{(?:[A-Za-z_]\w*|\d*)\}(?!\})")
_INSERTED_SQL: Final = "sarj_"
_UNKNOWN_SQL: Final = "__sarj_unknown_sql__"
_MIN_COLUMN_USES: Final = 2
_MIN_EXISTS_COLUMN_USES: Final = 3
_MIN_LOOKUP_CONDITIONS: Final = 4
_MIN_SUBQUERY_CONDITIONS: Final = 3
_MIN_UPDATE_DECISIONS: Final = 2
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
_QUEUE: Final = '''\
import psycopg

COUNT_WAITING = """
SELECT COUNT(*) FROM job
WHERE job.done_at IS NULL AND NOT EXISTS (
    SELECT 1 FROM job AS newer WHERE newer.order_id = job.order_id AND newer.id > job.id
)
"""
START = """
UPDATE job SET started_at = NOW()
WHERE job.id = %(id)s AND NOT EXISTS (
    SELECT 1 FROM job AS newer WHERE newer.order_id = job.order_id AND newer.id > job.id
)
"""
'''
_LOOKUP: Final = '''\
import psycopg

LOCK = """
SELECT 1 FROM job JOIN team ON team.id = job.team_id
WHERE job.id = %(id)s AND team.owner_id = %(owner)s AND job.done_at IS NULL
FOR UPDATE OF job
"""
READ = """
SELECT job.name, team.name AS team_name FROM job JOIN team ON team.id = job.team_id
WHERE job.id = %(id)s AND team.owner_id = %(owner)s AND job.done_at IS NULL
"""
'''
_SUBQUERIES: Final = '''\
from psycopg.sql import SQL

FIELDS = SQL("job.id, job.name")

LIST = SQL("""
SELECT {fields}, (
    SELECT run.state FROM run
    WHERE run.team_id = job.team_id AND run.job_id = job.id AND run.state IS NOT NULL
    ORDER BY run.id DESC LIMIT 1
) AS last_state
FROM job
""").format(fields=FIELDS)
LOCK = SQL("""
SELECT job.version, (
    SELECT run.state FROM run
    WHERE run.team_id = job.team_id AND run.job_id = job.id AND run.state IS NOT NULL
    ORDER BY run.id DESC LIMIT 1
) AS last_state
FROM job WHERE job.id = %(id)s FOR UPDATE
""")
'''
_UPDATES: Final = '''\
import psycopg

CLOSE = """
UPDATE job SET state = 'closed', closed_at = NOW()
WHERE job.id = %(id)s AND job.state = 'open'
"""
CLOSE_OF_TEAM = """
WITH closed AS (
    UPDATE job AS j SET state = 'closed', closed_at = NOW()
    FROM team WHERE j.id = team.job_id AND j.state = 'open'
    RETURNING j.id
)
SELECT COUNT(*) FROM closed
"""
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
        summary="Write a time condition, an `EXISTS` condition, a row lookup, a subquery or an update that several queries share once.",
        rationale=(
            "Whether a row is due, leased, stale or expired is a rule about the table. When one query lists the rows "
            "and another claims, updates or counts them, both must apply the same rule. A copy that changes alone "
            "makes a worker visit rows it never claims, or skip rows that are waiting, and neither query fails. The "
            "same is true of an `EXISTS` subquery that decides which rows are newest, in use or allowed, and of a "
            "lookup with the same tables, joins and conditions, as when one query locks a row and the next reads it, "
            "and of a subquery that picks the latest or current row for the query around it. When one update of a table "
            "is written for a single row and again for many, a new column or condition reaches only one of them."
        ),
        remediation=(
            'Put the condition in one constant, such as `_IS_DUE = t"(job.claimed_at IS NULL OR ...)"`, and insert it '
            "in each query with `{_IS_DUE:q}`; without template strings, use a `psycopg.sql.SQL` constant. Qualify its "
            "columns with the table name so it reads the same everywhere. For a lookup, keep the `FROM`, the joins and "
            "the `WHERE` together in the constant, and for a subquery its whole `SELECT`. For an update, keep one "
            "statement that takes the keys of its rows and pass it one key or many, or put its `SET` and conditions in "
            "the constant. When the queries are meant to differ later, suppress the finding and say why."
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
                "A time condition is one part of an AND that reads the database clock and uses columns at least twice, as "
                "in `claimed_at IS NULL OR claimed_at < NOW() - %(lease)s`. A `SET` assignment, a single comparison such as "
                "`expires_at > NOW()` and a time condition that contains a subquery stay silent."
            ),
            (
                "An `EXISTS` or `NOT EXISTS` subquery counts when it uses columns at least three times, so one that only "
                "links two tables by a key stays silent. Every column in it must name its table or alias, because a "
                "column without one can belong to the inner or the outer query. `CASE` expressions are not compared."
            ),
            (
                "A lookup is the `FROM`, the joins and the `WHERE` of one `SELECT`, whatever it returns, orders or locks. "
                "It counts when its `WHERE` and `ON` clauses hold at least four conditions in total, so a read by key "
                "stays silent. The `WHERE` of an `UPDATE` or `DELETE` is not compared, because two guarded writes can "
                "need the same state for different reasons. A column without a table counts only where no outer query "
                "can own it. Two queries with the same text are left to SARJ024."
            ),
            (
                "A subquery is a `SELECT` in parentheses, also in a `WITH`, whose `WHERE` and `ON` clauses hold at least "
                "three conditions in total. It is compared as text apart from white space, so it is found in a query that "
                "does not parse because of an inserted fragment. A `str.format` field inside the subquery keeps it silent, "
                "and so does an outer alias that stands for another table. A column without a table counts only where both "
                "queries parse and read the same other tables around the subquery, because it can belong to one of them. "
                "Two CTEs with the same name count as the same table."
            ),
            (
                "Two updates are the same when they write the same values to one table under the same conditions. Where "
                "an `id` or `_id` column gets its value may differ: `job.id = %s` equals `job.id = picked.job_id`. The "
                "update must fix at least two things, such as a constant it writes or a state it asks for, or work out a "
                "value from the row, so `SET name = %(name)s WHERE id = %(id)s` and a new `updated_at` stay silent. An "
                "update also stays silent when it has no `WHERE`, or when its `SET` or `WHERE` holds a subquery, "
                "inserted SQL, another positional value, another use of a second table or a column that could belong to "
                "two tables, or when it writes one field of a composite column. Columns written together, as in "
                "`SET (state, note) = (...)`, are the same only in the same order. What it returns and which rows a "
                "second table picks are not compared, a `DELETE` is not compared at all, and two queries with the same "
                "text are left to SARJ024."
            ),
            (
                "Two conditions are the same when their parsed SQL is equal after each column is resolved to its "
                "table. A column that cannot be tied to one table, or that comes from a CTE, a subquery or a function, "
                "stays silent."
            ),
            (
                "Values are compared by parameter name or by the interpolated expression, not by what they hold. "
                "Conditions with a positional `%s` or `$1`, or a `str.format` field, stay silent, because the two values "
                "can differ."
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
            "copied-exists": RuleExample(
                title="Two queries decide separately which entry is the newest",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _QUEUE},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "copied-lookup": RuleExample(
                title="One query locks a row and the next finds it again by the same conditions",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _LOOKUP},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "copied-subquery": RuleExample(
                title="A list and a lock decide separately which state of a job is the last",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _SUBQUERIES},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "copied-update": RuleExample(
                title="One row and the rows of a team are closed by two updates",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _UPDATES},
                focus_path=_PATH,
                expected_count=1,
                public=False,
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
            or not _may_hold_condition(context.source)
            or not imports_postgres_driver(context)
        ):
            return []
        queries = [
            (node, text) for node in string_expressions(context) if _may_hold_condition(text := _query_text(node))
        ]
        if len(queries) < _MIN_QUERIES:
            return []
        seen: set[str] = set()
        seen_texts: set[str] = set()
        findings: list[Diagnostic] = []
        for node, text in sorted(queries, key=lambda query: (query[0].lineno, query[0].col_offset)):
            same_text = " ".join(text.split())
            messages = _messages_of_shared_parts(text, is_new_text=same_text not in seen_texts)
            repeated = next((message for key, message in messages.items() if key in seen), None)
            seen.update(messages)
            seen_texts.add(same_text)
            if repeated is not None and not context.suppressions.is_suppressed(node.lineno, self.code):
                findings.append(
                    Diagnostic(
                        context.path,
                        node.lineno,
                        node.col_offset + 1,
                        self.code,
                        repeated,
                        severity=Severity.WARNING,
                    )
                )
        return findings


def _messages_of_shared_parts(text: str, *, is_new_text: bool) -> dict[str, str]:
    shared = _shared_conditions(text, with_lookups=is_new_text)
    if not is_new_text:
        return {key: _condition_message(subject) for key, subject in shared.items()}
    shared |= _described_subqueries(text)
    return {key: _condition_message(subject) for key, subject in shared.items()} | {
        key: _update_message(table) for key, table in _updated_tables(text).items()
    }


def _condition_message(subject: str) -> str:
    return (
        f"This query repeats {subject} that an earlier query in this module already has; put the "
        "condition in one SQL constant that both queries use, so they keep choosing the same rows."
    )


def _update_message(table: str) -> str:
    return (
        f"This query repeats an update of `{table}` that an earlier query in this module already has, with the same "
        "values and conditions; keep it in one SQL constant or one method that takes the keys, so both make the same change."
    )


def _may_hold_condition(text: str) -> bool:
    return (
        _CLOCK.search(text) is not None
        or _UPDATE.search(text) is not None
        or _EXISTS.search(text) is not None
        or len(links := _CONDITION_LINK.findall(text)) >= _MIN_LOOKUP_CONDITIONS - 1
        or (len(links) >= _MIN_SUBQUERY_CONDITIONS - 1 and _SUBQUERY.search(text) is not None)
    )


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
            source = _INSERTED_SQL + ast.unparse(part.value).encode().hex()
            return source if splices_sql(part) else f"%({source})s"
        case _:
            return _UNKNOWN_SQL


def _shared_conditions(text: str, *, with_lookups: bool) -> dict[str, str]:
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- malformed SQL abstains.

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- preserve private SQL logging policy.

    try:
        return {
            key: subject
            for statement in parse_postgres(text)
            if statement is not None
            for key, subject in (
                *_described_conditions(statement),
                *(_described_lookups(statement) if with_lookups else ()),
            )
        }
    except SqlglotError, RecursionError:
        return {}


def _described_conditions(statement: exp.Expr) -> Iterator[tuple[str, str]]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    for condition in _conditions(statement):
        if (key := _comparable(condition)) is not None:
            yield key, f"a time condition on {_listed(column.name.lower() for column in _columns(condition))}"
    for condition in statement.find_all(exp.Exists):
        if (key := _comparable_exists(condition)) is not None:
            yield (
                key,
                f"an `EXISTS` condition on {_listed(table.name.lower() for table in condition.find_all(exp.Table))}",
            )


def _described_lookups(statement: exp.Expr) -> Iterator[tuple[str, str]]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    for select in statement.find_all(exp.Select):
        if (key := _comparable_lookup(select)) is not None:
            yield f"lookup {key}", f"a lookup of rows in {_listed(table.name.lower() for table in _own_tables(select))}"


def _described_subqueries(text: str) -> dict[str, str]:
    return {
        f"subquery {' '.join(subquery.split())} of {_outer_tables(select, text)} {owners}": (
            f"a subquery on {_listed(table.name.lower() for table in _own_tables(select))}"
        )
        for subquery, select in _comparable_subqueries(text).items()
        for owners in _other_owners_of_bare_columns(select, text)
    }


def _comparable_subqueries(text: str) -> dict[str, exp.Select]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return {
        subquery: select
        for subquery in _bracketed(text, _SUBQUERY)
        if _UNKNOWN_SQL not in subquery and len(_CONDITION_LINK.findall(subquery)) >= _MIN_SUBQUERY_CONDITIONS - 1
        for select in parse_store_sql(subquery)
        if isinstance(select, exp.Select)
        and len(_conditions_of(select)) >= _MIN_SUBQUERY_CONDITIONS
        and _names_every_value(select)
    }


def _updated_tables(text: str) -> dict[str, str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    tables: dict[str, str] = {}
    if _UPDATE.search(text) is None:
        return tables
    for query in (text, *_bracketed(text, _BRACKETED_UPDATE)):
        for statement in parse_store_sql(query):
            for update in statement.find_all(exp.Update):
                table = relation_key(sql_child(update, "this"))
                if table is None or _INSERTED_SQL in table[-1]:
                    continue
                if (change := _comparable_change(update)) is not None:
                    name = ".".join(table)
                    tables[f"update of {name} {change}"] = name
    return tables


def _comparable_change(update: exp.Update) -> str | None:
    target, where = sql_child(update, "this"), sql_child(update, "where")
    if target is None or where is None:
        return None
    row = target.alias_or_name.lower()
    alone = not sql_children(update, "from_")
    decisions = 0
    change: list[str] = []
    for assignment in sql_children(update, "expressions"):
        written, value = sql_child(assignment, "this"), sql_child(assignment, "expression")
        if (
            written is None
            or value is None
            or not _uses_only_its_row(written, row, alone=True)
            or not _uses_only_its_row(value, row, alone=alone)
        ):
            return None
        decisions += _decisions_of_value(value)
        change.append(f"{_without_table_names(written)} := {_without_table_names(value)}")
    for condition in _and_parts(sql_child(where, "this")):
        if (key := _key_given_from_outside(condition, row, alone=alone)) is not None:
            change.append(f"{key} is given")
        elif _uses_only_its_row(condition, row, alone=alone):
            decisions += 1
            change.append(_without_table_names(condition))
        else:
            return None
    return " AND ".join(sorted(set(change))) if decisions >= _MIN_UPDATE_DECISIONS else None


def _decisions_of_value(value: exp.Expr) -> int:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if _columns(value):
        return _MIN_UPDATE_DECISIONS
    return int(value.find(exp.Placeholder) is None and not any(_reads_clock(node) for node in value.walk()))


def _key_given_from_outside(condition: exp.Expr, row: str, *, alone: bool) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if not isinstance(condition, exp.EQ):
        return None
    sides = (sql_child(condition, "this"), sql_child(condition, "expression"))
    for key, given in (sides, sides[::-1]):
        if (
            isinstance(key, exp.Column)
            and _belongs_to_row(key, row, alone=alone)
            and _KEY_NAME.search(key.name)
            and _comes_from_outside(given, row)
        ):
            return key.name.lower()
    return None


def _comes_from_outside(value: exp.Expr | None, row: str) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    while isinstance(value, exp.Cast | exp.Paren | exp.Any):
        value = sql_child(value, "this")
    if isinstance(value, exp.Column):
        return value.table.lower() not in {"", row}
    return isinstance(value, exp.Placeholder | exp.Parameter)


def _belongs_to_row(column: exp.Column, row: str, *, alone: bool) -> bool:
    return column.table.lower() == row or (alone and not column.table)


def _uses_only_its_row(part: exp.Expr, row: str, *, alone: bool) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return (
        part.find(exp.Query) is None
        and _names_every_value(part)
        and all(_belongs_to_row(column, row, alone=alone) for column in _columns(part))
        and not any(_INSERTED_SQL in name.name for name in part.find_all(exp.Identifier))
    )


def _without_table_names(part: exp.Expr) -> str:
    compared = part.copy()
    for column in _columns(compared):
        _requalify(column, "row")
    return compared.sql(dialect="postgres", comments=False)


def _other_owners_of_bare_columns(select: exp.Select, text: str) -> list[list[str]]:
    if all(column.table for column in _columns(select)):
        return [[]]
    own = {_table_name(table) for table in _own_tables(select)}
    places = [
        _surrounding_tables(node) for statement in parse_store_sql(text) for node in statement.walk() if node == select
    ]
    return [sorted(tables - own) for tables in places if tables is not None]


def _surrounding_tables(select: exp.Expr) -> set[str] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if not isinstance(select.root(), exp.Select | exp.SetOperation | exp.Insert | exp.Update | exp.Delete):
        return None
    sources = [source for query in _visible_outer_queries(select) for source in _sources(query)]
    if any(map(_may_hide_an_inserted_join, sources)):
        return None
    tables = [_table_name(source) for source in sources]
    known = {table for table in tables if table is not None}
    return None if None in tables else known


def _visible_outer_queries(select: exp.Expr) -> Iterator[exp.Expr]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    node = select
    while (parent := node.parent) is not None:
        declares_the_cte = isinstance(node, exp.With)
        if isinstance(parent, exp.Select | exp.Insert | exp.Update | exp.Delete) and not declares_the_cte:
            yield parent
        node = parent


def _may_hide_an_inserted_join(source: exp.Expr) -> bool:
    return _INSERTED_SQL in source.alias


def _outer_tables(select: exp.Select, text: str) -> str:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    own = {source.alias_or_name for source in select.find_all(exp.Table, exp.Subquery)}
    outer = {column.table for column in _columns(select)} - own - {""}
    named = {
        (name, found["table"])
        for found in _NAMED_TABLE.finditer(text)
        for name in (found["alias"], found["table"].rpartition(".")[2])
        if name in outer
    }
    return f"{sorted(outer)} {sorted(named)}"


def _bracketed(text: str, start_of_query: re.Pattern[str]) -> Iterator[str]:
    opened: list[int] = []
    for bracket in _BRACKET.finditer(text):
        if bracket["bracket"] == "(":
            opened.append(bracket.start())
        elif bracket["bracket"] == ")" and opened:
            start = opened.pop()
            if start_of_query.match(text, start) is not None:
                yield text[start + 1 : bracket.start()]


def _listed(names: Iterable[str]) -> str:
    return ", ".join(f"`{name}`" for name in sorted(set(names)))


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
        or not _has_known_values(condition)
    ):
        return None
    sources = [_source_of(column) for column in _columns(condition)]
    compared = condition.copy()
    for column, source in zip(_columns(compared), sources, strict=True):
        if source is None or (table := _table_name(source)) is None:
            return None
        _requalify(column, table)
    return compared.sql(dialect="postgres", comments=False)


def _requalify(column: exp.Column, table: str) -> None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    column.set("table", exp.to_identifier(table, quoted=True))
    column.set("this", exp.to_identifier(column.name.lower(), quoted=True))


def _has_known_values(condition: exp.Expr) -> bool:
    return _names_every_value(condition) and _UNKNOWN_SQL not in condition.sql(dialect="postgres", comments=False)


def _names_every_value(node: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return node.find(exp.Parameter) is None and all(
        sql_child(value, "this") is not None for value in node.find_all(exp.Placeholder)
    )


def _comparable_exists(condition: exp.Expr) -> str | None:
    columns = _columns(condition)
    if len(columns) < _MIN_EXISTS_COLUMN_USES or not all(column.table for column in columns):
        return None
    return _with_table_names((condition,))


def _comparable_lookup(select: exp.Select) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    parts = _lookup_parts(select)
    if len(_conditions_of(select)) < _MIN_LOOKUP_CONDITIONS:
        return None
    owns_every_column = _has_no_outer_query(select)
    if any(
        not column.table and not (owns_every_column and column.find_ancestor(exp.Select) is select)
        for column in _columns(*parts)
    ):
        return None
    return _with_table_names(parts)


def _conditions_of(select: exp.Select) -> list[exp.Expr]:
    where = sql_child(select, "where")
    if where is None or not _sources(select):
        return []
    clauses = [where, *(join for join in sql_children(select, "joins") if sql_child(join, "on") is not None)]
    return [part for clause in clauses for part in _and_parts(sql_child(clause, "on") or sql_child(clause, "this"))]


def _lookup_parts(select: exp.Select) -> tuple[exp.Expr, ...]:
    return tuple(part for key in ("from_", "joins", "where") for part in sql_children(select, key))


def _own_tables(select: exp.Select) -> list[exp.Expr]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return [source for source in _sources(select) if isinstance(source, exp.Table)]


def _and_parts(condition: exp.Expr | None) -> tuple[exp.Expr, ...]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if condition is None:
        return ()
    return tuple(condition.flatten()) if isinstance(condition, exp.And) else (condition,)


def _has_no_outer_query(select: exp.Select) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    outer = select.find_ancestor(exp.CTE, exp.Select, exp.Update, exp.Delete)
    while isinstance(outer, exp.Select) and not _sources(outer):
        outer = outer.find_ancestor(exp.CTE, exp.Select, exp.Update, exp.Delete)
    return outer is None or isinstance(outer, exp.CTE)


def _with_table_names(parts: Sequence[exp.Expr]) -> str | None:
    tables = _tables(*parts)
    if any(_table_name(table) is None for table in tables) or not all(map(_has_known_values, parts)):
        return None
    names = _table_names_of(_columns(*parts), own=frozenset(map(id, tables)))
    if names is None:
        return None
    compared = [part.copy() for part in parts]
    for column, name in zip(_columns(*compared), names, strict=True):
        _requalify(column, name)
    for table in _tables(*compared):
        table.set("alias", None)
    return " ".join(part.sql(dialect="postgres", comments=False) for part in compared)


def _table_names_of(columns: Iterable[exp.Column], *, own: frozenset[int]) -> list[str] | None:
    names: list[str] = []
    sources: dict[str, int] = {}
    for column in columns:
        if (source := _source_of(column)) is None or (table := _table_name(source)) is None:
            return None
        name = table if id(source) in own else f"outer {table}"
        if sources.setdefault(name, id(source)) != id(source):
            return None
        names.append(name)
    return names


def _reads_clock(node: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return isinstance(node, exp.CurrentTimestamp) or (
        isinstance(node, exp.Anonymous) and node.name.lower() in _CLOCK_FUNCTIONS
    )


def _columns(*parts: exp.Expr) -> list[exp.Column]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return [column for part in parts for column in part.find_all(exp.Column)]


def _tables(*parts: exp.Expr) -> list[exp.Table]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return [table for part in parts for table in part.find_all(exp.Table)]


def _source_of(column: exp.Column) -> exp.Expr | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    scope = column.find_ancestor(exp.Select, exp.Update, exp.Delete, exp.Insert)
    while scope is not None:
        named = [source for source in _sources(scope) if column.table in {"", source.alias_or_name}]
        if named or not column.table:
            return named[0] if len(named) == 1 else None
        scope = scope.find_ancestor(exp.Select, exp.Update, exp.Delete, exp.Insert)
    return None


def _table_name(source: exp.Expr) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    table = relation_key(source)
    ctes = {cte.alias for cte in source.root().find_all(exp.CTE)}
    return None if table is None or table[-1] in ctes else ".".join(table)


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
