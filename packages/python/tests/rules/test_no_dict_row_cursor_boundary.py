from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_dict_row_cursor_boundary import NoDictRowCursorBoundary


P = Path("app/version_store.py")


def _lines(source: str) -> list[int]:
    return [finding.line for finding in NoDictRowCursorBoundary().check(P, source)]


def test_documented_examples() -> None:
    verify_native_rule(NoDictRowCursorBoundary, analyze)


@pytest.mark.parametrize(
    "source",
    [
        "from psycopg import AsyncCursor\nasync def load(cursor: AsyncCursor[dict[str, object]]) -> None: ...\n",
        "import psycopg\ndef load(cursor: psycopg.Cursor[dict[str, int]]) -> None: ...\n",
        "from psycopg import AsyncCursor\nfrom psycopg.rows import DictRow\nasync def load(cursor: AsyncCursor[DictRow] | None) -> None: ...\n",
        "from typing import Dict\nfrom psycopg import Cursor\ndef load(cursor: Cursor[Dict[str, int]]) -> None: ...\n",
        "from psycopg import AsyncCursor\nclass Rows:\n    def __init__(self, cursor: AsyncCursor[dict[str, object]]) -> None:\n        self._cursor = cursor\n",
        "from psycopg import AsyncCursor\ndef cursor_of(conn) -> AsyncCursor[dict[str, object]]: ...\n",
        "from psycopg import AsyncCursor\nclass Rows:\n    def __init__(self, cursor):\n        self._cursor: AsyncCursor[dict] = cursor\n",
    ],
)
def test_dict_row_cursor_crossing_a_boundary(source: str) -> None:
    [finding] = NoDictRowCursorBoundary().check(P, source)
    assert finding.code == "SARJ756"
    assert finding.severity is Severity.WARNING
    assert "class_row" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        "from psycopg import AsyncCursor\nasync def load(cursor: AsyncCursor[Version]) -> None: ...\n",
        "from psycopg import AsyncCursor\nfrom psycopg.rows import TupleRow\nasync def load(cursor: AsyncCursor[TupleRow]) -> None: ...\n",
        "from psycopg.rows import dict_row\nasync def load(conn) -> None:\n    async with conn.cursor(row_factory=dict_row) as cursor:\n        await cursor.execute('SELECT 1')\n",
        "from psycopg import AsyncCursor\nasync def load(cursor: 'AsyncCursor[dict[str, object]]') -> None: ...\n",
        "class AsyncCursor:\n    pass\nasync def load(cursor: AsyncCursor[dict[str, object]]) -> None: ...\n",
        "from psycopg import AsyncCursor\ndict = Mapping\nasync def load(cursor: AsyncCursor[dict[str, object]]) -> None: ...\n",
        "from psycopg import AsyncCursor\nasync def load(rows: dict[str, AsyncCursor[Version]]) -> None: ...\n",
    ],
)
def test_typed_or_local_cursors_are_left_alone(source: str) -> None:
    assert _lines(source) == []


def test_tests_are_excluded() -> None:
    source = "from psycopg import AsyncCursor\nasync def load(cursor: AsyncCursor[dict[str, object]]) -> None: ...\n"
    assert NoDictRowCursorBoundary().check(Path("tests/test_store.py"), source) == []


def test_suppression() -> None:
    source = (
        "from psycopg import AsyncCursor\n"
        "async def load(cursor: AsyncCursor[dict[str, object]]) -> None: ...  # sarj-noqa: SARJ756 -- generic dump\n"
    )
    assert _lines(source) == []
