from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, check_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.acquire_before_try import AcquireBeforeTry
from sarj_python_lint.rules.no_unused_suppression import NoUnusedSuppression


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


def _check(source: str, path: str = "app/locks.py") -> list[Diagnostic]:
    return AcquireBeforeTry().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(AcquireBeforeTry, analyze)


def test_flags_await_commit_between_pg_advisory_lock_and_try() -> None:
    source = (
        "async def hold_lock(cursor: object, conn: object, key: int):\n"
        '    await cursor.execute("SELECT pg_try_advisory_lock(%s)", (key,))\n'
        "    row = await cursor.fetchone()\n"
        "    await conn.commit()\n"
        "    try:\n"
        "        yield row\n"
        "    finally:\n"
        '        await cursor.execute("SELECT pg_advisory_unlock(%s)", (key,))\n'
    )

    findings = _check(source)

    assert len(findings) == 1
    assert findings[0].code == "SARJ799"
    assert findings[0].severity is Severity.ERROR
    assert findings[0].line == 2
    assert "close the connection unless the unlock succeeded" in findings[0].message


def test_flags_await_between_semaphore_acquire_and_try() -> None:
    source = (
        "async def run_job(sem: object, audit: object) -> None:\n"
        "    await sem.acquire()\n"
        "    await audit.record_start()\n"
        "    try:\n"
        "        await audit.run_work()\n"
        "    finally:\n"
        "        sem.release()\n"
    )

    findings = _check(source)

    assert len(findings) == 1
    assert findings[0].line == 2
    assert "Use `async with`" in findings[0].message


def test_flags_await_between_counter_increment_and_try() -> None:
    source = (
        "async def track(state: object, broker: object) -> None:\n"
        "    state.in_flight += 1\n"
        "    await broker.notify()\n"
        "    try:\n"
        "        await broker.process()\n"
        "    finally:\n"
        "        state.in_flight -= 1\n"
    )

    findings = _check(source)

    assert len(findings) == 1
    assert findings[0].line == 2


def test_allows_acquire_immediately_before_try_or_buffered_fetchone_only() -> None:
    immediate = (
        "async def run_job(sem: object, worker: object) -> None:\n"
        "    await sem.acquire()\n"
        "    try:\n"
        "        await worker.run()\n"
        "    finally:\n"
        "        sem.release()\n"
    )
    buffered = (
        "async def hold_lock(cursor: object, key: int):\n"
        '    await cursor.execute("SELECT pg_try_advisory_lock(%s)", (key,))\n'
        "    row = await cursor.fetchone()\n"
        "    if not row:\n"
        "        return\n"
        "    try:\n"
        "        yield row\n"
        "    finally:\n"
        '        await cursor.execute("SELECT pg_advisory_unlock(%s)", (key,))\n'
    )
    sync_between = (
        "async def run_job(sem: object, worker: object) -> None:\n"
        "    await sem.acquire()\n"
        "    token = worker.next_id()\n"
        "    try:\n"
        "        await worker.run(token)\n"
        "    finally:\n"
        "        sem.release()\n"
    )

    assert _check(immediate) == []
    assert _check(buffered) == []
    assert _check(sync_between) == []


def test_allows_acquire_inside_try_and_abstains_on_tests_and_suppression() -> None:
    inside_try = (
        "async def hold_lock(cursor: object, conn: object, key: int):\n"
        "    try:\n"
        '        await cursor.execute("SELECT pg_try_advisory_lock(%s)", (key,))\n'
        "        await conn.commit()\n"
        "        yield\n"
        "    finally:\n"
        '        await cursor.execute("SELECT pg_advisory_unlock(%s)", (key,))\n'
    )
    bad = (
        "async def run_job(sem: object, audit: object) -> None:\n"
        "    await sem.acquire()\n"
        "    await audit.record_start()\n"
        "    try:\n"
        "        await audit.run_work()\n"
        "    finally:\n"
        "        sem.release()\n"
    )
    suppressed = (
        "async def run_job(sem: object, audit: object) -> None:\n"
        "    await sem.acquire()  # sarj-noqa: SARJ799 -- intentional handshake\n"
        "    await audit.record_start()\n"
        "    try:\n"
        "        await audit.run_work()\n"
        "    finally:\n"
        "        sem.release()\n"
    )

    assert _check(inside_try) == []
    assert _check(bad, path="tests/test_locks.py") == []
    assert check_source([AcquireBeforeTry()], Path("app/locks.py"), suppressed) == []


def test_reports_unused_suppression_on_a_safe_acquire() -> None:
    source = (
        "async def run_job(sem: object, worker: object) -> None:\n"
        "    await sem.acquire()  # sarj-noqa: SARJ799 -- no longer needed\n"
        "    try:\n"
        "        await worker.run()\n"
        "    finally:\n"
        "        sem.release()\n"
    )

    findings = check_source([AcquireBeforeTry(), NoUnusedSuppression()], Path("app/locks.py"), source)

    assert [(finding.line, finding.code) for finding in findings] == [(2, NoUnusedSuppression.code)]
