import ast
from collections import defaultdict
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
from sarj_python_lint.rules._ast_index import has_own_yield, walk
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._store_sql import imports_postgres_driver


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_EXECUTIONS: Final = frozenset({"execute", "executemany"})
_FETCHES: Final = frozenset({"fetchall", "fetchmany", "fetchone"})
_TRANSACTION_CALLS: Final = frozenset({"commit", "transaction"})
_SIMPLE_CALLS: Final = frozenset({"bool", "dict", "float", "frozenset", "int", "len", "list", "set", "str", "tuple"})
_ALLOWED_COPIES: Final = 2
_PATH: Final = "app/shelf_store.py"
_COPIED: Final = """\
from psycopg.rows import class_row
from psycopg_pool import AsyncConnectionPool

from app.shelves import Shelf, ShelfRow, UnknownShelfError


class ShelfStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def rename(self, shelf_id: str, name: str) -> Shelf:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(ShelfRow)) as cur:
            await cur.execute(t"UPDATE shelf SET name = {name} WHERE id = {shelf_id} RETURNING id, name, status")
            if (row := await cur.fetchone()) is None:
                raise UnknownShelfError(shelf_id)
            return row.to_shelf()

    async def set_status(self, shelf_id: str, status: str) -> Shelf:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(ShelfRow)) as cur:
            await cur.execute(t"UPDATE shelf SET status = {status} WHERE id = {shelf_id} RETURNING id, name, status")
            if (row := await cur.fetchone()) is None:
                raise UnknownShelfError(shelf_id)
            return row.to_shelf()

    async def set_capacity(self, shelf_id: str, units: int) -> Shelf:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(ShelfRow)) as cur:
            await cur.execute(t"UPDATE shelf SET capacity = {units} WHERE id = {shelf_id} RETURNING id, name, status")
            if (row := await cur.fetchone()) is None:
                raise UnknownShelfError(shelf_id)
            return row.to_shelf()
"""
_SHARED: Final = """\
from string.templatelib import Template

from psycopg.rows import class_row
from psycopg_pool import AsyncConnectionPool

from app.shelves import Shelf, ShelfRow, UnknownShelfError


class ShelfStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def rename(self, shelf_id: str, name: str) -> Shelf:
        return await self._update(shelf_id, t"name = {name}")

    async def set_status(self, shelf_id: str, status: str) -> Shelf:
        return await self._update(shelf_id, t"status = {status}")

    async def set_capacity(self, shelf_id: str, units: int) -> Shelf:
        return await self._update(shelf_id, t"capacity = {units}")

    async def _update(self, shelf_id: str, change: Template) -> Shelf:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(ShelfRow)) as cur:
            await cur.execute(t"UPDATE shelf SET {change:q} WHERE id = {shelf_id} RETURNING id, name, status")
            if (row := await cur.fetchone()) is None:
                raise UnknownShelfError(shelf_id)
            return row.to_shelf()
"""
_ONLY_FETCHED: Final = """\
from psycopg.rows import class_row
from psycopg_pool import AsyncConnectionPool

from app.shelves import Shelf


class ShelfStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def list_all(self) -> list[Shelf]:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(Shelf)) as cur:
            await cur.execute("SELECT id, name FROM shelf ORDER BY id")
            return await cur.fetchall()

    async def list_active(self) -> list[Shelf]:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(Shelf)) as cur:
            await cur.execute("SELECT id, name FROM shelf WHERE active ORDER BY id")
            return await cur.fetchall()

    async def list_idle(self) -> list[Shelf]:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(Shelf)) as cur:
            await cur.execute("SELECT id, name FROM shelf WHERE NOT active ORDER BY id")
            return await cur.fetchall()
"""


type _Method = ast.FunctionDef | ast.AsyncFunctionDef


class _QueryRun(NamedTuple):
    statements: Sequence[ast.stmt]
    execution: ast.Call


@final
class NoCopiedRowHandling(Rule):
    id = "no-copied-row-handling"
    code = "SARJ839"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Run a store's similar queries through one method.",
        rationale=(
            "When three methods of a store open a connection, run a query and convert its rows with the same code, "
            "only the SQL says what each one does. A change to that code, such as a cheaper way to read or a new error "
            "for a missing row, must then be made in every copy, and a copy that is missed still works."
        ),
        remediation=(
            "Move the shared code to one private method that takes the query, such as "
            "`_read(self, matching: Template)` or `_update(self, id_, change: Template)`, and pass it the part that "
            "differs. Setters that callers always use together can become one update instead."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares the methods of one class, outside tests, in a module that imports psycopg, psycopg2, "
                "psycopg_pool or asyncpg. Two copies are accepted; the third and each later one is reported."
            ),
            (
                "A method is compared from its only top-level `with` statement to its end, and that part must call "
                "`execute` or `executemany` once, on a name the `with` statement binds. The arguments of that call may "
                "differ, but not their number. Everything else must be equal, including local names."
            ),
            (
                "Outside the query, the code must raise, or call something other than a fetch, `commit`, `transaction`, "
                "a builtin such as `bool` or one function around the fetch. Methods that only commit, or only return the "
                "fetched rows or the row count, stay silent."
            ),
            "Generators, and copies in different classes, are not compared.",
        ),
        examples={
            "copied-update": RuleExample(
                title="Three updates each repeat the missing-row check and the conversion",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _COPIED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "shared-update": RuleExample(
                title="One method runs the update and the others pass what changes",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SHARED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "only-fetched": RuleExample(
                title="Methods that only return the fetched rows",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _ONLY_FETCHED},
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
            or context.source.count(".execute") <= _ALLOWED_COPIES
            or not imports_postgres_driver(context)
        ):
            return []
        return [
            Diagnostic(
                context.path,
                method.lineno,
                method.col_offset + 1,
                self.code,
                f"`{method.name}` runs its query and handles the rows with the same code as `{first.name}` and "
                f"`{second.name}`; move that code to one private method that takes the query.",
                severity=Severity.WARNING,
            )
            for owner in context.nodes(ast.ClassDef)
            for first, second, *copies in _same_handling(owner)
            for method in copies
            if not context.suppressions.is_suppressed(method.lineno, self.code)
        ]


def _same_handling(owner: ast.ClassDef) -> Iterator[Sequence[_Method]]:
    groups: defaultdict[str, list[_Method]] = defaultdict(list)
    for method in owner.body:
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) and (run := _query_run(method)) is not None:
            groups[_shape(run)].append(method)
    return (group for group in groups.values() if len(group) > _ALLOWED_COPIES)


def _query_run(method: _Method) -> _QueryRun | None:
    blocks = [index for index, statement in enumerate(method.body) if isinstance(statement, ast.With | ast.AsyncWith)]
    if len(blocks) != 1 or has_own_yield(method):
        return None
    match method.body[blocks[0] :]:
        case [ast.With(items=items) | ast.AsyncWith(items=items), *_] as statements:
            return _single_query(items, statements)
        case _:
            return None


def _single_query(items: Sequence[ast.withitem], statements: Sequence[ast.stmt]) -> _QueryRun | None:
    opened = frozenset(item.optional_vars.id for item in items if isinstance(item.optional_vars, ast.Name))
    nodes = [node for statement in statements for node in walk(statement)]
    executions = [node for node in nodes if isinstance(node, ast.Call) and _is_method_of(node, opened, _EXECUTIONS)]
    if len(executions) != 1:
        return None
    execution = executions[0]
    setup = {id(node) for part in (*items, execution) for node in walk(part)}
    handled = any(_handles_rows(node, opened) for node in nodes if id(node) not in setup)
    return _QueryRun(statements, execution) if handled else None


def _is_method_of(call: ast.Call, receivers: frozenset[str], names: frozenset[str]) -> bool:
    match call.func:
        case ast.Attribute(value=ast.Name(id=receiver), attr=name):
            return receiver in receivers and name in names
        case _:
            return False


def _handles_rows(node: ast.AST, opened: frozenset[str]) -> bool:
    match node:
        case ast.Raise():
            return True
        case ast.Call(func=ast.Attribute(attr=name)):
            return name not in _FETCHES | _TRANSACTION_CALLS
        case ast.Call(func=ast.Name(id=name)) if name in _SIMPLE_CALLS:
            return False
        case (
            ast.Call(args=[ast.Await(value=ast.Call() as fetch)], keywords=[])
            | ast.Call(args=[ast.Call() as fetch], keywords=[])
        ):
            return not _is_method_of(fetch, opened, _FETCHES)
        case ast.Call():
            return True
        case _:
            return False


def _shape(run: _QueryRun) -> str:
    call = run.execution
    masked = f"{ast.dump(call.func)}[{len(call.args)}, {len(call.keywords)}]"
    return "".join(ast.dump(statement) for statement in run.statements).replace(ast.dump(call), masked)
