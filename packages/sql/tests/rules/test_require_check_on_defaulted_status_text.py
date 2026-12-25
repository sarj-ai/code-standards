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
        ("ALTER TABLE job DROP COLUMN status, ADD COLUMN status TEXT NOT NULL DEFAULT 'open';", "status"),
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
    assert findings[0].severity is DefaultLevel.ERROR
    assert f"`{expected_col}`" in findings[0].message


def test_accepts_checked_or_non_status_columns(subtests: pytest.Subtests) -> None:
    for ddl in [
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
        (
            "ALTER TABLE job ADD COLUMN status TEXT NOT NULL DEFAULT 'open';\n"
            "ALTER TABLE job DROP CONSTRAINT IF EXISTS job_status_check,\n"
            "ADD CONSTRAINT job_status_check CHECK (status IN ('open', 'done')) NOT VALID,\n"
            "ADD CONSTRAINT job_size_check CHECK (size > 0) NOT VALID;"
        ),
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL);",
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT DEFAULT '');",
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT DEFAULT NULL);",
        "CREATE TABLE job (id UUID PRIMARY KEY, label TEXT NOT NULL DEFAULT 'general');",
        "CREATE TABLE job (id UUID PRIMARY KEY, status INTEGER NOT NULL DEFAULT 0);",
    ]:
        with subtests.test(ddl=ddl):
            assert RequireCheckOnDefaultedStatusText().check(_PATH, ddl) == []


def test_excludes_down_sections_and_clickhouse() -> None:
    down_sql = (
        "-- migrate:up\nSELECT 1;\n-- migrate:down\nALTER TABLE job ADD COLUMN status TEXT NOT NULL DEFAULT 'open';\n"
    )
    assert RequireCheckOnDefaultedStatusText().check(Path("migrations/001_job.sql"), down_sql) == []
    ch_sql = "-- dialect: clickhouse\nCREATE TABLE job (status String DEFAULT 'pending') ENGINE = MergeTree ORDER BY status;\n"
    assert RequireCheckOnDefaultedStatusText().check(Path("clickhouse/migrations/001_job.sql"), ch_sql) == []


_ADD_CHECK = "ALTER TABLE job ADD CONSTRAINT job_status_check CHECK (status IN ('open', 'done')) NOT VALID;"


@pytest.mark.parametrize(
    ("later", "expected"),
    [
        ((_ADD_CHECK,), 0),
        (("ALTER TABLE public.job ADD CHECK (size > 0) NOT VALID, ADD CHECK (status = ANY (ARRAY['open']));",), 0),
        ((f"DO $$ BEGIN IF NOT EXISTS (SELECT 1) THEN {_ADD_CHECK} END IF; END $$;",), 0),
        (("ALTER TABLE job RENAME TO task;", _ADD_CHECK.replace("TABLE job", "TABLE task")), 0),
        (("ALTER TABLE job DROP COLUMN IF EXISTS status;",), 0),
        (("DROP TABLE IF EXISTS job;",), 0),
        ((_ADD_CHECK, f"ALTER TABLE job DROP CONSTRAINT job_status_check; {_ADD_CHECK}"), 0),
        ((_ADD_CHECK, "ALTER TABLE job DROP CONSTRAINT IF EXISTS job_status_check;"), 1),
        (("ALTER TABLE job ADD CHECK (status IN ('open'));", "ALTER TABLE job DROP CONSTRAINT job_status_check;"), 1),
        ((f"SELECT 1;\n-- migrate:down\n{_ADD_CHECK}",), 1),
        ((_ADD_CHECK.replace("TABLE job", "TABLE other"),), 1),
        ((_ADD_CHECK.replace("(status", "(sync_status"),), 1),
        (("ALTER TABLE job ADD CHECK (status NOT IN ('gone'));",), 1),
        (("ALTER TABLE job ADD CHECK (NOT status IN ('gone'));",), 1),
        (("ALTER TABLE job ADD CHECK (NOT (status IN ('gone')));",), 1),
        (("ALTER TABLE job ADD CHECK (status IS NOT NULL AND status IN ('open'));",), 0),
        (("ALTER TABLE job ADD CHECK (LENGTH(status) < 50);",), 1),
        (("ALTER TABLE job DROP COLUMN sync_status;",), 1),
    ],
)
@pytest.mark.parametrize(
    "declaration",
    [
        "CREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'open');",
        "ALTER TABLE job ADD COLUMN status TEXT NOT NULL DEFAULT 'open';",
    ],
)
def test_reads_later_migrations(tmp_path: Path, declaration: str, later: tuple[str, ...], expected: int) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    path = migrations / "002_job.sql"
    for index, source in enumerate((declaration, *later), start=2):
        (migrations / f"{index:03}_job.sql").write_text(f"-- migrate:up\n{source}\n", encoding="utf-8")

    assert len(RequireCheckOnDefaultedStatusText().check(path, path.read_text(encoding="utf-8"))) == expected


def test_ignores_earlier_and_rollback_files(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    path = migrations / "10_job.sql"
    path.write_text("-- migrate:up\nCREATE TABLE job (status TEXT NOT NULL DEFAULT 'open');", encoding="utf-8")
    (migrations / "9_job.sql").write_text(_ADD_CHECK, encoding="utf-8")
    (migrations / "11_job.down.sql").write_text(_ADD_CHECK, encoding="utf-8")

    assert len(RequireCheckOnDefaultedStatusText().check(path, path.read_text(encoding="utf-8"))) == 1


def test_ignores_the_rollback_of_the_same_goose_file() -> None:
    source = (
        "-- +goose Up\nCREATE TABLE job (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'open');\n"
        "-- +goose Down\nDROP TABLE job;\n"
    )
    assert len(RequireCheckOnDefaultedStatusText().check(_PATH, source)) == 1
