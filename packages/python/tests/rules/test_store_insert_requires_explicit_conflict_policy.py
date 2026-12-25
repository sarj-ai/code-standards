from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._store_sql import store_queries
from sarj_python_lint.rules.store_insert_requires_explicit_conflict_policy import (
    StoreInsertRequiresExplicitConflictPolicy,
)


P = Path("app/item_store.py")


def _source(query: str, *, name: str = "insert") -> str:
    return f"""from psycopg import AsyncCursor
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor = cursor
    async def {name}(self):
        await self.cursor.execute({query!r}, (1,))
"""


def test_documented_examples() -> None:
    verify_native_rule(StoreInsertRequiresExplicitConflictPolicy, analyze)


@pytest.mark.parametrize("name", ["insert", "create", "upsert", "write", "append"])
def test_ordinary_store_insert_methods_declare_policy(name: str) -> None:
    findings = StoreInsertRequiresExplicitConflictPolicy().check(
        P, _source("INSERT INTO item(id) VALUES(%s)", name=name)
    )
    assert len(findings) == 1
    assert findings[0].code == "SARJ547"
    assert findings[0].severity.value == "warning"


@pytest.mark.parametrize(
    "clause",
    [
        "ON CONFLICT DO NOTHING",
        "ON CONFLICT(id) DO UPDATE SET id=EXCLUDED.id",
        "ON CONFLICT ON CONSTRAINT item_pkey DO NOTHING",
    ],
)
def test_explicit_duplicate_contract(clause: str) -> None:
    query = f"INSERT INTO item(id) VALUES(%s) {clause}"
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, _source(query)) == []


def test_fixture_query_forwarder_is_not_excluded() -> None:
    source = """from psycopg_pool import AsyncConnectionPool
class RowsFixture:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool=pool
    async def insert(self):
        return await self._fetch_one('INSERT INTO item(id) VALUES(%s) RETURNING id', (1,))
    async def _fetch_one(self, query, params):
        async with self.pool.connection() as conn, conn.cursor() as cursor:
            await cursor.execute(query, params)
            return await cursor.fetchone()
"""
    findings = StoreInsertRequiresExplicitConflictPolicy().check(Path("tests/fixtures/rows.py"), source)
    assert len(findings) == 1
    assert findings[0].line == 6


def test_replay_rule_has_precedence_for_its_existing_scope() -> None:
    source = _source("INSERT INTO item(id) VALUES(%s)", name="ensure")
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []
    assert len(StoreInsertRequiresExplicitConflictPolicy().check(Path("tests/fixtures/rows.py"), source)) == 1


@pytest.mark.parametrize(
    "query",
    [
        "SELECT 'INSERT INTO item(id) VALUES(%s)'",
        "UPDATE item SET id=%s",
        "INSERT INTO",
        "-- INSERT INTO item(id) VALUES(%s)\nSELECT 1",
    ],
)
def test_non_insert_malformed_and_quoted_text_do_not_match(query: str) -> None:
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, _source(query)) == []


def test_one_finding_for_multiple_inserts_in_one_source_expression() -> None:
    source = _source("INSERT INTO item(id) VALUES(%s); INSERT INTO item(id) VALUES(%s)")
    assert len(StoreInsertRequiresExplicitConflictPolicy().check(P, source)) == 1


def test_unknown_native_receiver_and_unexecuted_constant_are_not_database_facts() -> None:
    source = """from psycopg import AsyncCursor
QUERY='INSERT INTO item(id) VALUES(%s)'
class Other:
    async def write(self, cursor):
        await cursor.execute(QUERY, (1,))
"""
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []


def test_dynamic_sql_cannot_manufacture_an_insert_target() -> None:
    source = """from psycopg import AsyncCursor
async def insert(cursor: AsyncCursor, query):
    await cursor.execute(query)
"""
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []


def test_exact_suppression_in_public_pipeline(tmp_path: Path) -> None:
    target = tmp_path / "item_store.py"
    source = _source("INSERT INTO item(id) VALUES(%s)")
    target.write_text(source)
    assert len(analyze([StoreInsertRequiresExplicitConflictPolicy.id], [target])) == 1
    target.write_text(source.rstrip() + "  # sarj-noqa: SARJ547 -- fixture deliberately tests duplicate rejection\n")
    assert analyze([StoreInsertRequiresExplicitConflictPolicy.id], [target]) == []


def test_sql_constructor_mutation_invalidates_native_composition_proof() -> None:
    source = """from psycopg import AsyncCursor
from psycopg.sql import SQL
SQL.__new__ = custom
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor=cursor
    async def insert(self):
        await self.cursor.execute(SQL('INSERT INTO item(id) VALUES(%s)'))
"""
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []


def test_dynamic_target_keeps_unresolved_relation_policy() -> None:
    source = """from psycopg import AsyncCursor
from psycopg.sql import SQL
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor=cursor
    async def insert(self, target):
        await self.cursor.execute(SQL('INSERT INTO {target}(id) VALUES(%s)').format(target=target))
"""
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []


def test_shared_query_cache_is_local_to_the_file_context() -> None:
    context = PythonFileContext(P, _source("INSERT INTO item(id) VALUES(%s)"))
    first = tuple(store_queries(context))
    second = tuple(store_queries(context))
    assert len(first) == 1
    assert first[0] is second[0]
    other = PythonFileContext(P, _source("INSERT INTO item(id) VALUES(%s) ON CONFLICT DO NOTHING"))
    assert next(iter(store_queries(other))) is not first[0]


def test_instance_method_replacement_invalidates_query_forwarder_proof() -> None:
    source = """from psycopg import AsyncCursor
class ItemStore:
    def __init__(self, cursor: AsyncCursor, callback):
        self.cursor=cursor
        self._fetch_one=callback
    async def insert(self):
        return await self._fetch_one('INSERT INTO item(id) VALUES(%s)', (1,))
    async def _fetch_one(self, query, params):
        await self.cursor.execute(query, params)
"""
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []


@pytest.mark.parametrize(
    "query",
    [
        "WITH added AS (INSERT INTO item(id) VALUES(%s) RETURNING id) SELECT id FROM added",
        (
            "WITH added AS (INSERT INTO audit(id) VALUES(%s) RETURNING id) "
            "INSERT INTO item(id) SELECT id FROM added ON CONFLICT DO NOTHING"
        ),
        (
            "WITH added AS (INSERT INTO audit(id) VALUES(%s) ON CONFLICT DO NOTHING RETURNING id) "
            "INSERT INTO item(id) SELECT id FROM added"
        ),
        (
            "WITH first AS (INSERT INTO audit(id) VALUES(%s) RETURNING id), "
            "second AS (INSERT INTO item(id) SELECT id FROM first RETURNING id) SELECT id FROM second"
        ),
    ],
)
def test_each_data_modifying_cte_insert_requires_its_own_policy(query: str) -> None:
    findings = StoreInsertRequiresExplicitConflictPolicy().check(P, _source(query))
    assert len(findings) == 1
    assert findings[0].severity.value == "warning"


@pytest.mark.parametrize(
    "query",
    [
        "WITH added AS (INSERT INTO item(id) VALUES(%s) ON CONFLICT DO NOTHING RETURNING id) SELECT id FROM added",
        (
            "WITH added AS (INSERT INTO audit(id) VALUES(%s) ON CONFLICT DO NOTHING RETURNING id) "
            "INSERT INTO item(id) SELECT id FROM added ON CONFLICT(id) DO UPDATE SET id=EXCLUDED.id"
        ),
        "WITH changed AS (UPDATE item SET id=%s RETURNING id) SELECT id FROM changed",
    ],
)
def test_cte_explicit_insert_policies_and_non_insert_writes_are_not_findings(query: str) -> None:
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, _source(query)) == []


def test_replay_precedence_only_consumes_the_same_source_expression() -> None:
    source = _source("INSERT INTO item(id) VALUES(%s)", name="ensure").rstrip()
    source += "; await self.cursor.execute('INSERT INTO item(id) SELECT %s "
    source += "WHERE NOT EXISTS (SELECT 1 FROM item WHERE id=%s)')\n"
    findings = StoreInsertRequiresExplicitConflictPolicy().check(P, source)
    assert len(findings) == 1
    assert findings[0].line == 6
    assert findings[0].col == source.splitlines()[-1].rindex("'INSERT") + 1


@pytest.mark.parametrize(
    "expression",
    [
        'f"INSERT INTO item(id) VALUES(%s) {suffix}"',
        '"INSERT INTO item(id) VALUES(%s) " + suffix',
        '"INSERT INTO item(id) VALUES(%s) {policy}".format(policy=suffix)',
        'f"INSERT INTO item(id) VALUES({value})"',
        'f"WITH added AS (INSERT INTO item(id) VALUES(%s) {suffix} RETURNING id) SELECT id FROM added"',
    ],
)
def test_unresolved_sql_identifiers_do_not_prove_absent_conflict_policy(expression: str) -> None:
    query = "INSERT INTO item(id) VALUES(%s)"
    source = _source(query).replace("async def insert(self):", "async def insert(self, suffix, value):")
    source = source.replace(repr(query), expression)
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []


def test_static_value_braces_are_not_dynamic_sql_identifiers() -> None:
    source = _source("INSERT INTO item(id) VALUES('{policy}')")
    assert len(StoreInsertRequiresExplicitConflictPolicy().check(P, source)) == 1


_EXECUTE = "        await self.cursor.execute"
_IN_TRY = _source("INSERT INTO item(id) VALUES(%s)").replace(
    _EXECUTE, "        try:\n            await self.cursor.execute"
)


@pytest.mark.parametrize(
    ("imports", "caught"),
    [
        ("from psycopg.errors import UniqueViolation", "UniqueViolation"),
        ("from psycopg.errors import UniqueViolation as Taken", "Taken as error"),
        ("from psycopg import errors as psycopg_errors", "psycopg_errors.UniqueViolation"),
        ("import psycopg", "psycopg.errors.UniqueViolation"),
        ("from psycopg.errors import ForeignKeyViolation, UniqueViolation", "(ForeignKeyViolation, UniqueViolation)"),
    ],
)
def test_unique_violation_handler_around_the_write_is_a_duplicate_policy(imports: str, caught: str) -> None:
    source = f"{imports}\n{_IN_TRY}        except {caught}:\n            return\n"
    assert StoreInsertRequiresExplicitConflictPolicy().check(P, source) == []


@pytest.mark.parametrize(
    ("imports", "handlers"),
    [
        ("", "        except UniqueViolation:\n            return\n"),
        ("from app.errors import UniqueViolation", "        except UniqueViolation:\n            return\n"),
        ("from psycopg.errors import IntegrityError", "        except IntegrityError:\n            return\n"),
        ("from psycopg.errors import ForeignKeyViolation", "        except ForeignKeyViolation:\n            return\n"),
        ("", "        except Exception:\n            return\n"),
        ("", "        finally:\n            pass\n"),
    ],
)
def test_other_handlers_do_not_declare_a_duplicate_policy(imports: str, handlers: str) -> None:
    assert len(StoreInsertRequiresExplicitConflictPolicy().check(P, f"{imports}\n{_IN_TRY}{handlers}")) == 1


def test_an_insert_inside_the_handler_is_outside_its_protection() -> None:
    source = """from psycopg import AsyncCursor
from psycopg.errors import UniqueViolation
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor = cursor
    async def insert(self):
        try:
            await self.cursor.execute('SELECT 1')
        except UniqueViolation:
            await self.cursor.execute('INSERT INTO item(id) VALUES(%s)', (1,))
        else:
            await self.cursor.execute('INSERT INTO item(id) VALUES(%s)', (2,))
"""
    assert [finding.line for finding in StoreInsertRequiresExplicitConflictPolicy().check(P, source)] == [10, 12]


_MANAGED = """from contextlib import asynccontextmanager, suppress
from psycopg import AsyncCursor
from psycopg.errors import UniqueViolation
@asynccontextmanager
async def explained():
    try:
        yield
    except UniqueViolation as error:
        raise ItemExistsError from error
@asynccontextmanager
async def unexplained():
    try:
        pass
    except UniqueViolation:
        pass
    yield
@asynccontextmanager
async def recursive():
    async with recursive():
        yield
async def undecorated():
    try:
        yield
    except UniqueViolation:
        pass
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor = cursor
    async def insert(self, opened):
        MANAGER:
            await self.cursor.execute('INSERT INTO item(id) VALUES(%s)', (1,))
"""


def test_a_context_manager_declares_the_policy_only_when_it_catches_the_violation(subtests: pytest.Subtests) -> None:
    for manager, expected in [
        ("async with explained()", 0),
        ("async with explained(), opened", 0),
        ("with suppress(UniqueViolation)", 0),
        ("async with unexplained()", 1),
        ("async with recursive()", 1),
        ("async with undecorated()", 1),
        ("async with imported()", 1),
        ("async with opened", 1),
        ("with suppress(ValueError)", 1),
    ]:
        with subtests.test(manager=manager, expected=expected):
            findings = StoreInsertRequiresExplicitConflictPolicy().check(P, _MANAGED.replace("MANAGER", manager))
            assert len(findings) == expected


def test_a_shared_query_stays_a_finding_when_one_execution_is_unhandled() -> None:
    source = """from psycopg import AsyncCursor
from psycopg.errors import UniqueViolation
QUERY = 'INSERT INTO item(id) VALUES(%s)'
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor = cursor
    async def handled(self):
        try:
            await self.cursor.execute(QUERY, (1,))
        except UniqueViolation:
            return
    async def unhandled(self):
        await self.cursor.execute(QUERY, (2,))
"""
    assert [finding.line for finding in StoreInsertRequiresExplicitConflictPolicy().check(P, source)] == [3]


def _source_with_returning_composition(query: str) -> str:
    source = _source(query).replace("async def insert(self):", "async def insert(self, fields, suffix, target, value):")
    expression = f"{query!r}.format(fields=fields, suffix=suffix, target=target, value=value)"
    return source.replace(repr(query), expression)


@pytest.mark.parametrize(
    "query",
    [
        "INSERT INTO item(id) VALUES(%s) RETURNING {fields}",
        "INSERT INTO item(id) VALUES(%s) RETURNING id, {fields}",
        "INSERT INTO item(id) VALUES(%s) RETURNING json_build_object({fields})",
        (
            "WITH added AS (INSERT INTO audit(id) VALUES(%s) RETURNING {fields}) "
            "INSERT INTO item(id) SELECT id FROM added ON CONFLICT DO NOTHING"
        ),
    ],
)
def test_unresolved_insert_returning_fields_cannot_supply_conflict_policy(query: str) -> None:
    source = _source_with_returning_composition(query)
    findings = StoreInsertRequiresExplicitConflictPolicy().check(P, source)
    assert len(findings) == 1
    assert findings[0].severity.value == "warning"


def test_returning_fields_do_not_resolve_other_insert_policy_ambiguity(subtests: pytest.Subtests) -> None:
    for query in [
        "INSERT INTO item(id) VALUES(%s) {suffix} RETURNING {fields}",
        "INSERT INTO {target}(id) VALUES(%s) RETURNING {fields}",
        "INSERT INTO item(id) VALUES({value}) RETURNING {fields}",
        "INSERT INTO item(id) SELECT %s {suffix} RETURNING {fields}",
        (
            "INSERT INTO item(id) VALUES(%s) RETURNING "
            "(WITH nested AS (INSERT INTO audit(id) VALUES({value}) RETURNING id) SELECT id FROM nested)"
        ),
        (
            "WITH added AS (INSERT INTO {target}(id) VALUES(%s) RETURNING {fields}) "
            "INSERT INTO item(id) SELECT id FROM added ON CONFLICT DO NOTHING"
        ),
        "INSERT INTO item(id) VALUES(%s) ON CONFLICT DO NOTHING RETURNING {fields}",
        "INSERT INTO item(id) VALUES(%s) RETURNING (",
    ]:
        with subtests.test(query=query):
            assert StoreInsertRequiresExplicitConflictPolicy().check(P, _source_with_returning_composition(query)) == []


def test_nested_insert_returning_fields_use_the_nested_insert_boundary() -> None:
    query = (
        "INSERT INTO item(id) VALUES(%s) ON CONFLICT DO NOTHING RETURNING "
        "(WITH nested AS (INSERT INTO audit(id) VALUES(%s) RETURNING {fields}) SELECT id FROM nested)"
    )
    assert len(StoreInsertRequiresExplicitConflictPolicy().check(P, _source_with_returning_composition(query))) == 1


@pytest.mark.parametrize(
    ("query", "advice"),
    [
        ("INSERT INTO item(id) VALUES(%s)", "make the write idempotent"),
        ("INSERT INTO item(id) VALUES(%s) RETURNING id", "DO NOTHING returns no row on conflict"),
    ],
)
def test_message_matches_returning_shape(query: str, advice: str) -> None:
    findings = StoreInsertRequiresExplicitConflictPolicy().check(P, _source(query))
    assert len(findings) == 1
    assert advice in findings[0].message
