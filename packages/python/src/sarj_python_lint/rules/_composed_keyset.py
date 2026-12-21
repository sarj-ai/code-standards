import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_names import assigned_values, is_none
from sarj_python_lint.rules._postgres import parse_postgres
from sarj_python_lint.rules._sql import strip_sql_noise
from sarj_python_lint.rules._store_sql import query_owner, sql_child, sql_children
from sarj_python_lint.rules._store_writes import own_nodes
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_execution_calls
from sarj_python_lint.sql_literals import format_sql_template


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Sequence

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


_SEEK_PARAMETER = "__sarj_keyset_seek__"


@dataclass(frozen=True, slots=True)
class ScalarCursorPredicate:
    node: ast.Constant
    column: str
    appended: bool


@dataclass(frozen=True, slots=True)
class _Seek:
    fragment: str
    parameters: str
    sql: str
    preceding_parameters: int
    codec: ast.Name
    column: str


def composed_scalar_seeks(
    candidates: Iterable[ScalarCursorPredicate], context: PythonFileContext
) -> Iterator[ScalarCursorPredicate]:
    executions: set[ast.Call] | None = None
    for candidate in candidates:
        execution = _seek_execution(candidate.node, candidate.column, context)
        if execution is None:
            continue
        if executions is None:
            executions = set(psycopg_execution_calls(context, include_injected=True, include_probes=False))
        if execution in executions:
            yield candidate


def _seek_execution(literal: ast.Constant, column: str, context: PythonFileContext) -> ast.Call | None:
    constructor = context.parents.get(literal)
    append = context.parents.get(constructor) if constructor is not None else None
    branch = context.parents.get(append) if append is not None else None
    block = context.parents.get(branch) if branch is not None else None
    if not isinstance(branch, ast.If) or not isinstance(
        block, ast.FunctionDef | ast.AsyncFunctionDef | ast.With | ast.AsyncWith
    ):
        return None
    index = block.body.index(branch)
    seek = _seek_binding(branch, append, block.body[max(0, index - 2) : index], column, context)
    return _page_execution(block.body[index + 1 :], seek, context) if seek is not None else None


def _seek_binding(
    branch: ast.If, append: ast.AST | None, initial: Sequence[ast.stmt], column: str, context: PythonFileContext
) -> _Seek | None:
    if not isinstance(branch.test, ast.Name) or branch.orelse:
        return None
    match branch.body:
        case [
            ast.AugAssign(target=ast.Name(id=fragment), op=ast.Add(), value=ast.Call()) as augmentation,
            ast.Expr(
                value=ast.Call(
                    func=ast.Attribute(value=ast.Name(id=parameters), attr="append"),
                    args=[
                        ast.Attribute(
                            value=ast.Call(
                                func=ast.Attribute(value=ast.Name() as codec), args=[ast.Name() as token], keywords=[]
                            ),
                            attr=attribute,
                        )
                    ],
                    keywords=[],
                )
            ),
        ] if augmentation is append and token.id == branch.test.id and attribute == column:
            pass
        case _:
            return None
    seek = _sql_text(augmentation.value, context)
    if (
        seek is None
        or seek.count("%s") != 1
        or not isinstance(context.static_resource_provenance.runtime_binding(token.id, token), ast.arg)
    ):
        return None
    definitions = {target.id: value for target, value in assigned_values(initial) if isinstance(target, ast.Name)}
    prefix = _sql_text(definitions.get(fragment), context)
    binds = definitions.get(parameters)
    if prefix is None or not isinstance(binds, ast.List) or any(isinstance(value, ast.Starred) for value in binds.elts):
        return None
    return _Seek(
        fragment, parameters, prefix + seek.replace("%s", f"%({_SEEK_PARAMETER})s"), len(binds.elts), codec, column
    )


def _page_execution(body: Sequence[ast.stmt], seek: _Seek, context: PythonFileContext) -> ast.Call | None:
    match body:
        case [
            ast.Expr(
                value=ast.Await(
                    value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id=receiver), attr="execute"),
                        args=[
                            ast.Call(func=ast.Attribute(attr="format", value=template)) as formatted,
                            ast.List(elts=[ast.Starred(value=ast.Name(id=expanded)), *other_binds])
                            | ast.Tuple(elts=[ast.Starred(value=ast.Name(id=expanded)), *other_binds]),
                        ],
                        keywords=[],
                    ) as execution
                )
            ),
            ast.Assign(
                targets=[ast.Name(id=rows)],
                value=ast.Await(
                    value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id=fetched_from), attr="fetchall"),
                        args=[],
                        keywords=[],
                    )
                ),
            ),
            *returned,
        ] if expanded == seek.parameters and fetched_from == receiver:
            pass
        case _:
            return None
    if any(isinstance(value, ast.Starred) for value in other_binds) or not _returns_timestamp_cursor(
        returned, rows, seek, context
    ):
        return None
    sql = _format_page(formatted, template, seek, context)
    return execution if sql is not None and _is_page_seek(sql, seek, len(other_binds)) else None


def _returns_timestamp_cursor(body: Sequence[ast.stmt], rows: str, seek: _Seek, context: PythonFileContext) -> bool:
    match body:
        case [*statements, ast.Return(value=ast.Call(keywords=fields))]:
            pass
        case _:
            return False
    writes = _name_writes(statements)
    if writes[rows]:
        return False
    returned_names = {field.value.id for field in fields if isinstance(field.value, ast.Name)}
    returned = _return_values(statements, returned_names, writes)
    page_rows = (returned_names & {rows}) | {
        name for name, value in returned.items() if writes[name] == 1 and _reads_page_rows(value, rows)
    }
    codec_binding = context.static_resource_provenance.runtime_binding(seek.codec.id, seek.codec)
    return codec_binding is not None and any(
        _encodes_timestamp(value, page_rows, codec_binding, seek.column, context) for value in returned.values()
    )


def _name_writes(statements: Sequence[ast.stmt]) -> Counter[str]:
    return Counter(
        node.id
        for statement in statements
        for node in own_nodes(statement)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del)
    )


def _return_values(statements: Sequence[ast.stmt], names: Collection[str], writes: Counter[str]) -> dict[str, ast.expr]:
    assignments: dict[str, list[ast.expr]] = defaultdict(list)
    for statement in statements:
        block = (
            statement.body
            if isinstance(statement, ast.If) and len(statement.body) == 1 and not statement.orelse
            else [statement]
        )
        for target, value in assigned_values(block):
            if isinstance(target, ast.Name) and target.id in names:
                assignments[target.id].append(value)
    returned: dict[str, ast.expr] = {}
    for name, values in assignments.items():
        present = [value for value in values if not is_none(value)]
        if writes[name] == len(values) and len(present) == 1:
            returned[name] = present[0]
    return returned


def _reads_page_rows(value: ast.expr, rows: str) -> bool:
    match value:
        case ast.Name(id=name) | ast.Subscript(value=ast.Name(id=name), slice=ast.Slice()):
            return name == rows
        case ast.IfExp(body=ast.Subscript(value=ast.Name(id=name), slice=ast.Slice()), orelse=ast.Name(id=other)):
            return name == rows == other
        case _:
            return False


def _encodes_timestamp(
    value: ast.expr, page_rows: Collection[str], codec: ast.AST, column: str, context: PythonFileContext
) -> bool:
    if not isinstance(value, ast.Call) or value.args or value.keywords or not isinstance(value.func, ast.Attribute):
        return False
    match value.func.value:
        case ast.Call(
            func=ast.Name() as encoder,
            args=[
                ast.Attribute(
                    value=ast.Subscript(value=ast.Name(id=items)),
                    attr=attribute,
                )
            ],
            keywords=[],
        ):
            return (
                items in page_rows
                and attribute == column
                and context.static_resource_provenance.runtime_binding(encoder.id, encoder) is codec
            )
        case _:
            return False


def _sql_text(expression: ast.expr | None, context: PythonFileContext) -> str | None:
    provenance = context.static_resource_provenance
    if isinstance(expression, ast.Name):
        binding = provenance.runtime_binding(expression.id, expression)
        expression = provenance.assignment_value(binding, expression) if isinstance(binding, ast.Name) else None
    if not isinstance(expression, ast.Call) or provenance.runtime_import_name(expression.func) != "psycopg.sql.SQL":
        return None
    match expression:
        case ast.Call(args=[ast.Constant(value=str() as text)], keywords=[]):
            return text
        case ast.Call(args=[ast.Attribute(value=ast.Name() as receiver, attr=field) as attribute], keywords=[]):
            scope = query_owner(attribute, context)
            owner, method = scope.owner, scope.method
            binding = provenance.runtime_binding(receiver.id, receiver)
            if (
                owner is None
                or method is None
                or not method.args.args
                or binding is not method.args.args[0]
                or any(
                    node.attr == field and isinstance(node.ctx, ast.Store | ast.Del)
                    for node in context.nodes(ast.Attribute)
                )
            ):
                return None
            values = [
                value
                for target, value in assigned_values(owner.body)
                if isinstance(target, ast.Name) and target.id == field
            ]
            match values:
                case [ast.Constant(value=str() as text)]:
                    return text
                case _:
                    return None
        case _:
            pass
    return None


def _format_page(formatted: ast.Call, template: ast.expr, seek: _Seek, context: PythonFileContext) -> str | None:
    text = _sql_text(template, context)
    if text is None or formatted.args:
        return None
    pieces: dict[str, str] = {}
    for keyword in formatted.keywords:
        part = (
            seek.sql
            if isinstance(keyword.value, ast.Name) and keyword.value.id == seek.fragment
            else _sql_text(keyword.value, context)
        )
        if keyword.arg is None or part is None:
            return None
        pieces[keyword.arg] = part
    return format_sql_template(text, (), pieces)


def _is_page_seek(sql: str, seek: _Seek, trailing_parameters: int) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- inspect only parsed pages.

    clean = strip_sql_noise(sql)
    before, marker, _ = clean.partition(f"%({_SEEK_PARAMETER})s")
    if not marker or clean.count(marker) != 1 or before.count("%s") != seek.preceding_parameters:
        return False
    select = _parsed_page(sql)
    return (
        select is not None
        and sum(1 for _ in select.find_all(exp.Placeholder)) == seek.preceding_parameters + 1 + trailing_parameters
        and _where_has_seek(select, seek.column)
    )


def _parsed_page(sql: str) -> exp.Select | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- parse only proven pagination candidates.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- malformed SQL abstains.

    try:
        parsed = parse_postgres(sql)
    except SqlglotError, RecursionError:
        return None
    match parsed:
        case [exp.Select() as select] if (
            isinstance(sql_child(select, "limit"), exp.Limit)
            and sql_child(select, "group") is None
            and sql_child(select, "distinct") is None
        ):
            return select
        case _:
            return None


def _where_has_seek(select: exp.Select, column: str) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- inspect only parsed pages.

    order = sql_child(select, "order")
    where = sql_child(select, "where")
    condition = sql_child(where, "this") if where is not None else None
    if order is None or condition is None:
        return False
    match order.expressions:
        case [exp.Ordered() as first, exp.Ordered() as second, *_]:
            leading, tiebreaker = sql_child(first, "this"), sql_child(second, "this")
        case _:
            return False
    if not isinstance(leading, exp.Column) or not isinstance(tiebreaker, exp.Column):
        return False
    leading_name = leading.name.casefold()
    if (
        leading_name != column
        or leading_name == tiebreaker.name.casefold()
        or any(part.args.get("quoted") for part in leading.parts)
        or any(sql_children(item, "expressions")[:1] == (leading,) for item in condition.find_all(exp.Tuple))
    ):
        return False
    comparisons = (exp.LT, exp.LTE) if first.args.get("desc") else (exp.GT, exp.GTE)
    conjuncts = condition.flatten() if isinstance(condition, exp.And) else (condition,)
    return any(
        isinstance(predicate, comparisons)
        and sql_child(predicate, "this") == leading
        and isinstance(parameter := sql_child(predicate, "expression"), exp.Placeholder)
        and parameter.name == _SEEK_PARAMETER
        for predicate in conjuncts
    )
