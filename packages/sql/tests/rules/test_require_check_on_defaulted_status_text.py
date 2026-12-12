from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.require_check_on_defaulted_status_text import RequireCheckOnDefaultedStatusText


_PATH = Path("supabase/migrations/001_job.sql")


def test_documented_examples() -> None:
    verify_native_rule(RequireCheckOnDefaultedStatusText, analyze)


@pytest.mark.parametrize(
    ("ddl", "expected_col"),
    [
        ("CREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'pending');", "status"),
        ("CREATE TABLE job (id UUID PRIMARY KEY, state VARCHAR(32) NOT NULL DEFAULT 'draft');", "state"),
        ("CREATE TABLE job (id UUID PRIMARY KEY, phase TEXT NOT NULL DEFAULT 'init');", "phase"),
        ("CREATE TABLE job (id UUID PRIMARY KEY, outcome TEXT NOT NULL DEFAULT 'unknown');", "outcome"),
        ("CREATE TABLE job (id UUID PRIMARY KEY, sync_status TEXT NOT NULL DEFAULT 'queued');", "sync_status"),
        ("CREATE TABLE job (id UUID PRIMARY KEY, review_state TEXT NOT NULL DEFAULT 'open');", "review_state"),
        ("CREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'pending'::TEXT);", "status"),
        ("ALTER TABLE job ADD COLUMN status TEXT NOT NULL DEFAULT 'open';", "status"),
        (
            "ALTER TABLE job ADD COLUMN IF NOT EXISTS delivery_status VARCHAR(50) NOT NULL DEFAULT 'queued';",
            "delivery_status",
        ),
    ],
)
def test_flags_defaulted_status_text_without_check(ddl: str, expected_col: str) -> None:
    findings = RequireCheckOnDefaultedStatusText().check(_PATH, ddl)
    assert len(findings) == 1
    assert findings[0].code == "SARJ144"
    assert findings[0].severity is DefaultLevel.WARNING
    assert f"`{expected_col}`" in findings[0].message


@pytest.mark.parametrize(
    "ddl",
    [
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done')));",
        (
            "CREATE TABLE job (\n"
            "  id UUID PRIMARY KEY,\n"
            "  status TEXT NOT NULL DEFAULT 'pending',\n"
            "  CONSTRAINT job_status_chk CHECK (status IN ('pending', 'done'))\n"
            ");"
        ),
        (
            "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'pending');\n"
            "ALTER TABLE public.job ADD CONSTRAINT job_status_chk CHECK (status IN ('pending', 'done'));"
        ),
        (
            "ALTER TABLE public.job ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active';\n"
            "ALTER TABLE public.job ADD CONSTRAINT job_status_chk CHECK (status IN ('active', 'inactive'));"
        ),
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL);",
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT DEFAULT '');",
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT DEFAULT NULL);",
        "CREATE TABLE job (id UUID PRIMARY KEY, label TEXT NOT NULL DEFAULT 'general');",
        "CREATE TABLE job (id UUID PRIMARY KEY, status INTEGER NOT NULL DEFAULT 0);",
    ],
)
def test_accepts_checked_or_non_status_columns(ddl: str) -> None:
    assert RequireCheckOnDefaultedStatusText().check(_PATH, ddl) == []


def test_excludes_down_sections_and_clickhouse() -> None:
    down_sql = (
        "-- migrate:up\nSELECT 1;\n-- migrate:down\nALTER TABLE job ADD COLUMN status TEXT NOT NULL DEFAULT 'open';\n"
    )
    assert RequireCheckOnDefaultedStatusText().check(Path("migrations/001_job.sql"), down_sql) == []
    ch_sql = "-- dialect: clickhouse\nCREATE TABLE job (status String DEFAULT 'pending') ENGINE = MergeTree ORDER BY status;\n"
    assert RequireCheckOnDefaultedStatusText().check(Path("clickhouse/migrations/001_job.sql"), ch_sql) == []
