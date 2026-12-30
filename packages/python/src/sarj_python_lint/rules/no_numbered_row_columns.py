import ast
from collections import defaultdict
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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory


_MIN_COLUMNS: Final = 3
_SUBSCRIPTS_FROM_A_ROW: Final = 1
_SUBSCRIPTS_FROM_ROWS: Final = 2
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
                "values each read a different numbered column of one row. One or two numbered columns stay silent."
            ),
            (
                "A row comes from `fetchone()`, `fetchall()`, `fetchmany()`, `.first_row` or `.result_rows`. It is "
                "followed through assignments, loops, comprehensions and slices in one module, but not through "
                "function parameters or `async for row in cursor`."
            ),
            "A name that is also bound to something else stays silent.",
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
            count = _numbered_columns(node, context)
            if count < _MIN_COLUMNS or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    f"{count} values here are named after column numbers of a fetched row, so they are right only while "
                    "the query keeps its column order; let the driver match columns by name, for example with "
                    "`class_row(Model)`.",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _numbered_columns(node: ast.Call | ast.Dict, context: PythonFileContext) -> int:
    values = _named_values(node)
    if len(values) < _MIN_COLUMNS:
        return 0
    reads: dict[str, dict[int, ast.Name]] = defaultdict(dict)
    for value in values:
        for name, columns in _columns_read(value).items():
            if len(columns) == 1:
                reads[name].update(columns)
    fetched_rows = [
        columns
        for columns in reads.values()
        if all(
            _subscripts_to_a_column(row, context.binding_inventory) == _SUBSCRIPTS_FROM_A_ROW
            for row in columns.values()
        )
    ]
    return max(map(len, fetched_rows), default=0)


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


def _subscripts_to_a_column(
    value: ast.expr, inventory: BindingInventory, seen: frozenset[ast.AST] = frozenset()
) -> int | None:
    match value:
        case ast.Call(func=ast.Attribute(attr="fetchone")) | ast.Attribute(attr="first_row"):
            return _SUBSCRIPTS_FROM_A_ROW
        case ast.Call(func=ast.Attribute(attr="fetchall" | "fetchmany")) | ast.Attribute(attr="result_rows"):
            return _SUBSCRIPTS_FROM_ROWS
        case (
            ast.Await(value=inner)
            | ast.NamedExpr(value=inner)
            | ast.Subscript(value=inner, slice=ast.Slice())
            | ast.Call(func=ast.Name(id="list" | "tuple" | "sorted" | "reversed"), args=[inner])
        ):
            return _subscripts_to_a_column(inner, inventory, seen)
        case ast.Subscript(value=inner):
            return _subscripts_from_an_item(inner, inventory, seen)
        case ast.Name():
            return _subscripts_from_a_name(value, inventory, seen)
        case _:
            return None


def _subscripts_from_an_item(value: ast.expr, inventory: BindingInventory, seen: frozenset[ast.AST]) -> int | None:
    count = _subscripts_to_a_column(value, inventory, seen)
    return None if count is None else count - 1


def _subscripts_from_a_name(name: ast.Name, inventory: BindingInventory, seen: frozenset[ast.AST]) -> int | None:
    scope = inventory.scope(name)
    while scope is not None and name.id not in inventory.bindings.get(scope, {}):
        scope = inventory.scope(scope)
    if scope is None:
        return None
    counts = {
        _subscripts_from_a_binding(binding, inventory, seen | {binding})
        for binding in inventory.bindings[scope][name.id]
        if binding not in seen and not _binds_nothing(binding, inventory)
    }
    return counts.pop() if len(counts) == 1 else None


def _binds_nothing(binding: ast.AST, inventory: BindingInventory) -> bool:
    match inventory.parents.get(binding):
        case ast.AnnAssign(value=None | ast.Constant(value=None)) | ast.Assign(value=ast.Constant(value=None)):
            return True
        case _:
            return False


def _subscripts_from_a_binding(binding: ast.AST, inventory: BindingInventory, seen: frozenset[ast.AST]) -> int | None:
    parent = inventory.parents.get(binding)
    match parent:
        case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value) | ast.NamedExpr(value=value):
            return _subscripts_to_a_column(value, inventory, seen)
        case ast.For(iter=rows) | ast.AsyncFor(iter=rows) | ast.comprehension(iter=rows):
            return _subscripts_from_an_item(rows, inventory, seen)
        case ast.List(elts=[_]) | ast.Tuple(elts=[_]):
            match inventory.parents.get(parent):
                case ast.Assign(value=rows):
                    return _subscripts_from_an_item(rows, inventory, seen)
                case _:
                    return None
        case _:
            return None
