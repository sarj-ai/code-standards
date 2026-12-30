import ast
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._store_sql import SQL_HOLE, relation_key, sql_child, sql_children, store_queries
from sarj_python_lint.rules._store_writes import sql_identifier


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._store_sql import StoreQuery
    from sarj_python_lint.rules._store_writes import Function


_COPIES: Final = 2
_MIN_COLUMNS: Final = 2
_GIVEN_ROW_CLAUSES: Final = frozenset({"expressions", "from_", "order"})


class RepeatedInsert(NamedTuple):
    method: Function
    earlier: Function
    table: str


class _Insert(NamedTuple):
    table: tuple[str, ...]
    values: frozenset[tuple[str, exp.Expr]]
    conflict: exp.Expr | None


def repeated_inserts(owner: ast.ClassDef, context: PythonFileContext) -> Iterator[RepeatedInsert]:
    if context.source.lower().count("insert") < _COPIES:
        return
    first: dict[_Insert, StoreQuery] = {}
    queries = [query for query in store_queries(context) if query.owner is owner]
    for query in sorted(queries, key=lambda found: (found.execution.lineno, found.execution.col_offset)):
        if query.method is None or (insert := _insert_of_given_rows(query.statement)) is None:
            continue
        earlier = first.setdefault(insert, query)
        if earlier.method is None or earlier.method is query.method or earlier.node is query.node:
            continue
        yield RepeatedInsert(query.method, earlier.method, ".".join(insert.table))


def _insert_of_given_rows(statement: exp.Expr) -> _Insert | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    target = sql_child(statement, "this")
    if not isinstance(statement, exp.Insert) or not isinstance(target, exp.Schema) or sql_child(statement, "with_"):
        return None
    table = relation_key(sql_child(target, "this"))
    columns = [sql_identifier(column) for column in sql_children(target, "expressions")]
    values = _given_values(sql_child(statement, "expression")) or []
    conflict = sql_child(statement, "conflict")
    if (
        table is None
        or not _MIN_COLUMNS <= len(columns) == len(values)
        or (conflict is not None and _depends_on_other_values(conflict))
    ):
        return None
    named = frozenset((column, value) for column, value in zip(columns, values, strict=True) if column is not None)
    return _Insert(table, named, conflict) if len(named) == len(columns) else None


def _given_values(source: exp.Expr | None) -> list[exp.Expr] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    match source:
        case exp.Values():
            rows = sql_children(source, "expressions")
            cells = sql_children(rows[0], "expressions") if len(rows) == 1 else ()
            arrays = False
        case exp.Select() if {child.arg_key for child in source.iter_expressions()} <= _GIVEN_ROW_CLAUSES:
            rows = sql_child(source, "from_")
            if rows is not None and not _is_given_arrays(sql_child(rows, "this")):
                return None
            cells = sql_children(source, "expressions")
            arrays = rows is not None
        case _:
            return None
    values = [_value(cell, arrays=arrays) for cell in cells]
    known = [value for value in values if value is not None]
    return known if len(known) == len(values) else None


def _is_given_arrays(rows: exp.Expr | None) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return isinstance(rows, exp.Unnest) and all(
        array.find(exp.Column, exp.Query) is None for array in sql_children(rows, "expressions")
    )


def _value(cell: exp.Expr, *, arrays: bool) -> exp.Expr | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    while isinstance(cell, exp.Cast) and (inner := sql_child(cell, "this")) is not None:
        cell = inner
    if isinstance(cell, exp.Placeholder) or (arrays and isinstance(cell, exp.Column) and SQL_HOLE not in cell.name):
        return exp.Placeholder()
    return None if _depends_on_other_values(cell) or cell.find(exp.Column, exp.Query) is not None else cell


def _depends_on_other_values(expression: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return expression.find(exp.Placeholder) is not None or any(
        SQL_HOLE in identifier.name for identifier in expression.find_all(exp.Identifier)
    )
