import ast
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit
from sarj_python_lint.rules._store_sql import store_queries
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import (
    NoPsycopgExecutionOutsideInjectedOwner,
    psycopg_execution_calls,
)


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: str = "app/store.py"):
    return NoPsycopgExecutionOutsideInjectedOwner().check(Path(path), source)


@pytest.mark.parametrize("example", tuple(NoPsycopgExecutionOutsideInjectedOwner.public_examples().values()))
def test_deep_annotation_preserves_injected_and_external_owner_examples(example: RuleExample) -> None:
    annotation = " | ".join(["str"] * 3001 + ["None"])
    source = f"{example.focus_source}\nclass AnnotationCarrier:\n    payload: {annotation}\n"
    assert len(_check(source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize(
    "source",
    [
        """
from psycopg import Connection

def mark(conn: Connection):
    conn.execute("UPDATE calls SET retry = true")
""",
        """
from psycopg_pool import AsyncConnectionPool

async def mark(pool: AsyncConnectionPool):
    async with pool.connection() as conn, conn.cursor() as cursor:
        await cursor.executemany("INSERT INTO calls VALUES (%s)", [(1,)])
""",
        """
import psycopg as pg

def mark(conn: pg.Connection):
    alias = conn
    alias.execute("DELETE FROM calls")
""",
        """
from typing import Annotated
from psycopg import Connection as DbConnection

def mark(conn: Annotated[DbConnection | None, "database"]):
    if conn is not None:
        conn.execute("UPDATE calls SET retry = true")
""",
        """
import psycopg

def mark(dsn: str):
    conn = psycopg.connect(dsn)
    cursor = conn.cursor()
    cursor.execute("UPDATE calls SET retry = true")
""",
        """
import psycopg.sql

def mark(dsn: str):
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE calls SET retry = true")
""",
        """
import typing

if typing.TYPE_CHECKING:
    from psycopg import Connection as DbConnection

def mark(conn: "DbConnection"):
    conn.execute("UPDATE calls SET retry = true")
""",
        """
from psycopg_pool import ConnectionPool

def mark(dsn: str):
    pool = ConnectionPool(dsn)
    with pool.connection() as conn:
        conn.execute("UPDATE calls SET retry = true")
""",
    ],
)
def test_reports_import_proven_external_psycopg_execution(source: str) -> None:
    [finding] = _check(source)
    assert finding.code == "SARJ415"
    assert finding.severity.value == "error"


@pytest.mark.parametrize(
    "source",
    [
        """
from psycopg_pool import AsyncConnectionPool

class Store:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def mark(self):
        async with self.pool.connection() as conn, conn.cursor() as cursor:
            await cursor.execute("UPDATE calls SET retry = true")
""",
        """
from psycopg import Connection

class Store:
    def __init__(self, connection: Connection, /):
        self.connection: Connection = connection

    def mark(self):
        self.connection.execute("UPDATE calls SET retry = true")
""",
    ],
)
def test_allows_execution_owned_by_constructor_injection(source: str) -> None:
    assert _check(source) == []


def test_does_not_trust_unimported_or_unrelated_database_lookalikes() -> None:
    local = """
class Connection: ...

def run(conn: Connection):
    conn.execute(job)
"""
    unrelated = """
from vendor.client import ConnectionPool

def run(pool: ConnectionPool):
    with pool.connection() as conn:
        conn.execute(job)
"""
    assert _check(local) == []
    assert _check(unrelated) == []


def test_rebinding_clears_psycopg_origin() -> None:
    source = """
from psycopg import Connection

def run(conn: Connection, executor):
    conn = executor
    conn.execute(job)
"""
    assert _check(source) == []


def test_later_binding_does_not_hide_earlier_external_execution() -> None:
    source = """
from psycopg import Connection

def run(conn: Connection, executor):
    conn.execute("SELECT id FROM calls")
    conn = executor
"""
    assert len(_check(source)) == 1


def test_control_flow_keeps_only_origins_shared_by_every_exit() -> None:
    source = """
from psycopg import Connection

def run(conn: Connection, executor, enabled: bool):
    if enabled:
        current = conn
    else:
        current = executor
    current.execute(job)
"""
    assert _check(source) == []


def test_nested_scope_is_analyzed_once_without_inheriting_parent_bindings() -> None:
    source = """
from psycopg import Connection

def outer(conn: Connection):
    if enabled:
        def inner(other: Connection):
            other.execute("SELECT id FROM calls")
"""
    findings = _check(source)
    assert len(findings) == 1


def test_constructor_proof_is_direct_and_source_ordered() -> None:
    conditional = """
from psycopg_pool import ConnectionPool

class Store:
    def __init__(self, pool: ConnectionPool, enabled: bool):
        if enabled:
            self.pool = pool

    def run(self):
        self.pool.execute("SELECT id FROM calls")
"""
    rebound = """
from psycopg_pool import ConnectionPool

class Store:
    def __init__(self, pool: ConnectionPool, fallback):
        pool = fallback
        self.pool = pool

    def run(self):
        self.pool.execute("SELECT id FROM calls")
"""
    duplicate = """
from psycopg_pool import ConnectionPool

class Store:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool
    def __init__(self, pool: ConnectionPool):
        self.pool = pool
    def run(self):
        self.pool.execute("SELECT id FROM calls")
"""
    assert _check(conditional) == []
    assert _check(rebound) == []
    assert _check(duplicate) == []


def test_later_attribute_mutation_revokes_constructor_ownership_proof() -> None:
    source = """
from psycopg_pool import ConnectionPool

class Store:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def replace(self, value):
        self.pool = value

    def run(self):
        self.pool.execute("SELECT id FROM calls")
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_store.py",
        "tests/conftest.py",
        "migrations/001_backfill.py",
        "scripts/backfill.py",
        "tools/seed.py",
    ],
)
def test_excludes_intentional_test_and_operational_owners(path: str) -> None:
    source = """
from psycopg import Connection

def run(conn: Connection):
    conn.execute("UPDATE calls SET retry = true")
"""
    assert _check(source, path) == []


def test_excludes_literal_connection_probe_without_exempting_generic_checks() -> None:
    probe = """
from psycopg import Connection

def start(conn: Connection):
    conn.execute("SELECT 1;")
"""
    write = probe.replace("start", "check").replace("SELECT 1;", "DELETE FROM calls")
    assert _check(probe) == []
    assert len(_check(write)) == 1


def test_exact_suppression_applies_only_to_sarj415() -> None:
    suppressed = """
from psycopg import Connection

def run(conn: Connection):
    conn.execute("SELECT id FROM calls")  # sarj-noqa: SARJ415 - driver contract probe
"""
    unrelated = suppressed.replace("SARJ415", "SARJ999")
    assert _check(suppressed) == []
    assert len(_check(unrelated)) == 1


def test_ignores_generated_and_malformed_source() -> None:
    generated = """
# Generated by sqlacodegen
from psycopg import Connection
def run(conn: Connection):
    conn.execute("SELECT id FROM calls")
"""
    assert _check(generated) == []
    assert _check("def incomplete(") == []


def test_only_unwraps_supported_annotation_wrappers() -> None:
    generic_connection = """
from psycopg import Connection

def run(conn: Connection[tuple]):
    conn.execute("SELECT id FROM calls")
"""
    containing_wrapper = """
from psycopg import Connection

class Batch: ...

def run(batch: Batch[Connection]):
    batch.execute(job)
"""
    mixed_union = """
from psycopg import Connection
from vendor import Executor

def run(value: Connection | Executor):
    value.execute(job)
"""
    assert len(_check(generic_connection)) == 1
    assert _check(containing_wrapper) == []
    assert _check(mixed_union) == []


def test_ambiguous_aliases_and_shadowed_imports_abstain() -> None:
    ambiguous_alias = """
from psycopg import Connection

Db = str
def run(value: Db):
    value.execute(job)
Db = Connection
"""
    shadowed_parameter = """
from psycopg import Connection

def run(Connection):
    conn = Connection()
    conn.execute(job)
"""
    shadowed_class = """
from psycopg import Connection

class Connection: ...
def run():
    conn = Connection()
    conn.execute(job)
"""
    assert _check(ambiguous_alias) == []
    assert _check(shadowed_parameter) == []
    assert _check(shadowed_class) == []


def test_tracks_global_and_constructor_local_psycopg_owners() -> None:
    global_pool = """
from psycopg_pool import ConnectionPool

pool = ConnectionPool("postgresql://db")
def run():
    with pool.connection() as conn:
        conn.execute("SELECT id FROM calls")
"""
    constructor_alias = """
from psycopg_pool import ConnectionPool

class Store:
    def __init__(self):
        pool = ConnectionPool("postgresql://db")
        self.pool = pool

    def run(self):
        with self.pool.connection() as conn:
            conn.execute("SELECT id FROM calls")
"""
    assert len(_check(global_pool)) == 1
    assert len(_check(constructor_alias)) == 1


def test_reflective_attribute_mutation_revokes_owner_proof() -> None:
    source = """
from psycopg_pool import ConnectionPool

class Store:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

    def replace(self, value):
        setattr(self, "pool", value)

    def run(self):
        self.pool.execute("SELECT id FROM calls")
"""
    assert _check(source) == []
    dynamic = source.replace('setattr(self, "pool", value)', "setattr(self, name, value)")
    assert _check(dynamic) == []


def test_non_fallthrough_branches_do_not_pollute_reachable_state() -> None:
    source = """
from psycopg import Connection

def run(conn: Connection, other, stop: bool):
    if stop:
        conn = other
        return
    conn.execute("SELECT id FROM calls")
"""
    dead = source.replace(
        '    conn.execute("SELECT id FROM calls")', '    return\n    conn.execute("SELECT id FROM calls")'
    )
    assert len(_check(source)) == 1
    assert _check(dead) == []


@pytest.mark.parametrize(
    ("relative_path", "expected"),
    [
        ("python/scripts/validate_rows.py", 0),
        ("python/app/scripts/validate_rows.py", 1),
    ],
)
def test_native_analysis_classifies_absolute_paths_relative_to_repository(
    tmp_path: Path, relative_path: str, expected: int
) -> None:
    (tmp_path / ".git").mkdir()
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True)
    path.write_text(
        """from psycopg import Connection

def read(conn: Connection):
    conn.execute('SELECT * FROM rows')
""",
        encoding="utf-8",
    )
    findings = analyze([NoPsycopgExecutionOutsideInjectedOwner.id], [path], root=tmp_path)
    assert len(findings) == expected


def test_operational_exclusion_does_not_hide_nested_application_modules() -> None:
    source = """
from psycopg import Connection

def run(conn: Connection):
    conn.execute("SELECT id FROM calls")
"""
    assert _check(source, "scripts/backfill.py") == []
    assert _check(source, "python/scripts/backfill.py") == []
    assert len(_check(source, "app/tools/store.py")) == 1
    assert len(_check(source, "app/admin/users.py")) == 1


def test_health_exclusion_does_not_hide_unrelated_writes() -> None:
    source = """
from psycopg import Connection

def ping_customer(conn: Connection):
    conn.execute("DELETE FROM customers")

def health_record_update(conn: Connection):
    conn.execute("UPDATE health_records SET checked = true")
"""
    assert len(_check(source)) == 2


def test_all_binding_forms_shadow_imported_database_constructors() -> None:
    sources = [
        """
from psycopg import Connection
def run():
    from vendor import Connection
    conn = Connection()
    conn.execute(job)
""",
        """
from psycopg import Connection
def run(factories):
    for Connection in factories:
        conn = Connection()
        conn.execute(job)
""",
        """
from psycopg import Connection
def run(factory):
    with factory as Connection:
        conn = Connection()
        conn.execute(job)
""",
        """
from psycopg import Connection
def run(factories):
    return [Connection().execute(job) for Connection in factories]
""",
        """
from psycopg import Connection
def run(factory):
    if (Connection := factory):
        Connection().execute(job)
""",
        """
from psycopg import Connection
def run():
    try:
        work()
    except Error as Connection:
        Connection().execute(job)
""",
        """
from psycopg import Connection
def run(value):
    match value:
        case Connection:
            Connection().execute(job)
""",
    ]
    assert all(_check(source) == [] for source in sources)


def test_tracks_annotated_external_creators() -> None:
    module_global = """
from psycopg_pool import ConnectionPool
pool: ConnectionPool = ConnectionPool("postgresql://db")
def run():
    pool.execute("UPDATE calls SET retry = true")
"""
    constructor_local = """
from psycopg_pool import ConnectionPool
class Store:
    def __init__(self):
        pool: ConnectionPool = ConnectionPool("postgresql://db")
        self.pool = pool
    def run(self):
        self.pool.execute("UPDATE calls SET retry = true")
"""
    assert len(_check(module_global)) == 1
    assert len(_check(constructor_local)) == 1


def test_walrus_assignments_preserve_psycopg_origin() -> None:
    sources = [
        """
import psycopg
def run(dsn: str):
    if conn := psycopg.connect(dsn):
        conn.execute("DELETE FROM calls")
""",
        """
from psycopg import Connection
def run(conn: Connection):
    if current := conn:
        current.execute("DELETE FROM calls")
""",
        """
import psycopg
def run(dsn: str):
    (conn := psycopg.connect(dsn)).execute("DELETE FROM calls")
""",
    ]
    assert [len(_check(source)) for source in sources] == [1, 1, 1]


@pytest.mark.parametrize("example", tuple(NoPsycopgExecutionOutsideInjectedOwner.public_examples().values()))
def test_public_examples(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize(
    "path",
    [
        "tests/fixtures/queue_rows.py",
        "app/tests/helpers/queue_rows.py",
        "test_support/database.py",
        "app/testing/database.py",
    ],
)
def test_test_support_requires_an_injected_owner(path: str) -> None:
    source = """
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool as Pool

async def age_claim(pool: Pool):
    async with pool.connection() as conn:
        await conn.execute("UPDATE work_queue SET claimed_at = NULL")
"""
    findings = _check(source, path)
    assert len(findings) == 1
    assert findings[0].code == "SARJ415"


@pytest.mark.parametrize("path", ["tests/fixtures/queue_rows.py", "test_support/database.py"])
def test_test_support_accepts_an_injected_owner(path: str) -> None:
    source = """
from psycopg_pool import AsyncConnectionPool

class QueueTestStore:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def age_claim(self):
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE work_queue SET claimed_at = NULL")
"""
    assert _check(source, path) == []


@pytest.mark.parametrize(
    ("path", "expected_count"),
    [("tests/fixtures/database.py", 1), ("tests/conftest.py", 0), ("tests/test_database.py", 0)],
)
def test_fixture_decorator_does_not_exempt_shared_support(path: str, expected_count: int) -> None:
    source = """
import pytest
from psycopg_pool import AsyncConnectionPool

@pytest.fixture
async def seeded(pool: AsyncConnectionPool):
    async with pool.connection() as conn:
        await conn.execute("INSERT INTO work_queue DEFAULT VALUES")
"""
    assert len(_check(source, path)) == expected_count


@pytest.mark.parametrize(
    "cursor_type", ["Cursor", "AsyncCursor", "ServerCursor", "AsyncServerCursor", "RawCursor", "AsyncRawCursor"]
)
def test_import_proven_cursor_parameters_do_not_hide_free_sql_ownership(cursor_type: str) -> None:
    source = f"""from psycopg import {cursor_type}
async def read_row(cursor: {cursor_type}[dict[str, object]]):
    await cursor.execute("SELECT id FROM scenario_version WHERE id = %s", (1,))
"""  # ruff: ignore[suspicious-sql-string-construction] -- a fixed parser fixture, never executed.
    findings = _check(source, "app/stores/version_rows.py")
    assert len(findings) == 1
    assert findings[0].code == "SARJ415"


def test_injected_cursor_has_a_narrow_class_owner() -> None:
    source = """from psycopg import AsyncCursor
class VersionRows:
    def __init__(self, cursor: AsyncCursor[dict[str, object]]):
        self.cursor = cursor
    async def read(self):
        await self.cursor.execute("SELECT id FROM scenario_version WHERE id = %s", (1,))
"""
    assert _check(source, "app/stores/version_rows.py") == []
    context = PythonFileContext(Path("app/stores/version_rows.py"), source)
    assert len(psycopg_execution_calls(context, include_injected=True, include_probes=False)) == 1
    assert len(list(store_queries(context))) == 1


def test_borrowed_class_cursor_parameters_remain_available_to_shared_sql_analysis() -> None:
    source = """from psycopg import AsyncCursor
from psycopg_pool import AsyncConnectionPool

class Store:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def mark(self, cursor: AsyncCursor):
        await cursor.execute("UPDATE calls SET retry = true")

    async def _mark(self, cursor: AsyncCursor):
        await cursor.execute("UPDATE calls SET retry = true")

    @classmethod
    async def mark_class(cls, cursor: AsyncCursor):
        await cursor.execute("UPDATE calls SET retry = true")

    @staticmethod
    async def mark_static(cursor: AsyncCursor):
        await cursor.execute("UPDATE calls SET retry = true")
"""
    assert _check(source) == []
    context = PythonFileContext(Path("app/store.py"), source)
    assert psycopg_execution_calls(context, include_injected=False, include_probes=False) == []
    assert len(psycopg_execution_calls(context, include_injected=True, include_probes=False)) == 4
    assert {query.method.name for query in store_queries(context) if query.method is not None} == {
        "mark",
        "_mark",
        "mark_class",
        "mark_static",
    }


def test_class_cursor_annotation_does_not_prove_the_callers_transaction_origin() -> None:
    source = """from psycopg import Cursor

class Rows:
    def read(self, cursor: Cursor):
        cursor.execute("SELECT id FROM calls")
"""
    assert _check(source) == []


def test_nested_cursor_helper_has_free_ownership_inside_an_injected_class() -> None:
    source = """from psycopg import AsyncCursor
from psycopg_pool import AsyncConnectionPool

class Store:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def mark(self):
        async def free_helper(cursor: AsyncCursor):
            await cursor.execute("UPDATE calls SET retry = true")
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ415"


@pytest.mark.parametrize(
    "method",
    [
        """    def mark(self, conn: Connection):
        conn.execute("UPDATE calls SET retry = true")
""",
        """    def mark(self, pool: ConnectionPool):
        with pool.connection() as conn:
            conn.execute("UPDATE calls SET retry = true")
""",
        """    def mark(self, cursor: Cursor):
        cursor.execute("SELECT id FROM calls")
        conn = psycopg.connect("postgresql://db")
        conn.execute("UPDATE calls SET retry = true")
""",
        """    def mark(self, cursor: Cursor):
        cursor = Cursor(connection)
        cursor.execute("UPDATE calls SET retry = true")
""",
    ],
    ids=["connection-parameter", "pool-parameter", "local-connection", "local-cursor"],
)
def test_borrowed_cursor_boundary_preserves_other_external_class_origins(method: str) -> None:
    source = (
        """import psycopg
from psycopg import Connection, Cursor
from psycopg_pool import ConnectionPool

class Store:
    def __init__(self, pool: ConnectionPool):
        self.pool = pool

"""
        + method
    )
    [finding] = _check(source)
    assert finding.code == "SARJ415"
    assert finding.severity.value == "error"


def test_unrelated_cursor_annotations_and_rebindings_stay_unproven() -> None:
    source = """from other_driver import AsyncCursor
async def read_row(cursor: AsyncCursor):
    await cursor.execute("SELECT id FROM scenario_version")
"""
    assert _check(source) == []
    shadowed = """from psycopg import AsyncCursor
AsyncCursor = CustomCursor
async def read_row(cursor: AsyncCursor):
    await cursor.execute("SELECT id FROM scenario_version")
"""
    assert _check(shadowed) == []


@pytest.mark.parametrize(
    ("setup", "annotation"),
    [
        ("import psycopg as driver", "driver.Cursor"),
        ("from psycopg import Cursor as DbCursor", "DbCursor"),
        ("import psycopg as driver\nDbCursor = driver.Cursor", "DbCursor"),
    ],
    ids=["native-module-alias", "native-symbol-alias", "module-type-alias"],
)
def test_stable_native_cursor_aliases_keep_free_execution_visible(setup: str, annotation: str) -> None:
    source = """__SETUP__

def helper(cursor: __CURSOR__):
    cursor.execute("SELECT id FROM calls")
""".replace("__SETUP__", setup).replace("__CURSOR__", annotation)
    assert len(_check(source)) == 1
    context = PythonFileContext(Path("app/cursor_helpers.py"), source)
    assert len(psycopg_execution_calls(context, include_injected=True, include_probes=False)) == 1


@pytest.mark.parametrize(
    ("setup", "annotation"),
    [
        ("import psycopg\npsycopg.Cursor = FakeCursor", "psycopg.Cursor"),
        ("import psycopg\ndel psycopg.Cursor", "psycopg.Cursor"),
        ("import psycopg\nsetattr(psycopg, 'Cursor', FakeCursor)", "psycopg.Cursor"),
        ("import psycopg\ndelattr(psycopg, 'Cursor')", "psycopg.Cursor"),
        ("from psycopg import Cursor\nCursor = FakeCursor", "Cursor"),
        ("import psycopg as driver\ndriver.Cursor = FakeCursor", "driver.Cursor"),
        ("import psycopg\ndriver = psycopg\ndriver.Cursor = FakeCursor", "psycopg.Cursor"),
        (
            "import psycopg\ndriver = psycopg\nmodule = driver\nsetattr(module, 'Cursor', FakeCursor)",
            "psycopg.Cursor",
        ),
        ("import psycopg\nDbCursor = psycopg.Cursor\npsycopg.Cursor = FakeCursor", "DbCursor"),
    ],
    ids=[
        "attribute-replacement",
        "attribute-deletion",
        "reflective-replacement",
        "reflective-deletion",
        "symbol-rebinding",
        "native-module-alias-mutation",
        "assigned-module-alias-mutation",
        "assigned-module-alias-chain-mutation",
        "type-alias-with-mutated-module",
    ],
)
def test_mutated_cursor_namespace_does_not_manufacture_import_proven_execution(setup: str, annotation: str) -> None:
    source = """__SETUP__

def helper(cursor: __CURSOR__):
    cursor.execute("SELECT id FROM calls")
""".replace("__SETUP__", setup).replace("__CURSOR__", annotation)
    assert _check(source) == []
    context = PythonFileContext(Path("app/cursor_helpers.py"), source)
    assert psycopg_execution_calls(context, include_injected=True, include_probes=False) == []
    assert list(store_queries(context)) == []


@pytest.mark.parametrize(
    ("setup", "shadow", "annotation"),
    [
        ("from psycopg import Cursor", "Cursor = FakeCursor", "Cursor"),
        ("import psycopg as driver", "driver = FakeModule", "driver.Cursor"),
        ("from psycopg import Cursor\nDbCursor = Cursor", "DbCursor = FakeCursor", "DbCursor"),
        ("from psycopg import Connection", "Connection = FakeConnection", "Connection"),
        (
            "from psycopg_pool import ConnectionPool",
            "ConnectionPool = FakePool",
            "ConnectionPool",
        ),
    ],
    ids=["cursor", "module", "type-alias", "connection", "pool"],
)
def test_class_local_shadows_do_not_prove_parameter_or_constructor_annotations(
    setup: str, shadow: str, annotation: str
) -> None:
    source = (
        """__SETUP__

class Rows:
    __SHADOW__

    def __init__(self, client: __CLIENT__):
        self.client = client

    def read(self, client: __CLIENT__):
        client.execute("SELECT id FROM calls")

    def read_injected(self):
        self.client.execute("SELECT id FROM calls")
""".replace("__SETUP__", setup)
        .replace("__SHADOW__", shadow)
        .replace("__CLIENT__", annotation)
    )
    assert _check(source) == []
    context = PythonFileContext(Path("app/store.py"), source)
    assert psycopg_execution_calls(context, include_injected=True, include_probes=False) == []
    assert list(store_queries(context)) == []


def test_class_local_annotation_shadow_does_not_hide_runtime_global_constructor() -> None:
    source = """from psycopg import Cursor

class Rows:
    Cursor = FakeCursor

    def read(self, connection):
        cursor = Cursor(connection)
        cursor.execute("SELECT id FROM calls")
"""
    assert len(_check(source)) == 1
    context = PythonFileContext(Path("app/store.py"), source)
    assert len(psycopg_execution_calls(context, include_injected=True, include_probes=False)) == 1


@pytest.mark.parametrize(
    "alias",
    ["NativeCursor = psycopg.Cursor", "from psycopg import Cursor as NativeCursor"],
    ids=["attribute-valued-alias", "cross-import-alias"],
)
def test_mutated_native_class_alias_revokes_other_constructor_spellings(alias: str) -> None:
    source = """import psycopg
from psycopg import Cursor as OtherCursor
__ALIAS__

class FakeCursor:
    def execute(self, query):
        return None

def make_fake(cls, connection):
    return FakeCursor()

NativeCursor.__new__ = make_fake

def read(connection):
    cursor = psycopg.Cursor(connection)
    cursor.execute("SELECT id FROM calls")

def read_other_alias(connection):
    cursor = OtherCursor(connection)
    cursor.execute("SELECT id FROM calls")
""".replace("__ALIAS__", alias)
    assert _check(source) == []
    context = PythonFileContext(Path("app/cursor_helpers.py"), source)
    assert psycopg_execution_calls(context, include_injected=True, include_probes=False) == []
    assert list(store_queries(context)) == []
    untouched = source.replace("NativeCursor.__new__ = make_fake", "")
    assert len(_check(untouched)) == 2
    untouched_context = PythonFileContext(Path("app/cursor_helpers.py"), untouched)
    assert len(psycopg_execution_calls(untouched_context, include_injected=True, include_probes=False)) == 2


def test_mutating_a_psycopg_class_alias_preserves_untouched_pool_module_origins() -> None:
    source = """import psycopg
from psycopg import Cursor as NativeCursor
from psycopg_pool import ConnectionPool

class FakeCursor:
    def execute(self, query):
        return None

def make_fake(cls, connection):
    return FakeCursor()

NativeCursor.__new__ = make_fake

def read(connection):
    cursor = psycopg.Cursor(connection)
    cursor.execute("SELECT id FROM calls")

def write(pool: ConnectionPool):
    with pool.connection() as connection:
        connection.execute("UPDATE calls SET retry = true")
"""
    findings = _check(source)
    assert len(findings) == 1
    assert "UPDATE calls" in source.splitlines()[findings[0].line - 1]
    context = PythonFileContext(Path("app/cursor_helpers.py"), source)
    assert len(psycopg_execution_calls(context, include_injected=True, include_probes=False)) == 1
    assert [query.method.name for query in store_queries(context) if query.method is not None] == ["write"]


@pytest.mark.parametrize(
    "binding",
    [
        "conn = executor",
        "conn: Connection = executor",
        "conn += executor",
        "def conn(query): pass",
        "class conn: pass",
        "from vendor import conn",
        "import vendor as conn",
    ],
)
def test_local_binding_revokes_module_global_execution_origin(binding: str) -> None:
    source = f"""from psycopg import Connection
conn = Connection(info)
def run(executor):
    {binding}
    conn.execute(query)
"""
    assert _check(source) == []
    control = source.replace(f"    {binding}\n", "")
    assert len(_check(control)) == 1


def test_unknown_parameter_does_not_inherit_a_same_named_global_connection() -> None:
    source = """from psycopg import Connection
conn = Connection(info)
def run(conn):
    conn.execute(query)
"""
    assert _check(source) == []
    assert len(_check(source.replace("def run(conn):", "def run():"))) == 1


@pytest.mark.parametrize("write", ["conn = executor", "del conn", "from vendor import conn"])
def test_function_global_write_revokes_module_connection_proof(write: str) -> None:
    source = f"""from psycopg import Connection
conn = Connection(info)
def replace(executor):
    global conn
    {write}
def run():
    conn.execute(query)
"""
    assert _check(source) == []
    assert len(_check(source.replace(f"    {write}\n", "    pass\n"))) == 1


def test_annotated_borrowed_cursor_alias_keeps_unknown_class_ownership() -> None:
    source = """from psycopg import Cursor
class Store:
    def read(self, cursor: Cursor):
        alias: Cursor = cursor
        alias.execute(query)
"""
    assert _check(source) == []
    context = PythonFileContext(Path("app/store.py"), source)
    assert len(psycopg_execution_calls(context, include_injected=True, include_probes=False)) == 1
    created = source.replace("alias: Cursor = cursor", "alias: Cursor = Cursor(connection)")
    assert len(_check(created)) == 1


@pytest.mark.parametrize("wrapper", ["Annotated", "Optional", "Union"])
def test_annotation_wrappers_require_the_typing_import_owner(wrapper: str) -> None:
    content = "Connection, 'db'" if wrapper == "Annotated" else "Connection"
    source = f"""from vendor import {wrapper}
from psycopg import Connection
def run(conn: {wrapper}[{content}]):
    conn.execute(query)
"""
    assert _check(source) == []
    assert len(_check(source.replace("from vendor import", "from typing import"))) == 1


@pytest.mark.parametrize(
    "mutation",
    ["psycopg.Cursor = FakeCursor", "setattr(psycopg, 'Cursor', FakeCursor)", "del psycopg.Cursor"],
)
def test_function_namespace_mutations_revoke_native_cursor_constructor_proof(mutation: str) -> None:
    source = f"""import psycopg
def configure():
    {mutation}
def run(connection):
    psycopg.Cursor(connection).execute(query)
"""
    assert _check(source) == []
    assert len(_check(source.replace(f"    {mutation}", "    pass"))) == 1


@pytest.mark.parametrize(
    "source",
    [
        """import psycopg
def run(dsn):
    with psycopg.connect(dsn) as conn:
        conn.execute(query)
""",
        """from psycopg import Connection
def run(dsn):
    with Connection.connect(dsn) as conn:
        conn.execute(query)
""",
        """from psycopg import AsyncConnection
async def run(dsn):
    conn = await AsyncConnection.connect(dsn)
    await conn.execute(query)
""",
        """from psycopg import AsyncConnection
async def run(dsn):
    async with await AsyncConnection.connect(dsn) as conn:
        await conn.execute(query)
""",
    ],
)
def test_native_connection_context_and_await_preserve_external_ownership(source: str) -> None:
    assert len(_check(source)) == 1
    assert _check(source.replace("psycopg", "vendor")) == []


def test_free_helper_named_init_is_not_a_constructor_owner() -> None:
    source = """from psycopg import Connection
def __init__(conn: Connection):
    conn.execute(query)
"""
    assert len(_check(source)) == 1
    owned = """from psycopg import Connection
class Store:
    def __init__(self, conn: Connection):
        conn.execute(query)
"""
    assert _check(owned) == []


def test_annotation_only_statement_preserves_the_existing_runtime_origin() -> None:
    source = """from psycopg import Connection
def run(conn: Connection):
    conn: Connection
    conn.execute(query)
"""
    assert len(_check(source)) == 1
    assert _check(source.replace("def run(conn: Connection):", "def run(conn):")) == []


def test_tuple_of_annotation_objects_does_not_prove_an_individual_connection() -> None:
    source = """from psycopg import Connection
def run(conn: (Connection, str)):
    conn.execute(query)
"""
    assert _check(source) == []
    assert len(_check(source.replace("(Connection, str)", "Connection"))) == 1


@pytest.mark.parametrize(
    ("mutation", "module", "expected_count"),
    [
        ("psycopg.Connection = FakeConnection", "psycopg", 0),
        ("del psycopg.Connection", "psycopg", 0),
        ("setattr(psycopg, 'Connection', FakeConnection)", "psycopg", 0),
        ("delattr(psycopg, 'Connection')", "psycopg", 0),
        ("psycopg.Connection = FakeConnection", "vendor", 1),
    ],
)
def test_prepared_reachable_native_namespace_mutation_revokes_error_proof(
    mutation: str, module: str, expected_count: int
) -> None:
    native = "from psycopg import Connection\ndef read(conn: Connection):\n    conn.execute(query)\n"
    patch = f"import {module} as psycopg\nclass FakeConnection:\n    def execute(self, query): pass\n{mutation}\n"

    def check_graph(focus: str, other: str) -> list[Diagnostic]:
        path = Path("app/focus.py")
        patch_path = Path("app/patch.py")
        units = {
            path: SourceUnit(path, "app.focus", focus, ast.parse(focus), MappingProxyType({})),
            patch_path: SourceUnit(patch_path, "app.patch", other, ast.parse(other), MappingProxyType({})),
        }
        rule = NoPsycopgExecutionOutsideInjectedOwner()
        rule.prepare(ProjectIndexSet(units, sealed=True))
        return rule.check(path, focus)

    assert len(check_graph("import app.patch\n" + native, patch)) == expected_count
    assert len(check_graph(native, patch)) == 1
    assert len(check_graph("import app.patch\n" + native, "pass\n")) == 1


@pytest.mark.parametrize(
    "alias",
    [
        """
if TYPE_CHECKING:
    from psycopg import AsyncConnection
    from psycopg.rows import TupleRow
    import psycopg_pool

    Pool = psycopg_pool.AsyncConnectionPool[AsyncConnection[TupleRow]]
""",
        """
if typing.TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool

    type Pool = AsyncConnectionPool
""",
        """
from psycopg_pool import AsyncConnectionPool

Pool: typing.TypeAlias = "AsyncConnectionPool | None"
""",
        """
from psycopg_pool import AsyncConnectionPool

Pool = AsyncConnectionPool | None
""",
    ],
)
def test_follows_module_type_aliases(alias: str) -> None:
    source = """
import typing
from typing import TYPE_CHECKING
# alias
async def missing_tables(pool: Pool):
    async with pool.connection() as conn:
        await conn.execute("SELECT id FROM calls")
"""
    assert len(_check(source.replace("# alias", alias), "app/tests/db_truncate.py")) == 1


@pytest.mark.parametrize(
    "alias",
    [
        "Pool = list[AsyncConnectionPool]",
        "if TYPE_CHECKING:\n    Pool = AsyncConnectionPool[object]\nelse:\n    Pool = object",
        "if ENABLED:\n    Pool = AsyncConnectionPool[object]",
        "Pool = AsyncConnectionPool[object]\nPool = object",
    ],
)
def test_unproven_module_type_aliases_abstain(alias: str) -> None:
    source = """
from typing import TYPE_CHECKING
from psycopg_pool import AsyncConnectionPool

# alias

async def missing_tables(pool: Pool):
    async with pool.connection() as conn:
        await conn.execute("SELECT id FROM calls")
"""
    assert _check(source.replace("# alias", alias)) == []


def test_cursor_connection_keeps_the_cursor_origin() -> None:
    source = """
from psycopg import AsyncConnection, AsyncCursor

async def lock(cursor: AsyncCursor):
    async with cursor.connection.cursor() as revisions:
        await revisions.execute("SELECT id FROM calls FOR UPDATE")

class Store:
    def __init__(self, conn: AsyncConnection):
        self.connection = conn

    async def lock(self, cursor: AsyncCursor):
        await cursor.connection.execute("SELECT id FROM calls FOR UPDATE")
        await self.connection.execute("SELECT id FROM calls FOR UPDATE")
"""
    assert [finding.line for finding in _check(source)] == [6]


def test_a_connection_lent_by_a_helper_is_followed_only_from_an_injected_pool() -> None:
    source = """
from psycopg_pool import AsyncConnectionPool

async def read(pool: AsyncConnectionPool):
    async with one_trip_read(pool) as conn:
        await conn.execute("SELECT id FROM calls")

class Store:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def read(self):
        async with one_trip_read(self.pool) as conn:
            await conn.execute("SELECT id FROM calls")
"""
    context = PythonFileContext(Path("app/store.py"), source)

    assert _check(source) == []
    assert [call.lineno for call in psycopg_execution_calls(context, include_injected=True, include_probes=True)] == [
        14
    ]


@pytest.mark.parametrize("operation", ['cursor.stream("SELECT id FROM calls")', 'cursor.copy("COPY calls FROM STDIN")'])
def test_stream_and_copy_need_an_injected_owner(operation: str) -> None:
    free = f"""
from psycopg import Connection

def read(conn: Connection):
    with conn.cursor() as cursor:
        {operation}
"""
    owned = f"""
from psycopg import Connection

class Store:
    def __init__(self, conn: Connection):
        self._conn = conn

    def read(self):
        with self._conn.cursor() as cursor:
            {operation}
"""
    assert len(_check(free)) == 1
    assert _check(owned) == []


def test_copying_an_unrelated_value_is_not_execution() -> None:
    source = """
from psycopg import Connection

def read(conn: Connection, options: dict[str, str]):
    options.copy()
    conn.info.get_parameters().copy()
"""
    assert _check(source) == []


_HANDED_POOL = """
from string.templatelib import Template
from psycopg_pool import AsyncConnectionPool
from app.database import fetch_all

class Store:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    async def list(self, key):
        return await fetch_all(self.pool, Row, t"SELECT id FROM item WHERE key = {key}")

    async def _read(self, query: Template):
        return await fetch_all(self.pool, Row, query)

    async def list_open(self):
        return await self._read(t"SELECT name FROM item WHERE open")
"""


def test_query_handed_to_a_helper_with_the_pool_is_an_execution() -> None:
    context = PythonFileContext(Path("app/store.py"), _HANDED_POOL)
    assert len(psycopg_execution_calls(context, include_injected=True, include_probes=False)) == 2
    assert {query.sql.split(" FROM")[0] for query in store_queries(context)} == {"SELECT id", "SELECT name"}
    assert _check(_HANDED_POOL) == []


def test_free_function_may_not_hand_its_pool_to_a_query_helper(subtests: pytest.Subtests) -> None:
    for call, expected in (
        ('fetch_all(pool, Row, t"SELECT id FROM item")', 1),
        ('fetch_all(pool, row=Row, query=t"SELECT id FROM item")', 1),
        ("fetch_all(pool, Row, query)", 0),
        ('fetch_all(Row, t"SELECT id FROM item")', 0),
        ("fetch_all(pool, Row, statement)", 0),
        ("fetch_all(pool, Row, local)", 1),
        ('execute(pool, t"SELECT id FROM item")', 1),
        ('fetch_all(pool, t"SELECT id " + t"FROM item")', 1),
        ('sql.as_string(t"SELECT id FROM item", pool)', 0),
        ('log_event(pool, t"Update {statement}")', 0),
        ('Store(pool, t"SELECT id FROM item")', 0),
    ):
        source = "\n".join(
            (
                "from string.templatelib import Template",
                "from psycopg_pool import AsyncConnectionPool",
                "async def read(pool: AsyncConnectionPool, query: Template, statement):",
                "    local = t'SELECT id FROM item'",
                f"    return await {call}",
            )
        )
        with subtests.test(call=call):
            assert len(_check(source)) == expected


def test_a_helper_that_runs_its_callers_template_leaves_ownership_to_the_call(subtests: pytest.Subtests) -> None:
    for parameters, statement, expected in (
        ("pool: AsyncConnectionPool, query: Template", "query", 0),
        ("pool: AsyncConnectionPool, query: str", "query", 1),
        ("pool: AsyncConnectionPool, query: Template", 't"SELECT id FROM item"', 1),
        ("query: Template", "query", 1),
        ("audit: AsyncConnectionPool, query: Template", "query", 1),
        ("pool: AsyncConnectionPool, query: Template = t'DELETE FROM item'", "query", 1),
        ("pool: AsyncConnectionPool, *, query: Template", "query", 0),
    ):
        source = (
            "from string.templatelib import Template\n"
            "from psycopg_pool import AsyncConnectionPool\n"
            "shared = AsyncConnectionPool('')\n"
            f"async def fetch_all({parameters}):\n"
            f"    async with {'pool' if 'pool:' in parameters else 'shared'}.connection() as connection:\n"
            f"        return await (await connection.execute({statement})).fetchall()\n"
        )
        with subtests.test(parameters=parameters, statement=statement):
            assert len(_check(source)) == expected


def test_a_local_that_may_hold_a_query_counts_as_one() -> None:
    source = """from psycopg_pool import AsyncConnectionPool
async def read(pool: AsyncConnectionPool, archived):
    if archived:
        query = t"SELECT id FROM archive"
    else:
        query = t"SELECT id FROM item"
    return await fetch_all(pool, Row, query)
"""
    assert len(_check(source)) == 1


_POOL_ALIAS_OWNER = """
from typing import TYPE_CHECKING
from psycopg import AsyncConnection

if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool
    TestPool = AsyncConnectionPool[AsyncConnection]
"""
_FREE_HELPER = """
from psycopg.rows import class_row
from app.pools import TestPool

async def read(pool: TestPool):
    async with pool.connection() as conn:
        await conn.execute("SELECT id FROM task")
"""


def _check_with_pools(owner: str, source: str, patch: str = "") -> list[Diagnostic]:
    path, owner_path, patch_path = Path("app/rows.py"), Path("app/pools.py"), Path("app/patch.py")
    rule = NoPsycopgExecutionOutsideInjectedOwner()
    rule.prepare(
        ProjectIndexSet(
            {
                path: SourceUnit.lazy(path, "app.rows", source),
                owner_path: SourceUnit.lazy(owner_path, "app.pools", owner),
                patch_path: SourceUnit.lazy(patch_path, "app.patch", patch),
            }
        )
    )
    return rule.check(path, source)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_FREE_HELPER, id="same-name"),
        pytest.param(
            _FREE_HELPER.replace("import TestPool", "import TestPool as Pool").replace("pool: TestPool", "pool: Pool"),
            id="renamed-import",
        ),
        pytest.param(_FREE_HELPER.replace("pool: TestPool", "pool: TestPool | None"), id="optional"),
        pytest.param(
            _FREE_HELPER.replace("psycopg.rows import class_row", "typing import Final"), id="without-psycopg-import"
        ),
    ],
)
def test_follows_a_type_alias_imported_from_another_module(source: str) -> None:
    assert [finding.line for finding in _check_with_pools(_POOL_ALIAS_OWNER, source)] == [7]


def test_an_unrelated_write_to_the_alias_module_keeps_the_imported_alias() -> None:
    source = _FREE_HELPER.replace("from app.pools", "import app.patch\nfrom app.pools")
    patch = "import app.pools as pools\npools.limit = 5\n"
    assert len(_check_with_pools(_POOL_ALIAS_OWNER, source, patch)) == 1


def test_imported_connection_and_cursor_aliases_keep_their_kind() -> None:
    owner = "import psycopg\n\nConn = psycopg.AsyncConnection\nCur = psycopg.AsyncCursor\n"
    source = """
from app.pools import Conn, Cur

async def free(conn: Conn, cursor: Cur):
    await conn.execute("SELECT id FROM task")
    await cursor.execute("SELECT id FROM task")

class Rows:
    async def borrowed(self, cursor: Cur):
        await cursor.execute("SELECT id FROM task")
"""
    assert [finding.line for finding in _check_with_pools(owner, source)] == [5, 6]


@pytest.mark.parametrize(
    ("owner", "source"),
    [
        pytest.param(
            _POOL_ALIAS_OWNER,
            """
from app.pools import TestPool

class Rows:
    def __init__(self, pool: TestPool):
        self._pool = pool

    async def read(self):
        async with self._pool.connection() as conn:
            await conn.execute("SELECT id FROM task")
""",
            id="injected-owner",
        ),
        pytest.param(_POOL_ALIAS_OWNER + "    TestPool = object\n", _FREE_HELPER, id="rebound-alias"),
        pytest.param("import psycopg\n\nclass TestPool:\n    pass\n", _FREE_HELPER, id="unrelated-class"),
        pytest.param(
            _POOL_ALIAS_OWNER,
            _FREE_HELPER.replace("async def read", "TestPool = object\n\nasync def read"),
            id="rebound-import",
        ),
        pytest.param(
            _POOL_ALIAS_OWNER,
            _FREE_HELPER + "\nfrom app import pools\npools.TestPool = object\n",
            id="replaced-alias",
        ),
        pytest.param(
            _POOL_ALIAS_OWNER,
            _FREE_HELPER + "\nimport psycopg_pool\npsycopg_pool.AsyncConnectionPool = object\n",
            id="patched-psycopg",
        ),
    ],
)
def test_an_unproven_or_injected_imported_alias_is_not_reported(owner: str, source: str) -> None:
    assert _check_with_pools(owner, source) == []


def test_a_query_helper_taking_an_imported_pool_leaves_the_finding_at_its_caller() -> None:
    source = """
from string.templatelib import Template
from app.pools import TestPool

async def fetch_all(pool: TestPool, query: Template):
    async with pool.connection() as conn:
        await conn.execute(query)

async def read(pool: TestPool):
    await fetch_all(pool, t"SELECT id FROM task")
"""
    assert [finding.line for finding in _check_with_pools(_POOL_ALIAS_OWNER, source)] == [10]


def test_the_linter_reads_a_file_that_never_mentions_psycopg(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": "",
        "app/database.py": "from psycopg import Connection\n\nHandle = Connection\n",
        "app/rows.py": (
            "from app.database import Handle\n\n\n"
            'def read(handle: Handle) -> None:\n    handle.execute("SELECT id FROM task")\n'
        ),
    }
    for name, content in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(content, encoding="utf-8")
    findings = analyze([NoPsycopgExecutionOutsideInjectedOwner.id], [tmp_path / "app/rows.py"], root=tmp_path)
    assert [finding.line for finding in findings] == [5]


@pytest.mark.parametrize(
    ("template_import", "template"),
    [
        pytest.param("import string.templatelib", "string.templatelib.Template", id="package"),
        pytest.param("import string.templatelib as tl", "tl.Template", id="renamed"),
        pytest.param("from string.templatelib import Template", "Template", id="class"),
    ],
)
def test_a_handed_query_parameter_is_read_from_each_template_import(template_import: str, template: str) -> None:
    source = f"""
{template_import}
from psycopg_pool import ConnectionPool
from app.queries import fetch_all

class Rows:
    def read(self, pool: ConnectionPool, query: {template}):
        return fetch_all(pool, query)
"""
    assert len(_check(source)) == 1


_HELPER = """
from psycopg import Connection, sql

def prepare(conn: Connection, names) -> None:
    conn.execute({statement})
"""


@pytest.mark.parametrize(
    "statement",
    [
        "'TRUNCATE job, job_event;'",
        'sql.SQL("TRUNCATE {}").format(sql.SQL(", ").join(sql.Identifier(name) for name in names))',
        "\"SELECT tablename FROM pg_tables WHERE schemaname = %s AND tablename <> 'schema_migrations'\", names",
        "'SELECT pg_terminate_backend(%s)', names",
    ],
)
def test_test_support_may_empty_tables_and_read_the_server(statement: str) -> None:
    source = _HELPER.replace("{statement}", statement)
    assert _check(source, "app/tests/fixtures/database.py") == []
    assert _check(source, "app/testing/database.py") == []
    assert len(_check(source, "app/store.py")) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "'DELETE FROM job'",
        "'SELECT id FROM job'",
        "'SELECT 1 FROM pg_tables JOIN job ON job.name = pg_tables.tablename'",
        "'TRUNCATE job; INSERT INTO job (id) VALUES (1)'",
        "'CREATE TABLE copied AS SELECT * FROM job'",
        "sql.SQL('CREATE TABLE copied AS {}').format(sql.SQL('SELECT * FROM job'))",
        "sql.SQL('TRUNCATE {}').format(sql.SQL('job; DELETE FROM job'))",
        "f'TRUNCATE job{names}'",
        "'TRUNCATE {}'.format(names)",
        "STATEMENT",
        "names",
    ],
)
def test_test_support_still_needs_an_owner_for_rows(statement: str) -> None:
    source = "STATEMENT = 'TRUNCATE job'\n" + _HELPER.replace("{statement}", statement)
    assert len(_check(source, "app/tests/fixtures/database.py")) == 1
