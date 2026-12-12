from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_unscoped_unique_on_soft_delete_table import NoUnscopedUniqueOnSoftDeleteTable


_PATH = Path("supabase/migrations/001_users.sql")


def test_documented_examples() -> None:
    verify_native_rule(NoUnscopedUniqueOnSoftDeleteTable, analyze)


@pytest.mark.parametrize(
    ("ddl", "expected_key"),
    [
        (
            "CREATE TABLE app_user (id UUID PRIMARY KEY, email TEXT NOT NULL UNIQUE, deleted_at TIMESTAMPTZ);",
            "email",
        ),
        (
            (
                "CREATE TABLE app_user (\n"
                "  id UUID PRIMARY KEY,\n"
                "  org_id UUID NOT NULL,\n"
                "  slug TEXT NOT NULL,\n"
                "  deleted_at TIMESTAMPTZ,\n"
                "  UNIQUE (org_id, slug)\n"
                ");"
            ),
            "org_id, slug",
        ),
        (
            (
                "CREATE TABLE app_user (\n"
                "  id UUID PRIMARY KEY,\n"
                "  email TEXT NOT NULL,\n"
                "  deleted_at TIMESTAMPTZ\n"
                ");\n"
                "ALTER TABLE public.app_user ADD CONSTRAINT uq_app_user_email UNIQUE (email);"
            ),
            "email",
        ),
    ],
)
def test_flags_unscoped_unique_on_soft_delete_table(ddl: str, expected_key: str) -> None:
    findings = NoUnscopedUniqueOnSoftDeleteTable().check(_PATH, ddl)
    assert len(findings) == 1
    assert findings[0].code == "SARJ148"
    assert findings[0].severity is DefaultLevel.WARNING
    assert f"UNIQUE ({expected_key})" in findings[0].message


@pytest.mark.parametrize(
    "ddl",
    [
        (
            "CREATE TABLE app_user (\n"
            "  id UUID PRIMARY KEY,\n"
            "  email TEXT NOT NULL,\n"
            "  deleted_at TIMESTAMPTZ\n"
            ");\n"
            "CREATE UNIQUE INDEX idx_app_user_email_active ON app_user (email) WHERE deleted_at IS NULL;"
        ),
        (
            "CREATE TABLE app_user (\n"
            "  id UUID PRIMARY KEY,\n"
            "  email TEXT NOT NULL,\n"
            "  deleted_at TIMESTAMPTZ,\n"
            "  UNIQUE (email, deleted_at)\n"
            ");"
        ),
        (
            "CREATE TABLE app_user (\n"
            "  id UUID PRIMARY KEY,\n"
            "  organization_id UUID NOT NULL,\n"
            "  deleted_at TIMESTAMPTZ,\n"
            "  UNIQUE (organization_id, id)\n"
            ");"
        ),
        (
            "CREATE TABLE app_user (\n"
            "  id UUID PRIMARY KEY,\n"
            "  email TEXT NOT NULL UNIQUE,\n"
            "  deleted_at TIMESTAMPTZ NOT NULL\n"
            ");"
        ),
        "CREATE TABLE app_user (id UUID PRIMARY KEY, email TEXT NOT NULL UNIQUE);",
    ],
)
def test_accepts_partial_index_scoped_pk_superkey_or_non_soft_delete_tables(ddl: str) -> None:
    assert NoUnscopedUniqueOnSoftDeleteTable().check(_PATH, ddl) == []


def test_excludes_clickhouse_and_down_migrations() -> None:
    ch_sql = (
        "-- dialect: clickhouse\n"
        "CREATE TABLE u (email String, deleted_at Nullable(DateTime)) ENGINE = MergeTree ORDER BY email;\n"
    )
    assert NoUnscopedUniqueOnSoftDeleteTable().check(Path("clickhouse/migrations/001_u.sql"), ch_sql) == []
    down_sql = (
        "-- migrate:up\nSELECT 1;\n"
        "-- migrate:down\n"
        "CREATE TABLE u (id UUID PRIMARY KEY, email TEXT NOT NULL UNIQUE, deleted_at TIMESTAMPTZ);\n"
    )
    assert NoUnscopedUniqueOnSoftDeleteTable().check(Path("migrations/001_u.sql"), down_sql) == []
