from pathlib import Path
from textwrap import dedent, indent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import check_source
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules.no_psycopg_execution_in_loop import NoPsycopgExecutionInLoop


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


P = Path("app/store.py")


@pytest.mark.parametrize("receiver", ["connection", "alias"])
@pytest.mark.parametrize("statement", ["DELETE FROM item WHERE id = %s", "SELECT id FROM item WHERE id = %s"])
def test_connection_execution_and_local_preparation(receiver: str, statement: str) -> None:
    source = (
        "from psycopg import AsyncConnection as NativeConnection\n"
        "async def save(connection: NativeConnection, rows):\n"
        "    alias = connection\n"
        "    for row in rows:\n"
        "        identifier = row.id\n"
        f"        await {receiver}.execute({statement!r}, (identifier,))\n"
    )
    [finding] = NoPsycopgExecutionInLoop().check(P, source)
    assert finding.code == "SARJ560"
    assert finding.line == 6


@pytest.mark.parametrize("loop", ["for row in rows:", "async for row in rows:"])
def test_injected_pool_cursor_execution(loop: str) -> None:
    source = (
        "from psycopg_pool import AsyncConnectionPool\n"
        "class Store:\n"
        "    def __init__(self, pool: AsyncConnectionPool): self.pool = pool\n"
        "    async def save(self, rows):\n"
        "        async with self.pool.connection() as connection:\n"
        "            LOOP\n"
        "                async with connection.cursor() as cursor:\n"
        "                    await cursor.execute('DELETE FROM item WHERE id = %s', (row.id,))\n"
    ).replace("LOOP", loop)
    assert len(NoPsycopgExecutionInLoop().check(P, source)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "return [await connection.execute(query, (row,)) for row in rows]",
        "return {row: await connection.execute(query, (row,)) for row in rows}",
        "return (connection.execute(query, (row,)) for row in rows)",
    ],
)
def test_comprehension_execution_is_not_a_bulk_query(body: str) -> None:
    source = (
        f"from psycopg import AsyncConnection\nasync def load(connection: AsyncConnection, query, rows):\n    {body}\n"
    )
    assert len(NoPsycopgExecutionInLoop().check(P, source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "async def save(client, rows):\n    for row in rows:\n        await client.execute(query, row)\n",
        "from psycopg import AsyncConnection\nasync def save(connection: AsyncConnection, rows):\n    values = [(row.id,) for row in rows]\n    await connection.execute(query, values)\n",
        "from psycopg import AsyncConnection\nasync def save(connection: AsyncConnection, rows):\n    for connection in rows:\n        await connection.execute(query)\n",
        "from psycopg import AsyncConnection\nasync def save(connection: AsyncConnection, rows):\n    for row in rows:\n        async def deferred():\n            await connection.execute(query)\n",
        "from psycopg import AsyncConnection\nasync def save(connection: AsyncConnection, rows):\n    for row in rows:\n        pass\n    await connection.execute(query)\n",
        "from psycopg import AsyncCursor\nasync def save(cursor: AsyncCursor, batches):\n    for batch in batches:\n        await cursor.executemany('DELETE FROM item WHERE id = %s', batch)\n",
    ],
)
def test_in_memory_loops_unknown_receivers_and_deferred_work_remain_valid(source: str) -> None:
    assert NoPsycopgExecutionInLoop().check(P, source) == []


def test_preparation_loop_does_not_build_static_cursor_provenance() -> None:
    context = PythonFileContext(
        P,
        "from psycopg import AsyncConnection\n"
        "async def remove(connection: AsyncConnection, rows):\n"
        "    identifiers = []\n"
        "    for row in rows:\n"
        "        identifiers.append(row.id)\n"
        "    await connection.execute('DELETE FROM item WHERE id = ANY(%s)', (identifiers,))\n",
    )

    assert NoPsycopgExecutionInLoop().check_context(context) == []
    assert "static_resource_provenance" not in vars(context)


def test_specific_executemany_rule_owns_its_existing_diagnostic() -> None:
    source = "from psycopg import AsyncCursor\nasync def save(cursor: AsyncCursor, rows):\n    for row in rows:\n        await cursor.execute('DELETE FROM item WHERE id = %s', (row,))\n"
    [finding] = check_source([NoPsycopgExecutionInLoop()], P, source)
    assert finding.code == "SARJ560"
    assert "executemany" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "for statement in statements:\n    await connection.execute(statement, parameters)",
        "for statement in statements:\n    await connection.execute(query=statement)",
        "for rows in batched(items, 500):\n    await connection.execute(insert_sql, rows)",
        "for batch in batches:\n    await connection.execute(insert_sql, batch)",
        "async for page in iter_pages(items):\n    await connection.execute(insert_sql, page)",
        "for key in sorted(keys):\n    await connection.execute('SELECT pg_advisory_xact_lock(%s)', (key,))",
    ],
    ids=["statement-tuple", "keyword-query", "batched", "named-chunks", "async-pages", "advisory-lock"],
)
def test_general_diagnostic_abstains_for_statement_chunk_and_lock_loops(body: str) -> None:
    source = (
        "from psycopg import AsyncConnection\n"
        "async def work(connection: AsyncConnection, items):\n" + indent(body, "    ") + "\n"
    )

    assert NoPsycopgExecutionInLoop().check(P, source) == []


@pytest.mark.parametrize(
    "body",
    [
        "for row in rows:\n    await connection.execute('SELECT id FROM item WHERE id = %s', (row.id,))",
        "for batch_id in batch_ids:\n    await connection.execute(query, (batch_id,))",
        "for row in rows:\n    await connection.execute(\"SELECT 'pg_advisory_lock(1)' FROM item WHERE id = %s\", (row,))",
        "return [await connection.execute(statement) for statement in statements]",
        "for row in rows:\n    for batch in await connection.execute(query, (row,)):\n        log(batch)",
    ],
    ids=["per-row-query", "batch-is-entity", "advisory-string", "comprehension", "inner-loop-header"],
)
def test_general_diagnostic_preserves_per_row_and_comprehension_findings(body: str) -> None:
    source = (
        "from psycopg import AsyncConnection\n"
        "async def work(connection: AsyncConnection, rows):\n" + indent(body, "    ") + "\n"
    )

    [finding] = NoPsycopgExecutionInLoop().check(P, source)

    assert "executes a Psycopg operation per iteration" in finding.message


def test_suppression_generated_code_and_malformed_input() -> None:
    source = "from psycopg import AsyncConnection\nasync def save(connection: AsyncConnection, rows):\n    for row in rows:\n        await connection.execute(query)  # sarj-noqa: SARJ560 -- intentionally serialized row effects\n"
    assert NoPsycopgExecutionInLoop().check(P, source) == []
    assert NoPsycopgExecutionInLoop().check(P, "# Code generated. DO NOT EDIT.\n" + source) == []
    assert NoPsycopgExecutionInLoop().check(P, "async def (") == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("[await connection.execute(query) for _ in ()]", 0),
        ("[await connection.execute(query) for _ in (0,)]", 0),
        ("{row: await connection.execute(query) for row in ()}", 0),
        ("[row for row in (0,) if await connection.execute(query)]", 0),
        ("[value for _ in (0,) for value in await connection.execute(query)]", 0),
        ("[await connection.execute(query) for _ in () for row in rows]", 0),
        ("[await connection.execute(query) for _ in (0, 1)]", 1),
        ("[value for _ in (0, 1) for value in await connection.execute(query)]", 1),
        ("[await connection.execute(query) for row in rows for _ in (0,)]", 1),
        ("[row for row in rows if await connection.execute(query)]", 1),
        ("[value for row in rows for value in await connection.execute(query)]", 1),
        ("[[await connection.execute(query) for _ in (0,)] for row in rows]", 1),
    ],
)
def test_comprehension_repetition_follows_evaluation_cardinality(body: str, expected: int) -> None:
    source = f"from psycopg import AsyncConnection\nasync def load(connection: AsyncConnection, query, rows):\n    return {body}\n"
    assert len(NoPsycopgExecutionInLoop().check(P, source)) == expected


def _executemany_findings(
    body: str, *, annotation: str = "AsyncCursor", imports: str = "from psycopg import AsyncCursor"
) -> list[Diagnostic]:
    findings = NoPsycopgExecutionInLoop().check(
        Path("app/user_store.py"),
        imports + f"\nasync def save(cursor: {annotation}, rows):\n" + indent(dedent(body), "    "),
    )
    return [finding for finding in findings if "executemany" in finding.message]


def test_flags_invariant_parameterized_execute_loop() -> None:
    [finding] = _executemany_findings(
        '    for row in rows:\n        await cursor.execute("INSERT INTO users (id) VALUES (%s)", (row.id,))\n'
    )
    assert finding.code == "SARJ560"
    assert "executemany" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        '    for row in rows:\n        await cursor.execute("UPDATE users SET name=%s WHERE id=%s RETURNING id", (row.name, row.id))\n',
        '    for row in rows:\n        await cursor.execute("SELECT id FROM users WHERE id=%s", (row.id,))\n',
        '    for row in rows:\n        await cursor.execute(f"UPDATE {row.table} SET id=%s", (row.id,))\n',
        "    for row in rows:\n        await cursor.execute(row.sql, (row.id,))\n",
        '    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (fixed,))\n',
        '    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n        await cursor.fetchone()\n',
        '    for row in rows:\n        async with conn.transaction():\n            await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n',
        '    for row in rows:\n        try:\n            await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n        except Conflict:\n            continue\n',
        '    async for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n',
        '    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,), prepare=False)\n',
        '    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n        break\n',
    ],
)
def test_preserves_result_consumption_row_transactions_and_dynamic_queries(body: str) -> None:
    assert _executemany_findings(body) == []


def test_unproven_driver_is_excluded() -> None:
    assert (
        _executemany_findings(
            '    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n',
            imports="from app import AsyncCursor",
        )
        == []
    )


def test_rebound_cursor_is_excluded() -> None:
    assert (
        _executemany_findings(
            '    cursor = other\n    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n'
        )
        == []
    )


def test_sync_cursor_and_import_alias() -> None:
    source = 'from psycopg import Cursor as DatabaseCursor\ndef save(cursor: DatabaseCursor, rows):\n    for row in rows:\n        cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n'
    assert len(NoPsycopgExecutionInLoop().check(Path("app/user_store.py"), source)) == 1


def test_execute_text_in_comments_is_not_sql() -> None:
    assert (
        _executemany_findings(
            '    for row in rows:\n        await cursor.execute("-- INSERT INTO users VALUES (%s)", (row.id,))\n'
        )
        == []
    )


def test_connection_execute_has_no_executemany_equivalent() -> None:
    assert (
        _executemany_findings(
            '    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n',
            annotation="AsyncConnection",
            imports="from psycopg import AsyncConnection",
        )
        == []
    )


def test_sql_composition_wrapper_preserves_a_static_statement() -> None:
    assert (
        len(
            _executemany_findings(
                '    for row in rows:\n        await cursor.execute(SQL("DELETE FROM users WHERE id=%s"), (row.id,))\n',
                imports="from psycopg import AsyncCursor\nfrom psycopg.sql import SQL",
            )
        )
        == 1
    )


def test_unrelated_sql_wrapper_is_not_recognized() -> None:
    assert (
        _executemany_findings(
            '    for row in rows:\n        await cursor.execute(SQL("DELETE FROM users WHERE id=%s"), (row.id,))\n',
            imports="from psycopg import AsyncCursor\nfrom app import SQL",
        )
        == []
    )


def test_named_bound_parameters_are_supported() -> None:
    assert (
        len(
            _executemany_findings(
                '    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%(id)s", {"id": row.id})\n'
            )
        )
        == 1
    )


def test_malformed_source_and_generated_source_are_excluded() -> None:
    rule = NoPsycopgExecutionInLoop()
    assert rule.check(Path("app/user_store.py"), "def save(:") == []
    assert (
        rule.check(
            Path("app/user_store.py"),
            "# @generated\n" + next(iter(NoPsycopgExecutionInLoop.public_examples().values())).focus_source,
        )
        == []
    )


def test_locally_shadowed_sql_wrapper_is_not_a_literal_query() -> None:
    assert (
        _executemany_findings(
            '    SQL = custom_wrapper\n    for row in rows:\n        await cursor.execute(SQL("DELETE FROM users WHERE id=%s"), (row.id,))\n',
            imports="from psycopg import AsyncCursor\nfrom psycopg.sql import SQL",
        )
        == []
    )


def test_mutated_driver_namespace_is_not_import_proof() -> None:
    assert (
        _executemany_findings(
            '    psycopg.AsyncCursor = CustomCursor\n    for row in rows:\n        await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n',
            annotation="psycopg.AsyncCursor",
            imports="import psycopg",
        )
        == []
    )


@pytest.mark.parametrize(
    "namespace",
    [
        "globals()['AsyncCursor'] = CustomCursor",
        "locals()['AsyncCursor'] = CustomCursor",
        "exec('AsyncCursor = CustomCursor')",
        "from app.custom_cursors import *",
    ],
    ids=["globals", "locals", "exec", "wildcard"],
)
def test_dynamic_driver_namespace_is_not_import_proof(namespace: str) -> None:
    assert (
        _executemany_findings(
            'for row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))',
            imports=f"from psycopg import AsyncCursor\n{namespace}",
        )
        == []
    )


@pytest.mark.parametrize(
    "body",
    [
        'for row in rows:\n    await cursor.execute("UPDATE users SET prior=%s WHERE id=%s", (cursor.rowcount, row.id))',
        'for row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\nreturn cursor.rowcount',
        'for row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\nreturn cursor.statusmessage',
        'for row in cursor:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))',
        'for row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\ninspect_cursor(cursor)',
        'alias = cursor\nfor row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\nreturn alias.rowcount',
        'for row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", lookup(cursor, row.id))',
    ],
    ids=["interleaved-state", "rowcount", "status", "iteration", "opaque-escape", "alias-escape", "nested-read"],
)
def test_preserves_observable_cursor_state_and_cursor_escapes(body: str) -> None:
    assert _executemany_findings(body) == []


def test_cursor_close_and_other_direct_writes_preserve_batch_candidate() -> None:
    assert (
        len(
            _executemany_findings(
                'await cursor.execute("DELETE FROM stale_users")\n'
                'for row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))\n'
                "await cursor.close()"
            )
        )
        == 1
    )


def test_shadowed_nested_cursor_state_does_not_escape_outer_cursor() -> None:
    assert (
        len(
            _executemany_findings(
                "def count(cursor):\n    return cursor.rowcount\n"
                'for row in rows:\n    await cursor.execute("DELETE FROM users WHERE id=%s", (row.id,))'
            )
        )
        == 1
    )


_SUITE_WRITES = (
    "from psycopg import AsyncConnection\n"
    "class _Suite:\n"
    "    def __init__(self, connection: AsyncConnection) -> None:\n"
    "        self.connection = connection\n"
    "    async def store(self, case) -> None:\n"
    "        await self.connection.execute('UPDATE suite_case SET result = %s WHERE id = %s', (case.result, case.id))\n"
    "    async def lock(self, key) -> None:\n"
    "        await self.connection.execute('SELECT pg_advisory_xact_lock(%s)', (key,))\n"
    "    async def store_many(self, ids) -> bool:\n"
    "        await self.connection.execute('UPDATE suite_case SET result = NULL WHERE id = ANY(%s)', (ids,))\n"
    "        return True\n"
)


@pytest.mark.parametrize(
    "body",
    [
        "suite = _Suite(connection)\n    for case in cases:\n        await suite.store(case)",
        "for case in cases:\n        await _Suite(connection).store(case)",
    ],
    ids=["local-instance", "constructed-receiver"],
)
def test_helper_that_executes_awaited_per_item(body: str) -> None:
    source = f"{_SUITE_WRITES}async def settle(connection: AsyncConnection, cases):\n    {body}\n"
    [finding] = NoPsycopgExecutionInLoop().check(P, source)
    assert finding.line == source.count("\n")
    assert "`store`" in finding.message


_SELF_AND_MODULE_HELPERS = (
    "    async def settle(self, cases) -> None:\n"
    "        for case in cases:\n"
    "            await self.store(case)\n"
    "async def write(connection: AsyncConnection, row) -> None:\n"
    "    await connection.execute('DELETE FROM item WHERE id = %s', (row.id,))\n"
    "async def remove(connection: AsyncConnection, rows):\n"
    "    for row in rows:\n"
    "        await write(connection, row)\n"
)


def test_helper_reached_through_self_and_module_function() -> None:
    source = _SUITE_WRITES.replace("class _Suite:", "class Suite:") + _SELF_AND_MODULE_HELPERS
    assert [finding.line for finding in NoPsycopgExecutionInLoop().check(P, source)] == [14, 19]


def test_nested_item_loops_report_a_helper_call_once() -> None:
    source = (
        f"{_SUITE_WRITES}async def settle(connection: AsyncConnection, groups):\n"
        "    suite = _Suite(connection)\n"
        "    for group in groups:\n"
        "        for case in group.cases:\n"
        "            await suite.store((group, case))\n"
    )
    [finding] = NoPsycopgExecutionInLoop().check(P, source)
    assert finding.line == source.count("\n")


@pytest.mark.parametrize(
    "body",
    [
        "for key in keys:\n        await suite.lock(key)",
        "for case in cases:\n        try:\n            await suite.store(case)\n        except ValueError:\n            pass",
        "for case in cases:\n        if case.done:\n            break\n        await suite.store(case)",
        "for case in cases:\n        await suite.store_many([case.id])",
        "for case in (first, second):\n        await suite.store(case)",
        "for case in cases:\n        await suite.store(first)",
        "for case in cases:\n        await unrelated.store(case)",
    ],
    ids=["advisory-lock", "per-item-try", "early-exit", "one-item-fallback", "fixed-pair", "invariant", "foreign"],
)
def test_helper_loops_that_stay_silent(body: str) -> None:
    source = f"{_SUITE_WRITES}async def settle(connection: AsyncConnection, cases, keys, first, second, unrelated):\n    suite = _Suite(connection)\n    {body}\n"
    assert NoPsycopgExecutionInLoop().check(P, source) == []


@pytest.mark.parametrize("iterable", ["range(2)", "(primary, fallback)", "[primary, fallback]"])
def test_fixed_iteration_count_is_not_an_item_loop(iterable: str) -> None:
    source = (
        "from psycopg import AsyncConnection\n"
        "async def create(connection: AsyncConnection, primary, fallback):\n"
        "    for attempt in ITERABLE:\n"
        "        await connection.execute('INSERT INTO item (id) VALUES (%s) ON CONFLICT DO NOTHING', (attempt,))\n"
    ).replace("ITERABLE", iterable)
    assert NoPsycopgExecutionInLoop().check(P, source) == []


@pytest.mark.parametrize(
    "body",
    [
        "await asyncio.gather(*(suite.store(case) for case in cases))",
        "await asyncio.gather(*[suite.store(case) for case in cases])",
        "async with asyncio.TaskGroup() as group:\n        for case in cases:\n            group.create_task(suite.store(case))",
        "tasks = [asyncio.create_task(suite.store(case)) for case in cases]",
        "async with asyncio.TaskGroup() as group:\n        tasks = [group.create_task(suite.store(case)) for case in cases]",
    ],
    ids=["gather-genexp", "gather-listcomp", "taskgroup-loop", "create-task-listcomp", "taskgroup-listcomp"],
)
def test_helper_fanout_via_gather_or_task_scheduling_is_reported(body: str) -> None:
    source = (
        f"import asyncio\n{_SUITE_WRITES}"
        f"async def settle(connection: AsyncConnection, cases):\n"
        f"    suite = _Suite(connection)\n"
        f"    {body}\n"
    )
    [finding] = NoPsycopgExecutionInLoop().check(P, source)
    assert "`store`" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "await asyncio.gather(*(suite.store_many(chunk) for chunk in batched(cases, 10)))",
        "async with custom_group() as group:\n        for case in cases:\n            group.create_task(suite.store(case))",
    ],
    ids=["chunked-gather", "non-taskgroup-context"],
)
def test_helper_fanout_respects_chunking_and_non_taskgroup_managers(body: str) -> None:
    source = (
        f"import asyncio\nfrom itertools import batched\n{_SUITE_WRITES}"
        f"async def settle(connection: AsyncConnection, cases, custom_group):\n"
        f"    suite = _Suite(connection)\n"
        f"    {body}\n"
    )
    assert NoPsycopgExecutionInLoop().check(P, source) == []


def test_query_handed_to_a_helper_per_item(subtests: pytest.Subtests) -> None:
    for iterable, query, expected in (
        ("keys", "DELETE FROM item WHERE id = {key}", 1),
        ("range(3)", "DELETE FROM item WHERE id = {key}", 0),
        ("keys", "SELECT pg_advisory_lock({key})", 0),
    ):
        source = (
            "from psycopg_pool import AsyncConnectionPool\n"
            "class Store:\n"
            "    def __init__(self, pool: AsyncConnectionPool):\n"
            "        self.pool = pool\n"
            "    async def remove(self, keys):\n"
            f"        for key in {iterable}:\n"
            f'            await fetch_one(self.pool, Row, t"{query}")\n'
        )
        with subtests.test(iterable=iterable, query=query):
            assert len(NoPsycopgExecutionInLoop().check(Path("app/store.py"), source)) == expected


_QUERY_PER_ITEM = """
from string.templatelib import Template
from psycopg_pool import AsyncConnectionPool

async def fetch_one(pool: AsyncConnectionPool, statement: Template):
    async with pool.connection() as connection:
        await connection.execute(statement)

class Store:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def remove(self, keys):
        for key in keys:
            query = t"DELETE FROM item WHERE id = {key}"
            await fetch_one(self.pool, query)
"""


def test_helper_calls_in_loops_are_reported_once(subtests: pytest.Subtests) -> None:
    for old, new, expected in (
        ("", "", 1),
        ("self.pool, query", 'self.pool, t"DELETE FROM item WHERE id = {key}"', 1),
        ("await fetch_one(", "await executemany(", 0),
    ):
        with subtests.test(new=new):
            source = _QUERY_PER_ITEM.replace(old, new) if old else _QUERY_PER_ITEM
            assert len(NoPsycopgExecutionInLoop().check(Path("app/store.py"), source)) == expected
