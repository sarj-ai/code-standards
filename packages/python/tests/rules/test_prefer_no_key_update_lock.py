import ast
from pathlib import Path

from pydantic import NonNegativeInt
import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy
from sarj_python_lint.rules.prefer_no_key_update_lock import PreferNoKeyUpdateLock


_STORE = Path("app/job_store.py")
_CLAIM = (
    "WITH due AS (SELECT id FROM job WHERE claimed_at IS NULL LIMIT 1 {lock}) "
    "UPDATE job SET claimed_at = NOW() FROM due WHERE job.id = due.id"
)


def _source(query: str, *, prefix: str = "") -> str:
    return (
        "from psycopg_pool import AsyncConnectionPool\n\n\n"
        "async def claim(pool: AsyncConnectionPool, call_id: str) -> None:\n"
        "    async with pool.connection() as conn:\n"
        f"        await conn.execute({prefix}'''{query}''')\n"
    )


def _count(query: str, *, prefix: str = "", path: Path = _STORE) -> NonNegativeInt:
    source = _source(query, prefix=prefix)
    ast.parse(source)
    return len(PreferNoKeyUpdateLock().check(path, source))


def _suggested(source: str) -> str | None:
    [finding] = PreferNoKeyUpdateLock().check(_STORE, source)
    if not finding.fixes:
        return None
    [fix] = finding.fixes
    [edit] = fix.edits
    assert fix.safety is AutofixPolicy.SUGGESTION
    assert fix.source_hash == python_source_hash(source)
    assert (edit.start_line, edit.start_col) == (edit.end_line, edit.end_col)
    lines = source.encode("utf-8").splitlines(keepends=True)
    line = lines[edit.start_line - 1]
    lines[edit.start_line - 1] = line[: edit.start_col - 1] + edit.replacement.encode() + line[edit.start_col - 1 :]
    return b"".join(lines).decode("utf-8")


def test_documented_examples() -> None:
    verify_native_rule(PreferNoKeyUpdateLock, analyze)


_REPORTED = {
    "claim": _CLAIM.format(lock="FOR UPDATE"),
    "lower case skip locked": _CLAIM.format(lock="for update skip locked"),
    "named table nowait": _CLAIM.format(lock="FOR UPDATE OF job NOWAIT"),
    "public schema": _CLAIM.replace("FROM job", "FROM public.job").format(lock="FOR UPDATE"),
    "lower case nowait": _CLAIM.format(lock="for update nowait"),
    "scalar subquery": (
        "UPDATE job SET claimed_at = NOW() WHERE id = (SELECT id FROM job ORDER BY id LIMIT 1 FOR UPDATE)"
    ),
    "skips and assigns an unknown function": (
        "WITH due AS (SELECT id FROM job FOR UPDATE SKIP LOCKED) "
        "UPDATE job SET note = app_note() FROM due WHERE job.id = due.id"
    ),
    "derived table": (
        "UPDATE job AS j SET state = 'x' FROM (SELECT id FROM job FOR UPDATE) AS old WHERE j.id = old.id "
    ),
    "joined table left unlocked": (
        "WITH due AS (SELECT job.id FROM job JOIN batch ON batch.id = job.batch_id FOR UPDATE OF job) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "unnested input": (
        "WITH due AS (SELECT j.id FROM job AS j JOIN UNNEST(%s::uuid[]) AS w(id) ON w.id = j.id FOR UPDATE) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "absent from its own CTE": (
        "WITH existing AS (SELECT id FROM job FOR UPDATE), updated AS (UPDATE job SET state = 'x' FROM existing "
        "WHERE job.id = existing.id) INSERT INTO job (state) SELECT 'y' WHERE NOT EXISTS (SELECT FROM existing)"
    ),
    "inserts a referencing row without skipping": (
        "WITH due AS (SELECT id FROM job WHERE id = %s FOR UPDATE), seen AS (INSERT INTO job_event (job_id) "
        "SELECT id FROM due RETURNING job_id) UPDATE job SET state = 'x' FROM seen WHERE job.id = seen.job_id"
    ),
    "assigned column compared with a value": (
        "WITH due AS (SELECT id FROM job WHERE state = 'y' FOR UPDATE) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
}

_KEPT = {
    "no key update": _CLAIM.format(lock="FOR NO KEY UPDATE"),
    "share": _CLAIM.format(lock="FOR SHARE"),
    "key share": _CLAIM.format(lock="FOR KEY SHARE"),
    "lock without a write": "SELECT id FROM job FOR UPDATE",
    "locks another table": (
        "WITH due AS (SELECT id FROM batch FOR UPDATE) UPDATE job SET state = 'x' FROM due WHERE job.batch_id = due.id"
    ),
    "same name in another schema": (
        "WITH due AS (SELECT id FROM audit.job FOR UPDATE) UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "also locks a joined table": (
        "WITH due AS (SELECT job.id FROM job JOIN batch ON batch.id = job.batch_id FOR UPDATE) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "also locks a subquery": (
        "WITH due AS (SELECT job.id FROM job JOIN (SELECT id FROM batch) AS b ON b.id = job.batch_id FOR UPDATE) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "deletes": (
        "WITH due AS (SELECT id FROM job FOR UPDATE), gone AS (DELETE FROM job USING due WHERE job.id = due.id) "
        "UPDATE job SET state = 'x' FROM due WHERE job.parent_id = due.id"
    ),
    "merges": (
        "WITH due AS (SELECT id FROM job FOR UPDATE), moved AS (UPDATE job SET state = 'x' FROM due "
        "WHERE job.id = due.id) MERGE INTO job USING due ON job.id = due.id WHEN MATCHED THEN DELETE"
    ),
    "assigns id": (
        "WITH due AS (SELECT batch_id FROM job FOR UPDATE) UPDATE job SET id = uuidv7() FROM due WHERE job.state = %s"
    ),
    "assigns the joined column": (
        "WITH due AS (SELECT slug FROM job FOR UPDATE) UPDATE job SET slug = 'x' FROM due WHERE job.slug = due.slug"
    ),
    "assigns the joined column in a tuple": (
        "WITH due AS (SELECT slug FROM job FOR UPDATE) "
        "UPDATE job SET (state, slug) = ('x', 'y') FROM due WHERE job.slug = due.slug"
    ),
    "assigns upper case id": (
        "WITH due AS (SELECT batch_id FROM job FOR UPDATE) UPDATE job SET ID = 3 FROM due WHERE job.state = %s"
    ),
    "skips and looks at referencing rows": (
        "WITH due AS (SELECT id FROM job WHERE (SELECT max(id) FROM call WHERE call.job_id = job.id) IS NULL "
        "FOR UPDATE SKIP LOCKED) UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "does not wait and looks at referencing rows": (
        "WITH due AS (SELECT id FROM job WHERE NOT EXISTS (SELECT 1 FROM call WHERE call.job_id = job.id) "
        "FOR UPDATE NOWAIT) UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "skips and changes referencing rows": (
        "WITH due AS (SELECT id FROM job FOR UPDATE SKIP LOCKED), stopped AS (UPDATE call SET state = 'x' FROM due "
        "WHERE call.job_id = due.id) UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "skips and looks at rows of the same table": (
        "WITH due AS (SELECT j.id FROM job AS j WHERE NOT EXISTS (SELECT 1 FROM job AS c WHERE c.parent_id = j.id) "
        "FOR UPDATE SKIP LOCKED) UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "skips with a composed predicate": (
        "WITH due AS (SELECT id FROM job WHERE {idle} FOR UPDATE SKIP LOCKED) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "skips and changes child rows of the same table": (
        "WITH due AS (SELECT id FROM job FOR UPDATE SKIP LOCKED) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id OR job.parent_id = due.id"
    ),
    "skips and changes child rows found by a subquery": (
        "WITH due AS (SELECT id FROM job FOR UPDATE SKIP LOCKED) "
        "UPDATE job SET state = 'x' WHERE parent_id IN (SELECT id FROM due)"
    ),
    "skips and calls an unknown function": (
        "WITH due AS (SELECT id FROM job WHERE NOT has_calls(id) FOR UPDATE SKIP LOCKED) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "two statements": (
        "WITH due AS (SELECT id FROM job FOR UPDATE) UPDATE job SET state = 'x' FROM due WHERE job.id = due.id; "
        "DELETE FROM call"
    ),
    "locks a common table expression": (
        "WITH job AS (SELECT id FROM batch), due AS (SELECT id FROM job FOR UPDATE) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "names a table that is not read": _CLAIM.format(lock="FOR UPDATE OF batch"),
    "assigns uuid": (
        "WITH due AS (SELECT batch_id FROM job FOR UPDATE) UPDATE job SET uuid = %s FROM due WHERE job.state = %s"
    ),
    "assigns a column compared in a join": (
        "WITH due AS (SELECT j.id FROM job AS j JOIN batch AS b ON b.slug = j.slug FOR UPDATE OF j) "
        "UPDATE job SET slug = 'x' FROM due WHERE job.id = due.id"
    ),
    "one of two locks on another table": (
        "WITH due AS (SELECT id FROM job FOR UPDATE), other AS (SELECT id FROM batch FOR UPDATE) "
        "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
    ),
    "words in a value": "UPDATE job SET note = 'FOR UPDATE' WHERE id = %s",
    "not SQL": "WITH due AS (SELECT id FROM job FOR UPDATE) UPDATE",
}


def test_reports_a_lock_stronger_than_the_update(subtests: pytest.Subtests) -> None:
    for name, query in _REPORTED.items():
        with subtests.test(name):
            assert _count(query) == 1


def test_keeps_a_lock_the_statement_may_need(subtests: pytest.Subtests) -> None:
    for name, query in _KEPT.items():
        with subtests.test(name):
            assert _count(query) == 0


_BLOCK = """\
from psycopg.rows import class_row
from psycopg.sql import SQL
from psycopg_pool import AsyncConnectionPool


class Jobs:
    async def claim(self, {parameters}):
{body}
"""
_QUERY = "'" + _CLAIM.format(lock="FOR UPDATE") + "'"


def _claims(body: str, *, parameters: str = "pool") -> NonNegativeInt:
    source = _BLOCK.format(parameters=parameters, body="\n".join(f"        {line}" for line in body.split("\n")))
    ast.parse(source)
    return len(PreferNoKeyUpdateLock().check(_STORE, source))


_OWN_CONNECTION = {
    "results are read": (
        "async with pool.connection() as conn, conn.cursor(row_factory=class_row(int)) as cur:\n"
        f"    await cur.execute({_QUERY})\n    return cur.rowcount, cur.description, await cur.fetchone(), await cur.fetchall()"
    ),
    "result is read later": (
        f"async with pool.connection() as conn:\n    cur = await conn.execute({_QUERY})\n    return await cur.fetchall()"
    ),
    "result is read at once": (
        f"async with pool.connection() as conn:\n    return (await conn.execute({_QUERY})).rowcount"
    ),
    "result is discarded by name": f"async with pool.connection() as conn:\n    _ = await conn.execute({_QUERY})",
    "results are iterated": (
        f"async with pool.connection() as conn, conn.cursor() as cur:\n    await cur.execute({_QUERY})\n"
        "    return [row async for row in cur]"
    ),
    "synchronous": f"with pool.connection() as conn, conn.cursor() as cur:\n    cur.execute({_QUERY})",
    "explicit transaction": (
        f"async with pool.connection() as conn, conn.transaction():\n    await conn.execute({_QUERY})"
    ),
    "formatted SQL": f"async with pool.connection() as conn:\n    await conn.execute(SQL({_QUERY}).format())",
}
_LATER_STATEMENT = {
    "same connection": (
        f"async with pool.connection() as conn:\n    await conn.execute({_QUERY})\n    await conn.execute('SELECT 1')"
    ),
    "connection handed on": (
        f"async with pool.connection() as conn, conn.cursor() as cur:\n    await cur.execute({_QUERY})\n"
        "    await self.close_children(conn)"
    ),
    "loop": f"async with pool.connection() as conn:\n    for _ in range(3):\n        await conn.execute({_QUERY})",
    "cursor of a caller's connection": f"async with conn.cursor() as cur:\n    await cur.execute({_QUERY})",
    "savepoint on a caller's connection": f"async with conn.transaction() as tx:\n    await tx.execute({_QUERY})",
    "caller's connection": f"await conn.execute({_QUERY})",
    "kept cursor": f"await self._cursor.execute({_QUERY})",
    "earlier statement": (
        f"async with pool.connection() as conn:\n    await conn.execute('SELECT 1')\n    await conn.execute({_QUERY})"
    ),
    "connection kept under another name": (
        f"async with pool.connection() as conn:\n    other = conn\n    await conn.execute({_QUERY})\n"
        "    await other.execute('SELECT 1')"
    ),
    "second cursor": (
        "async with pool.connection() as conn, conn.cursor() as a:\n    async with conn.cursor() as b:\n"
        f"        await a.execute({_QUERY})\n        await b.execute('SELECT 1')"
    ),
    "yields the open transaction": (
        f"async with pool.connection() as conn:\n    await conn.execute({_QUERY})\n    yield"
    ),
    "session helper": f"async with self._session() as conn:\n    await conn.execute({_QUERY})",
    "helper": f"await self._query({_QUERY})",
    "helper inside a connection block": f"async with pool.connection() as conn:\n    await self._query({_QUERY})",
    "result kept": (
        f"async with pool.connection() as conn:\n    cur = await conn.execute({_QUERY})\n    await cur.execute('SELECT 1')"
    ),
    "result handed on": (
        f"async with pool.connection() as conn:\n    cur = await conn.execute({_QUERY})\n    await self.close_children(cur)"
    ),
    "result opened as a cursor": (
        f"async with pool.connection() as conn, await conn.execute({_QUERY}) as cur:\n    await cur.execute('SELECT 1')"
    ),
    "result executes again": (
        f"async with pool.connection() as conn:\n    await (await conn.execute({_QUERY})).execute('SELECT 1')"
    ),
    "first part of a longer query": f"async with pool.connection() as conn:\n    await conn.execute({_QUERY} + tail)",
    "composed with more SQL": (
        f"async with pool.connection() as conn:\n    await conn.execute(SQL({_QUERY}) + SQL(', x'))"
    ),
    "a parameter": (
        f"async with pool.connection() as conn:\n    await conn.execute('CALL log_query(%s)', ({_QUERY},))"
    ),
    "constant": f"query = {_QUERY}\nasync with pool.connection() as conn:\n    await conn.execute(query)",
}


def test_reports_the_last_statement_on_a_connection_of_its_own(subtests: pytest.Subtests) -> None:
    for name, body in _OWN_CONNECTION.items():
        with subtests.test(name):
            assert _claims(body) == 1


def test_keeps_a_lock_that_a_later_statement_may_need(subtests: pytest.Subtests) -> None:
    for name, body in _LATER_STATEMENT.items():
        with subtests.test(name):
            assert _claims(body, parameters="pool, conn") == 0


@pytest.mark.parametrize(
    ("query", "prefix"),
    [
        ("UPDATE job SET {column:i} = 1 WHERE id = (SELECT id FROM job FOR UPDATE)", "t"),
        ("UPDATE job SET {changes:q} WHERE id = (SELECT id FROM job FOR UPDATE)", "t"),
        ("UPDATE job_{a} SET state = 1 WHERE id = (SELECT id FROM job_{b} FOR UPDATE)", "f"),
        ("UPDATE {table:i} SET state = 1 WHERE id = (SELECT id FROM {table:i} FOR UPDATE)", "t"),
    ],
    ids=["column", "assignments", "part of a table name", "table"],
)
def test_a_composed_column_or_table_is_not_judged(query: str, prefix: str) -> None:
    assert _count(query, prefix=prefix) == 0


def test_needs_a_postgres_driver() -> None:
    source = _source(_CLAIM.format(lock="FOR UPDATE")).replace("psycopg_pool", "app.pools")
    assert PreferNoKeyUpdateLock().check(_STORE, source) == []


def test_ignores_tests_generated_files_and_suppressed_lines() -> None:
    query = _CLAIM.format(lock="FOR UPDATE")
    assert _count(query, path=Path("tests/test_job_store.py")) == 0
    source = _source(query)
    assert PreferNoKeyUpdateLock().check(_STORE, "# @generated\n" + source) == []
    suppressed = source.replace("''')", "''')  # sarj-noqa: SARJ816 -- new calls must wait")
    assert PreferNoKeyUpdateLock().check(_STORE, suppressed) == []


@pytest.mark.parametrize("gap", [" ", "\n            "])
def test_suggests_the_weaker_lock_in_place(gap: str) -> None:
    source = _source("/* المهمة */ " + _CLAIM.format(lock=f"FOR{gap}UPDATE SKIP LOCKED"))
    fixed = _suggested(source)
    assert fixed is not None
    assert fixed == source.replace(f"FOR{gap}UPDATE", f"FOR{gap}NO KEY UPDATE")
    assert PreferNoKeyUpdateLock().check(_STORE, fixed) == []


@pytest.mark.parametrize(
    "query",
    [
        "-- FOR UPDATE\n" + _CLAIM.format(lock="FOR UPDATE"),
        _CLAIM.format(lock="FOR\\nUPDATE"),
        (
            "WITH due AS (SELECT id FROM job FOR UPDATE), other AS (SELECT id FROM job FOR UPDATE) "
            "UPDATE job SET state = 'x' FROM due WHERE job.id = due.id"
        ),
    ],
    ids=["comment", "escaped line break", "two locks"],
)
def test_withholds_the_edit_when_the_lock_is_not_written_once(query: str) -> None:
    assert _suggested(_source(query)) is None


def test_withholds_the_edit_when_the_words_stand_in_a_comment() -> None:
    source = _source(_CLAIM.format(lock="FOR UPDATE")).replace("FOR UPDATE", "FOR '''  # FOR UPDATE\n        '''UPDATE")
    assert _suggested(source) is None
