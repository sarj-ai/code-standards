from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_nested_pool_acquisition import NoNestedPoolAcquisition


_PATH = Path("app/store.py")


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
