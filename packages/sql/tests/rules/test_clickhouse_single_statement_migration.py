from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.clickhouse_options import MANIFEST_NAME, parse_clickhouse_migration_options
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.clickhouse_single_statement_migration import ClickhouseSingleStatementMigration


if TYPE_CHECKING:
    from pathlib import Path


_MANIFEST = '[sql.clickhouse-single-statement-migration]\nmigration_roots = ["datastores/clickhouse/migrations"]\n'


def _setup_root(tmp_path: Path) -> Path:
    (tmp_path / MANIFEST_NAME).write_text(_MANIFEST, encoding="utf-8")
    migrations = tmp_path / "datastores" / "clickhouse" / "migrations"
    migrations.mkdir(parents=True)
    return migrations


def test_documented_examples() -> None:
    verify_native_rule(ClickhouseSingleStatementMigration, analyze)


def test_replay_multi_statement_up_and_down_sections_report_errors(tmp_path: Path) -> None:
    migrations = _setup_root(tmp_path)
    first = migrations / "001_audit_log.sql"
    first.write_text(
        "-- migrate:up transaction:false\n"
        "CREATE TABLE IF NOT EXISTS audit_a (id UUID) ENGINE = MergeTree ORDER BY id;\n"
        "CREATE TABLE IF NOT EXISTS audit_b (id UUID) ENGINE = MergeTree ORDER BY id;\n"
        "-- migrate:down transaction:false\n"
        "DROP TABLE IF EXISTS audit_b;\n"
        "DROP TABLE IF EXISTS audit_a;\n",
        encoding="utf-8",
    )
    second = migrations / "002_rollup.sql"
    second.write_text(
        "-- migrate:up transaction:false\n"
        "CREATE TABLE IF NOT EXISTS rollup_a (id UUID) ENGINE = MergeTree ORDER BY id;\n"
        "CREATE MATERIALIZED VIEW IF NOT EXISTS rollup_mv TO rollup_a AS SELECT id FROM audit_a;\n"
        "-- migrate:down transaction:false\n"
        "DROP VIEW IF EXISTS rollup_mv;\n"
        "DROP TABLE IF EXISTS rollup_a;\n",
        encoding="utf-8",
    )

    findings = analyze([ClickhouseSingleStatementMigration.id], [first, second])

    assert [(item.path.name, item.line, item.code, item.severity) for item in findings] == [
        ("001_audit_log.sql", 3, "SARJ142", DefaultLevel.ERROR),
        ("001_audit_log.sql", 6, "SARJ142", DefaultLevel.ERROR),
        ("002_rollup.sql", 3, "SARJ142", DefaultLevel.ERROR),
        ("002_rollup.sql", 6, "SARJ142", DefaultLevel.ERROR),
    ]


def test_semicolons_inside_literals_and_comments_do_not_split_statement(tmp_path: Path) -> None:
    migrations = _setup_root(tmp_path)
    migration = migrations / "003_quotes.sql"
    migration.write_text(
        "-- migrate:up transaction:false\n"
        "-- comment with ; semicolon\n"
        "/* block comment ; with ; semicolons */\n"
        "CREATE TABLE IF NOT EXISTS `tbl;name` (\n"
        "    id String DEFAULT 'a;b''c;d',\n"
        "    note String DEFAULT 'x\\';y',\n"
        '    tag String DEFAULT "p;q"\n'
        ") ENGINE = MergeTree ORDER BY id;\n"
        "-- migrate:down transaction:false\n"
        "DROP TABLE IF EXISTS `tbl;name`;\n",
        encoding="utf-8",
    )

    assert analyze([ClickhouseSingleStatementMigration.id], [migration]) == []


@pytest.mark.parametrize(
    ("section", "expected_lines"),
    [
        ("ALTER TABLE t MODIFY COMMENT $note$first; second$note$;\n", []),
        ("ALTER TABLE t MODIFY COMMENT $$first; second$$;\nSELECT 1;\n", [3]),
        ("# first; second\n#! third; fourth\nSELECT 1;\n", []),
        ("SELECT 1; # done\nSELECT 2;\n", [3]),
        ("/* outer; /* inner; */ still; */\nSELECT 1;\n", []),
        ("/* outer; /* inner; */ still; */\nSELECT 1;\nSELECT 2;\n", [4]),
        ("/* reads products/*.sql */\nSELECT 1;\nSELECT 2;\n", [4]),
        ("// first; second\nSELECT 1; // done\n", []),
        ("SELECT 1; // done\nSELECT 2;\n", [3]),
        ("SELECT \N{LEFT SINGLE QUOTATION MARK}a;b\N{RIGHT SINGLE QUOTATION MARK};\n", []),
        ("SELECT \N{LEFT DOUBLE QUOTATION MARK}a;b\N{RIGHT DOUBLE QUOTATION MARK};\nSELECT 1;\n", [3]),
        (
            "SELECT \N{LEFT SINGLE QUOTATION MARK}a; b\\\N{RIGHT SINGLE QUOTATION MARK};\nSELECT 1;\n",
            [3],
        ),
        ("SELECT \N{LEFT SINGLE QUOTATION MARK}a;\nSELECT 2;\n", [3]),
        ("SELECT a$x$b;\nSELECT a$x$c;\n", [3]),
    ],
)
def test_only_separators_outside_comments_and_literals_end_a_statement(
    tmp_path: Path, section: str, expected_lines: list[int]
) -> None:
    migration = _setup_root(tmp_path) / "001.sql"
    migration.write_text(f"-- migrate:up transaction:false\n{section}", encoding="utf-8")

    findings = analyze([ClickhouseSingleStatementMigration.id], [migration])

    assert [item.line for item in findings] == expected_lines


def test_abstains_without_dbmate_markers(tmp_path: Path) -> None:
    migrations = _setup_root(tmp_path)
    init_script = migrations / "init_script.sql"
    init_script.write_text(
        "CREATE DATABASE IF NOT EXISTS analytics;\nCREATE TABLE t (id UInt64) ENGINE = Memory;\n", encoding="utf-8"
    )

    assert analyze([ClickhouseSingleStatementMigration.id], [init_script]) == []


def test_detects_clickhouse_migrations_without_manifest(tmp_path: Path) -> None:
    root = tmp_path / "other"
    (root / ".git").mkdir(parents=True)
    two_statements = (
        "-- migrate:up transaction:false\nCREATE TABLE a (id UInt64) ENGINE = Memory;\n"
        "CREATE TABLE b (id UInt64) ENGINE = Memory;\n"
    )
    by_directory = root / "datastores" / "ClickHouse" / "migrations" / "001.sql"
    by_directory.parent.mkdir(parents=True)
    by_directory.write_text(two_statements, encoding="utf-8")
    by_dialect = root / "db" / "migrations" / "002.sql"
    by_dialect.parent.mkdir(parents=True)
    by_dialect.write_text(f"-- dialect: clickhouse\n{two_statements}", encoding="utf-8")
    postgres = root / "db" / "migrations" / "003_clickhouse_reads.sql"
    postgres.write_text(two_statements, encoding="utf-8")

    findings = analyze([ClickhouseSingleStatementMigration.id], [by_directory, by_dialect, postgres])

    assert [item.path.name for item in findings] == ["001.sql", "002.sql"]


@pytest.mark.parametrize(
    ("table", "pattern"),
    [
        ({"migration_roots": []}, "requires nonempty"),
        ({"migration_roots": ["../escape"]}, "relative POSIX directory path"),
        ({"migration_roots": ["/absolute/path"]}, "relative POSIX directory path"),
        ({"migration_roots": ["db/ch", "db/ch/"]}, "unique paths"),
        ({"unknown": ["db/ch"]}, "does not support"),
    ],
)
def test_invalid_clickhouse_migration_options_raise(table: dict[str, object], pattern: str) -> None:
    with pytest.raises(ValueError, match=pattern):
        parse_clickhouse_migration_options(table)
