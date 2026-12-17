from __future__ import annotations

import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._async_lifecycle import (
    AsyncApiProof,
    child_owner_member as _child_owner_member,
    child_owner_namespaces as _child_owner_namespaces,
    method_receiver,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_BAD = "import asyncio\n\nasync def run(args):\n    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)\n    return await process.communicate()\n"
_GOOD = "import asyncio\nfrom contextlib import suppress\n\nasync def run(args):\n    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)\n    try:\n        return await process.communicate()\n    except asyncio.CancelledError:\n        if process.returncode is None:\n            with suppress(ProcessLookupError):\n                process.kill()\n        await process.communicate()\n        raise\n"

_WAIT_METHODS = frozenset({"wait", "communicate"})
_GLOBAL_REAPERS = frozenset({"wait", "waitpid", "waitid", "wait3", "wait4"})


@dataclass(frozen=True, slots=True)
class _AsyncChildWait:
    awaited: ast.Await
    call: ast.Call
    receiver: ast.Name
    owner: ast.AsyncFunctionDef


@final
class AsyncSubprocessCancellationCleanup(Rule):
    id: str = "async-subprocess-cancellation-cleanup"
    code: str = "SARJ537"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Settle locally owned asyncio subprocesses when their caller is cancelled.",
        rationale="Cancelling an asyncio process wait does not terminate its child; a locally owned subprocess can keep running with unsettled pipes and exit status.",
        remediation="Arrange cancellation cleanup that settles the owned child and preserves caller cancellation under the application's termination and pipe-handling policy.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks a unique direct local assignment from asyncio.create_subprocess_exec/shell followed by a direct, unguarded await of wait/communicate in the same async function.",
            "Handles must not escape or have reads other than direct awaited wait/communicate calls and later read-only returncode observations. Earlier status observations/polling, try/finally, cancellation handlers, managed wrappers, borrowed/aliased handles, earlier process settlement and unknown lifecycle helpers conservatively abstain.",
            "Visible os child-reaper imports/calls and SIGCHLD ownership exclude the file using the existing subprocess ownership proof. Native API replacement, frame/module introspection, code mutation and bound attribute setters invalidate provenance.",
            "Cross-function lifecycle, fields, dynamic mutation, arbitrary exit paths and generated files are not analyzed. Choosing termination, escalation, process groups and pipe handling requires the application's ownership policy; no automatic rewrite is provided.",
        ),
        examples={
            "async-wait-without-cancellation-cleanup": RuleExample(
                title="Cancelling communication can leave the owned child running",
                outcome=ExampleOutcome.MATCH,
                files={"app/processes.py": _BAD},
                focus_path="app/processes.py",
                expected_count=1,
                public=True,
            ),
            "async-child-cancellation-cleanup": RuleExample(
                title="Settle the owned child before propagating cancellation",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/processes.py": _GOOD},
                focus_path="app/processes.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not any(symbol in context.symbol_source for symbol in ("create_subprocess_exec", "create_subprocess_shell"))
            or context.generated
            or context.tree is None
        ):
            return []
        return sorted(_async_process_diagnostics(context, self.code), key=lambda finding: (finding.line, finding.col))


def _async_process_diagnostics(context: PythonFileContext, code: str) -> list[Diagnostic]:
    candidates = [
        candidate
        for awaited in context.nodes(ast.Await)
        if (candidate := _direct_child_wait(context, awaited)) is not None
    ]
    if not candidates or _global_child_owner(context):
        return []
    proof = AsyncApiProof(context)
    findings: list[Diagnostic] = []
    reported: set[ast.Name] = set()
    for candidate in candidates:
        binding = _created_child_binding(proof, candidate.receiver, candidate.awaited, candidate.owner)
        call = candidate.call
        if (
            binding is None
            or binding in reported
            or not _child_reads_are_unsettled_waits(proof, binding, candidate.awaited, candidate.owner)
            or context.suppressions.is_suppressed(call.lineno, code)
        ):
            continue
        reported.add(binding)
        findings.append(
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=code,
                severity=Severity.ERROR,
                message="cancelling this unguarded wait can leave its locally owned subprocess unsettled; add cancellation cleanup that settles the child and preserves caller cancellation",
            )
        )
    return findings


def _direct_child_wait(context: PythonFileContext, awaited: ast.Await) -> _AsyncChildWait | None:
    call = awaited.value
    statement = context.parents.get(awaited)
    if (
        not isinstance(call, ast.Call)
        or not isinstance(statement, ast.Expr | ast.Assign | ast.AnnAssign | ast.Return)
        or statement.value is not awaited
    ):
        return None
    owner = context.parents.get(statement)
    receiver = method_receiver(call, _WAIT_METHODS)
    if not isinstance(owner, ast.AsyncFunctionDef) or receiver is None:
        return None
    return _AsyncChildWait(awaited=awaited, call=call, receiver=receiver, owner=owner)


def _created_child_binding(
    proof: AsyncApiProof, receiver: ast.Name, awaited: ast.Await, owner: ast.AsyncFunctionDef
) -> ast.Name | None:
    assigned = proof.assignment(receiver, awaited)
    if assigned is None:
        return None
    binding = assigned.binding
    value = assigned.value
    if (
        proof.provenance.scope(binding) is not owner
        or not isinstance(value, ast.Await)
        or not isinstance(value.value, ast.Call)
        or not any(
            proof.imported(value.value.func, f"asyncio.{name}")
            for name in ("create_subprocess_exec", "create_subprocess_shell")
        )
    ):
        return None
    return binding


def _child_reads_are_unsettled_waits(
    proof: AsyncApiProof, binding: ast.Name, awaited: ast.Await, owner: ast.AsyncFunctionDef
) -> bool:
    for read in proof.provenance.binding_reads(binding.id, binding):
        member = proof.context.parents.get(read)
        if proof.provenance.scope(read) is not owner or not isinstance(member, ast.Attribute):
            return False
        if member.attr == "returncode" and isinstance(member.ctx, ast.Load):
            if member.lineno <= awaited.lineno:
                return False
            continue
        if not _is_same_or_later_wait(proof, member, awaited):
            return False
    return True


def _is_same_or_later_wait(proof: AsyncApiProof, member: ast.Attribute, awaited: ast.Await) -> bool:
    consumer = proof.context.parents.get(member)
    wait = proof.context.parents.get(consumer) if consumer is not None else None
    if member.attr not in _WAIT_METHODS or not isinstance(consumer, ast.Call) or consumer.func is not member:
        return False
    return isinstance(wait, ast.Await) and wait.value is consumer and wait.lineno >= awaited.lineno


def _global_child_owner(context: PythonFileContext) -> bool:
    namespaces = _child_owner_namespaces(context)
    for node in context.nodes(ast.ImportFrom, ast.Attribute, ast.Name):
        match node:
            case ast.ImportFrom() if _imports_child_owner(node):
                return True
            case ast.Name() if isinstance(node.ctx, ast.Load) and node.id in namespaces:
                parent = context.parents.get(node)
                if not isinstance(parent, ast.Attribute) or parent.value is not node or parent.attr == "__dict__":
                    return True
            case _:
                if isinstance(node, ast.Attribute) and _child_owner_member(node, namespaces):
                    return True
    return False


def _imports_child_owner(node: ast.ImportFrom) -> bool:
    return (node.module == "os" and any(alias.name in _GLOBAL_REAPERS for alias in node.names)) or (
        node.module == "signal" and any(alias.name == "SIGCHLD" for alias in node.names)
    )
