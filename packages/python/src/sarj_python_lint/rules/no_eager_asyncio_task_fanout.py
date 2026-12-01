from __future__ import annotations

import ast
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
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof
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
_CHUNKED = _JOB.format(
    batch_import="from itertools import batched\n",
    dispatch=(
        "    results = []\n"
        "    for batch in batched(records, 16, strict=False):\n"
        "        results.extend(" + _GATHER.format(source="batch") + ")\n"
        "    return results"
    ),
)


@final
class NoEagerAsyncioTaskFanout(Rule):
    id = "no-eager-asyncio-task-fanout"
    code = "SARJ624"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Bound task allocation before scheduling semaphore-guarded work.",
        rationale=(
            "Unpacking a comprehension into asyncio.gather consumes the input before gather is awaited. "
            "With asyncio.create_task in the comprehension, each item gets a task before its coroutine acquires "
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
                "Recognizes a straight-line async function that constructs a local asyncio.Semaphore or "
                "BoundedSemaphore, defines one local coroutine that enters it, and directly awaits or returns "
                "an awaited asyncio.gather. The semaphore has its default size or a positive integer size known "
                "from the source."
            ),
            (
                "Matches one starred list or generator comprehension that calls asyncio.create_task on the local "
                "coroutine for every item of a direct Iterable or Iterator parameter. The function has no local "
                "input cap. Caller-side bounds are outside the analysis."
            ),
            "Literal batches, slices, chunk loops, guarded input, indirect scheduling, tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="eager-semaphore-guarded-tasks",
                title="The gather allocates a task for every input item",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("jobs/dispatch.py", _EAGER),),
                focus_path=PurePosixPath("jobs/dispatch.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="bounded-task-batches",
                title="Each batch allocates at most 16 tasks",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("jobs/dispatch.py", _CHUNKED),),
                focus_path=PurePosixPath("jobs/dispatch.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not all(symbol in context.symbol_source for symbol in ("gather", "create_task", "Semaphore"))
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []

        proof = AsyncApiProof(context)
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(ast.AsyncFunctionDef):
            task = _straight_line_fanout(function, proof)
            if task is not None and not context.suppressions.is_suppressed(task.lineno, self.code):
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=task.lineno,
                        col=task.col_offset + 1,
                        code=self.code,
                        message=_MESSAGE,
                        severity=Severity.WARNING,
                    )
                )
        return diagnostics


def _straight_line_fanout(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> ast.Call | None:
    if function.decorator_list:
        return None
    match _body(function):
        case [
            ast.Assign(targets=[ast.Name() as binding], value=ast.Call() as semaphore),
            ast.AsyncFunctionDef() as worker,
            ast.Return(value=ast.Await(value=ast.Call() as gather))
            | ast.Expr(value=ast.Await(value=ast.Call() as gather)),
        ] if _semaphore_constructor(semaphore, proof) and _enters_semaphore(worker, binding, proof):
            return _task_from_gather(gather, worker, proof)
        case _:
            return None


def _body(function: ast.AsyncFunctionDef) -> list[ast.stmt]:
    return function.body[1:] if ast.get_docstring(function, clean=False) is not None else function.body


def _semaphore_constructor(call: ast.Call, proof: AsyncApiProof) -> bool:
    if call.keywords or len(call.args) > 1:
        return False
    if call.args:
        size = call.args[0]
        match size:
            case ast.Name():
                assignment = proof.assignment(size, size)
                if assignment is None:
                    return False
                size = assignment.value
            case _:
                pass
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

    match comprehension.elt:
        case (
            ast.Call(
                args=[ast.Call(func=ast.Name() as coroutine, args=[ast.Name(id=argument)], keywords=[])], keywords=[]
            ) as task
        ) if (
            argument == item
            and proof.imported(gather.func, "asyncio.gather")
            and proof.imported(task.func, "asyncio.create_task")
            and proof.provenance.async_function(coroutine, coroutine) is worker
        ):
            return task
        case _:
            return None


def _stream_parameter(name: str, gather: ast.Call, proof: AsyncApiProof) -> bool:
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
