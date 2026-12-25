from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_connection_execute import PreferConnectionExecute


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_HEAD: Final = "from psycopg import AsyncConnection, Connection\nfrom psycopg_pool import AsyncConnectionPool\n\n\n"
_QUERY: Final = '"DELETE FROM run WHERE id = %s", (run_id,)'
_ONE_LINE: Final = (
    _HEAD
    + "async def finish(pool: AsyncConnectionPool, run_id: str) -> None:\n"
    + "    async with pool.connection() as conn, conn.cursor() as cursor:\n"
    + f"        await cursor.execute({_QUERY})\n"
)
_ONE_LINE_FIXED: Final = _ONE_LINE.replace(", conn.cursor() as cursor", "").replace("cursor.execute", "conn.execute")
_NESTED: Final = (
    _HEAD
    + "async def finish(conn: AsyncConnection, run_id: str) -> None:\n"
    + "    async with conn.cursor() as cursor:\n"
    + f"        await cursor.execute({_QUERY})\n"
)

_NESTED_FIXED: Final = _NESTED.replace("    async with conn.cursor() as cursor:\n    ", "").replace(
    "cursor.execute", "conn.execute"
)


def _analyze(root: Path, source: str) -> list[Diagnostic]:
    target = root / "store.py"
    target.write_text(source, encoding="utf-8", newline="")
    return analyze([PreferConnectionExecute.id], [target])


def test_documented_examples() -> None:
    assert verify_native_rule(PreferConnectionExecute, analyze) == 2


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(_ONE_LINE, _ONE_LINE_FIXED, id="one-line"),
        pytest.param(_NESTED, _NESTED_FIXED, id="only-item"),
        pytest.param(_NESTED.replace("\n", "\r\n"), _NESTED_FIXED.replace("\n", "\r\n"), id="only-item-crlf"),
        pytest.param(
            _NESTED.replace("async ", "").replace("await ", "").replace("conn: AsyncConnection", "conn: Connection"),
            _NESTED_FIXED.replace("async ", "")
            .replace("await ", "")
            .replace("conn: AsyncConnection", "conn: Connection"),
            id="only-item-synchronous",
        ),
        pytest.param(
            _NESTED.replace(_QUERY, "\n            " + _QUERY.replace(", ", ",\n            ") + ",\n        "),
            _NESTED_FIXED.replace(_QUERY, "\n        " + _QUERY.replace(", ", ",\n        ") + ",\n    "),
            id="only-item-over-several-lines",
        ),
        pytest.param(
            _NESTED + "    async with conn.cursor() as cursor:\n        return await cursor.fetchone()\n",
            _NESTED_FIXED + "    async with conn.cursor() as cursor:\n        return await cursor.fetchone()\n",
            id="name-bound-again-by-a-later-block",
        ),
        pytest.param(_ONE_LINE.replace("\n", "\r\n"), _ONE_LINE_FIXED.replace("\n", "\r\n"), id="crlf"),
        pytest.param(
            _ONE_LINE.replace(
                "pool.connection() as conn, conn.cursor() as cursor:",
                "(\n        pool.connection() as conn,\n        conn.cursor() as cursor,\n    ):",
            ),
            _ONE_LINE_FIXED,
            id="parenthesized",
        ),
        pytest.param(
            _ONE_LINE.replace("pool.connection() as conn", "pool.connection() as conn, conn.transaction()"),
            _ONE_LINE_FIXED.replace("pool.connection() as conn", "pool.connection() as conn, conn.transaction()"),
            id="three-items",
        ),
        pytest.param(
            _ONE_LINE.replace("pool.connection()", "pool.connection(\n        timeout=1.0\n    )"),
            _ONE_LINE_FIXED.replace("pool.connection()", "pool.connection(\n        timeout=1.0\n    )"),
            id="multiline-item",
        ),
        pytest.param(
            _ONE_LINE.replace("(run_id,)", "(run_id,), prepare=False") + '        print("نعم")\n',
            _ONE_LINE_FIXED.replace("(run_id,)", "(run_id,), prepare=False") + '        print("نعم")\n',
            id="prepare-and-a-later-statement",
        ),
        pytest.param(
            _ONE_LINE.replace(_QUERY, "\"DELETE FROM run WHERE note = 'نعم'\", params=None"),
            _ONE_LINE_FIXED.replace(_QUERY, "\"DELETE FROM run WHERE note = 'نعم'\", params=None"),
            id="non-ascii-query",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str) -> None:\n"
            + "    with lock, conn.cursor() as cursor:\n"
            + f"        cursor.execute({_QUERY})\n",
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str) -> None:\n"
            + "    with lock:\n"
            + f"        conn.execute({_QUERY})\n",
            id="synchronous",
        ),
        pytest.param(
            _HEAD
            + "class Store:\n"
            + "    def __init__(self, conn: AsyncConnection, lock) -> None:\n"
            + "        self.conn = conn\n"
            + "        self.lock = lock\n\n"
            + "    async def finish(self, run_id: str) -> None:\n"
            + "        async with self.lock, self.conn.cursor() as cursor:\n"
            + f"            await cursor.execute({_QUERY})\n",
            _HEAD
            + "class Store:\n"
            + "    def __init__(self, conn: AsyncConnection, lock) -> None:\n"
            + "        self.conn = conn\n"
            + "        self.lock = lock\n\n"
            + "    async def finish(self, run_id: str) -> None:\n"
            + "        async with self.lock:\n"
            + f"            await self.conn.execute({_QUERY})\n",
            id="connection-held-by-the-object",
        ),
    ],
)
def test_moves_the_statement_to_the_connection(tmp_path: Path, before: str, after: str) -> None:
    [finding] = _analyze(tmp_path, before)
    assert (finding.code, finding.severity) == ("SARJ812", Severity.WARNING)
    assert apply_fixes(before, finding.fixes) == after
    assert _analyze(tmp_path, after) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_NESTED.replace("cursor:\n", "cursor:\n        # one trip\n"), id="only-item-with-a-comment"),
        pytest.param(
            _NESTED.replace(_QUERY, "\n            " + _QUERY.replace(", ", ",\n\n            ") + ",\n        "),
            id="only-item-with-a-blank-line",
        ),
        pytest.param(_ONE_LINE.replace("cursor:\n", "cursor:  # one trip\n"), id="comment-in-the-header"),
        pytest.param(
            _ONE_LINE.replace(
                "pool.connection() as conn, conn.cursor() as cursor:",
                "(\n        pool.connection() as conn,\n        # one trip\n        conn.cursor() as cursor,\n    ):",
            ),
            id="comment-between-items",
        ),
        pytest.param(
            _ONE_LINE.replace("as conn, conn.cursor()", "as conn, \\\n        conn.cursor()"), id="line-continuation"
        ),
        pytest.param(
            _NESTED + "        # the lock is taken\n    await conn.commit()\n", id="comment-below-an-only-item"
        ),
        pytest.param(
            _ONE_LINE.replace("pool.connection() as conn,", "(pool.connection()) as conn,"),
            id="parenthesized-kept-item",
        ),
    ],
)
def test_reports_without_a_fix(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_ONE_LINE_FIXED, id="already-on-the-connection"),
        pytest.param(_ONE_LINE + "        return cursor.rowcount\n", id="row-count-read"),
        pytest.param(_ONE_LINE + "    print(cursor.statusmessage)\n", id="read-after-the-block"),
        pytest.param(
            _NESTED + "    async with conn.cursor() as other:\n        return cursor.rowcount, other\n",
            id="read-inside-a-block-that-binds-another-name",
        ),
        pytest.param(
            _NESTED + "    async with cursor.copy('COPY run TO STDOUT') as cursor:\n        pass\n",
            id="read-by-the-item-that-binds-the-name-again",
        ),
        pytest.param(_ONE_LINE.replace("await cursor", "rows = await cursor"), id="result-kept"),
        pytest.param(_NESTED + "        await conn.commit()\n", id="only-item-with-a-second-statement"),
        pytest.param(
            _NESTED.replace(_QUERY, '"""\n            DELETE FROM run\n            """'),
            id="only-item-with-sql-over-lines",
        ),
        pytest.param(_ONE_LINE.replace("await cursor", "return await cursor"), id="result-returned"),
        pytest.param(_ONE_LINE + f"        await cursor.execute({_QUERY})\n", id="two-statements"),
        pytest.param(_ONE_LINE.replace("cursor.execute(", "cursor.executemany("), id="executemany"),
        pytest.param(_ONE_LINE.replace("conn.cursor()", 'conn.cursor("run")'), id="named-cursor"),
        pytest.param(_ONE_LINE.replace("conn.cursor()", "conn.cursor(row_factory=None)"), id="row-factory"),
        pytest.param(_ONE_LINE.replace("conn.cursor()", "conn.cursor(binary=True)"), id="binary-cursor"),
        pytest.param(_ONE_LINE.replace("(run_id,))", "(run_id,), binary=True)"), id="binary-execute"),
        pytest.param(_ONE_LINE.replace(f"({_QUERY})", "(*arguments)"), id="starred-arguments"),
        pytest.param(_ONE_LINE.replace(f"({_QUERY})", "(**arguments)"), id="no-positional-query"),
        pytest.param(
            _ONE_LINE.replace("        await", "        for _ in range(2):\n            await"), id="execute-in-a-loop"
        ),
        pytest.param(
            _ONE_LINE.replace("        await", "        conn = other\n        await"), id="connection-rebound"
        ),
        pytest.param(
            _HEAD
            + "def outer(conn: Connection, lock, run_id: str, cursor) -> None:\n"
            + "    def finish() -> None:\n        nonlocal cursor\n        with lock, conn.cursor() as cursor:\n"
            + f"            cursor.execute({_QUERY})\n",
            id="cursor-declared-nonlocal",
        ),
        pytest.param(
            _ONE_LINE + "        callbacks.append(lambda: cursor)\n", id="cursor-captured-by-a-nested-function"
        ),
        pytest.param(
            _ONE_LINE.replace("    async with pool.connection() as conn, conn.cursor() as cursor:", "").replace(
                "        await cursor.execute",
                "    async with pool.connection() as conn:\n        cursor = conn.cursor()\n        await cursor.execute",
            ),
            id="cursor-not-bound-by-with",
        ),
        pytest.param(
            _ONE_LINE.replace("conn.cursor() as cursor", "conn.cursor() as cursor, cursor.copy('COPY run TO STDOUT')"),
            id="cursor-not-the-last-item",
        ),
        pytest.param(_NESTED.replace("conn: AsyncConnection", "conn"), id="connection-of-unknown-type"),
        pytest.param(
            "import sqlite3\n\n\ndef finish(conn: sqlite3.Connection, lock, run_id: str) -> None:\n"
            "    with lock, conn.cursor() as cursor:\n"
            f"        cursor.execute({_QUERY})\n",
            id="another-driver",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str) -> None:\n"
            + "    with lock, conn.cursor() as cursor:\n"
            + f"        await_later(cursor.execute({_QUERY}))\n",
            id="execute-passed-on",
        ),
        pytest.param(
            _ONE_LINE.replace("        await cursor.execute", "        cursor.execute"), id="not-awaited-in-async-with"
        ),
        pytest.param(
            _NESTED.replace("    async with", "    async with conn.cursor() as cursor:\n        async with").replace(
                "        await cursor.execute", "            await cursor.execute"
            )
            + "        return cursor.rowcount\n",
            id="read-in-an-enclosing-block-that-binds-the-name",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            f"        other.execute({_QUERY})\n",
            id="execute-on-another-object",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            "        cursor.execute()\n",
            id="no-query",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            f"        cursor.execute({_QUERY}, None)\n",
            id="three-positional-arguments",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            f"        global cursor\n        cursor.execute({_QUERY})\n",
            id="cursor-declared-global",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            f"        try:\n            pass\n        except OSError as conn:\n            pass\n        cursor.execute({_QUERY})\n",
            id="connection-bound-by-except",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            f"        import os as conn\n        cursor.execute({_QUERY})\n",
            id="connection-bound-by-import",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            f"        match other:\n            case conn:\n                pass\n        cursor.execute({_QUERY})\n",
            id="connection-bound-by-match",
        ),
        pytest.param(
            _HEAD
            + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
            f"        def conn() -> None: ...\n        cursor.execute({_QUERY})\n",
            id="connection-bound-by-def",
        ),
    ],
)
def test_keeps_cursors_that_do_more(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_exact_suppression_is_honoured(tmp_path: Path) -> None:
    suppressed = _NESTED.replace("cursor:\n", "cursor:  # sarj-noqa: SARJ812 -- driver comparison keeps the cursor\n")
    assert _analyze(tmp_path, suppressed) == []


@pytest.mark.parametrize(
    "binding",
    [
        "del conn",
        "import conn.driver",
        "class conn: ...",
        "async def conn() -> None: ...",
        "global conn",
        "match other:\n            case [*conn]:\n                pass",
        "match other:\n            case {**conn}:\n                pass",
    ],
)
def test_keeps_the_cursor_when_the_connection_name_is_bound_again(tmp_path: Path, binding: str) -> None:
    source = (
        _HEAD
        + "def finish(conn: Connection, lock, run_id: str, other) -> None:\n    with lock, conn.cursor() as cursor:\n"
        + f"        {binding}\n        cursor.execute({_QUERY})\n"
    )
    assert _analyze(tmp_path, source) == []


def test_reports_only_the_proven_connection(tmp_path: Path) -> None:
    unknown = (
        "\n\nasync def other(conn, run_id: str) -> None:\n    async with conn.cursor() as cursor:\n"
        f"        await cursor.execute({_QUERY})\n"
    )
    [finding] = _analyze(tmp_path, _NESTED + unknown)
    assert finding.line == _NESTED.count("\n") - 1
