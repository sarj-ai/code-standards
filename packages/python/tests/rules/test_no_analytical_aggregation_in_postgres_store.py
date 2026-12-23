from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_sql_lint.postgres_policy import normalize_postgres_ctas
import sqlglot

from sarj_python_lint.__main__ import analyze, check_source, main
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Diagnostic, RuleExample, Severity
from sarj_python_lint.rules._first_party import FirstPartyFacts
from sarj_python_lint.rules._nominal_project import NominalProjectFacts
from sarj_python_lint.rules.complex_postgres_query_requires_architecture_review import (
    ComplexPostgresQueryRequiresArchitectureReview,
)
from sarj_python_lint.rules.no_analytical_aggregation_in_postgres_store import (
    NoAnalyticalAggregationInPostgresStore,
    analytical_signal,
)


if TYPE_CHECKING:
    from sqlglot.tokenizer_core import Token


def _check(source: str, filename: str = "event_store.py") -> list[Diagnostic]:
    return NoAnalyticalAggregationInPostgresStore().check(Path(filename), source)


_PUBLIC_EXAMPLES = NoAnalyticalAggregationInPostgresStore.public_examples()


@pytest.mark.parametrize(
    "source",
    [
        "connection.execute('SELECT COUNT(*) FROM event')\n",
        "import duckdb\nconnection.execute('SELECT DISTINCT id FROM event')\n",
    ],
)
def test_modules_without_transactional_drivers_skip_query_recovery(source: str) -> None:
    context = PythonFileContext(Path("service.py"), source)

    assert NoAnalyticalAggregationInPostgresStore().check_context(context) == []
    assert "docstring_node_ids" not in vars(context)
    assert "imports" not in vars(context)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "SELECT org_id, status, COUNT(*), AVG(amount) FROM item GROUP BY org_id, status",
            "grouped reporting shape",
        ),
        ("SELECT org_id, status, COUNT(*), AVG(amount) FROM item WHERE id=%s GROUP BY org_id, status", None),
        ("SELECT org_id, COUNT(*) FROM item GROUP BY org_id", None),
        ("SELECT org_id, status, COUNT(*), AVG(amount) FROM item GROUP BY org_id, status FOR UPDATE", None),
        ("SELECT COUNT(*) FROM item WHERE label='unterminated GROUP BY id", None),
    ],
)
def test_legacy_architecture_overlap_helper_preserves_signals(query: str, expected: str | None) -> None:
    assert analytical_signal(query) == expected


def test_legacy_architecture_overlap_helper_abstains_on_parser_recursion() -> None:
    query = "SELECT COUNT(*) FROM (" * 200 + "SELECT id FROM item" + ") grouped GROUP BY id" * 200
    assert analytical_signal(query) is None


def test_legacy_architecture_overlap_helper_preserves_supported_signal_without_private_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    query = (
        "SELECT org_id, status, COUNT(*), AVG(amount) FROM item GROUP BY org_id, status; "
        "VACUUM private_synthetic_marker"
    )
    assert analytical_signal(query) == "grouped reporting shape"
    assert caplog.records == []


@pytest.mark.parametrize(
    "example",
    tuple(_PUBLIC_EXAMPLES.values()),
    ids=tuple(_PUBLIC_EXAMPLES),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize(
    "function",
    [
        "STDDEV_POP(latency_ms)",
        "VAR_SAMP(latency_ms)",
        "CORR(duration_ms, cost)",
        "COVAR_POP(duration_ms, cost)",
        "REGR_SLOPE(cost, duration_ms)",
        "PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms)",
    ],
)
def test_flags_strong_statistical_postgres_aggregates(function: str) -> None:
    source = f'import psycopg\nQUERY = "SELECT {function} FROM event"\n'  # ruff:ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].severity is Severity.ERROR


def test_flags_postgres_time_bucketed_rollup() -> None:
    source = """import asyncpg
QUERY = \"SELECT DATE_TRUNC('hour', occurred_at), COUNT(*), AVG(latency_ms) FROM event GROUP BY 1\"
"""
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert "GROUP BY" in diagnostics[0].message


@pytest.mark.parametrize(
    "query",
    [
        "SELECT organization_id, status, COUNT(*), AVG(duration) FROM call GROUP BY organization_id, status",
        "SELECT organization_id, COUNT(*), MIN(started_at), MAX(ended_at) FROM call GROUP BY organization_id",
    ],
)
def test_flags_broad_grouped_reporting_shapes(query: str) -> None:
    diagnostics = _check(f'import psycopg\nq = "{query}"\n')
    assert len(diagnostics) == 1
    assert "GROUP BY" in diagnostics[0].message


@pytest.mark.parametrize(
    "query",
    [
        "SELECT status, COUNT(*), AVG(duration) FROM call WHERE id = %s GROUP BY status",
        "SELECT organization_id, status, COUNT(*), AVG(duration) FROM call WHERE id = %s GROUP BY organization_id, status",
        "SELECT organization_id, status, COUNT(*), AVG(duration) FROM call GROUP BY organization_id, status FOR UPDATE",
    ],
)
def test_bounds_and_locks_do_not_bypass_datastore_policy(query: str) -> None:
    assert len(_check(f'import psycopg\nq = "{query}"\n')) == 1


@pytest.mark.parametrize(
    "source",
    [
        'import psycopg\nq = "SELECT SUM(amount) FROM ledger WHERE account_id = %s FOR UPDATE"\n',
        'import psycopg\nq = "SELECT MIN(run_at) FROM job WHERE queue = %s"\n',
        'import psycopg\nq = "SELECT MAX(version) FROM migration FOR UPDATE"\n',
        'import psycopg\nq = "SELECT DISTINCT user_id FROM member WHERE org_id = %s"\n',
        'import psycopg\nq = "SELECT JSONB_AGG(child) FROM child WHERE parent_id = %s"\n',
        'import psycopg\nq = "SELECT status, COUNT(*) FROM task GROUP BY status"\n',
        'import psycopg\nq = "UPDATE cache SET count = (SELECT COUNT(*) FROM item)"\n',
    ],
)
def test_previously_exempt_aggregate_shapes_are_blocking(source: str) -> None:
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "q = \"SELECT DATE_TRUNC('day', ts), COUNT(*) FROM event GROUP BY 1\"\n",
        '# import psycopg\nq = "SELECT DISTINCT id FROM event"\n',
        'DRIVER = "psycopg"\nq = "SELECT DISTINCT id FROM event"\n',
        'import fake_psycopg\nq = "SELECT DISTINCT id FROM event"\n',
        'from .psycopg import Connection\nq = "SELECT DISTINCT id FROM event"\n',
    ],
)
def test_requires_native_backend_ownership(source: str) -> None:
    assert _check(source) == []


def test_sql_in_docstrings_is_not_executable() -> None:
    source = '''import psycopg

def report() -> None:
    """Never run SELECT STDDEV(latency) FROM event in PostgreSQL."""
'''
    assert _check(source) == []


def test_generated_module_is_excluded() -> None:
    source = """# Code generated by sqlc. DO NOT EDIT.
import psycopg
q = "SELECT STDDEV(latency) FROM event"
"""
    assert _check(source) == []


def test_mixed_backend_module_classifies_each_query() -> None:
    source = """import psycopg
import clickhouse_connect

def report(pg: psycopg.Connection) -> None:
    pg.execute("SELECT COUNT(*) FROM event")
    clickhouse_connect.get_client().query("SELECT COUNT(*) FROM event")
"""
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 5


def test_bigquery_query_in_mixed_module_is_excluded() -> None:
    source = """import psycopg
from google.cloud import bigquery
q = "SELECT PERCENTILE_CONT(duration, 0.9) FROM `project.dataset.event`"
"""
    assert _check(source) == []


def test_concatenated_cte_is_detected_once() -> None:
    source = """import psycopg
q = "WITH samples AS (SELECT latency FROM event) " + "SELECT STDDEV(latency) FROM samples"
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize("filename", ["test_event_store.py", "tests/stores/event.py"])
def test_test_modules_are_excluded(filename: str) -> None:
    source = 'import psycopg\nq = "SELECT STDDEV(latency) FROM event"\n'
    assert _check(source, filename) == []


def test_parse_failure_returns_no_diagnostics() -> None:
    source = 'import psycopg\nq = "SELECT STDDEV(latency) FROM event"\ndef (:\n'
    assert _check(source) == []


def test_diagnostic_metadata() -> None:
    diagnostics = _check('import psycopg\nq = "SELECT STDDEV(latency) FROM event"\n')
    assert len(diagnostics) == 1
    diagnostic = diagnostics[0]
    assert diagnostic.code == "SARJ020"
    assert diagnostic.path == Path("event_store.py")
    assert (diagnostic.line, diagnostic.col) == (2, 5)
    assert diagnostic.severity is Severity.ERROR
    assert "ClickHouse" in diagnostic.message


@pytest.mark.parametrize("filename", ["service.py", "routes/report.py", "jobs/reconcile.py", "client.py"])
def test_policy_is_independent_of_module_naming(filename: str) -> None:
    assert (
        len(_check('from psycopg_pool import AsyncConnectionPool\nq = "SELECT DISTINCT id FROM event"\n', filename))
        == 1
    )


_POLICY_QUERIES = (
    "SELECT DISTINCT id FROM event",
    "SELECT DISTINCT ON (team_id) id FROM event ORDER BY team_id",
    "SELECT team_id FROM event GROUP BY team_id",
    "SELECT team_id FROM event GROUP/* comment */BY team_id",
    "SELECT team_id FROM event GROUP /* comment */ BY team_id",
    "SELECT team_id FROM event GROUP-- comment\r\nBY team_id",
    "SELECT team_id FROM event GROUP/* first\r\nsecond */BY team_id",
    "SELECT team_id, COUNT(*) FROM event GROUP BY team_id LIMIT 1",
    "SELECT COUNT(*) FROM event",
    "SELECT COUNT(DISTINCT team_id) FROM event",
    "SELECT SUM(cost) FROM event",
    "SELECT AVG(cost) FROM event",
    "SELECT MIN(created_at) FROM event",
    "SELECT MAX(created_at) FROM event",
    "SELECT ARRAY_AGG(id) FROM event",
    "SELECT STRING_AGG(name, ',') FROM event",
    "SELECT JSONB_AGG(event) FROM event",
    "SELECT JSON_AGG(NULL), JSON_AGG(NULL) FROM event",
    "SELECT JSON_AGG(TRUE), JSON_AGG(FALSE) FROM event",
    "SELECT JSON_AGG(NULL), JSON_AGG(TRUE), JSON_AGG(FALSE)",
    "SELECT JSON_AGG(NULL), JSON_AGG(NULL); SELECT JSON_AGG(TRUE), JSON_AGG(FALSE)",
    "SELECT BOOL_AND(active) FROM event",
    "SELECT COUNT(*) OVER (PARTITION BY team_id) FROM event",
    "WITH report AS (SELECT DISTINCT id FROM event) SELECT id FROM report",
    "SELECT id FROM event WHERE id IN (SELECT MIN(id) FROM event)",
    "INSERT INTO report SELECT team_id, COUNT(*) FROM event GROUP BY team_id",
    "UPDATE report SET total = (SELECT COUNT(*) FROM event)",
    "DELETE FROM report WHERE total < (SELECT COUNT(*) FROM event)",
    "SELECT COUNT(*) FROM event WHERE id = %(event_id)s LIMIT 1",
    "SELECT COUNT(*) FROM event WHERE id = $1",
    "SELECT COUNT(1)",
    "SELECT 1 GROUP BY 1",
)


@pytest.mark.parametrize("query", _POLICY_QUERIES)
def test_parsed_policy_shapes_are_blocking(query: str) -> None:
    [finding] = _check(f"import psycopg\nq = {query!r}\n")
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM event WHERE id = %s LIMIT 1",
        "SELECT EXISTS(SELECT 1 FROM event WHERE id = $1)",
        "SELECT id FROM event WHERE cost IS DISTINCT FROM 0",
        "SELECT id FROM event WHERE cost IS NOT DISTINCT FROM 0",
        "SELECT 'SELECT DISTINCT id FROM event' AS example FROM event",
        'SELECT "DISTINCT", "GROUP BY", "COUNT" FROM event',
        "SELECT id /* COUNT(*) GROUP BY id */ FROM event -- DISTINCT",
        "SELECT $$SELECT COUNT(*) FROM event$$ AS example",
        "SELECT id FROM event WHERE id = %(count)s",
        "SELECT ROW_NUMBER() OVER (ORDER BY id) FROM event",
        "SELECT COALESCE(cost, 0) FROM event",
        "SELECT id FROM event UNION ALL SELECT id FROM archive",
        "SELECT DISTINCT FROM",
    ],
)
def test_near_miss_sql_is_not_an_aggregate_policy_violation(query: str) -> None:
    assert _check(f"import psycopg\nq = {query!r}\n") == []


@pytest.mark.parametrize(
    "driver",
    [
        "psycopg",
        "psycopg2",
        "psycopg_pool",
        "asyncpg",
        "sqlite3",
        "aiosqlite",
        "mysql.connector",
        "pymysql",
        "aiomysql",
        "asyncmy",
        "sqlalchemy.dialects.postgresql",
        "sqlalchemy.dialects.mysql",
        "sqlalchemy.dialects.sqlite",
    ],
)
def test_known_transactional_drivers_own_module_queries(driver: str) -> None:
    source = f"import {driver} as driver\nq = 'SELECT DISTINCT id FROM event'\n"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "driver",
    [
        "clickhouse_connect",
        "clickhouse_driver",
        "asynch",
        "google.cloud.bigquery",
        "duckdb",
        "snowflake.connector",
        "trino",
        "pyathena",
        "databricks.sql",
    ],
)
def test_analytical_drivers_allow_the_same_queries(driver: str) -> None:
    source = f"import {driver}\nq = 'SELECT DISTINCT id, COUNT(*) FROM event GROUP BY id'\n"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    assert _check(source) == []


@pytest.mark.parametrize(
    "expression",
    [
        'f"SELECT DISTINCT id FROM {table}"',
        '"SELECT DISTINCT id FROM " + table',
        '"SELECT COUNT(*) " + "FROM event"',
        '"SELECT DISTINCT id FROM {}".format(table)',
        'SQL("SELECT DISTINCT id FROM {}").format(Identifier(table))',
    ],
)
def test_static_tokens_survive_recoverable_query_compositions(expression: str) -> None:
    source = f"from psycopg.sql import SQL, Identifier\nq = {expression}\n"
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "receiver",
    [
        "psycopg.connect()",
        "psycopg.Connection.connect()",
        "psycopg.AsyncConnection.connect()",
        "psycopg.connect().cursor()",
    ],
)
def test_native_transactional_sinks_in_mixed_modules(receiver: str) -> None:
    source = f"import psycopg\nimport duckdb\n{receiver}.execute('SELECT DISTINCT id FROM event')\n"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "import psycopg\nimport duckdb\nq = 'SELECT COUNT(*) FROM event'\n",
        "import psycopg\nimport duckdb\nunknown.execute('SELECT COUNT(*) FROM event')\n",
        "import psycopg\nimport duckdb\nduckdb.connect().execute('SELECT COUNT(*) FROM event')\n",
        "import psycopg\nimport duckdb\ndef report(pg):\n    pg.execute('SELECT COUNT(*) FROM event')\n",
        "import psycopg\nimport duckdb\ndef report(pg: psycopg.Connection):\n    pg = duckdb.connect()\n    pg.execute('SELECT COUNT(*) FROM event')\n",
    ],
)
def test_ambiguous_and_analytical_sinks_in_mixed_modules_abstain(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    ("tail", "exit_code"),
    [
        ("", 1),
        ("  # sarj-noqa: SARJ020 -- reviewed atomic invariant", 0),
    ],
)
def test_native_cli_enforces_policy_and_exact_exceptions(tmp_path: Path, tail: str, exit_code: int) -> None:
    path = tmp_path / "service.py"
    source = f"import psycopg\nq = 'SELECT COUNT(*) FROM event'{tail}\n"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    path.write_text(source)
    assert main(["check", "--rule", NoAnalyticalAggregationInPostgresStore.id, str(path)]) == exit_code


@pytest.mark.parametrize(
    ("driver", "query", "count"),
    [
        ("psycopg", "SELECT distinctrow FROM event", 0),
        ("psycopg", 'SELECT "distinctrow" FROM event', 0),
        ("mysql.connector", "SELECT DISTINCTROW id FROM event", 1),
        ("psycopg", 'SELECT "GROUP" /* gap */ "BY" FROM event', 0),
        ("mysql.connector", "SELECT `GROUP` /* gap */ `BY` FROM event", 0),
        ("sqlite3", "SELECT [GROUP] /* gap */ [BY] FROM event", 0),
        ("sqlite3", "SELECT [a--b], COUNT(*) FROM event", 1),
        ("sqlite3", "SELECT [a--b] FROM event GROUP/* gap */BY [a--b]", 1),
        ("sqlite3", "SELECT [a--b] FROM event GROUP-- gap\r\nBY [a--b]", 1),
        ("mysql.connector", "SELECT id FROM event GROUP/* gap */BY id", 1),
        ("mysql.connector", "SELECT id FROM event GROUP-- gap\r\nBY id", 1),
        ("psycopg", "SELECT 'GROUP/*keep*/BY' FROM event", 0),
        ("psycopg", 'SELECT pg_catalog."sum" /* gap */ (NULL) FROM event', 1),
        ("psycopg", 'SELECT public."sum" /* gap */ (NULL) FROM event', 0),
        ("psycopg", "SELECT XMLAGG(NULL) FROM event", 1),
        ("psycopg", "SELECT RANGE_INTERSECT_AGG(NULL) FROM event", 1),
        ("sqlite3", "SELECT JSONB_GROUP_ARRAY(NULL) FROM event", 1),
        ("sqlite3", "SELECT MIN(a,b) FROM event", 0),
        ("sqlite3", "SELECT MAX(a,b) FROM event", 0),
        ("sqlite3", "SELECT MIN(a) FROM event", 1),
        ("sqlite3", "SELECT TOTAL(cost) FROM event", 1),
        ("sqlite3", "SELECT JSON_GROUP_ARRAY(id) FROM event", 1),
        ("sqlite3", "SELECT JSON_GROUP_OBJECT(id,cost) FROM event", 1),
        ("mysql.connector", "SELECT ANY_VALUE(id) FROM event", 0),
        ("mysql.connector", "SELECT STD(cost) FROM event", 1),
        ("mysql.connector", "SELECT JSON_ARRAYAGG(id) FROM event", 1),
        ("mysql.connector", "SELECT JSON_OBJECTAGG(id,cost) FROM event", 1),
        ("psycopg", "SELECT ANY_VALUE(id) FROM event", 1),
        ("psycopg", "SELECT JSONB_OBJECT_AGG_UNIQUE_STRICT(id,cost) FROM event", 1),
    ],
)
def test_dialect_specific_aggregate_and_scalar_semantics(driver: str, query: str, count: int) -> None:
    assert len(_check(f"import {driver}\nq = {query!r}\n")) == count


@pytest.mark.parametrize(
    "setup",
    [
        "def report(db: psycopg.Connection):",
        "def report(db: 'psycopg.Connection'):",
        "def report():\n    db = psycopg.connect()",
        "def report():\n    db = psycopg.connect().cursor()",
        "def report():\n    with psycopg.connect() as db:",
    ],
)
def test_mixed_backend_native_bindings_and_annotations(setup: str) -> None:
    indent = "        " if "with " in setup else "    "
    query = "SELECT DISTINCT id FROM event"
    source = f"import psycopg\nimport duckdb\n{setup}\n{indent}db.execute(query={query!r})\n"
    assert len(_check(source)) == 1


@pytest.mark.parametrize("mutation", ["db.execute = other", "unknown(db)"])
def test_mixed_backend_mutated_or_escaped_receivers_abstain(mutation: str) -> None:
    query = "SELECT COUNT(*) FROM event"
    source = f"import psycopg\nimport duckdb\ndef report(db: psycopg.Connection):\n    {mutation}\n    db.execute({query!r})\n"
    assert _check(source) == []


@pytest.mark.parametrize("suppress", [False, True])
def test_aggregate_error_precedes_complexity_only_when_present(*, suppress: bool) -> None:
    query = "SELECT * FROM owner JOIN (SELECT team_id, COUNT(*) FROM event JOIN tag ON tag.event_id = event.id GROUP BY team_id) report ON TRUE"
    tail = "  # sarj-noqa: SARJ020 -- reviewed atomic invariant" if suppress else ""
    source = f"import psycopg\ncursor.execute({query!r}){tail}\n"
    findings = check_source(
        [NoAnalyticalAggregationInPostgresStore(), ComplexPostgresQueryRequiresArchitectureReview()],
        Path("service.py"),
        source,
    )
    expected = [("SARJ437", Severity.WARNING)] if suppress else [("SARJ020", Severity.ERROR)]
    assert [(finding.code, finding.severity) for finding in findings] == expected


@pytest.mark.parametrize("reexports", [0, 1, 2])
@pytest.mark.parametrize("driver", ["clickhouse_connect", "duckdb"])
def test_first_party_analytical_protocols_do_not_become_postgres_queries(
    tmp_path: Path, reexports: int, driver: str
) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n')
    package = tmp_path / "example"
    package.mkdir()
    (package / "__init__.py").write_text("")
    provider = f"import {driver}\nfrom typing import Protocol\nclass QueryBoundary(Protocol):\n    def query(self, sql: str) -> str: ...\n"
    (package / "provider.py").write_text(provider)
    imported = "provider"
    for index in range(reexports):
        name = f"alias_{index}"
        (package / f"{name}.py").write_text(f"from example.{imported} import QueryBoundary as QueryBoundary\n")
        imported = name
    query = "SELECT team_id,COUNT(*) FROM event GROUP BY team_id"
    path = package / "service.py"
    source = f"import psycopg\nfrom example.{imported} import QueryBoundary\ndef report(client: QueryBoundary):\n    client.query({query!r})\npsycopg.connect().execute({query!r})\n"
    path.write_text(source)
    findings = analyze([NoAnalyticalAggregationInPostgresStore.id], [path])
    assert [(finding.line, finding.severity) for finding in findings] == [(5, Severity.ERROR)]


def test_clickhouse_names_without_analytical_source_do_not_exempt_postgres(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n')
    package = tmp_path / "example"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "provider.py").write_text(
        "import psycopg\nclass ClickHouseQueryClient:\n    def query(self, sql: str) -> str: ...\n"
    )
    path = package / "service.py"
    path.write_text(
        "import psycopg\nfrom example.provider import ClickHouseQueryClient\ndef report(client: ClickHouseQueryClient):\n    client.query('SELECT COUNT(*) FROM event')\n"
    )
    assert len(analyze([NoAnalyticalAggregationInPostgresStore.id], [path])) == 1


def _namespace_wrapper_project(
    tmp_path: Path,
    annotation: str,
    *,
    declared_dependency: bool,
    generated_provider: bool = False,
    generated_reexport: bool = False,
) -> Path:
    (tmp_path / ".git").mkdir()
    workspace = tmp_path / "python"
    workspace.mkdir()
    (workspace / "pyproject.toml").write_text('[tool.uv.workspace]\nmembers = ["common", "webserver"]\n')
    common = workspace / "common"
    webserver = workspace / "webserver"
    provider = common / "acme" / "platform" / "common"
    consumer = webserver / "acme" / "platform" / "web"
    provider.mkdir(parents=True)
    consumer.mkdir(parents=True)
    (common / "pyproject.toml").write_text('[project]\nname = "sample-core"\nversion = "0.1.0"\n')
    dependencies = '["sample-core"]' if declared_dependency else "[]"
    (webserver / "pyproject.toml").write_text(
        f'[project]\nname = "sample-web"\nversion = "0.1.0"\ndependencies = {dependencies}\n'
    )
    # The import namespace spans distributions without package initializers.
    (provider / "provider.py").write_text(
        ("# @generated\n" if generated_provider else "") + "from clickhouse_connect.driver import create_async_client\n"
        "from typing import Protocol\n"
        "class QueryBoundary(Protocol):\n"
        "    def query(self, sql: str) -> str: ...\n"
    )
    (consumer / "client.py").write_text(
        ("# @generated\n" if generated_reexport else "")
        + "from acme.platform.common.provider import QueryBoundary as QueryBoundary\n"
    )
    query = "SELECT team_id,COUNT(*) FROM event GROUP BY team_id"
    path = consumer / "service.py"
    path.write_text(
        "from typing import TYPE_CHECKING\n"
        "import psycopg\n"
        "if TYPE_CHECKING:\n"
        "    from acme.platform.web.client import QueryBoundary\n"
        "\n"
        f"def report(client: {annotation}):\n"
        f"    query = {query!r}\n"
        "    return client.query(query)\n"
        "\n"
        f"psycopg.connect().execute({query!r})\n"
    )
    return path


@pytest.mark.parametrize("annotation", ["QueryBoundary", "'QueryBoundary'"])
@pytest.mark.parametrize("declared_dependency", [True, False])
def test_namespace_analytical_wrappers_follow_owned_distributions(
    tmp_path: Path, annotation: str, *, declared_dependency: bool
) -> None:
    path = _namespace_wrapper_project(tmp_path, annotation, declared_dependency=declared_dependency)
    findings = analyze([NoAnalyticalAggregationInPostgresStore.id], [path])
    expected_lines = [10] if declared_dependency else [7, 10]
    assert [(finding.line, finding.severity) for finding in findings] == [
        (line, Severity.ERROR) for line in expected_lines
    ]


@pytest.mark.parametrize("annotation", ["QueryBoundary", "'QueryBoundary'"])
@pytest.mark.parametrize("declared_dependency", [True, False])
@pytest.mark.parametrize("generated", ["provider", "reexport", "both"])
def test_generated_namespace_analytical_wrappers_retain_backend_ownership(
    tmp_path: Path, annotation: str, generated: str, *, declared_dependency: bool
) -> None:
    path = _namespace_wrapper_project(
        tmp_path,
        annotation,
        declared_dependency=declared_dependency,
        generated_provider=generated in {"provider", "both"},
        generated_reexport=generated in {"reexport", "both"},
    )
    expected_lines = [10] if declared_dependency else [7, 10]
    assert [
        (finding.line, finding.severity) for finding in analyze([NoAnalyticalAggregationInPostgresStore.id], [path])
    ] == [(line, Severity.ERROR) for line in expected_lines]


@pytest.mark.parametrize("first_mode", [False, True])
def test_generated_source_cache_keeps_nominal_inventories_excluded(tmp_path: Path, *, first_mode: bool) -> None:
    path = _namespace_wrapper_project(
        tmp_path, "QueryBoundary", declared_dependency=True, generated_provider=True, generated_reexport=True
    )
    ownership = NominalProjectFacts()
    first_party = FirstPartyFacts()
    provider = path.parents[4] / "common/acme/platform/common/provider.py"
    modules = {"acme.platform.common.provider", "acme.platform.web.client"}
    for include_generated in (first_mode, not first_mode, first_mode):
        sources = ownership.sources(path, first_party, include_generated=include_generated)
        assert modules <= sources.keys() if include_generated else modules.isdisjoint(sources)
        own_sources = ownership.sources(provider, first_party, include_generated=include_generated)
        assert ("acme.platform.common.provider" in own_sources) is include_generated
    assert modules.isdisjoint(ownership.sources(path, first_party))


@pytest.mark.parametrize(
    ("query", "count"),
    [
        ("SELECT pg_catalog.sum(cost) FROM event", 1),
        ('SELECT "pg_catalog"."sum"(cost) FROM event', 1),
        ("SELECT pg_catalog.count(*) FROM event", 1),
        ('SELECT "SUM"(cost) FROM event', 0),
        ('SELECT "sum"(cost) FROM event', 1),
        ('SELECT "JSONB_AGG"(cost) FROM event', 0),
        ('SELECT "jsonb_agg"(cost) FROM event', 1),
        ("SELECT public.jsonb_agg(cost) FROM event", 0),
        ("SELECT app.sum(cost) FROM event", 0),
        ('SELECT "PG_CATALOG".sum(cost) FROM event', 0),
        ('SELECT %(value)s, "SUM"(cost) FROM event', 0),
        ('SELECT %(value)s, "sum"(cost) FROM event', 1),
        ('SELECT "JSON_AGG"(NULL), "JSON_AGG"(NULL) FROM event', 0),
        ('SELECT "json_agg"(NULL), "json_agg"(NULL) FROM event', 1),
        ('SELECT "JSON_AGG"(NULL), custom.json_agg(NULL) FROM event', 0),
        ('SELECT "JSON_AGG"(NULL), JSON_AGG(NULL) FROM event', 1),
        ('SELECT JSON_AGG(NULL), "JSON_AGG"(NULL) FROM event', 1),
        ('SELECT "JSON_AGG"(TRUE), "JSON_AGG"(FALSE) FROM event', 0),
        ('SELECT "JSON_AGG"("JSON_AGG"(NULL)), custom.json_agg(NULL) FROM event', 0),
        ('SELECT "JSON_AGG"("JSON_AGG"(NULL)), JSON_AGG(FALSE) FROM event', 1),
        ('WITH prior AS (SELECT "JSON_AGG"(NULL) FROM event) SELECT JSON_AGG(NULL) FROM prior', 1),
        ('WITH prior AS (SELECT JSON_AGG(NULL) FROM event) SELECT "JSON_AGG"(NULL) FROM prior', 1),
        ('WITH prior AS (SELECT custom.json_agg(NULL) FROM event) SELECT "JSON_AGG"(NULL) FROM prior', 0),
        ('SELECT "JSON_AGG"(NULL) FROM event; SELECT JSON_AGG(NULL) FROM archive', 1),
        ('SELECT "JSON_AGG"(NULL) FROM event; SELECT custom.json_agg(NULL) FROM archive', 0),
        ('SELECT JSON_AGG(NULL); SELECT "JSON_AGG"(NULL)', 1),
        ('SELECT "JSON_AGG"(NULL); SELECT JSON_AGG(NULL)', 1),
        ('SELECT "JSON_AGG"(NULL); SELECT custom.json_agg(NULL)', 0),
        ('SELECT custom.json_agg(NULL); SELECT "JSON_AGG"(NULL)', 0),
        ("SELECT ';' AS marker; SELECT \"JSON_AGG\"(NULL), custom.json_agg(NULL)", 0),
        ("SELECT $$;$$ AS marker; SELECT JSON_AGG(NULL), JSON_AGG(NULL)", 1),
    ],
)
def test_builtin_function_identity_uses_original_sql(query: str, count: int) -> None:
    assert len(_check(f"import psycopg\nq = {query!r}\n")) == count


@pytest.mark.parametrize(
    ("driver", "prefix", "count"),
    [
        ("psycopg", "EXPLAIN ANALYZE", 1),
        ("psycopg", "EXPLAIN ANALYZE VERBOSE", 1),
        ("psycopg", "EXPLAIN (ANALYZE)", 1),
        ("psycopg", "EXPLAIN (ANALYZE TRUE, BUFFERS)", 1),
        ("psycopg", "EXPLAIN (FORMAT JSON, ANALYZE ON)", 1),
        ("psycopg", "EXPLAIN (ANALYZE 1)", 1),
        ("psycopg", "EXPLAIN /* boundary */ ANALYZE", 1),
        ("psycopg", "EXPLAIN", 0),
        ("psycopg", "EXPLAIN VERBOSE", 0),
        ("psycopg", "EXPLAIN (ANALYZE FALSE)", 0),
        ("psycopg", "EXPLAIN (ANALYZE OFF)", 0),
        ("psycopg", "EXPLAIN (ANALYZE 0)", 0),
        ("psycopg", "EXPLAIN (FORMAT JSON)", 0),
        ("psycopg", "EXPLAIN (ANALYZE TRUE, ANALYZE TRUE)", 0),
        ("mysql.connector", "EXPLAIN ANALYZE", 1),
        ("mysql.connector", "EXPLAIN ANALYZE FORMAT=TREE", 1),
        ("mysql.connector", "EXPLAIN", 0),
        ("mysql.connector", "EXPLAIN FORMAT=JSON", 0),
        ("sqlite3", "EXPLAIN", 0),
        ("sqlite3", "EXPLAIN QUERY PLAN", 0),
    ],
)
def test_only_executing_explain_queries_are_aggregation_work(driver: str, prefix: str, count: int) -> None:
    query = f"{prefix} SELECT COUNT(*) FROM event"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    assert len(_check(f"import {driver}\nq = {query!r}\n")) == count


@pytest.mark.parametrize("operation", ["UNION", "INTERSECT", "EXCEPT"])
@pytest.mark.parametrize("modifier", ["", "DISTINCT", "ALL"])
def test_set_deduplication_cannot_bypass_distinct_policy(operation: str, modifier: str) -> None:
    query = f"SELECT id FROM event {operation} {modifier} SELECT id FROM archive"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    assert len(_check(f"import psycopg\nq = {query!r}\n")) == int(modifier != "ALL")


@pytest.mark.parametrize("annotation", ["Connection", "'Connection'"])
def test_type_only_native_connection_annotations_retain_backend_proof(annotation: str) -> None:
    query = "SELECT COUNT(*) FROM event"
    source = f"from typing import TYPE_CHECKING\nimport duckdb\nif TYPE_CHECKING:\n    from psycopg import Connection\ndef report(db: {annotation}):\n    db.execute({query!r})\n"
    assert len(_check(source)) == 1


def test_local_annotation_shadow_cannot_claim_postgres_ownership() -> None:
    source = "import duckdb\nfrom psycopg import Connection\ndef outer():\n    Connection = duckdb.DuckDBPyConnection\n    def report(db: Connection):\n        db.execute('SELECT COUNT(*) FROM event')\n"
    assert _check(source) == []


@pytest.mark.parametrize("table", ["TEMP TABLE report", 'TEMPORARY TABLE IF NOT EXISTS "report.schema"."ON COMMIT"'])
@pytest.mark.parametrize("on_commit", ["DROP", "DELETE ROWS", "PRESERVE ROWS"])
@pytest.mark.parametrize(
    "query", ["SELECT DISTINCT id FROM event", "SELECT COUNT(*) FROM event", "SELECT id FROM event GROUP BY id"]
)
def test_temporary_ctas_executes_its_policy_query(table: str, on_commit: str, query: str) -> None:
    sql = f"CREATE {table} ON COMMIT {on_commit} AS WITH rows AS ({query}) SELECT * FROM rows;"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    [finding] = _check(f"import psycopg\nq = {sql!r}\n")
    assert finding.code == "SARJ020"
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM event WHERE id = $1",
        "SELECT EXISTS(SELECT 1 FROM event WHERE id = $1)",
        "SELECT 'SELECT DISTINCT id FROM event; ON COMMIT DROP AS' AS example",
        'SELECT "DISTINCT", "COUNT" FROM event',
        "SELECT $$SELECT DISTINCT id FROM event;$$ AS example",
        "SELECT id /* COUNT(*) DISTINCT */ FROM event",
    ],
)
def test_temporary_ctas_does_not_promote_query_data_or_operational_reads(query: str) -> None:
    sql = f"CREATE TEMP TABLE report ON COMMIT DROP AS WITH rows AS ({query}) SELECT * FROM rows;"  # ruff: ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    assert _check(f"import psycopg\nq = {sql!r}\n") == []


def test_temporary_ctas_preserves_python_literal_locations_and_single_diagnostic() -> None:
    sql = '-- header\r\nCREATE TEMP TABLE "ON COMMIT DROP AS" ON /* one\r\ntwo */ COMMIT /* three */ DROP AS\r\nWITH rows AS (\r\n  SELECT DISTINCT id, COUNT(*) FROM event GROUP BY id\r\n) SELECT * FROM rows;'
    [finding] = _check(f"import psycopg\n\ncursor.execute({sql!r})\n")
    assert (finding.line, finding.col) == (3, 16)


@pytest.mark.parametrize("tail", ["", "  # sarj-noqa: SARJ020 -- reviewed transactional invariant"])
def test_temporary_ctas_native_exception_uses_the_original_python_line(tmp_path: Path, tail: str) -> None:
    path = tmp_path / "service.py"
    sql = "CREATE TEMP TABLE report ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;"
    path.write_text(f"import psycopg\ncursor.execute({sql!r}){tail}\n")
    assert main(["check", "--rule", NoAnalyticalAggregationInPostgresStore.id, str(path)]) == int(not tail)


@pytest.mark.parametrize(
    ("sql", "count"),
    [
        (
            "COPY event FROM STDIN;\nCREATE TEMP TABLE payload ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;\n\\.\n",
            0,
        ),
        (
            "COPY event FROM STDIN;\nCREATE TEMP TABLE payload ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;\n\\.\nCREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT id FROM event;",
            1,
        ),
    ],
)
def test_copy_stdin_ctas_text_is_not_executable(sql: str, count: int) -> None:
    assert len(_check(f"import psycopg\nq = {sql!r}\n")) == count


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT FROM;",
        "CREATE VIEW report ON COMMIT DROP AS SELECT DISTINCT id FROM event;",
        "SELECT 'CREATE TEMP TABLE report ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows';",
        "COPY event FROM STDIN;\nCREATE TEMP TABLE payload ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;\n",
    ],
)
def test_ctas_fallback_does_not_promote_malformed_or_opaque_commands(sql: str) -> None:
    assert _check(f"import psycopg\nq = {sql!r}\n") == []


@pytest.mark.parametrize(
    "sql",
    [
        "COPY event FROM STDIN;\nraw'quote EXPLAIN\n\\.\nSELECT DISTINCT id FROM event;",
        'COPY event FROM STDIN;\nraw"quote EXPLAIN\n\\.\nSELECT DISTINCT id FROM event;',
        "COPY event FROM STDIN;\nraw'quote EXPLAIN\n\\.\nCREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT id FROM event;",
        'COPY event FROM STDIN;\nraw"quote EXPLAIN\n\\.\nEXPLAIN ANALYZE CREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT id FROM event;',
    ],
)
def test_copy_payload_quotes_cannot_hide_a_later_policy_query(sql: str) -> None:
    [finding] = _check(f"import psycopg\nq = {sql!r}\n")
    assert finding.code == "SARJ020"
    assert finding.severity is Severity.ERROR


def test_quoted_stdin_filename_cannot_hide_a_later_policy_query() -> None:
    sql = "COPY event FROM 'STDIN'; SELECT DISTINCT id FROM event;"
    assert len(_check(f"import psycopg\nq = {sql!r}\n")) == 1


@pytest.mark.parametrize(
    ("sql", "count"),
    [
        pytest.param(
            "CREATE LOCAL TEMP TABLE report ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT id FROM rows;",
            1,
            id="local-temp-distinct",
        ),
        pytest.param(
            "CREATE GLOBAL TEMP TABLE report ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT id FROM rows;",
            1,
            id="global-temp-distinct",
        ),
        pytest.param(
            "CREATE TEMP TABLE report ON COMMIT DROP TABLESPACE pg_default AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT id FROM rows;",
            1,
            id="drop-before-tablespace-distinct",
        ),
        pytest.param(
            'CREATE LOCAL TEMPORARY TABLE IF NOT EXISTS "ON COMMIT"."DROP" TABLESPACE "pg_default" AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT id FROM rows;',
            1,
            id="quoted-local-temporary-identifiers",
        ),
        pytest.param(
            'CREATE GLOBAL TEMPORARY TABLE "TABLESPACE" ON COMMIT PRESERVE ROWS TABLESPACE "ON COMMIT DROP" AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT id FROM rows;',
            1,
            id="quoted-global-temporary-identifiers",
        ),
        pytest.param(
            "CREATE LOCAL TEMP TABLE report ON COMMIT DROP AS WITH rows AS (SELECT id FROM event WHERE id = $1) SELECT id FROM rows;",
            0,
            id="local-temp-operational-lookup",
        ),
        pytest.param(
            "CREATE GLOBAL TEMP TABLE report ON COMMIT DROP AS WITH rows AS (SELECT EXISTS(SELECT 1 FROM event WHERE id = $1) AS present) SELECT present FROM rows;",
            0,
            id="global-temp-operational-existence",
        ),
        pytest.param(
            "CREATE TEMP TABLE report ON COMMIT DROP TABLESPACE pg_default AS WITH rows AS (SELECT id FROM event WHERE id = $1) SELECT id FROM rows;",
            0,
            id="tablespace-operational-lookup",
        ),
        pytest.param(
            "CREATE GLOBAL TEMP TABLE report ON COMMIT DROP TABLESPACE pg_default AS SELECT 'SELECT DISTINCT id FROM event; LOCAL GLOBAL ON COMMIT DROP' AS example;",
            0,
            id="quoted-policy-words-remain-data",
        ),
        pytest.param(
            "COPY event FROM STDIN;\nraw'quote EXPLAIN LOCAL GLOBAL TABLESPACE\n\\.\nEXPLAIN ANALYZE CREATE LOCAL TEMP TABLE report ON COMMIT DROP TABLESPACE pg_default AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT id FROM rows;",
            1,
            id="copy-data-and-repeated-explain-normalization",
        ),
        pytest.param(
            "CREATE TABLE report TABLESPACE pg_default AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;",
            1,
            id="regular-table-tablespace-distinct",
        ),
        pytest.param(
            "CREATE UNLOGGED TABLE report TABLESPACE pg_default AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;",
            1,
            id="unlogged-table-tablespace-distinct",
        ),
        pytest.param(
            "CREATE TEMP TABLE report WITHOUT OIDS ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;",
            1,
            id="temporary-table-without-oids-distinct",
        ),
        pytest.param(
            "CREATE TEMP TABLE report USING heap ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;",
            1,
            id="supported-using-heap-remains-checked",
        ),
        pytest.param(
            "CREATE TEMP TABLE report WITH (fillfactor=70) ON COMMIT DROP AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;",
            1,
            id="supported-storage-options-remain-checked",
        ),
        pytest.param(
            "CREATE TEMP TABLE report ON COMMIT DROP TABLESPACE 'pg_default' AS WITH rows AS (SELECT DISTINCT id FROM event) SELECT * FROM rows;",
            0,
            id="single-quoted-tablespace-is-invalid",
        ),
    ],
)
def test_qualified_temporary_ctas_preserves_policy_with_real_postgres_store(sql: str, count: int) -> None:
    source = (
        "from psycopg_pool import AsyncConnectionPool\n\n\n"
        "class PsqlProbeStore:\n"
        "    def __init__(self, pool: AsyncConnectionPool) -> None:\n"
        "        self.pool = pool\n\n"
        "    async def load(self) -> None:\n"
        "        async with self.pool.connection() as conn:\n"
        f"            await conn.execute({sql!r})\n"
    )
    findings = _check(source)
    assert len(findings) == count
    if findings:
        assert findings[0].code == "SARJ020"
        assert findings[0].severity is Severity.ERROR
        assert (findings[0].line, findings[0].col) == (10, 32)


@pytest.mark.parametrize("parameter", ["%s", "%(ids)s", "%b", "%t", "%(ids)b", "%(ids)t"])
@pytest.mark.parametrize(
    "query",
    [
        "SELECT DISTINCT ON (language) language, id::text FROM agent_profile WHERE language=ANY({parameter}::text[]) ORDER BY language, created_at",
        "SELECT COUNT(*) FROM event WHERE id=ANY({parameter}::uuid[])",
        "SELECT status FROM event WHERE id=ALL({parameter}::uuid[]) GROUP BY status",
        "CREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT id FROM event WHERE id=ANY({parameter}::uuid[])",
    ],
)
def test_postgres_parameter_casts_do_not_hide_analytics(parameter: str, query: str) -> None:
    sql = query.format(parameter=parameter)
    findings = _check(f"import psycopg\nQUERY = {sql!r}\n")
    assert len(findings) == 1
    assert findings[0].code == "SARJ020"
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize("parameter", ["%s", "%(ids)s", "%b", "%t", "%(ids)b", "%(ids)t"])
@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM event WHERE id=ANY({parameter}::uuid[])",
        "SELECT EXISTS(SELECT 1 FROM event WHERE id=ANY({parameter}::uuid[]))",
        "SELECT 'DISTINCT COUNT(*) %(quoted)t' AS example FROM event WHERE id=ANY({parameter}::uuid[]) /* GROUP BY %b */",
    ],
)
def test_postgres_parameter_casts_keep_operational_reads(parameter: str, query: str) -> None:
    sql = query.format(parameter=parameter)
    assert _check(f"import psycopg\nQUERY = {sql!r}\n") == []


@pytest.mark.parametrize(
    ("direction_source", "rebind", "expected"),
    [
        ('SQL("ASC")', "", 1),
        ('SQL("DESC") if descending else SQL("ASC")', "", 1),
        ('SQL("ASC") if descending else unknown', "", 1),
        ('"ASC"', "", 1),
        ('SQL("ASC")', "    direction = unknown\n", 1),
        ('SQL("ASC")', "    SQL = unknown\n", 0),
    ],
)
def test_ordered_json_aggregate_in_psycopg_page(direction_source: str, rebind: str, expected: int) -> None:
    query = (
        "        SELECT p.id, COALESCE((\n"
        "            SELECT jsonb_agg(value->'setting'->'language' ORDER BY position)\n"
        "            FROM jsonb_array_elements(p.data) WITH ORDINALITY AS e(value, position)\n"
        "        ), '[]'::jsonb) AS languages\n"
        "        FROM page p WHERE {conditions}\n"
        "        ORDER BY p.created_at {direction}, p.id {direction} LIMIT %s"
    )
    source = (
        "from psycopg.sql import SQL\n"
        "def list_page(cursor, descending, unknown):\n"
        f"    direction = {direction_source}\n"
        f"{rebind}"
        f"    cursor.execute(SQL({query!r}).format(conditions=unknown, direction=direction), (100,))\n"
    )
    findings = _check(source)
    assert len(findings) == expected
    assert all(
        finding.line == source[: source.index("cursor.execute")].count("\n") + 1
        and "JSONB_AGG aggregate" in finding.message
        for finding in findings
    )


_SQL_IMPORT = "from psycopg.sql import SQL"
_COMPOSED_CTES = '_CTES = "live AS (SELECT org_id, COUNT(*) AS n FROM call GROUP BY org_id)"'
_PICK = "def pick(conn):"
_COMPOSED_PICK = '    conn.execute(SQL("WITH {ctes} SELECT org_id FROM live").format(ctes=SQL(_CTES)))'


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ((_SQL_IMPORT, _COMPOSED_CTES, _PICK, _COMPOSED_PICK), [4]),
        (
            (
                "from psycopg import sql",
                _COMPOSED_CTES,
                "def pick(conn, extra):",
                '    conn.execute(sql.SQL("WITH {ctes} SELECT {fields} FROM live").format(',
                '        ctes=sql.SQL(_CTES), fields=sql.SQL(", ").join(extra)',
                "    ))",
            ),
            [4],
        ),
        ((_SQL_IMPORT, _COMPOSED_CTES, _PICK, _COMPOSED_PICK, "def peek(conn):", _COMPOSED_PICK), [4, 6]),
        (
            (
                _SQL_IMPORT,
                "_CTES = \"live AS (SELECT org_id, COUNT(*) AS n FROM call WHERE data #> '{a,b}' <> '{a}' GROUP BY 1)\"",
                _PICK,
                "    conn.execute(SQL(\"WITH {ctes} SELECT '{{x}}' FROM live\").format(ctes=SQL(_CTES)))",
            ),
            [4],
        ),
        (
            (
                _SQL_IMPORT,
                '_SUB = "SELECT org_id, COUNT(*) AS n FROM call GROUP BY org_id"',
                _PICK,
                '    conn.execute(SQL("SELECT org_id FROM ({sub}) s").format(sub=SQL(_SUB)))',
            ),
            [2],
        ),
        (("import psycopg", "from app.sql import SQL", _COMPOSED_CTES, _PICK, _COMPOSED_PICK), []),
        ((_SQL_IMPORT, _COMPOSED_CTES, "_CTES += ''", _PICK, _COMPOSED_PICK), []),
        ((_SQL_IMPORT, _COMPOSED_CTES, "def pick(conn, _CTES):", _COMPOSED_PICK), []),
        (
            (
                _SQL_IMPORT,
                '_T = "call"',
                '_CTES = f"live AS (SELECT org_id, COUNT(*) AS n FROM {_T} GROUP BY org_id)"',
                _PICK,
                _COMPOSED_PICK,
            ),
            [],
        ),
        (
            (
                _SQL_IMPORT,
                _COMPOSED_CTES,
                _PICK,
                '    conn.execute(SQL("WITH {ctes} SELECT org_id FROM live").format(**{"ctes": SQL(_CTES)}))',
            ),
            [],
        ),
        (
            (
                "from psycopg.sql import SQL, Identifier",
                _COMPOSED_CTES,
                _PICK,
                '    conn.execute(SQL("WITH {ctes} SELECT org_id FROM live").format(ctes=Identifier(_CTES)))',
            ),
            [],
        ),
        ((_SQL_IMPORT, '_CTES = "live AS (SELECT org_id FROM call)"', _PICK, _COMPOSED_PICK), []),
        ((_SQL_IMPORT, '_CTES = ""', _PICK, _COMPOSED_PICK), []),
        (
            (
                "import clickhouse_connect",
                _SQL_IMPORT,
                _COMPOSED_CTES,
                "def pick():",
                "    clickhouse_connect.get_client().query(",
                '        SQL("WITH {ctes} SELECT org_id FROM live").format(ctes=SQL(_CTES))',
                "    )",
            ),
            [],
        ),
    ],
    ids=[
        "bound-fragment",
        "unresolved-extra-field",
        "two-consumers",
        "fragment-braces-verbatim",
        "standalone-fragment-once",
        "foreign-sql",
        "mutated-fragment",
        "parameter-fragment",
        "interpolated-fragment",
        "keyword-unpacking",
        "identifier",
        "no-aggregate",
        "empty-fragment",
        "clickhouse-receiver",
    ],
)
def test_composed_psycopg_fragment(lines: tuple[str, ...], expected: list[int]) -> None:
    assert [finding.line for finding in _check("\n".join(lines))] == expected


def test_composed_pattern_fragment_reports_once_at_fragment() -> None:
    call = '    conn.execute(SQL("SELECT id FROM item WHERE {cond}").format(cond=SQL("name LIKE %s")), ("a%",))'
    findings = _check(f"{_SQL_IMPORT}\ndef find(conn):\n{call}\n")
    assert [(finding.line, finding.col) for finding in findings] == [(3, call.index('"name') + 1)]
    assert "LIKE pattern matching" in findings[0].message


_RETURNED = '_FIELDS = "id, (SELECT MAX(n) FROM t WHERE t.k = item.k) AS top"'
_RETURNING_UPDATE = (
    '    conn.execute(SQL("UPDATE item SET n = n + 1 WHERE id = %s RETURNING {fields}").format(fields=SQL(_FIELDS)))'
)


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ((_SQL_IMPORT, _RETURNED, _PICK, _RETURNING_UPDATE), [4]),
        (
            (
                _SQL_IMPORT,
                _RETURNED,
                _PICK,
                '    conn.execute(SQL("DELETE FROM item WHERE id = %s RETURNING {fields}").format(fields=SQL(_FIELDS)))',
            ),
            [4],
        ),
        (
            (
                _SQL_IMPORT,
                _RETURNED,
                _PICK,
                "    conn.execute(SQL(",
                '        "INSERT INTO item (id) VALUES (%s) ON CONFLICT (id) DO NOTHING RETURNING {fields}"',
                "    ).format(fields=SQL(_FIELDS)))",
            ),
            [5],
        ),
        (
            (
                _SQL_IMPORT,
                '_SUB = "SELECT MAX(n) FROM t"',
                _PICK,
                '    conn.execute(SQL("UPDATE item SET n = ({sub}) WHERE id = %s").format(sub=SQL(_SUB)))',
            ),
            [2],
        ),
        (
            (
                _SQL_IMPORT,
                '_FIELDS = "id, (SELECT n FROM t WHERE t.k = item.k LIMIT 1) AS top"',
                _PICK,
                _RETURNING_UPDATE,
            ),
            [],
        ),
        (
            (
                "from psycopg.sql import SQL, Identifier",
                _RETURNED,
                _PICK,
                '    conn.execute(SQL("UPDATE item SET n = 1 WHERE id = %s RETURNING {fields}").format(fields=Identifier(_FIELDS)))',
            ),
            [],
        ),
        ((_SQL_IMPORT, _RETURNED, "_FIELDS += ''", _PICK, _RETURNING_UPDATE), []),
        ((_SQL_IMPORT, _RETURNED, "def pick(conn, _FIELDS):", _RETURNING_UPDATE), []),
        (
            (
                _SQL_IMPORT,
                _RETURNED,
                "def pick(conn, mapping):",
                '    conn.execute(SQL("UPDATE item SET n = 1 WHERE id = %s RETURNING {fields}").format(**mapping))',
            ),
            [],
        ),
        (
            (
                "import clickhouse_connect",
                _SQL_IMPORT,
                _RETURNED,
                "def pick():",
                "    clickhouse_connect.get_client().query(",
                '        SQL("UPDATE item SET n = 1 WHERE id = 1 RETURNING {fields}").format(fields=SQL(_FIELDS))',
                "    )",
            ),
            [],
        ),
        (("import psycopg", "from app.sql import SQL", _RETURNED, _PICK, _RETURNING_UPDATE), []),
        (
            (
                _SQL_IMPORT,
                '_COND = "k IN (SELECT k FROM t WHERE t.n > 0)"',
                _PICK,
                '    conn.execute(SQL("UPDATE item SET n = 1 WHERE {cond}").format(cond=SQL(_COND)))',
            ),
            [],
        ),
        ((_SQL_IMPORT, _PICK, '    conn.execute(SQL("UPDATE item SET n = 1 WHERE id = %s"))'), []),
        (
            (
                _SQL_IMPORT,
                "def pick(conn, extra):",
                '    conn.execute(SQL("UPDATE item SET n = 1 RETURNING {fields}").format(fields=SQL(", ").join(extra)))',
            ),
            [],
        ),
    ],
    ids=[
        "update-returning",
        "delete-returning",
        "upsert-returning",
        "standalone-fragment-once",
        "no-aggregate",
        "identifier",
        "mutated-fragment",
        "parameter-fragment",
        "keyword-unpacking",
        "clickhouse-receiver",
        "foreign-sql",
        "aggregate-free-subselect",
        "no-braces",
        "unfilled-field",
    ],
)
def test_filled_psycopg_write_template(lines: tuple[str, ...], expected: list[int]) -> None:
    assert [finding.line for finding in _check("\n".join(lines))] == expected


@pytest.mark.parametrize(("assignment", "receiver"), [("T = {query!r}", "SQL(T)"), ("T = SQL({query!r})", "T")])
@pytest.mark.parametrize(
    "query",
    ["SELECT {fields} FROM item WHERE id = %s FOR UPDATE", "UPDATE item SET n = 1 WHERE id = %s RETURNING {fields}"],
)
def test_filled_bound_psycopg_template(assignment: str, receiver: str, query: str) -> None:
    lines = (
        _SQL_IMPORT,
        _RETURNED,
        assignment.format(query=query),
        _PICK,
        f"    conn.execute({receiver}.format(fields=SQL(_FIELDS)))",
    )
    [finding] = _check("\n".join(lines))
    assert (finding.line, finding.col) == (5, lines[4].index("T") + 1)


_NAMED_TEMPLATE = 'T = "SELECT {fields} FROM item WHERE id = %s"'
_NAMED_CALL = "    conn.execute(SQL(T).format(fields=SQL(_FIELDS)))"
_NAMED_SQL = 'T = SQL("SELECT {fields} FROM item WHERE id = %s")'
_NAMED_SQL_CALL = "    conn.execute(T.format(fields=SQL(_FIELDS)))"


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ((_NAMED_TEMPLATE, "T += ''", _PICK, _NAMED_CALL), []),
        ((_NAMED_TEMPLATE, _PICK, _NAMED_CALL, 'T = "SELECT id FROM item"'), []),
        ((_NAMED_SQL, 'T = SQL("SELECT id FROM item")', _PICK, _NAMED_SQL_CALL), []),
        ((_PICK, _NAMED_CALL, _NAMED_TEMPLATE), []),
        ((_PICK, _NAMED_SQL_CALL, _NAMED_SQL), []),
        ((_NAMED_TEMPLATE, "ALIAS = T", _PICK, _NAMED_CALL.replace("SQL(T)", "SQL(ALIAS)")), []),
        ((_NAMED_SQL, "ALIAS = T", _PICK, _NAMED_SQL_CALL.replace("T.format", "ALIAS.format")), []),
        (('T = "SELECT {fields}" + " FROM item"', _PICK, _NAMED_CALL), []),
        (('T = SQL(f"SELECT {{fields}} FROM item")', _PICK, _NAMED_SQL_CALL), []),
        (('T, unused = "SELECT {fields} FROM item", None', _PICK, _NAMED_CALL), []),
        ((_NAMED_TEMPLATE, _PICK, _NAMED_SQL_CALL), []),
        ((_NAMED_SQL, "def pick(conn, T):", _NAMED_SQL_CALL), []),
        ((_NAMED_TEMPLATE, "def pick(conn, T):", _NAMED_CALL), []),
        ((_NAMED_TEMPLATE, _PICK, _NAMED_CALL.replace("fields=SQL(_FIELDS)", '**{"fields": SQL(_FIELDS)}')), []),
        ((_NAMED_SQL, _PICK, _NAMED_SQL_CALL.replace("fields=SQL(_FIELDS)", '**{"fields": SQL(_FIELDS)}')), []),
        ((_NAMED_TEMPLATE, _PICK, _NAMED_CALL.replace("SQL(_FIELDS)", 'SQL("id")')), []),
        ((_NAMED_SQL, _PICK, _NAMED_SQL_CALL.replace("SQL(_FIELDS)", 'SQL("id")')), []),
        (
            (
                "from psycopg.sql import Identifier",
                _NAMED_TEMPLATE,
                _PICK,
                _NAMED_CALL.replace("SQL(_FIELDS)", "Identifier(_FIELDS)"),
            ),
            [],
        ),
        (("from unrelated import *", _NAMED_TEMPLATE, _PICK, _NAMED_CALL), []),
        ((_NAMED_SQL, 'globals()["T"] = SQL("SELECT id FROM item")', _PICK, _NAMED_SQL_CALL), []),
        (
            (
                "import clickhouse_connect",
                _NAMED_TEMPLATE,
                "def pick():",
                _NAMED_CALL.replace("conn.execute", "clickhouse_connect.get_client().query"),
            ),
            [],
        ),
        (
            (
                "import clickhouse_connect",
                _NAMED_SQL,
                "def pick():",
                _NAMED_SQL_CALL.replace("conn.execute", "clickhouse_connect.get_client().query"),
            ),
            [],
        ),
        ((_NAMED_TEMPLATE.replace("{fields}", "MAX(n), {fields}"), _PICK, _NAMED_CALL), [3]),
        ((_NAMED_SQL.replace("{fields}", "MAX(n), {fields}"), _PICK, _NAMED_SQL_CALL), [3]),
        ((_NAMED_TEMPLATE, _PICK, _NAMED_CALL.replace("SQL(_FIELDS)", 'SQL("id")'), _NAMED_CALL), [6]),
        ((_NAMED_SQL, _PICK, _NAMED_SQL_CALL.replace("SQL(_FIELDS)", 'SQL("id")'), _NAMED_SQL_CALL), [6]),
        (
            (
                _NAMED_TEMPLATE,
                _PICK,
                '    conn.execute(SQL("SELECT {sub}").format(sub=SQL(T).format(fields=SQL("id"))))',
            ),
            [],
        ),
        (
            (
                _NAMED_TEMPLATE,
                _PICK,
                '    conn.execute(SQL("SELECT {sub}").format(sub=SQL(T).format(fields=SQL(_FIELDS))))',
            ),
            [5],
        ),
    ],
    ids=[
        "mutated-string",
        "string-reassigned-after-use",
        "reassigned-sql",
        "late-string",
        "late-sql",
        "string-alias",
        "sql-alias",
        "concatenated-template",
        "interpolated-sql-template",
        "tuple-binding",
        "plain-string-format",
        "shadowing-parameter",
        "constructor-parameter",
        "string-keyword-unpacking",
        "sql-keyword-unpacking",
        "string-aggregate-free",
        "sql-aggregate-free",
        "identifier-fragment",
        "wildcard-import",
        "dynamic-namespace",
        "string-analytical-receiver",
        "sql-analytical-receiver",
        "string-definition-signals",
        "sql-definition-signals",
        "string-two-use-sites",
        "sql-two-use-sites",
        "nested-aggregate-free",
        "nested-aggregate",
    ],
)
def test_bound_psycopg_template_boundaries(lines: tuple[str, ...], expected: list[int]) -> None:
    source = "\n".join((_SQL_IMPORT, _RETURNED, *lines))
    assert [finding.line for finding in _check(source)] == expected
    assert _check(source, "tests/test_store.py") == []


@pytest.mark.parametrize(
    ("sql", "count"),
    [
        ("SELECT DISTINCT id FROM event WHERE (sequence %% 2)=%s", 1),
        ("SELECT COUNT(*) FROM event WHERE label='%%s' AND (sequence %% 2)=%(parity)b", 1),
        ("SELECT id FROM event WHERE (sequence %% 2)=%t", 0),
        ("SELECT 'DISTINCT COUNT(*) %%s' AS example FROM event WHERE (sequence %% 2)=%s /* GROUP BY %% */", 0),
        ("SELECT COUNT(*) FROM event WHERE id=ANY(%d::uuid[])", 0),
    ],
)
def test_postgres_parameter_formats_preserve_percent_data_and_reject_invalid_formats(sql: str, count: int) -> None:
    assert len(_check(f"import psycopg\nQUERY = {sql!r}\n")) == count


@pytest.mark.parametrize("parameter", ["%s", "%(ids)s", "%b", "%t", "%(ids)b", "%(ids)t"])
@pytest.mark.parametrize(
    "query",
    [
        "SELECT org_id, status, COUNT(*), AVG(amount) FROM item WHERE language=ANY({parameter}::text[]) GROUP BY org_id, status"
    ],
)
def test_legacy_reporting_overlap_keeps_parameter_array_casts(parameter: str, query: str) -> None:
    assert analytical_signal(query.format(parameter=parameter)) == "grouped reporting shape"


@pytest.mark.parametrize("driver", ["sqlite3", "pymysql"])
@pytest.mark.parametrize("parameter", ["%b", "%t"])
@pytest.mark.parametrize("query", ["SELECT COUNT(*) FROM event WHERE id={parameter}"])
def test_postgres_parameter_formats_do_not_broaden_other_dialects(driver: str, parameter: str, query: str) -> None:
    sql = query.format(parameter=parameter)
    assert _check(f"import {driver}\nQUERY = {sql!r}\n") == []


@pytest.mark.parametrize(
    ("opening", "closing"),
    [
        pytest.param("SELECT 'COPY", "';", id="quoted-scalar"),
        pytest.param('SELECT "COPY', '";', id="quoted-identifier"),
        pytest.param("SELECT $body$COPY", "$body$;", id="dollar-scalar"),
        pytest.param("/* COPY", " */", id="block-comment"),
    ],
)
def test_ctas_normalization_avoids_retokenizing_quoted_semicolons(
    monkeypatch: pytest.MonkeyPatch, opening: str, closing: str
) -> None:
    query = "CREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT id FROM event;"
    prefix = opening + ";" * 128 + closing + "\r\n"
    source = prefix + query
    tokenize = sqlglot.tokenize
    work: list[int] = []

    def observe(sql: str, *, read: str) -> list[Token]:
        work.append(len(sql))
        return tokenize(sql, read=read)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe real tokenizer work while forwarding every PostgreSQL input.
        sqlglot, "tokenize", observe
    )

    normalized = normalize_postgres_ctas(source)

    assert normalized == prefix + query.replace("ON COMMIT DROP", " " * len("ON COMMIT DROP"))
    assert sum(work) <= len(source) * 2


def test_ctas_copy_candidate_probes_stay_within_linear_work_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    query = "CREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT id FROM event;"
    prefix = "SELECT '" + " COPY" * 128 + "';\r\n"
    source = prefix + query
    tokenize = sqlglot.tokenize
    work: list[int] = []

    def observe(sql: str, *, read: str) -> list[Token]:
        work.append(len(sql))
        return tokenize(sql, read=read)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe real tokenizer work while forwarding every PostgreSQL input.
        sqlglot, "tokenize", observe
    )

    normalized = normalize_postgres_ctas(source)

    assert normalized == prefix + query.replace("ON COMMIT DROP", " " * len("ON COMMIT DROP"))
    assert sum(work) <= len(source) * 4


@pytest.mark.parametrize("ending", [pytest.param("\n", id="LF"), pytest.param("\r\n", id="CRLF")])
def test_ctas_raw_copy_payload_is_masked_before_tokenization(monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    query = "CREATE TEMP TABLE report ON COMMIT DROP AS SELECT DISTINCT id FROM event;"
    payload_marker = "RAW_COPY_PAYLOAD_MUST_NOT_REACH_LEXER"
    payload = ending.join([payload_marker + " 1 2 3"] * 128)
    prefix = "COPY event FROM STDIN;" + ending + payload + ending + "\\." + ending
    source = prefix + query
    tokenize = sqlglot.tokenize

    def observe(sql: str, *, read: str) -> list[Token]:
        assert payload_marker not in sql
        return tokenize(sql, read=read)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- reject raw payload inputs and forward every actual PostgreSQL tokenization.
        sqlglot, "tokenize", observe
    )

    normalized = normalize_postgres_ctas(source)

    masked_prefix = "".join(char if char in {"\r", "\n"} else " " for char in prefix)
    assert normalized == masked_prefix + query.replace("ON COMMIT DROP", " " * len("ON COMMIT DROP"))


@pytest.mark.parametrize(
    ("fragment", "operator"),
    [
        ("d.title ILIKE %s", "ILIKE"),
        ("name NOT ILIKE %s", "ILIKE"),
        ("phone_number LIKE ANY(%s::text[])", "LIKE"),
        ("s.name SIMILAR TO %s", "SIMILAR TO"),
        ("s.name ~ %s", "regex match (~)"),
        ("s.name !~* %s", "regex match (~*)"),
        ("name ~~* %s", "ILIKE"),
    ],
)
def test_reports_pattern_matching_fragments(fragment: str, operator: str) -> None:
    source = f'from psycopg import sql\n\ndef condition() -> sql.SQL:\n    return sql.SQL("{fragment}")\n'
    findings = _check(source)
    assert [(item.line, item.col, item.severity) for item in findings] == [(4, 20, Severity.ERROR)]
    assert findings[0].message.startswith(f"{operator} pattern matching is a search")


@pytest.mark.parametrize(
    "source",
    [
        'import psycopg\n\nQUERY = "SELECT id FROM agent WHERE name ILIKE %s LIMIT 20"\n',
        'from psycopg.sql import SQL as Q\n\nQUERY = Q("SELECT id FROM agent WHERE " + "name LIKE %s")\n',
        'from p\N{FULLWIDTH LATIN SMALL LETTER S}ycopg.sql import SQL\nQUERY = SQL("name ILIKE %s")\n',
    ],
)
def test_reports_pattern_matching_queries(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        'from psycopg import sql\n\nCONDITION = sql.SQL("d.title = %s")\n',
        'from psycopg import sql\n\nCONDITION = sql.SQL("flags & ~%s = 0")\n',
        'from psycopg import sql\n\nCONDITION = sql.SQL("(~flags) = 0")\n',
        'import psycopg\n\nMESSAGE = "a title like this one"\n',
        'from other import SQL\n\nCONDITION = SQL("d.title ILIKE %s")\n',
        'import clickhouse_connect\n\nQUERY = "SELECT id FROM agent WHERE name ILIKE %s"\n',
    ],
)
def test_accepts_non_pattern_sql(source: str) -> None:
    assert _check(source) == []


def test_reports_one_finding_when_aggregate_and_pattern_share_a_query() -> None:
    source = 'import psycopg\n\nQUERY = "SELECT COUNT(*) FROM agent WHERE name ILIKE %s"\n'
    assert [item.message.split(" ", 1)[0] for item in _check(source)] == ["COUNT"]


_FORWARDED_AGGREGATE = (
    "s.id, jsonb_build_object('tags', (SELECT jsonb_agg(jsonb_build_object('tag', e->'tag') "
    "ORDER BY position) FROM jsonb_array_elements(s.payload->'entries') WITH ORDINALITY AS t(e, position))) AS summary"
)
_FORWARDED_TEMPLATE = "SELECT {fields} FROM item s WHERE {where} ORDER BY {order} LIMIT %s"


def _forwarded_store(
    *,
    fields: str = _FORWARDED_AGGREGATE,
    template: str = _FORWARDED_TEMPLATE,
    call: str = "self._select_page(where, self.FIELDS)",
    helper: str = "def _select_page(self, where, fields):",
    extra: str = "",
) -> str:
    return (
        "from psycopg.sql import SQL\n"
        "class Store(Base):\n"
        f"    FIELDS = {fields!r}\n"
        "    def list_summaries(self, where):\n"
        f"        return {call}\n"
        f"    {helper}\n"
        f"{extra}"
        f"        self.cursor.execute(SQL({template!r}).format(fields=SQL(fields), where=where, order=SQL('s.id')), [1])\n"
    )


@pytest.mark.parametrize(
    ("call", "helper"),
    [
        ("self._select_page(where, self.FIELDS)", "def _select_page(self, where, fields):"),
        ("self._select_page(where, fields=self.FIELDS)", "def _select_page(self, where, fields):"),
        ("self._select_page(where, fields=self.FIELDS)", "def _select_page(self, where, *, fields):"),
        ("self._select_page(where, self.FIELDS)", "def _select_page(self, where, fields, /):"),
    ],
)
def test_reports_aggregate_projection_forwarded_into_psycopg_template(call: str, helper: str) -> None:
    findings = _check(_forwarded_store(call=call, helper=helper))
    assert [(finding.line, finding.col) for finding in findings] == [(3, 14)]
    assert findings[0].message.startswith("JSONB_AGG aggregate")


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param({"fields": "s.id, s.payload->'entries' AS summary"}, id="scalar-projection"),
        pytest.param({"fields": "s.id, 'jsonb_agg(x)' AS label /* COUNT(*) */"}, id="quoted-and-commented-aggregate"),
        pytest.param({"call": "other._select_page(where, self.FIELDS)"}, id="foreign-receiver"),
        pytest.param({"call": "self._select_page(*where, self.FIELDS)"}, id="starred-arguments"),
        pytest.param({"call": "self._select_page(where, **self.FIELDS)"}, id="unpacked-keywords"),
        pytest.param({"call": "self._select_page(where, FIELDS)"}, id="bare-name"),
        pytest.param({"call": "self._select_page(where, self.OTHER)"}, id="unbound-attribute"),
        pytest.param(
            {"helper": "@rewrites_arguments\n    def _select_page(self, where, fields):"}, id="decorated-helper"
        ),
        pytest.param({"helper": "def _select_page(self, where, fields, *rest):"}, id="variadic-helper"),
        pytest.param(
            {
                "helper": "def _select_page(self, where, fields, /):",
                "call": "self._select_page(where, fields=self.FIELDS)",
            },
            id="positional-only-keyword",
        ),
        pytest.param({"extra": "        self._select_page = where\n"}, id="rebound-helper"),
        pytest.param(
            {"template": "SELECT {fields} FROM item s WHERE {where} ORDER BY {order} LIMIT '}}'"},
            id="escaped-closing-brace",
        ),
        pytest.param({"extra": "        fields = where\n"}, id="rebound-parameter"),
        pytest.param({"extra": "        self.FIELDS = where\n"}, id="written-attribute"),
        pytest.param({"extra": "        setattr(self, 'name', where)\n"}, id="dynamic-attribute"),
        pytest.param(
            {"template": "SELECT {fields}, '{{literal}}' FROM item s WHERE {where} ORDER BY {order} LIMIT %s"},
            id="escaped-braces",
        ),
        pytest.param(
            {"call": "self._select_page(where, self.FIELDS)\n    FIELDS = 's.id'"}, id="reassigned-class-attribute"
        ),
        pytest.param(
            {"call": "self._select_page(where, self.FIELDS)\n    def _select_page(self, where, fields): ..."},
            id="redefined-helper",
        ),
    ],
)
def test_forwarded_projection_abstains_without_proven_binding(variant: dict[str, str]) -> None:
    assert _check(_forwarded_store(**variant)) == []


@pytest.mark.parametrize(("decorator", "expected"), [("override", 1), ("staticmethod", 0)])
def test_forwarded_projection_accepts_only_override_decorated_callers(decorator: str, expected: int) -> None:
    caller = "    def list_summaries(self, where):"
    receiver = "self" if decorator == "override" else "other"
    source = "from typing import override\n" + _forwarded_store(
        call=f"{receiver}._select_page(where, {receiver}.FIELDS)"
    ).replace(caller, f"    @{decorator}\n    def list_summaries({receiver}, where):")
    assert len(_check(source)) == expected


def test_forwarded_projection_resolves_module_aliased_psycopg_sql() -> None:
    source = _forwarded_store().replace("from psycopg.sql import SQL", "from psycopg import sql as composition")
    findings = _check(source.replace("SQL(", "composition.SQL("))
    assert [(finding.line, finding.col) for finding in findings] == [(3, 14)]


def test_forwarded_projection_reports_each_literal_once_and_defers_to_template_findings() -> None:
    repeated = (
        "SELECT {fields} FROM item s WHERE {where} UNION ALL SELECT {fields} FROM item_archive s ORDER BY {order}"
    )
    extra = "    def list_again(self, where):\n        return self._select_page(where, self.FIELDS)\n"
    source = _forwarded_store(template=repeated).replace("    def _select_page", extra + "    def _select_page")
    assert [(finding.line, finding.col) for finding in _check(source)] == [(3, 14)]
    distinct = "SELECT DISTINCT {fields} FROM item s WHERE {where} ORDER BY {order} LIMIT %s"
    assert [finding.line for finding in _check(_forwarded_store(template=distinct))] == [7]


@pytest.mark.parametrize(("tail", "exit_code"), [("", 1), ("  # sarj-noqa: SARJ020 -- reviewed invariant", 0)])
def test_native_cli_applies_exact_exceptions_to_forwarded_projections(
    tmp_path: Path, tail: str, exit_code: int
) -> None:
    path = tmp_path / "store.py"
    fields = f"FIELDS = {_FORWARDED_AGGREGATE!r}"
    path.write_text(_forwarded_store().replace(fields, fields + tail))
    assert main(["check", "--rule", NoAnalyticalAggregationInPostgresStore.id, str(path)]) == exit_code


def test_forwarded_projection_respects_test_paths_and_ambiguous_backends() -> None:
    assert _check(_forwarded_store(), filename="tests/test_store.py") == []
    assert _check("import duckdb\n" + _forwarded_store()) == []


def _template_reader(
    *,
    call: str = "self._read(SQL(TEMPLATE), (key,))",
    fields: str = "id, (SELECT MAX(n) FROM versions) AS version",
    template: str = "SELECT {fields} FROM suite WHERE id = %s",
    helper: str = "async def _read(self, query, params):",
    extra: str = "",
    composition: str = "SQL(FIELDS)",
) -> str:
    return (
        "from psycopg.sql import SQL\n"
        f"FIELDS = {fields!r}\n"
        f"TEMPLATE = {template!r}\n"
        "class Reader:\n"
        "    async def find(self, key):\n"
        f"        return await {call}\n"
        f"    {helper}\n"
        f"{extra}"
        f"        return await self.cursor.execute(query.format(fields={composition}), params)\n"
    )


@pytest.mark.parametrize(
    "call",
    [
        "self._read(SQL(TEMPLATE), (key,))",
        "self._read(SQL('SELECT {fields} FROM suite WHERE id = %s'), (key,))",
        "self._read(params=(key,), query=SQL(TEMPLATE))",
    ],
)
def test_reports_aggregate_in_forwarded_psycopg_template(call: str) -> None:
    findings = _check(_template_reader(call=call))
    assert [finding.line for finding in findings] == [6]
    assert findings[0].message.startswith("MAX aggregate")


def test_forwarded_templates_report_each_caller_and_resolve_import_alias() -> None:
    source = _template_reader().replace(
        "    async def _read",
        "    async def again(self, key):\n        return await self._read(SQL(TEMPLATE), (key,))\n    async def _read",
    )
    source = source.replace("from psycopg.sql import SQL", "from psycopg import sql as composition")
    assert [finding.line for finding in _check(source.replace("SQL(", "composition.SQL("))] == [6, 8]


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param({"fields": "id, version"}, id="scalar"),
        pytest.param({"fields": "id, 'MAX(n)' AS label /* COUNT(*) */"}, id="quoted-and-commented"),
        pytest.param({"call": "other._read(SQL(TEMPLATE), (key,))"}, id="foreign-receiver"),
        pytest.param({"call": "self._read(*args, SQL(TEMPLATE))"}, id="starred-arguments"),
        pytest.param({"call": "self._read(SQL(TEMPLATE), **kwargs)"}, id="unpacked-keywords"),
        pytest.param({"call": "self._read(SQL(TEMPLATE))"}, id="missing-required-argument"),
        pytest.param({"call": "self._read(SQL(TEMPLATE), (key,), query=SQL(TEMPLATE))"}, id="duplicate-argument"),
        pytest.param(
            {
                "helper": "async def _read(self, query, params, /):",
                "call": "self._read(query=SQL(TEMPLATE), params=(key,))",
            },
            id="positional-only-keyword",
        ),
        pytest.param({"extra": "        query = params\n"}, id="rebound-parameter"),
        pytest.param({"extra": "        self._read = params\n"}, id="rebound-helper"),
        pytest.param({"extra": "        setattr(self, 'name', params)\n"}, id="dynamic-attribute"),
        pytest.param({"extra": "        locals()\n"}, id="dynamic-namespace"),
        pytest.param({"helper": "@decorate\n    async def _read(self, query, params):"}, id="decorated-helper"),
        pytest.param({"template": "SELECT {fields!r} FROM suite"}, id="conversion"),
        pytest.param({"template": "SELECT {fields} FROM suite WHERE id = {missing}"}, id="missing-field"),
        pytest.param({"template": "SELECT {fields} FROM suite WHERE id = {"}, id="malformed-template"),
        pytest.param({"template": "SELECT {fields}, '{{literal}}' FROM suite"}, id="escaped-braces"),
    ],
)
def test_forwarded_templates_abstain_without_proven_composition(variant: dict[str, str]) -> None:
    assert _check(_template_reader(**variant)) == []


@pytest.mark.parametrize("constructor", ["Identifier", "Literal"])
def test_forwarded_templates_ignore_quoted_sql_fragments(constructor: str) -> None:
    source = _template_reader(composition=f"{constructor}(FIELDS)")
    assert _check(source.replace("import SQL", f"import SQL, {constructor}")) == []


def test_forwarded_templates_preserve_standalone_and_backend_findings() -> None:
    assert [finding.line for finding in _check(_template_reader(template="SELECT DISTINCT {fields} FROM suite"))] == [3]
    assert _check("import duckdb\n" + _template_reader()) == []
    shadowed = _template_reader().replace("    async def find(self, key):", "    async def find(self, key, SQL):")
    assert _check(shadowed) == []
    assert [finding.line for finding in _check(_template_reader(fields="SELECT MAX(n) FROM versions"))] == [2]


def test_forwarded_templates_require_native_postgres_sink_in_mixed_backends() -> None:
    source = "import psycopg\nimport duckdb\n" + _template_reader(
        call="self._read(SQL(TEMPLATE), (key,), cursor)",
        helper="async def _read(self, query, params, cursor: psycopg.Cursor):",
    )
    source = source.replace("self, key):", "self, key, cursor):")
    source = source.replace("self.cursor.execute", "cursor.execute")
    assert [finding.line for finding in _check(source)] == [8]
    assert _check(source.replace("psycopg.Cursor", "duckdb.DuckDBPyConnection")) == []


def test_forwarded_template_findings_preserve_architecture_precedence() -> None:
    source = _template_reader(fields="id, (SELECT MAX(n) FROM versions v JOIN item i ON i.id = v.id) AS version")
    findings = check_source(
        [NoAnalyticalAggregationInPostgresStore(), ComplexPostgresQueryRequiresArchitectureReview()],
        Path("service.py"),
        source,
    )
    assert [(finding.code, finding.severity) for finding in findings] == [("SARJ020", Severity.ERROR)]


@pytest.mark.parametrize(("tail", "exit_code"), [("", 1), ("  # sarj-noqa: SARJ020 -- reviewed invariant", 0)])
def test_native_cli_applies_exact_exceptions_to_forwarded_templates(tmp_path: Path, tail: str, exit_code: int) -> None:
    path = tmp_path / "store.py"
    path.write_text(_template_reader().replace("(key,))\n", f"(key,)){tail}\n"))
    assert main(["check", "--rule", NoAnalyticalAggregationInPostgresStore.id, str(path)]) == exit_code


@pytest.mark.parametrize(
    ("expression", "signal"),
    [
        ('SQL("WITH {ctes}, n AS (SELECT count(*) FROM call) SELECT n FROM n")', "COUNT aggregate"),
        ('SQL("hits AS (SELECT DISTINCT id FROM call), {tail}")', "DISTINCT"),
        ('SQL(", totals AS (SELECT org_id FROM call GROUP BY org_id)")', "GROUP BY"),
        ('SQL("(SELECT id FROM a UNION SELECT id FROM b) AS ids, {tail}")', "deduplicating set operation"),
        ('t"SELECT COUNT(*) FROM call {where:q}"', "COUNT aggregate"),
    ],
)
def test_composed_sql_that_does_not_parse_is_checked_by_token(expression: str, signal: str) -> None:
    source = f"{_SQL_IMPORT}\ndef pick(conn, where):\n    conn.execute({expression})\n"
    [finding] = _check(source)
    assert finding.line == 3
    assert finding.message.startswith(f"{signal} belongs in ClickHouse")
    assert _check(f"import clickhouse_connect\n{source}") == []


@pytest.mark.parametrize(
    "expression",
    [
        'SQL("WITH {ctes}, n AS (SELECT id FROM call) SELECT id FROM n")',
        'SQL("hits AS (SELECT id FROM a UNION ALL SELECT id FROM b), {tail}")',
        'SQL("hits AS (SELECT id FROM call WHERE a IS DISTINCT FROM b), {tail}")',
        """SQL("hits AS (SELECT 'COUNT(*)' AS label /* GROUP BY id */ FROM call), {tail}")""",
        """SQL('hits AS (SELECT stats.count(id), "COUNT"(id), rank() OVER () FROM call), {tail}')""",
        '"Select a call, then compare count(*) with the export"',
    ],
)
def test_composed_sql_that_does_not_parse_keeps_operational_reads(expression: str) -> None:
    assert _check(f"{_SQL_IMPORT}\ndef pick(conn):\n    conn.execute({expression})\n") == []


def test_unparsed_template_and_fragment_are_reported_once_where_filled() -> None:
    source = f"""{_SQL_IMPORT}
T = SQL("SELECT {{fields}} FROM call c {{where}} GROUP BY id")
def pick(conn):
    conn.execute(T.format(where=SQL("WHERE id = %s"), fields=SQL("id, (SELECT count(*) FROM event)")))
"""  # ruff:ignore[suspicious-sql-string-construction] -- synthetic lint-rule fixture
    assert [finding.line for finding in _check(source)] == [4]


def test_unparsed_template_with_many_fields_is_compared_in_linear_time() -> None:
    fields = ", ".join(f"{{c{index}}}" for index in range(30))
    columns = ", ".join(f"column_{index}" for index in range(60))
    reported = "INSERT INTO report (#) SELECT #, COUNT(*) FROM r GROUP BY 1".replace("#", columns)
    unparsed = "INSERT INTO report (#) SELECT # FROM r u {where} GROUP BY {key}".replace("#", fields)
    source = f"{_SQL_IMPORT}\nREPORTED = SQL({reported!r})\nUNPARSED = SQL({unparsed!r})\n"
    assert [finding.line for finding in _check(source)] == [2, 3]
