import ast
from collections import defaultdict
from collections.abc import Mapping
from enum import StrEnum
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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory


_MIN_COLUMNS: Final = 3
_PATH: Final = "app/job_store.py"
_BY_NUMBER: Final = """\
from psycopg import AsyncConnection


async def load(conn: AsyncConnection, job_id: str) -> Job:
    async with conn.cursor() as cursor:
        await cursor.execute("SELECT name, attempts, failures FROM job WHERE id = %s", (job_id,))
        row = await cursor.fetchone()
    return Job(name=row[0], attempts=row[1], failures=row[2])
"""
_BY_NAME: Final = """\
from psycopg import AsyncConnection
from psycopg.rows import class_row


async def load(conn: AsyncConnection, job_id: str) -> Job | None:
    async with conn.cursor(row_factory=class_row(Job)) as cursor:
        await cursor.execute("SELECT name, attempts, failures FROM job WHERE id = %s", (job_id,))
        return await cursor.fetchone()
"""
_SCALAR: Final = """\
from psycopg import AsyncConnection


async def count(conn: AsyncConnection) -> int:
    async with conn.cursor() as cursor:
        await cursor.execute("SELECT count(*) FROM job")
        row = await cursor.fetchone()
    return Count(jobs=row[0], page=1, pages=1)
"""


_UNPACKED: Final = """\
from psycopg import AsyncConnection


async def due(conn: AsyncConnection) -> list[Job]:
    async with conn.cursor() as cursor:
        await cursor.execute("SELECT id, owner_id, queue FROM job WHERE due_at <= now()")
        rows = await cursor.fetchall()
    return [Job(id=job_id, owner_id=owner_id, queue=queue) for job_id, owner_id, queue in rows]
"""


class _Shape(StrEnum):
    ROW = "row"
    ROWS = "rows"


class _Origin(StrEnum):
    CURSOR = "cursor"
    QUERY_RESULT = "query result"


_ADVICE: Final[Mapping[_Origin, str]] = {
    _Origin.CURSOR: "let the driver match columns by name, for example with `class_row(Model)`.",
    _Origin.QUERY_RESULT: "give each selected expression an alias and read `result.named_results()`.",
}


class _Numbered(NamedTuple):
    columns: int
    origin: _Origin


class _Value(NamedTuple):
    source: ast.expr
    shape: _Shape


class _Unpacked(NamedTuple):
    names: tuple[ast.Name, ...]
    row: _Value


@final
class NoNumberedRowColumns(Rule):
    id = "no-numbered-row-columns"
    code = "SARJ835"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Read a fetched row's columns by name, not by number.",
        rationale=(
            "Code such as `Job(name=row[0], attempts=row[1], failures=row[2])` is right only while the query selects its "
            "columns in that order. A column added in the middle or moved gives each value the wrong name, and nothing "
            "fails when the types still fit."
        ),
        remediation=(
            "Let the driver match columns by name. With psycopg, use `row_factory=class_row(Model)`. With "
            "clickhouse-connect, give each selected expression an alias and read `result.named_results()`. With "
            "sqlite3, set `row_factory = sqlite3.Row` and read `row['name']`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a call with keyword arguments, or a dictionary with string keys, in which at least three "
                "values each read a different numbered column of one row. Also reports an assignment, loop or "
                "comprehension that unpacks a row into at least three names. One or two columns stay silent, and a name "
                "that starts with an underscore does not count."
            ),
            (
                "A row comes from `fetchone()`, `fetchall()`, `fetchmany()`, `.first_row` or `.result_rows`. It is "
                "followed through assignments, loops, comprehensions and slices in one module, but not through "
                "function parameters or `async for row in cursor`."
            ),
            "A name that is also bound to something else stays silent.",
            "A cursor opened with a `row_factory` other than `tuple_row` in the same function stays silent.",
            "Positional construction such as `Job(*row)`, tests, migrations and generated files are not checked.",
        ),
        examples={
            "columns-by-number": RuleExample(
                title="Three columns get their names from their position",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BY_NUMBER},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "columns-by-name": RuleExample(
                title="The row factory matches columns by name",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BY_NAME},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "unpacked-columns": RuleExample(
                title="Three columns are unpacked into names by position",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _UNPACKED},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "one-column": RuleExample(
                title="A query that returns one value",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SCALAR},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            context.generated
            or context.tree is None
            or is_test_path(path)
            or is_test_support_path(path)
            or "migrations" in {part.lower() for part in path.parts}
        ):
            return []
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.Call, ast.Dict):
            numbered = _numbered_columns(node, context)
            if numbered is None or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    f"{numbered.columns} values here are named after column numbers of a fetched row, so they are right "
                    f"only while the query keeps its column order; {_ADVICE[numbered.origin]}",
                    severity=Severity.WARNING,
                )
            )
        for node in context.nodes(ast.Assign, ast.For, ast.comprehension):
            if (
                (unpacked := _unpacked_row(node)) is None
                or (origin := _origin(unpacked.row, context.binding_inventory)) is None
                or context.suppressions.is_suppressed(unpacked.names[0].lineno, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    path,
                    unpacked.names[0].lineno,
                    unpacked.names[0].col_offset + 1,
                    self.code,
                    f"{len(unpacked.names)} names here take the columns of a fetched row by position, so they are right "
                    f"only while the query keeps its column order; {_ADVICE[origin]}",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _unpacked_row(node: ast.Assign | ast.For | ast.comprehension) -> _Unpacked | None:
    match node:
        case ast.Assign(targets=[ast.Tuple(elts=targets) | ast.List(elts=targets)], value=source):
            row = _Value(source, _Shape.ROW)
        case (
            ast.For(target=ast.Tuple(elts=targets) | ast.List(elts=targets), iter=rows)
            | ast.comprehension(target=ast.Tuple(elts=targets) | ast.List(elts=targets), iter=rows)
        ):
            row = _Value(rows, _Shape.ROWS)
        case _:
            return None
    names = tuple(target for target in targets if isinstance(target, ast.Name) and not target.id.startswith("_"))
    return _Unpacked(names, row) if len(names) >= _MIN_COLUMNS else None


def _numbered_columns(node: ast.Call | ast.Dict, context: PythonFileContext) -> _Numbered | None:
    values = _named_values(node)
    if len(values) < _MIN_COLUMNS:
        return None
    reads: dict[str, dict[int, ast.Name]] = defaultdict(dict)
    for value in values:
        for name, columns in _columns_read(value).items():
            if len(columns) == 1:
                reads[name].update(columns)
    found: _Numbered | None = None
    for columns in reads.values():
        if len(columns) < _MIN_COLUMNS or (found is not None and len(columns) <= found.columns):
            continue
        origins = [_origin(_Value(row, _Shape.ROW), context.binding_inventory) for row in columns.values()]
        if (origin := origins[0]) is not None and None not in origins:
            found = _Numbered(len(columns), origin)
    return found


def _named_values(node: ast.Call | ast.Dict) -> list[ast.expr]:
    match node:
        case ast.Call(keywords=keywords):
            return [keyword.value for keyword in keywords if keyword.arg is not None]
        case ast.Dict(keys=keys, values=values):
            return [
                value
                for key, value in zip(keys, values, strict=True)
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            ]


def _columns_read(value: ast.expr) -> dict[str, dict[int, ast.Name]]:
    columns: dict[str, dict[int, ast.Name]] = defaultdict(dict)
    for node in walk(value):
        match node:
            case ast.Subscript(value=ast.Name(id=name) as row, slice=ast.Constant(value=int() as column)):
                columns[name][column] = row
            case _:
                pass
    return columns


def _origin(row: _Value, inventory: BindingInventory) -> _Origin | None:
    pending = [row]
    visited: set[_Value] = set()
    fetched: _Origin | None = None
    while pending:
        value = _unwrap(pending.pop())
        if value is not None and (origin := _fetched_from(value)) is not None:
            if _names_columns(value.source, inventory):
                return None
            fetched = origin
            continue
        sources = None if value is None else _sources(value, inventory)
        if sources is None:
            return None
        pending += [source for source in sources if source not in visited]
        visited.update(sources)
    return fetched


def _fetched_from(value: _Value) -> _Origin | None:
    match value.shape, value.source:
        case (_Shape.ROW, ast.Call(func=ast.Attribute(attr="fetchone"))) | (
            _Shape.ROWS,
            ast.Call(func=ast.Attribute(attr="fetchall" | "fetchmany")),
        ):
            return _Origin.CURSOR
        case (_Shape.ROW, ast.Attribute(attr="first_row")) | (_Shape.ROWS, ast.Attribute(attr="result_rows")):
            return _Origin.QUERY_RESULT
        case _:
            return None


def _names_columns(fetch: ast.expr, inventory: BindingInventory) -> bool:
    match fetch:
        case ast.Call(func=ast.Attribute(value=ast.Name() as cursor)):
            return any(_sets_row_factory(opened) for opened in _openings(cursor, inventory))
        case _:
            return False


def _openings(cursor: ast.Name, inventory: BindingInventory) -> list[ast.expr]:
    block = inventory.parents.get(cursor)
    while block is not None:
        if isinstance(block, ast.With | ast.AsyncWith):
            for item in block.items:
                if isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == cursor.id:
                    return [item.context_expr]
        block = inventory.parents.get(block)
    bindings = inventory.bindings.get(_binding_scope(cursor, inventory), {}).get(cursor.id, ())
    parents = [inventory.parents.get(binding) for binding in bindings]
    return [parent.value for parent in parents if isinstance(parent, ast.Assign)]


def _sets_row_factory(opened: ast.expr) -> bool:
    match opened:
        case ast.Call(keywords=keywords):
            return any(keyword.arg == "row_factory" and not _is_tuple_row(keyword.value) for keyword in keywords)
        case _:
            return False


def _is_tuple_row(factory: ast.expr) -> bool:
    match factory:
        case ast.Name(id="tuple_row") | ast.Attribute(attr="tuple_row"):
            return True
        case _:
            return False


def _unwrap(value: _Value) -> _Value | None:
    match value.source:
        case (
            ast.Await(value=inner)
            | ast.NamedExpr(value=inner)
            | ast.Subscript(value=inner, slice=ast.Slice())
            | ast.Call(func=ast.Name(id="list" | "tuple" | "sorted" | "reversed"), args=[inner])
        ):
            return _unwrap(_Value(inner, value.shape))
        case ast.Subscript(value=inner):
            rows = _holding(inner, value.shape)
            return None if rows is None else _unwrap(rows)
        case _:
            return value


def _holding(rows: ast.expr, item: _Shape) -> _Value | None:
    return _Value(rows, _Shape.ROWS) if item is _Shape.ROW else None


def _sources(value: _Value, inventory: BindingInventory) -> list[_Value] | None:
    if not isinstance(value.source, ast.Name) or (scope := _binding_scope(value.source, inventory)) is None:
        return None
    sources: list[_Value] = []
    for binding in inventory.bindings[scope][value.source.id]:
        if _binds_nothing(binding, inventory):
            continue
        if (source := _bound_value(binding, value.shape, inventory)) is None:
            return None
        sources.append(source)
    return sources


def _binding_scope(name: ast.Name, inventory: BindingInventory) -> ast.AST | None:
    scope = inventory.scope(name)
    while scope is not None and name.id not in inventory.bindings.get(scope, {}):
        scope = inventory.scope(scope)
    return scope


def _binds_nothing(binding: ast.AST, inventory: BindingInventory) -> bool:
    match inventory.parents.get(binding):
        case ast.AnnAssign(value=None | ast.Constant(value=None)) | ast.Assign(value=ast.Constant(value=None)):
            return True
        case _:
            return False


def _bound_value(binding: ast.AST, shape: _Shape, inventory: BindingInventory) -> _Value | None:
    parent = inventory.parents.get(binding)
    match parent:
        case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value) | ast.NamedExpr(value=value):
            return _Value(value, shape)
        case ast.For(iter=rows) | ast.AsyncFor(iter=rows) | ast.comprehension(iter=rows):
            return _holding(rows, shape)
        case ast.List(elts=[_]) | ast.Tuple(elts=[_]):
            match inventory.parents.get(parent):
                case ast.Assign(value=rows):
                    return _holding(rows, shape)
                case _:
                    return None
        case _:
            return None
