from pathlib import Path
from textwrap import indent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_single_psycopg_cursor import PreferSinglePsycopgCursor


P = Path("app/store.py")
_IMPORTS = "from psycopg import AsyncConnection\nfrom psycopg.rows import dict_row, tuple_row\n"
_FIRST = """\
async with conn.cursor() as cursor:
    await cursor.execute("SELECT id FROM item")
    items = await cursor.fetchall()
"""
_SECOND = """\
async with conn.cursor() as cursor:
    await cursor.execute("SELECT id FROM owner")
    owners = await cursor.fetchall()
"""
_PAIR = _FIRST + _SECOND


def _function(body: str) -> str:
    return _IMPORTS + "async def load(conn: AsyncConnection, other: AsyncConnection):\n" + indent(body, "    ")


def test_documented_examples() -> None:
    verify_native_rule(PreferSinglePsycopgCursor, analyze)


def test_drained_cursor_scopes_in_injected_store_warn_once() -> None:
    source = """\
from psycopg_pool import AsyncConnectionPool
class Store:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool
    async def load(self):
        async with self.pool.connection() as conn:
""" + indent(_PAIR + _FIRST, "            ")
    [finding] = PreferSinglePsycopgCursor().check(P, source)
    assert finding.code == "SARJ561"
    assert finding.line == 10
    assert finding.severity == Severity.ERROR


def test_matching_builtin_row_factories() -> None:
    source = _function(_PAIR.replace("conn.cursor()", "conn.cursor(row_factory=dict_row)"))
    [finding] = PreferSinglePsycopgCursor().check(P, source)
    assert finding.line == 7


def test_class_row_factories_with_different_models() -> None:
    first = _FIRST.replace("cursor()", "cursor(row_factory=class_row(Item))")
    second = _SECOND.replace("cursor()", "cursor(row_factory=class_row(Owner))")
    source = "from psycopg.rows import class_row\nclass Item: ...\nclass Owner: ...\n" + _function(first + second)
    assert PreferSinglePsycopgCursor().check(P, source) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            _FIRST.replace("cursor()", "cursor(row_factory=dict_row)")
            + _SECOND.replace("cursor()", "cursor(row_factory=tuple_row)"),
            id="different-row-factories",
        ),
        pytest.param(_FIRST + _SECOND.replace("conn.cursor", "other.cursor"), id="different-connections"),
        pytest.param("async with conn.transaction():\n" + indent(_FIRST, "    ") + _SECOND, id="transaction-boundary"),
        pytest.param("for _ in range(2):\n" + indent(_PAIR, "    "), id="loop"),
        pytest.param("async def nested(conn: AsyncConnection):\n" + indent(_PAIR, "    "), id="nested-function"),
        pytest.param("if ready:\n" + indent(_FIRST, "    ") + "else:\n" + indent(_SECOND, "    "), id="if-else"),
        pytest.param(
            "match mode:\n    case 1:\n" + indent(_FIRST, "        ") + "    case _:\n" + indent(_SECOND, "        "),
            id="match",
        ),
        pytest.param(
            "try:\n" + indent(_FIRST, "    ") + "except RuntimeError:\n" + indent(_SECOND, "    "), id="try-except"
        ),
        pytest.param(
            """\
async with conn.cursor("reader") as reader:
    await reader.execute("SELECT id FROM item")
    async for row in reader:
        async with conn.cursor() as cursor:
            await cursor.execute("INSERT INTO owner (id) VALUES (%s)", (row[0],))
""",
            id="live-server-cursor",
        ),
        pytest.param(_FIRST + _SECOND.replace("conn.cursor()", 'conn.cursor("owner")'), id="named-cursor"),
        pytest.param("async with conn.pipeline():\n" + indent(_PAIR, "    "), id="pipeline"),
        pytest.param(_FIRST.replace("fetchall", "fetchone") + _SECOND, id="partial-result"),
        pytest.param(_FIRST.replace("FROM item", "FROM item; SELECT 1") + _SECOND, id="multiple-result-sets"),
        pytest.param(_FIRST.replace("id FROM item", "3 # 1; SELECT 1") + _SECOND, id="multiple-results-after-xor"),
        pytest.param(_FIRST.replace("items =", "cursor =") + _SECOND, id="cursor-target-rebound"),
        pytest.param(
            _FIRST + _SECOND.replace('"SELECT id FROM owner"', '"SELECT %s", (cursor.rowcount,)'),
            id="second-query-reads-initial-cursor",
        ),
    ],
)
def test_independent_or_unproven_cursor_scopes(body: str) -> None:
    assert PreferSinglePsycopgCursor().check(P, _function(body)) == []


def test_pool_checkout_rebinds_connection() -> None:
    source = (
        "from psycopg_pool import AsyncConnectionPool\n"
        "async def load(pool: AsyncConnectionPool):\n"
        "    async with pool.connection() as conn:\n"
        + indent(_FIRST, "        ")
        + "    async with pool.connection() as conn:\n"
        + indent(_SECOND, "        ")
    )
    assert PreferSinglePsycopgCursor().check(P, source) == []


def test_unknown_cursor_api() -> None:
    source = "async def load(conn):\n" + indent(_PAIR, "    ")
    assert PreferSinglePsycopgCursor().check(P, source) == []


def test_suppression_and_generated_sources() -> None:
    source = _function(_FIRST + _SECOND.replace("as cursor:", "as cursor:  # sarj-noqa: SARJ561 -- keep scopes"))
    rule = PreferSinglePsycopgCursor()
    assert rule.check(P, source) == []
    assert rule.check(P, "# Code generated. DO NOT EDIT.\n" + _function(_PAIR)) == []
    assert rule.check(P, "def (") == []
