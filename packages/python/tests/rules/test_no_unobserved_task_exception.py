import ast
from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.cancel_owned_task_without_join import CancelOwnedTaskWithoutJoin
from sarj_python_lint.rules.no_unobserved_task_exception import NoUnobservedTaskException


_OWNED = """import asyncio


class Recorder:
    def start(self) -> None:
        self._upload = asyncio.create_task(self._send())

    def stop(self) -> None:
        self._upload.cancel()

    async def _send(self) -> None:
        await asyncio.sleep(1)
"""
_LOCAL = """import asyncio


async def run() -> None:
    task = asyncio.create_task(work())
    try:
        await serve()
    finally:
        task.cancel()
"""
_SPARE = """import asyncio


class Transport:
    def __init__(self) -> None:
        self._opening: asyncio.Task[None] | None = None

    def handle(self) -> None:
        if self._opening is None or self._opening.done():
            self._opening = asyncio.create_task(self._open())

    async def aclose(self) -> None:
        if self._opening is not None:
            self._opening.cancel()
            await asyncio.wait([self._opening])

    async def _open(self) -> None:
        await asyncio.sleep(1)
"""
_BACKGROUND = """import asyncio


class Service:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[None]] = set()

    def schedule(self) -> None:
        task = asyncio.create_task(work())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
"""
_CALLBACK = """import asyncio


def start(room) -> None:
    pending: set[asyncio.Task[None]] = set()

    def on_track(track) -> None:
        task = asyncio.create_task(publish(track))
        pending.add(task)
        task.add_done_callback(pending.discard)

    room.on("track_subscribed", on_track)
"""
_LIFESPAN = """import asyncio
from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan():
    task = asyncio.create_task(work())
    try:
        yield
    finally:
        task.cancel()
"""
_EXECUTOR = """import asyncio


def produce() -> None:
    work()


async def stream() -> None:
    future = asyncio.get_running_loop().run_in_executor(None, produce)
    try:
        await drain()
    finally:
        future.cancel()
"""
_THREADSAFE = """import asyncio


async def publish() -> None:
    await send()


def notify(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.run_coroutine_threadsafe(publish(), loop)
"""
_GUARDED = "    try:\n        {}\n    except Exception:\n        log()\n"

CASES = (
    EvaluationCase("executor-future-only-cancelled", Language.PYTHON, _EXECUTOR, ExpectedOutcome.MATCH),
    EvaluationCase(
        "executor-future-logged-by-callback",
        Language.PYTHON,
        _EXECUTOR.replace("    try:", "    future.add_done_callback(lambda done: log(done.exception()))\n    try:"),
    ),
    EvaluationCase("executor-future-awaited", Language.PYTHON, _EXECUTOR.replace("future.cancel()", "await future")),
    EvaluationCase(
        "self-observing-executor-function",
        Language.PYTHON,
        _EXECUTOR.replace("    work()\n", _GUARDED.format("work()") + "    finally:\n        close()\n"),
    ),
    EvaluationCase(
        "self-observing-after-literal-setup",
        Language.PYTHON,
        _EXECUTOR.replace("    work()\n", "    chunks: list[str] = []\n    count = 0\n" + _GUARDED.format("work()")),
    ),
    EvaluationCase(
        "fallible-setup-before-handler",
        Language.PYTHON,
        _EXECUTOR.replace("    work()\n", "    chunks = load()\n" + _GUARDED.format("work()")),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "executor-function-raising-in-finally",
        Language.PYTHON,
        _EXECUTOR.replace("    work()\n", _GUARDED.format("work()") + "    finally:\n        raise RuntimeError\n"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("discarded-run-coroutine-threadsafe", Language.PYTHON, _THREADSAFE, ExpectedOutcome.MATCH),
    EvaluationCase(
        "imported-run-coroutine-threadsafe",
        Language.PYTHON,
        _THREADSAFE.replace("import asyncio", "import asyncio\nfrom asyncio import run_coroutine_threadsafe").replace(
            "    asyncio.run_coroutine", "    run_coroutine"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "stored-run-coroutine-threadsafe-only-cancelled",
        Language.PYTHON,
        _THREADSAFE.replace("    asyncio.run_coroutine", "    future = asyncio.run_coroutine")
        + "    future.cancel()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "run-coroutine-threadsafe-result",
        Language.PYTHON,
        _THREADSAFE.replace("publish(), loop)", "publish(), loop).result()"),
    ),
    EvaluationCase(
        "self-observing-run-coroutine-threadsafe",
        Language.PYTHON,
        _THREADSAFE.replace("    await send()\n", _GUARDED.format("await send()")),
    ),
    EvaluationCase(
        "self-observing-run-coroutine-threadsafe-with-finally",
        Language.PYTHON,
        _THREADSAFE.replace("    await send()\n", _GUARDED.format("await send()") + "    finally:\n        close()\n"),
    ),
    EvaluationCase(
        "self-observing-executor-partial",
        Language.PYTHON,
        "from functools import partial\n"
        + _EXECUTOR.replace("    work()\n", _GUARDED.format("work()")).replace(
            "(None, produce)", "(None, partial(produce))"
        ),
    ),
    EvaluationCase(
        "self-observing-executor-keyword",
        Language.PYTHON,
        _EXECUTOR.replace("    work()\n", _GUARDED.format("work()")).replace("(None, produce)", "(None, func=produce)"),
    ),
    EvaluationCase(
        "fallible-executor-partial",
        Language.PYTHON,
        "from functools import partial\n" + _EXECUTOR.replace("(None, produce)", "(None, partial(produce))"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unrelated-run-coroutine-threadsafe",
        Language.PYTHON,
        "def notify(bridge, loop) -> None:\n    bridge.run_coroutine_threadsafe(publish(), loop)\n",
    ),
    EvaluationCase("owned-attribute-only-cancelled", Language.PYTHON, _OWNED, ExpectedOutcome.MATCH),
    EvaluationCase("local-only-cancelled", Language.PYTHON, _LOCAL, ExpectedOutcome.MATCH),
    EvaluationCase(
        "waited-without-reading",
        Language.PYTHON,
        _LOCAL + "        await asyncio.wait([task])\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("spare-waited-on-close", Language.PYTHON, _SPARE, ExpectedOutcome.MATCH),
    EvaluationCase(
        "imported-wait-on-tuple",
        Language.PYTHON,
        _LOCAL.replace("import asyncio", "import asyncio\nfrom asyncio import wait as settle")
        + "        await settle((task,))\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("set-with-discard-callback", Language.PYTHON, _BACKGROUND, ExpectedOutcome.MATCH),
    EvaluationCase("event-callback-closure-set", Language.PYTHON, _CALLBACK, ExpectedOutcome.MATCH),
    EvaluationCase(
        "factory-alias",
        Language.PYTHON,
        _LOCAL.replace("import asyncio", "from asyncio import create_task as spawn").replace(
            "asyncio.create_task", "spawn"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-alias",
        Language.PYTHON,
        _LOCAL.replace("import asyncio", "import asyncio as aio").replace("asyncio.", "aio."),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "submodule-import-among-unrelated-method-calls",
        Language.PYTHON,
        _LOCAL.replace("import asyncio", "import asyncio.tasks").replace(
            "        await serve()",
            "        queue.put(task.done())\n        await serve()",
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "aliased-ensure-future",
        Language.PYTHON,
        _LOCAL.replace("import asyncio", "from asyncio import ensure_future as spawn").replace(
            "asyncio.create_task", "spawn"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "ensure-future-of-call",
        Language.PYTHON,
        _LOCAL.replace("asyncio.create_task", "asyncio.ensure_future"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "running-loop-task",
        Language.PYTHON,
        _LOCAL.replace(
            "    task = asyncio.create_task(work())",
            "    loop = asyncio.get_running_loop()\n    task = loop.create_task(work())",
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "direct-running-loop-task",
        Language.PYTHON,
        _LOCAL.replace("asyncio.create_task(", "asyncio.get_running_loop().create_task("),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "walrus-into-owned-set",
        Language.PYTHON,
        _BACKGROUND.replace(
            "        task = asyncio.create_task(work())\n        self._tasks.add(task)\n",
            "        self._tasks.add(task := asyncio.create_task(work()))\n",
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "list-comprehension-only-cancelled",
        Language.PYTHON,
        _LOCAL.replace(
            "task = asyncio.create_task(work())", "tasks = [asyncio.create_task(work()) for _ in range(2)]"
        ).replace("        task.cancel()", "        for task in tasks:\n            task.cancel()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "owned-dict-entry-only-cancelled",
        Language.PYTHON,
        _BACKGROUND.replace("set[asyncio.Task[None]] = set()", "dict[str, asyncio.Task[None]] = {}").replace(
            "        task = asyncio.create_task(work())\n        self._tasks.add(task)\n"
            "        task.add_done_callback(self._tasks.discard)\n",
            "        self._tasks['key'] = asyncio.create_task(work())\n",
        )
        + "\n    def stop(self) -> None:\n        for task in self._tasks.values():\n            task.cancel()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "callback-ignores-task",
        Language.PYTHON,
        _BACKGROUND.replace("task.add_done_callback(self._tasks.discard)", "task.add_done_callback(self._finished)")
        + "\n    def _finished(self, task: asyncio.Task[None]) -> None:\n        self._tasks.discard(task)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "private-module-set",
        Language.PYTHON,
        "import asyncio\n\n_TASKS: set[asyncio.Task[None]] = set()\n\n\ndef schedule() -> None:\n"
        "    task = asyncio.create_task(work())\n    _TASKS.add(task)\n    task.add_done_callback(_TASKS.discard)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "coroutine-reraises",
        Language.PYTHON,
        _BACKGROUND.replace("create_task(work())", "create_task(self._work())")
        + "\n    async def _work(self) -> None:\n        try:\n            await send()\n"
        "        except Exception:\n            log()\n            raise\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "coroutine-catches-narrow-error",
        Language.PYTHON,
        _BACKGROUND.replace("create_task(work())", "create_task(self._work())")
        + "\n    async def _work(self) -> None:\n        try:\n            await send()\n"
        "        except OSError:\n            log()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("awaited-later", Language.PYTHON, _LOCAL + "        await task\n"),
    EvaluationCase(
        "gathered-after-cancel",
        Language.PYTHON,
        _LOCAL + "        await asyncio.gather(task, return_exceptions=True)\n",
    ),
    EvaluationCase(
        "wait-result-read",
        Language.PYTHON,
        _LOCAL + "        done, _ = await asyncio.wait([task])\n        use(done)\n",
    ),
    EvaluationCase(
        "waited-then-exception-read",
        Language.PYTHON,
        _LOCAL + "        await asyncio.wait({task})\n        if not task.cancelled():\n            task.exception()\n",
    ),
    EvaluationCase("wait-with-timeout", Language.PYTHON, _LOCAL + "        await asyncio.wait([task], timeout=1)\n"),
    EvaluationCase(
        "wait-first-exception",
        Language.PYTHON,
        _LOCAL + "        await asyncio.wait([task], return_when=asyncio.FIRST_EXCEPTION)\n",
    ),
    EvaluationCase("unproven-wait", Language.PYTHON, _LOCAL + "        await wait([task])\n"),
    EvaluationCase(
        "asserted-cancelled",
        Language.PYTHON,
        _LOCAL + "        await asyncio.wait([task])\n        assert task.cancelled()\n",
    ),
    EvaluationCase("result-read", Language.PYTHON, _LOCAL + "        if task.done():\n            task.result()\n"),
    EvaluationCase(
        "joined-in-aclose",
        Language.PYTHON,
        _OWNED + "\n    async def aclose(self) -> None:\n        self._upload.cancel()\n"
        "        await asyncio.gather(self._upload, return_exceptions=True)\n",
    ),
    EvaluationCase(
        "owned-set-gathered",
        Language.PYTHON,
        _BACKGROUND + "\n    async def aclose(self) -> None:\n"
        "        await asyncio.gather(*self._tasks, return_exceptions=True)\n",
    ),
    EvaluationCase(
        "owned-dict-awaited",
        Language.PYTHON,
        _BACKGROUND.replace("set[asyncio.Task[None]] = set()", "dict[str, asyncio.Task[None]] = {}").replace(
            "        task = asyncio.create_task(work())\n        self._tasks.add(task)\n"
            "        task.add_done_callback(self._tasks.discard)\n",
            "        self._tasks['key'] = asyncio.create_task(work())\n",
        )
        + "\n    async def get(self) -> None:\n        await self._tasks['key']\n",
    ),
    EvaluationCase(
        "callback-logs-exception",
        Language.PYTHON,
        _BACKGROUND.replace("task.add_done_callback(self._tasks.discard)", "task.add_done_callback(self._finished)")
        + "\n    def _finished(self, task: asyncio.Task[None]) -> None:\n        self._tasks.discard(task)\n"
        "        if not task.cancelled() and (error := task.exception()) is not None:\n            log(error)\n",
    ),
    EvaluationCase(
        "lambda-callback-reads-exception",
        Language.PYTHON,
        _BACKGROUND.replace(
            "task.add_done_callback(self._tasks.discard)",
            "task.add_done_callback(lambda done: None if done.cancelled() else done.exception())",
        ),
    ),
    EvaluationCase(
        "imported-callback",
        Language.PYTHON,
        _BACKGROUND.replace("task.add_done_callback(self._tasks.discard)", "task.add_done_callback(log_failure)"),
    ),
    EvaluationCase("returned-to-caller", Language.PYTHON, _LOCAL + "    return task\n"),
    EvaluationCase(
        "returned-directly",
        Language.PYTHON,
        "import asyncio\n\n\ndef start():\n    return asyncio.create_task(work())\n",
    ),
    EvaluationCase(
        "handed-to-joining-owner", Language.PYTHON, _LOCAL.replace("        task.cancel()", "        await drain(task)")
    ),
    EvaluationCase(
        "registered-with-supervisor",
        Language.PYTHON,
        "import asyncio\n\n\ndef start(supervisor) -> None:\n    task = asyncio.create_task(work())\n"
        "    supervisor.add(task)\n",
    ),
    EvaluationCase(
        "comprehension-gathered",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    tasks = [asyncio.create_task(work(n)) for n in range(3)]\n"
        "    await asyncio.gather(*tasks)\n",
    ),
    EvaluationCase(
        "task-group",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    async with asyncio.TaskGroup() as group:\n"
        "        task = group.create_task(work())\n        task.cancel()\n",
    ),
    EvaluationCase(
        "shadowed-asyncio",
        Language.PYTHON,
        _LOCAL.replace("async def run() -> None:", "async def run(asyncio) -> None:"),
    ),
    EvaluationCase(
        "rebound-asyncio-module",
        Language.PYTHON,
        _LOCAL.replace("import asyncio", "import asyncio\nimport supervisor as asyncio"),
    ),
    EvaluationCase("unknown-loop", Language.PYTHON, _LOCAL.replace("asyncio.create_task(", "loop.create_task(")),
    EvaluationCase(
        "ensure-existing-future",
        Language.PYTHON,
        _LOCAL.replace("asyncio.create_task(work())", "asyncio.ensure_future(future)"),
    ),
    EvaluationCase(
        "discarded-create-task",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    asyncio.create_task(work())\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "discarded-ensure-future",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    asyncio.ensure_future(work())\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "discarded-loop-create-task",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    loop = asyncio.get_running_loop()\n    loop.create_task(work())\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "discarded-direct-loop-run-in-executor",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    asyncio.get_running_loop().run_in_executor(None, sync_work)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "discarded-loop-run-in-executor",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    loop = asyncio.get_running_loop()\n    loop.run_in_executor(None, sync_work)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "discarded-self-observing-task-still-gc-vulnerable",
        Language.PYTHON,
        "import asyncio\n\n\nasync def guarded() -> None:\n    try:\n        await send()\n    except Exception:\n        log()\n\n\nasync def run() -> None:\n    asyncio.create_task(guarded())\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "discarded-task-group-create-task-is-owned",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    async with asyncio.TaskGroup() as group:\n        group.create_task(work())\n",
    ),
    EvaluationCase(
        "awaited-run-in-executor",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    await asyncio.get_running_loop().run_in_executor(None, sync_work)\n",
    ),
    EvaluationCase(
        "unknown-loop-run-in-executor",
        Language.PYTHON,
        "async def run(loop) -> None:\n    loop.run_in_executor(None, sync_work)\n",
    ),
    EvaluationCase(
        "unread-local-owned-by-ruff",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n    task = asyncio.create_task(work())\n",
    ),
    EvaluationCase("public-attribute", Language.PYTHON, _OWNED.replace("_upload", "upload")),
    EvaluationCase(
        "attribute-read-by-another-object",
        Language.PYTHON,
        _OWNED + "\n\nasync def shutdown(recorder: Recorder) -> None:\n    await recorder._upload\n",
    ),
    EvaluationCase(
        "reflective-attribute-access",
        Language.PYTHON,
        _OWNED + "\n    async def aclose(self) -> None:\n        await getattr(self, name)\n",
    ),
    EvaluationCase(
        "parameter-container",
        Language.PYTHON,
        "import asyncio\n\n\ndef schedule(tasks: set[asyncio.Task[None]]) -> None:\n"
        "    task = asyncio.create_task(work())\n    tasks.add(task)\n    task.add_done_callback(tasks.discard)\n",
    ),
    EvaluationCase(
        "public-module-set",
        Language.PYTHON,
        "import asyncio\n\nTASKS: set[asyncio.Task[None]] = set()\n\n\ndef schedule() -> None:\n"
        "    task = asyncio.create_task(work())\n    TASKS.add(task)\n    task.add_done_callback(TASKS.discard)\n",
    ),
    EvaluationCase(
        "nonlocal-rebinding",
        Language.PYTHON,
        "import asyncio\n\n\ndef start():\n    task = None\n\n    def begin() -> None:\n        nonlocal task\n"
        "        task = asyncio.create_task(work())\n        task.cancel()\n\n    return begin\n",
    ),
    EvaluationCase(
        "nested-function-awaits-closure",
        Language.PYTHON,
        _CALLBACK
        + "\n    async def close() -> None:\n        await asyncio.gather(*pending, return_exceptions=True)\n\n"
        "    return close\n",
    ),
    EvaluationCase(
        "self-observing-coroutine",
        Language.PYTHON,
        _BACKGROUND.replace("create_task(work())", "create_task(self._work())")
        + "\n    async def _work(self) -> None:\n        try:\n            await send()\n"
        "        except Exception:\n            log()\n",
    ),
    EvaluationCase(
        "self-observing-nested-coroutine",
        Language.PYTHON,
        _BACKGROUND.replace(
            "        task = asyncio.create_task(work())\n",
            "        async def guarded() -> None:\n            try:\n                await send()\n"
            "            except Exception:\n                log()\n\n        task = asyncio.create_task(guarded())\n",
        ),
    ),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _OWNED.replace(
            "asyncio.create_task(self._send())",
            "asyncio.create_task(self._send())  # sarj-noqa: SARJ574 -- supervisor joins every recorder upload",
        ),
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _OWNED),
    EvaluationCase("malformed", Language.PYTHON, "async def run(:\n    asyncio.create_task(work())\n"),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoUnobservedTaskException().check(Path("app/tasks.py"), case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR and not finding.fixes for finding in findings)


def test_reports_the_creating_call() -> None:
    [finding] = NoUnobservedTaskException().check(Path("app/recorder.py"), _OWNED)
    assert (finding.line, finding.col) == (6, 24)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_OWNED, '"Task exception was never retrieved"'),
        (_EXECUTOR, '"Future exception was never retrieved"'),
        (_THREADSAFE, "run_coroutine_threadsafe"),
    ],
    ids=["task", "executor", "threadsafe"],
)
def test_message_names_how_the_failure_is_lost(source: str, expected: str) -> None:
    [finding] = NoUnobservedTaskException().check(Path("app/tasks.py"), source)
    assert expected in finding.message


def test_cancelled_lifespan_task_is_left_to_its_specific_rule(tmp_path: Path) -> None:
    path = tmp_path / "lifecycle.py"
    path.write_text(_LIFESPAN)
    findings = analyze([CancelOwnedTaskWithoutJoin.id, NoUnobservedTaskException.id], [path], root=tmp_path)
    assert [finding.code for finding in findings] == [CancelOwnedTaskWithoutJoin.code]


_DROPPED = """from concurrent.futures import ThreadPoolExecutor


def export(names: list[str]) -> None:
    with ThreadPoolExecutor() as pool:
        for name in names:
            pool.submit(copy, name)
"""
_DROPPED_PARAMETER = """from concurrent.futures import ThreadPoolExecutor


def export(pool: ThreadPoolExecutor, name: str) -> None:
    pool.submit(copy, name)
"""
_DROPPED_ATTRIBUTE = """from concurrent.futures import ThreadPoolExecutor


class Exporter:
    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor()

    def export(self, name: str) -> None:
        self._pool.submit(copy, name)
"""
_DROPPED_SUBMIT = "pool.submit(copy, name)"
_ABSORBING = """

def copy(name: str) -> None:
    try:
        send(name)
    except Exception:
        log(name)


def guarded(name: str) -> None:
    try:
        copy(name)
    finally:
        release()
"""
DROPPED_FUTURES = (
    ("with-bound-pool", _DROPPED),
    ("annotated-parameter", _DROPPED_PARAMETER),
    ("self-attribute", _DROPPED_ATTRIBUTE),
    ("process-pool", _DROPPED.replace("ThreadPoolExecutor", "ProcessPoolExecutor")),
    ("abstract-executor-parameter", _DROPPED_PARAMETER.replace("ThreadPoolExecutor", "Executor")),
    (
        "aliased-import",
        _DROPPED.replace("import ThreadPoolExecutor", "import ThreadPoolExecutor as Pool").replace(
            "with ThreadPoolExecutor", "with Pool"
        ),
    ),
    (
        "module-import",
        _DROPPED.replace("from concurrent.futures import ThreadPoolExecutor", "import concurrent.futures").replace(
            "with ThreadPoolExecutor", "with concurrent.futures.ThreadPoolExecutor"
        ),
    ),
    (
        "assigned-pool",
        _DROPPED_PARAMETER.replace("pool: ThreadPoolExecutor, ", "").replace(
            "    pool.submit", "    pool = ThreadPoolExecutor()\n    pool.submit"
        ),
    ),
    (
        "annotated-attribute",
        _DROPPED_ATTRIBUTE.replace("    def __init__", "    _pool: ThreadPoolExecutor\n\n    def __init__").replace(
            "self._pool = ThreadPoolExecutor()", "self._pool = make_pool()"
        ),
    ),
    ("discarded-tuple", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"({_DROPPED_SUBMIT},)")),
    ("worker-with-narrow-handler", _DROPPED_PARAMETER + _ABSORBING.replace("except Exception", "except OSError")),
    ("worker-handler-re-raises", _DROPPED_PARAMETER + _ABSORBING.replace("log(name)", "raise")),
    ("worker-without-handler", _DROPPED_PARAMETER + "\n\ndef copy(name: str) -> None:\n    send(name)\n"),
    ("discarded-list-comprehension", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"[{_DROPPED_SUBMIT} for _ in name]")),
)
OBSERVED_FUTURES = (
    ("result-assigned", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"future = {_DROPPED_SUBMIT}")),
    ("result-chained", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"{_DROPPED_SUBMIT}.result()")),
    ("appended", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"futures.append({_DROPPED_SUBMIT})")),
    ("returned", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"return {_DROPPED_SUBMIT}")),
    ("passed-as-argument", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"track({_DROPPED_SUBMIT})")),
    ("done-callback-chained", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"{_DROPPED_SUBMIT}.add_done_callback(log)")),
    ("stored-list", _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"futures = [{_DROPPED_SUBMIT}]")),
    (
        "stored-list-comprehension",
        _DROPPED_PARAMETER.replace(_DROPPED_SUBMIT, f"futures = [{_DROPPED_SUBMIT} for _ in name]"),
    ),
    ("unannotated-parameter", _DROPPED_PARAMETER.replace("pool: ThreadPoolExecutor", "pool")),
    ("other-annotation", _DROPPED_PARAMETER.replace("pool: ThreadPoolExecutor", "pool: Bridge")),
    ("optional-annotation", _DROPPED_PARAMETER.replace("pool: ThreadPoolExecutor", "pool: ThreadPoolExecutor | None")),
    (
        "first-party-class-with-submit",
        _DROPPED_ATTRIBUTE.replace("self._pool = ThreadPoolExecutor()", "self._pool = Mirror()")
        + "\n\nclass Mirror:\n    def submit(self, work: object, name: str) -> None:\n        ThreadPoolExecutor()\n",
    ),
    (
        "local-class-named-like-the-executor",
        _DROPPED.replace(
            "from concurrent.futures import ThreadPoolExecutor",
            "import concurrent.futures\n\n\nclass ThreadPoolExecutor:\n    def submit(self, work: object, name: str) -> None:\n        concurrent.futures.wait([])",
        ),
    ),
    ("same-name-from-another-module", _DROPPED.replace("concurrent.futures", "concurrent.futures_stub")),
    (
        "rebound-pool",
        _DROPPED.replace("            pool.submit", "            pool = wrap(pool)\n            pool.submit"),
    ),
    (
        "attribute-also-assigned-otherwise",
        _DROPPED_ATTRIBUTE.replace(
            "    def export",
            "    def replace(self, pool: object) -> None:\n        self._pool = pool\n\n    def export",
        ),
    ),
    ("another-objects-attribute", _DROPPED_ATTRIBUTE.replace("self._pool.submit", "self.peer._pool.submit")),
    ("other-method", _DROPPED_PARAMETER.replace("pool.submit(copy, name)", "pool.map(copy, name)")),
    (
        "loop-run-in-executor-stored",
        (
            "import asyncio\nfrom concurrent.futures import ThreadPoolExecutor\n\n\nasync def run(pool: ThreadPoolExecutor) -> None:\n"
            "    await asyncio.get_running_loop().run_in_executor(pool, work)\n    print('.submit(')\n"
        ),
    ),
    ("generated", "# @generated\n" + _DROPPED),
    ("worker-absorbs-failures", _DROPPED_PARAMETER + _ABSORBING),
    (
        "partial-worker-absorbs-failures",
        "from functools import partial\n"
        + _DROPPED_PARAMETER.replace("(copy, name)", "(partial(copy, name))")
        + _ABSORBING,
    ),
    (
        "context-run-worker-absorbs-failures",
        "import contextvars\n"
        + _DROPPED_PARAMETER.replace("(copy, name)", "(contextvars.copy_context().run, copy, name)")
        + _ABSORBING,
    ),
    (
        "worker-delegates-to-absorbing-function",
        _DROPPED_PARAMETER.replace("(copy, name)", "(guarded, name)") + _ABSORBING,
    ),
    (
        "method-worker-absorbs-failures",
        _DROPPED_ATTRIBUTE.replace("submit(copy, name)", "submit(self._copy, name)")
        + "\n    def _copy(self, name: str) -> None:\n        try:\n            send(name)\n"
        "        except Exception:\n            log(name)\n",
    ),
)


@pytest.mark.parametrize("source", [source for _, source in DROPPED_FUTURES], ids=[name for name, _ in DROPPED_FUTURES])
def test_dropped_executor_future_is_a_warning(source: str) -> None:
    [finding] = NoUnobservedTaskException().check(Path("app/export.py"), source)
    assert finding.severity is Severity.WARNING
    assert finding.message.startswith("this Future is dropped")
    assert source.splitlines()[finding.line - 1][finding.col - 1 :].startswith("pool.submit(") or "self._pool" in source


@pytest.mark.parametrize(
    "source", [source for _, source in OBSERVED_FUTURES], ids=[name for name, _ in OBSERVED_FUTURES]
)
def test_observed_or_unproven_executor_future_is_not_reported(source: str) -> None:
    ast.parse(source)
    assert NoUnobservedTaskException().check(Path("app/export.py"), source) == []


def test_dropped_executor_future_in_a_test_file_is_not_reported() -> None:
    assert NoUnobservedTaskException().check(Path("tests/test_export.py"), _DROPPED) == []


def test_dropped_future_does_not_change_the_asyncio_findings() -> None:
    source = _DROPPED_PARAMETER.replace("from concurrent", "import asyncio\nfrom concurrent") + (
        "\n\nasync def run() -> None:\n    asyncio.create_task(work())\n"
    )
    findings = NoUnobservedTaskException().check(Path("app/export.py"), source)
    assert [(finding.line, finding.severity) for finding in findings] == [(6, Severity.WARNING), (10, Severity.ERROR)]
    assert "unstored asyncio task" in findings[1].message


def test_documented_examples() -> None:
    verify_native_rule(NoUnobservedTaskException, analyze)
