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
from sarj_python_lint.rules._store_sql import (
    SQL_HOLE,
    imports_postgres_driver,
    parse_store_sql,
    sql_child,
    sql_children,
    string_expressions,
)


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


_CONFLICT: Final = re.compile(r"\bON\s+CONFLICT\b", re.IGNORECASE)
_PATH: Final = "app/tag_store.py"
_STORE: Final = '''\
from psycopg_pool import AsyncConnectionPool


class TagStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def upsert(self, name: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO tag (name) VALUES (%s)
                {conflict}
                RETURNING id
                """,
                (name,),
            )
'''


@final
class NoUpsertConflictKeyAssignment(Rule):
    id = "no-upsert-conflict-key-assignment"
    code = "SARJ846"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Leave the conflict key out of the SET list of ON CONFLICT DO UPDATE.",
        rationale=(
            "The conflicting row already has the proposed key, so `SET name = EXCLUDED.name` changes nothing. "
            "PostgreSQL still picks the row lock from the assigned columns: a column of a unique index makes the "
            "upsert lock the row `FOR UPDATE` instead of `FOR NO KEY UPDATE`. Every insert of a row that references "
            "it takes `FOR KEY SHARE`, so upsert and insert wait for each other's transaction, and can deadlock."
        ),
        remediation=(
            "Drop the assignment. If it only makes `RETURNING` give the existing row back, assign a column outside "
            "every unique index to itself, such as `SET created_at = tag.created_at`. The role needs UPDATE on that "
            "column."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks each string literal, f-string and template string that parses as PostgreSQL in modules that "
                "import psycopg, psycopg2, psycopg_pool or asyncpg, outside tests. SQL built from parts stays silent "
                "unless one part is a complete statement, and so does a key, column or table name filled in at run time."
            ),
            (
                "Reports only a listed conflict column that is set to the same column of `EXCLUDED` or of the target. "
                "`ON CONSTRAINT`, a partial index (`ON CONFLICT (...) WHERE`) and an expression such as "
                "`LOWER(email)` stay silent: the last two raise the lock only when another unique index has the column. "
                "Foreign keys are not known: where no table references the row, the assignment is only redundant."
            ),
            (
                "A type or collation where different values are equal, such as `citext`, makes the assignment store "
                "the new spelling. Suppress it there with that reason."
            ),
        ),
        examples={
            "sets-the-key": RuleExample(
                title="The no-op assignment locks the row against referencing inserts",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _STORE.format(conflict="ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "sets-another-column": RuleExample(
                title="A column outside every unique index keeps the weaker lock",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _STORE.format(conflict="ON CONFLICT (name) DO UPDATE SET created_at = tag.created_at")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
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
        return [
            Diagnostic(
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                f"`SET {column}` assigns the conflict key the value it already has, which makes this upsert block "
                "inserts of any rows that reference the row; drop it, or assign a column outside every unique index to "
                "itself.",
                severity=Severity.WARNING,
            )
            for node in string_expressions(context)
            for column in _reassigned_keys(node)
            if not any(
                context.suppressions.is_suppressed(line, self.code)
                for line in {node.lineno, node.end_lineno or node.lineno}
            )
        ]


def _reassigned_keys(node: ast.expr) -> tuple[str, ...]:
    text = sql_string_value(node, interpolation_placeholder=SQL_HOLE)
    if text is None or _CONFLICT.search(text) is None:
        return ()

    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return tuple(
        column
        for statement in parse_store_sql(text)
        for insert in statement.find_all(exp.Insert)
        for column in _reassigned(insert)
    )


def _reassigned(insert: exp.Expr) -> Iterator[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    conflict, target_table = sql_child(insert, "conflict"), sql_child(insert, "this")
    table = None if target_table is None else target_table.find(exp.Table)
    if conflict is None or table is None or sql_child(conflict, "index_predicate") is not None:
        return
    keys = frozenset(_plain_column(key) for key in sql_children(conflict, "conflict_keys"))
    if None in keys:
        return
    keys = frozenset(key for key in keys if key is not None and SQL_HOLE not in key)
    owners = frozenset(name for name in ("excluded", table.alias_or_name.lower()) if SQL_HOLE not in name)
    for assignment in sql_children(conflict, "expressions"):
        target, value = sql_child(assignment, "this"), sql_child(assignment, "expression")
        if (
            isinstance(target, exp.Column)
            and isinstance(value, exp.Column)
            and (name := _folded(target)) in keys
            and name == _folded(value)
            and value.table.lower() in owners
        ):
            yield target.name


def _plain_column(key: exp.Expr) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    column = sql_child(key, "this") if isinstance(key, exp.Ordered) else key
    return _folded(column) if isinstance(column, exp.Column) else None


def _folded(column: exp.Expr) -> str:
    identifier = sql_child(column, "this")
    return column.name if identifier is not None and identifier.args.get("quoted") else column.name.lower()
