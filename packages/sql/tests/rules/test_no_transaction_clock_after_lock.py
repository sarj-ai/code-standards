from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_transaction_clock_after_lock import NoTransactionClockAfterLock


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic


def _check(source: str, path: str = "queries/job.sql") -> list[Diagnostic]:
    return NoTransactionClockAfterLock().check(Path(path), source)


def _migration(body: str) -> list[Diagnostic]:
    return _check(f"-- migrate:up\n{body}", "migrations/20260101000000_job.sql")


def test_documented_examples() -> None:
    verify_native_rule(NoTransactionClockAfterLock, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "UPDATE job SET claimed_at = NOW() WHERE id = (SELECT id FROM job FOR UPDATE SKIP LOCKED LIMIT 1);",
            id="update-set-with-locking-subquery",
        ),
        pytest.param(
            "UPDATE job SET claimed_at = CURRENT_TIMESTAMP FROM (SELECT id FROM job FOR NO KEY UPDATE) AS p "
            "WHERE job.id = p.id;",
            id="current-timestamp-no-key-update",
        ),
        pytest.param(
            "WITH picked AS (SELECT id FROM job FOR UPDATE)\nUPDATE job SET seen_at = now() FROM picked "
            "WHERE job.id = picked.id;",
            id="cte-lock",
        ),
        pytest.param(
            "CREATE FUNCTION claim() RETURNS void AS $$\nBEGIN\n  PERFORM 1 FROM job FOR UPDATE;\n"
            "  UPDATE job SET claimed_at = NOW();\nEND;\n$$ LANGUAGE plpgsql;",
            id="function-body-later-statement",
        ),
        pytest.param(
            "CREATE FUNCTION claim() RETURNS void AS $$\nBEGIN\n  PERFORM pg_advisory_xact_lock(1);\n"
            "  INSERT INTO audit (at) VALUES (transaction_timestamp());\nEND;\n$$ LANGUAGE plpgsql;",
            id="advisory-lock-insert-values",
        ),
        pytest.param(
            "CREATE FUNCTION claim() RETURNS void AS $$\nBEGIN\n  LOCK TABLE job IN EXCLUSIVE MODE;\n"
            "  UPDATE job SET claimed_at = LOCALTIMESTAMP;\nEND;\n$$ LANGUAGE plpgsql;",
            id="lock-table-localtimestamp",
        ),
        pytest.param(
            "INSERT INTO job (id, claimed_at) VALUES (1, NOW())\n"
            "ON CONFLICT (id) DO UPDATE SET claimed_at = NOW() WHERE (SELECT 1 FROM job FOR UPDATE) = 1;",
            id="upsert-set-list",
        ),
    ],
)
def test_flags_start_time_written_after_lock(source: str) -> None:
    findings = _check(source)

    assert findings
    assert {finding.code for finding in findings} == {"SARJ140"}
    assert all(finding.severity is DefaultLevel.WARNING for finding in findings)


def test_migration_lock_covers_later_statements() -> None:
    findings = _migration("SELECT 1 FROM job FOR UPDATE;\nUPDATE job SET claimed_at = NOW();\n")

    assert [finding.line for finding in findings] == [3]


def test_reports_each_clock_once_at_its_own_line() -> None:
    findings = _check(
        "CREATE FUNCTION f() RETURNS void AS $$\nBEGIN\n  PERFORM 1 FROM t FOR UPDATE;\n"
        "  UPDATE t SET a = NOW();\n  UPDATE t SET b = CURRENT_TIMESTAMP;\nEND;\n$$ LANGUAGE plpgsql;"
    )

    assert [finding.line for finding in findings] == [4, 5]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "UPDATE job SET claimed_at = clock_timestamp() WHERE id = (SELECT id FROM job FOR UPDATE SKIP LOCKED);",
            id="clock-timestamp",
        ),
        pytest.param("UPDATE job SET claimed_at = NOW() WHERE id = 1;", id="no-lock"),
        pytest.param(
            "SELECT id FROM job WHERE expires_at < NOW() FOR UPDATE SKIP LOCKED;", id="comparison-not-a-write"
        ),
        pytest.param(
            "UPDATE job SET claimed_at = NOW();\nSELECT id FROM job FOR UPDATE;", id="clock-before-lock-other-statement"
        ),
        pytest.param(
            "SELECT id FROM job FOR UPDATE;\nUPDATE job SET claimed_at = NOW();",
            id="separate-statements-outside-migration",
        ),
        pytest.param(
            "CREATE FUNCTION a() RETURNS void AS $$ BEGIN PERFORM 1 FROM t FOR UPDATE; END; $$ LANGUAGE plpgsql;\n"
            "CREATE FUNCTION b() RETURNS void AS $$ BEGIN UPDATE t SET a = NOW(); END; $$ LANGUAGE plpgsql;",
            id="lock-in-another-function",
        ),
        pytest.param("SELECT id FROM job FOR SHARE;\nUPDATE job SET a = NOW();", id="share-lock-not-covered"),
        pytest.param(
            "ALTER TABLE job ALTER COLUMN claimed_at SET DEFAULT NOW();",
            id="default-clause",
        ),
        pytest.param("SET LOCAL lock_timeout = '5s';\nUPDATE job SET a = 1;", id="set-local-not-a-lock"),
    ],
)
def test_accepts_safe_forms(source: str) -> None:
    assert _check(source) == []


def test_migration_default_after_lock_is_not_a_write() -> None:
    assert (
        _migration("LOCK TABLE job IN EXCLUSIVE MODE;\nALTER TABLE job ALTER COLUMN seen_at SET DEFAULT NOW();\n") == []
    )


def test_dbmate_down_section_does_not_inherit_up_lock() -> None:
    source = "-- migrate:up\nSELECT 1 FROM job FOR UPDATE;\n-- migrate:down\nUPDATE job SET claimed_at = NOW();\n"

    assert _check(source, "migrations/20260101000000_job.sql") == []


def test_string_literals_and_comments_are_ignored() -> None:
    source = "-- FOR UPDATE\nUPDATE job SET note = 'lock FOR UPDATE then NOW()', a = NOW() WHERE id = 1;"

    assert _check(source) == []


def test_dump_files_are_skipped() -> None:
    source = "-- PostgreSQL database dump\nSELECT 1 FROM t FOR UPDATE;\nUPDATE t SET a = NOW();\n"

    assert _check(source) == []


def test_down_migration_files_are_excluded() -> None:
    body = "SELECT 1 FROM job FOR UPDATE;\nUPDATE job SET claimed_at = NOW();\n"

    assert _check(body, "migrations/20260101000000_job.down.sql") == []


def test_keywords_in_comments_do_not_lock() -> None:
    source = "-- SELECT 1 FROM job FOR UPDATE\n/* pg_advisory_xact_lock(1) */\nUPDATE job SET claimed_at = NOW();"

    assert _check(source) == []


def test_schema_qualified_function_lock_is_seen() -> None:
    source = (
        "CREATE FUNCTION f() RETURNS void AS $$\nBEGIN\n  PERFORM pg_advisory_xact_lock(1);\n"
        "  UPDATE public.job SET claimed_at = NOW();\nEND;\n$$ LANGUAGE plpgsql;"
    )

    assert len(_check(source)) == 1
