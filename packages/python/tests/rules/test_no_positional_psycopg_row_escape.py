from pathlib import Path
from textwrap import indent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_positional_psycopg_row_escape import NoPositionalPsycopgRowEscape


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


def _check(source: str, path: str = "app/task_store.py"):
    return NoPositionalPsycopgRowEscape().check(Path(path), source)


def _connect_load(
    body: str,
    *,
    imports: str = "import psycopg",
    cursor_args: str = "",
    params: str = "dsn: str",
) -> str:
    return (
        f"{imports}\n\ndef load({params}):\n"
        f"    with psycopg.connect(dsn) as conn, conn.cursor({cursor_args}) as cursor:\n"
        f"{indent(body, '        ')}\n"
    )


def _conn_load(
    body: str,
    *,
    params: str = "conn: Connection[tuple[object, ...]]",
    imports: str = "from psycopg import Connection",
    cursor_args: str = "",
) -> str:
    return (
        f"{imports}\n\ndef load({params}):\n"
        f"    with conn.cursor({cursor_args}) as cursor:\n"
        f"{indent(body, '        ')}\n"
    )


def _pool_store(members: str, *, load_sig: str = "self", load_prefix: str = "") -> str:
    before = f"{indent(load_prefix, '        ')}\n" if load_prefix else ""
    return (
        "from psycopg import Connection\nfrom psycopg_pool import ConnectionPool\n\nclass Store:\n"
        f"{indent(members, '    ')}\n\n"
        f"    def load({load_sig}):\n{before}"
        "        with self.pool.connection() as conn, conn.cursor() as cursor:\n"
        "            return cursor.fetchone()\n"
    )


@pytest.mark.parametrize(
    "source",
    [
        """
import psycopg

def load(dsn: str):
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cursor:
            return cursor.fetchone()
""",
        """
import psycopg as pg

async def load(dsn: str):
    async with await pg.AsyncConnection.connect(dsn) as conn:
        async with conn.cursor() as cursor:
            rows = await cursor.fetchall()
            return rows
""",
        """
from psycopg import Connection

def load(conn: Connection[tuple[object, ...]]):
    with conn.cursor() as cursor:
        return cursor.fetchmany()
""",
        """
from psycopg import Connection
from psycopg.rows import tuple_row

def load(conn: Connection[object]):
    with conn.cursor(row_factory=tuple_row) as cursor:
        return cursor.execute("SELECT id, state FROM task").fetchone()
""",
        """
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from psycopg import AsyncConnection
    from psycopg_pool import AsyncConnectionPool

class Store:
    def __init__(self, pool: AsyncConnectionPool[AsyncConnection[tuple[object, ...]]]) -> None:
        self.pool = pool

    async def load(self):
        async with self.pool.connection() as conn, conn.cursor() as cursor:
            return await cursor.fetchone()
""",
    ],
)
def test_flags_proven_positional_record_escape(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ414"
    assert findings[0].severity.value == "error"


@pytest.mark.parametrize(
    ("imports", "annotation"),
    [
        ("from psycopg.rows import TupleRow", "TupleRow"),
        ("import psycopg.rows as rows", "rows.TupleRow"),
    ],
)
def test_flags_import_proven_psycopg_tuple_row_annotation(imports: str, annotation: str) -> None:
    source = _conn_load(
        "return cursor.fetchone()",
        params=f"conn: Connection[{annotation}]",
        imports=f"from psycopg import Connection\n{imports}",
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "factory",
    ["class_row(TaskRow)", "dict_row", "kwargs_row(TaskRow.model_validate)", "namedtuple_row", "scalar_row"],
)
def test_allows_import_proven_named_or_scalar_factories(factory: str) -> None:
    source = _conn_load(
        "return cursor.fetchone()",
        imports="from psycopg import Connection\nfrom psycopg.rows import class_row, dict_row, kwargs_row, namedtuple_row, scalar_row",
        cursor_args=f"row_factory={factory}",
    )
    assert _check(source) == []


def test_allows_connection_level_factory() -> None:
    source = """
import psycopg
from psycopg.rows import class_row

def load(dsn: str):
    with psycopg.connect(dsn, row_factory=class_row(TaskRow)) as conn:
        with conn.cursor() as cursor:
            return cursor.fetchone()
"""
    assert _check(source) == []


def test_abstains_after_connection_factory_assignment() -> None:
    source = """
import psycopg
from psycopg.rows import class_row

def load(dsn: str):
    with psycopg.connect(dsn) as conn:
        conn.row_factory = class_row(TaskRow)
        with conn.cursor() as cursor:
            return cursor.fetchone()
"""
    assert _check(source) == []


def test_cursor_factory_assignment_is_order_aware() -> None:
    safe = _connect_load(
        "cursor.row_factory = class_row(TaskRow)\nreturn cursor.fetchone()",
        imports="import psycopg\nfrom psycopg.rows import class_row",
    )
    unsafe = _connect_load(
        "cursor.row_factory = tuple_row\nreturn cursor.fetchone()",
        imports="import psycopg\nfrom psycopg.rows import class_row, tuple_row",
        cursor_args="row_factory=class_row(TaskRow)",
    )
    assert _check(safe) == []
    assert len(_check(unsafe)) == 1


def test_setattr_row_factory_mutations_abstain() -> None:
    cursor = _connect_load(
        'setattr(cursor, "row_factory", dict_row)\nreturn cursor.fetchone()',
        imports="import psycopg\nfrom psycopg.rows import dict_row",
    )
    connection = """
import psycopg
from psycopg.rows import dict_row

def load(dsn: str):
    with psycopg.connect(dsn) as conn:
        setattr(conn, "row_factory", dict_row)
        with conn.cursor() as cursor:
            return cursor.fetchone()
"""
    assert _check(cursor) == []
    assert _check(connection) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_conn_load("return cursor.fetchone()", params="conn", imports=""), id="untyped-connection"),
        pytest.param(
            _conn_load("return cursor.fetchone()", params="conn: sqlite3.Connection", imports="import sqlite3"),
            id="sqlite3-connection",
        ),
        pytest.param(
            _conn_load("return cursor.fetchone()", params="conn: Connection"), id="unparameterized-connection"
        ),
        pytest.param(
            _conn_load(
                "return cursor.fetchone()",
                imports="from psycopg import Connection\nfrom psycopg.rows import class_row\n\ndef class_row(model):\n    return model",
                cursor_args="row_factory=class_row(TaskRow)",
            ),
            id="shadowed-class-row-factory",
        ),
        pytest.param(
            _conn_load(
                "return cursor.fetchone()",
                params="conn: Connection[tuple[object, ...]], row_factory",
                cursor_args="row_factory=row_factory",
            ),
            id="dynamic-row-factory",
        ),
    ],
)
def test_abstains_without_proven_positional_psycopg_factory(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "returned",
    [
        "bool(cursor.fetchone())",
        "cursor.fetchone()[0]",
        "Task.model_validate(cursor.fetchone())",
        "[Task(*row) for row in cursor.fetchall()]",
    ],
)
def test_allows_locally_transformed_results(returned: str) -> None:
    assert _check(_connect_load(f"return {returned}")) == []


def test_correlates_fetch_with_exact_cursor_lifetime() -> None:
    source = """
import psycopg

def load(dsn: str):
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cursor:
            cursor.execute("UPDATE task SET ready = true")
        with conn.cursor(row_factory=unknown_factory) as cursor:
            return cursor.fetchone()
"""
    assert _check(source) == []


def test_cursor_rebinding_before_fetch_abstains() -> None:
    assert _check(_connect_load("cursor = other\nreturn cursor.fetchone()", params="dsn: str, other")) == []


def test_connection_and_pool_rebinding_abstain() -> None:
    connection = """
from psycopg import Connection

def load(conn: Connection[tuple[object, ...]], other):
    conn = other
    with conn.cursor() as cursor:
        return cursor.fetchone()
"""
    pool = """
from psycopg import Connection
from psycopg_pool import ConnectionPool

def load(pool: ConnectionPool[Connection[tuple[object, ...]]], other):
    pool = other
    with pool.connection() as conn, conn.cursor() as cursor:
        return cursor.fetchone()
"""
    assert _check(connection) == []
    assert _check(pool) == []


@pytest.mark.parametrize(
    "rebind",
    [
        "if condition:\n        conn = other",
        "try:\n        operation()\n    except Exception as conn:\n        pass",
        "match value:\n        case _ as conn:\n            pass",
        "with other as conn:\n        pass",
        "(conn := other)",
        "import sqlite3 as conn",
    ],
)
def test_control_flow_and_binding_forms_invalidate_connection(rebind: str) -> None:
    source = f"""
from psycopg import Connection

def load(conn: Connection[tuple[object, ...]], other, condition, value):
    {rebind}
    with conn.cursor() as cursor:
        return cursor.fetchone()
"""
    assert _check(source) == []


def test_method_rebinding_invalidates_typed_pool_attribute() -> None:
    source = _pool_store(
        "def __init__(self, pool: ConnectionPool[Connection[tuple[object, ...]]]) -> None:\n    self.pool = pool",
        load_sig="self, other, condition",
        load_prefix="if condition:\n    self.pool = other",
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "initializer",
    [
        "if condition:\n        self.pool = pool",
        "if condition:\n        return\n    self.pool = pool",
    ],
)
def test_constructor_requires_unconditional_pool_assignment(initializer: str) -> None:
    source = _pool_store(
        "pool = OtherPool()\n\ndef __init__(self, pool: ConnectionPool[Connection[tuple[object, ...]]], condition):\n"
        f"    {initializer}"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "rebind",
    [
        "pool = make_unknown_pool()",
        "if condition:\n        pool = make_unknown_pool()",
    ],
)
def test_constructor_pool_parameter_must_remain_unmodified(rebind: str) -> None:
    source = _pool_store(
        "def __init__(self, pool: ConnectionPool[Connection[tuple[object, ...]]], condition):\n"
        f"    {rebind}\n    self.pool = pool"
    )
    assert _check(source) == []


def test_duplicate_initializers_abstain_from_pool_provenance() -> None:
    source = _pool_store(
        "def __init__(self, pool: ConnectionPool[Connection[tuple[object, ...]]]):\n    self.pool = pool\n\n"
        "def __init__(self):\n    self.pool = OtherPool()"
    )
    assert _check(source) == []


def test_property_descriptor_invalidates_pool_storage_proof() -> None:
    source = _pool_store(
        "def __init__(self, pool: ConnectionPool[Connection[tuple[object, ...]]]):\n    self.pool = pool\n\n"
        "@property\ndef pool(self):\n    return OtherPool()\n\n@pool.setter\ndef pool(self, value):\n    pass"
    )
    assert _check(source) == []


@pytest.mark.parametrize("replacement", ["self.pool = pool", "del self.pool", 'setattr(self, "pool", pool)'])
def test_cross_method_pool_mutation_invalidates_constructor_proof(replacement: str) -> None:
    source = _pool_store(
        "def __init__(self, pool: ConnectionPool[Connection[tuple[object, ...]]]):\n    self.pool = pool\n\n"
        f"def replace_pool(self, pool):\n    {replacement}"
    )
    assert _check(source) == []


def test_future_connection_binding_does_not_leak_backward() -> None:
    source = """
import psycopg

def load(other, dsn: str):
    with other.cursor() as cursor:
        row = cursor.fetchone()
    with psycopg.connect(dsn) as other:
        pass
    return row
"""
    assert _check(source) == []


def test_same_line_factory_assignment_uses_column_order() -> None:
    safe = _connect_load(
        "cursor.row_factory = class_row(TaskRow); return cursor.fetchone()",
        imports="import psycopg\nfrom psycopg.rows import class_row",
    )
    unsafe = _connect_load(
        "cursor.row_factory = tuple_row; return cursor.fetchone()",
        imports="import psycopg\nfrom psycopg.rows import class_row, tuple_row",
        cursor_args="row_factory=class_row(TaskRow)",
    )
    assert _check(safe) == []
    assert len(_check(unsafe)) == 1


def test_multi_hop_alias_escapes_but_transformed_alias_does_not() -> None:
    unchanged = _connect_load("row = cursor.fetchone()\nresult = row\nreturn result")
    transformed = _connect_load("row = cursor.fetchone()\nrow[0] = normalize(row[0])\nresult = row\nreturn result")
    aliased_then_transformed = _connect_load("rows = cursor.fetchall()\nresult = rows\nrows.reverse()\nreturn result")
    assert len(_check(unchanged)) == 1
    assert _check(transformed) == []
    assert _check(aliased_then_transformed) == []


def test_augmented_assignment_transforms_positional_result() -> None:
    assert _check(_connect_load('rows = cursor.fetchall()\nrows += [("fallback",)]\nreturn rows')) == []


@pytest.mark.parametrize(
    "mutation",
    ["removed = rows.pop()", "assert rows.pop()", "print(rows.pop())", "if rows.pop():\n    pass"],
)
def test_nested_mutating_call_transforms_positional_result(mutation: str) -> None:
    assert _check(_connect_load(f"rows = cursor.fetchall()\n{mutation}\nreturn rows")) == []


def test_non_falling_loop_body_does_not_leak_alias_state() -> None:
    for_loop = _conn_load(
        "result = make_named()\nfor value in values:\n    row = cursor.fetchone()\n    result = row\n"
        "    return make_named()\nreturn result",
        params="conn: Connection[tuple[object, ...]], values",
    )
    while_loop = _conn_load(
        "result = make_named()\nwhile condition:\n    row = cursor.fetchone()\n    result = row\n"
        "    return make_named()\nreturn result",
        params="conn: Connection[tuple[object, ...]], condition",
    )
    assert _check(for_loop) == []
    assert _check(while_loop) == []


def test_chained_alias_assignment_preserves_escape_origin() -> None:
    assert len(_check(_connect_load("row = alias = cursor.fetchone()\nreturn alias"))) == 1


def test_alias_lineage_does_not_cross_sibling_branches() -> None:
    impossible_escape = _conn_load(
        "row = make_named()\nresult = make_named()\nif condition:\n    row = cursor.fetchone()\n"
        "else:\n    result = row\nreturn result",
        params="conn: Connection[tuple[object, ...]], condition: bool",
    )
    possible_escape = _conn_load(
        "row = cursor.fetchone()\nif condition:\n    result = row\nelse:\n    result = transform(row)\nreturn result",
        params="conn: Connection[tuple[object, ...]], condition: bool",
    )
    assert _check(impossible_escape) == []
    assert len(_check(possible_escape)) == 1


def test_conditional_mutation_preserves_the_unmodified_escape_path() -> None:
    source = _conn_load(
        'row = cursor.fetchone()\nalias = row\nif condition:\n    alias.append("derived")\nreturn row',
        params="conn: Connection[tuple[object, ...]], condition",
    )
    assert len(_check(source)) == 1


def test_guarded_wildcard_match_is_not_assumed_exhaustive() -> None:
    source = _conn_load(
        "row = cursor.fetchone()\nmatch value:\n    case _ if condition:\n        row = transform(row)\nreturn row",
        params="conn: Connection[tuple[object, ...]], value, condition",
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize("loop", ["for value in values:", "while values:"])
def test_non_falling_loop_else_makes_following_return_unreachable(loop: str) -> None:
    source = _conn_load(
        f"result = make_named()\n{loop}\n    row = cursor.fetchone()\n    result = row\nelse:\n    return make_named()\nreturn result",
        params="conn: Connection[tuple[object, ...]], values",
    )
    assert _check(source) == []


@pytest.mark.parametrize("abrupt", ["break", "continue"])
def test_abrupt_loop_control_stops_unreachable_alias_flow(abrupt: str) -> None:
    source = _conn_load(
        f"result = make_named()\nfor value in values:\n    row = cursor.fetchone()\n    {abrupt}\n    result = row\nreturn result",
        params="conn: Connection[tuple[object, ...]], values",
    )
    assert _check(source) == []


def test_raise_stops_unreachable_alias_flow() -> None:
    source = _conn_load(
        "result = make_named()\nrow = cursor.fetchone()\nraise RuntimeError\nresult = row\nreturn result"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "shadow",
    [
        "def tuple_row(cursor):\n        return cursor",
        "class tuple_row:\n        pass",
        "from custom_rows import tuple_row",
    ],
)
def test_function_local_binding_shadows_imported_factory(shadow: str) -> None:
    source = f"""
from psycopg import Connection
from psycopg.rows import tuple_row

def load(conn: Connection[tuple[object, ...]]):
    {shadow}
    with conn.cursor(row_factory=tuple_row) as cursor:
        return cursor.fetchone()
"""
    assert _check(source) == []


def test_locally_shadowed_psycopg_connect_abstains() -> None:
    module = """
import psycopg

def load(psycopg):
    with psycopg.connect() as conn, conn.cursor() as cursor:
        return cursor.fetchone()
"""
    direct = """
from psycopg import connect

def load(connect):
    with connect() as conn, conn.cursor() as cursor:
        return cursor.fetchone()
"""
    assert _check(module) == []
    assert _check(direct) == []


def test_nested_function_does_not_escape_outer_cursor() -> None:
    assert _check(_connect_load("def inner():\n    return cursor.fetchone()\nreturn inner")) == []


def test_exact_suppression_on_cursor_or_fetch() -> None:
    cursor_suppressed = """
import psycopg

def load(dsn: str):
    with psycopg.connect(dsn) as conn, conn.cursor() as cursor:  # sarj-noqa: SARJ414 - compatibility tuple
        return cursor.fetchone()
"""
    fetch_suppressed = _connect_load("return cursor.fetchone()  # sarj-noqa: SARJ414 - compatibility tuple")
    assert _check(cursor_suppressed) == []
    assert _check(fetch_suppressed) == []


def test_excludes_tests_migrations_generated_and_malformed_source() -> None:
    source = _connect_load("return cursor.fetchone()")
    assert _check(source, "tests/test_store.py") == []
    assert _check(source, "testing/db_helpers.py") == []
    assert _check(source, "src/test_utils/db.py") == []
    assert _check(source, "src/fakes/db.py") == []
    assert _check(source, "migrations/001.py") == []
    assert _check(f"# @generated\n{source}") == []
    assert _check("def broken(") == []


def test_large_irrelevant_file_stays_bounded() -> None:
    source = "\n".join(f"value_{index} = {index}" for index in range(5_000))
    assert _check(source) == []


@pytest.mark.parametrize("example", tuple(NoPositionalPsycopgRowEscape.public_examples().values()))
def test_public_examples(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count
