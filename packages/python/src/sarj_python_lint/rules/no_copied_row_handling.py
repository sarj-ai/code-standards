import ast
from collections import defaultdict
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
from sarj_python_lint.rules._ast_index import has_own_yield, walk
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._postgres import parse_postgres
from sarj_python_lint.rules._store_sql import imports_postgres_driver, query_owner


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_EXECUTIONS: Final = frozenset({"execute", "executemany"})
_FETCHES: Final = frozenset({"fetchall", "fetchmany", "fetchone"})
_TRANSACTION_CALLS: Final = frozenset({"commit", "transaction"})
_SIMPLE_CALLS: Final = frozenset({"bool", "dict", "float", "frozenset", "int", "len", "list", "set", "str", "tuple"})
_ALLOWED_COPIES: Final = 2
_MIN_PARAMETERS: Final = 3
_RECEIVERS: Final = frozenset({"self", "cls"})
_CONDITIONS: Final = ("where", "order", "limit", "offset")
_SHARED_CLAUSES: Final = frozenset({"expressions", "distinct", "from_", "joins"})
_FORMAT_FIELD: Final = re.compile(r"(?<!\{)\{([A-Za-z_]\w*)\}(?!\})")
_LOCAL_PART: Final = "__sarj_local_part__"
_SHARED_PART: Final = "__sarj_shared_part_"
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
_COPIED_READ: Final = """\
from psycopg.rows import class_row
from psycopg.sql import SQL
from psycopg_pool import AsyncConnectionPool

from app.shelves import Shelf

_FIELDS = SQL("id::text, name, status, capacity")


class ShelfStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, shelf_id: str) -> Shelf | None:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(Shelf)) as cur:
            await cur.execute(t"SELECT {_FIELDS:q} FROM shelf WHERE id = {shelf_id}")
            return await cur.fetchone()

    async def list_all(self) -> list[Shelf]:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(Shelf)) as cur:
            await cur.execute(t"SELECT {_FIELDS:q} FROM shelf ORDER BY name")
            return await cur.fetchall()

    async def list_by_status(self, status: str) -> list[Shelf]:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(Shelf)) as cur:
            await cur.execute(t"SELECT {_FIELDS:q} FROM shelf WHERE status = {status} ORDER BY name")
            return await cur.fetchall()
"""
_SHARED_READ: Final = """\
from string.templatelib import Template

from psycopg.rows import class_row
from psycopg.sql import SQL
from psycopg_pool import AsyncConnectionPool

from app.shelves import Shelf

_FIELDS = SQL("id::text, name, status, capacity")


class ShelfStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, shelf_id: str) -> Shelf | None:
        shelves = await self._read(t"WHERE id = {shelf_id}")
        return shelves[0] if shelves else None

    async def list_all(self) -> list[Shelf]:
        return await self._read(t"ORDER BY name")

    async def list_by_status(self, status: str) -> list[Shelf]:
        return await self._read(t"WHERE status = {status} ORDER BY name")

    async def _read(self, matching: Template) -> list[Shelf]:
        async with self._pool.connection() as conn, conn.cursor(row_factory=class_row(Shelf)) as cur:
            await cur.execute(t"SELECT {_FIELDS:q} FROM shelf {matching:q}")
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
    opening: str
    fetches_once: bool
    handles_rows: bool


class _SharedRead(NamedTuple):
    opening: str
    execution: str
    select: str


class _Copy(NamedTuple):
    method: _Method
    message: str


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
            "must reach both, and the copy that is missed fails only when it runs. Three reads that open the same "
            "cursor and run the same `SELECT`, apart from its conditions, repeat all but the one line that tells them "
            "apart."
        ),
        remediation=(
            "Move the shared code to one private method that takes the query, such as "
            "`_read(self, matching: Template)` or `_update(self, id_, change: Template)`, and pass it the part that "
            "differs. A read of one row can take the first row of that method's list. "
            "Setters that callers always use together can become one update instead. For a statement run with "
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
                "row count, stay silent. Methods that only return the fetched rows are compared by their `SELECT`."
            ),
            (
                "Reads match when the `with` statement, the row factory, the selected columns, the table and the joins are "
                "equal and only `WHERE`, `ORDER BY`, `LIMIT` or `OFFSET` differ. What happens to the fetched rows may "
                "differ. The SQL must be written in the call, as a string, a template or `SQL(...)` with named "
                "`.format(...)` fields. A read with a common table expression, a set operation, grouping, a row lock or "
                "a value or local name before its conditions stays silent."
            ),
            "Generators, and copies in different classes, are not compared.",
            (
                "Two methods or functions of a module also match when both pass `execute` or `executemany` the same "
                "statement and the same dict, tuple or list of at least three entries, written out in the call. The "
                "statement must be named: a module constant, an attribute of `self` or `cls`, or `SQL(...)` and "
                "`.format(...)` around such names. An attribute of `self` or `cls` is compared in one class only. A "
                "statement that uses a local name or a text written in the call, fewer parameters, and a repeat in "
                "the same method stay silent. So does a tuple or list of different plain names, such as "
                "`(branch, shelf, day)`: a function with the values bound would be called with that same list."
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
            "copied-read": RuleExample(
                title="Three reads differ only in their conditions",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _COPIED_READ},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                scenario="copied-read",
            ),
            "shared-read": RuleExample(
                title="One method runs the read and the others pass their conditions",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SHARED_READ},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="copied-read",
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
                copy.method.lineno,
                copy.method.col_offset + 1,
                self.code,
                copy.message,
                severity=Severity.WARNING,
            )
            for owner in context.nodes(ast.ClassDef)
            for copy in _copies(owner, context)
            if not context.suppressions.is_suppressed(copy.method.lineno, self.code)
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
            ) if (
                name in _EXECUTIONS
                and len(values) >= _MIN_PARAMETERS
                and not _only_different_names(parameters)
                and _is_shared_statement(statement, context)
            ):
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


def _only_different_names(parameters: ast.expr) -> bool:
    match parameters:
        case ast.Tuple(elts=values) | ast.List(elts=values):
            return len({value.id for value in values if isinstance(value, ast.Name)}) == len(values)
        case _:
            return False


def _is_shared_statement(statement: ast.expr, context: PythonFileContext) -> bool:
    nodes = [*walk(statement)]
    return not any(
        isinstance(node, ast.Constant | ast.JoinedStr | ast.TemplateStr | ast.Lambda) for node in nodes
    ) and all(node.id in _RECEIVERS or _is_module_name(node, context) for node in nodes if isinstance(node, ast.Name))


def _is_module_name(name: ast.Name, context: PythonFileContext) -> bool:
    binding = context.static_resource_provenance.runtime_binding(name.id, name)
    return binding is not None and query_owner(binding, context).method is None


def _copies(owner: ast.ClassDef, context: PythonFileContext) -> Iterator[_Copy]:
    handling: defaultdict[str, list[_Method]] = defaultdict(list)
    reads: defaultdict[_SharedRead, list[_Method]] = defaultdict(list)
    for method in owner.body:
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or (run := _query_run(method)) is None:
            continue
        if run.handles_rows:
            handling[_shape(run)].append(method)
        if (read := _shared_read(run, context)) is not None:
            reads[read].append(method)
    reported: set[_Method] = set()
    for first, second, *copies in _repeated(handling.values()):
        reported.update(copies)
        for method in copies:
            yield _Copy(
                method,
                f"`{method.name}` runs its query and handles the rows with the same code as `{first.name}` and "
                f"`{second.name}`; move that code to one private method that takes the query.",
            )
    for first, second, *copies in _repeated(reads.values()):
        for method in copies:
            if method not in reported:
                yield _Copy(
                    method,
                    f"`{method.name}` repeats the query of `{first.name}` and `{second.name}` and changes only its "
                    "conditions; move the read to one private method that takes the conditions.",
                )


def _repeated(groups: Iterable[Sequence[_Method]]) -> Iterator[Sequence[_Method]]:
    return (group for group in groups if len(group) > _ALLOWED_COPIES)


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
    match _calls_on(opened, _EXECUTIONS, statements):
        case [execution]:
            pass
        case _:
            return None
    setup = {id(node) for part in (*items, execution) for node in walk(part)}
    handled = (node for statement in statements for node in walk(statement) if id(node) not in setup)
    return _QueryRun(
        statements,
        execution,
        opening="".join(ast.dump(item) for item in items),
        fetches_once=len(_calls_on(opened, _FETCHES, statements)) == 1,
        handles_rows=any(_handles_rows(node, opened) for node in handled),
    )


def _calls_on(receivers: frozenset[str], names: frozenset[str], statements: Sequence[ast.stmt]) -> list[ast.Call]:
    return [
        node
        for statement in statements
        for node in walk(statement)
        if isinstance(node, ast.Call) and _is_method_of(node, receivers, names)
    ]


def _shared_read(run: _QueryRun, context: PythonFileContext) -> _SharedRead | None:
    match run.execution:
        case ast.Call(func=ast.Attribute(attr="execute") as execute, args=[query, *_], keywords=options) if (
            run.fetches_once
        ):
            text = _read_text(query, context)
        case _:
            return None
    select = None if text is None else _without_conditions(text)
    if select is None:
        return None
    return _SharedRead(run.opening, "".join(ast.dump(part) for part in (execute, *options)), select)


def _read_text(query: ast.expr, context: PythonFileContext) -> str | None:
    match query:
        case ast.Constant(value=str() as text):
            return text
        case ast.JoinedStr(values=values) | ast.TemplateStr(values=values):
            return "".join(
                part.value
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
                else _part_name(part.value, context)
                if isinstance(part, ast.FormattedValue | ast.Interpolation)
                else _LOCAL_PART
                for part in values
            )
        case ast.Call(func=ast.Name(id="SQL"), args=[inner], keywords=[]):
            return _read_text(inner, context)
        case ast.Call(func=ast.Attribute(value=inner, attr="format"), args=[], keywords=fields):
            names = {field.arg: _part_name(field.value, context) for field in fields if field.arg is not None}
            text = _read_text(inner, context)
            return None if text is None else _FORMAT_FIELD.sub(lambda field: names.get(field[1], _LOCAL_PART), text)
        case _:
            return None


def _part_name(part: ast.expr, context: PythonFileContext) -> str:
    if not _is_shared_statement(part, context):
        return _LOCAL_PART
    return f"{_SHARED_PART}{ast.dump(part).encode().hex()}__"


def _without_conditions(text: str) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only a read written in the call is parsed.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- malformed SQL abstains.

    try:
        match parse_postgres(text):
            case [exp.Select() as select]:
                pass
            case _:
                return None
    except SqlglotError, RecursionError:
        return None
    for clause in _CONDITIONS:
        select.set(clause, None)
    clauses = {clause.arg_key for clause in select.iter_expressions()}
    shared = select.sql(dialect="postgres", comments=False)
    if (
        "from_" not in clauses
        or not clauses <= _SHARED_CLAUSES
        or _LOCAL_PART in shared
        or select.find(exp.Placeholder, exp.Parameter) is not None
    ):
        return None
    return shared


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
