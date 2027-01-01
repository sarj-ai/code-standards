from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.require_bounded_fetchall import RequireBoundedFetchall


_READ = "async def read(connection, value):\n    cursor = await connection.execute(QUERY, (value,))\n    return await cursor.fetchall()\n"


def _module_reading(query: str) -> str:
    return "".join(("QUERY = ", repr(query), "\n", _READ))


_STATIC_ITEM_READ = _module_reading("SELECT id FROM item")


def _count(source: str, path: str = "app/item_store.py") -> int:
    return len(RequireBoundedFetchall().check(Path(path), dedent(source)))


def _count_query(query: str) -> int:
    return _count(_module_reading(query))


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id, name FROM item",
        "SELECT id FROM item WHERE status = %s",
        "SELECT id FROM item WHERE id = %s OR name = %s",
        "SELECT id FROM item WHERE name = 'a' ORDER BY name",
        "SELECT status, count(*) FROM item GROUP BY status",
        "SELECT id FROM item WHERE owner_id > %s",
        "SELECT id FROM item WHERE status IN ('open', 'closed')",
        "SELECT id FROM item WHERE id NOT IN (%s)",
        "SELECT id FROM item LIMIT ALL",
        "SELECT id FROM item LIMIT  ALL",
        "SELECT id FROM item LIMIT NULL",
        "SELECT i.id, (SELECT count(*) FROM tag t WHERE t.item_id = i.id) AS tags FROM item i",
        "WITH recent AS (SELECT id FROM item WHERE id = %s) SELECT id FROM recent JOIN other ON TRUE",
        "SELECT payload #>> '{a,b}' AS value FROM item WHERE status = %s",
    ],
    ids=[
        "whole-table",
        "non-key-filter",
        "or-defeats-key",
        "literal-filter",
        "grouped",
        "range-on-key",
        "literal-in-list",
        "not-in-array",
        "limit-all",
        "limit-all-extra-space",
        "limit-null",
        "aggregate-in-subquery",
        "key-in-cte",
        "json-path-operator",
    ],
)
def test_unbounded_reads_report(query: str) -> None:
    assert _count_query(query) == 1


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM item LIMIT 10",
        "SELECT id FROM item ORDER BY id FETCH FIRST 10 ROWS ONLY",
        "WITH recent AS (SELECT id FROM item ORDER BY id LIMIT 5) SELECT id FROM recent",
        "SELECT id, (SELECT t FROM tag WHERE tag.item_id = item.id LIMIT 1) AS t FROM item LIMIT 3",
        "SELECT i.id, last.at FROM item i CROSS JOIN LATERAL (SELECT at FROM log WHERE item_id = i.id LIMIT 1) last",
        "SELECT id FROM item WHERE id = %s",
        "SELECT id FROM item WHERE id = ANY(%s)",
        "SELECT id FROM item WHERE id IN (%s, %s)",
        "SELECT id FROM item WHERE owner_id = %s AND status = %s",
        "SELECT id FROM item WHERE item.owner_uuid = %(owner)s",
        "SELECT id FROM item WHERE slug = %s",
        "SELECT id FROM item WHERE api_key = %s",
        "SELECT id FROM item WHERE name = ANY(%s)",
        "SELECT id FROM item WHERE name IN (%s)",
        "SELECT item.id FROM UNNEST(%s::uuid[]) AS wanted(id) JOIN item ON item.id = wanted.id",
        "SELECT id FROM jsonb_to_recordset(%s::jsonb) AS rows(id uuid)",
        "SELECT payload #>> '{a,b}' AS value FROM item WHERE id = %s",
        "SELECT payload #>> '{a,b}' AS value FROM item LIMIT 5",
        "SELECT count(*) FROM item",
        "SELECT now()",
        "UPDATE item SET name = %s WHERE status = %s RETURNING id",
        "WITH moved AS (DELETE FROM item WHERE status = %s RETURNING id) INSERT INTO log SELECT id FROM moved RETURNING id",
    ],
    ids=[
        "limit",
        "fetch-first",
        "limit-inside-cte",
        "limit-in-scalar-subquery",
        "limit-in-lateral",
        "unique-key",
        "id-any",
        "id-in",
        "key-suffix",
        "qualified-key-named-parameter",
        "slug",
        "key-suffix-key",
        "input-array-any",
        "input-list-in",
        "unnest-input",
        "recordset-input",
        "json-path-then-key",
        "json-path-then-limit",
        "aggregate",
        "no-from",
        "update",
        "cte-write",
    ],
)
def test_bounded_reads_pass(query: str) -> None:
    assert _count_query(query) == 0


def test_a_limit_of_zero_bounds_the_read() -> None:
    assert _count_query("SELECT id FROM item LIMIT 0") == 0


def test_comment_and_literal_text_is_not_sql_structure() -> None:
    assert _count_query("SELECT id FROM item WHERE note = 'limit 5' -- LIMIT 5") == 1
    assert _count_query("SELECT id FROM item /* WHERE id = %s */") == 1


def test_a_chained_execute_resolves_the_module_constant() -> None:
    source = """
        QUERY = "SELECT id FROM item"
        async def read(connection):
            return await (await connection.execute(QUERY)).fetchall()
    """
    assert _count(source) == 1


def test_a_cursor_execute_then_fetchall_resolves() -> None:
    source = """
        async def read(connection):
            async with connection.cursor() as cursor:
                await cursor.execute("SELECT id FROM item")
                return await cursor.fetchall()
    """
    assert _count(source) == 1


def test_the_latest_execute_before_the_fetch_wins() -> None:
    source = """
        async def read(connection):
            cursor = await connection.execute("SELECT id FROM item")
            cursor = await connection.execute("SELECT id FROM item WHERE id = %s", (1,))
            return await cursor.fetchall()
    """
    assert _count(source) == 0


@pytest.mark.parametrize(
    "rebind_and_fetch",
    [
        "cursor = other\n    return await cursor.fetchall()",
        "cursor: Cursor = other\n    return await cursor.fetchall()",
        "cursor, _ = other\n    return await cursor.fetchall()",
        "cursor = other; return await cursor.fetchall()",
    ],
    ids=["assignment", "annotated", "unpacking", "same-line"],
)
def test_rebinding_the_cursor_discards_the_previous_execute(rebind_and_fetch: str) -> None:
    source = """
        async def read(connection, other):
            cursor = await connection.execute("SELECT id FROM item")
            REBIND_AND_FETCH
    """
    assert _count(dedent(source).replace("REBIND_AND_FETCH", rebind_and_fetch)) == 0


def test_static_concatenation_is_analyzed() -> None:
    source = """
        async def read(connection):
            cursor = await connection.execute("SELECT id FROM item" + f" ORDER BY id")
            return await cursor.fetchall()
    """
    assert _count(source) == 1


def test_composed_sql_is_read_through_its_literal() -> None:
    source = """
        from psycopg.sql import SQL
        async def read(connection):
            cursor = await connection.execute(SQL("SELECT id FROM item"))
            return await cursor.fetchall()
    """
    assert _count(source) == 1


def test_a_local_name_resolves_to_its_latest_assignment() -> None:
    source = """
        async def read(connection):
            query = "SELECT id FROM item"
            query = "SELECT id FROM item LIMIT 5"
            cursor = await connection.execute(query)
            return await cursor.fetchall()
    """
    assert _count(source) == 0


@pytest.mark.parametrize(
    "source",
    [
        'async def read(connection, table):\n    cursor = await connection.execute(f"SELECT id FROM {table}")\n    return await cursor.fetchall()\n',
        'async def read(connection, tail):\n    cursor = await connection.execute("SELECT id FROM item" + f"{tail}")\n    return await cursor.fetchall()\n',
        'async def read(connection, extra):\n    cursor = await connection.execute("SELECT id FROM item {}".format(extra))\n    return await cursor.fetchall()\n',
        'async def read(connection, extra):\n    cursor = await connection.execute("SELECT id FROM item %s" % extra)\n    return await cursor.fetchall()\n',
        "async def read(connection, query):\n    cursor = await connection.execute(query)\n    return await cursor.fetchall()\n",
        "async def read(connection):\n    cursor = await connection.execute(build_query())\n    return await cursor.fetchall()\n",
        "async def read(connection, cursor):\n    return await cursor.fetchall()\n",
        "async def read(connection):\n    return connection.fetchall(1)\n",
    ],
    ids=[
        "f-string",
        "concatenated-f-string",
        "format-template",
        "percent-format",
        "parameter",
        "call",
        "unresolved-cursor",
        "fetchall-with-argument",
    ],
)
def test_dynamic_or_unresolved_sql_abstains(source: str) -> None:
    assert _count(source) == 0


@pytest.mark.parametrize("path", ["tests/test_item_store.py", "app/conftest.py", "app/item_test.py"])
def test_test_modules_are_excluded(path: str) -> None:
    assert _count(_STATIC_ITEM_READ, path) == 0


def test_one_diagnostic_per_unbounded_call_in_source_order() -> None:
    source = """
        async def first(connection):
            cursor = await connection.execute("SELECT id FROM item")
            return await cursor.fetchall()
        async def second(connection):
            cursor = await connection.execute("SELECT id FROM other WHERE id = %s", (1,))
            return await cursor.fetchall()
        async def third(connection):
            cursor = await connection.execute("SELECT id FROM third")
            return await cursor.fetchall()
    """
    lines = [d.line for d in RequireBoundedFetchall().check(Path("app/item_store.py"), dedent(source))]
    assert lines == [4, 10]


def test_the_finding_is_a_warning() -> None:
    (diagnostic,) = RequireBoundedFetchall().check(Path("app/item_store.py"), _STATIC_ITEM_READ)
    assert diagnostic.severity.value == "warning"
    assert diagnostic.code == "SARJ800"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            """
            async def read(connection):
                cursor = await connection.execute("SELECT id FROM item WHERE id = %s", (1,))
                async def helper(other):
                    cursor = await other.execute("SELECT id FROM big")
                    return cursor
                return await cursor.fetchall()
            """,
            0,
            id="nested-function-cursor-does-not-leak",
        ),
        pytest.param(
            """
            async def read(connection):
                sql = build()
                def other():
                    sql = "SELECT id FROM big"
                    return sql
                cursor = await connection.execute(sql)
                return await cursor.fetchall()
            """,
            0,
            id="nested-function-assignment-does-not-leak",
        ),
        pytest.param(
            """
            async def read(connection, n):
                sql = "SELECT id FROM item"
                if n:
                    sql += " LIMIT 10"
                cursor = await connection.execute(sql)
                return await cursor.fetchall()
            """,
            0,
            id="augmented-assignment-abstains",
        ),
        pytest.param(
            """
            QUERY = "SELECT id FROM item"
            async def read(connection, QUERY):
                cursor = await connection.execute(QUERY)
                return await cursor.fetchall()
            """,
            0,
            id="parameter-shadows-module-constant",
        ),
        pytest.param(
            """
            QUERY = "SELECT id FROM item"
            async def read(connection, queries):
                for QUERY in queries:
                    cursor = await connection.execute(QUERY)
                    await cursor.fetchall()
            """,
            0,
            id="loop-target-shadows-module-constant",
        ),
        pytest.param(
            """
            from queries import QUERY
            async def read(connection):
                cursor = await connection.execute(QUERY)
                return await cursor.fetchall()
            """,
            0,
            id="imported-name-abstains",
        ),
        pytest.param(
            """
            sql = "SELECT id FROM item LIMIT 5"
            async def read(connection):
                cursor = await connection.execute(sql)
                sql = "SELECT id FROM big"
                return await cursor.fetchall()
            """,
            0,
            id="later-local-rebinding-abstains",
        ),
        pytest.param(
            """
            from typing import Final
            QUERY: Final = "SELECT id FROM item"
            async def read(connection):
                cursor = await connection.execute(QUERY)
                return await cursor.fetchall()
            """,
            1,
            id="annotated-module-constant",
        ),
        pytest.param(
            """
            QUERY = "SELECT id FROM item"
            ALIAS = QUERY
            async def read(connection):
                cursor = await connection.execute(ALIAS)
                return await cursor.fetchall()
            """,
            1,
            id="constant-alias",
        ),
        pytest.param(
            """
            A = B
            B = A
            async def read(connection):
                cursor = await connection.execute(A)
                return await cursor.fetchall()
            """,
            0,
            id="name-cycle-abstains",
        ),
        pytest.param(
            """
            def read(connection):
                return connection.execute("SELECT id FROM item").fetchall()
            """,
            1,
            id="synchronous-chained-execute",
        ),
        pytest.param(
            """
            async def read(connection):
                cursor = await connection.execute(query="SELECT id FROM item")
                return await cursor.fetchall()
            """,
            1,
            id="query-keyword",
        ),
        pytest.param(
            """
            cursor = connection.execute("SELECT id FROM item")
            rows = cursor.fetchall()
            """,
            1,
            id="module-level-read",
        ),
    ],
)
def test_name_and_scope_resolution(source: str, expected: int) -> None:
    assert _count(source) == expected


def test_a_statement_over_the_size_cap_abstains() -> None:
    padding = "x" * 60_000
    assert _count_query("SELECT id FROM item WHERE name = 'PADDING'".replace("PADDING", padding)) == 0


def test_generated_modules_are_excluded() -> None:
    source = "# Code generated by a tool. DO NOT EDIT.\n" + _STATIC_ITEM_READ
    assert _count(source, "app/item_store.py") == 0


@pytest.mark.parametrize(
    ("helper", "query", "expected"),
    [
        ("fetch_all", "SELECT id FROM item", 1),
        ("fetch_all", "SELECT id FROM item LIMIT 100", 0),
        ("fetch_all", "SELECT id FROM item WHERE {clause:q}", 0),
        ("fetch_one", "SELECT id FROM item", 0),
    ],
    ids=["whole-table", "limited", "dynamic", "one-row"],
)
def test_reads_through_an_imported_helper(tmp_path: Path, helper: str, query: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    shared = package / "database.py"
    shared.write_text(
        "".join(
            f"async def {name}(pool, row, query):\n"
            "    async with pool.connection() as connection:\n"
            f"        return await (await connection.execute(query)).{method}()\n"
            for name, method in (("fetch_one", "fetchone"), ("fetch_all", "fetchall"))
        )
    )
    store = package / "item_store.py"
    store.write_text(
        "from app.database import fetch_all, fetch_one\n"
        "async def read(pool, clause):\n"
        f'    return await {helper}(pool, Row, t"{query}")\n'
    )
    findings = analyze([RequireBoundedFetchall.id], [shared, store], root=tmp_path)
    assert [finding.path for finding in findings] == [store] * expected
