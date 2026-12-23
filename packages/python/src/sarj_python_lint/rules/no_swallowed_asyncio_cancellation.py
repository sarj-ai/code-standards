from __future__ import annotations

import ast
from enum import Flag, auto
from itertools import pairwise
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_ASYNCIO = frozenset({"asyncio", "asyncio.exceptions"})
_SIMPLE_STATEMENTS = (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete, ast.Pass)
_MESSAGE = (
    "CancelledError handler completes normally; re-raise caller cancellation after cleanup, "
    "or guard intentional child cancellation with the current task's cancellation state."
)


@final
class NoSwallowedAsyncioCancellation(Rule):
    id = "no-swallowed-asyncio-cancellation"
    code = "SARJ458"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Preserve cancellation when an async operation is cancelled.",
        rationale=(
            "Returning or falling through after catching CancelledError can make cancelled work look successful "
            "and interfere with task groups and timeout shutdown. Child cancellation must be distinguished from "
            "cancellation of the caller."
        ),
        remediation=(
            "Re-raise after cleanup. If child cancellation is an expected result, first propagate cancellation "
            "when asyncio.current_task().cancelling() is nonzero. Use an exact suppression for a documented "
            "boundary that deliberately consumes cancellation."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only explicit, import-proven asyncio.CancelledError handlers in async functions are inspected; broad handlers, contextlib.suppress, tests, support fixtures, and generated files are excluded.",
            "Only straight-line handlers with a return or normal fallthrough are reported. Compound handlers, re-raising, and translated exceptions are excluded. Any attribute call named uncancel is conservatively excluded without proving its receiver, so unrelated methods can hide a finding.",
            "A wait loop may save the caught exception in a local initialized to None and raise it on exit. This exclusion requires the original binding and a proven raise on the normal paths out of the loop.",
            "A single-name task created by asyncio.create_task, immediately cancelled before a try that only awaits it, is intentionally excluded as child cleanup; this does not prove concurrent caller cancellation cannot occur.",
            "Try statements with control-transferring or compound finalizers are excluded, including handlers nested beneath them. Runtime helper effects and interprocedural task ownership are not inferred.",
            "Only a try body consisting of one awaited, unmodified canonical asyncio.sleep call with literal arguments is blocking. Unresolved operations and child cancellation remain advisory.",
        ),
        examples={
            "cancelled-operation-returns-success": RuleExample(
                title="Cancellation becomes a successful return",
                outcome=ExampleOutcome.MATCH,
                files={
                    "worker.py": "import asyncio\n\nasync def worker():\n    try:\n        await asyncio.sleep(10)\n    except asyncio.CancelledError:\n        return None\n"
                },
                focus_path="worker.py",
                expected_count=1,
                public=True,
            ),
            "cancelled-operation-reraises": RuleExample(
                title="Cleanup preserves cancellation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "worker.py": "import asyncio\n\nasync def worker():\n    try:\n        await asyncio.sleep(10)\n    except asyncio.CancelledError:\n        raise\n"
                },
                focus_path="worker.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "CancelledError" not in context.symbol_source:
            return []
        if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
            return []
        tree = context.tree
        if tree is None:
            return []
        diagnostics: list[Diagnostic] = []
        for function in nodes(tree, ast.AsyncFunctionDef, index=context.node_index):
            diagnostics.extend(_function_diagnostics(function, context, self.code))
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _function_diagnostics(function: ast.AsyncFunctionDef, context: PythonFileContext, code: str) -> list[Diagnostic]:
    local = tuple(_local_nodes(function))
    children = _owned_tasks(local, context.imports)
    previous = _preceding_statements(local)
    diagnostics: list[Diagnostic] = []
    for node in local:
        if not isinstance(node, ast.Try) or _owned_child_cleanup(node, previous.get(id(node)), children):
            continue
        for handler in node.handlers:
            if not _catches_cancellation(handler.type, context.imports) or not _normal_exit(handler.body):
                continue
            if context.suppressions.is_suppressed(handler.lineno, code):
                continue
            if _defers_cancellation(node, handler, function, previous, context):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=handler.lineno,
                    col=handler.col_offset + 1,
                    code=code,
                    message=_MESSAGE,
                    severity=Severity.ERROR if _caller_sleep(node, context) else Severity.WARNING,
                )
            )
    return diagnostics


def _defers_cancellation(
    node: ast.Try,
    handler: ast.ExceptHandler,
    function: ast.AsyncFunctionDef,
    previous: Mapping[int, ast.stmt],
    context: PythonFileContext,
) -> bool:
    match context.parents.get(node):
        case ast.While(body=[only_statement], orelse=[]) as loop if (
            only_statement is node and context.parents.get(loop) is function
        ):
            pass
        case _:
            return False
    caught = handler.type
    if node.handlers != [handler] or node.orelse or node.finalbody or caught is None or not _single_await(node):
        return False
    match handler.body:
        case [ast.Assign(targets=[ast.Name(id=saved) as capture], value=ast.Name(id=exception))] if (
            exception == handler.name and exception != saved
        ):
            pass
        case _:
            return False
    match previous.get(id(loop)):
        case (
            ast.Assign(targets=[ast.Name(id=name) as initial], value=ast.Constant(value=None))
            | ast.AnnAssign(target=ast.Name(id=name) as initial, value=ast.Constant(value=None), simple=1)
        ) if name == saved:
            pass
        case _:
            return False
    if _has_yield(loop.test) or not _static_cancellation_import(caught, context):
        return False
    inventory = context.binding_inventory
    if saved in inventory.external_bindings or set(inventory.bindings.get(function, {}).get(saved, ())) != {
        initial,
        capture,
    }:
        return False
    exits = _saved_cancellation_exits(function.body[function.body.index(loop) + 1 :], saved)
    return _TailExit.CANCELLATION in exits and not exits & (_TailExit.FALLTHROUGH | _TailExit.UNPROVEN)


def _static_cancellation_import(caught: ast.expr, context: PythonFileContext) -> bool:
    root = root_name(caught)
    inventory = context.binding_inventory
    return (
        root is not None
        and root not in inventory.mutated
        and _catches_cancellation(caught, context.module_imports)
        and not inventory.wildcard
        and not context.dynamic_namespace
    )


def _single_await(node: ast.Try) -> bool:
    return (
        len(node.body) == 1
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Await)
        and not _has_yield(node.body[0])
    )


class _TailExit(Flag):
    FALLTHROUGH = auto()
    CANCELLATION = auto()
    OTHER_EXCEPTION = auto()
    UNPROVEN = auto()


def _saved_cancellation_exits(statements: Sequence[ast.stmt], saved: str) -> _TailExit:
    exits = _TailExit.FALLTHROUGH
    for statement in statements:
        if _TailExit.FALLTHROUGH not in exits:
            break
        exits = (exits & ~_TailExit.FALLTHROUGH) | _saved_cancellation_exit(statement, saved)
    return exits


def _saved_cancellation_exit(statement: ast.stmt, saved: str) -> _TailExit:
    match statement:
        case ast.Raise(exc=ast.Name(id=name)) if name == saved and not _has_yield(statement):
            return _TailExit.CANCELLATION
        case ast.Raise() if not _has_yield(statement):
            return _TailExit.OTHER_EXCEPTION
        case ast.If(test=test, body=body, orelse=otherwise) if not _has_yield(test):
            match test:
                case ast.Compare(left=ast.Name(id=name), ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]) if (
                    name == saved
                ):
                    return _guarded_cancellation_exits(body, saved)
                case ast.Compare(left=ast.Name(id=name), ops=[ast.Is()], comparators=[ast.Constant(value=None)]) if (
                    name == saved
                ):
                    return _guarded_cancellation_exits(otherwise, saved)
                case ast.Constant(value=True):
                    return _saved_cancellation_exits(body, saved)
                case ast.Constant(value=False):
                    return _saved_cancellation_exits(otherwise, saved)
                case _:
                    return _saved_cancellation_exits(body, saved) | _saved_cancellation_exits(otherwise, saved)
        case _ if isinstance(statement, _SIMPLE_STATEMENTS) and not _has_yield(statement):
            return _TailExit.FALLTHROUGH
        case _:
            return _TailExit.UNPROVEN


def _guarded_cancellation_exits(statements: Sequence[ast.stmt], saved: str) -> _TailExit:
    exits = _saved_cancellation_exits(statements, saved)
    return _TailExit.UNPROVEN if _TailExit.OTHER_EXCEPTION in exits else exits


def _has_yield(node: ast.AST) -> bool:
    return any(isinstance(child, ast.Yield | ast.YieldFrom) for child in walk_ast(node))


def _caller_sleep(node: ast.Try, context: PythonFileContext) -> bool:
    if context.dynamic_namespace or len(node.body) != 1 or len(node.handlers) != 1:
        return False
    provenance = context.static_resource_provenance
    caught = node.handlers[0].type
    if caught is None or not provenance.imported(
        caught, context.imports.resolved_qualified_name(caught) or "asyncio.CancelledError"
    ):
        return False
    match node.body[0]:
        case ast.Expr(value=ast.Await(value=ast.Call() as call)):
            if not context.imports.resolves(call.func, sources=frozenset({"asyncio"}), symbol="sleep"):
                return False
            if not provenance.imported(call.func, "asyncio.sleep"):
                return False
            if not all(isinstance(value, ast.Constant) for value in call.args):
                return False
            return not call.keywords
        case _:
            return False


def _local_nodes(function: ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(reversed(function.body))
    yield function
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                continue
            case ast.Try() | ast.TryStar() if any(
                not isinstance(statement, _SIMPLE_STATEMENTS) for statement in node.finalbody
            ):
                continue
            case _:
                pass
        yield node
        stack.extend(reversed(list(child_nodes(node))))


def _catches_cancellation(exception: ast.expr | None, imports: ImportIndex) -> bool:
    if isinstance(exception, ast.Tuple):
        return any(_catches_cancellation(item, imports) for item in exception.elts)
    return exception is not None and imports.resolves(exception, sources=_ASYNCIO, symbol="CancelledError")


def _normal_exit(statements: Sequence[ast.stmt]) -> bool:
    for statement in statements:
        if any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "uncancel"
            for node in walk_ast(statement)
        ):
            return False
        if isinstance(statement, ast.Return):
            return True
        if not isinstance(statement, _SIMPLE_STATEMENTS):
            return False
    return True


def _owned_tasks(local: tuple[ast.AST, ...], imports: ImportIndex) -> frozenset[str]:
    bindings: dict[str, list[ast.AST]] = {}
    for node in local:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
            bindings.setdefault(node.id, []).append(node)
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store | ast.Del)
            and isinstance(node.value, ast.Name)
        ):
            bindings.setdefault(node.value.id, []).append(node)
    return frozenset(
        node.targets[0].id
        for node in local
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and len(bindings[node.targets[0].id]) == 1
        and isinstance(node.value, ast.Call)
        and imports.resolves(node.value.func, sources=frozenset({"asyncio"}), symbol="create_task")
    )


def _preceding_statements(local: tuple[ast.AST, ...]) -> dict[int, ast.stmt]:
    previous: dict[int, ast.stmt] = {}
    for node in local:
        for suite in _statement_suites(node):
            for first, second in pairwise(suite):
                previous[id(second)] = first
    return previous


def _owned_child_cleanup(node: ast.Try, previous: ast.stmt | None, children: frozenset[str]) -> bool:
    if len(node.body) != 1:
        return False
    match node.body[0], previous:
        case (
            ast.Expr(value=ast.Await(value=ast.Name(id=awaited))),
            ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=cancelled), attr="cancel"))),
        ):
            return awaited == cancelled and awaited in children
        case _:
            return False


def _statement_suites(node: ast.AST) -> tuple[list[ast.stmt], ...]:
    match node:
        case ast.Try() | ast.TryStar():
            return node.body, node.orelse, node.finalbody
        case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
            return node.body, node.orelse
        case ast.AsyncFunctionDef() | ast.With() | ast.AsyncWith() | ast.ExceptHandler() | ast.match_case():
            return (node.body,)
        case _:
            return ()
