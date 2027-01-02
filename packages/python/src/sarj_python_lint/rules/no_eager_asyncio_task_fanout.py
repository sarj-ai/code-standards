from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof
from sarj_python_lint.rules._eager_fanout import BroadFanoutKind, ClassFanoutCache, broad_fanout_dispatches
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_STREAM_TYPES = frozenset(
    {"collections.abc.Iterable", "collections.abc.Iterator", "typing.Iterable", "typing.Iterator"}
)
_MESSAGE = (
    "Unpacking this comprehension creates one task per input item before gather is awaited. "
    "The semaphore limits work inside each task. "
    "Bound task allocation with a fixed batch size or worker pool."
)
_MAPPER_MESSAGE = (
    "Unpacking this mapped iterable creates one task per input item before gather is awaited. "
    "The semaphore limits work inside each task. "
    "Bound task allocation with a fixed batch size or worker pool."
)
_TASK_GROUP_MESSAGE = (
    "This TaskGroup schedules one task per input item before any semaphore slot is acquired. "
    "The semaphore limits work inside each task. "
    "Bound task allocation with a fixed batch size or worker pool."
)
_TASK_COLLECTION_MESSAGE = (
    "This task collection creates one task per input item before any semaphore slot is acquired. "
    "The semaphore limits work inside each task. "
    "Bound task allocation with a fixed batch size or worker pool."
)
_JOB = """\
from collections.abc import Iterator
import asyncio
{batch_import}

async def send_all(records: Iterator[int], send):
    semaphore = asyncio.Semaphore(4)

    async def send_one(record: int):
        async with semaphore:
            return await send(record)

{dispatch}
"""
_GATHER = (
    "await asyncio.gather(*(asyncio.create_task(send_one(record)) for record in {source}), return_exceptions=True)"
)
_EAGER = _JOB.format(batch_import="", dispatch="    return " + _GATHER.format(source="records"))
_IMPLICIT_EAGER = _EAGER.replace("asyncio.create_task(send_one(record))", "send_one(record)")
_CHUNKED = _JOB.format(
    batch_import="from itertools import batched\n",
    dispatch=(
        "    results = []\n"
        "    for batch in batched(records, 16, strict=False):\n"
        "        results.extend(" + _GATHER.format(source="batch") + ")\n"
        "    return results"
    ),
)
_IMPLICIT_CHUNKED = _CHUNKED.replace("asyncio.create_task(send_one(record))", "send_one(record)")
_TASK_GROUP_EAGER = _JOB.format(
    batch_import="",
    dispatch=(
        "    async with asyncio.TaskGroup() as group:\n"
        "        for record in records:\n"
        "            group.create_task(send_one(record))"
    ),
)
_TASK_GROUP_CHUNKED = _JOB.format(
    batch_import="from itertools import batched\n",
    dispatch=(
        "    for batch in batched(records, 16, strict=False):\n"
        "        async with asyncio.TaskGroup() as group:\n"
        "            for record in batch:\n"
        "                group.create_task(send_one(record))"
    ),
)


@final
class NoEagerAsyncioTaskFanout(Rule):
    id = "no-eager-asyncio-task-fanout"
    code = "SARJ624"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Bound task allocation before scheduling semaphore-guarded work.",
        rationale=(
            "Unpacking a comprehension into asyncio.gather consumes the input before gather is awaited. "
            "Each item gets a task, either explicitly or when gather wraps a coroutine, before that coroutine acquires "
            "the semaphore. Live tasks can grow with input size even with a fixed number of operations in flight."
        ),
        remediation=(
            "Schedule one bounded batch at a time or have a fixed number of workers pull from the input. "
            "Preserve result ordering, failure handling and cancellation cleanup when changing the scheduling strategy."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an error for a straight-line async function that constructs a local asyncio.Semaphore or "
                "BoundedSemaphore and defines one local coroutine that enters it, then awaits asyncio.gather in an "
                "expression, return or local assignment, or enters an import-proven asyncio.TaskGroup block over a "
                "direct Iterable or Iterator parameter."
            ),
            (
                "Reports a warning for broader eager fan-outs in methods, safe-decorated functions, or functions with "
                "setup statements before the semaphore, including class-owned self semaphores initialized in __init__, "
                "semaphore parameters, sibling class worker methods (direct or one-hop), multi-argument inner workers, "
                "unpacked map/starmap gather calls, eager create_task collections awaited with wait/gather/as_completed, "
                "filtered TaskGroup loops, and locally uncapped Sequence, Mapping, collection, awaited-fetch, or "
                "comprehension sources."
            ),
            (
                "Literal batches, slices, length-checked or helper-validated inputs, chunk loops, calls with explicit "
                "limit parameters, indirect scheduling, tests and generated files are excluded."
            ),
        ),
        examples={
            "eager-semaphore-guarded-tasks": RuleExample(
                title="The gather allocates a task for every input item",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/dispatch.py": _EAGER},
                focus_path="jobs/dispatch.py",
                expected_count=1,
                public=True,
            ),
            "implicit-eager-semaphore-guarded-tasks": RuleExample(
                scenario="implicit-gather",
                title="Gather schedules raw coroutines as tasks too",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/dispatch.py": _IMPLICIT_EAGER},
                focus_path="jobs/dispatch.py",
                expected_count=1,
                public=True,
            ),
            "implicit-bounded-task-batches": RuleExample(
                scenario="implicit-gather",
                title="Gather schedules a bounded batch of raw coroutines",
                outcome=ExampleOutcome.NO_MATCH,
                files={"jobs/dispatch.py": _IMPLICIT_CHUNKED},
                focus_path="jobs/dispatch.py",
                expected_count=0,
                public=True,
            ),
            "bounded-task-batches": RuleExample(
                title="Each batch allocates at most 16 tasks",
                outcome=ExampleOutcome.NO_MATCH,
                files={"jobs/dispatch.py": _CHUNKED},
                focus_path="jobs/dispatch.py",
                expected_count=0,
                public=True,
            ),
            "eager-task-group-fanout": RuleExample(
                scenario="task-group",
                title="The TaskGroup allocates a task for every input item",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/dispatch.py": _TASK_GROUP_EAGER},
                focus_path="jobs/dispatch.py",
                expected_count=1,
                public=True,
            ),
            "bounded-task-group-batches": RuleExample(
                scenario="task-group",
                title="Each TaskGroup batch allocates at most 16 tasks",
                outcome=ExampleOutcome.NO_MATCH,
                files={"jobs/dispatch.py": _TASK_GROUP_CHUNKED},
                focus_path="jobs/dispatch.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not _has_candidate_symbols(context.symbol_source)
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []

        proof = AsyncApiProof(context)
        class_cache: ClassFanoutCache = {}
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(ast.AsyncFunctionDef):
            found = _straight_line_fanout(function, proof)
            if found is not None:
                task, message = found
                if not context.suppressions.is_suppressed(task.lineno, self.code):
                    diagnostics.append(
                        Diagnostic(
                            path=context.path,
                            line=task.lineno,
                            col=task.col_offset + 1,
                            code=self.code,
                            message=message,
                            severity=Severity.ERROR,
                        )
                    )
                continue
            for broad in broad_fanout_dispatches(function, proof, class_cache=class_cache):
                if context.suppressions.is_suppressed(broad.task.lineno, self.code):
                    continue
                match broad.kind:
                    case BroadFanoutKind.TASK_GROUP:
                        message = _TASK_GROUP_MESSAGE
                    case BroadFanoutKind.TASK_COLLECTION:
                        message = _TASK_COLLECTION_MESSAGE
                    case BroadFanoutKind.MAPPER:
                        message = _MAPPER_MESSAGE
                    case BroadFanoutKind.GATHER:
                        message = _MESSAGE
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=broad.task.lineno,
                        col=broad.task.col_offset + 1,
                        code=self.code,
                        message=message,
                        severity=Severity.WARNING,
                    )
                )
        return diagnostics


def _has_candidate_symbols(symbols: str) -> bool:
    return "Semaphore" in symbols and (
        "gather" in symbols
        or ("create_task" in symbols and ("TaskGroup" in symbols or "wait" in symbols or "as_completed" in symbols))
    )


def _straight_line_fanout(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> tuple[ast.Call, str] | None:
    if function.decorator_list:
        return None
    match _body(function):
        case [
            ast.Assign(targets=[ast.Name() as binding], value=ast.Call() as semaphore),
            ast.AsyncFunctionDef() as worker,
            *dispatch,
        ] if _semaphore_constructor(semaphore, proof) and _enters_semaphore(worker, binding, proof):
            pass
        case _:
            return None
    match dispatch:
        case [
            ast.Return(value=ast.Await(value=ast.Call() as gather))
            | ast.Expr(value=ast.Await(value=ast.Call() as gather))
        ] | [
            ast.Assign(targets=[ast.Name()], value=ast.Await(value=ast.Call() as gather))
            | ast.AnnAssign(target=ast.Name(), simple=1, value=ast.Await(value=ast.Call() as gather)),
            *_,
        ]:
            task = _task_from_gather(gather, worker, proof)
            return None if task is None else (task, _MESSAGE)
        case [ast.AsyncWith() as group_block] | [ast.AsyncWith() as group_block, ast.Return()]:
            task = _task_from_task_group(group_block, worker, proof)
            return None if task is None else (task, _TASK_GROUP_MESSAGE)
        case _:
            return None


def _body(function: ast.AsyncFunctionDef) -> list[ast.stmt]:
    return function.body[1:] if ast.get_docstring(function, clean=False) is not None else function.body


def _semaphore_constructor(call: ast.Call, proof: AsyncApiProof) -> bool:
    if call.keywords or len(call.args) > 1:
        return False
    if call.args:
        size = call.args[0]
        if isinstance(size, ast.Name):
            if (assignment := proof.assignment(size, size)) is None:
                return False
            size = assignment.value
        if not isinstance(size, ast.Constant) or type(size.value) is not int or size.value <= 0:
            return False
    return proof.imported(call.func, "asyncio.Semaphore") or proof.imported(call.func, "asyncio.BoundedSemaphore")


def _enters_semaphore(worker: ast.AsyncFunctionDef, binding: ast.Name, proof: AsyncApiProof) -> bool:
    args = worker.args
    if len(args.posonlyargs) + len(args.args) != 1 or args.defaults or args.kwonlyargs:
        return False
    match _body(worker):
        case [ast.AsyncWith(items=[ast.withitem(context_expr=ast.Name() as lock, optional_vars=None)])]:
            return proof.provenance.binding(lock.id, lock) is binding
        case _:
            return False


def _task_from_gather(gather: ast.Call, worker: ast.AsyncFunctionDef, proof: AsyncApiProof) -> ast.Call | None:
    if len(gather.keywords) > 1 or not all(
        keyword.arg == "return_exceptions"
        and isinstance(keyword.value, ast.Constant)
        and type(keyword.value.value) is bool
        for keyword in gather.keywords
    ):
        return None
    match gather.args:
        case [ast.Starred(value=(ast.ListComp() | ast.GeneratorExp()) as comprehension)]:
            return _task_from_comprehension(comprehension, gather, worker, proof)
        case _:
            return None


def _task_from_comprehension(
    comprehension: ast.ListComp | ast.GeneratorExp, gather: ast.Call, worker: ast.AsyncFunctionDef, proof: AsyncApiProof
) -> ast.Call | None:
    match comprehension.generators:
        case [ast.comprehension(target=ast.Name(id=item), iter=ast.Name() as source, ifs=[], is_async=0)]:
            if not _stream_parameter(source.id, gather, proof):
                return None
        case _:
            return None

    if not proof.imported(gather.func, "asyncio.gather"):
        return None
    match comprehension.elt:
        case ast.Call(func=ast.Name() as coroutine, args=[ast.Name(id=argument)], keywords=[]) as task:
            pass
        case (
            ast.Call(
                args=[ast.Call(func=ast.Name() as coroutine, args=[ast.Name(id=argument)], keywords=[])], keywords=[]
            ) as task
        ) if proof.imported(task.func, "asyncio.create_task"):
            pass
        case _:
            return None
    return task if argument == item and proof.provenance.async_function(coroutine, coroutine) is worker else None


def _task_from_task_group(
    group_block: ast.AsyncWith, worker: ast.AsyncFunctionDef, proof: AsyncApiProof
) -> ast.Call | None:
    match group_block.items:
        case [
            ast.withitem(
                context_expr=ast.Call(args=[], keywords=[]) as group_call,
                optional_vars=ast.Name() as group_binding,
            )
        ] if proof.imported(group_call.func, "asyncio.TaskGroup"):
            pass
        case _:
            return None

    match group_block.body:
        case [
            ast.For(
                target=ast.Name(id=item),
                iter=ast.Name() as source,
                body=[ast.Expr(value=ast.Call() as task)],
                orelse=[],
            )
        ]:
            return (
                task
                if _stream_parameter(source.id, group_block, proof)
                and _is_group_worker_task(task, group_binding, worker, item, proof)
                else None
            )
        case [ast.Assign(targets=[ast.Name()], value=ast.ListComp() as comp) | ast.Expr(value=ast.ListComp() as comp)]:
            return _task_from_group_comprehension(comp, group_binding, group_block, worker, proof)
        case _:
            return None


def _task_from_group_comprehension(
    comp: ast.ListComp,
    group_binding: ast.Name,
    origin: ast.AST,
    worker: ast.AsyncFunctionDef,
    proof: AsyncApiProof,
) -> ast.Call | None:
    match comp.generators:
        case [ast.comprehension(target=ast.Name(id=item), iter=ast.Name() as source, ifs=[], is_async=0)] if (
            _stream_parameter(source.id, origin, proof)
        ):
            pass
        case _:
            return None
    match comp.elt:
        case ast.Call() as task if _is_group_worker_task(task, group_binding, worker, item, proof):
            return task
        case _:
            return None


def _is_group_worker_task(
    task: ast.Call,
    group_binding: ast.Name,
    worker: ast.AsyncFunctionDef,
    item: str,
    proof: AsyncApiProof,
) -> bool:
    match task:
        case ast.Call(
            func=ast.Attribute(value=ast.Name() as receiver, attr="create_task"),
            args=[ast.Call(func=ast.Name() as coroutine, args=[ast.Name(id=argument)], keywords=[])],
            keywords=[],
        ):
            return (
                argument == item
                and proof.provenance.binding(receiver.id, receiver) is group_binding
                and proof.provenance.async_function(coroutine, coroutine) is worker
            )
        case _:
            return False


def _stream_parameter(name: str, gather: ast.AST, proof: AsyncApiProof) -> bool:
    binding = proof.provenance.binding(name, gather)
    owner = proof.provenance.scope(gather)
    if not isinstance(binding, ast.arg) or not isinstance(binding.annotation, ast.Subscript) or owner is None:
        return False
    annotation = binding.annotation.value
    root = annotation
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return False
    match proof.provenance.binding(root.id, owner):
        case ast.alias() as imported:
            return import_name_for_binding(annotation, imported, proof.context.parents.get(imported)) in _STREAM_TYPES
        case _:
            return False
