from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_bounded_while_loop import RequireBoundedWhileLoop


def _check(source: str, path: str = "app/worker.py"):
    return RequireBoundedWhileLoop().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(RequireBoundedWhileLoop, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
async def drain(client):
    cursor = ""
    while True:
        page = await client.list_pages(cursor=cursor)
        if not page.next_cursor:
            break
        cursor = page.next_cursor
""",
            id="unbounded-while-true-pagination",
        ),
        pytest.param(
            """
async def drain_rows(db):
    has_more = True
    while has_more:
        rows = await db.fetch_batch()
        has_more = bool(rows)
""",
            id="unbounded-while-has-more",
        ),
        pytest.param(
            """
import time

def wait_for_job(job):
    while not job.done:
        time.sleep(0.5)
""",
            id="unbounded-sleep-polling",
        ),
        pytest.param(
            """
import httpx

def poll_endpoint(url: str):
    while True:
        resp = httpx.get(url)
        if resp.status_code == 200:
            return resp
""",
            id="unbounded-httpx-polling",
        ),
    ],
)
def test_flags_unbounded_io_while_loops(source: str) -> None:
    findings = _check(source)

    assert len(findings) == 1
    assert findings[0].code == "SARJ716"
    assert findings[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
import time

async def poll_with_deadline(client, timeout: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await client.ready():
            return True
    return False
""",
            id="monotonic-deadline-condition",
        ),
        pytest.param(
            """
import time

def drain_with_remaining(proc, timeout: float):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        if proc.poll() is not None:
            return True
""",
            id="derived-remaining-deadline",
        ),
        pytest.param(
            """
import asyncio

async def poll_with_timeout_ctx(client):
    async with asyncio.timeout(5.0):
        while True:
            if await client.ready():
                return True
""",
            id="asyncio-timeout-context",
        ),
        pytest.param(
            """
MAX_ATTEMPTS = 5

async def retry_bounded(client):
    attempts = 0
    while attempts < MAX_ATTEMPTS:
        attempts += 1
        if await client.ping():
            return True
    return False
""",
            id="bounded-counter-in-condition",
        ),
        pytest.param(
            """
class Poller:
    async def run(self):
        while self._attempts <= self._max_attempts:
            self._attempts += 1
            await self._step()
""",
            id="bounded-attribute-counter",
        ),
        pytest.param(
            """
async def fetch_with_break_limit(client):
    pages = 0
    while True:
        pages += 1
        if pages > 50:
            break
        await client.next_page()
""",
            id="bounded-counter-break-guard",
        ),
        pytest.param(
            """
async def run_until_stopped(stop_event, client):
    while not stop_event.is_set():
        await client.tick()
""",
            id="stop-event-signal",
        ),
        pytest.param(
            """
class Consumer:
    async def consume(self):
        while not self._closed:
            await self._read_one()
""",
            id="closed-lifecycle-flag",
        ),
        pytest.param(
            """
async def drain_queue(items):
    while items:
        item = items.pop()
        await item.close()
""",
            id="draining-collection-pop",
        ),
        pytest.param(
            """
async def wait_for_unlock(self):
    while self.locked:
        await self._event.wait()
""",
            id="condition-variable-wait-only",
        ),
        pytest.param(
            """
async def read_stream(stream):
    while (frame := await stream.next_frame()) is not None:
        process(frame)
""",
            id="sentinel-stream-walrus",
        ),
        pytest.param(
            """
async def paginate_with_cycle_check(client):
    cursor = ""
    seen: set[str] = set()
    while cursor is not None and cursor not in seen:
        seen.add(cursor)
        page = await client.list_pages(cursor=cursor)
        cursor = page.next_cursor
""",
            id="cyclic-cursor-seen-guard",
        ),
        pytest.param(
            """
def walk_parents(parents: dict[object, object], node: object):
    while node is not None:
        node = parents.get(node)
""",
            id="pure-dict-get-is-not-io",
        ),
    ],
)
def test_allows_bounded_or_non_io_while_loops(source: str) -> None:
    assert _check(source) == []


def test_skips_test_and_generated_files() -> None:
    bad = "async def f(c):\n    while True:\n        await c.fetch()\n"
    assert _check(bad, path="tests/test_worker.py") == []
    assert _check("# Generated by tool. Do not edit.\n" + bad, path="app/worker.py") == []
