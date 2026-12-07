from __future__ import annotations

import ast
from collections import defaultdict
from itertools import pairwise
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import statement_blocks
from sarj_python_lint.rules._ast_names import dotted_parts, root_name
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._sql import strip_sql_noise
from sarj_python_lint.rules._store_sql import query_owner
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_cursor_calls


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_REUSE_MESSAGE = "Reuse the preceding Psycopg cursor after consuming its result."
_MINIMUM_CURSORS = 2
_BUILTIN_ROW_FACTORIES = frozenset({"psycopg.rows.dict_row", "psycopg.rows.namedtuple_row", "psycopg.rows.tuple_row"})
_EXAMPLE = """\
from dataclasses import dataclass

from psycopg import AsyncConnection
from psycopg.rows import class_row

@dataclass
class RequestId:
    id: str

async def replace_request(conn: AsyncConnection):
    async with conn.transaction():
        async with conn.cursor(row_factory=class_row(RequestId)) as cursor:
            await cursor.execute(
                "UPDATE publish_request SET status = 'closed' WHERE status = 'pending' RETURNING id"
            )
            closed = await cursor.fetchall()
{next_query}
            return closed, await cursor.fetchone()
"""
_INSERT_REQUEST = """\
            await cursor.execute("INSERT INTO publish_request (status) VALUES ('pending') RETURNING id")"""
_BAD = _EXAMPLE.format(
    next_query="        async with conn.cursor(row_factory=class_row(RequestId)) as cursor:\n" + _INSERT_REQUEST
)
_GOOD = _EXAMPLE.format(next_query=_INSERT_REQUEST)


@final
class PreferSinglePsycopgCursor(Rule):
    id = "prefer-single-psycopg-cursor"
    code = "SARJ561"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Reuse a Psycopg cursor for adjacent queries with the same row factory.",
        rationale="Once the first query's rows have been collected, a second cursor with the same connection and row factory repeats cursor setup.",
        remediation="Keep the second query in the first cursor's scope and execute it after fetching all rows from the first query.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports the first eligible pair of adjacent, standalone async with blocks in one statement list. The blocks use one proven Psycopg connection, the same cursor target, and default row factories or the same supported Psycopg row factory.",
            "The first block directly awaits execute on a single SQL literal and drains its result with fetchall. The second begins with a fresh execute. Fetchone, streaming, and indirect result consumption abstain.",
            "Nested functions, loops, enclosing cursor or pipeline scopes, named cursors, and cursor options other than row_factory are excluded. The rule checks authored production and test code.",
        ),
        examples=(
            RuleExample(
                example_id="repeated-scopes",
                title="Two cursor scopes run adjacent queries",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/store.py", _BAD),),
                focus_path=PurePosixPath("app/store.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="consumed-results",
                title="Reuse a cursor after consuming the result",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/store.py", _GOOD),),
                focus_path=PurePosixPath("app/store.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        by_function: dict[ast.AsyncFunctionDef, set[ast.Call]] = defaultdict(set)
        for call in psycopg_cursor_calls(context):
            if isinstance(owner := query_owner(call, context).method, ast.AsyncFunctionDef):
                by_function[owner].add(call)
        findings: list[Diagnostic] = []
        for owner, calls in by_function.items():
            if len(calls) < _MINIMUM_CURSORS or query_owner(owner, context).method is not None:
                continue
            candidate = _first_reusable_cursor(owner.body, calls, context)
            if candidate is not None and not context.suppressions.is_suppressed(candidate.lineno, self.code):
                findings.append(
                    Diagnostic(
                        context.path,
                        candidate.lineno,
                        candidate.col_offset + 1,
                        self.code,
                        _REUSE_MESSAGE,
                        severity=Severity.WARNING,
                    )
                )
        return findings


def _first_reusable_cursor(body: list[ast.stmt], calls: set[ast.Call], context: PythonFileContext) -> ast.Call | None:
    return min(
        (
            call
            for statements in statement_blocks(body)
            for left, right in pairwise(statements)
            if (call := _reusable_cursor(left, right, calls, context)) is not None
        ),
        key=lambda call: (call.lineno, call.col_offset),
        default=None,
    )


def _reusable_cursor(
    left: ast.stmt, right: ast.stmt, calls: set[ast.Call], context: PythonFileContext
) -> ast.Call | None:
    match left, right:
        case (
            ast.AsyncWith(
                items=[ast.withitem(context_expr=ast.Call() as first, optional_vars=ast.Name(id=name))]
            ) as first_scope,
            ast.AsyncWith(
                items=[ast.withitem(context_expr=ast.Call() as second, optional_vars=ast.Name(id=target))]
            ) as second_scope,
        ) if name == target and first in calls and second in calls:
            if not (
                _drains_query(first_scope.body, name)
                and _execute(second_scope.body[0], name) is not None
                and _same_connection(first, second, context)
                and _independent_scope(first_scope, context)
            ):
                return None
            factory = _row_factory(first, context)
            if factory is not None and factory == _row_factory(second, context):
                return second
        case _:
            pass
    return None


def _drains_query(body: list[ast.stmt], name: str) -> bool:
    match body:
        case [query_statement, fetch_statement]:
            execute = _execute(query_statement, name)
        case _:
            return False
    if execute is None or not execute.args:
        return False
    query = execute.args[0]
    if not isinstance(query, ast.Constant) or not isinstance(query.value, str):
        return False
    if ";" in strip_sql_noise(query.value).strip().removesuffix(";"):
        return False
    match fetch_statement:
        case ast.Expr(value=ast.Await(value=fetch)):
            pass
        case ast.Assign(targets=[ast.Name(id=target)], value=ast.Await(value=fetch)) if target != name:
            pass
        case _:
            return False
    match fetch:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="fetchall"), args=[], keywords=[]):
            return receiver == name
        case _:
            return False


def _execute(statement: ast.stmt, name: str) -> ast.Call | None:
    match statement:
        case ast.Expr(
            value=ast.Await(value=ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="execute")) as call)
        ) if receiver == name:
            if not any(
                isinstance(node, ast.Name) and node.id == name
                for argument in (*call.args, *call.keywords)
                for node in ast.walk(argument)
            ):
                return call
        case _:
            pass
    return None


def _same_connection(first: ast.Call, second: ast.Call, context: PythonFileContext) -> bool:
    if not isinstance(first.func, ast.Attribute) or not isinstance(second.func, ast.Attribute):
        return False
    parts = dotted_parts(first.func.value)
    if parts is None or parts != dotted_parts(second.func.value):
        return False
    match parts:
        case [name] | ["self" as name, _]:
            pass
        case _:
            return False
    binding = context.static_resource_provenance.runtime_binding(name, first)
    return isinstance(binding, ast.arg | ast.Name) and (
        context.binding_inventory.scope(binding) is context.binding_inventory.scope(first)
    )


def _row_factory(call: ast.Call, context: PythonFileContext) -> tuple[str, ast.AST | None] | None:
    if call.args:
        return None
    match call.keywords:
        case [] | [ast.keyword(arg="row_factory", value=ast.Constant(value=None))]:
            return ("default", None)
        case [
            ast.keyword(arg="row_factory", value=ast.Call(func=factory, args=[ast.Name(id=name) as row], keywords=[]))
        ]:
            provenance = context.static_resource_provenance
            if provenance.runtime_import_name(factory) == "psycopg.rows.class_row":
                binding = provenance.runtime_binding(name, row)
                if isinstance(binding, ast.ClassDef | ast.alias):
                    return ("psycopg.rows.class_row", binding)
        case [ast.keyword(arg="row_factory", value=factory)]:
            provenance = context.static_resource_provenance
            if (root := root_name(factory)) is not None and root not in provenance.mutated:
                binding = provenance.runtime_binding(root, factory)
                if isinstance(binding, ast.alias):
                    qualified = import_name_for_binding(factory, binding, context.parents.get(binding))
                    if qualified is not None and qualified in _BUILTIN_ROW_FACTORIES:
                        return (qualified, None)
        case _:
            pass
    return None


def _independent_scope(statement: ast.AsyncWith, context: PythonFileContext) -> bool:
    parent = context.parents.get(statement)
    while parent is not None and not isinstance(parent, ast.AsyncFunctionDef):
        if isinstance(parent, ast.For | ast.AsyncFor | ast.While):
            return False
        if isinstance(parent, ast.With | ast.AsyncWith) and any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Attribute)
            and item.context_expr.func.attr in {"cursor", "pipeline"}
            for item in parent.items
        ):
            return False
        parent = context.parents.get(parent)
    return True
