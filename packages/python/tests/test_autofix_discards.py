from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest

from sarj_python_lint.autofix import fix_source


_PATH = Path("app/service.py")
_RULE = "no-unused-value-marker"
_IMPORTS = "import asyncio\nfrom psycopg import AsyncConnection, AsyncCursor, Connection\n\n"


def _fixed(body: str) -> str:
    return fix_source(_PATH, _IMPORTS + dedent(body), rule_ids=[_RULE]).removeprefix(_IMPORTS)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            """\
            async def save(cursor: AsyncCursor) -> None:
                _ = await cursor.execute(  # nosemgrep: raw-query -- constant text
                    "SELECT 1"
                )  # done
            """,
            id="awaited-query-keeps-comments",
        ),
        pytest.param(
            """\
            def save(connection: Connection) -> None:
                if connection:
                    _=connection.execute("DELETE FROM item")
            """,
            id="query-in-a-branch-without-spaces",
        ),
        pytest.param(
            """\
            async def stop(task: asyncio.Task[None], other: asyncio.Future) -> None:
                _ = task.cancel()
                _ = other.cancel("stopping")
            """,
            id="cancelled-parameters",
        ),
        pytest.param(
            """\
            async def stop() -> None:
                for item in range(2):
                    task = asyncio.create_task(asyncio.sleep(item))
                    label = "é"; _ = task.cancel()
            """,
            id="cancelled-task-in-a-loop-after-unicode",
        ),
        pytest.param(
            """\
            async def run() -> None:
                task = asyncio.ensure_future(asyncio.sleep(0))
                _ = await task
            """,
            id="awaited-task-keeps-its-own-result",
        ),
        pytest.param(
            """\
            async def drain(first: asyncio.Task[None], tasks) -> None:
                _ = await asyncio.wait({first})
                held = list(tasks)
                _ = await asyncio.wait(held)
            """,
            id="finished-futures-stay-named",
        ),
        pytest.param(
            """\
            async def save(connection: AsyncConnection[None]) -> None:
                async with connection.cursor() as cursor:
                    _ = await cursor.execute("SELECT 1")
            """,
            id="cursor-opened-by-with",
        ),
    ],
)
def test_only_the_discard_binding_is_removed(body: str) -> None:
    before = dedent(body)
    after = _fixed(body)
    assert after == before.replace("_ = ", "").replace("_=", "")
    assert _fixed(after) == after


def test_uncertain_discards_stay_for_review(subtests: pytest.Subtests) -> None:
    for case, body in [
        (
            "runner-connection",
            "from psycopg_pool import ConnectionPool\n\nclass Service:\n    def __init__(self, pool: ConnectionPool) -> None:\n        self.pool = pool\n\n    def f(self, job):\n        with job_runner(self.pool) as runner, runner.connection() as c:\n            _ = c.execute(job)\n",
        ),
        (
            "cursor-owns-its-connection",
            "def f(dsn):\n    with Connection.connect(dsn).cursor() as c:\n        _ = c.execute('SELECT 1')\n",
        ),
        (
            "mixed-handles",
            "def f(c: Connection, unknown):\n    _ = c.execute('SELECT 1')\n    with unknown.cursor() as c:\n        pass\n",
        ),
        (
            "handle-opened-from-itself",
            "def f():\n    with a.cursor() as b, b.cursor() as a:\n        _ = a.execute('SELECT 1')\n",
        ),
        (
            "emptied-collection",
            "async def f(tasks):\n    held = list(tasks)\n    _ = await asyncio.wait(held)\n    del held[0]\n",
        ),
        ("lease", "async def f(pool):\n    _ = await pool.acquire()\n"),
        ("unknown-executor", "async def f(jobs):\n    _ = jobs.execute('SELECT 1')\n"),
        ("never-awaited", "async def f(cursor: AsyncCursor):\n    _ = cursor.execute('SELECT 1')\n"),
        ("unknown-cancel", "def f(order):\n    _ = order.cancel()\n"),
        ("variadic-parameter", "def f(*task: asyncio.Task[None]):\n    _ = task.cancel()\n"),
        (
            "rebound-receiver",
            "async def f(order):\n    task = asyncio.create_task(asyncio.sleep(0))\n    task = order\n    _ = task.cancel()\n",
        ),
        (
            "released-task",
            "async def f(work):\n    task = asyncio.create_task(work())\n    _ = await task\n    del task\n",
        ),
        (
            "task-replaced-by-the-loop",
            "async def f(works):\n    for work in works:\n        task = asyncio.create_task(work())\n        _ = await task\n",
        ),
        ("awaited-unknown", "async def f(work):\n    _ = await work\n"),
        ("pending-left", "async def f(tasks):\n    held = list(tasks)\n    _ = await asyncio.wait(held, timeout=1)\n"),
        ("generator", "async def f(tasks):\n    held = (item for item in tasks)\n    _ = await asyncio.wait(held)\n"),
        ("unnamed-task", "async def f(work):\n    _ = await asyncio.wait({asyncio.create_task(work())})\n"),
        ("gathered-results", "async def f(tasks):\n    held = list(tasks)\n    _ = await asyncio.gather(*held)\n"),
        ("parenthesized", "async def f(task: asyncio.Task[None]):\n    _ = (await task)\n"),
        ("continued-line", "async def f(task: asyncio.Task[None]):\n    _ = \\\n        await task\n"),
        ("chained", "async def f(task: asyncio.Task[None]):\n    value = _ = await task\n    return value\n"),
        ("deleted-marker", "async def f(task: asyncio.Task[None]):\n    _ = await task\n    del _\n"),
        ("global-marker", "async def f(task: asyncio.Task[None]):\n    global _\n    _ = await task\n"),
        ("observed-namespace", "async def f(task: asyncio.Task[None]):\n    _ = await task\n    return locals()\n"),
        ("deleted-literal", "def f():\n    _ = 1\n    del _\n"),
        ("global-literal", "def f():\n    global _\n    _ = 1\n"),
        ("module-export", "connection = Connection.connect()\n_ = connection.execute('SELECT 1')\n"),
        ("only-owner-of-a-connection", "def f(dsn):\n    _ = Connection.connect(dsn).execute('SELECT 1')\n"),
        (
            "released-connection",
            "def f(dsn):\n    conn = Connection.connect(dsn)\n    _ = conn.execute('SELECT 1')\n    conn = None\n",
        ),
        (
            "runner-given-a-pool",
            "from psycopg_pool import ConnectionPool\n\nclass Service:\n    def __init__(self, pool: ConnectionPool) -> None:\n        self.pool = pool\n\n    def f(self, job):\n        with job_runner(self.pool) as runner:\n            _ = runner.execute(job)\n",
        ),
        (
            "rebound-connection",
            "def f(connection: Connection, jobs):\n    for job in jobs:\n        _ = connection.execute('SELECT 1')\n        connection = job.lease()\n",
        ),
        (
            "async-query-in-plain-function",
            "def f(connection: AsyncConnection):\n    _ = connection.execute('SELECT 1')\n",
        ),
        ("type-parameter", "def f[Connection](connection: Connection):\n    _ = connection.execute('SELECT 1')\n"),
        (
            "nested-class-shadows-task",
            "from asyncio import Task\n\nclass Jobs:\n    class Task:\n        pass\n\n    def f(self, task: Task):\n        _ = task.cancel()\n",
        ),
        ("marker-is-updated", "def f(task: asyncio.Task[None]):\n    _ = task.cancel()\n    _ += 1\n"),
        ("literal-is-updated", "def f():\n    _ = 1\n    _ += 1\n"),
        (
            "collection-forgets-finished-tasks",
            "async def f(tasks):\n    held = set(tasks)\n    for task in tasks:\n        task.add_done_callback(held.discard)\n    _ = await asyncio.wait(held)\n",
        ),
    ]:
        with subtests.test(case):
            assert _fixed(body) == body
