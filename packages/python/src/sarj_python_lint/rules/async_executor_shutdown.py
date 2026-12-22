from __future__ import annotations

import ast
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
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof, reflected_attributes


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_EXECUTORS = ("concurrent.futures.ThreadPoolExecutor", "concurrent.futures.ProcessPoolExecutor")
_MESSAGE = (
    "waiting Executor.shutdown blocks the event-loop thread until every worker finishes; "
    "use `await asyncio.to_thread(executor.shutdown, ...)` with the same arguments"
)
_BAD = "from concurrent.futures import ThreadPoolExecutor\n\nasync def close():\n    executor = ThreadPoolExecutor()\n    executor.shutdown(wait=True)\n"
_GOOD = "import asyncio\nfrom concurrent.futures import ThreadPoolExecutor\n\nasync def close():\n    executor = ThreadPoolExecutor()\n    await asyncio.to_thread(executor.shutdown, wait=True)\n"


@final
class AsyncExecutorShutdown(Rule):
    id = "async-executor-shutdown"
    code = "SARJ540"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Run waiting executor shutdown outside the async event-loop thread.",
        rationale="Executor.shutdown waits for workers by default; invoking it directly in an async function can block the event loop and delay unrelated service work or cancellation.",
        remediation="Await asyncio.to_thread(executor.shutdown, wait=True), or use the application's explicit nonblocking shutdown policy after arranging worker ownership and completion.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires a stable direct assignment from an import-proven concurrent.futures ThreadPoolExecutor or ProcessPoolExecutor constructor and a direct shutdown call in an executing async function body. The receiver may be a name or a private instance attribute that only its own class in the same file assigns.",
            "Only omitted wait or literal wait=True is reported. Literal wait=False, dynamic arguments, nested synchronous callbacks, custom factories, borrowed receivers, context-managed executors (including a with statement in an async body, whose exit also waits) and explicit receiver/API mutation are excluded.",
            "Stable enclosing-function and module bindings are recognized. Ordinary argument passing does not erase the constructor identity; external monkey-patching inside opaque consumers and runtime replacement of stdlib modules are not inferred.",
            "Unknown bound-method consumers, receiver aliases/storage, conditional imports, namespace escapes, reflection, wildcard imports and generated files conservatively abstain. Public attributes and subclasses in other files are not inspected. No automatic shutdown-policy change is offered.",
        ),
        examples={
            "waiting-shutdown-in-async": RuleExample(
                title="Waiting shutdown runs on the event-loop thread",
                outcome=ExampleOutcome.MATCH,
                files={"app/lifecycle.py": _BAD},
                focus_path="app/lifecycle.py",
                expected_count=1,
                public=True,
            ),
            "shutdown-in-worker-thread": RuleExample(
                title="Await waiting shutdown outside the event-loop thread",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/lifecycle.py": _GOOD},
                focus_path="app/lifecycle.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "shutdown" not in context.symbol_source or context.generated or context.tree is None:
            return []
        proof: AsyncApiProof | None = None
        diagnostics: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if not isinstance(call.func, ast.Attribute) or call.func.attr != "shutdown" or not _waiting_shutdown(call):
                continue
            if proof is None:
                proof = AsyncApiProof(context)
            if (
                not isinstance(proof.provenance.scope(call), ast.AsyncFunctionDef)
                or not _owned_executor(proof, call.func.value, call)
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=_MESSAGE,
                )
            )
        return diagnostics


def _waiting_shutdown(call: ast.Call) -> bool:
    if len(call.args) > 1 or any(keyword.arg not in {"wait", "cancel_futures"} for keyword in call.keywords):
        return False
    values = [*call.args, *(keyword.value for keyword in call.keywords if keyword.arg == "wait")]
    return not values or (len(values) == 1 and isinstance(values[0], ast.Constant) and values[0].value is True)


def _owned_executor(proof: AsyncApiProof, receiver: ast.expr, call: ast.Call) -> bool:
    match receiver:
        case ast.Name():
            assigned = proof.assignment(receiver, call)
            return (
                assigned is not None
                and _constructs_executor(proof, assigned.value)
                and _unchanged_receiver(proof, proof.provenance.binding_reads(receiver.id, assigned.binding))
            )
        case ast.Attribute(value=ast.Name() as instance, attr=name) if name.startswith("_") and not name.endswith("__"):
            owner = proof.method_class(instance)
            return owner is not None and _owned_attribute(proof, owner, name)
        case _:
            return False


def _owned_attribute(proof: AsyncApiProof, owner: ast.ClassDef, name: str) -> bool:
    context = proof.context
    reflected = reflected_attributes(context)
    if reflected is None or name in reflected or name in context.binding_inventory.bindings.get(owner, {}):
        return False
    uses = [node for node in context.nodes(ast.Attribute) if node.attr == name]
    if any(not isinstance(use.value, ast.Name) or proof.method_class(use.value) is not owner for use in uses):
        return False
    writes = [use for use in uses if not isinstance(use.ctx, ast.Load)]
    return (
        bool(writes)
        and all(_stores_executor(proof, write) for write in writes)
        and _unchanged_receiver(proof, [use for use in uses if isinstance(use.ctx, ast.Load)])
    )


def _stores_executor(proof: AsyncApiProof, target: ast.Attribute) -> bool:
    match proof.context.parents.get(target):
        case ast.Assign(targets=[only], value=value) if only is target:
            return _constructs_executor(proof, value)
        case ast.AnnAssign(value=ast.expr() as value):
            return _constructs_executor(proof, value)
        case _:
            return False


def _constructs_executor(proof: AsyncApiProof, value: ast.expr) -> bool:
    return isinstance(value, ast.Call) and any(proof.imported(value.func, name) for name in _EXECUTORS)


def _unchanged_receiver(proof: AsyncApiProof, reads: Sequence[ast.expr]) -> bool:
    for read in reads:
        parent = proof.context.parents.get(read)
        if isinstance(parent, ast.Call) and read in parent.args:
            continue
        if isinstance(parent, ast.keyword) and isinstance(proof.context.parents.get(parent), ast.Call):
            continue
        if (
            not isinstance(parent, ast.Attribute)
            or parent.value is not read
            or parent.attr in {"__dict__", "__setattr__", "__delattr__", "__getattribute__"}
        ):
            return False
        consumer = proof.context.parents.get(parent)
        match consumer:
            case ast.Call() if consumer.func is parent:
                continue
            case ast.Call() if parent in consumer.args and proof.imported(consumer.func, "asyncio.to_thread"):
                continue
            case _:
                pass
        return False
    return True
