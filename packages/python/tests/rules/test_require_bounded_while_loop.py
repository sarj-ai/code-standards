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
        pytest.param(
            """
async def poll_with_inner_for_break(client):
    items: list[str] = []
    while True:
        batch = await client.fetch()
        items.extend(batch)
        for item in batch:
            if len(items) > 5:
                break
""",
            id="nested-for-break-does-not-bound-outer-while",
        ),
        pytest.param(
            """
async def read_turns(client):
    buf = ""
    while True:
        chunk = await client.read_chunk()
        buf += chunk
        if (turn := await client.next_turn(buf)) is None:
            return turn
""",
            id="mutated-local-in-call-arg-is-not-a-counter-comparison",
        ),
        pytest.param(
            """
PAGE_SIZE = 100

async def paginate_by_short_page(client):
    cursor = ""
    while True:
        page = await client.fetch(cursor)
        if len(page) < PAGE_SIZE:
            break
        cursor = page[-1].id
""",
            id="non-grown-len-page-comparison-is-not-a-bound",
        ),
        pytest.param(
            """
class ApiClient:
    def fetch_all(self, url: str):
        cursor = ""
        while cursor is not None:
            resp = self._http.get(url, params={"cursor": cursor}, headers={"Accept": "application/json"})
            cursor = resp.json().get("next")
""",
            id="unbounded-sync-http-get-with-request-kwargs",
        ),
        pytest.param(
            """
import asyncio

async def _poll(client):
    while True:
        if await client.ready():
            return True

async def caller_bounded(client):
    async with asyncio.timeout(5.0):
        return await _poll(client)

async def caller_unbounded(client):
    return await _poll(client)
""",
            id="private-helper-with-unbounded-caller",
        ),
        pytest.param(
            """
import asyncio

async def _poll(client):
    while True:
        if await client.ready():
            return True

def register(scheduler):
    scheduler.add(_poll)
""",
            id="private-helper-passed-as-callback",
        ),
        pytest.param(
            """
import asyncio

async def poll(client):
    while True:
        if await client.ready():
            return True

async def caller(client):
    async with asyncio.timeout(5.0):
        return await poll(client)
""",
            id="public-function-not-exempt-via-caller-timeout",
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
import asyncio

async def wait_shielded(task):
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
""",
            id="asyncio-shield-wait-only",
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
        pytest.param(
            """
import asyncio

async def _poll(client):
    while True:
        if await client.ready():
            return True

async def run_both(client):
    async with asyncio.timeout(5.0):
        await _poll(client)
    return await asyncio.wait_for(_poll(client), timeout=5.0)
""",
            id="private-helper-timeout-wrapped-at-all-callers",
        ),
        pytest.param(
            """
import asyncio

class Client:
    async def _poll(self):
        while True:
            if await self._ready():
                return True

    async def wait_ready(self):
        async with asyncio.timeout(5.0):
            return await self._poll()
""",
            id="private-method-timeout-wrapped-at-all-callers",
        ),
        pytest.param(
            """
from typing import Never

async def _keep_alive(ws) -> Never:
    while True:
        await ws.ping()

async def reload_forever(loader):
    while True:
        await loader.reload()

async def _watch_loop(watcher):
    while True:
        await watcher.next_event()
""",
            id="never-return-and-daemon-function-names",
        ),
        pytest.param(
            """
async def retry_inverted_continue(client, max_attempts: int):
    attempt = 0
    while True:
        attempt += 1
        try:
            return await client.call()
        except RuntimeError:
            if attempt < max_attempts:
                continue
            return None
""",
            id="inverted-continue-with-trailing-exit",
        ),
        pytest.param(
            """
async def retry_else_break(client, max_attempts: int):
    attempt = 0
    while True:
        attempt += 1
        if await client.call():
            return True
        if attempt < max_attempts:
            pass
        else:
            break
""",
            id="else-branch-exits-loop",
        ),
        pytest.param(
            """
class TimedPoller:
    async def wait_with_clock(self, started: float, limit: float):
        while self._timing.clock() - started < limit:
            if await self._check():
                return True
        return False

    async def wait_with_now(self, due_at: float):
        while True:
            if self._now() >= due_at:
                break
            await self._step()

    async def wait_with_cancellation(self, cancellation):
        while not cancellation.signal_number:
            await self._step()
""",
            id="injected-clocks-and-cancellation-signal",
        ),
        pytest.param(
            """
import asyncio

async def drain_anext_stop(stream, stall_s: float):
    while True:
        try:
            item = await asyncio.wait_for(anext(stream), stall_s)
        except StopAsyncIteration:
            break
        process(item)

async def drain_anext_default(stream, stall_s: float):
    while True:
        async with asyncio.timeout(stall_s):
            item = await anext(stream, None)
        if item is None:
            break
        process(item)
""",
            id="manual-anext-drain-loops",
        ),
        pytest.param(
            """
MAX_BYTES = 1024

async def read_body(stream) -> bytearray:
    body = bytearray()
    while True:
        chunk = await stream.read(256)
        if not chunk:
            return body
        if len(body) + len(chunk) > MAX_BYTES:
            return body
        body.extend(chunk)
""",
            id="grown-collection-additive-len-cap",
        ),
        pytest.param(
            """
async def fetch_bounded_events(client, max_events: int):
    emitted = 0
    while True:
        remaining = max_events - emitted
        events = await client.fetch_events(limit=remaining)
        if len(events) > remaining:
            raise RuntimeError("too many events")
        emitted += len(events)
        if not events:
            return emitted
""",
            id="counter-derived-remaining-bound",
        ),
    ],
)
def test_allows_bounded_or_non_io_while_loops(source: str) -> None:
    assert _check(source) == []


def test_skips_test_and_generated_files() -> None:
    bad = "async def f(c):\n    while True:\n        await c.fetch()\n"
    assert _check(bad, path="tests/test_worker.py") == []
    assert _check("# Generated by tool. Do not edit.\n" + bad, path="app/worker.py") == []


def test_malformed_syntax_abstains_cleanly() -> None:
    assert _check("def broken(:\n    while True:\n        await c.fetch()\n") == []


def test_inline_suppression_via_analyze(tmp_path: Path) -> None:
    target = tmp_path / "worker.py"
    target.write_text(
        "async def poll(client):\n    while True:  # sarj-noqa: SARJ716\n        await client.fetch()\n",
        encoding="utf-8",
    )
    findings = analyze(["require-bounded-while-loop"], [target])
    assert findings == []
