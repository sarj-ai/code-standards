from __future__ import annotations

import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_names import dotted_name, enclosing_scope, root_name, terminal_name
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof
from sarj_python_lint.rules._nonempty_guards import enclosing_function
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_ASYNCIO = frozenset({"asyncio", "asyncio.exceptions"})
_CANCELLATION_TYPES = frozenset({"asyncio.CancelledError", "asyncio.exceptions.CancelledError"})
_FUTURE_FACTORIES = frozenset({"Future", "create_future", "run_in_executor", "wrap_future"})
_SIMPLE_STATEMENTS = (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete, ast.Pass)
_MESSAGE = (
    "CancelledError handler completes normally; re-raise caller cancellation after cleanup, "
    "or guard intentional child cancellation with the current task's cancellation state."
)
_CHILD_JOIN_MESSAGE = (
    "Suppressing CancelledError while awaiting a task you cancelled also swallows cancellation of the caller; "
    "use [outcome] = await asyncio.gather(task, return_exceptions=True), then raise any unexpected outcome."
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
            "boundary that deliberately consumes cancellation. To stop a child task, cancel it and await "
            "asyncio.gather(task, return_exceptions=True), which still raises when the caller is cancelled. "
            "Put any later cleanup in a finally block so that this raise does not skip it."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Inspects explicit, import-proven asyncio.CancelledError handlers in async functions. Broad handlers, tests, support fixtures, and generated files are excluded.",
            "Also warns when cancel(), optionally guarded by `if not task.done()`, immediately precedes contextlib.suppress(asyncio.CancelledError) around a single await of the same name or attribute. Further exception types in suppress() and further context managers after it do not hide the finding. Local futures visible from a parameter annotation or assignment, handlers that catch CancelledError and end by raising, other completion checks of the task, and explicit cancelling() or uncancel() handling are excluded.",
            "Only straight-line handlers with a return or normal fallthrough are reported. Compound handlers, re-raising, and translated exceptions are excluded. Any attribute call named uncancel is conservatively excluded without proving its receiver, so unrelated methods can hide a finding.",
            "A wait loop may save the caught exception in a local initialized to None, or set a local flag from False to True, and raise the cancellation after the loop. This exclusion requires that the initialization directly precedes the loop, the cancellation handler comes first and only saves, no other statement binds the local, the rest of the loop body neither awaits nor returns, and every normal path after the loop raises while the local is set. Loops with a constant condition are still reported; whether any other loop ends is not proven.",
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
        diagnostics = list(_suppressed_child_joins(context, self.code)) if "suppress" in context.symbol_source else []
        for function in nodes(tree, ast.AsyncFunctionDef, index=context.node_index):
            diagnostics.extend(_function_diagnostics(function, context, self.code))
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _suppressed_child_joins(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    proof = AsyncApiProof(context)
    for statement in context.nodes(ast.With):
        if context.suppressions.is_suppressed(statement.lineno, code):
            continue
        join = _suppressed_join(statement, proof)
        if join is None or _is_already_done_future(join.task, proof) or _reraises_caught_cancellation(statement, proof):
            continue
        owner = enclosing_function(statement, context)
        if not isinstance(owner, ast.AsyncFunctionDef) or _manages_cancellation(owner, join, proof):
            continue
        yield Diagnostic(
            path=context.path,
            line=statement.lineno,
            col=statement.col_offset + 1,
            code=code,
            message=_CHILD_JOIN_MESSAGE,
            severity=Severity.WARNING,
        )


@dataclass(frozen=True, slots=True)
class _ChildJoin:
    task: ast.expr
    name: str
    guard: ast.expr | None


def _suppressed_join(statement: ast.With, proof: AsyncApiProof) -> _ChildJoin | None:
    match statement:
        case ast.With(
            items=[
                ast.withitem(context_expr=ast.Call(func=suppress, args=caught, keywords=[]), optional_vars=None),
                *_,
            ],
            body=[ast.Expr(value=ast.Await(value=ast.Name() | ast.Attribute() as task))],
        ):
            pass
        case _:
            return None
    parent = proof.context.parents.get(statement)
    name = dotted_name(task)
    if parent is None or name is None:
        return None
    match previous_statements(statement, parent):
        case [*_, ast.Expr(value=cancel)]:
            guard = None
        case [
            *_,
            ast.If(
                test=ast.UnaryOp(op=ast.Not(), operand=ast.Call(func=ast.Attribute(attr="done")) as guard),
                body=[ast.Expr(value=cancel)],
                orelse=[],
            ),
        ] if _receiver(guard, "done") == name:
            pass
        case _:
            return None
    if _receiver(cancel, "cancel") != name or not proof.imported(suppress, "contextlib.suppress"):
        return None
    return _ChildJoin(task, name, guard) if any(_is_cancellation_type(item, proof) for item in caught) else None


def _receiver(call: ast.expr, method: str) -> str | None:
    match call:
        case ast.Call(func=ast.Attribute(value=receiver, attr=attr)) if attr == method:
            return dotted_name(receiver)
        case _:
            return None


def _is_cancellation_type(caught: ast.expr, proof: AsyncApiProof) -> bool:
    root = root_name(caught)
    if root is None or root in proof.provenance.mutated or root in proof.provenance.external_bindings:
        return False
    binding = proof.provenance.binding(root, caught)
    return isinstance(binding, ast.alias) and (
        import_name_for_binding(caught, binding, proof.context.parents.get(binding)) in _CANCELLATION_TYPES
    )


def _is_already_done_future(task: ast.expr, proof: AsyncApiProof) -> bool:
    if not isinstance(task, ast.Name):
        return False
    binding = proof.provenance.binding(task.id, task)
    if isinstance(binding, ast.arg):
        return binding.annotation is not None and _mentions_future(binding.annotation)
    assignment = proof.assignment(task, task)
    return (
        assignment is not None
        and isinstance(assignment.value, ast.Call)
        and terminal_name(assignment.value.func) in _FUTURE_FACTORIES
    )


def _mentions_future(annotation: ast.expr) -> bool:
    return any(
        (isinstance(node, ast.Name | ast.Attribute) and terminal_name(node) == "Future")
        or (isinstance(node, ast.Constant) and isinstance(node.value, str) and "Future" in node.value)
        for node in walk_ast(annotation)
    )


def _reraises_caught_cancellation(statement: ast.With, proof: AsyncApiProof) -> bool:
    handler = enclosing_scope(proof.context.parents, statement, (ast.ExceptHandler, ast.AsyncFunctionDef))
    return (
        isinstance(handler, ast.ExceptHandler)
        and _catches_cancellation(handler.type, proof.context.imports)
        and isinstance(handler.body[-1], ast.Raise)
    )


def _manages_cancellation(owner: ast.AsyncFunctionDef, join: _ChildJoin, proof: AsyncApiProof) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node is not join.guard
        and proof.provenance.scope(node) is owner
        and (
            node.func.attr in {"cancelling", "uncancel"}
            or (node.func.attr in {"cancelled", "done"} and dotted_name(node.func.value) == join.name)
        )
        for node in walk_ast(owner)
    )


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
        case ast.While(test=test, body=[*before, last], orelse=[]) as loop if (
            last is node
            and context.parents.get(loop) is function
            and not isinstance(test, ast.Constant)
            and not _has_yield(test)
            and all(map(_stays_in_function, before))
        ):
            pass
        case _:
            return False
    caught = handler.type
    local = _saved_local(handler, previous.get(id(loop)))
    if (
        caught is None
        or local is None
        or not _only_awaits_and_saves(node, handler)
        or not _static_cancellation_import(caught, context)
    ):
        return False
    saved = local.capture.id
    inventory = context.binding_inventory
    if saved in inventory.external_bindings or set(inventory.bindings.get(function, {}).get(saved, ())) != {
        local.initial,
        local.capture,
    }:
        return False
    tail = function.body[function.body.index(loop) + 1 :]
    exits = _SavedCancellation(saved, context, is_flag=local.is_flag).exits(tail)
    return _TailExit.CANCELLATION in exits and not exits & (_TailExit.FALLTHROUGH | _TailExit.UNPROVEN)


@dataclass(frozen=True, slots=True)
class _SavedLocal:
    initial: ast.Name
    capture: ast.Name
    is_flag: bool


def _saved_local(handler: ast.ExceptHandler, before_loop: ast.stmt | None) -> _SavedLocal | None:
    match handler.body:
        case [ast.Assign(targets=[ast.Name(id=saved) as capture], value=ast.Name(id=exception))] if (
            exception == handler.name and exception != saved
        ):
            unset = None
        case [ast.Assign(targets=[ast.Name(id=saved) as capture], value=ast.Constant(value=True))]:
            unset = False
        case _:
            return None
    match before_loop:
        case (
            ast.Assign(targets=[ast.Name(id=name) as initial], value=ast.Constant(value=value))
            | ast.AnnAssign(target=ast.Name(id=name) as initial, value=ast.Constant(value=value), simple=1)
        ) if name == saved and value is unset:
            return _SavedLocal(initial, capture, is_flag=unset is False)
        case _:
            return None


def _only_awaits_and_saves(node: ast.Try, handler: ast.ExceptHandler) -> bool:
    first, *others = node.handlers
    return (
        first is handler
        and not node.orelse
        and not node.finalbody
        and _single_await(node)
        and all(_stays_in_function(statement) for other in others for statement in other.body)
    )


def _stays_in_function(statement: ast.stmt) -> bool:
    match statement:
        case ast.Break() | ast.Continue():
            return True
        case ast.If(test=test, body=body, orelse=otherwise):
            return not _suspends(test) and all(map(_stays_in_function, (*body, *otherwise)))
        case _:
            return isinstance(statement, _SIMPLE_STATEMENTS) and not _suspends(statement)


def _suspends(node: ast.AST) -> bool:
    return any(isinstance(child, ast.Await | ast.Yield | ast.YieldFrom) for child in walk_ast(node))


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


@dataclass(frozen=True, slots=True)
class _SavedCancellation:
    name: str
    context: PythonFileContext
    is_flag: bool

    def exits(self, statements: Sequence[ast.stmt]) -> _TailExit:
        exits = _TailExit.FALLTHROUGH
        for statement in statements:
            if _TailExit.FALLTHROUGH not in exits:
                break
            exits = (exits & ~_TailExit.FALLTHROUGH) | self._exit(statement)
        return exits

    def _exit(self, statement: ast.stmt) -> _TailExit:
        match statement:
            case ast.Raise(exc=raised) if not _has_yield(statement):
                return _TailExit.CANCELLATION if self._is_cancellation(raised) else _TailExit.OTHER_EXCEPTION
            case ast.If(test=test, body=body, orelse=otherwise) if not _has_yield(test):
                return self._branch_exits(test, body, otherwise)
            case _ if isinstance(statement, _SIMPLE_STATEMENTS) and not _has_yield(statement):
                return _TailExit.FALLTHROUGH
            case _:
                return _TailExit.UNPROVEN

    def _branch_exits(self, test: ast.expr, body: Sequence[ast.stmt], otherwise: Sequence[ast.stmt]) -> _TailExit:
        match test:
            case (
                ast.Name(id=name)
                | ast.Compare(left=ast.Name(id=name), ops=[ast.IsNot()], comparators=[ast.Constant(value=None)])
            ) if name == self.name:
                return self._guarded_exits(body)
            case (
                ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=name))
                | ast.Compare(left=ast.Name(id=name), ops=[ast.Is()], comparators=[ast.Constant(value=None)])
            ) if name == self.name:
                return self._guarded_exits(otherwise)
            case ast.Constant(value=True):
                return self.exits(body)
            case ast.Constant(value=False):
                return self.exits(otherwise)
            case _:
                return self.exits(body) | self.exits(otherwise)

    def _guarded_exits(self, statements: Sequence[ast.stmt]) -> _TailExit:
        exits = self.exits(statements)
        return _TailExit.UNPROVEN if _TailExit.OTHER_EXCEPTION in exits else exits

    def _is_cancellation(self, raised: ast.expr | None) -> bool:
        match raised:
            case ast.Name(id=name) if name == self.name:
                return not self.is_flag
            case ast.Call(func=kind) | (ast.Name() | ast.Attribute() as kind):
                return _is_cancellation_type(kind, AsyncApiProof(self.context))
            case _:
                return False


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
