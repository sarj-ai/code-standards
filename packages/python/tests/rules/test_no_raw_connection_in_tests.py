from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_raw_connection_in_tests import NoRawConnectionInTests


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


def _check(source: str, path: str = "tests/test_orders.py"):
    return NoRawConnectionInTests().check(Path(path), dedent(source))


@pytest.mark.parametrize("example", tuple(NoRawConnectionInTests.public_examples().values()))
def test_public_examples(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize("pool_type", ["ConnectionPool", "AsyncConnectionPool"])
def test_reports_connection_on_annotated_pool_parameter(pool_type: str) -> None:
    findings = _check(f"def inspect(pool: {pool_type}):\n    return pool.connection()\n")
    assert len(findings) == 1
    assert findings[0].code == "SARJ429"


def test_reports_annotated_local_and_constructed_pool() -> None:
    assert len(_check("pool: ConnectionPool\npool.connection()\n")) == 1
    assert len(_check("pool = psycopg_pool.AsyncConnectionPool(dsn)\npool.connection()\n")) == 1


def test_ignores_unproven_connections_and_production_code() -> None:
    assert _check("client.connection()\n") == []
    assert _check("def run(pool):\n    pool.connection()\n") == []
    assert _check("def run(pool: ConnectionPool):\n    pool.connection()\n", "app/store.py") == []


@pytest.mark.parametrize(
    "path",
    [
        "tests/conftest.py",
        "tests/test_utils/database.py",
        "tests/testing/database.py",
        "tests/fixtures/database.py",
        "python/app/tests/db_truncate.py",
    ],
)
def test_allows_raw_connection_inside_shared_test_support(path: str) -> None:
    assert _check("def database_fixture(pool: ConnectionPool):\n    return pool.connection()\n", path) == []


@pytest.mark.parametrize(
    "path",
    [
        "tests/migrations/test_backfill_orders.py",
        "python/common/tests/migrations/test_backfill_orders.py",
    ],
)
def test_allows_migration_tests_to_manipulate_pre_store_state(path: str) -> None:
    assert _check("def seed_legacy_row(pool: ConnectionPool):\n    return pool.connection()\n", path) == []
    assert (
        _check("async def test_backfill(conn):\n    await conn.execute('INSERT INTO jobs (id) VALUES (1)')\n", path)
        == []
    )


def test_still_reports_collected_tests_outside_migration_trees() -> None:
    assert (
        len(
            _check(
                "def test_query(pool: ConnectionPool):\n    return pool.connection()\n", "tests/store/test_orders.py"
            )
        )
        == 1
    )


def test_allows_fixture_internal_connection_for_setup_and_cleanup() -> None:
    source = """
@pytest.fixture
async def seeded_database(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        await conn.execute("INSERT INTO orders DEFAULT VALUES")
    yield "seeded"
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM orders")
"""
    assert len(_check(source)) == 2


def test_reports_fixture_that_exposes_raw_connection() -> None:
    source = """
@pytest.fixture()
async def raw_connection(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        yield conn
"""
    assert len(_check(source)) == 1


def test_pool_provenance_does_not_leak_between_functions() -> None:
    source = """
def database_fixture(pool: ConnectionPool):
    return pool

def unrelated_network_helper(pool):
    return pool.connection()
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "path",
    ["tests/test_jobs.py", "tests/conftest.py", "tests/fixtures/probe.py", "app/testing/probe.py"],
)
def test_raw_sql_is_not_hidden_by_test_support_paths(path: str) -> None:
    source = """
from psycopg_pool import AsyncConnectionPool as Pool
class Probe:
    def __init__(self, pool: Pool):
        self._pool = pool
    async def seed(self):
        async with self._pool.connection() as connection:
            await connection.execute("INSERT INTO jobs (id) VALUES (%s)", (job_id,))
"""
    findings = _check(source, path)
    assert len(findings) == 1
    assert findings[0].code == "SARJ429"


@pytest.mark.parametrize(
    "statement",
    ["conn.execute(query)", "conn.executemany(query, rows)", "conn.execute(query=builder())"],
)
def test_proven_connection_catches_dynamic_queries(statement: str) -> None:
    source = f"from psycopg import Connection as DB\ndef test_query(conn: DB):\n    {statement}\n"
    assert len(_check(source)) == 1


def test_sql_shaped_execution_is_independent_of_driver(subtests: pytest.Subtests) -> None:
    for statement in [
        "client.query('SELECT id FROM jobs')",
        "client.execute('UPDATE jobs SET state = %s', (state,))",
        "client.fetch('SELECT id FROM jobs')",
        "client.exec_driver_sql('DELETE FROM jobs')",
        "client.command('LOCK TABLE jobs')",
        "client.execute(query='SELECT 1 FROM jobs')",
        "client.execute('SELECT ' + 'id FROM jobs')",
        "client.execute(f'SELECT id FROM jobs WHERE id = {job_id}')",
        "client.execute('/* setup */ SELECT id FROM jobs')",
    ]:
        with subtests.test(statement=statement):
            assert len(_check(f"async def test_query(client):\n    {statement}\n")) == 1


def test_near_misses_do_not_infer_database_execution(subtests: pytest.Subtests) -> None:
    for source in [
        "client.execute('send notification')\n",
        "client.query('How many orders?')\n",
        "client.execute('update preferences')\n",
        "example = \"conn.execute('SELECT id FROM jobs')\"\n",
        "assert compiler.render() == 'SELECT id FROM jobs'\n",
        "client.execute(query)\n",
        "probe.execute_test_query('SELECT 1 FROM jobs FOR UPDATE')\n",
        "# conn.execute('SELECT id FROM jobs')\n",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


@pytest.mark.parametrize(
    "statement",
    [
        "TRUNCATE orders, items CASCADE",
        "CREATE TABLE replica_jobs (id int)",
        "/* isolate */ drop table if exists replica_jobs",
        "ALTER TABLE jobs ADD COLUMN note text",
        "GRANT SELECT ON jobs TO reader",
        "SET ROLE reader",
        "SET LOCAL ROLE reader",
    ],
)
def test_schema_isolation_and_privilege_statements_have_no_store_api(statement: str) -> None:
    source = f"""
from psycopg_pool import AsyncConnectionPool
async def test_rows(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        await conn.execute("{statement}")
"""
    assert _check(source) == []
    assert _check(f'async def reset(conn):\n    await conn.execute("{statement}")\n', "tests/conftest.py") == []
    assert (
        _check(
            f'RESET = f"{statement}"\nasync def reset(conn: AsyncConnection):\n    await conn.execute(RESET)\n',
            "tests/conftest.py",
        )
        == []
    )


def test_psycopg_sql_module_composes_schema_statements() -> None:
    source = """
from psycopg import Connection, sql
def create_database(name):
    with Connection.connect(dsn) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        connection.execute(sql.SQL("SELECT id FROM {}").format(sql.Identifier(name)))
"""
    assert [finding.line for finding in _check(source, "tests/database_isolation.py")] == [6]


def test_sql_execution_supersedes_connection_acquisition() -> None:
    source = """
from psycopg_pool import AsyncConnectionPool
async def test_rows(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        await conn.execute("SELECT id FROM jobs")
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 5


def test_generated_and_production_sql_are_excluded() -> None:
    source = "conn.execute('SELECT id FROM jobs')\n"
    assert _check(source, "app/store.py") == []
    assert _check("# @generated\n" + source) == []


def test_malformed_source_and_exact_suppression() -> None:
    assert _check("def test_broken(:") == []
    assert _check("conn.execute('SELECT id FROM jobs')  # sarj-noqa: SARJ429 — migration behavior under test\n") == []
    assert len(_check("conn.execute('SELECT id FROM jobs')  # sarj-noqa: SARJ415 — different rule\n")) == 1


def test_server_state_has_no_store_api(subtests: pytest.Subtests) -> None:
    for statement in [
        "SELECT NOW()",
        "SELECT clock_timestamp()",
        "SELECT pg_backend_pid()",
        "SELECT current_setting('search_path'), current_database()",
        "SELECT 1 FROM pg_stat_activity WHERE pid = %s",
        "SELECT pg_terminate_backend(pid, 5000) FROM pg_locks WHERE locktype = 'advisory' AND granted",
        "SELECT pg_stat_clear_snapshot()",
        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))",
        "SELECT 1 FROM pg_locks WHERE relation = 'call'::regclass AND NOT granted LIMIT 1",
        "SELECT column_name FROM information_schema.columns WHERE table_name = %(name)s",
        "WITH RECURSIVE w AS (SELECT 1 AS pid UNION SELECT q.pid FROM pg_locks AS q JOIN w ON w.pid = q.pid) SELECT pid FROM w",
        "WITH a AS (SELECT pid FROM pg_locks), b AS (SELECT pid FROM a) SELECT count(*) FROM b",
    ]:
        with subtests.test(statement=statement):
            assert _check(f'async def test_waits(conn):\n    await conn.execute("""{statement}""")\n') == []


def test_server_state_mixed_with_anything_else_is_reported(subtests: pytest.Subtests) -> None:
    for statement in [
        "SELECT id, NOW() FROM jobs",
        "SELECT 1 FROM pg_locks JOIN jobs ON jobs.pid = pg_locks.pid",
        "SELECT 1 FROM pg_locks WHERE EXISTS (SELECT 1 FROM jobs)",
        "SELECT 1 FROM app.pg_jobs",
        "SELECT app.current_setting('x')",
        "SELECT pid FROM pg_locks FOR UPDATE",
        "SELECT pg_advisory_lock(id) FROM jobs",
        "SELECT app.pg_advisory_lock(1)",
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity JOIN jobs USING (pid)",
        "SELECT pg_try_advisory_lock(%s)",
        "SELECT pg_advisory_unlock(%s)",
        "WITH gone AS (DELETE FROM jobs RETURNING id) SELECT pg_advisory_unlock(1)",
        "SELECT pg_backend_pid(), set_config('role', 'reader', false)",
        "SELECT latest_job(pid) FROM pg_locks",
        "SELECT count(*) FROM pg_jobs",
        "SELECT most_common_vals FROM pg_stats",
        "SELECT pid OPERATOR(app.+) 1 FROM pg_locks",
        'SELECT pid FROM "Pg_Locks" LIMIT 1',
        "SELECT pid INTO held FROM pg_locks",
        "SELECT NOW(); DELETE FROM jobs",
        "SELECT NOW() UNION SELECT created_at FROM jobs",
        "WITH gone AS (DELETE FROM jobs RETURNING id) SELECT count(*) FROM pg_locks",
        "WITH jobs AS (SELECT pid FROM jobs) SELECT count(*) FROM jobs, pg_locks",
        "WITH a AS (SELECT pid FROM b), b AS (SELECT pid FROM pg_locks) SELECT count(*) FROM a",
        "SELECT (WITH jobs AS (SELECT pid FROM pg_locks) SELECT count(*) FROM jobs), id FROM jobs",
    ]:
        with subtests.test(statement=statement):
            assert len(_check(f'async def test_waits(conn):\n    await conn.execute("""{statement}""")\n')) == 1


@pytest.mark.parametrize(
    "query",
    [
        'f"SELECT 1 FROM pg_locks WHERE {condition}"',
        'sql.SQL("SELECT 1 FROM pg_locks WHERE {}").format(condition)',
        '"SELECT 1 FROM pg_locks WHERE " + condition',
    ],
)
def test_composed_server_state_queries_are_reported(query: str) -> None:
    source = f"from psycopg import Connection, sql\ndef test_waits(conn: Connection, condition):\n    conn.execute({query})\n"
    assert len(_check(source)) == 1


def test_server_state_constant_that_a_scope_replaces_is_reported() -> None:
    source = """
from psycopg import Connection
Q = "SELECT NOW()"
def test_waits(conn: Connection):
    Q = "DELETE FROM jobs"
    conn.execute(Q)
"""
    assert [finding.line for finding in _check(source)] == [6]


_ROW_LOCK = "SELECT 1 FROM run WHERE organization_id = %s AND id = %s FOR NO KEY UPDATE"


def _on_connection(body: str) -> str:
    return (
        f"async def test_waits(pool):\n    async with pool.connection() as conn, conn.transaction():\n        {body}\n"
    )


def test_row_lock_without_a_reader_is_allowed(subtests: pytest.Subtests) -> None:
    for statement in [
        _ROW_LOCK,
        f"{_ROW_LOCK} NOWAIT",
        "SELECT 1 FROM run WHERE id = ANY(%s::uuid[]) FOR SHARE SKIP LOCKED",
        "SELECT 1 FROM run JOIN call ON call.run_id = run.id WHERE run.id = %s FOR UPDATE OF run",
    ]:
        with subtests.test(statement=statement):
            assert _check(_on_connection(f'await conn.execute("{statement}", (1, 2))')) == []
            assert _check(_on_connection(f'await conn.execute("{statement}", (1, 2))\n        yield conn')) == []
    sync = f'def test_waits(pool):\n    with pool.connection() as conn:\n        conn.execute("{_ROW_LOCK}")\n'
    assert _check(sync) == []


def test_row_lock_that_reads_or_writes_data_is_reported(subtests: pytest.Subtests) -> None:
    for statement in [
        "SELECT 1 FROM run WHERE id = %s",
        "SELECT id FROM run WHERE id = %s FOR UPDATE",
        "SELECT *, 1 FROM run FOR UPDATE",
        "SELECT 1, status FROM run FOR UPDATE",
        "SELECT count(*) FROM run FOR UPDATE",
        "SELECT 1 FROM run WHERE finish_run(id) FOR UPDATE",
        "SELECT 1 FROM run WHERE id = (SELECT run_id FROM call LIMIT 1) FOR UPDATE",
        "SELECT 1 FROM (SELECT id FROM run FOR UPDATE) AS held",
        "SELECT 1 INTO held FROM run FOR UPDATE",
        "WITH gone AS (DELETE FROM run RETURNING id) SELECT 1 FROM gone FOR UPDATE",
        "SELECT 1 FROM run FOR UPDATE; DELETE FROM run",
    ]:
        with subtests.test(statement=statement):
            assert len(_check(_on_connection(f'await conn.execute("{statement}")'))) == 1


@pytest.mark.parametrize(
    "body",
    [
        "cursor = await conn.execute(Q)\n        assert await cursor.fetchone()",
        "assert await (await conn.execute(Q)).fetchone()",
        "return await conn.execute(Q)",
        "async with conn.cursor() as cur:\n            await cur.execute(Q)\n            assert await anext(cur, None)",
        "cur = conn.cursor()\n        await cur.execute(Q)\n        assert [row async for row in cur]",
        "conn = conn.cursor()\n        await conn.execute(Q)\n        assert await conn.fetchone()",
    ],
)
def test_row_lock_whose_result_can_be_read_is_reported(body: str) -> None:
    assert len(_check(_on_connection(body.replace("Q", f'"{_ROW_LOCK}"')))) == 1


def test_row_lock_on_an_unproven_receiver_is_reported() -> None:
    assert len(_check(f'def test_waits(cur):\n    cur.execute("{_ROW_LOCK}")\n    assert list(cur)\n')) == 1


def test_constant_select_only_tries_the_connection(subtests: pytest.Subtests) -> None:
    for statement in ["SELECT 1", "SELECT 42;", "SELECT 1, 'ready'"]:
        with subtests.test(statement=statement):
            assert _check(_on_connection(f'await conn.execute("{statement}")')) == []


def test_select_of_more_than_constants_is_reported(subtests: pytest.Subtests) -> None:
    for statement in [
        "SELECT 1 FROM job",
        "SELECT 1 WHERE EXISTS (SELECT 1 FROM job)",
        "SELECT 1, (SELECT count(*) FROM job)",
        "SELECT 1 UNION SELECT id FROM job",
        "SELECT 1 INTO held",
        "SELECT finish_job(1)",
        "SELECT 1; DELETE FROM job",
        "WITH gone AS (DELETE FROM job RETURNING id) SELECT 1",
    ]:
        with subtests.test(statement=statement):
            assert len(_check(_on_connection(f'await conn.execute("{statement}")'))) == 1


def test_time_passing_for_stored_rows_is_allowed(subtests: pytest.Subtests) -> None:
    for statement in [
        "UPDATE job SET locked_at = locked_at - INTERVAL '31 minutes'",
        "UPDATE job SET created_at = created_at - INTERVAL '2 days', updated_at = updated_at - INTERVAL '2 days' WHERE id = %s",
        "UPDATE job SET updated_at = updated_at - make_interval(hours => %s) WHERE id = ANY(%s::uuid[])",
        "UPDATE job SET locked_at = locked_at - %(age)s::interval WHERE id = %(id)s AND locked_at IS NOT NULL",
        "UPDATE job SET locked_at = job.locked_at - CAST(%s AS INTERVAL)",
        "UPDATE app.job AS j SET locked_at = j.locked_at - INTERVAL '1 hour' WHERE j.id = %s",
    ]:
        with subtests.test(statement=statement):
            assert _check(_on_connection(f'await conn.execute("{statement}", args)')) == []


def test_update_that_does_more_than_age_rows_is_reported(subtests: pytest.Subtests) -> None:
    for statement in [
        "UPDATE job SET attempts = attempts - 1",
        "UPDATE job SET locked_at = locked_at - %s",
        "UPDATE job SET locked_at = locked_at + INTERVAL '1 hour'",
        "UPDATE job SET locked_at = locked_at - INTERVAL '-1 hour'",
        "UPDATE job SET locked_at = locked_at - INTERVAL '1 hour ago'",
        "UPDATE job SET locked_at = locked_at - make_interval(hours => -3)",
        "UPDATE job SET locked_at = locked_at - make_interval(hours => attempts)",
        "UPDATE job SET locked_at = locked_at - ttl::interval",
        "UPDATE job SET locked_at = NOW() - INTERVAL '1 hour'",
        "UPDATE job SET locked_at = created_at - INTERVAL '1 hour'",
        "UPDATE job SET locked_at = '2026-01-01'",
        "UPDATE job SET locked_at = locked_at - INTERVAL '1 hour', status = 'failed'",
        "UPDATE job SET (locked_at, status) = (locked_at - INTERVAL '1 hour', 'failed')",
        "UPDATE job SET locked_at = locked_at - INTERVAL '1 hour' RETURNING status",
        "UPDATE job SET locked_at = job.locked_at - INTERVAL '1 hour' FROM worker WHERE worker.id = job.worker_id",
        "UPDATE job SET locked_at = locked_at - INTERVAL '1 hour' WHERE id = (SELECT max(id) FROM job)",
        "UPDATE job SET locked_at = locked_at - INTERVAL '1 hour' WHERE finish_job(id)",
        "UPDATE job SET locked_at = worker.locked_at - INTERVAL '1 hour'",
        "WITH gone AS (DELETE FROM call RETURNING id) UPDATE job SET locked_at = locked_at - INTERVAL '1 hour'",
        "UPDATE job SET locked_at = locked_at - INTERVAL '1 hour'; DELETE FROM job",
    ]:
        with subtests.test(statement=statement):
            assert len(_check(_on_connection(f'await conn.execute("{statement}", args)'))) == 1


@pytest.mark.parametrize(
    ("statement", "passed_on"),
    [
        ("SELECT 1", "await seed(conn)"),
        ("SELECT 1", "return conn"),
        ("SELECT 1", "async with conn.cursor() as cur:\n            await seed(cur)"),
        ("SELECT 1", "cur = conn.cursor()\n        await seed(cur)"),
        ("SELECT NOW()", "yield conn"),
        ("UPDATE job SET at = at - INTERVAL '1 hour'", "await seed(conn)"),
    ],
)
def test_exempt_statement_does_not_hide_a_connection_that_is_passed_on(statement: str, passed_on: str) -> None:
    source = f"""
from psycopg_pool import AsyncConnectionPool
async def test_rows(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        await conn.execute("{statement}")
        {passed_on}
"""
    assert [finding.line for finding in _check(source)] == [4]


def test_exempt_statement_on_its_own_connection_is_allowed() -> None:
    source = """
from psycopg_pool import AsyncConnectionPool
async def test_rows(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")
        assert conn.info.transaction_status is IDLE
"""
    assert _check(source) == []


@pytest.mark.parametrize("method", ["execute", "executemany"])
@pytest.mark.parametrize("sql", ["SELECT %s", "SELECT %(a)s, 1"])
def test_select_of_bound_values_reads_no_stored_data(method: str, sql: str) -> None:
    assert _check(f"def count(conn, rows):\n    conn.{method}({sql!r}, rows)\n") == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT %s FROM jobs",
        "SELECT %s, id FROM jobs",
        "SELECT %s WHERE EXISTS (SELECT 1 FROM jobs)",
        "SELECT finish_job(%s)",
        "SELECT (SELECT max(id) FROM jobs), %s",
    ],
)
def test_bound_values_beside_stored_data_are_reported(sql: str) -> None:
    assert len(_check(f"def count(conn, rows):\n    conn.execute({sql!r}, rows)\n")) == 1


@pytest.mark.parametrize("method", ["query", "command"])
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT concat('.inner_id.', toString(uuid)) FROM system.tables WHERE database = currentDatabase() AND name = {view:String}",
        "SELECT count() FROM system.parts WHERE active",
        "SELECT name FROM system.tables WHERE name IN ('first', 'second')",
        "SELECT query_id FROM system.processes WHERE query_id IN (SELECT query_id FROM system.query_log)",
    ],
)
def test_clickhouse_catalog_reads_are_accepted(method: str, sql: str) -> None:
    assert _check(f"def read(client):\n    return client.{method}({sql!r})\n") == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT t.name FROM system.tables AS t JOIN jobs ON jobs.name = t.name",
        "SELECT name FROM system.tables WHERE name IN (SELECT name FROM jobs)",
        "SELECT name FROM tables",
        "SELECT name FROM archive.tables",
        "SELECT name FROM system.jobs",
        "SELECT dictGet('jobs', 'name', uuid) FROM system.tables",
        "SELECT name FROM system.tables, remote('host', 'default.jobs')",
        "SELECT name FROM system.tables UNION ALL SELECT name FROM jobs",
        "WITH tables AS (SELECT name FROM jobs) SELECT name FROM tables",
        "INSERT INTO jobs SELECT name FROM system.tables",
        "SELECT name FROM system.{table:Identifier}",
        "SELECT name FROM system.tables WHERE name IN jobs",
        "SELECT name FROM system.tables WHERE name NOT IN default.jobs",
        "SELECT name FROM system.tables WHERE name GLOBAL IN jobs",
        "SELECT name FROM system.tables WHERE name IN (jobs)",
        "SELECT name FROM system.tables WHERE name NOT IN (default.jobs)",
        "SELECT name FROM system.tables WHERE name GLOBAL IN ((jobs))",
        "SELECT name FROM system.tables WHERE name IN ({names:Identifier})",
        "SELECT name IN (jobs) FROM system.tables",
        "SELECT max(last_success_time) FROM system.view_refreshes",
    ],
)
def test_clickhouse_queries_beyond_the_catalog_are_reported(sql: str) -> None:
    assert len(_check(f"def read(client):\n    return client.query({sql!r})\n")) == 1


def test_system_schema_of_another_database_is_reported() -> None:
    assert len(_check("def read(conn):\n    conn.execute('SELECT name FROM system.tables')\n")) == 1
