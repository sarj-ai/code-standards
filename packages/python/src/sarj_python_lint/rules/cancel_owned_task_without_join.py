from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof, method_receiver


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_BAD = """import asyncio
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan():
    task = asyncio.create_task(work())
    try:
        yield
    finally:
        if not task.done():
            task.cancel()
"""
_GOOD = _BAD + "        await asyncio.gather(task, return_exceptions=True)\n"


@dataclass(frozen=True, slots=True)
class _TaskObservations:
    joins: set[ast.stmt]
    done_guards: set[ast.If]


@final
class CancelOwnedTaskWithoutJoin(Rule):
    id = "cancel-owned-task-without-join"
    code = "SARJ536"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Join a cancelled locally owned task before releasing its lifecycle.",
        rationale="Task.cancel requests cancellation without waiting for the child to finish; an async lifespan can release resources while its child still runs cancellation cleanup.",
        remediation="Await the owned task or an appropriate gather/TaskGroup settlement before releasing resources. Preserve cancellation of the owner and choose an explicit policy for unexpected child errors and repeated cancellation.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Inspects an import-proven asynccontextmanager async generator with one decorator, a unique direct local task assignment and a direct cancel call in the finalizer of a top-level try statement.",
            "Recognizes a single positional coroutine argument to asyncio.create_task, or ensure_future of a proven local coroutine function call. Borrowed Futures passed to ensure_future are excluded because it can return the same task.",
            "Follows straight-line finalizer paths and if branches. A direct task.done() guard, a constant or one unchanged local Boolean flag parameter can select a branch. A direct await or an awaited, import-proven single-task asyncio.gather settles the child on that path.",
            "Abstains on other task reads, indirect joins, opaque control flow, and task observation before finalization. Callbacks, aliases, transferred supervision and TaskGroup ownership are outside this proof.",
            "Explicit eager_start other than literal False, opaque task keyword expansion, conditional ownership, custom task factories, namespace mutation/reflection, wildcard imports and generated files are excluded.",
            "The rule offers no automatic cancellation handler: swallowing child cancellation can also swallow a new cancellation of the owner unless the lifecycle policy handles it explicitly.",
        ),
        examples=(
            RuleExample(
                example_id="cancel-without-settlement",
                title="Cancelling a pending child does not wait for it",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/lifecycle.py", _BAD),),
                focus_path=PurePosixPath("app/lifecycle.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="join-owned-child",
                title="Wait for the child before the lifespan returns",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/lifecycle.py", _GOOD),),
                focus_path=PurePosixPath("app/lifecycle.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "cancel" not in context.symbol_source or context.generated or context.tree is None:
            return []
        proof = AsyncApiProof(context)
        diagnostics: list[Diagnostic] = []
        reported: set[ast.Name] = set()
        for call in context.nodes(ast.Call):
            binding = unjoined_lifespan_child(proof, call)
            if binding is None or binding in reported or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            reported.add(binding)
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message="this lifespan can exit after cancel() while its owned task is pending. Join the task on every cancellation path and preserve cancellation of the owner",
                )
            )
        return diagnostics


def unjoined_lifespan_child(proof: AsyncApiProof, call: ast.Call) -> ast.Name | None:
    receiver = method_receiver(call, frozenset({"cancel"}))
    if receiver is None:
        return None
    owner = proof.provenance.scope(call)
    match owner:
        case ast.AsyncFunctionDef(decorator_list=[decorator]) if proof.imported(
            decorator, "contextlib.asynccontextmanager"
        ):
            pass
        case _:
            return None
    match proof.context.parents.get(call):
        case ast.Expr() as statement:
            finalizer = _enclosing_finalizer(proof, statement)
        case _:
            return None
    if finalizer is None or proof.context.parents.get(finalizer) is not owner:
        return None
    if not any(
        isinstance(node, ast.Yield | ast.YieldFrom) and proof.provenance.scope(node) is owner
        for node in ast.walk(finalizer)
    ):
        return None
    assigned = proof.assignment(receiver, call)
    if assigned is None:
        return None
    binding = assigned.binding
    value = assigned.value
    if proof.provenance.scope(binding) is not owner or not isinstance(value, ast.Call) or not _fresh_task(proof, value):
        return None
    return binding if _has_unsettled_path(proof, binding, finalizer, statement) else None


def _has_unsettled_path(proof: AsyncApiProof, binding: ast.Name, finalizer: ast.Try, cancel: ast.Expr) -> bool:
    observations = _task_observations(proof, binding, finalizer)
    if observations is None:
        return False
    if not observations.joins and not observations.done_guards:
        return cancel in finalizer.finalbody
    return any(_exits_pending(proof, finalizer, cancel, observations, flag_value=choice) for choice in (False, True))


def _enclosing_finalizer(proof: AsyncApiProof, statement: ast.stmt) -> ast.Try | None:
    parent = proof.context.parents.get(statement)
    while isinstance(parent, ast.If):
        statement = parent
        parent = proof.context.parents.get(statement)
    match parent:
        case ast.Try(finalbody=statements) if statement in statements:
            return parent
        case _:
            return None


def _task_observations(proof: AsyncApiProof, binding: ast.Name, finalizer: ast.Try) -> _TaskObservations | None:
    observations = _TaskObservations(set(), set())
    owner = proof.provenance.scope(binding)
    for read in proof.provenance.binding_reads(binding.id, binding):
        if proof.provenance.scope(read) is not owner:
            return None
        match _task_use(proof, read):
            case ast.Call():
                continue
            case ast.If() as guard if _enclosing_finalizer(proof, guard) is finalizer:
                observations.done_guards.add(guard)
            case ast.Expr() as join if _enclosing_finalizer(proof, join) is finalizer:
                observations.joins.add(join)
            case _:
                return None
    return observations


def _task_use(proof: AsyncApiProof, read: ast.Name) -> ast.Call | ast.If | ast.Expr | None:
    parents = proof.context.parents
    match parents.get(read):
        case ast.Attribute(attr="cancel") as method:
            match parents.get(method):
                case ast.Call(func=callee) as call if callee is method:
                    return call
                case _:
                    return None
        case ast.Attribute(attr="done") as method:
            match parents.get(method):
                case ast.Call(func=callee, args=[], keywords=[]) as call if callee is method:
                    return _done_guard(proof, call)
                case _:
                    return None
        case ast.Await() as await_task:
            return _await_statement(proof, await_task)
        case ast.Call(func=callee, args=[argument], keywords=keywords) as gather if (
            argument is read
            and proof.imported(callee, "asyncio.gather")
            and all(
                keyword.arg == "return_exceptions" and isinstance(keyword.value, ast.Constant) for keyword in keywords
            )
        ):
            return _await_statement(proof, parents.get(gather))
        case _:
            return None


def _done_guard(proof: AsyncApiProof, call: ast.Call) -> ast.If | None:
    test: ast.AST = call
    parent = proof.context.parents.get(test)
    match parent:
        case ast.UnaryOp(op=ast.Not()):
            test = parent
            parent = proof.context.parents.get(test)
        case _:
            pass
    match parent:
        case ast.If(test=condition) if condition is test:
            return parent
        case _:
            return None


def _await_statement(proof: AsyncApiProof, expression: ast.AST | None) -> ast.Expr | None:
    match expression:
        case ast.Await():
            statement = proof.context.parents.get(expression)
            return statement if isinstance(statement, ast.Expr) else None
        case _:
            return None


def _exits_pending(
    proof: AsyncApiProof,
    finalizer: ast.Try,
    cancel: ast.Expr,
    observations: _TaskObservations,
    *,
    flag_value: bool,
) -> bool:
    pending = list(reversed(finalizer.finalbody))
    flag: ast.arg | None = None
    requested_cancel = False
    while pending:
        statement = pending.pop()
        if statement in observations.joins:
            return False
        match statement:
            case ast.If():
                choice = _branch_while_pending(proof, statement, observations, flag, flag_value=flag_value)
                if choice is None:
                    return False
                take_body, flag = choice
                pending.extend(reversed(statement.body if take_body else statement.orelse))
            case ast.Expr() | ast.Assign() | ast.AnnAssign() | ast.Pass():
                if any(isinstance(node, ast.Await | ast.Yield | ast.YieldFrom) for node in ast.walk(statement)):
                    return False
                requested_cancel |= statement is cancel
            case _:
                return False
    return requested_cancel


def _branch_while_pending(
    proof: AsyncApiProof,
    statement: ast.If,
    observations: _TaskObservations,
    flag: ast.arg | None,
    *,
    flag_value: bool,
) -> tuple[bool, ast.arg | None] | None:
    if statement in observations.done_guards:
        return isinstance(statement.test, ast.UnaryOp), flag
    match statement.test:
        case ast.Constant(value=value):
            return bool(value), flag
        case ast.Name(id=name) as test:
            match proof.provenance.binding(name, test):
                case ast.arg(annotation=None | ast.Name(id="bool")) as argument if proof.provenance.scope(
                    argument
                ) is proof.provenance.scope(test) and (flag is None or flag is argument):
                    return flag_value, argument
                case _:
                    return None
        case _:
            return None


def _fresh_task(proof: AsyncApiProof, call: ast.Call) -> bool:
    if len(call.args) != 1 or isinstance(call.args[0], ast.Starred):
        return False
    if "set_task_factory" in proof.context.symbol_source and any(
        isinstance(candidate.func, ast.Attribute) and candidate.func.attr == "set_task_factory"
        for candidate in proof.context.nodes(ast.Call)
    ):
        return False
    for keyword in call.keywords:
        if keyword.arg is None:
            return False
        if keyword.arg == "eager_start" and not (
            isinstance(keyword.value, ast.Constant) and keyword.value.value is False
        ):
            return False
    if proof.imported(call.func, "asyncio.create_task"):
        return True
    if (
        not proof.imported(call.func, "asyncio.ensure_future")
        or not call.args
        or not isinstance(call.args[0], ast.Call)
    ):
        return False
    return proof.provenance.async_function(call.args[0].func, call) is not None
