from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.require_ordered_range_check import RequireOrderedRangeCheck


_PATH = Path("supabase/migrations/001_session.sql")


def test_documented_examples() -> None:
    verify_native_rule(RequireOrderedRangeCheck, analyze)


@pytest.mark.parametrize(
    ("ddl", "low", "high"),
    [
        (
            "CREATE TABLE session (id UUID PRIMARY KEY, started_at TIMESTAMPTZ NOT NULL, ended_at TIMESTAMPTZ);",
            "started_at",
            "ended_at",
        ),
        (
            "CREATE TABLE window_slot (id UUID PRIMARY KEY, starts_at TIMESTAMPTZ NOT NULL, ends_at TIMESTAMPTZ NOT NULL);",
            "starts_at",
            "ends_at",
        ),
        (
            "CREATE TABLE slot (id UUID PRIMARY KEY, start_at TIMESTAMP NOT NULL, end_at TIMESTAMP NOT NULL);",
            "start_at",
            "end_at",
        ),
        (
            "CREATE TABLE rate_card (id UUID PRIMARY KEY, valid_from TIMESTAMPTZ NOT NULL, valid_to TIMESTAMPTZ);",
            "valid_from",
            "valid_to",
        ),
        (
            "CREATE TABLE policy (id UUID PRIMARY KEY, effective_from DATE NOT NULL, effective_to DATE);",
            "effective_from",
            "effective_to",
        ),
        (
            "CREATE TABLE booking (id UUID PRIMARY KEY, start_date DATE NOT NULL, end_date DATE NOT NULL);",
            "start_date",
            "end_date",
        ),
        (
            "CREATE TABLE budget (id UUID PRIMARY KEY, min_amount NUMERIC NOT NULL, max_amount NUMERIC NOT NULL);",
            "min_amount",
            "max_amount",
        ),
        (
            "CREATE TABLE latency (id UUID PRIMARY KEY, min_ms INTEGER NOT NULL, max_ms INTEGER NOT NULL);",
            "min_ms",
            "max_ms",
        ),
    ],
)
def test_flags_unchecked_range_pairs(ddl: str, low: str, high: str) -> None:
    findings = RequireOrderedRangeCheck().check(_PATH, ddl)
    assert len(findings) == 1
    assert findings[0].code == "SARJ146"
    assert findings[0].severity is DefaultLevel.WARNING
    assert f"`{low}`" in findings[0].message
    assert f"`{high}`" in findings[0].message


@pytest.mark.parametrize(
    "ddl",
    [
        (
            "CREATE TABLE session (\n"
            "  id UUID PRIMARY KEY,\n"
            "  started_at TIMESTAMPTZ NOT NULL,\n"
            "  ended_at TIMESTAMPTZ,\n"
            "  CHECK (ended_at IS NULL OR ended_at >= started_at)\n"
            ");"
        ),
        (
            "CREATE TABLE session (id UUID PRIMARY KEY, started_at TIMESTAMPTZ NOT NULL, ended_at TIMESTAMPTZ);\n"
            "ALTER TABLE public.session ADD CONSTRAINT chk_session_order CHECK (ended_at IS NULL OR ended_at >= started_at);"
        ),
        (
            "CREATE TABLE budget (\n"
            "  id UUID PRIMARY KEY,\n"
            "  min_amount NUMERIC NOT NULL,\n"
            "  max_amount NUMERIC NOT NULL,\n"
            "  CHECK (max_amount >= min_amount)\n"
            ");"
        ),
        "CREATE TABLE event (id UUID PRIMARY KEY, started_at TIMESTAMPTZ NOT NULL);",
        "CREATE TABLE label_bounds (id UUID PRIMARY KEY, min_label TEXT NOT NULL, max_label TEXT NOT NULL);",
        "CREATE TABLE mismatched (id UUID PRIMARY KEY, min_score INTEGER NOT NULL, max_score TEXT NOT NULL);",
    ],
)
def test_accepts_checked_single_or_non_orderable_columns(ddl: str) -> None:
    assert RequireOrderedRangeCheck().check(_PATH, ddl) == []


def test_excludes_clickhouse_and_down_migrations() -> None:
    ch_sql = (
        "-- dialect: clickhouse\n"
        "CREATE TABLE s (started_at DateTime, ended_at DateTime) ENGINE = MergeTree ORDER BY started_at;\n"
    )
    assert RequireOrderedRangeCheck().check(Path("clickhouse/migrations/001_s.sql"), ch_sql) == []
    down_sql = (
        "-- migrate:up\nSELECT 1;\n"
        "-- migrate:down\n"
        "CREATE TABLE s (id UUID PRIMARY KEY, started_at TIMESTAMPTZ NOT NULL, ended_at TIMESTAMPTZ);\n"
    )
    assert RequireOrderedRangeCheck().check(Path("migrations/001_s.sql"), down_sql) == []
