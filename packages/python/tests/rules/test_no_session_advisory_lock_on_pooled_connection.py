from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_session_advisory_lock_on_pooled_connection import (
    NoSessionAdvisoryLockOnPooledConnection,
)


_PATH = Path("app/store.py")


def test_documented_examples() -> None:
    verify_native_rule(NoSessionAdvisoryLockOnPooledConnection, analyze)


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        pytest.param(
            "async def hold(self):\n"
            "    async with self.pool.connection() as conn:\n"
            "        cur = await conn.execute('SELECT pg_try_advisory_lock(%s)', (KEY,))\n"
            "        acquired = bool((await cur.fetchone())[0])\n"
            "        await conn.commit()\n"
            "        try:\n"
            "            yield acquired\n"
            "        finally:\n"
            "            if acquired:\n"
            "                await conn.execute('SELECT pg_advisory_unlock(%s)', (KEY,))\n",
            [3],
            id="commit-before-try",
        ),
        pytest.param(
            "async def hold(self):\n"
            "    async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "        await cur.execute('SELECT pg_try_advisory_lock(%s)', (KEY,))\n"
            "        acquired = (await cur.fetchone())[0]\n"
            "        try:\n"
            "            yield acquired\n"
            "        finally:\n"
            "            if acquired:\n"
            "                await cur.execute('SELECT pg_advisory_unlock(%s)', (KEY,))\n",
            [3],
            id="cursor-in-same-statement",
        ),
        pytest.param(
            "async def lock(self, name):\n"
            "    async with self._slots, self._pool.connection() as connection:\n"
            "        await connection.set_autocommit(True)\n"
            "        try:\n"
            "            await connection.execute(\n"
            "                'SELECT pg_advisory_lock(%s, hashtext(%s))', (NS, name)\n"
            "            )\n"
            "            try:\n"
            "                yield\n"
            "            finally:\n"
            "                await connection.execute('SELECT pg_advisory_unlock(%s, hashtext(%s))', (NS, name))\n"
            "        finally:\n"
            "            await connection.set_autocommit(False)\n",
            [5],
            id="blocking-lock-finally-without-close",
        ),
        pytest.param(
            "def hold(pool):\n"
            "    with pool.connection() as conn:\n"
            "        with conn.transaction():\n"
            "            conn.execute('select PG_TRY_ADVISORY_LOCK_SHARED (1)')\n",
            [4],
            id="sync-shared-uppercase-inside-transaction",
        ),
        pytest.param(
            "async def hold(pool):\n"
            "    async with pool.acquire() as conn:\n"
            "        await conn.fetchval('SELECT pg_advisory_lock($1)', 1)\n",
            [3],
            id="acquire-fetchval",
        ),
        pytest.param(
            "async def hold(pool):\n"
            "    async with pool.connection():\n"
            "        try:\n"
            "            await other.execute('SELECT pg_advisory_lock(1)')\n"
            "        finally:\n"
            "            await other.close()\n",
            [4],
            id="unbound-connection",
        ),
        pytest.param(
            "async def hold(pool):\n"
            "    async with pool.connection() as conn:\n"
            "        try:\n"
            "            await conn.execute('SELECT pg_advisory_lock(1)')\n"
            "        finally:\n"
            "            await cursor.close()\n",
            [4],
            id="close-of-other-object",
        ),
    ],
)
def test_session_locks_on_pooled_connections(source: str, lines: list[int]) -> None:
    diagnostics = NoSessionAdvisoryLockOnPooledConnection().check(_PATH, source)

    assert [issue.line for issue in diagnostics] == lines
    assert all(issue.severity is Severity.WARNING and not issue.fixes for issue in diagnostics)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "async def hold(pool):\n"
            "    async with pool.connection() as c, c.transaction():\n"
            "        await c.execute('SELECT pg_try_advisory_xact_lock(%s, %s)', (NS, KEY))\n"
            "        await c.execute('SELECT pg_advisory_xact_lock_shared(1)')\n",
            id="xact-locks",
        ),
        pytest.param(
            "async def hold(self):\n"
            "    async with self.pool.connection() as conn:\n"
            "        close_connection = True\n"
            "        try:\n"
            "            await conn.execute('SELECT pg_try_advisory_lock(%s)', (KEY,))\n"
            "            async with conn.transaction():\n"
            "                await conn.execute('SELECT pg_advisory_lock(%s)', (KEY,))\n"
            "            yield\n"
            "        finally:\n"
            "            if close_connection:\n"
            "                await conn.close()\n",
            id="closed-unless-known-clean",
        ),
        pytest.param(
            "async def hold(self):\n"
            "    async with self.pool.connection() as conn, conn.cursor() as cursor:\n"
            "        clean = False\n"
            "        try:\n"
            "            await cursor.execute('SELECT pg_try_advisory_lock(%s) AS acquired', (KEY,))\n"
            "            yield\n"
            "        finally:\n"
            "            if not clean:\n"
            "                await conn.close()\n",
            id="cursor-lock-connection-closed",
        ),
        pytest.param(
            "async def hold(dsn):\n"
            "    async with await AsyncConnection.connect(dsn) as conn:\n"
            "        await conn.execute('SELECT pg_advisory_lock(1)')\n",
            id="dedicated-connection",
        ),
        pytest.param(
            "async def hold(conn):\n    await conn.execute('SELECT pg_advisory_lock(1)')\n",
            id="connection-passed-in",
        ),
        pytest.param(
            "async def hold(pool):\n"
            "    async with pool.connection() as conn:\n"
            "        await conn.execute('SELECT pg_advisory_unlock(1)')\n"
            "        await conn.execute('SELECT pg_advisory_unlock_all()')\n",
            id="unlock-only",
        ),
        pytest.param(
            "async def hold(pool):\n"
            "    '''Uses `pg_try_advisory_lock(key)` semantics.'''\n"
            "    async with pool.connection() as conn:\n"
            "        await conn.execute(QUERY)\n"
            "        log.info('pg_advisory_lock(1)')\n",
            id="docstring-variable-and-non-query-call",
        ),
        pytest.param(
            "async def hold(pool):\n"
            "    async with pool.connection() as conn:\n"
            "        async def later():\n"
            "            await conn.execute('SELECT pg_advisory_lock(1)')\n",
            id="nested-scope",
        ),
        pytest.param(
            "async def hold(pool):\n"
            "    async with pool.connection() as conn:\n"
            "        await conn.execute('SELECT pg_advisory_lock(1)')"
            f"  # sarj-noqa: {NoSessionAdvisoryLockOnPooledConnection.code} -- pinned session\n",
            id="suppressed",
        ),
    ],
)
def test_accepted_shapes(source: str) -> None:
    assert NoSessionAdvisoryLockOnPooledConnection().check(_PATH, source) == []


def test_skips_test_files() -> None:
    source = (
        "async def hold(pool):\n"
        "    async with pool.connection() as conn:\n"
        "        await conn.execute('SELECT pg_advisory_lock(1)')\n"
    )

    assert NoSessionAdvisoryLockOnPooledConnection().check(Path("tests/test_store.py"), source) == []
