from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_nested_pool_acquisition import NoNestedPoolAcquisition


_PATH = Path("app/store.py")
_READER = (
    "class Store:\n"
    "    async def get(self, key, conn=None):\n"
    "        async with self.pool.connection() as conn:\n"
    "            return await conn.execute('select 1')\n"
)


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.connection() as first:\n"
            "        async with pool.connection() as second:\n"
            "            pass\n",
            [3],
            id="async-nested",
        ),
        pytest.param(
            "def run(pool):\n"
            "    with pool.connection() as first:\n"
            "        for item in range(3):\n"
            "            if item:\n"
            "                with pool.connection() as second:\n"
            "                    pass\n",
            [5],
            id="sync-nested-in-loop-and-branch",
        ),
        pytest.param(
            "async def run(pool):\n    async with pool.connection() as first, pool.connection() as second:\n        pass\n",
            [2],
            id="same-statement",
        ),
        pytest.param(
            "class Store:\n"
            "    async def run(self):\n"
            "        async with self._pool.acquire() as first:\n"
            "            try:\n"
            "                pass\n"
            "            finally:\n"
            "                async with self._pool.acquire(timeout=5) as second:\n"
            "                    pass\n",
            [7],
            id="attribute-receiver-acquire",
        ),
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.connection() as first:\n"
            "        async with first.transaction():\n"
            "            async with pool.connection() as second:\n"
            "                async with pool.connection() as third:\n"
            "                    pass\n",
            [4, 5],
            id="each-extra-acquisition",
        ),
        pytest.param(
            "async def run(self):\n"
            "    async with read_only(self.pool) as conn:\n"
            "        async with self.pool.connection() as second:\n            pass\n"
            "    async with self.pool.connection() as first, read_only(self.pool, timeout=3) as read_conn:\n        pass\n",
            [3, 5],
            id="helper-given-the-pool",
        ),
        pytest.param(
            _READER + "    async def update(self, key):\n"
            "        async with self.pool.connection() as conn, conn.transaction():\n"
            "            if not key:\n"
            "                return await self.get(key)\n",
            [8],
            id="awaited-method",
        ),
        pytest.param(
            _READER + "    async def latest(self, key):\n"
            "        return await self.get(key)\n"
            "    async def update(self, key):\n"
            "        async with read_only(self.pool) as conn:\n"
            "            return await self.latest(key)\n",
            [9],
            id="method-reaches-the-pool-through-another",
        ),
        pytest.param(
            "class Store:\n"
            "    def rows(self):\n"
            "        with self._pool.connection() as conn:\n"
            "            yield from conn.execute('select 1')\n"
            "    def count(self):\n"
            "        with self._pool.connection() as conn:\n"
            "            return conn.execute('select 1')\n"
            "    def update(self):\n"
            "        with self._pool.connection() as conn:\n"
            "            for row in self.rows():\n"
            "                print(row, self.count())\n",
            [10, 11],
            id="sync-method-and-iterated-generator",
        ),
        pytest.param(
            "class Store:\n"
            "    @asynccontextmanager\n"
            "    async def session(self):\n"
            "        async with self.pool.connection() as conn:\n"
            "            yield conn\n"
            "    async def update(self):\n"
            "        async with self.pool.connection() as conn, self.session() as second:\n"
            "            pass\n",
            [7],
            id="entered-method-in-the-same-statement",
        ),
        pytest.param(
            "class Store:\n"
            "    def session(self, pool):\n"
            "        with self.pool.connection() as conn:\n"
            "            yield conn\n"
            "    def update(self):\n"
            "        with self.pool.connection() as conn, trace() as span:\n"
            "            with self.session(self.pool) as second_conn, self.session(span) as third:\n"
            "                pass\n",
            [7, 7],
            id="one-finding-for-a-method-given-the-pool",
        ),
        pytest.param(
            _READER + "    async def update(self, key):\n"
            "        async with self.pool.connection() as self.active:\n"
            "            await self.get(self.key)\n"
            "            await self.get(key, conn=None)\n"
            "        async with self.pool.connection() as c, self.pool.connection(timeout=c.wait) as other:\n"
            "            pass\n",
            [7, 8, 9],
            id="arguments-that-pass-no-connection",
        ),
    ],
)
def test_nested_acquisitions(source: str, lines: list[int]) -> None:
    diagnostics = NoNestedPoolAcquisition().check(_PATH, source)

    assert [issue.line for issue in diagnostics] == lines
    assert all(issue.severity is Severity.ERROR and not issue.fixes for issue in diagnostics)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.connection() as first:\n        pass\n"
            "    async with pool.connection() as second:\n        pass\n",
            id="sequential",
        ),
        pytest.param(
            "async def run(reader, writer):\n"
            "    async with reader.connection() as first:\n"
            "        async with writer.connection() as second:\n            pass\n",
            id="different-pools",
        ),
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.connection() as first:\n"
            "        async def later():\n"
            "            async with pool.connection() as second:\n                pass\n"
            "        callback = lambda: pool.connection()\n",
            id="nested-scope",
        ),
        pytest.param(
            "async def run(pools):\n"
            "    async with pools[0].connection() as first:\n"
            "        async with pools[0].connection() as second:\n            pass\n",
            id="non-dotted-receiver",
        ),
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.connection() as first:\n"
            "        async with first.connection() as second:\n            pass\n",
            id="connection-method-on-held-connection",
        ),
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.connection() as first:\n        pass\n"
            "    connection = pool.connection()\n"
            "    async with connection as second:\n        pass\n",
            id="not-a-with-item-call",
        ),
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.connection() as first:\n"
            f"        async with pool.connection() as second:  # sarj-noqa: {NoNestedPoolAcquisition.code} -- sized pool\n"
            "            pass\n",
            id="suppressed",
        ),
        pytest.param(
            "async def run(pool):\n"
            "    async with lifespan(pool) as app:\n"
            "        async with pool.connection() as conn:\n            pass\n",
            id="helper-that-binds-no-connection",
        ),
        pytest.param(
            "async def run(self):\n"
            "    async with copy_between(self.read_pool, self.write_pool) as conn:\n"
            "        async with self.read_pool.connection() as second:\n            pass\n",
            id="helper-given-two-pools",
        ),
        pytest.param(
            _READER + "    async def update(self, key):\n"
            "        async with self.pool.connection() as conn:\n"
            "            await conn.execute('select 1')\n"
            "        return await self.get(key)\n",
            id="method-after-release",
        ),
        pytest.param(
            _READER + "    async def update(self, key):\n"
            "        async with self.get(key) as value, self.pool.connection() as conn:\n            pass\n",
            id="method-entered-before-the-pool",
        ),
        pytest.param(
            _READER + "    async def update(self, key):\n"
            "        async with self.replica_pool.connection() as conn:\n"
            "            return await self.get(key)\n",
            id="method-on-another-pool",
        ),
        pytest.param(
            _READER + "    async def update(self, key):\n"
            "        async with self.pool.connection() as conn:\n"
            "            await self.get(key, conn)\n"
            "            await self.get(key, reader=Rows(conn))\n"
            "            return await other.get(key)\n",
            id="method-given-the-connection-or-of-another-object",
        ),
        pytest.param(
            _READER + "    async def update(self, key):\n"
            "        async with self.pool.connection() as conn:\n"
            "            pending = self.get(key)\n"
            "            later = lambda: self.get(key)\n"
            "            async def refresh():\n"
            "                return await self.get(key)\n"
            "        return await pending\n",
            id="method-not-awaited-while-held",
        ),
        pytest.param(
            _READER + "class Child(Store):\n"
            "    async def update(self, key):\n"
            "        async with self.pool.connection() as conn:\n"
            "            return await self.get(key)\n",
            id="inherited-method",
        ),
        pytest.param(
            "class Store:\n"
            "    async def get(self, key, db=None):\n"
            "        if db is None:\n"
            "            async with self.pool.acquire() as db:\n"
            "                return await self.get(key, db)\n"
            "        return await db.fetchrow('select 1')\n"
            "    async def update(self, key):\n"
            "        async with self.pool.acquire() as c, c.cursor() as rows:\n"
            "            await self.get(key, rows)\n"
            "            await self.get(key, conn=other)\n",
            id="method-given-the-held-connection-under-any-name",
        ),
        pytest.param(
            "async def run(pool):\n"
            "    async with pool.acquire() as db:\n"
            "        async with ensure_connection(pool, db) as conn:\n            pass\n",
            id="helper-given-the-held-connection",
        ),
        pytest.param(
            "class Store:\n"
            "    def get(self, key):\n"
            "        with self.pool.connection() as conn:\n            return conn.execute('select 1')\n"
            "    def update(self, keys):\n"
            "        with self.pool.connection() as conn:\n"
            "            rows = (self.get(key) for key in keys)\n"
            "        return list(rows)\n",
            id="generator-consumed-after-release",
        ),
        pytest.param(
            "class Store:\n"
            "    async def get(self):\n"
            "        async with self._gate.acquire():\n            pass\n"
            "    async def update(self):\n"
            "        async with self._gate.acquire():\n"
            "            await self.get()\n",
            id="method-behind-something-other-than-a-pool",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not NoNestedPoolAcquisition().check(_PATH, source)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_store.py", ""), ("app/store.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + (
        "async def run(pool):\n"
        "    async with pool.connection() as first:\n"
        "        async with pool.connection() as second:\n            pass\n"
    )
    assert not NoNestedPoolAcquisition().check(Path(path), source)


def test_documented_examples() -> None:
    def analyze_examples(rule_ids: list[str], paths: list[Path]) -> list[Diagnostic]:
        findings = analyze(rule_ids, paths)
        assert all(finding.severity is Severity.ERROR for finding in findings)
        return findings

    verify_native_rule(NoNestedPoolAcquisition, analyze_examples)
