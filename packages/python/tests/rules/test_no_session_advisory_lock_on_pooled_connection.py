from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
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
    assert all(issue.severity is Severity.ERROR and not issue.fixes for issue in diagnostics)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "async def hold(self):\n"
            "    async with self.pool.connection() as conn:\n"
            "        cur = await conn.execute(\n"
            "            'SELECT pg_try_advisory_lock(%s)',\n"
            "            (KEY,),\n"
            "        )\n"
            "        row = await cur.fetchone()\n"
            "        acquired = bool(row[0]) if row else False\n"
            "        try:\n"
            "            yield acquired\n"
            "        finally:\n"
            "            if acquired:\n"
            "                await conn.execute(\n"
            "                    'SELECT pg_advisory_unlock(%s)',\n"
            "                    (KEY,),\n"
            "                )\n"
            "\n"
            "async def later(): ...\n",
            "async def hold(self):\n"
            "    async with self.pool.connection() as conn, conn.transaction():\n"
            "        cur = await conn.execute(\n"
            "            'SELECT pg_try_advisory_xact_lock(%s)',\n"
            "            (KEY,),\n"
            "        )\n"
            "        row = await cur.fetchone()\n"
            "        acquired = bool(row[0]) if row else False\n"
            "        yield acquired\n"
            "\n"
            "async def later(): ...\n",
            id="async-row-read",
        ),
        pytest.param(
            "def hold(pool):\n"
            "    with (pool.connection() as conn):\n"
            "        cur = conn.execute('SELECT /* \u00e9 */ pg_try_advisory_lock_shared(1)')\n"
            "        rows: list[tuple[bool]] = cur.fetchall()\n"
            "        (row,) = rows\n"
            "        acquired = row[0]\n"
            "        try:\n"
            "            yield acquired\n"
            "        finally:\n"
            "            if acquired:\n"
            "                conn.execute('SELECT /* \u00e9 */ pg_advisory_unlock_shared(1)')\n",
            "def hold(pool):\n"
            "    with (pool.connection() as conn, conn.transaction()):\n"
            "        cur = conn.execute('SELECT /* \u00e9 */ pg_try_advisory_xact_lock_shared(1)')\n"
            "        rows: list[tuple[bool]] = cur.fetchall()\n"
            "        (row,) = rows\n"
            "        acquired = row[0]\n"
            "        yield acquired\n",
            id="sync-shared-non-ascii",
        ),
    ],
)
def test_fix_moves_the_lock_into_a_transaction(source: str, expected: str) -> None:
    rule = NoSessionAdvisoryLockOnPooledConnection()
    (finding,) = rule.check(_PATH, source)

    (fix,) = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    assert fix_source(_PATH, source, rule_ids=[rule.id]) == source
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])

    assert fixed == expected
    assert rule.check(_PATH, fixed) == []


_FIXABLE = (
    "async def hold(pool):\n"
    "    async with pool.connection() as conn:\n"
    "        cur = await conn.execute('SELECT pg_try_advisory_lock(%s)', (KEY,))\n"
    "        acquired = (await cur.fetchone())[0]\n"
    "        try:\n"
    "            yield acquired\n"
    "        finally:\n"
    "            if acquired:\n"
    "                await conn.execute('SELECT pg_advisory_unlock(%s)', (KEY,))\n"
)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param("yield acquired", "yield conn", id="connection-yielded"),
        pytest.param("yield acquired", "await work()\n            yield acquired", id="work-before-yield"),
        pytest.param("        try:", "        await conn.commit()\n        try:", id="commit-before-try"),
        pytest.param("(await cur.fetchone())[0]", "await read(conn)", id="connection-passed-on"),
        pytest.param("unlock(%s)', (KEY,)", "unlock(%s)', (OTHER,)", id="another-key-unlocked"),
        pytest.param("            if acquired:", "            if ready:", id="another-condition"),
        pytest.param("        finally:", "        except ValueError:\n            pass\n        finally:", id="except"),
        pytest.param("yield acquired", "yield acquired  # held for the tick", id="comment-in-try"),
        pytest.param("pool.connection() as conn", "pool.acquire() as conn", id="another-driver"),
        pytest.param("pool.connection() as conn", "slots, pool.connection() as conn", id="another-context-manager"),
        pytest.param(
            "(await cur.fetchone())[0]", "(await cur.fetchone())['pg_try_advisory_lock']", id="column-read-by-key"
        ),
        pytest.param(
            "(await cur.fetchone())[0]", "(await cur.fetchone()).pg_try_advisory_lock", id="column-read-by-attribute"
        ),
        pytest.param("connection() as conn", "connection() as (conn)", id="parenthesized-target"),
        pytest.param("(await cur.fetchone())[0]", "cur.connection", id="connection-read-from-cursor"),
        pytest.param("        acquired = (await cur.fetchone())[0]\n", "", id="result-not-read"),
        pytest.param("async def hold", "pool = Pool(kwargs={'autocommit': True})\nasync def hold", id="autocommit"),
    ],
)
def test_reports_without_fixing_when_the_block_does_more(before: str, after: str) -> None:
    (complete,) = NoSessionAdvisoryLockOnPooledConnection().check(_PATH, _FIXABLE)
    (finding,) = NoSessionAdvisoryLockOnPooledConnection().check(_PATH, _FIXABLE.replace(before, after))

    assert complete.fixes
    assert not finding.fixes


def test_accepted_shapes(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "xact-locks",
            (
                "async def hold(pool):\n"
                "    async with pool.connection() as c, c.transaction():\n"
                "        await c.execute('SELECT pg_try_advisory_xact_lock(%s, %s)', (NS, KEY))\n"
                "        await c.execute('SELECT pg_advisory_xact_lock_shared(1)')\n"
            ),
        ),
        (
            "closed-unless-known-clean",
            (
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
                "                await conn.close()\n"
            ),
        ),
        (
            "cursor-lock-connection-closed",
            (
                "async def hold(self):\n"
                "    async with self.pool.connection() as conn, conn.cursor() as cursor:\n"
                "        clean = False\n"
                "        try:\n"
                "            await cursor.execute('SELECT pg_try_advisory_lock(%s) AS acquired', (KEY,))\n"
                "            yield\n"
                "        finally:\n"
                "            if not clean:\n"
                "                await conn.close()\n"
            ),
        ),
        (
            "dedicated-connection",
            (
                "async def hold(dsn):\n"
                "    async with await AsyncConnection.connect(dsn) as conn:\n"
                "        await conn.execute('SELECT pg_advisory_lock(1)')\n"
            ),
        ),
        ("connection-passed-in", "async def hold(conn):\n    await conn.execute('SELECT pg_advisory_lock(1)')\n"),
        (
            "unlock-only",
            (
                "async def hold(pool):\n"
                "    async with pool.connection() as conn:\n"
                "        await conn.execute('SELECT pg_advisory_unlock(1)')\n"
                "        await conn.execute('SELECT pg_advisory_unlock_all()')\n"
            ),
        ),
        (
            "docstring-variable-and-non-query-call",
            (
                "async def hold(pool):\n"
                "    '''Uses `pg_try_advisory_lock(key)` semantics.'''\n"
                "    async with pool.connection() as conn:\n"
                "        await conn.execute(QUERY)\n"
                "        log.info('pg_advisory_lock(1)')\n"
            ),
        ),
        (
            "nested-scope",
            (
                "async def hold(pool):\n"
                "    async with pool.connection() as conn:\n"
                "        async def later():\n"
                "            await conn.execute('SELECT pg_advisory_lock(1)')\n"
            ),
        ),
        (
            "suppressed",
            (
                "async def hold(pool):\n"
                "    async with pool.connection() as conn:\n"
                "        await conn.execute('SELECT pg_advisory_lock(1)')"
                f"  # sarj-noqa: {NoSessionAdvisoryLockOnPooledConnection.code} -- pinned session\n"
            ),
        ),
    ]:
        with subtests.test(case):
            assert NoSessionAdvisoryLockOnPooledConnection().check(_PATH, source) == []


def test_skips_test_files() -> None:
    source = (
        "async def hold(pool):\n"
        "    async with pool.connection() as conn:\n"
        "        await conn.execute('SELECT pg_advisory_lock(1)')\n"
    )

    assert NoSessionAdvisoryLockOnPooledConnection().check(Path("tests/test_store.py"), source) == []
