from pathlib import Path
from typing import NamedTuple

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_eager_asyncio_task_fanout import NoEagerAsyncioTaskFanout
from sarj_python_lint.rules.no_unbounded_asyncio_gather_fanout import NoUnboundedAsyncioGatherFanout


class _ReportCase(NamedTuple):
    name: str
    source: str
    expected_lines: list[int]


class _IgnoreCase(NamedTuple):
    name: str
    source: str


_REPORT_CASES: tuple[_ReportCase, ...] = (
    _ReportCase(
        "sequence-genexp",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def fetch_all(urls: Sequence[str], fetch):\n"
        "    return await asyncio.gather(*(fetch(u) for u in urls))\n",
        [5],
    ),
    _ReportCase(
        "list-listcomp",
        "import asyncio\n\n"
        "async def fetch_all(urls: list[str], fetch):\n"
        "    return await asyncio.gather(*[fetch(u) for u in urls], return_exceptions=True)\n",
        [4],
    ),
    _ReportCase(
        "abstract-set-param",
        "from collections.abc import Set as AbstractSet\n"
        "import asyncio\n\n"
        "async def delete_all(paths: AbstractSet[str], delete):\n"
        "    await asyncio.gather(*(delete(p) for p in paths))\n",
        [5],
    ),
    _ReportCase(
        "enumerate-wrapper",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def enqueue_all(tasks: Sequence[str], enqueue):\n"
        "    return await asyncio.gather(*(enqueue(t, delay=i) for i, t in enumerate(tasks)))\n",
        [5],
    ),
    _ReportCase(
        "zip-two-unbounded",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def pair_all(xs: Sequence[str], ys: Sequence[int], run):\n"
        "    return await asyncio.gather(*(run(x, y) for x, y in zip(xs, ys, strict=True)))\n",
        [5],
    ),
    _ReportCase(
        "sorted-wrapper",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def sorted_all(ids: Sequence[str], run):\n"
        "    return await asyncio.gather(*(run(i) for i in sorted(ids)))\n",
        [5],
    ),
    _ReportCase(
        "builtin-map",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def map_all(ids: Sequence[str], run):\n"
        "    return await asyncio.gather(*map(run, ids))\n",
        [5],
    ),
    _ReportCase(
        "itertools-starmap-mapping-items",
        "from collections.abc import Mapping\n"
        "from itertools import starmap\n"
        "import asyncio\n\n"
        "async def warm_all(targets: Mapping[str, object], warm):\n"
        "    await asyncio.gather(*starmap(warm, targets.items()))\n",
        [6],
    ),
    _ReportCase(
        "awaited-fetch-without-limit",
        "import asyncio\n\n"
        "async def requeue_due(store, enqueue):\n"
        "    ids = await store.take_due()\n"
        "    return await asyncio.gather(*(enqueue(i) for i in ids), return_exceptions=True)\n",
        [5],
    ),
    _ReportCase(
        "derived-comprehension",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def filtered_all(rows: Sequence[str], run):\n"
        "    pending = [r for r in rows if r]\n"
        "    await asyncio.gather(*(run(r) for r in pending))\n",
        [6],
    ),
    _ReportCase(
        "aliased-gather-import",
        "from asyncio import gather as g\n"
        "from collections.abc import Iterable\n\n"
        "async def aliased_gather(items: Iterable[int], run):\n"
        "    return await g(*(run(x) for x in items))\n",
        [5],
    ),
    _ReportCase(
        "inside-except-handler",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def retry_on_error(ids: Sequence[str], link):\n"
        "    try:\n"
        "        await link_bulk()\n"
        "    except RuntimeError:\n"
        "        await asyncio.gather(*(link(i) for i in ids))\n",
        [8],
    ),
    _ReportCase(
        "nested-gather",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def nested_gather(items: Sequence[str], run, other):\n"
        "    return await asyncio.gather(asyncio.gather(*(run(x) for x in items)), other())\n",
        [5],
    ),
    _ReportCase(
        "create-task-inside-gather",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def create_task_in_gather(items: Sequence[str], run):\n"
        "    return await asyncio.gather(*(asyncio.create_task(run(x)) for x in items))\n",
        [5],
    ),
    _ReportCase(
        "wait-for-unbounded-work-call",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def timed_work(items: Sequence[str], run):\n"
        "    return await asyncio.gather(*(asyncio.wait_for(run(x), timeout=5.0) for x in items))\n",
        [5],
    ),
    _ReportCase(
        "gather-in-if-condition",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def check_all(items: Sequence[str], check):\n"
        "    if all(await asyncio.gather(*(check(x) for x in items))):\n"
        "        return True\n"
        "    return False\n",
        [5],
    ),
    _ReportCase(
        "shadowed-module-limiter-still-reports",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "_SEM = asyncio.Semaphore(4)\n\n"
        "async def run_all(items: Sequence[str], _SEM, fetch):\n"
        "    async with _SEM:\n"
        "        return await asyncio.gather(*(fetch(x) for x in items))\n",
        [8],
    ),
    _ReportCase(
        "shadowed-guarded-function-still-reports",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "_SEM = asyncio.Semaphore(4)\n\n"
        "async def work(x: str):\n"
        "    async with _SEM:\n"
        "        return await fetch(x)\n\n"
        "async def run_all(items: Sequence[str]):\n"
        "    async def work(x: str):\n"
        "        return await fetch(x)\n"
        "    return await asyncio.gather(*(work(x) for x in items))\n",
        [13],
    ),
    _ReportCase(
        "unrelated-class-semaphore-still-flags-unguarded-method",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "class Service:\n"
        "    def __init__(self) -> None:\n"
        "        self._sem = asyncio.Semaphore(4)\n"
        "    async def _download(self, p: str) -> None:\n"
        "        async with self._sem:\n"
        "            await fetch(p)\n"
        "    async def _delete(self, p: str) -> None:\n"
        "        await remove(p)\n"
        "    async def delete_all(self, paths: Sequence[str]) -> None:\n"
        "        await asyncio.gather(*(self._delete(p) for p in paths))\n",
        [13],
    ),
    _ReportCase(
        "annotated-variadic-tuple",
        "from typing import Annotated\n"
        "import asyncio\n\n"
        "async def annotated_tuple(items: Annotated[tuple[str, ...], 'ids'], run):\n"
        "    return await asyncio.gather(*(run(x) for x in items))\n",
        [5],
    ),
    _ReportCase(
        "truthiness-guard-is-not-a-cap",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def decorated_handler(items: Sequence[str], run):\n"
        "    if not items:\n"
        "        return []\n"
        "    return await asyncio.gather(*(run(x) for x in items))\n",
        [7],
    ),
)

_IGNORE_CASES: tuple[_IgnoreCase, ...] = (
    _IgnoreCase(
        "batched-loop",
        "from collections.abc import Sequence\n"
        "from itertools import batched\n"
        "import asyncio\n\n"
        "async def batched_all(urls: Sequence[str], fetch):\n"
        "    out = []\n"
        "    for batch in batched(urls, 16, strict=False):\n"
        "        out.extend(await asyncio.gather(*(fetch(u) for u in batch)))\n"
        "    return out\n",
    ),
    _IgnoreCase(
        "sliced-source",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def sliced_all(urls: Sequence[str], fetch):\n"
        "    return await asyncio.gather(*(fetch(u) for u in urls[:10]))\n",
    ),
    _IgnoreCase(
        "enumerate-index-cap",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def capped(items: Sequence[str], fetch):\n"
        "    return await asyncio.gather(*(fetch(x) for i, x in enumerate(items) if i < 10))\n",
    ),
    _IgnoreCase(
        "untyped-param-attribute-comprehension",
        "import asyncio\n\n"
        "async def ping_pair(cfg, ping):\n"
        "    targets = [t.strip() for t in cfg.pair]\n"
        "    return await asyncio.gather(*(ping(t) for t in targets))\n",
    ),
    _IgnoreCase(
        "awaited-fetch-with-limit",
        "import asyncio\n\n"
        "async def bounded_fetch(store, run):\n"
        "    rows = await store.claim(limit=32)\n"
        "    return await asyncio.gather(*(run(r) for r in rows))\n",
    ),
    _IgnoreCase(
        "fixed-worker-pool",
        "import asyncio\n\n"
        "async def worker_pool(worker):\n"
        "    return await asyncio.gather(*(worker() for _ in range(4)))\n",
    ),
    _IgnoreCase(
        "length-checked-input",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def length_checked(urls: Sequence[str], fetch):\n"
        "    if len(urls) > 10:\n"
        "        raise ValueError('too many')\n"
        "    return await asyncio.gather(*(fetch(u) for u in urls))\n",
    ),
    _IgnoreCase(
        "fixed-length-tuple",
        "import asyncio\n\n"
        "async def fixed_tuple(pair: tuple[str, str], fetch):\n"
        "    return await asyncio.gather(*(fetch(u) for u in pair))\n",
    ),
    _IgnoreCase(
        "vararg-param",
        "import asyncio\n\n"
        "async def send_varargs(*messages: str, send):\n"
        "    await asyncio.gather(*(send(m) for m in messages))\n",
    ),
    _IgnoreCase(
        "cleanup-aclose",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def close_all(streams: Sequence[object]):\n"
        "    await asyncio.gather(*(s.aclose() for s in streams), return_exceptions=True)\n",
    ),
    _IgnoreCase(
        "wait-for-existing-tasks",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def wait_tasks(tasks: Sequence[asyncio.Task[None]]):\n"
        "    await asyncio.gather(*(asyncio.wait_for(t, timeout=5.0) for t in tasks), return_exceptions=True)\n",
    ),
    _IgnoreCase(
        "wait-for-cleanup-aclose",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def close_timed(streams: Sequence[object]):\n"
        "    await asyncio.gather(*(asyncio.wait_for(s.aclose(), timeout=5.0) for s in streams), return_exceptions=True)\n",
    ),
    _IgnoreCase(
        "wait-finished",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def drain_sessions(sessions: Sequence[object]):\n"
        "    await asyncio.gather(*(s.wait_finished() for s in sessions))\n",
    ),
    _IgnoreCase(
        "shield-existing-tasks",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def shield_tasks(tasks: Sequence[asyncio.Task[None]]):\n"
        "    await asyncio.gather(*(asyncio.shield(t) for t in tasks))\n",
    ),
    _IgnoreCase(
        "bare-hook-callback",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def run_hooks(hooks: Sequence[object]):\n"
        "    await asyncio.gather(*(hook() for hook in hooks), return_exceptions=True)\n",
    ),
    _IgnoreCase(
        "run-in-executor",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def executor_work(items: Sequence[str], pool, render):\n"
        "    loop = asyncio.get_running_loop()\n"
        "    return await asyncio.gather(*(loop.run_in_executor(pool, render, x) for x in items))\n",
    ),
    _IgnoreCase(
        "finally-block",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def finally_cleanup(items: Sequence[str], cleanup):\n"
        "    try:\n"
        "        await work()\n"
        "    finally:\n"
        "        await asyncio.gather(*(cleanup(x) for x in items), return_exceptions=True)\n",
    ),
    _IgnoreCase(
        "local-semaphore-owned-by-sarj624",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def with_local_semaphore(items: Sequence[str], run):\n"
        "    sem = asyncio.Semaphore(4)\n"
        "    async def one(x: str):\n"
        "        async with sem:\n"
        "            return await run(x)\n"
        "    return await asyncio.gather(*(one(x) for x in items))\n",
    ),
    _IgnoreCase(
        "param-semaphore-owned-by-sarj624",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def with_param_semaphore(items: Sequence[str], sem: asyncio.Semaphore, run):\n"
        "    async def one(x: str):\n"
        "        async with sem:\n"
        "            return await run(x)\n"
        "    return await asyncio.gather(*(one(x) for x in items))\n",
    ),
    _IgnoreCase(
        "class-semaphore-sibling-owned-by-sarj624",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "class Service:\n"
        "    def __init__(self) -> None:\n"
        "        self._sem = asyncio.Semaphore(4)\n"
        "    async def _work(self, x: str) -> None:\n"
        "        async with self._sem:\n"
        "            await fetch(x)\n"
        "    async def run_all(self, items: Sequence[str]) -> None:\n"
        "        await asyncio.gather(*(self._work(x) for x in items))\n",
    ),
    _IgnoreCase(
        "class-semaphore-local-worker-owned-by-sarj624",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "class Service:\n"
        "    def __init__(self) -> None:\n"
        "        self._sem = asyncio.Semaphore(4)\n"
        "    async def run_all(self, items: Sequence[str]) -> None:\n"
        "        async def _one(x: str) -> None:\n"
        "            async with self._sem:\n"
        "                await fetch(x)\n"
        "        await asyncio.gather(*(_one(x) for x in items))\n",
    ),
    _IgnoreCase(
        "injected-class-semaphore-decorated-sibling",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "class Service:\n"
        "    def __init__(self, sem: asyncio.Semaphore) -> None:\n"
        "        self._sem = sem\n"
        "    @retry\n"
        "    async def _work(self, *args: str) -> None:\n"
        "        async with self._sem:\n"
        "            await fetch(args)\n"
        "    async def run_all(self, items: Sequence[str]) -> None:\n"
        "        await asyncio.gather(*(asyncio.wait_for(self._work(x), timeout=5.0) for x in items))\n",
    ),
    _IgnoreCase(
        "class-body-semaphore",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "class Service:\n"
        "    _sem = asyncio.Semaphore(4)\n"
        "    async def _work(self, x: str) -> None:\n"
        "        async with self._sem:\n"
        "            await fetch(x)\n"
        "    async def run_all(self, items: Sequence[str]) -> None:\n"
        "        await asyncio.gather(*(self._work(x) for x in items))\n",
    ),
    _IgnoreCase(
        "dataclass-annotated-semaphore",
        "from collections.abc import Sequence\n"
        "from dataclasses import dataclass\n"
        "import asyncio\n\n"
        "@dataclass\n"
        "class Service:\n"
        "    _sem: asyncio.Semaphore\n"
        "    async def _work(self, x: str) -> None:\n"
        "        async with self._sem:\n"
        "            await fetch(x)\n"
        "    async def run_all(self, items: Sequence[str]) -> None:\n"
        "        await asyncio.gather(*(self._work(x) for x in items))\n",
    ),
    _IgnoreCase(
        "module-semaphore-guarded-worker",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "_SEM = asyncio.Semaphore(4)\n\n"
        "async def _guarded(x: str):\n"
        "    async with _SEM:\n"
        "        return await fetch(x)\n\n"
        "async def run_all(items: Sequence[str]):\n"
        "    return await asyncio.gather(*(_guarded(x) for x in items))\n",
    ),
    _IgnoreCase(
        "local-worker-using-module-semaphore",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "_SEM = asyncio.Semaphore(4)\n\n"
        "async def run_all(items: Sequence[str]):\n"
        "    async def one(x: str):\n"
        "        async with _SEM:\n"
        "            return await fetch(x)\n"
        "    return await asyncio.gather(*(one(x) for x in items))\n",
    ),
    _IgnoreCase(
        "anyio-capacity-limiter",
        "from collections.abc import Sequence\n"
        "import anyio\n"
        "import asyncio\n\n"
        "async def with_anyio_limiter(items: Sequence[str], run):\n"
        "    limiter = anyio.CapacityLimiter(4)\n"
        "    async def one(x: str):\n"
        "        async with limiter:\n"
        "            return await run(x)\n"
        "    return await asyncio.gather(*(one(x) for x in items))\n",
    ),
    _IgnoreCase(
        "zip-bounded-by-shorter-range",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def zip_with_bounded(items: Sequence[str], run):\n"
        "    return await asyncio.gather(*(run(x, i) for x, i in zip(items, range(3))))\n",
    ),
    _IgnoreCase(
        "small-literal-tuple",
        "import asyncio\n\n"
        "async def literal_pair(a: str, b: str, run):\n"
        "    return await asyncio.gather(*(run(x) for x in (a, b)))\n",
    ),
    _IgnoreCase(
        "non-starred-gather",
        "import asyncio\n\n"
        "async def direct_args(a: str, b: str, run):\n"
        "    return await asyncio.gather(run(a), run(b))\n",
    ),
    _IgnoreCase(
        "non-asyncio-gather",
        "from collections.abc import Sequence\n\n"
        "async def custom_gather(*args):\n"
        "    return args\n\n"
        "async def not_asyncio(items: Sequence[str], run):\n"
        "    return await custom_gather(*(run(x) for x in items))\n",
    ),
    _IgnoreCase(
        "inline-suppression",
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def suppressed(items: Sequence[str], run):\n"
        "    return await asyncio.gather(*(run(x) for x in items))  # sarj-noqa: SARJ881 - bounded by caller\n",
    ),
)


def test_reports_unbounded_asyncio_gather_fanout(subtests: pytest.Subtests) -> None:
    for case in _REPORT_CASES:
        with subtests.test(msg=case.name):
            diagnostics = _check(case.source)
            assert [d.line for d in diagnostics] == case.expected_lines
            assert all(d.code == "SARJ881" and d.severity is Severity.WARNING for d in diagnostics)


def test_ignores_bounded_cleanup_and_semaphored_gather(subtests: pytest.Subtests) -> None:
    for case in _IGNORE_CASES:
        with subtests.test(msg=case.name):
            assert _check(case.source) == []


def test_excludes_tests_and_generated_files() -> None:
    source = (
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def run(items: Sequence[str], fn):\n"
        "    return await asyncio.gather(*(fn(x) for x in items))\n"
    )
    assert _check(source, path="tests/test_fetch.py") == []
    assert _check("# Code generated by openapi-generator. DO NOT EDIT.\n" + source, path="app/gen.py") == []


def test_no_duplicate_with_sarj624_on_semaphore_fanout() -> None:
    source = (
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "class Service:\n"
        "    def __init__(self) -> None:\n"
        "        self._sem = asyncio.Semaphore(4)\n"
        "    async def _download(self, p: str) -> None:\n"
        "        async with self._sem:\n"
        "            await fetch(p)\n"
        "    async def load_all(self, paths: Sequence[str]) -> None:\n"
        "        await asyncio.gather(*(self._download(p) for p in paths))\n"
        "    async def load_via_local(self, paths: Sequence[str]) -> None:\n"
        "        async def one(p: str) -> None:\n"
        "            async with self._sem:\n"
        "                await fetch(p)\n"
        "        await asyncio.gather(*(one(p) for p in paths))\n"
    )
    ctx = PythonFileContext(path=Path("app/service.py"), source=source)
    assert len(NoEagerAsyncioTaskFanout().check_context(ctx)) == 2
    assert NoUnboundedAsyncioGatherFanout().check_context(ctx) == []


def test_preserves_left_to_right_column_order_within_statement() -> None:
    source = (
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "async def run(xs: Sequence[str], ys: Sequence[str], f, g):\n"
        "    return (await asyncio.gather(*(f(x) for x in xs)), await asyncio.gather(*(g(y) for y in ys)))\n"
    )
    diagnostics = _check(source)
    assert len(diagnostics) == 2
    assert diagnostics[0].col < diagnostics[1].col


def test_scales_linearly_on_wide_class_and_many_gathers() -> None:
    methods = "\n".join(f"    async def m_{i}(self, x: str) -> None:\n        await fetch(x)\n" for i in range(80))
    setup = "\n".join(f"        v_{i} = {i}" for i in range(200))
    gathers = "\n".join("        await asyncio.gather(*(self.m_0(x) for x in items))" for _ in range(200))
    source = (
        "from collections.abc import Sequence\n"
        "import asyncio\n\n"
        "class WideService:\n"
        "    def __init__(self) -> None:\n"
        "        self._sem = asyncio.Semaphore(4)\n"
        f"{methods}"
        "    async def run(self, items: Sequence[str]) -> None:\n"
        f"{setup}\n"
        f"{gathers}\n"
    )
    assert len(_check(source)) == 200


def _check(source: str, *, path: str = "app/service.py"):
    return NoUnboundedAsyncioGatherFanout().check_context(PythonFileContext(path=Path(path), source=source))
