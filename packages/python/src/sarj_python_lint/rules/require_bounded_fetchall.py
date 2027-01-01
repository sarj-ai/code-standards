import ast
from dataclasses import dataclass
from operator import itemgetter
import sys
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._query_shape import SELECT_SHAPE, QueryShape, clean_sql
from sarj_python_lint.rules._sql import sql_string_value
from sarj_python_lint.rules._validator_hook_shapes import imported_functions
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import helper_query


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_MAX_NAME_HOPS: Final = 3
_MAX_SQL_CHARS: Final = 50_000
_END_OF_MODULE: Final = sys.maxsize
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@final
class RequireBoundedFetchall(ProjectRule):
    id = "require-bounded-fetchall"
    code = "SARJ800"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A fetchall() over a SELECT with no LIMIT and no key equality should bound its result.",
        rationale=(
            "`fetchall()` loads every matching row into memory before the caller sees the first one. A table that "
            "is small today grows with usage, so an unbounded read becomes a latency and memory problem long after "
            "the code was written."
        ),
        remediation=(
            "Add a LIMIT with keyset pagination, stream the rows with a server-side cursor, or filter on a key. "
            "Keep a deliberately small closed-table read with an exact suppression that names why it stays small."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only a `fetchall()` whose SQL can be recovered as a fully static string, directly or through a local or "
                "module-level name or `SQL(...)`, is analyzed. Dynamic SQL abstains: f-strings with substitutions, "
                "`.format(...)` templates, `%` formatting, and names that are parameters, imports, loop or "
                "context-manager targets or are extended with `+=`. Statements over 50,000 characters abstain. Roughly half of the "
                "`fetchall()` calls in a large consumer repo fall in that group, so a quiet run does not prove a "
                "codebase is bounded."
            ),
            (
                "A LIMIT or FETCH FIRST anywhere in the statement counts, including inside a CTE or lateral subquery. The "
                "rule does not check that the limited part is the one that feeds the result."
            ),
            (
                "A read bounded by a caller-supplied array (`= ANY(%s)`, `IN (%s)`, `UNNEST(%s)`), a single-row "
                "aggregate in the projection, a non-SELECT statement and a top-level conjunctive equality, ANY or "
                "IN filter on a key-named column (`id`, `uuid`, `slug`, `*_id`, `*_uuid`, `*_key`) count as "
                "bounded. As with LIMIT, an array bound counts anywhere in the statement, including a subquery."
            ),
            (
                "Uniqueness is not schema-proven: a filter on `owner_id` can still match many rows, and a closed table "
                "that is small by design is reported unless suppressed. An OR between key filters, a "
                "parenthesized or quoted key column and a reversed `%s = id` comparison are reported. Only the first "
                "top-level WHERE is read, so a key filter in the first branch of a UNION passes the whole statement."
            ),
            (
                "A t-string passed with a call to an imported function of the same project is read when that function's "
                "own body calls `fetchall()`. Helpers that only forward to another function are not followed."
            ),
            "Test, test-support and generated modules are excluded.",
        ),
        examples={
            "fetches-the-whole-table": RuleExample(
                title="Every row of a table is loaded",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/report_store.py": (
                        "async def list_reports(connection):\n"
                        '    cursor = await connection.execute("SELECT id, title FROM report WHERE status = %s", ("open",))\n'
                        "    return await cursor.fetchall()\n"
                    )
                },
                focus_path="app/report_store.py",
                expected_count=1,
                public=True,
            ),
            "limit-bounds-the-read": RuleExample(
                title="A LIMIT bounds the read",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/report_store.py": (
                        "async def list_reports(connection, after):\n"
                        "    cursor = await connection.execute(\n"
                        '        "SELECT id, title FROM report WHERE id > %s ORDER BY id LIMIT 100", (after,)\n'
                        "    )\n"
                        "    return await cursor.fetchall()\n"
                    )
                },
                focus_path="app/report_store.py",
                expected_count=0,
                public=True,
            ),
            "key-filter-bounds-the-read": RuleExample(
                title="A key filter bounds the read",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/report_store.py": (
                        "async def list_for_owner(connection, owner_id):\n"
                        '    cursor = await connection.execute("SELECT id, title FROM report WHERE owner_id = %s", (owner_id,))\n'
                        "    return await cursor.fetchall()\n"
                    )
                },
                focus_path="app/report_store.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if is_test_path(context.path) or context.generated or tree is None:
            return []
        diagnostics = [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=(
                    "`fetchall()` reads a SELECT with no LIMIT and no equality on a key column; add a LIMIT with "
                    "keyset pagination, stream the cursor, or suppress with the reason the table stays small."
                ),
            )
            for call in context.nodes(ast.Call)
            if _is_unbounded_fetchall(call, context.parents, tree) or _is_unbounded_helper_read(call, context, tree)
        ]
        diagnostics.sort(key=lambda diagnostic: (diagnostic.line, diagnostic.col))
        return diagnostics


@dataclass(frozen=True, slots=True)
class _Resolved:
    value: ast.expr
    scope: ast.AST
    before: int


def _is_unbounded_helper_read(call: ast.Call, context: PythonFileContext, module: ast.Module) -> bool:
    if (
        not isinstance(call.func, ast.Name)
        or (query := helper_query(call, context)) is None
        or not any(_fetches_all(function) for function in imported_functions(call.func, context))
    ):
        return False
    return _reads_without_bound(query, _Resolved(query, _enclosing_scope(call, context.parents), call.lineno), module)


def _fetches_all(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(isinstance(node, ast.Attribute) and node.attr == "fetchall" for node in walk_ast(function))


def _is_unbounded_fetchall(call: ast.Call, parents: Mapping[ast.AST, ast.AST], module: ast.Module) -> bool:
    if not (isinstance(call.func, ast.Attribute) and call.func.attr == "fetchall" and not call.args):
        return False
    scope = _enclosing_scope(call, parents)
    if (execution := _executed_call(call.func.value, call, scope)) is None or (
        argument := _sql_argument(execution)
    ) is None:
        return False
    return _reads_without_bound(argument, _Resolved(argument, scope, execution.lineno + 1), module)


def _reads_without_bound(query: ast.expr, where: _Resolved, module: ast.Module) -> bool:
    text = _static_sql(query, where, module, 0)
    if text is None or len(text) > _MAX_SQL_CHARS:
        return False
    sql = clean_sql(text)
    if SELECT_SHAPE.search(sql) is None and not sql.lstrip().upper().startswith("WITH"):
        return False
    shape = QueryShape.of(sql)
    return not (
        shape.main_verb() != "SELECT"
        or shape.has_bound()
        or shape.is_input_bounded()
        or shape.is_single_row()
        or shape.pins_key_like()
    )


def _enclosing_scope(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> ast.AST:
    current: ast.AST | None = parents.get(node)
    while current is not None:
        if isinstance(current, _SCOPES):
            return current
        current = parents.get(current)
    return node


def _local_statements(scope: ast.AST) -> Iterator[ast.stmt]:
    pending: list[ast.AST] = list(child_nodes(scope))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.stmt):
            yield node
            if isinstance(node, _NESTED_SCOPES):
                continue
        pending.extend(child_nodes(node))


def _without_await(node: ast.expr) -> ast.expr:
    while isinstance(node, ast.Await):
        node = node.value
    return node


def _execute_call(node: ast.expr | None) -> ast.Call | None:
    if node is None:
        return None
    node = _without_await(node)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute":
        return node
    return None


def _executed_call(receiver: ast.expr, fetch: ast.Call, scope: ast.AST) -> ast.Call | None:
    receiver = _without_await(receiver)
    if (direct := _execute_call(receiver)) is not None:
        return direct
    if not isinstance(receiver, ast.Name):
        return None
    fetch_position = (fetch.lineno, fetch.col_offset)
    latest_position = (-1, -1)
    latest: ast.Call | None = None
    for node in _local_statements(scope):
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign | ast.Delete | ast.Expr):
            position = (node.end_lineno or node.lineno, node.end_col_offset or node.col_offset)
        else:
            position = (node.lineno, node.col_offset)
        if not latest_position <= position <= fetch_position:
            continue
        executed = _cursor_execute(node, receiver.id)
        if executed is not None or _rebinds_cursor(node, receiver.id):
            latest_position = position
            latest = executed
    return latest


def _sql_argument(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg == "query"), None)


def _cursor_execute(node: ast.stmt, cursor_name: str) -> ast.Call | None:
    if (
        isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == cursor_name for target in node.targets)
    ) or (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == cursor_name):
        return _execute_call(node.value)
    if isinstance(node, ast.Expr):
        candidate = _execute_call(node.value)
        if (
            candidate is not None
            and isinstance(candidate.func, ast.Attribute)
            and isinstance(candidate.func.value, ast.Name)
            and candidate.func.value.id == cursor_name
        ):
            return candidate
    return None


def _rebinds_cursor(node: ast.stmt, name: str) -> bool:
    match node:
        case ast.Assign() | ast.Delete():
            return any(_binds(target, name) for target in node.targets)
        case ast.AnnAssign():
            return node.value is not None and _binds(node.target, name)
        case _:
            return _is_other_binding(node, name)


def _static_sql(node: ast.expr, where: _Resolved, module: ast.Module, hops: int) -> str | None:
    node = _unwrap_composed(node)
    if isinstance(node, ast.Name) and hops < _MAX_NAME_HOPS:
        resolved = _resolve_name(node.id, where, module)
        return None if resolved is None else _static_sql(resolved.value, resolved, module, hops + 1)
    return sql_string_value(node, interpolation_placeholder=None)


def _unwrap_composed(node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords and _is_sql_wrapper(node.func):
        return node.args[0]
    return node


def _is_sql_wrapper(function: ast.expr) -> bool:
    return (isinstance(function, ast.Name) and function.id == "SQL") or (
        isinstance(function, ast.Attribute) and function.attr == "SQL"
    )


def _resolve_name(name: str, where: _Resolved, module: ast.Module) -> _Resolved | None:
    local = _bindings(name, where.scope)
    if local.complicated:
        return None
    if (latest := local.latest_before(where.before)) is not None:
        return latest
    if local.any_binding or where.scope is module:
        return None
    outer = _bindings(name, module)
    return None if outer.complicated else outer.latest_before(_END_OF_MODULE)


@dataclass(slots=True)
class _Bindings:
    scope: ast.AST
    assignments: list[tuple[int, ast.expr]]
    complicated: bool = False

    @property
    def any_binding(self) -> bool:
        return self.complicated or bool(self.assignments)

    def latest_before(self, line: int) -> _Resolved | None:
        earlier = [(at, value) for at, value in self.assignments if at < line]
        if not earlier:
            return None
        at, value = max(earlier, key=itemgetter(0))
        return _Resolved(value, self.scope, at)


def _bindings(name: str, scope: ast.AST) -> _Bindings:
    found = _Bindings(scope, [])
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) and name in _parameter_names(scope):
        found.complicated = True
    for node in _local_statements(scope):
        if isinstance(node, ast.Assign) and any(_binds(target, name) for target in node.targets):
            found.assignments.append((node.lineno, node.value))
        elif isinstance(node, ast.AnnAssign) and _binds(node.target, name):
            if node.value is None:
                found.complicated = True
            else:
                found.assignments.append((node.lineno, node.value))
        elif _is_other_binding(node, name):
            found.complicated = True
    return found


def _parameter_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    arguments = function.args
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    every.extend(argument for argument in (arguments.vararg, arguments.kwarg) if argument is not None)
    return {argument.arg for argument in every}


def _binds(target: ast.expr, name: str) -> bool:
    match target:
        case ast.Name():
            return target.id == name
        case ast.Tuple() | ast.List():
            return any(_binds(element, name) for element in target.elts)
        case ast.Starred():
            return _binds(target.value, name)
        case _:
            return False


def _is_other_binding(node: ast.stmt, name: str) -> bool:
    match node:
        case ast.AugAssign():
            return _binds(node.target, name)
        case ast.For() | ast.AsyncFor():
            return _binds(node.target, name)
        case ast.With() | ast.AsyncWith():
            return any(item.optional_vars is not None and _binds(item.optional_vars, name) for item in node.items)
        case ast.Import() | ast.ImportFrom():
            return any((alias.asname or alias.name.split(".")[0]) == name for alias in node.names)
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return node.name == name
        case _:
            return False
