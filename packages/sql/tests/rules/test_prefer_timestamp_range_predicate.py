from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.autofix import fix_source
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.prefer_timestamp_range_predicate import PreferTimestampRangePredicate


_PATH = Path("queries/readings.sql")
_RULE = PreferTimestampRangePredicate()
_SCHEMA = (
    "CREATE TEMP TABLE readings (id bigint PRIMARY KEY, recorded_at timestamp without time zone);\n"
    "CREATE INDEX readings_recorded_at_idx ON pg_temp.readings USING btree (recorded_at);\n"
)
_CAST_QUERY = "SELECT id FROM pg_temp.readings\nWHERE CAST(recorded_at AS date) = DATE '2030-01-08';\n"


def test_documented_examples() -> None:
    verify_native_rule(PreferTimestampRangePredicate, analyze)


def test_reports_column_in_a_qualified_query() -> None:
    query = "SELECT r.id FROM pg_temp.readings AS r\nWHERE (DATE '2030-01-08' = (r.recorded_at)::date) AND r.id > 0;\n"
    assert [(hit.code, hit.severity, hit.line, hit.col) for hit in _RULE.check(_PATH, _SCHEMA + query)] == [
        ("SARJ134", DefaultLevel.WARNING, 4, 31)
    ]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _SCHEMA + "CREATE INDEX readings_day_idx ON pg_temp.readings ((recorded_at::date));\n" + _CAST_QUERY,
            id="expression-index",
        ),
        pytest.param(_SCHEMA.replace("without time zone", "with time zone") + _CAST_QUERY, id="time-zone"),
        pytest.param("-- PostgreSQL database dump\n" + _SCHEMA + _CAST_QUERY, id="dump"),
        pytest.param(
            _SCHEMA + _CAST_QUERY.replace("FROM pg_temp.readings", "FROM pg_temp.readings AS r (recorded_at, id)"),
            id="renamed-columns",
        ),
        pytest.param("-- dialect: duckdb\n" + _SCHEMA + _CAST_QUERY, id="other-dialect"),
        pytest.param(_CAST_QUERY, id="unknown-index"),
        pytest.param(
            _SCHEMA.replace("CREATE TEMP TABLE", "CREATE TEMP TABLE IF NOT EXISTS") + _CAST_QUERY, id="old-table"
        ),
        pytest.param(_SCHEMA + "DROP INDEX pg_temp.readings_recorded_at_idx;\n" + _CAST_QUERY, id="dropped-index"),
        pytest.param(_SCHEMA + _CAST_QUERY.replace(" = DATE '2030-01-08'", " IS NULL"), id="null-test"),
        pytest.param(_SCHEMA + _CAST_QUERY.replace("AS date)", "AS date"), id="malformed"),
    ],
)
def test_requires_the_declared_timestamp_and_index_contract(source: str) -> None:
    assert _RULE.check(_PATH, source) == []


def test_warning_uses_native_suppression_and_has_no_fix(tmp_path: Path) -> None:
    path = tmp_path / _PATH.name
    source = _SCHEMA + _CAST_QUERY
    assert fix_source(path, source, rule_ids=[_RULE.id]) == source
    path.write_text(f"{source.rstrip()} -- sarj-noqa: SARJ134 -- Existing query contract requires the cast.\n")
    assert analyze([_RULE.id], [path]) == []
