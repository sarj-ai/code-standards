from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, auto
from functools import cached_property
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof, reflected_attributes
from sarj_python_lint.rules._docstrings import without_docstring as _without_docstring
from sarj_python_lint.rules._unguarded_awaits import UnguardedAwaits, queue_names, returns_exceptions
from sarj_python_lint.rules.cancel_owned_task_without_join import unjoined_lifespan_child


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_LOOP_SOURCES = ("asyncio.get_running_loop", "asyncio.get_event_loop", "asyncio.new_event_loop")
_INERT_TASK_METHODS = frozenset(
    {
        "cancel",
        "cancelled",
        "cancelling",
        "done",
        "get_context",
        "get_coro",
        "get_loop",
        "get_name",
        "remove_done_callback",
        "set_name",
        "uncancel",
    }
)
_CONTAINER_INSERTS = frozenset({"add", "append"})
_CONTAINER_REMOVALS = frozenset({"discard", "remove"})
_CONTAINER_MEMBERSHIP = _CONTAINER_INSERTS | _CONTAINER_REMOVALS
_CONTAINER_ELEMENTS = frozenset({"get", "pop"})
_CONTAINER_COPIES = frozenset({"list", "tuple", "set", "frozenset", "sorted"})
_CONTAINER_BUILDERS = frozenset({"set", "list", "dict"})
_MESSAGE = (
    "nothing observes this stored task's outcome, so its failure surfaces only as "
    '"Task exception was never retrieved" at garbage collection, or never once the finished task is cancelled; '
    "await or gather it where its owner stops, "
    "or add a done callback that logs task.exception()"
)
_UNSTORED_MESSAGE = (
    "this unstored asyncio task or executor future is discarded immediately, so CPython may garbage-collect "
    "it mid-flight and silently drop its exception; store a strong reference owned by the lifecycle or await it"
)
_EXECUTOR_MESSAGE = (
    "nothing observes this stored executor future's outcome, so its failure surfaces only as "
    '"Future exception was never retrieved" at garbage collection, or never once the future is cancelled; '
    "await or gather it where its owner stops, or add a done callback that logs future.exception()"
)
_THREADSAFE_MESSAGE = (
    "nothing reads this run_coroutine_threadsafe future, so asyncio drops the coroutine's exception without "
    "logging it; call result() from the submitting thread, await asyncio.wrap_future(future), "
    "or add a done callback that logs future.exception()"
)
_SHIELD_MESSAGE = (
    "asyncio.shield starts this work as a task that nothing holds, so once the caller is cancelled nobody waits for "
    "it and it can be garbage-collected mid-flight; store the task, shield that, and on CancelledError repeat "
    "asyncio.wait({task}) until it is done before re-raising"
)
_JOINED_MESSAGE = (
    "every wait for this task throws its outcome away, so no code learns that it failed; where the task is created, add a done "
    "callback that logs task.exception() unless task.cancelled(), or run the work in an asyncio.TaskGroup"
)
_BAD = """import asyncio


class Recorder:
    def start(self) -> None:
        self._upload = asyncio.create_task(self._send())

    def stop(self) -> None:
        self._upload.cancel()

    async def _send(self) -> None:
        await asyncio.sleep(1)
"""
_GOOD = (
    _BAD.replace(
        "    def stop(self) -> None:\n        self._upload.cancel()\n",
        "    async def stop(self) -> None:\n        self._upload.cancel()\n"
        "        await asyncio.gather(self._upload, return_exceptions=True)\n",
    )
    .replace("(self._send())\n", "(self._send())\n        self._upload.add_done_callback(_log_failure)\n")
    .replace("import asyncio\n", "import asyncio\n\nfrom loguru import logger\n")
    + """

def _log_failure(upload: asyncio.Task[None]) -> None:
    if not upload.cancelled() and (error := upload.exception()) is not None:
        logger.opt(exception=error).error("recording not uploaded")
"""
)
_JOINED_BAD = """import asyncio
from collections.abc import AsyncIterable


async def copy(frames: AsyncIterable[bytes], copied: asyncio.Queue[bytes], stopped: asyncio.Event) -> None:
    copying = asyncio.create_task(_copy(frames, copied))
    await stopped.wait()
    copying.cancel()
    await asyncio.gather(copying, return_exceptions=True)


async def _copy(frames: AsyncIterable[bytes], copied: asyncio.Queue[bytes]) -> None:
    async for frame in frames:
        await copied.put(frame)
"""
_JOINED_GOOD = _JOINED_BAD.replace(
    "    copying = asyncio.create_task(_copy(frames, copied))\n"
    "    await stopped.wait()\n"
    "    copying.cancel()\n"
    "    await asyncio.gather(copying, return_exceptions=True)\n",
    "    async with asyncio.TaskGroup() as group:\n"
    "        copying = group.create_task(_copy(frames, copied))\n"
    "        await stopped.wait()\n"
    "        copying.cancel()\n",
)
_SHIELD_BAD = """import asyncio


async def finish(call_id: str) -> None:
    await asyncio.shield(_save(call_id))


async def _save(call_id: str) -> None:
    await asyncio.sleep(1)
"""
_SHIELD_GOOD = _SHIELD_BAD.replace(
    "    await asyncio.shield(_save(call_id))\n",
    "    saving = asyncio.create_task(_save(call_id))\n"
    "    try:\n        await asyncio.shield(saving)\n"
    "    except asyncio.CancelledError:\n"
    "        while not saving.done():\n"
    "            with suppress(asyncio.CancelledError):\n"
    "                await asyncio.wait({saving})\n"
    "        raise\n",
).replace("import asyncio\n", "import asyncio\nfrom contextlib import suppress\n", 1)


class _Source(Enum):
    TASK = _MESSAGE
    EXECUTOR = _EXECUTOR_MESSAGE
    THREADSAFE = _THREADSAFE_MESSAGE


class _Kind(Enum):
    TASK = auto()
    CONTAINER = auto()


class _Outcome(Enum):
    OBSERVED = auto()
    THROWN_AWAY = auto()
    UNOBSERVED = auto()


@dataclass(frozen=True, slots=True)
class _Slot:
    kind: _Kind
    owner: ast.AST
    name: str


@dataclass(frozen=True, slots=True)
class _Use:
    slots: Sequence[_Slot]
    thrown_away: bool
    cancellation_asserted: bool


type _Successors = list[_Slot] | None


@final
class NoUnobservedTaskException(Rule):
    id = "no-unobserved-task-exception"
    code = "SARJ574"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Observe the outcome of every asyncio task and executor future.",
        rationale=(
            "An unstored task or executor future is only weakly referenced by the event loop, so CPython can "
            "garbage-collect it mid-flight, and a failed task that nothing awaits, gathers or inspects reports "
            'its exception only as "Task exception was never retrieved" at garbage collection—late, without the '
            "logging context of the code that started it. A discarded run_coroutine_threadsafe future is worse: "
            "asyncio copies the exception onto it and reports nothing. asyncio.shield(work()) hides the same unstored "
            "task: cancelling the caller, the case shield exists for, drops the caller's only reference to it. A gather "
            "with return_exceptions=True whose results nobody reads is no better: for the tasks it "
            "receives it also silences the garbage-collection report."
        ),
        remediation=(
            "Give every task or executor future one owner that retains a strong reference and observes its "
            "outcome. Where the task is created, add a done callback that logs task.exception() with the starting code's "
            "context unless task.cancelled(); it also covers a task that a discard callback has removed from its set. Or "
            "create it with TaskGroup.create_task inside the scope that waits for it: the group raises failures as an "
            "ExceptionGroup, and waits forever for an endless child unless that child is cancelled. Or await the task. "
            "Reading the results of a gather with return_exceptions=True works only when every task stays in its "
            "container until then; log the failures there, and raise one only when no other cleanup follows. Returning the task or "
            "passing it to the component that joins it also observes it. Before shielding work, store its task. When "
            "CancelledError arrives, repeat asyncio.wait until the task is done and then re-raise: awaiting the task "
            "itself would let a second cancellation cancel it. Or keep the task where shutdown waits for it."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Recognizes import-proven asyncio.create_task, asyncio.ensure_future of a call, and create_task or run_in_executor on a loop from asyncio.get_running_loop, get_event_loop or new_event_loop, and asyncio.run_coroutine_threadsafe. TaskGroup tasks and custom factories are not reported. Never-read local bindings are left to Ruff RUF006 and F841, so an executor or threadsafe future assigned to _ is not reported.",
            "Follows a task through local and closure names, private module names, private attributes of its own class, and set, list or dict containers those names build. Public attributes, parameters, other objects' attributes, global or nonlocal rebinding and reflective attribute access abstain because another component may own the task. Subclasses in other files are not inspected.",
            "Await, result(), exception(), return, yield, asyncio.gather/wait/wait_for/shield, asserting task.cancelled() and every unrecognized consumer count as observation. The exception is a join that throws the outcome away: an awaited, import-proven asyncio.wait or asyncio.gather with return_exceptions=True, also inside asyncio.wait_for or asyncio.shield, whose result is not used or is assigned to _, or a wait whose done tasks are assigned to _. It retrieves no failure, so the task's other uses decide. A done callback observes unless it resolves in the file to a container discard/remove or to a function whose task parameter is only cancelled, inspected for state or discarded.",
            "A coroutine resolved in the file whose body is one try statement, after at most assignments of constants or empty lists and dicts, with a non-re-raising except Exception or BaseException handler observes its own failures; so does a stored executor function of that shape, passed directly or through functools.partial. Executor functions and run_coroutine_threadsafe coroutines may also have a finally block that does not raise. Lifespan tasks reported by cancel-owned-task-without-join are left to that rule.",
            "Warns on a directly awaited, import-proven asyncio.shield of an inline asyncio.create_task or event-loop create_task, or of an inline call, also inside asyncio.ensure_future, to an undecorated async function or own-class method in the same file. A shield that is stored, returned or passed on, shielded names, plain or imported functions, other objects' methods, gather, wrap_future, to_thread, custom task factories and files with a plain import temporalio or an import of temporalio.workflow are not reported. A coroutine that handles its own failures is still reported, because its task can still be lost or outlive the caller's cleanup; so are one that registers asyncio.current_task() itself and a method that a subclass overrides.",
            "A task that only such a join waits for is reported when its coroutine is an undecorated function or own-class method in the file with an awaiting step that can fail unguarded. A task that only an asyncio.wait statement with one container and no keywords waits for is reported even when its steps are guarded, unless one try around its whole body handles every error. Guarded means inside try with an except Exception, BaseException or bare handler that does not re-raise or that logs or uses the error first, inside contextlib.suppress(Exception), inside a context manager that swallows errors, or in a same-file function that is guarded itself. A context manager swallows errors when its definition in the file does, or, when it is defined elsewhere, when its called name contains guard, suppress, contain, swallow or ignore as a word and no lock, span or timeout. Passing the error to capture_exception counts as logging it. Sleeps, pauses, asyncio.wait, a condition's wait_for(lambda: ...), put() on a name that the file only declares as a Queue, and wait(), get(), join(), acquire(), is_disconnected() and a new Future without arguments count as unable to fail; failures of plain calls, raise statements and entering an async with are not considered. A coroutine that only forwards to a function outside the file is not reported, and neither is a task whose cancellation an assert checks.",
            "Observation is not flow-sensitive: an observation of any binding of the same name, attribute or container counts for every task stored there.",
        ),
        examples={
            "cancelled-without-observation": RuleExample(
                title="A stored task is only cancelled, so its failure is never retrieved",
                outcome=ExampleOutcome.MATCH,
                files={"app/recorder.py": _BAD},
                focus_path="app/recorder.py",
                expected_count=1,
                public=True,
            ),
            "owner-gathers-task": RuleExample(
                title="A done callback logs the failure, and the owner waits for the task when it stops",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/recorder.py": _GOOD},
                focus_path="app/recorder.py",
                expected_count=0,
                public=True,
            ),
            "gathered-without-reading": RuleExample(
                title="The gather swallows the failure that stopped the copy",
                outcome=ExampleOutcome.MATCH,
                files={"app/frames.py": _JOINED_BAD},
                focus_path="app/frames.py",
                expected_count=1,
                public=True,
                scenario="joined",
            ),
            "copied-in-a-task-group": RuleExample(
                title="The task group raises the failure and stops the wait",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/frames.py": _JOINED_GOOD},
                focus_path="app/frames.py",
                expected_count=0,
                public=True,
                scenario="joined",
            ),
            "shielded-inline-coroutine": RuleExample(
                title="Cancelling the caller leaves the shielded save without an owner",
                outcome=ExampleOutcome.MATCH,
                files={"app/calls.py": _SHIELD_BAD},
                focus_path="app/calls.py",
                expected_count=1,
                public=True,
                scenario="shield",
            ),
            "shielded-stored-task": RuleExample(
                title="The caller waits for the stored task before it re-raises",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/calls.py": _SHIELD_GOOD},
                focus_path="app/calls.py",
                expected_count=0,
                public=True,
                scenario="shield",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        if (
            "create_task" not in context.symbol_source
            and "ensure_future" not in context.symbol_source
            and "run_in_executor" not in context.symbol_source
            and "run_coroutine_threadsafe" not in context.symbol_source
            and "shield" not in context.symbol_source
        ):
            return []
        analysis = _TaskObservation(context)
        diagnostics: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            message = _SHIELD_MESSAGE if analysis.shields_unheld_task(call) else analysis.diagnostic_message(call)
            if message is None:
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING if message is _SHIELD_MESSAGE else Severity.ERROR,
                    message=message,
                )
            )
        return diagnostics


@final
class _TaskObservation:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._proof = AsyncApiProof(context)
        self._parents = context.parents
        self._inventory = context.binding_inventory
        self._lifespan_children = frozenset(
            child for call in context.nodes(ast.Call) if (child := unjoined_lifespan_child(self._proof, call))
        )
        self._attributes: defaultdict[str, list[ast.Attribute]] = defaultdict(list)
        for node in context.nodes(ast.Attribute):
            self._attributes[node.attr].append(node)
        self._reflected = reflected_attributes(context)
        self._temporal_workflow = any(map(_imports_temporal_workflow, context.nodes(ast.Import, ast.ImportFrom)))

    def diagnostic_message(self, call: ast.Call) -> str | None:
        if (source := self._source(call)) is None:
            return None
        discarded = isinstance(self._parents.get(call), ast.Expr)
        if discarded and source is not _Source.THREADSAFE:
            return _UNSTORED_MESSAGE
        if self._self_observing(call, source):
            return None
        if discarded:
            return source.value
        match self._outcome(call):
            case _Outcome.UNOBSERVED:
                return source.value
            case _Outcome.THROWN_AWAY if source is _Source.TASK and self._may_lose_a_failure(call.args[0]):
                return _JOINED_MESSAGE
            case _:
                return None

    def _may_lose_a_failure(self, coroutine: ast.expr) -> bool:
        function = self._resolved_function(coroutine.func, coroutine) if isinstance(coroutine, ast.Call) else None
        return (
            isinstance(function, ast.AsyncFunctionDef)
            and not function.decorator_list
            and UnguardedAwaits(self._proof, self._resolved_function, self._queues).may_fail(function)
        )

    @cached_property
    def _queues(self) -> frozenset[str]:
        return queue_names(self._context.nodes(ast.arg, ast.AnnAssign, ast.Assign))

    def shields_unheld_task(self, call: ast.Call) -> bool:
        if (
            self._temporal_workflow
            or not isinstance(self._parents.get(call), ast.Await)
            or not self._proof.imported(call.func, "asyncio.shield")
        ):
            return False
        match call.args:
            case [ast.Call() as work]:
                pass
            case _:
                return False
        if self._proof.imported(work.func, "asyncio.ensure_future"):
            match work.args:
                case [ast.Call() as wrapped]:
                    work = wrapped
                case _:
                    return False
        if self._creates_task(work):
            return True
        function = self._resolved_function(work.func, work)
        return isinstance(function, ast.AsyncFunctionDef) and not function.decorator_list

    def _source(self, call: ast.Call) -> _Source | None:
        if self._creates_task(call):
            return _Source.TASK
        if self._runs_in_executor(call):
            return _Source.EXECUTOR
        if call.args and self._proof.imported(call.func, "asyncio.run_coroutine_threadsafe"):
            return _Source.THREADSAFE
        return None

    def _outcome(self, call: ast.Call) -> _Outcome:
        match self._parents.get(call):
            case ast.Assign(targets=[target]) | ast.AnnAssign(target=target) if target in self._lifespan_children:
                return _Outcome.OBSERVED
            case _:
                pass
        initial = self._use(call, _Kind.TASK)
        if (
            initial is None
            or (not initial.thrown_away and (not initial.slots or self._ruff_owned(initial.slots)))
            or (uses := self._transitive_uses(initial)) is None
        ):
            return _Outcome.OBSERVED
        if not any(use.thrown_away for use in uses):
            return _Outcome.UNOBSERVED
        return _Outcome.OBSERVED if any(use.cancellation_asserted for use in uses) else _Outcome.THROWN_AWAY

    def _transitive_uses(self, initial: _Use) -> list[_Use] | None:
        uses = [initial]
        pending = list(initial.slots)
        seen: set[_Slot] = set()
        while pending:
            slot = pending.pop()
            if slot in seen:
                continue
            seen.add(slot)
            if (following := self._uses(slot)) is None:
                return None
            uses.extend(following)
            pending.extend(successor for use in following for successor in use.slots)
        return uses

    def _uses(self, slot: _Slot) -> list[_Use] | None:
        uses: list[_Use] = []
        if (reads := self._slot_reads(slot)) is None:
            return None
        for read in reads:
            if (use := self._use(read, slot.kind)) is None:
                return None
            uses.append(use)
        return uses

    def _use(self, node: ast.expr, kind: _Kind) -> _Use | None:
        slots = self._expression_slots(node, kind)
        thrown_away = slots is None
        if slots is None:
            slots = self._joined_slots(node)
        return None if slots is None else _Use(slots, thrown_away, self._cancellation_asserted(node))

    def _cancellation_asserted(self, task: ast.expr) -> bool:
        parent = self._parents.get(task)
        if not isinstance(parent, ast.Attribute) or parent.attr != "cancelled":
            return False
        while isinstance(parent, ast.expr | ast.comprehension | ast.keyword):
            parent = self._parents.get(parent)
        return isinstance(parent, ast.Assert)

    def _joined_slots(self, node: ast.expr) -> _Successors:
        parent = self._parents.get(node)
        match parent:
            case ast.Starred():
                return self._joined_slots(parent)
            case ast.expr() if _collection_element(node, parent):
                return self._joined_slots(parent)
            case ast.Attribute(attr="values"):
                call = self._parents.get(parent)
                return self._joined_slots(call) if isinstance(call, ast.Call) else None
            case ast.Call(func=ast.Name(id=copied)) if copied in _CONTAINER_COPIES and self._builtin(copied, parent):
                return self._joined_slots(parent)
            case ast.Call() if self._proof.imported(parent.func, "asyncio.wait") or (
                self._proof.imported(parent.func, "asyncio.gather") and returns_exceptions(parent)
            ):
                return self._ignored_result_slots(parent)
            case _:
                return None

    def _ignored_result_slots(self, join: ast.Call) -> _Successors:
        awaited = self._parents.get(join)
        if isinstance(awaited, ast.Call) and any(
            self._proof.imported(awaited.func, wrapper) for wrapper in ("asyncio.wait_for", "asyncio.shield")
        ):
            return self._ignored_result_slots(awaited)
        if not isinstance(awaited, ast.Await):
            return None
        match self._parents.get(awaited):
            case ast.Expr() | ast.Assign(targets=[ast.Name(id="_")]):
                return []
            case ast.Assign(targets=[ast.Tuple(elts=[ast.Name(id="_"), unfinished])]) if self._proof.imported(
                join.func, "asyncio.wait"
            ):
                slot = self._storage_slot(unfinished, _Kind.CONTAINER)
                return None if slot is None else [slot]
            case _:
                return None

    def _ruff_owned(self, slots: Sequence[_Slot]) -> bool:
        return all(
            slot.kind is _Kind.TASK
            and isinstance(slot.owner, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda)
            and not self._slot_reads(slot)
            for slot in slots
        )

    def _creates_task(self, call: ast.Call) -> bool:
        if not call.args or isinstance(call.args[0], ast.Starred):
            return False
        match call.func:
            case ast.Attribute(value=loop, attr="create_task") as factory:
                return self._proof.imported(factory, "asyncio.create_task") or self._event_loop(loop, call)
            case ast.Name() | ast.Attribute(attr="ensure_future") as factory:
                return self._proof.imported(factory, "asyncio.create_task") or (
                    isinstance(call.args[0], ast.Call) and self._proof.imported(factory, "asyncio.ensure_future")
                )
            case _:
                return False

    def _runs_in_executor(self, call: ast.Call) -> bool:
        match call.func:
            case ast.Attribute(value=loop, attr="run_in_executor"):
                return self._event_loop(loop, call)
            case _:
                return False

    def _self_observing(self, call: ast.Call, source: _Source) -> bool:
        if source is _Source.EXECUTOR:
            worker = self._executor_worker(call)
            expected = ast.FunctionDef
        else:
            coroutine = call.args[0]
            worker = coroutine.func if isinstance(coroutine, ast.Call) else None
            expected = ast.AsyncFunctionDef
        function = None if worker is None else self._resolved_function(worker, call)
        if not isinstance(function, expected) or function.decorator_list:
            return False
        match _without_docstring(function.body):
            case [*setup, ast.Try(orelse=[], finalbody=cleanup, handlers=handlers)] if all(
                map(_binds_literal, setup)
            ) and (not cleanup or (source is not _Source.TASK and not _raises(cleanup))):
                return any(self._absorbs_failures(handler) for handler in handlers)
            case _:
                return False

    def _executor_worker(self, call: ast.Call) -> ast.expr | None:
        worker = next((keyword.value for keyword in call.keywords if keyword.arg == "func"), None)
        if worker is None and len(call.args) > 1:
            worker = call.args[1]
        match worker:
            case ast.Call(func=function, args=[bound, *_]) if self._proof.imported(function, "functools.partial"):
                return bound
            case _:
                return worker

    def _resolved_function(self, worker: ast.expr, at: ast.AST) -> ast.AST | None:
        match worker:
            case ast.Name(id=name):
                return self._proof.provenance.binding(name, at)
            case ast.Attribute(value=ast.Name() as receiver, attr=attribute):
                owner = self._proof.method_class(receiver)
                return _class_method(owner, attribute) if owner is not None else None
            case _:
                return None

    def _absorbs_failures(self, handler: ast.ExceptHandler) -> bool:
        caught = handler.type
        broad = caught is None or (
            isinstance(caught, ast.Name)
            and caught.id in {"Exception", "BaseException"}
            and self._builtin(caught.id, handler)
        )
        return broad and not _raises(handler.body)

    def _event_loop(self, expression: ast.expr, at: ast.AST) -> bool:
        if isinstance(expression, ast.Name):
            assigned = self._proof.assignment(expression, at)
            if assigned is None:
                return False
            expression = assigned.value
        return isinstance(expression, ast.Call) and any(
            self._proof.imported(expression.func, source) for source in _LOOP_SOURCES
        )

    def _expression_slots(self, node: ast.expr, kind: _Kind) -> _Successors:
        parent = self._parents.get(node)
        match parent:
            case ast.Expr() | ast.Compare() | ast.UnaryOp(op=ast.Not()):
                return []
            case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test) if (
                test is node
            ):
                return []
            case ast.BoolOp() if self._truth_test(parent):
                return []
            case ast.Assign(value=value) | ast.AnnAssign(value=value) | ast.NamedExpr(value=value) if value is node:
                return self._assignment_slots(parent, kind)
            case ast.Attribute(value=receiver, ctx=ast.Load()) if receiver is node:
                return self._member_slots(parent, kind)
            case ast.Call(func=function) if function is not node and node in parent.args:
                return self._argument_slots(parent, kind)
            case _:
                return self._structural_slots(node, parent, kind)

    def _structural_slots(self, node: ast.expr, parent: ast.AST | None, kind: _Kind) -> _Successors:
        if kind is _Kind.CONTAINER:
            return self._container_use_slots(node, parent)
        if isinstance(parent, ast.expr) and _collection_element(node, parent):
            return self._expression_slots(parent, _Kind.CONTAINER)
        return None

    def _container_use_slots(self, node: ast.expr, parent: ast.AST | None) -> _Successors:
        match parent:
            case ast.Subscript(value=receiver) if receiver is node:
                return self._expression_slots(parent, _Kind.TASK) if isinstance(parent.ctx, ast.Load) else []
            case ast.comprehension(iter=iterated) | ast.For(iter=iterated) if iterated is node:
                slot = self._storage_slot(parent.target, _Kind.TASK)
                return None if slot is None else [slot]
            case _:
                return None

    def _truth_test(self, node: ast.BoolOp) -> bool:
        parent = self._parents.get(node)
        match parent:
            case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
                return test is node
            case ast.UnaryOp(op=ast.Not()) | ast.Expr():
                return True
            case ast.BoolOp():
                return self._truth_test(parent)
            case _:
                return False

    def _assignment_slots(self, statement: ast.Assign | ast.AnnAssign | ast.NamedExpr, kind: _Kind) -> _Successors:
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        slots: list[_Slot] = []
        for target in targets:
            slot = (
                self._container_slot(target.value)
                if isinstance(target, ast.Subscript)
                else self._storage_slot(target, kind)
            )
            if slot is None:
                return None
            slots.append(slot)
        if isinstance(statement, ast.NamedExpr):
            following = self._expression_slots(statement, kind)
            if following is None:
                return None
            slots.extend(following)
        return slots

    def _member_slots(self, member: ast.Attribute, kind: _Kind) -> _Successors:
        call = self._parents.get(member)
        if not isinstance(call, ast.Call):
            return None
        if call.func is not member:
            return [] if kind is _Kind.CONTAINER and _removal_callback(member, call) else None
        if kind is _Kind.TASK:
            if member.attr == "cancelled" and _asserted(call, self._parents.get(call)):
                return None
            if member.attr in _INERT_TASK_METHODS:
                return []
            if member.attr == "add_done_callback" and len(call.args) == 1 and not call.keywords:
                return self._callback_slots(call.args[0], call)
            return None
        if member.attr in _CONTAINER_MEMBERSHIP or member.attr == "clear":
            return []
        if member.attr in _CONTAINER_ELEMENTS:
            return self._expression_slots(call, _Kind.TASK)
        if member.attr == "values" and not call.args:
            return self._expression_slots(call, _Kind.CONTAINER)
        return None

    def _argument_slots(self, call: ast.Call, kind: _Kind) -> _Successors:
        if len(call.args) != 1 or call.keywords:
            return None
        match call.func:
            case ast.Attribute(value=receiver, attr=attribute) if (
                kind is _Kind.TASK and attribute in _CONTAINER_MEMBERSHIP
            ):
                container = self._container_slot(receiver)
                return None if container is None else [container]
            case ast.Name(id="len") if kind is _Kind.CONTAINER and self._builtin("len", call):
                return []
            case ast.Name(id=builtin) if (
                kind is _Kind.CONTAINER and builtin in _CONTAINER_COPIES and self._builtin(builtin, call)
            ):
                return self._expression_slots(call, _Kind.CONTAINER)
            case _ if kind is _Kind.CONTAINER and self._discarded_wait(call):
                return []
            case _:
                return None

    def _discarded_wait(self, call: ast.Call) -> bool:
        awaited = self._parents.get(call)
        return (
            isinstance(awaited, ast.Await)
            and isinstance(self._parents.get(awaited), ast.Expr)
            and self._proof.imported(call.func, "asyncio.wait")
        )

    def _callback_slots(self, callback: ast.expr, at: ast.AST) -> _Successors:
        match callback:
            case ast.Attribute(value=receiver, attr=attribute) if attribute in _CONTAINER_REMOVALS:
                container = self._container_slot(receiver)
                return None if container is None else [container]
            case ast.Lambda():
                return _parameter_slot(callback, 0)
            case ast.Name(id=name):
                binding = self._proof.provenance.binding(name, at)
                if isinstance(binding, ast.FunctionDef | ast.AsyncFunctionDef) and not binding.decorator_list:
                    return _parameter_slot(binding, 0)
                return None
            case ast.Attribute(value=ast.Name() as receiver, attr=attribute):
                owner = self._proof.method_class(receiver)
                method = _class_method(owner, attribute) if owner is not None else None
                return None if method is None else _parameter_slot(method, 1)
            case _:
                return None

    def _storage_slot(self, target: ast.expr, kind: _Kind) -> _Slot | None:
        match target:
            case ast.Name(id=name):
                owner = self._defining_scope(name, target)
                if (
                    owner is None
                    or isinstance(owner, ast.ClassDef)
                    or name in self._inventory.external_bindings
                    or (isinstance(owner, ast.Module) and not _private(name))
                ):
                    return None
                return _Slot(kind, owner, name)
            case ast.Attribute(value=ast.Name() as receiver, attr=attribute) if (
                _private(attribute) and self._reflected is not None and attribute not in self._reflected
            ):
                owner = self._proof.method_class(receiver)
                return None if owner is None else _Slot(kind, owner, attribute)
            case _:
                return None

    def _container_slot(self, expression: ast.expr) -> _Slot | None:
        slot = self._storage_slot(expression, _Kind.CONTAINER)
        if slot is None:
            return None
        values = self._slot_values(slot)
        if not values or not all(self._builds_container(value) for value in values):
            return None
        return slot

    def _builds_container(self, value: ast.expr | None) -> bool:
        match value:
            case ast.List() | ast.Set() | ast.Dict() | ast.ListComp() | ast.SetComp() | ast.DictComp():
                return True
            case ast.Call(func=ast.Name(id=builtin), args=[], keywords=[]) if builtin in _CONTAINER_BUILDERS:
                return self._builtin(builtin, value)
            case ast.Call(func=function, args=[], keywords=[]):
                return self._proof.imported(function, "weakref.WeakSet")
            case ast.Call(
                func=function, args=[], keywords=[ast.keyword(arg="default_factory", value=ast.Name(id=factory))]
            ):
                return (
                    factory in _CONTAINER_BUILDERS
                    and self._builtin(factory, value)
                    and self._proof.imported(function, "dataclasses.field")
                )
            case _:
                return False

    def _slot_values(self, slot: _Slot) -> list[ast.expr | None] | None:
        if isinstance(slot.owner, ast.ClassDef):
            attributes = self._owned_attributes(slot)
            if attributes is None:
                return None
            targets: list[ast.AST] = [node for node in attributes if isinstance(node.ctx, ast.Store)]
            targets.extend(
                binding
                for binding in self._inventory.bindings.get(slot.owner, {}).get(slot.name, ())
                if isinstance(binding, ast.Name)
            )
        else:
            targets = list(self._inventory.bindings.get(slot.owner, {}).get(slot.name, ()))
        return [self._stored_value(target) for target in targets if not self._declaration(target)]

    def _declaration(self, target: ast.AST) -> bool:
        statement = self._parents.get(target)
        return isinstance(statement, ast.AnnAssign) and statement.value is None

    def _stored_value(self, target: ast.AST) -> ast.expr | None:
        match self._parents.get(target):
            case ast.Assign(targets=[only], value=value) if only is target:
                return value
            case ast.AnnAssign(target=annotated, value=value) if annotated is target:
                return value
            case _:
                return None

    def _slot_reads(self, slot: _Slot) -> list[ast.expr] | None:
        if isinstance(slot.owner, ast.ClassDef):
            attributes = self._owned_attributes(slot)
            return None if attributes is None else [node for node in attributes if isinstance(node.ctx, ast.Load)]
        return [
            read
            for read in self._inventory.reads.get(slot.name, ())
            if self._defining_scope(slot.name, read) is slot.owner
        ]

    def _owned_attributes(self, slot: _Slot) -> list[ast.Attribute] | None:
        attributes = self._attributes.get(slot.name, [])
        if any(
            not isinstance(node.value, ast.Name) or self._proof.method_class(node.value) is not slot.owner
            for node in attributes
        ):
            return None
        return attributes

    def _defining_scope(self, name: str, node: ast.AST) -> ast.AST | None:
        scope = self._inventory.scope(node)
        enclosing = False
        while scope is not None:
            if not (enclosing and isinstance(scope, ast.ClassDef)) and name in self._inventory.bindings.get(scope, {}):
                return scope
            enclosing = True
            scope = self._inventory.scope(scope)
        return None

    def _builtin(self, name: str, at: ast.AST) -> bool:
        return self._context.imports.builtin_is_unshadowed(name) and self._proof.provenance.binding(name, at) is None


def _collection_element(node: ast.expr, collection: ast.expr) -> bool:
    match collection:
        case ast.List(ctx=ast.Load()) | ast.Tuple(ctx=ast.Load()) | ast.Set():
            return True
        case ast.Dict(values=values):
            return node in values
        case ast.ListComp(elt=element) | ast.SetComp(elt=element) | ast.GeneratorExp(elt=element):
            return element is node
        case ast.DictComp(value=value):
            return value is node
        case _:
            return False


def _imports_temporal_workflow(statement: ast.Import | ast.ImportFrom) -> bool:
    match statement:
        case ast.Import(names=names):
            return any(alias.name in {"temporalio", "temporalio.workflow"} for alias in names)
        case ast.ImportFrom(module="temporalio", names=names):
            return any(alias.name == "workflow" for alias in names)
        case _:
            return statement.module == "temporalio.workflow"


def _raises(statements: Sequence[ast.stmt]) -> bool:
    return any(isinstance(node, ast.Raise) for statement in statements for node in walk_ast(statement))


def _binds_literal(statement: ast.stmt) -> bool:
    match statement:
        case ast.Assign(targets=[ast.Name()], value=value) | ast.AnnAssign(target=ast.Name(), value=value) if (
            value is not None
        ):
            return isinstance(value, ast.Constant) or ast.unparse(value) in {"[]", "{}"}
        case _:
            return False


def _asserted(check: ast.Call, parent: ast.AST | None) -> bool:
    return isinstance(parent, ast.Assert) and parent.test is check


def _removal_callback(member: ast.Attribute, call: ast.Call) -> bool:
    return (
        member.attr in _CONTAINER_REMOVALS
        and member in call.args
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "add_done_callback"
    )


def _parameter_slot(function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, index: int) -> _Successors:
    positional = [*function.args.posonlyargs, *function.args.args]
    return [_Slot(_Kind.TASK, function, positional[index].arg)] if len(positional) > index else None


def _class_method(owner: ast.ClassDef, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    methods = [
        statement
        for statement in owner.body
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name == name
    ]
    return methods[0] if len(methods) == 1 and not methods[0].decorator_list else None


def _private(name: str) -> bool:
    return name.startswith("_") and not name.endswith("__")
