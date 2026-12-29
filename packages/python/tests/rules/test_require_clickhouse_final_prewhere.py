import ast
from pathlib import Path

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_clickhouse_final_prewhere import RequireClickhouseFinalPrewhere


_PATH = Path("app/stores/event_store.py")
_TEST_PATH = Path("app/tests/test_event_store.py")


def _run(source: str, *, path: Path = _PATH) -> list[str]:
    ast.parse(source)
    return [diag.code for diag in RequireClickhouseFinalPrewhere().check(path, source)]


def test_flags_filtered_final_query_without_setting() -> None:
    source = """\
from app.clickhouse_client import query_with_timeout

async def count_events(client: object, tenant_id: str) -> object:
    return await query_with_timeout(
        client,
        \"\"\"
        SELECT count()
        FROM events FINAL
        WHERE tenant_id = {tenant_id:UUID}
        \"\"\",
        {"tenant_id": tenant_id},
    )
"""
    assert _run(source) == ["SARJ823"]


def test_flags_module_constant_sql_format_and_double_quoted_table() -> None:
    source = """\
from psycopg.sql import SQL
from app.clickhouse_client import query_with_timeout

_DAILY_SQL = \"\"\"
SELECT id FROM orders AS o FINAL WHERE o.id IN {ids:Array(UUID)}
\"\"\"

async def load(client: object, where: str) -> object:
    await query_with_timeout(client, _DAILY_SQL, {"ids": []})
    query = SQL('SELECT id FROM "orders" FINAL WHERE {where}').format(where=SQL(where)).as_string()
    return await client.row_blocks(query, {}, settings={"max_execution_time": 120})
"""
    assert _run(source) == ["SARJ823", "SARJ823"]


def test_flags_settings_final_and_enclosing_scope_binding() -> None:
    source = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

async def list_rows(client: AsyncClient) -> object:
    outer_sql = "SELECT id FROM records FINAL WHERE status = 'active'"

    async def inner() -> object:
        return await client.query(outer_sql)

    await inner()
    return await client.query(
        "SELECT id FROM records WHERE status = 'active'",
        settings={"final": 1},
    )
"""
    assert _run(source) == ["SARJ823", "SARJ823"]


def test_accepts_sql_settings_enabled_or_explicit_opt_out() -> None:
    source = """\
from app.clickhouse_client import query_with_timeout

async def run(client: object) -> object:
    await query_with_timeout(
        client,
        "SELECT id FROM orders FINAL WHERE id = {id:UUID} SETTINGS optimize_move_to_prewhere_if_final = 1",
    )
    return await query_with_timeout(
        client,
        " ".join((
            "SELECT id FROM records FINAL WHERE title = {title:String}",
            "SETTINGS optimize_move_to_prewhere_if_final = 0",
        )),
    )
"""
    assert _run(source) == []


def test_accepts_python_settings_dict_and_unpacked_constant() -> None:
    source = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

_QUERY_SETTINGS = {
    "final": 1,
    "optimize_move_to_prewhere_if_final": 0,
}

async def run(client: AsyncClient) -> object:
    await client.query("SELECT id FROM records WHERE title = 'a'", settings=_QUERY_SETTINGS)
    return await client.query(
        "SELECT id FROM records FINAL WHERE id IN %(ids)s",
        settings={**_QUERY_SETTINGS, "optimize_move_to_prewhere_if_final": 1},
    )
"""
    assert _run(source) == []


def test_accepts_explicit_prewhere_unfiltered_final_and_fragments() -> None:
    source = """\
from app.clickhouse_client import query_with_timeout

_FRAGMENT = "SELECT item_id FROM reviews FINAL WHERE is_deleted = 0"

async def run(client: object) -> object:
    await query_with_timeout(client, "SELECT count() FROM orders FINAL")
    return await query_with_timeout(
        client,
        "SELECT id FROM orders FINAL PREWHERE id = {id:UUID} WHERE is_deleted = 0",
    )
"""
    assert _run(source) == []


def test_accepts_alias_named_final_and_unrelated_asynch_prefix() -> None:
    alias_source = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

async def run(client: AsyncClient) -> object:
    await client.query("SELECT final.id FROM orders AS final WHERE final.id = 1")
    await client.query("SELECT id FROM orders WHERE final = 1")
    await client.query("SELECT a.id FROM orders a JOIN items ON final = a.id WHERE a.org = 1")
    prefix = "staging_"
    return await client.query(f"SELECT id FROM {prefix}final WHERE id = 1")
"""
    unrelated_import = """\
from app.http import AsyncHttpClient

async def run(client: AsyncHttpClient) -> object:
    return await client.execute("SELECT id FROM orders FINAL WHERE id = 1")
"""
    assert _run(alias_source) == []
    assert _run(unrelated_import) == []


def test_flags_fstring_database_prefix_final_query() -> None:
    source = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

async def run(client: AsyncClient, db: str) -> object:
    return await client.query(f"SELECT id FROM {db}.orders FINAL WHERE id = 1")
"""
    assert _run(source) == ["SARJ823"]


def test_accepts_starred_args_walrus_dynamic_concat_and_shadowed_scopes() -> None:
    source = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

async def run(client: AsyncClient, rest: tuple[object, ...], suffix: str, queries: list[str]) -> object:
    await client.query("SELECT id FROM events FINAL WHERE id = 1", *rest)
    await client.query("SELECT id FROM events FINAL WHERE id = 1 " + suffix)

    sql = "SELECT id FROM events FINAL WHERE id = 1"
    if (sql := sql + " SETTINGS optimize_move_to_prewhere_if_final = 1"):
        await client.query(sql)

    outer = "SELECT id FROM events FINAL WHERE id = 1"
    _ = [client.query(outer) for outer in queries]
    _ = (lambda outer: client.query(outer))("SELECT 1")
    return None
"""
    assert _run(source) == []


def test_accepts_mutated_bindings_dynamic_settings_kwargs_and_positional_settings() -> None:
    source = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

KEY = "optimize_move_to_prewhere_if_final"

async def run(client: AsyncClient, opts: dict[str, object]) -> object:
    sql = "SELECT id FROM events FINAL WHERE id = 1"
    sql += " SETTINGS optimize_move_to_prewhere_if_final = 1"
    await client.query(sql)

    cfg = {"max_execution_time": 60}
    cfg["optimize_move_to_prewhere_if_final"] = 1
    await client.query("SELECT id FROM events FINAL WHERE id = 1", settings=cfg)

    await client.query("SELECT id FROM events FINAL WHERE id = 1", settings={KEY: 1})
    await client.query("SELECT id FROM events FINAL WHERE id = 1", **opts)
    await client.query("SELECT id FROM events FINAL WHERE id = 1", None, {"optimize_move_to_prewhere_if_final": 1})

    reassigned = "SELECT id FROM events FINAL WHERE id = 1 SETTINGS optimize_move_to_prewhere_if_final = 1"
    await client.query(reassigned)
    reassigned = "SELECT id FROM events FINAL WHERE id = 2"
    return await client.query(reassigned)
"""
    assert _run(source) == []


def test_nested_function_binding_does_not_pollute_outer_scope() -> None:
    source = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

async def run(client: AsyncClient) -> object:
    sql = "SELECT id FROM events FINAL WHERE id = 1 SETTINGS optimize_move_to_prewhere_if_final = 1"

    def helper() -> str:
        sql = "SELECT id FROM events FINAL WHERE id = 2"
        return sql

    return await client.query(sql)
"""
    assert _run(source) == []


def test_accepts_suppression_non_clickhouse_and_tests() -> None:
    suppressed = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

async def run(client: AsyncClient) -> object:
    return await client.query("SELECT id FROM events FINAL WHERE id = 1")  # sarj-noqa: SARJ823
"""
    non_ch_module = """\
async def run(client: object) -> object:
    return await client.query("SELECT id FROM events FINAL WHERE id = 1")
"""
    test_module = """\
from clickhouse_connect.driver.asyncclient import AsyncClient

async def test_query(client: AsyncClient) -> object:
    return await client.query("SELECT id FROM events FINAL WHERE id = 1")
"""
    assert _run(suppressed) == []
    assert _run(non_ch_module) == []
    assert _run(test_module, path=_TEST_PATH) == []


def test_rule_metadata() -> None:
    assert RequireClickhouseFinalPrewhere.code == "SARJ823"
    assert RequireClickhouseFinalPrewhere.id == "require-clickhouse-final-prewhere"
    assert RequireClickhouseFinalPrewhere.documentation is not None
    assert RequireClickhouseFinalPrewhere.documentation.default_level is Severity.ERROR
    [finding] = RequireClickhouseFinalPrewhere().check(
        _PATH,
        "from clickhouse_connect.driver.asyncclient import AsyncClient\n"
        "async def f(c: AsyncClient) -> object:\n"
        '    return await c.query("SELECT id FROM events FINAL WHERE id = 1")\n',
    )
    assert finding.severity is Severity.ERROR
