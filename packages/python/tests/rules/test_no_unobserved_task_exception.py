from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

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
_SHIELD = """import asyncio


class Calls:
    async def finish(self) -> None:
        await asyncio.shield(self._save())

    async def _save(self) -> None:
        await asyncio.sleep(1)

    def _saving(self) -> asyncio.Task[None]:
        return self.start()


async def save() -> None:
    await asyncio.sleep(1)


@tracked
async def traced() -> None:
    await asyncio.sleep(1)
"""
_JOIN = "await asyncio.gather(feeding, return_exceptions=True)"
_JOINED = f"""import asyncio
import contextlib


async def heard(frames, stream) -> bool:
    async def feed() -> None:
        async for frame in frames:
            stream.push(frame)

    feeding = asyncio.create_task(feed())
    try:
        return await stream.any()
    finally:
        feeding.cancel()
        {_JOIN}
"""
_FEED = "        async for frame in frames:\n            stream.push(frame)\n"
_QUEUE = "(frames: asyncio.Queue[int], stream)"
_MANAGERS = """

@contextlib.contextmanager
def telemetry_guard():
    try:
        yield
    except Exception:
        roll_back()
        raise


@contextlib.contextmanager
def guarded_stream():
    try:
        connect()
    except Exception:
        log()
    try:
        yield
    finally:
        close()


@contextlib.contextmanager
def ignored_disconnects():
    with contextlib.suppress(OSError):
        yield


@contextlib.contextmanager
def reported():
    try:
        yield
    except Exception:
        log()


@contextlib.contextmanager
def quiet():
    with contextlib.suppress(Exception):
        yield


class Guard:
    def ready(self) -> bool:
        return True

    def __exit__(self, *error) -> bool:
        return False


class Quiet:
    def __exit__(self, *error) -> bool:
        return True
"""
_CONSUMED = """import asyncio


class Transcript:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self._readers: set[asyncio.Task[None]] = set()

    def on_stream(self, reader) -> None:
        reading = asyncio.create_task(self._consume(reader))
        self._readers.add(reading)
        reading.add_done_callback(self._readers.discard)

    async def _consume(self, reader) -> None:
        try:
            self.texts.append(await reader.read_all())
        finally:
            self.completed.set()

    async def aclose(self) -> None:
        await asyncio.gather(*self._readers, return_exceptions=True)
"""
_JOINED_SET = "await asyncio.gather(*self._readers, return_exceptions=True)"
_PROMPT = """import asyncio


class Prompt:
    def add_once_read(self, read):
        adding = asyncio.create_task(self._add(read))
        adding.add_done_callback(lambda _: self._detach())

        async def stop() -> None:
            adding.cancel()
            await asyncio.gather(adding, return_exceptions=True)

        return stop

    async def _add(self, read) -> None:
        await self._update(await read)
        logger.info("section added to the prompt")
"""
_SYNC = """import asyncio


class Rules:
    async def keep_synced(self, stopping: asyncio.Event) -> None:
        syncing = asyncio.create_task(self._sync_forever())
        try:
            await stopping.wait()
        finally:
            syncing.cancel()
            await asyncio.gather(syncing, return_exceptions=True)

    async def _sync_forever(self) -> None:
        while True:
            await self._pause()
            await self._load()

    async def _load(self) -> None:
        try:
            self.current = await self._read()
        except Exception:
            logger.exception("rules not read; keeping the ones in use")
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

SHIELD_CASES = (
    EvaluationCase("own-method", Language.PYTHON, _SHIELD, ExpectedOutcome.MATCH),
    *(
        EvaluationCase(case_id, Language.PYTHON, _SHIELD.replace("self._save()", work, 1), ExpectedOutcome.MATCH)
        for case_id, work in {
            "module-function": "save()",
            "inline-create-task": "asyncio.create_task(other.save())",
            "inline-loop-create-task": "asyncio.get_running_loop().create_task(other.save())",
            "inline-ensure-future": "asyncio.ensure_future(save())",
        }.items()
    ),
    EvaluationCase(
        "imported-shield",
        Language.PYTHON,
        "from asyncio import shield\n" + _SHIELD.replace("asyncio.shield", "shield"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "coroutine-handling-its-own-failures",
        Language.PYTHON,
        _SHIELD.replace(
            "_save(self) -> None:\n        await asyncio.sleep(1)\n",
            "_save(self) -> None:\n        try:\n            await send()\n"
            "        except Exception:\n            log()\n",
        ),
        ExpectedOutcome.MATCH,
    ),
    *(
        EvaluationCase(case_id, Language.PYTHON, _SHIELD.replace("await asyncio.shield(self._save())", statement))
        for case_id, statement in {
            "stored-shield": "self.saving = asyncio.shield(self._save())",
            "returned-shield": "return asyncio.shield(self._save())",
            "shield-passed-on": "await asyncio.wait_for(asyncio.shield(self._save()), 1)",
        }.items()
    ),
    EvaluationCase(
        "temporal-activity",
        Language.PYTHON,
        "from temporalio import activity\n" + _SHIELD,
        ExpectedOutcome.MATCH,
    ),
    *(
        EvaluationCase(case_id, Language.PYTHON, _SHIELD.replace("self._save()", work, 1))
        for case_id, work in {
            "stored-task": "saving",
            "stored-attribute": "self.saving",
            "plain-method-returning-its-task": "self._saving()",
            "ensure-future-of-plain-method": "asyncio.ensure_future(self._saving())",
            "ensure-future-of-a-name": "asyncio.ensure_future(saving)",
            "decorated-function": "traced()",
            "unknown-function": "other_save()",
            "other-object-method": "client.save()",
            "gather": "asyncio.gather(save())",
            "wrap-future": "asyncio.wrap_future(future)",
            "to-thread": "asyncio.to_thread(work)",
            "executor": "asyncio.get_running_loop().run_in_executor(None, work)",
            "custom-task-factory": "hass.async_create_task(save())",
            "task-group": "group.create_task(save())",
        }.items()
    ),
    EvaluationCase("unproven-shield", Language.PYTHON, _SHIELD.replace("asyncio.shield", "anyio.shield")),
    EvaluationCase(
        "suppressed-shield",
        Language.PYTHON,
        _SHIELD.replace("self._save())", "self._save())  # sarj-noqa: SARJ574 -- the loop outlives every save"),
    ),
    *(
        EvaluationCase(f"temporal-workflow-{position}", Language.PYTHON, f"{statement}\n{_SHIELD}")
        for position, statement in enumerate(
            (
                "import temporalio",
                "import temporalio.workflow",
                "from temporalio import workflow",
                "from temporalio.workflow import defn",
            )
        )
    ),
)

JOINED_CASES = (
    EvaluationCase("nested-feeder", Language.PYTHON, _JOINED, ExpectedOutcome.MATCH),
    EvaluationCase("set-only-joined-at-close", Language.PYTHON, _CONSUMED, ExpectedOutcome.MATCH),
    EvaluationCase("callback-only-detaches", Language.PYTHON, _PROMPT, ExpectedOutcome.MATCH),
    EvaluationCase("loop-guarded-by-the-step-it-calls", Language.PYTHON, _SYNC),
    EvaluationCase(
        "guarded-step-beside-an-unguarded-one",
        Language.PYTHON,
        _SYNC.replace("self._pause()", "self._refresh()"),
        ExpectedOutcome.MATCH,
    ),
    *(
        EvaluationCase(f"thrown-away-{case_id}", Language.PYTHON, _JOINED.replace(_JOIN, join), ExpectedOutcome.MATCH)
        for case_id, join in {
            "assigned-to-underscore": f"_ = {_JOIN}",
            "gather-beside-another-task": "await asyncio.gather(other, feeding, return_exceptions=True)",
            "gather-in-wait-for": "await asyncio.wait_for(asyncio.gather(feeding, return_exceptions=True), 5)",
            "gather-in-shield": "await asyncio.shield(asyncio.gather(feeding, return_exceptions=True))",
            "gather-of-a-list": "await asyncio.gather(*[each for each in (feeding,)], return_exceptions=True)",
            "wait-with-timeout": "await asyncio.wait({feeding}, timeout=5)",
            "wait-for-the-first": "await asyncio.wait([feeding, other], return_when=asyncio.FIRST_COMPLETED)",
            "wait-assigned-to-underscore": "_ = await asyncio.wait([feeding])",
            "wait-whose-done-tasks-are-ignored": "_, late = await asyncio.wait([feeding], timeout=5)\n"
            "        for each in late:\n            each.cancel()",
            "state-asserted": f"{_JOIN}\n        assert feeding.done()",
            "cancellation-only-logged": f"{_JOIN}\n        log(feeding.cancelled() or 1)",
        }.items()
    ),
    *(
        EvaluationCase(f"read-{case_id}", Language.PYTHON, _JOINED.replace(_JOIN, join))
        for case_id, join in {
            "gather-assigned": f"results = {_JOIN}",
            "gather-unpacked": f"[outcome] = {_JOIN}",
            "gather-returned": f"return {_JOIN}",
            "gather-iterated": f"for outcome in {_JOIN}:\n            report(outcome)",
            "gather-passed-on": "await settle(asyncio.gather(feeding, return_exceptions=True))",
            "gather-handed-to-a-plain-call": "settle(asyncio.gather(feeding, return_exceptions=True))",
            "gather-that-raises": "await asyncio.gather(feeding)",
            "gather-with-exceptions-off": "await asyncio.gather(feeding, return_exceptions=False)",
            "done-tasks": "done, _ = await asyncio.wait([feeding], timeout=5)",
            "late-tasks-awaited": "_, late = await asyncio.wait([feeding], timeout=5)\n"
            "        for each in late:\n            await each",
            "awaited-after-the-join": f"{_JOIN}\n        await feeding",
            "result-after-the-join": f"{_JOIN}\n        if not feeding.cancelled():\n            feeding.result()",
            "logging-callback": f"{_JOIN}\n        feeding.add_done_callback(log_failure)",
            "cancellation-asserted": f"{_JOIN}\n        assert (feeding.cancelled(), stream.ended) == (True, True)",
            "each-cancellation-asserted": f"{_JOIN}\n        assert all(each.cancelled() for each in (feeding,))",
            "handed-to-a-step-of-the-gather": "await asyncio.gather(watch(feeding), return_exceptions=True)",
            "unproven-gather": "await aio.gather(feeding, return_exceptions=True)",
        }.items()
    ),
    *(
        EvaluationCase(
            f"fails-{case_id}", Language.PYTHON, _JOINED.replace(_FEED, body) + _MANAGERS, ExpectedOutcome.MATCH
        )
        for case_id, body in {
            "narrow-handler": "        try:\n            await send()\n        except OSError:\n            log()\n",
            "cancellation-handler": "        try:\n            await send()\n"
            "        except asyncio.CancelledError:\n            log()\n",
            "signal-in-finally": "        try:\n            await send()\n        finally:\n            ended.set()\n",
            "handler-that-only-re-raises": "        try:\n            await send()\n"
            "        except Exception:\n            await roll_back()\n            raise\n",
            "handler-that-only-wraps": "        try:\n            await send()\n"
            "        except Exception as error:\n            raise RuntimeError(error)\n",
            "step-after-a-guarded-one": "        try:\n            await send()\n"
            "        except Exception:\n            log()\n        await stream.end()\n",
            "step-in-else": "        try:\n            await send()\n"
            "        except Exception:\n            log()\n        else:\n            await stream.end()\n",
            "cancellation-suppressed": "        with contextlib.suppress(asyncio.CancelledError):\n            await send()\n",
            "step-with-a-deadline": "        ready = 1\n        await asyncio.wait_for(send(), 5)\n",
            "gathered-steps": "        ready = 1\n        await asyncio.gather(asyncio.sleep(1), send())\n",
            **{
                f"step-in-{case_id}": f"        ready = 1\n        {manager}:\n            await send(ready)\n"
                for case_id, manager in {
                    "a-span": "with tracer.start_as_current_span('feed')",
                    "a-lock": "async with lock_guard()",
                    "a-guard-that-is-a-lock": "with self._readers_guard",
                    "a-timeout": "async with asyncio.timeout(5)",
                    "a-container": "with st.container()",
                    "a-manager-that-re-raises": "with telemetry_guard()",
                    "a-manager-that-only-closes": "with guarded_stream()",
                    "a-class-that-re-raises": "with Guard()",
                    "a-narrow-manager": "with ignored_disconnects()",
                }.items()
            },
            "awaited-argument": "        await asyncio.sleep(await delay())\n",
            "read-with-an-argument": "        ready = 1\n        await store.get(ready)\n",
            "async-comprehension": "        stream.push([frame async for frame in frames])\n",
            "callee-in-the-file": "        await feed_all(frames)\n\n"
            "    async def feed_all(frames) -> None:\n        async for frame in frames:\n            stream.push(frame)\n",
        }.items()
    ),
    *(
        EvaluationCase(f"cannot-fail-{case_id}", Language.PYTHON, _JOINED.replace(_FEED, body) + _MANAGERS)
        for case_id, body in {
            "whole-body-guarded": "        try:\n            await send()\n        except Exception:\n            log()\n",
            "guard-with-finally": "        try:\n            await send()\n        except (OSError, Exception):\n"
            "            log()\n        finally:\n            ended.set()\n",
            "bare-handler-in-a-loop": "        while True:\n            try:\n                await send()\n"
            "            except:\n                log()\n",
            "gathered-waits": "        ready = 1\n        await asyncio.gather(asyncio.sleep(1), started.wait())\n",
            "guard-in-a-loop": "        while True:\n            try:\n                await send()\n"
            "            except Exception:\n                log()\n            await asyncio.sleep(1)\n",
            "failure-suppressed": "        with contextlib.suppress(Exception):\n            await send()\n",
            "failure-logged-before-re-raising": "        try:\n            await send()\n"
            "        except Exception:\n            logger.exception('not sent')\n            raise\n",
            "failure-captured-before-re-raising": "        try:\n            await send()\n"
            "        except Exception:\n            sentry_sdk.capture_exception()\n            raise\n",
            **{
                f"step-in-{case_id}": f"        ready = 1\n        {manager}:\n            await send(ready)\n"
                for case_id, manager in {
                    "an-imported-guard": "with telemetry.sampling_guard('sampler')",
                    "an-imported-guard-class": "async with TelemetryGuard()",
                    "an-imported-container-of-failures": "with contained('sampler')",
                    "a-manager-that-logs": "with reported()",
                    "a-manager-that-suppresses": "with quiet()",
                    "a-class-that-swallows": "with Quiet()",
                }.items()
            },
            "failure-recorded-before-re-raising": "        try:\n            await send()\n"
            "        except Exception as error:\n            job.finish(error)\n            raise\n",
            "event-and-queue": "        await started.wait()\n        stream.push(await frames.get())\n",
            "deadline-on-a-wait": "        ready = 1\n        await asyncio.wait_for(started.wait(), 5)\n",
            "gather-that-returns-failures": "        ready = 1\n        await asyncio.gather(send(), return_exceptions=True)\n",
            "nested-wait": "        ready = 1\n        await asyncio.wait([ready])\n",
            "step-only-in-a-nested-function": "        async def later() -> None:\n            await send()\n\n"
            "        stream.push(later)\n",
            "recursive-callee": "        await asyncio.sleep(1)\n        await feed()\n",
            "only-forwards-to-unknown-code": "        await stream.feed(frames)\n",
        }.items()
    ),
    *(
        EvaluationCase(
            f"method-manager-{case_id}",
            Language.PYTHON,
            _SYNC.replace("await self._load()", "with self._contained():\n                await self._read()")
            + "\n    @contextlib.contextmanager\n    def _contained(self):\n        try:\n            yield\n"
            f"        except {caught}:\n            log()\n",
            expected,
        )
        for case_id, caught, expected in (
            ("absorbs", "Exception", ExpectedOutcome.NO_MATCH),
            ("catches-one-error", "OSError", ExpectedOutcome.MATCH),
        )
    ),
    EvaluationCase(
        "imported-guard-in-a-loop",
        Language.PYTHON,
        _SYNC.replace("await self._load()", "with telemetry_guard():\n                await self._read()"),
    ),
    *(
        EvaluationCase(
            f"step-{case_id}",
            Language.PYTHON,
            _JOINED.replace(_FEED, f"        {step}\n").replace("(frames, stream)", parameters),
            expected,
        )
        for case_id, parameters, step, expected in (
            ("queue", _QUEUE, "await frames.put(1)\n        await asyncio.sleep(1)", ExpectedOutcome.NO_MATCH),
            (
                "store",
                "(frames: Store, stream)",
                "await frames.put(1)\n        await asyncio.sleep(1)",
                ExpectedOutcome.MATCH,
            ),
            ("queue-and-store", _QUEUE, "frames = Store()\n        await frames.put(1)", ExpectedOutcome.MATCH),
            ("queue-size", _QUEUE, "await frames.close(1)\n        await asyncio.sleep(1)", ExpectedOutcome.MATCH),
            (
                "condition",
                "(frames, stream)",
                "stream.ready()\n        await frames.wait_for(lambda: frames.idle)",
                ExpectedOutcome.NO_MATCH,
            ),
            (
                "named-event",
                "(frames, stream)",
                "stream.ready()\n        await frames.wait_for('idle')",
                ExpectedOutcome.MATCH,
            ),
            ("future", "(frames, stream)", "stream.ready()\n        await asyncio.Future()", ExpectedOutcome.NO_MATCH),
            (
                "disconnect",
                "(frames, stream)",
                "while not await frames.is_disconnected():\n            await asyncio.sleep(1)",
                ExpectedOutcome.NO_MATCH,
            ),
            (
                "forever",
                "(frames, stream)",
                "stream.ready()\n        await anyio.sleep_forever()",
                ExpectedOutcome.NO_MATCH,
            ),
        )
    ),
    EvaluationCase("unknown-coroutine", Language.PYTHON, _JOINED.replace("create_task(feed())", "create_task(send())")),
    EvaluationCase(
        "decorated-coroutine",
        Language.PYTHON,
        _JOINED.replace("    async def feed", "    @guarded\n    async def feed"),
    ),
    EvaluationCase(
        "executor-future",
        Language.PYTHON,
        _EXECUTOR.replace("(None, produce)", "(executor=None, func=produce)")
        + "        await asyncio.gather(future, return_exceptions=True)\n",
    ),
    *(
        EvaluationCase(f"set-{case_id}", Language.PYTHON, _CONSUMED.replace(_JOINED_SET, join), ExpectedOutcome.MATCH)
        for case_id, join in {
            "waited-with-timeout": "await asyncio.wait(self._readers, timeout=5)",
            "copied": "await asyncio.gather(*list(self._readers), return_exceptions=True)",
        }.items()
    ),
    EvaluationCase(
        "dict-values",
        Language.PYTHON,
        _CONSUMED.replace("set[asyncio.Task[None]] = set()", "dict[str, asyncio.Task[None]] = {}")
        .replace("self._readers.add(reading)", "self._readers['key'] = reading")
        .replace("        reading.add_done_callback(self._readers.discard)\n", "")
        .replace("*self._readers,", "*self._readers.values(),"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "created-inside-the-gather",
        Language.PYTHON,
        "import asyncio\n\n\nasync def run() -> None:\n"
        "    await asyncio.gather(asyncio.create_task(work()), return_exceptions=True)\n\n\n"
        "async def work() -> None:\n    count = 1\n    await send(count)\n",
        ExpectedOutcome.MATCH,
    ),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoUnobservedTaskException().check(Path("app/tasks.py"), case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR and not finding.fixes for finding in findings)


@pytest.mark.parametrize("case", SHIELD_CASES, ids=tuple(case.case_id for case in SHIELD_CASES))
def test_shield_cases(case: EvaluationCase) -> None:
    findings = NoUnobservedTaskException().check(Path("app/calls.py"), case.source)
    assert [finding.severity for finding in findings] == (
        [Severity.WARNING] if case.expected is ExpectedOutcome.MATCH else []
    )


@pytest.mark.parametrize("case", JOINED_CASES, ids=tuple(case.case_id for case in JOINED_CASES))
def test_joined_cases(case: EvaluationCase) -> None:
    findings = NoUnobservedTaskException().check(Path("app/transcript.py"), case.source)
    assert [finding.severity for finding in findings] == (
        [Severity.ERROR] if case.expected is ExpectedOutcome.MATCH else []
    )


@pytest.mark.parametrize(
    "steps",
    [
        "    await step_0()\n"
        + "".join(f"\n\nasync def step_{n}() -> None:\n    await step_{n + 1}()\n" for n in range(1500))
        + "\n\nasync def step_1500() -> None:\n    await send(1)\n",
        "    if kind == 0:\n        log()\n"
        + "".join(f"    elif kind == {n}:\n        log()\n" for n in range(1, 700))
        + "    else:\n        await send(1)\n",
    ],
    ids=["chained-helpers", "long-elif"],
)
def test_deeply_nested_steps_are_followed(steps: str) -> None:
    source = f"import asyncio\n\n\nasync def run() -> None:\n    await asyncio.wait([asyncio.create_task(work())], timeout=5)\n\n\nasync def work() -> None:\n{steps}"
    [finding] = NoUnobservedTaskException().check(Path("app/steps.py"), source)
    assert finding.severity is Severity.ERROR


def test_reports_the_creating_call() -> None:
    [finding] = NoUnobservedTaskException().check(Path("app/recorder.py"), _OWNED)
    assert (finding.line, finding.col) == (6, 24)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_OWNED, '"Task exception was never retrieved"'),
        (_EXECUTOR, '"Future exception was never retrieved"'),
        (_THREADSAFE, "run_coroutine_threadsafe"),
        (_SHIELD, "asyncio.wait({task})"),
        (_JOINED, "where the task is created, add a done callback"),
    ],
    ids=["task", "executor", "threadsafe", "shield", "joined"],
)
def test_message_names_how_the_failure_is_lost(source: str, expected: str) -> None:
    [finding] = NoUnobservedTaskException().check(Path("app/tasks.py"), source)
    assert expected in finding.message


def test_cancelled_lifespan_task_is_left_to_its_specific_rule(tmp_path: Path) -> None:
    path = tmp_path / "lifecycle.py"
    path.write_text(_LIFESPAN)
    findings = analyze([CancelOwnedTaskWithoutJoin.id, NoUnobservedTaskException.id], [path], root=tmp_path)
    assert [finding.code for finding in findings] == [CancelOwnedTaskWithoutJoin.code]
