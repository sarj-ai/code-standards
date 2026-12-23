from pathlib import Path
from textwrap import indent

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.require_explicit_psycopg_transaction import RequireExplicitPsycopgTransaction


def _source(body: str, *, transaction: str = "", annotation: str = "AsyncConnectionPool") -> str:
    return (
        "from psycopg_pool import AsyncConnectionPool\n"
        f"async def save(pool: {annotation}):\n"
        f"    async with pool.connection() as conn{transaction}, conn.cursor() as cur:\n"
        + indent(body, "        ")
        + "\n"
    )


_WRITES = 'await cur.execute("INSERT INTO items VALUES (1)")\nawait cur.execute("UPDATE totals SET n = n + 1")'
_LOCK = 'await cur.execute("SELECT id FROM items FOR UPDATE")\nawait cur.execute("UPDATE items SET n = 1")'
_ADVISORY_READ = 'await conn.execute("SELECT pg_advisory_xact_lock(1)")'
_WRITE = 'await cur.execute("INSERT INTO items VALUES (1)")'
_ADVISORY = f"{_ADVISORY_READ}\n{_WRITE}"
CASES = (
    EvaluationCase("two-writes", Language.PYTHON, _source(_WRITES), ExpectedOutcome.MATCH),
    EvaluationCase("locking-read", Language.PYTHON, _source(_LOCK), ExpectedOutcome.MATCH),
    EvaluationCase("explicit-transaction", Language.PYTHON, _source(_WRITES, transaction=", conn.transaction()")),
    EvaluationCase("protected-lock", Language.PYTHON, _source(_LOCK, transaction=", conn.transaction()")),
    EvaluationCase("single-write", Language.PYTHON, _source('await cur.execute("UPDATE items SET n = 1")')),
    EvaluationCase(
        "read-then-write",
        Language.PYTHON,
        _source('await cur.execute("SELECT id FROM items")\nawait cur.execute("UPDATE items SET n = 1")'),
    ),
    EvaluationCase(
        "exclusive-branches",
        Language.PYTHON,
        _source(
            'if replace:\n    await cur.execute("UPDATE items SET n = 1")\nelse:\n    await cur.execute("INSERT INTO items VALUES (1)")'
        ),
    ),
    EvaluationCase(
        "terminated-branch",
        Language.PYTHON,
        _source(
            'if replace:\n    await cur.execute("UPDATE items SET n = 1")\n    return\nawait cur.execute("INSERT INTO items VALUES (1)")'
        ),
    ),
    EvaluationCase(
        "branch-followed-by-write",
        Language.PYTHON,
        _source(
            'if replace:\n    await cur.execute("UPDATE items SET n = 1")\nawait cur.execute("INSERT INTO items VALUES (1)")'
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "atomic-cte",
        Language.PYTHON,
        _source(
            'await cur.execute("WITH picked AS (SELECT id FROM items FOR UPDATE) UPDATE items SET n = 1 FROM picked WHERE items.id = picked.id")'
        ),
    ),
    EvaluationCase("sql-comment", Language.PYTHON, _source('await cur.execute("SELECT 1 -- FOR UPDATE")')),
    EvaluationCase("sql-string", Language.PYTHON, _source("await cur.execute(\"SELECT 'FOR UPDATE'\")")),
    EvaluationCase(
        "executemany-and-write",
        Language.PYTHON,
        _source(
            _WRITES.replace(
                'cur.execute("INSERT INTO items VALUES (1)")', 'cur.executemany("INSERT INTO items VALUES (%s)", rows)'
            )
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("unproven-pool", Language.PYTHON, _source(_WRITES, annotation="OtherPool")),
    EvaluationCase(
        "connection-alias",
        Language.PYTHON,
        _source("alias = conn\nasync with alias.transaction():\n" + indent(_WRITES, "    ")),
    ),
    EvaluationCase(
        "cursor-alias",
        Language.PYTHON,
        _source("alias = cur\n" + _WRITES.replace("cur.", "alias.")),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "wrong-transaction",
        Language.PYTHON,
        _source(_WRITES, transaction=", unrelated.transaction()"),
        ExpectedOutcome.MATCH,
    ),
    *(
        EvaluationCase(case_id, Language.PYTHON, _source(f"async with {helper}:\n" + indent(_WRITES, "    ")), expected)
        for case_id, helper, expected in (
            ("helper-class-transaction", "PipelineTransaction(conn).opened() as control", ExpectedOutcome.NO_MATCH),
            ("helper-function-transaction", "database.open_transaction(connection=conn)", ExpectedOutcome.NO_MATCH),
            ("helper-other-connection", "PipelineTransaction(unrelated).opened()", ExpectedOutcome.MATCH),
            ("helper-without-transaction-name", "Pipeline(conn).opened()", ExpectedOutcome.MATCH),
            ("helper-table-name", "TransactionTable(conn).opened()", ExpectedOutcome.MATCH),
        )
    ),
    EvaluationCase(
        "expired-helper-transaction",
        Language.PYTHON,
        _source("async with PipelineTransaction(conn).opened():\n    pass\n" + _WRITES),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "expired-transaction",
        Language.PYTHON,
        _source("async with conn.transaction():\n    pass\n" + _WRITES),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("nested-function", Language.PYTHON, _source("async def deferred():\n" + indent(_WRITES, "    "))),
    EvaluationCase("rebound-cursor", Language.PYTHON, _source("cur = unrelated\n" + _WRITES)),
    EvaluationCase("malformed-python", Language.PYTHON, "async def save(:"),
    EvaluationCase("commit-after-writes", Language.PYTHON, _source(_WRITES + "\nawait conn.commit()")),
    EvaluationCase("commit-after-lock", Language.PYTHON, _source(_LOCK + "\nawait conn.commit()")),
    EvaluationCase(
        "commit-between-writes",
        Language.PYTHON,
        _source(_WRITES.replace("\n", "\nawait conn.commit()\n") + "\nawait conn.commit()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "commit-between-lock-and-write",
        Language.PYTHON,
        _source(_LOCK.replace("\n", "\nawait conn.commit()\n")),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "commit-on-one-branch",
        Language.PYTHON,
        _source(_WRITES + "\nif done:\n    await conn.commit()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "commit-on-other-connection",
        Language.PYTHON,
        _source(_WRITES + "\nawait unrelated.commit()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "return-before-commit",
        Language.PYTHON,
        _source(_WRITES + "\nreturn\nawait conn.commit()"),
        ExpectedOutcome.MATCH,
    ),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    diagnostics = RequireExplicitPsycopgTransaction().check(Path("repository.py"), case.source)
    assert len(diagnostics) == (1 if case.expected is ExpectedOutcome.MATCH else 0)


def test_documented_examples() -> None:
    verify_native_rule(RequireExplicitPsycopgTransaction, analyze)


@pytest.mark.parametrize(
    ("query", "locks"),
    [
        pytest.param("SELECT pg_advisory_xact_lock(hashtext('items'))", True, id="nested-key"),
        pytest.param("SELECT PG_CATALOG.PG_ADVISORY_XACT_LOCK(1, 2) AS held", True, id="qualified-alias"),
        pytest.param('SELECT "pg_catalog"."pg_advisory_xact_lock_shared"(1)', True, id="quoted-shared"),
        pytest.param("SELECT pg_advisory_xact_lock_shared(1, 2)", True, id="shared-pair"),
        pytest.param("SELECT pg_advisory_lock(1)", False, id="session-lock"),
        pytest.param("SELECT pg_try_advisory_xact_lock(1)", False, id="try-lock"),
        pytest.param("SELECT app.pg_advisory_xact_lock(1)", False, id="unrelated-schema"),
        pytest.param('SELECT "PG_CATALOG".pg_advisory_xact_lock(1)', False, id="quoted-schema-case"),
        pytest.param('SELECT "PG_ADVISORY_XACT_LOCK"(1)', False, id="quoted-function-case"),
        pytest.param("SELECT other_pg_advisory_xact_lock(1)", False, id="lookalike"),
        pytest.param("SELECT pg_advisory_xact_loc\N{KELVIN SIGN}(1)", False, id="unicode-lookalike"),
        pytest.param("SELECT pg_advisory_xact_lock()", False, id="wrong-arity"),
        pytest.param("SELECT 1 -- pg_advisory_xact_lock(1)", False, id="comment"),
        pytest.param("SELECT 'pg_advisory_xact_lock(1)'", False, id="string"),
        pytest.param("SELECT CASE WHEN false THEN pg_advisory_xact_lock(1) END", False, id="conditional"),
        pytest.param("WITH unused AS (SELECT pg_advisory_xact_lock(1)) SELECT 1", False, id="unused-cte"),
        pytest.param("SELECT pg_advisory_xact_lock(id) FROM items", False, id="possibly-empty-source"),
        pytest.param("SELECT pg_advisory_xact_lock(1) WHERE false", False, id="filtered"),
        pytest.param("SELECT pg_advisory_xact_lock(1) LIMIT 0", False, id="limited"),
        pytest.param("SELECT pg_advisory_xact_lock(1), generate_series(1, 0)", False, id="empty-projection"),
        pytest.param("SELECT pg_advisory_xact_lock(", False, id="malformed-sql"),
    ],
)
def test_advisory_lock_projection(query: str, locks: bool) -> None:
    source = _source(f"await conn.execute({query!r})\n{_WRITE}")
    diagnostics = RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)
    assert [(item.line, item.col) for item in diagnostics] == ([(4, 15)] if locks else [])


@pytest.mark.parametrize(
    ("source", "line", "column"),
    [
        pytest.param(_source(_ADVISORY, transaction=", conn.transaction()"), None, None, id="explicit-transaction"),
        pytest.param(_source(f"{_ADVISORY}\nawait conn.commit()"), None, None, id="final-commit"),
        pytest.param(_source(f"{_ADVISORY_READ}\nawait conn.commit()\n{_WRITE}"), 4, 15, id="commit-between"),
        pytest.param(_source(_ADVISORY_READ), None, None, id="lock-alone"),
        pytest.param(_source(f"{_ADVISORY_READ}\nreturn\n{_WRITE}"), None, None, id="early-return"),
        pytest.param(
            _source(
                'await cur.execute("WITH held AS (SELECT pg_advisory_xact_lock(1)) INSERT INTO items SELECT 1 FROM held")'
            ),
            None,
            None,
            id="single-sql-statement",
        ),
        pytest.param(
            _source(_ADVISORY_READ)
            + f"    async with pool.connection() as other, other.cursor() as cur:\n        {_WRITE}\n",
            None,
            None,
            id="different-connections",
        ),
        pytest.param(
            _source(f"async with pool.connection() as other, other.transaction():\n{indent(_ADVISORY, '    ')}"),
            5,
            19,
            id="transaction-on-other-connection",
        ),
    ],
)
def test_advisory_lock_uses_connection_transaction(source: str, line: int | None, column: int | None) -> None:
    diagnostics = RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)
    expected = [] if line is None else [(line, column)]
    assert [(item.line, item.col) for item in diagnostics] == expected


@pytest.mark.parametrize("path", ["tests/test_repository.py", "conftest.py", "generated/repository_pb2.py"])
@pytest.mark.parametrize("body", [_WRITES, _ADVISORY], ids=["multiple-writes", "advisory-lock"])
def test_excluded_files(path: str, body: str) -> None:
    assert not RequireExplicitPsycopgTransaction().check(Path(path), _source(body))


@pytest.mark.parametrize("body", [_LOCK, _ADVISORY], ids=["row-lock", "advisory-lock"])
def test_suppression_is_exact_and_diagnostics_are_stable(body: str) -> None:
    source = _source(body.replace("\n", "  # sarj-noqa: SARJ462\n", 1))
    rule = RequireExplicitPsycopgTransaction()
    assert not rule.check(Path("repository.py"), source)
    source = source.replace("SARJ462", "SARJ415")
    assert [(item.line, item.col) for item in rule.check(Path("repository.py"), source)] == [(4, 15)]
    assert rule.check(Path("repository.py"), source) == rule.check(Path("repository.py"), source)


@pytest.mark.parametrize(
    "write",
    [
        "UPDATE items SET {assignments:q}",
        "UPDATE items SET n = {n} WHERE {condition:q}",
        "UPDATE {table:i} SET n = {n}",
        "INSERT INTO {table:i} (n) VALUES ({n})",
        "INSERT INTO items (n) VALUES ({n}) RETURNING {fields:q}",
        "DELETE FROM items WHERE n = {n} {more:q}",
        "{prefix:q} DELETE FROM items WHERE n = {n}",
    ],
)
def test_a_write_with_spliced_sql_is_still_a_write(write: str) -> None:
    source = _source(f'{_WRITE}\nawait cur.execute(t"{write}")')
    assert len(RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)) == 1


def test_a_read_with_spliced_sql_is_not_a_write() -> None:
    read = 'await cur.execute(t"SELECT {fields:q} FROM items WHERE {condition:q} {page:q}")'
    source = _source(f"{_WRITE}\n{read}")
    assert RequireExplicitPsycopgTransaction().check(Path("repository.py"), source) == []


def test_injected_class_pool_and_module_sql_constant() -> None:
    source = """from psycopg_pool import AsyncConnectionPool as Pool
from psycopg.sql import SQL
QUERY = SQL("SELECT id FROM items FOR UPDATE")
class Repository:
    def __init__(self, pool: Pool):
        self.pool = pool
    async def save(self):
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(QUERY)
            await cur.execute("UPDATE items SET n = 1")
"""
    assert len(RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)) == 1


def test_injected_class_pool_and_advisory_sql_constant() -> None:
    source = """from typing import TYPE_CHECKING
from psycopg.sql import SQL
if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool as Pool
QUERY = "SELECT pg_advisory_xact_lock(hashtext('items'))"
class Repository:
    def __init__(self, pool: Pool):
        self.pool = pool
    async def save(self):
        async with self.pool.connection() as conn, conn.cursor() as cur:
            lock = SQL(QUERY)
            await conn.execute(lock)
            await cur.execute("INSERT INTO items VALUES (1)")
"""
    diagnostics = RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)
    assert [(item.line, item.col) for item in diagnostics] == [(12, 19)]


def test_separate_connections_do_not_share_write_history() -> None:
    source = _source('await cur.execute("UPDATE items SET n = 1")')
    source += '    async with pool.connection() as conn:\n        await conn.execute("UPDATE totals SET n = 1")\n'
    assert not RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)


@pytest.mark.parametrize(
    "body",
    [
        'await cur.execute("SELECT id FROM items FOR UPDATE")',
        'callback = lambda: cur.execute("UPDATE items SET n = 1")\nawait cur.execute("UPDATE totals SET n = 1")',
        'await cur.execute("INSERT INTO items VALUES (1); UPDATE totals SET n = 1")',
        'await cur.execute("SELECT id FROM items FOR UPDATE")\nreturn\nawait cur.execute("UPDATE items SET n = 1")',
        'if False:\n    await cur.execute("UPDATE items SET n = 1")\nawait cur.execute("UPDATE totals SET n = 1")',
    ],
)
def test_no_multi_statement_atomicity_requirement(body: str) -> None:
    assert not RequireExplicitPsycopgTransaction().check(Path("repository.py"), _source(body))


def test_three_writes_have_one_actionable_diagnostic() -> None:
    source = _source(
        'await cur.execute("INSERT INTO items VALUES (1)")\nawait cur.execute("UPDATE totals SET n = 1")\nawait cur.execute("DELETE FROM old_items")'
    )
    assert len(RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)) == 1


def test_sync_connection_parameter_and_import_alias() -> None:
    source = """import psycopg as pg
def save(conn: pg.Connection):
    conn.execute("INSERT INTO items VALUES (1)")
    conn.execute("DELETE FROM old_items")
"""
    assert len(RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)) == 1


def test_generated_header_excludes_finding() -> None:
    assert not RequireExplicitPsycopgTransaction().check(Path("repository.py"), "# @generated\n" + _source(_WRITES))


def test_parameter_shadows_module_sql_constant() -> None:
    source = """from psycopg_pool import AsyncConnectionPool
QUERY = "UPDATE items SET n = 1"
async def save(pool: AsyncConnectionPool, QUERY: str):
    async with pool.connection() as conn:
        await conn.execute(QUERY)
        await conn.execute("UPDATE totals SET n = 1")
"""
    assert not RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)


def test_injected_owner_and_transaction_rules_have_distinct_responsibilities(tmp_path: Path) -> None:
    path = tmp_path / "repository.py"
    path.write_text("""from psycopg_pool import AsyncConnectionPool
class Repository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool
    async def save(self):
        async with self.pool.connection() as conn:
            await conn.execute("INSERT INTO items VALUES (1)")
            await conn.execute("UPDATE totals SET n = 1")
""")
    diagnostics = analyze(
        ["no-psycopg-execution-outside-injected-owner", "require-explicit-psycopg-transaction"], [path]
    )
    assert [item.code for item in diagnostics] == ["SARJ462"]


def test_commit_after_nested_cursor_block_exempts_sequential_writes() -> None:
    source = """from psycopg_pool import AsyncConnectionPool
async def clear(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        async with conn.cursor() as cursor:
            await cursor.execute("DELETE FROM users")
            await cursor.execute("DELETE FROM roles")
        await conn.commit()
"""
    assert not RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)


def _try(body: str, clauses: dict[str, str]) -> str:
    return (
        "try:\n"
        + indent(body, "    ")
        + "".join(f"\n{head}:\n" + indent(block, "    ") for head, block in clauses.items())
    )


_HANDLED = {"except ValueError": "pass"}


@pytest.mark.parametrize(
    ("body", "line"),
    [
        pytest.param(
            _try(f"{_ADVISORY}\nreturn", {"except ValueError": "await conn.rollback()"}), 5, id="lock-and-write"
        ),
        pytest.param(_try(_WRITES, _HANDLED), 6, id="multiple-writes"),
        pytest.param(_try(_ADVISORY, {"except* ValueError": "pass"}), 5, id="try-star"),
        pytest.param(_try(_ADVISORY_READ, {"except ValueError": "raise", "else": _WRITE}), 5, id="write-in-else"),
        pytest.param(f"{_ADVISORY_READ}\n" + _try("pass", {"except ValueError": _WRITE}), 4, id="lock-before-try"),
        pytest.param(_try(f"{_ADVISORY}\nraise ValueError", _HANDLED), 5, id="caught-raise"),
        pytest.param(_try(f"{_ADVISORY}\nraise ValueError", {"finally": "pass"}), 5, id="uncaught-raise"),
        pytest.param(
            _try("async with conn.transaction():\n" + indent(_ADVISORY, "    "), _HANDLED), None, id="protected"
        ),
        pytest.param(_try(_ADVISORY_READ, {"except ValueError": _WRITE}), None, id="handler-only-write"),
        pytest.param(
            _try(
                'await conn.execute("SELECT 1")',
                {"except ValueError": _WRITE, "except KeyError": 'await cur.execute("UPDATE totals SET n = 1")'},
            ),
            None,
            id="exclusive-handlers",
        ),
        pytest.param(
            f"{_ADVISORY_READ}\n" + _try("cur = unrelated", {"except ValueError": _WRITE}), None, id="rebound-in-body"
        ),
        pytest.param(_try(f"{_ADVISORY_READ}\nreturn", _HANDLED) + f"\n{_WRITE}", None, id="early-return"),
        pytest.param(_try(_ADVISORY, _HANDLED) + "\nawait conn.commit()", None, id="commit-after-try"),
        pytest.param(_try(_ADVISORY, {"finally": "await conn.commit()"}), None, id="commit-in-finally"),
        pytest.param(
            _try(f"{_ADVISORY}\nif skipped:\n    raise ValueError", _HANDLED) + "\nawait conn.commit()",
            None,
            id="commit-after-caught-raise",
        ),
        pytest.param(
            _try(
                f"{_ADVISORY_READ}\nasync with pool.connection() as other, other.cursor() as cur:\n    {_WRITE}",
                _HANDLED,
            ),
            None,
            id="different-connections",
        ),
        pytest.param(
            _try(
                'await cur.execute("WITH held AS (SELECT pg_advisory_xact_lock(1)) INSERT INTO items SELECT 1 FROM held")',
                _HANDLED,
            ),
            None,
            id="atomic-cte",
        ),
        *(
            pytest.param(_try(f'await conn.execute("{query}")\n{_WRITE}', _HANDLED), None, id=case_id)
            for case_id, query in (
                ("try-lock", "SELECT pg_try_advisory_xact_lock(1)"),
                ("session-lock", "SELECT pg_advisory_lock(1)"),
                ("commented-lock", "SELECT 1 -- pg_advisory_xact_lock(1)"),
                ("malformed-sql", "SELECT pg_advisory_xact_lock("),
            )
        ),
    ],
)
def test_try_statement_paths(body: str, line: int | None) -> None:
    diagnostics = RequireExplicitPsycopgTransaction().check(Path("repository.py"), _source(body))
    assert [item.line for item in diagnostics] == ([] if line is None else [line])


_STORE = """from typing import TYPE_CHECKING
from psycopg import errors
from psycopg.rows import class_row
from psycopg.sql import SQL
if TYPE_CHECKING:
    from psycopg import AsyncConnection
    from psycopg_pool import AsyncConnectionPool
_FIELDS = SQL("id, name")
_SERIALIZE = SQL("SELECT pg_advisory_xact_lock(HASHTEXTEXTENDED('window_default:' || %s, 0))")
class Store:
    def __init__(self, pool: AsyncConnectionPool[AsyncConnection]) -> None:
        self.pool = pool
    async def ensure(self, organization_id: str) -> object:
        if (existing := await self.find(organization_id)) is not None:
            return existing
        try:
            async with self.pool.connection() as conn, conn.cursor(row_factory=class_row(dict)) as cur:
                await cur.execute(_SERIALIZE, (organization_id,))
                await cur.execute(
                    SQL(\"\"\"
                    WITH promoted AS (
                        UPDATE window SET is_default = TRUE WHERE organization_id = %(organization_id)s RETURNING *
                    ), inserted AS (
                        INSERT INTO window (organization_id, is_default) SELECT %(organization_id)s, TRUE
                        WHERE NOT EXISTS (SELECT 1 FROM promoted) ON CONFLICT DO NOTHING RETURNING *
                    )
                    SELECT {fields} FROM promoted UNION ALL SELECT {fields} FROM inserted
                    \"\"\").format(fields=_FIELDS),
                    {"organization_id": organization_id},
                )
                if (created := await cur.fetchone()) is not None:
                    return created
        except errors.UniqueViolation:
            await conn.rollback()
        except errors.ForeignKeyViolation as error:
            raise LookupError(organization_id) from error
        return await self.find(organization_id)
"""


@pytest.mark.parametrize(
    ("transaction", "lines"),
    [("", [18]), (" conn.transaction(),", [])],
    ids=["autocommit-releases-lock", "explicit-transaction"],
)
def test_injected_store_lock_and_cte_inside_try(transaction: str, lines: list[int]) -> None:
    source = _STORE.replace(" conn.cursor(row_factory", f"{transaction} conn.cursor(row_factory")
    diagnostics = RequireExplicitPsycopgTransaction().check(Path("repository.py"), source)
    assert [item.line for item in diagnostics] == lines
