from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rules.clickhouse_migration_one_statement_per_direction import (
    ClickhouseMigrationOneStatementPerDirection,
)


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic


_PATH = "datastores/clickhouse/migrations/20260101000000_daily.sql"


def _check(source: str, path: str = _PATH) -> list[Diagnostic]:
    return ClickhouseMigrationOneStatementPerDirection().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(ClickhouseMigrationOneStatementPerDirection, analyze)


@pytest.mark.parametrize(
    ("source", "line"),
    [
        pytest.param(
            "-- migrate:up transaction:false\n"
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
            "INSERT INTO default.t SELECT x FROM default.src;\n"
            "-- migrate:down transaction:false\nDROP TABLE IF EXISTS default.t;\n",
            3,
            id="create-then-insert-select",
        ),
        pytest.param(
            "-- migrate:up\n"
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
            "CREATE MATERIALIZED VIEW IF NOT EXISTS default.t_mv TO default.t AS "
            "SELECT x FROM default.src;\n-- migrate:down\nDROP VIEW IF EXISTS default.t_mv;\n",
            3,
            id="table-and-materialized-view",
        ),
        pytest.param(
            "-- migrate:up\n"
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
            "-- migrate:down\nDROP VIEW IF EXISTS default.t_mv;\nDROP TABLE default.t;\n",
            5,
            id="two-drops-in-down",
        ),
    ],
)
def test_reports_second_statement(source: str, line: int) -> None:
    diags = _check(source)
    assert [(diag.line, diag.col) for diag in diags] == [(line, 1)]


def test_reports_each_offending_section_once() -> None:
    source = (
        "-- migrate:up\n"
        "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
        "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
        "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
        "-- migrate:down\nDROP TABLE a;\nDROP TABLE b;\n"
    )
    assert [diag.line for diag in _check(source)] == [3, 7]


def test_dialect_directive_outside_clickhouse_directory() -> None:
    source = (
        "-- dialect: clickhouse\n-- migrate:up\n"
        "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
        "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
        "-- migrate:down\nDROP TABLE t;\n"
    )
    assert len(_check(source, "db/migrations/20260101000000_daily.sql")) == 1


def test_directory_part_is_case_folded() -> None:
    source = (
        "-- migrate:up\n"
        "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
        "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
        "-- migrate:down\nDROP TABLE t;\n"
    )
    assert len(_check(source, "ClickHouse/migrations/20260101000000_daily.sql")) == 1


@pytest.mark.parametrize(
    ("source", "path"),
    [
        pytest.param(
            "-- migrate:up\n"
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
            "-- trailing note;\n\n-- migrate:down\nDROP TABLE t; -- done\n",
            _PATH,
            id="trailing-comment-and-whitespace",
        ),
        pytest.param(
            "-- migrate:up\nCREATE TABLE t (s String DEFAULT 'a;b') ENGINE = MergeTree ORDER BY s /* x; y */\n"
            "-- migrate:down\nDROP TABLE t\n",
            _PATH,
            id="semicolons-in-string-and-comment",
        ),
        pytest.param(
            "-- migrate:up\n"
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
            "-- migrate:down\nDROP TABLE t;\n",
            "db/migrations/20260101000000_clickhouse_daily.sql",
            id="clickhouse-in-file-name-only",
        ),
        pytest.param(
            "-- migrate:up\nCREATE TABLE t (id bigint);\nCREATE INDEX t_id ON t (id);\n-- migrate:down\nDROP TABLE t;\n",
            "kamailio/migrations/20260101000000_t.sql",
            id="postgres-dbmate-migration",
        ),
        pytest.param(
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n"
            "CREATE TABLE IF NOT EXISTS default.t (x UInt64) ENGINE = MergeTree ORDER BY x;\n",
            "datastores/clickhouse/init/001_tables.sql",
            id="init-without-sections",
        ),
    ],
)
def test_accepts(source: str, path: str) -> None:
    assert _check(source, path) == []
