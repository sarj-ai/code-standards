from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_bounded_while_loop import RequireBoundedWhileLoop


def _check(source: str, path: str = "app/worker.py"):
    return RequireBoundedWhileLoop().check(Path(path), source)


_SYNC_PAGINATION = """\
from httpx import Request as HttpRequest
from example_transport import exchange


class Reader:
    def pages(self, url, params, model):
        page = model.decode(self._read(url, params))
        yield page
        while page.next_token:
            page = model.decode(self._read(url, {**params, "token": page.next_token}))
            yield page

    def _read(self, url, params):
        request = HttpRequest("GET", url, params=params)
        return exchange(request).text
"""


def test_sync_http_wrapper_feeds_response_token_into_next_request() -> None:
    (diagnostic,) = _check(_SYNC_PAGINATION)

    assert diagnostic.line == 9
    assert diagnostic.severity == Severity.WARNING
    assert not diagnostic.fixes


def test_sync_http_wrapper_requires_unbounded_cursor_feedback(subtests: pytest.Subtests) -> None:
    cases = {
        "helper-ignores-query": ("params=params", "params={}"),
        "request-is-never-used": ("exchange(request).text", "read_local_file()"),
        "no-token-feedback": ("page.next_token}))", 'params["last_token"]}))'),
        "no-page-replacement": (
            "page = model.decode(self._read(url, {",
            "other = model.decode(self._read(url, {",
        ),
        "cycle-guard": (
            "        while page.next_token:\n",
            (
                "        seen = set()\n"
                "        while page.next_token:\n"
                "            if page.next_token in seen:\n"
                "                raise ValueError\n"
                "            seen.add(page.next_token)\n"
            ),
        ),
        "page-cap": (
            "        while page.next_token:\n",
            "        pages = 0\n        while page.next_token and pages < 10:\n            pages += 1\n",
        ),
        "deadline": (
            "        while page.next_token:\n",
            "        while page.next_token and time.monotonic() < deadline:\n",
        ),
    }
    for case, (before, after) in cases.items():
        with subtests.test(case):
            assert not _check(_SYNC_PAGINATION.replace(before, after))


def test_sync_http_wrapper_ignores_bounds_that_do_not_limit_requests(subtests: pytest.Subtests) -> None:
    cases = {
        "item-cap": (
            "        items = []\n"
            "        while page.next_token and len(items) < 10:\n"
            "            items.extend(page.items)\n"
        ),
        "unrelated-membership": (
            "        seen = set()\n"
            "        while page.next_token:\n"
            "            if page.category in seen:\n"
            "                raise ValueError\n"
            "            seen.add(page.category)\n"
        ),
        "set-does-not-track-the-token": (
            "        seen = set()\n"
            "        while page.next_token:\n"
            "            if page.next_token in seen:\n"
            "                raise ValueError\n"
            "            seen.add(page.category)\n"
        ),
        "set-resets-each-iteration": (
            "        while page.next_token:\n"
            "            seen = set()\n"
            "            if page.next_token in seen:\n"
            "                raise ValueError\n"
            "            seen.add(page.next_token)\n"
        ),
    }
    for case, loop in cases.items():
        with subtests.test(case):
            (diagnostic,) = _check(_SYNC_PAGINATION.replace("        while page.next_token:\n", loop))

            assert diagnostic.severity == Severity.WARNING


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
        pytest.param(
            """
async def collect(client):
    offset = 0
    while page := await client.list_items(offset=offset):
        offset += len(page)
""",
            id="walrus-pagination-reads-a-cursor-the-loop-moves",
        ),
        pytest.param(
            """
async def collect(store):
    after_seq = 0
    while True:
        page = await store.messages(after_seq)
        if page[-1].seq < after_seq:
            raise RuntimeError("history moved back")
        after_seq = page[-1].seq
""",
            id="cursor-guard-that-lets-an-equal-cursor-repeat",
        ),
        pytest.param(
            """
import asyncio

async def wait_ready(client, step: float):
    while step > 0:
        async with asyncio.timeout(step):
            await client.ready()
""",
            id="per-turn-timeout-that-is-never-reduced",
        ),
        pytest.param(
            """
async def keep_items(client):
    while True:
        await client.fetch()
""",
            id="keep-function-that-never-sleeps",
        ),
        pytest.param(
            """
import asyncio

async def keep_retrying_upload(client, payload):
    while True:
        try:
            await client.post(payload)
            return
        except OSError:
            await asyncio.sleep(1)
""",
            id="keep-function-that-retries-until-sent",
        ),
        pytest.param(
            """
import asyncio

async def keep_polling(client):
    ready = False
    while not ready:
        ready = await client.ready()
        await asyncio.sleep(1)
""",
            id="keep-function-that-polls-until-ready",
        ),
        pytest.param(
            """
async def collect(client, out):
    cursor = None
    while (page := await client.fetch(cursor)) is not None:
        rows, cursor = page
        out.extend(rows)
""",
            id="walrus-pagination-unpacks-the-cursor",
        ),
        pytest.param(
            """
import asyncio

async def _keep_trying(client, payload):
    while True:
        try:
            return await client.post(payload)
        except OSError:
            await asyncio.sleep(1)
""",
            id="keep-function-that-retries-for-a-value",
        ),
        pytest.param(
            """
import asyncio

async def wait_done(client):
    started = False
    while True:
        job = await client.get_job()
        if job.running:
            started = True
        elif started:
            return job
        await asyncio.sleep(1)
""",
            id="flag-set-by-a-job-state-is-not-a-deadline",
        ),
    ],
)
def test_flags_unbounded_io_while_loops(source: str) -> None:
    findings = _check(source)

    assert len(findings) == 1
    assert findings[0].code == "SARJ716"
    assert findings[0].severity is Severity.WARNING


def test_allows_bounded_or_non_io_while_loops(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "monotonic-deadline-condition",
            """
import time

async def poll_with_deadline(client, timeout: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await client.ready():
            return True
    return False
""",
        ),
        (
            "derived-remaining-deadline",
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
        ),
        (
            "asyncio-timeout-context",
            """
import asyncio

async def poll_with_timeout_ctx(client):
    async with asyncio.timeout(5.0):
        while True:
            if await client.ready():
                return True
""",
        ),
        (
            "bounded-counter-in-condition",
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
        ),
        (
            "bounded-attribute-counter",
            """
class Poller:
    async def run(self):
        while self._attempts <= self._max_attempts:
            self._attempts += 1
            await self._step()
""",
        ),
        (
            "bounded-counter-break-guard",
            """
async def fetch_with_break_limit(client):
    pages = 0
    while True:
        pages += 1
        if pages > 50:
            break
        await client.next_page()
""",
        ),
        (
            "stop-event-signal",
            """
async def run_until_stopped(stop_event, client):
    while not stop_event.is_set():
        await client.tick()
""",
        ),
        (
            "closed-lifecycle-flag",
            """
class Consumer:
    async def consume(self):
        while not self._closed:
            await self._read_one()
""",
        ),
        (
            "draining-collection-pop",
            """
async def drain_queue(items):
    while items:
        item = items.pop()
        await item.close()
""",
        ),
        (
            "condition-variable-wait-only",
            """
async def wait_for_unlock(self):
    while self.locked:
        await self._event.wait()
""",
        ),
        (
            "asyncio-shield-wait-only",
            """
import asyncio

async def wait_shielded(task):
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
""",
        ),
        (
            "sentinel-stream-walrus",
            """
async def read_stream(stream):
    while (frame := await stream.next_frame()) is not None:
        process(frame)
""",
        ),
        (
            "cyclic-cursor-seen-guard",
            """
async def paginate_with_cycle_check(client):
    cursor = ""
    seen: set[str] = set()
    while cursor is not None and cursor not in seen:
        seen.add(cursor)
        page = await client.list_pages(cursor=cursor)
        cursor = page.next_cursor
""",
        ),
        (
            "pure-dict-get-is-not-io",
            """
def walk_parents(parents: dict[object, object], node: object):
    while node is not None:
        node = parents.get(node)
""",
        ),
        (
            "private-helper-timeout-wrapped-at-all-callers",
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
        ),
        (
            "private-method-timeout-wrapped-at-all-callers",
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
        ),
        (
            "never-return-and-daemon-function-names",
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
        ),
        (
            "inverted-continue-with-trailing-exit",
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
        ),
        (
            "else-branch-exits-loop",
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
        ),
        (
            "injected-clocks-and-cancellation-signal",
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
        ),
        (
            "manual-anext-drain-loops",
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
        ),
        (
            "grown-collection-additive-len-cap",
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
        ),
        (
            "counter-derived-remaining-bound",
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
        ),
        (
            "reassigned-timeout-budget-condition",
            """
import asyncio

async def poll_with_budget(client, end: float):
    remaining = CONTRACT_WAIT
    while remaining > 0:
        try:
            async with asyncio.timeout(remaining):
                if await client.ready():
                    return
        except TimeoutError:
            break
        remaining = await next_poll(end)
""",
        ),
        (
            "deadline-branch-clears-the-exit-flag",
            """
import asyncio

async def read(self, clock, wait: bool):
    deadline = clock.time() + 2.0
    while True:
        rows = await self._rows()
        if rows.complete or not wait:
            return rows
        remaining = deadline - clock.time()
        if remaining > 0:
            await asyncio.sleep(remaining)
        else:
            await self._settle()
            wait = False
""",
        ),
        (
            "ordered-cursor-must-advance",
            """
async def read_history(store):
    after_seq = 0
    while True:
        page = await store.messages(after_seq)
        if not page:
            return
        if page[-1].seq <= after_seq:
            raise RuntimeError("history did not advance")
        after_seq = page[-1].seq
""",
        ),
        (
            "keeper-function-sleeps-between-turns",
            """
import asyncio

async def keep_lease(beat, interval: float):
    while True:
        await asyncio.sleep(interval)
        if await beat():
            return
""",
        ),
        (
            "read-size-counts-down-from-a-grown-buffer",
            """
async def read_exactly(reader, size: int):
    buf = b""
    while chunk := await reader.read(min(65536, size - len(buf))):
        buf += chunk
    return buf
""",
        ),
        (
            "adaptive-read-size",
            """
async def copy(reader, out):
    size = 1024
    while chunk := await reader.read(size):
        size = min(size * 2, 65536)
        out.write(chunk)
""",
        ),
        (
            "remaining-byte-budget",
            """
async def copy(reader, remaining: int, out):
    while chunk := await reader.read(min(65536, remaining)):
        remaining -= len(chunk)
        out.write(chunk)
""",
        ),
    ]:
        with subtests.test(case):
            assert _check(source) == []


_CLOCK_BUDGET = """\
async def wait_for_answer(read, poll, timing, left: float):
    end = timing.clock() + left
    while (answer := await read()) is None:
        if left <= 0:
            break
        left = await poll(end, timing)
    return answer
"""


def test_allows_a_wait_budget_refreshed_from_its_deadline() -> None:
    assert not _check(_CLOCK_BUDGET)


def test_flags_a_wait_budget_that_does_not_bound_the_loop(subtests: pytest.Subtests) -> None:
    refresh = "        left = await poll(end, timing)"
    cases = {
        "deadline-without-a-clock": ("timing.clock() + left", "timing.offset() + left"),
        "budget-unrelated-to-the-deadline": ("timing.clock() + left", "timing.clock() + 30"),
        "refresh-ignores-the-deadline": ("poll(end, timing)", "poll(timing)"),
        "exit-while-budget-remains": ("left <= 0", "left >= 0"),
        "exit-never-fires-on-a-clamped-budget": ("left <= 0", "left < 0"),
        "guard-does-not-exit": ("            break", "            await read()"),
        "deadline-moves-in-the-loop": (refresh, f"        end = timing.clock() + left\n{refresh}"),
        "budget-refilled": (refresh, f"{refresh}\n        left = 5"),
        "continue-skips-the-guard": (
            "        if left <= 0:",
            "        if answer is None:\n            continue\n        if left <= 0:",
        ),
    }
    for case, (before, after) in cases.items():
        with subtests.test(case):
            assert before in _CLOCK_BUDGET
            (diagnostic,) = _check(_CLOCK_BUDGET.replace(before, after))

            assert diagnostic.line == 3


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            """
async def stream(self, queue):
    try:
        while True:
            if (event := await queue.get()) is None:
                return
            yield event
    finally:
        self.close(queue)
""",
            """
async def stream(self, queue):
    try:
        while (event := await queue.get()) is not None:
            yield event
    finally:
        self.close(queue)
""",
            id="tail-return-inside-try-finally",
        ),
        pytest.param(
            """
async def drain(queue, sink):
    while True:
        if (item := await queue.get()) is None:
            break

        sink.write(item)
    sink.close()
""",
            """
async def drain(queue, sink):
    while (item := await queue.get()) is not None:
        sink.write(item)
    sink.close()
""",
            id="break-before-later-work",
        ),
    ],
)
def test_moves_a_drain_sentinel_into_the_loop_condition(source: str, expected: str) -> None:
    fixed = fix_source(Path("app/relay.py"), source, rule_ids=["require-bounded-while-loop"])

    assert fixed == expected
    assert _check(fixed) == []


def test_drain_fix_abstains(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "return-skips-later-work",
            """
async def drain(queue, sink):
    while True:
        if (event := await queue.get()) is None:
            return
        sink.write(event)
    sink.close()
""",
        ),
        (
            "return-skips-try-else",
            """
async def drain(queue, sink):
    try:
        while True:
            if (event := await queue.get()) is None:
                return
            sink.write(event)
    except OSError:
        sink.reset()
    else:
        sink.close()
""",
        ),
        (
            "return-leaves-an-outer-loop",
            """
async def drain(queues, sink):
    for queue in queues:
        while True:
            if (event := await queue.get()) is None:
                return
            sink.write(event)
""",
        ),
        (
            "return-with-a-value",
            """
async def drain(queue, sink):
    while True:
        if (event := await queue.get()) is None:
            return sink
        sink.write(event)
""",
        ),
        (
            "comment-on-the-guard",
            """
async def drain(queue, sink):
    while True:
        # None closes the queue.
        if (event := await queue.get()) is None:
            break
        sink.write(event)
""",
        ),
        (
            "pagination-stays-reported",
            """
async def collect(client, sink):
    cursor = ""
    while True:
        if (page := await client.fetch(cursor)) is None:
            break
        cursor = page.next
""",
        ),
        (
            "cursor-kept-on-the-receiver",
            """
async def pages(self, sink):
    while True:
        if (page := await self._fetch_page()) is None:
            break
        sink.extend(page.items)
        self._cursor = page.next_cursor
""",
        ),
        (
            "cursor-inside-the-call-chain",
            """
async def rows(db, state, sink):
    while True:
        if (row := await db.select("t").where(state.last_id).fetch()) is None:
            break
        sink.append(row)
        state.last_id = row.id
""",
        ),
        (
            "batch-that-may-never-empty",
            """
async def send_pending(repo, send):
    while True:
        if not (rows := await repo.fetch_pending(100)):
            break
        await send(rows)
""",
        ),
        (
            "cursor-on-the-receiver",
            """
async def collect(self, sink):
    while True:
        if not (page := await self.client.list_items(self.params)):
            break
        sink.extend(page.items)
        self.params["cursor"] = page.next_cursor
""",
        ),
        (
            "status-poll",
            """
import asyncio

async def wait_released(lock):
    while True:
        if (owner := await lock.owner()) is None:
            return
        print(owner)
        await asyncio.sleep(5)
""",
        ),
        (
            "params-dict-cursor",
            """
async def collect(client, out):
    params = {"limit": 100}
    while True:
        if not (page := await client.list_items(params=params)):
            break
        out.extend(page.rows)
        params["cursor"] = page.next
""",
        ),
        (
            "request-attribute-cursor",
            """
async def collect(client, request, out):
    while True:
        if not (page := await client.list_items(request)):
            break
        out.extend(page.rows)
        request.page_token = page.next
""",
        ),
        (
            "unpacked-cursor",
            """
async def collect(client, out):
    cursor = None
    while True:
        if (page := await client.fetch(cursor)) is None:
            break
        rows, cursor = page
        out.extend(rows)
""",
        ),
        (
            "page-is-its-own-source",
            """
async def collect(page, out):
    while True:
        if (page := await page.next_page()) is None:
            break
        out.extend(page.rows)
""",
        ),
    ]:
        with subtests.test(case):
            assert fix_source(Path("app/relay.py"), source, rule_ids=["require-bounded-while-loop"]) == source
            assert len(_check(source)) == 1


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
