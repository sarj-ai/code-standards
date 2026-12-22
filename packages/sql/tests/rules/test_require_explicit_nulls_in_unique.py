from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.require_explicit_nulls_in_unique import RequireExplicitNullsInUnique


_PATH = Path("supabase/migrations/001_integration.sql")


def test_documented_examples() -> None:
    verify_native_rule(RequireExplicitNullsInUnique, analyze)


@pytest.mark.parametrize(
    "ddl",
    [
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  channel_id TEXT,\n"
            "  UNIQUE (organization_id, channel_id)\n"
            ");"
        ),
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  channel_id TEXT,\n"
            "  CONSTRAINT uq_org_channel UNIQUE (organization_id, channel_id)\n"
            ");"
        ),
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  channel_id TEXT\n"
            ");\n"
            "ALTER TABLE public.integration ADD CONSTRAINT uq_org_channel UNIQUE (organization_id, channel_id);"
        ),
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  external_id TEXT UNIQUE NULLS DISTINCT,\n"
            "  channel_id TEXT,\n"
            "  CONSTRAINT uq_external UNIQUE NULLS DISTINCT (organization_id, external_id),\n"
            "  UNIQUE (organization_id, channel_id)\n"
            ");"
        ),
    ],
)
def test_flags_nullable_multi_column_unique_without_nulls_not_distinct(ddl: str) -> None:
    findings = RequireExplicitNullsInUnique().check(_PATH, ddl)
    assert len(findings) == 1
    assert findings[0].code == "SARJ145"
    assert findings[0].severity is DefaultLevel.ERROR
    assert "channel_id" in findings[0].message


@pytest.mark.parametrize(
    "ddl",
    [
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  channel_id TEXT,\n"
            "  UNIQUE NULLS NOT DISTINCT (organization_id, channel_id)\n"
            ");"
        ),
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  channel_id TEXT,\n"
            "  UNIQUE NULLS DISTINCT (organization_id, channel_id)\n"
            ");"
        ),
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  channel_id TEXT NOT NULL,\n"
            "  UNIQUE (organization_id, channel_id)\n"
            ");"
        ),
        ("CREATE TABLE integration (\n  id UUID PRIMARY KEY,\n  channel_id TEXT,\n  UNIQUE (channel_id)\n);"),
        (
            "CREATE TABLE version (\n"
            "  id UUID PRIMARY KEY,\n"
            "  parent_key TEXT GENERATED ALWAYS AS ('x') STORED,\n"
            "  CONSTRAINT uq_fk_target UNIQUE (parent_key, id)\n"
            ");"
        ),
        (
            "CREATE TABLE integration (\n"
            "  organization_id UUID,\n"
            "  channel_id TEXT,\n"
            "  PRIMARY KEY (organization_id, channel_id),\n"
            "  UNIQUE (organization_id, channel_id)\n"
            ");"
        ),
        (
            "CREATE TABLE integration (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  channel_id TEXT,\n"
            "  UNIQUE (organization_id, channel_id)\n"
            ");\n"
            "ALTER TABLE integration ALTER COLUMN channel_id SET NOT NULL;"
        ),
        "ALTER TABLE existing_table ADD CONSTRAINT uq_ext UNIQUE (a, b);",
    ],
)
def test_accepts_explicit_non_null_or_pk_superkey_uniques(ddl: str) -> None:
    assert RequireExplicitNullsInUnique().check(_PATH, ddl) == []


def test_excludes_clickhouse_and_down_migrations() -> None:
    ch_sql = "-- dialect: clickhouse\nCREATE TABLE t (a String, b Nullable(String)) ENGINE = MergeTree ORDER BY a;\n"
    assert RequireExplicitNullsInUnique().check(Path("clickhouse/migrations/001_t.sql"), ch_sql) == []
    down_sql = (
        "-- migrate:up\nSELECT 1;\n"
        "-- migrate:down\n"
        "CREATE TABLE t (id UUID PRIMARY KEY, a UUID NOT NULL, b TEXT, UNIQUE (a, b));\n"
    )
    assert RequireExplicitNullsInUnique().check(Path("migrations/001_t.sql"), down_sql) == []
