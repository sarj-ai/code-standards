from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_empty_string_default_sql import NoEmptyStringDefaultSql


_PATH = Path("supabase/migrations/001_group.sql")


def test_documented_examples() -> None:
    verify_native_rule(NoEmptyStringDefaultSql, analyze)


@pytest.mark.parametrize(
    ("ddl", "expected_col"),
    [
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT NOT NULL DEFAULT '');", "description"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, note VARCHAR(255) NOT NULL DEFAULT '');", "note"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, code CHAR(4) NOT NULL DEFAULT '');", "code"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, note TEXT NOT NULL DEFAULT ''::TEXT);", "note"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, note TEXT DEFAULT '');", "note"),
        ("ALTER TABLE team_group ADD COLUMN description TEXT NOT NULL DEFAULT '';", "description"),
        ("ALTER TABLE team_group ADD COLUMN IF NOT EXISTS summary TEXT NOT NULL DEFAULT '';", "summary"),
    ],
)
def test_flags_empty_string_default(ddl: str, expected_col: str) -> None:
    findings = NoEmptyStringDefaultSql().check(_PATH, ddl)
    assert len(findings) == 1
    assert findings[0].code == "SARJ147"
    assert findings[0].severity is DefaultLevel.WARNING
    assert f"`{expected_col}`" in findings[0].message


@pytest.mark.parametrize(
    "ddl",
    [
        "CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT);",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT NOT NULL);",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT DEFAULT NULL);",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'active');",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, tags TEXT[] NOT NULL DEFAULT '{}');",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, payload JSONB NOT NULL DEFAULT '{}');",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, derived TEXT GENERATED ALWAYS AS ('') STORED);",
    ],
)
def test_accepts_nullable_non_empty_or_non_text_defaults(ddl: str) -> None:
    assert NoEmptyStringDefaultSql().check(_PATH, ddl) == []


def test_excludes_clickhouse_and_down_migrations() -> None:
    ch_sql = "-- dialect: clickhouse\nCREATE TABLE t (note String DEFAULT '') ENGINE = MergeTree ORDER BY note;\n"
    assert NoEmptyStringDefaultSql().check(Path("clickhouse/migrations/001_t.sql"), ch_sql) == []
    down_sql = "-- migrate:up\nSELECT 1;\n-- migrate:down\nALTER TABLE t ADD COLUMN note TEXT NOT NULL DEFAULT '';\n"
    assert NoEmptyStringDefaultSql().check(Path("migrations/001_t.sql"), down_sql) == []
