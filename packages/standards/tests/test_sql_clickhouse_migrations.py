from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_sql_lint.clickhouse_options import ClickHouseMigrationOptions

from sarj_standards import api
from sarj_standards.libs.adoption.manifest import Manifest, load


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "sql:clickhouse-single-statement-migration"
_SINGLE = ClickHouseMigrationOptions(migration_roots=("db/clickhouse/migrations",))
_MULTI = ClickHouseMigrationOptions(
    migration_roots=("db/clickhouse/migrations", "services/analytics/clickhouse/migrations")
)


@pytest.mark.parametrize("options", [None, _SINGLE, _MULTI], ids=["absent", "single", "multi"])
def test_clickhouse_migration_options_round_trip(tmp_path: Path, options: ClickHouseMigrationOptions | None) -> None:
    adopted = Manifest(api.__version__, (), ".", ".", clickhouse_single_statement_migration=options)
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")

    assert load(tmp_path) == adopted


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("migration_roots = []\n", "requires nonempty: migration_roots"),
        ('migration_roots = ["../escape"]\n', "relative POSIX directory path"),
        ('migration_roots = ["db/ch"]\nextra = true\n', "does not support: extra"),
    ],
    ids=["empty-roots", "parent-escape", "unknown-key"],
)
def test_malformed_clickhouse_migration_options_are_rejected(tmp_path: Path, table: str, message: str) -> None:
    adopted = Manifest(api.__version__, (), ".", ".")
    (tmp_path / ".sarj-standards.toml").write_text(
        adopted.render() + f"\n[sql.clickhouse-single-statement-migration]\n{table}",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=message):
        load(tmp_path)


@pytest.mark.parametrize("configured", [False, True])
def test_clickhouse_analysis_reports_only_for_configured_roots(tmp_path: Path, *, configured: bool) -> None:
    adopted = Manifest(
        api.__version__,
        (),
        ".",
        ".",
        clickhouse_single_statement_migration=_SINGLE if configured else None,
    )
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")
    migrations = tmp_path / "db" / "clickhouse" / "migrations"
    migrations.mkdir(parents=True)
    target = migrations / "001_events.sql"
    target.write_text(
        "-- migrate:up transaction:false\n"
        "CREATE TABLE IF NOT EXISTS a (id UUID) ENGINE = MergeTree ORDER BY id;\n"
        "CREATE TABLE IF NOT EXISTS b (id UUID) ENGINE = MergeTree ORDER BY id;\n",
        encoding="utf-8",
    )

    report = api.Standards(tmp_path).analyze([str(target.relative_to(tmp_path))], rules=[_RULE])

    assert len(report.diagnostics) == int(configured)
