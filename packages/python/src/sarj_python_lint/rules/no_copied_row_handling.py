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
from sarj_python_lint.rules._store_sql import imports_postgres_driver, query_owner


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_EXECUTIONS: Final = frozenset({"execute", "executemany"})
_FETCHES: Final = frozenset({"fetchall", "fetchmany", "fetchone"})
_TRANSACTION_CALLS: Final = frozenset({"commit", "transaction"})
_SIMPLE_CALLS: Final = frozenset({"bool", "dict", "float", "frozenset", "int", "len", "list", "set", "str", "tuple"})
_ALLOWED_COPIES: Final = 2
_MIN_PARAMETERS: Final = 3
_RECEIVERS: Final = frozenset({"self", "cls"})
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
_REPEATED_VALUES: Final = """\
from psycopg_pool import AsyncConnectionPool

_LOANS = "SELECT count(*) FROM loan WHERE branch = %(branch)s AND shelf = %(shelf)s AND days > %(days)s"


class LoanStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def overdue(self, branch: str, shelf: str, days: int):
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_LOANS, {"branch": branch, "shelf": shelf, "days": days})
            return await cur.fetchone()

    async def close_shelf(self, branch: str, shelf: str, days: int) -> None:
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_LOANS, {"branch": branch, "shelf": shelf, "days": days})
            if await cur.fetchone() == (0,):
                await cur.execute("UPDATE shelf SET open = FALSE WHERE name = %s", (shelf,))
"""
_BOUND_VALUES: Final = """\
from string.templatelib import Template

from psycopg_pool import AsyncConnectionPool


def _loans(branch: str, shelf: str, days: int) -> Template:
    return t"SELECT count(*) FROM loan WHERE branch = {branch} AND shelf = {shelf} AND days > {days}"


class LoanStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def overdue(self, branch: str, shelf: str, days: int):
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_loans(branch, shelf, days))
            return await cur.fetchone()

    async def close_shelf(self, branch: str, shelf: str, days: int) -> None:
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(_loans(branch, shelf, days))
            if await cur.fetchone() == (0,):
                await cur.execute(t"UPDATE shelf SET open = FALSE WHERE name = {shelf}")
"""


type _Method = ast.FunctionDef | ast.AsyncFunctionDef


class _QueryRun(NamedTuple):
    statements: Sequence[ast.stmt]
    execution: ast.Call


class _SharedRun(NamedTuple):
    owner: ast.ClassDef | None
    statement: str
    parameters: str


class _RepeatedCall(NamedTuple):
    call: ast.Call
    parameters: int
    first: str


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
            "for a missing row, must then be made in every copy, and a copy that is missed still works. A shared "
            "statement that two methods run with the same written-out parameters has the same problem: a new parameter "
            "must reach both, and the copy that is missed fails only when it runs."
        ),
        remediation=(
            "Move the shared code to one private method that takes the query, such as "
            "`_read(self, matching: Template)` or `_update(self, id_, change: Template)`, and pass it the part that "
            "differs. Setters that callers always use together can become one update instead. For a statement run with "
            "the same parameters, write a function that returns it with its values bound, such as "
            "`def _loans(branch: str, shelf: str, days: int) -> Template`, and execute its result in both methods."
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
            (
                "Two methods or functions of a module also match when both pass `execute` or `executemany` the same "
                "statement and the same dict, tuple or list of at least three entries, written out in the call. The "
                "statement must be named: a module constant, an attribute of `self` or `cls`, or `SQL(...)` and "
                "`.format(...)` around such names. An attribute of `self` or `cls` is compared in one class only. A "
                "statement that uses a local name or a text written in the call, fewer parameters, and a repeat in "
                "the same method stay silent."
            ),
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
            "repeated-values": RuleExample(
                title="Two methods write out the parameters of one shared statement",
                outcome=ExampleOutcome.MATCH,
                files={"app/loan_store.py": _REPEATED_VALUES},
                focus_path="app/loan_store.py",
                expected_count=1,
                public=True,
                scenario="repeated-values",
            ),
            "bound-values": RuleExample(
                title="One function binds the parameters and both methods execute its result",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/loan_store.py": _BOUND_VALUES},
                focus_path="app/loan_store.py",
                expected_count=0,
                public=True,
                scenario="repeated-values",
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
            or context.source.count(".execute") < _ALLOWED_COPIES
            or not imports_postgres_driver(context)
        ):
            return []
        copied = [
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
        repeated = [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                f"This runs the same statement as `{first}` and writes out the same {parameters} parameters again; "
                "write one function that returns the statement with its values bound, and execute that in both.",
                severity=Severity.WARNING,
            )
            for call, parameters, first in _repeated_calls(context)
            if not context.suppressions.is_suppressed(call.lineno, self.code)
        ]
        return [*copied, *repeated]


def _repeated_calls(context: PythonFileContext) -> Iterator[_RepeatedCall]:
    first: dict[_SharedRun, _Method] = {}
    for call in sorted(context.nodes(ast.Call), key=lambda node: (node.lineno, node.col_offset)):
        match call:
            case ast.Call(
                func=ast.Attribute(attr=name),
                args=[
                    statement,
                    ast.Dict(values=values) | ast.Tuple(elts=values) | ast.List(elts=values) as parameters,
                ],
                keywords=[],
            ) if name in _EXECUTIONS and len(values) >= _MIN_PARAMETERS and _is_shared_statement(statement, context):
                scope = query_owner(call, context)
            case _:
                continue
        if scope.method is None:
            continue
        receiver = (
            scope.owner
            if any(isinstance(node, ast.Name) and node.id in _RECEIVERS for node in walk(statement))
            else None
        )
        earlier = first.setdefault(_SharedRun(receiver, ast.dump(statement), ast.dump(parameters)), scope.method)
        if earlier is not scope.method:
            yield _RepeatedCall(call, len(values), earlier.name)


def _is_shared_statement(statement: ast.expr, context: PythonFileContext) -> bool:
    nodes = [*walk(statement)]
    return not any(
        isinstance(node, ast.Constant | ast.JoinedStr | ast.TemplateStr | ast.Lambda) for node in nodes
    ) and all(node.id in _RECEIVERS or _is_module_name(node, context) for node in nodes if isinstance(node, ast.Name))


def _is_module_name(name: ast.Name, context: PythonFileContext) -> bool:
    binding = context.static_resource_provenance.runtime_binding(name.id, name)
    return binding is not None and query_owner(binding, context).method is None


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
