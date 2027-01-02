from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.validate_new_column_constraint import ValidateNewColumnConstraint


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic


_PATH = Path("supabase/migrations/002_add_col.sql")


def _check(source: str, path: Path = _PATH) -> list[Diagnostic]:
    return ValidateNewColumnConstraint().check(path, source)


def test_documented_examples() -> None:
    verify_native_rule(ValidateNewColumnConstraint, analyze)


def test_reports_unvalidated_new_column_constraints(subtests: pytest.Subtests) -> None:
    cases = [
        (
            (
                "ALTER TABLE account\n"
                "  ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
                "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
            ),
            "account_status_check",
            3,
        ),
        (
            (
                "ALTER TABLE account ADD COLUMN IF NOT EXISTS reason TEXT;\n"
                "ALTER TABLE account DROP CONSTRAINT IF EXISTS account_reason_check;\n"
                "ALTER TABLE account ADD CONSTRAINT account_reason_check\n"
                "  CHECK (reason IS NULL OR length(reason) > 0) NOT VALID;\n"
            ),
            "account_reason_check",
            3,
        ),
        (
            (
                "ALTER TABLE batch ADD COLUMN IF NOT EXISTS file_id UUID;\n"
                "DO $$\n"
                "BEGIN\n"
                "  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'batch_file_fkey') THEN\n"
                "    ALTER TABLE batch\n"
                "      ADD CONSTRAINT batch_file_fkey FOREIGN KEY (organization_id, file_id)\n"
                "      REFERENCES file (organization_id, id) NOT VALID;\n"
                "  END IF;\n"
                "END $$;\n"
            ),
            "batch_file_fkey",
            6,
        ),
        (
            (
                "ALTER TABLE account\n"
                "  ADD COLUMN tier TEXT DEFAULT 'free',\n"
                "  ADD CONSTRAINT account_tier_not_null NOT NULL tier NOT VALID;\n"
            ),
            "account_tier_not_null",
            3,
        ),
        (
            (
                "ALTER TABLE account\n"
                "  ADD COLUMN tier TEXT DEFAULT 'free' NULL,\n"
                "  ADD CONSTRAINT account_tier_not_null NOT NULL tier NOT VALID;\n"
            ),
            "account_tier_not_null",
            3,
        ),
        (
            ("ALTER TABLE account\n  ADD COLUMN score INTEGER DEFAULT 0,\n  ADD CHECK (score >= 0) NOT VALID;\n"),
            "no explicit name",
            3,
        ),
        (
            (
                "CREATE TEMP TABLE account (id BIGINT);\n"
                "ALTER TABLE public.account\n"
                "  ADD COLUMN status TEXT DEFAULT 'active',\n"
                "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
            ),
            "account_status_check",
            4,
        ),
        (
            (
                "ALTER TABLE account ADD COLUMN stat TEXT DEFAULT 'active';\n"
                "ALTER TABLE account RENAME COLUMN stat TO status;\n"
                "ALTER TABLE account ADD CONSTRAINT account_status_check\n"
                "  CHECK (status IN ('active', 'closed')) NOT VALID;\n"
            ),
            "account_status_check",
            3,
        ),
        (
            (
                "ALTER TABLE account\n"
                "  ADD COLUMN mode TEXT NOT NULL DEFAULT 'none',\n"
                "  ADD COLUMN limit_val INTEGER,\n"
                "  ADD CONSTRAINT account_limit_check CHECK (\n"
                "    (mode = 'none' AND limit_val IS NULL) OR (mode = 'capped' AND limit_val IS NOT NULL)\n"
                "  ) NOT VALID;\n"
            ),
            "account_limit_check",
            4,
        ),
        (
            (
                "DO $$\n"
                "BEGIN\n"
                "  ALTER TABLE account ADD COLUMN status TEXT NOT NULL DEFAULT 'active';\n"
                "  ALTER TABLE account ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
                "END $$;\n"
            ),
            "account_status_check",
            4,
        ),
    ]
    for source, snippet, line in cases:
        with subtests.test(snippet=snippet, line=line):
            (finding,) = _check(source)
            assert (finding.code, finding.severity, finding.line) == ("SARJ151", DefaultLevel.WARNING, line)
            assert snippet in finding.message


def test_accepts_same_file_validation_and_exemptions(subtests: pytest.Subtests) -> None:
    for source in [
        (
            "-- migrate:up transaction:false\n"
            "BEGIN;\n"
            "DO $$\n"
            "BEGIN\n"
            "  ALTER TABLE account ADD COLUMN status TEXT NOT NULL DEFAULT 'active';\n"
            "  ALTER TABLE account ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
            "END $$;\n"
            "COMMIT;\n"
            "BEGIN;\n"
            "ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n"
            "COMMIT;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN score INTEGER DEFAULT 0,\n"
            "  ADD CHECK (score >= 0) NOT VALID;\n"
            "ALTER TABLE account VALIDATE CONSTRAINT account_score_check;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
            "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
            "ALTER TABLE account DROP CONSTRAINT account_status_check;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
            "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
            "ALTER TABLE account RENAME COLUMN status TO state;\n"
            "ALTER TABLE account DROP COLUMN state;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
            "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
            "DROP TABLE other, account;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN file_id UUID,\n"
            "  ADD CONSTRAINT account_file_fkey FOREIGN KEY (org_id, file_id) REFERENCES file (org_id, id) NOT VALID;\n"
            "ALTER TABLE account DROP COLUMN org_id;\n"
        ),
        (
            "CREATE TABLE account (id BIGINT PRIMARY KEY);\n"
            "ALTER TABLE account ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
            "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN notes TEXT;\n"
            "ALTER TABLE account ADD CONSTRAINT account_existing_check CHECK (existing_col > 0) NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN status TEXT;\n"
            "ALTER TABLE account ADD CONSTRAINT account_cast_check\n"
            "  CHECK (CAST(existing_col AS status) IS NULL OR (existing_rec).status > 0) NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN email TEXT,\n"
            "  ADD CONSTRAINT account_email_present CHECK (email IS NOT NULL) NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN email TEXT,\n"
            "  ADD CONSTRAINT account_both CHECK (existing_col IS NOT NULL AND email IS NOT NULL) NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN email TEXT, ADD COLUMN phone TEXT,\n"
            "  ADD CONSTRAINT account_contact CHECK (email IS NOT NULL OR phone IS NOT NULL) NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN org_id UUID,\n"
            "  ADD CONSTRAINT account_org CHECK (kind <> 'org' OR org_id IS NOT NULL) NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN email TEXT,\n"
            "  ADD CONSTRAINT account_email_not_null NOT NULL email NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN email TEXT DEFAULT NULL,\n"
            "  ADD CONSTRAINT account_email_not_null NOT NULL email NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN parent_id UUID REFERENCES parent (id) ON DELETE SET DEFAULT,\n"
            "  ADD CONSTRAINT account_parent_not_null NOT NULL parent_id NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN parent_id UUID,\n"
            "  ADD CONSTRAINT account_parent_fkey FOREIGN KEY (org_id, parent_id)\n"
            "  REFERENCES parent (org_id, id) MATCH FULL NOT VALID;\n"
        ),
        (
            "ALTER TABLE account ADD COLUMN status TEXT DEFAULT 'open',\n"
            "  ADD CONSTRAINT account_status_check CHECK (status IN ('open', 'closed')) NOT VALID NOT ENFORCED;\n"
        ),
        (
            "SELECT $$ALTER TABLE account ADD COLUMN status TEXT DEFAULT 'open', "
            "ADD CONSTRAINT account_status_check CHECK (status = 'open') NOT VALID;$$;\n"
        ),
        (
            "CREATE OR REPLACE FUNCTION f() RETURNS void LANGUAGE plpgsql AS $$\n"
            "BEGIN\n"
            "  PERFORM 1;\n"
            "  ALTER TABLE account ADD COLUMN status TEXT DEFAULT 'open',\n"
            "    ADD CONSTRAINT account_status_check CHECK (status = 'open') NOT VALID;\n"
            "END;\n"
            "$$;\n"
        ),
        (
            "ALTER TABLE account\n"
            "  ADD COLUMN mode INTEGER NOT NULL DEFAULT 0,\n"
            "  ADD COLUMN limit_val INTEGER,\n"
            "  ADD CONSTRAINT account_expr_check CHECK (\n"
            "    (mode = 0 + 1 AND limit_val IS NULL) OR (mode = 2 AND limit_val IS NOT NULL)\n"
            "  ) NOT VALID;\n"
        ),
        (
            "SET search_path TO billing;\n"
            "ALTER TABLE account ADD COLUMN status TEXT DEFAULT 'open',\n"
            "  ADD CONSTRAINT account_status_check CHECK (status IN ('open', 'closed')) NOT VALID;\n"
        ),
        (
            "-- migrate:up\nSELECT 1;\n-- migrate:down\n"
            "ALTER TABLE account ADD COLUMN status TEXT DEFAULT 'open',\n"
            "  ADD CONSTRAINT account_status_check CHECK (status IN ('open', 'closed')) NOT VALID;\n"
        ),
    ]:
        with subtests.test(source=source[:72]):
            assert _check(source) == []


def test_resolves_across_later_sibling_migrations(tmp_path: Path, subtests: pytest.Subtests) -> None:
    add_sql = (
        "ALTER TABLE account\n"
        "  ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
        "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
    )
    later_cases = [
        ("validate", "ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n", 0),
        ("validate-qualified", "ALTER TABLE public.account VALIDATE CONSTRAINT account_status_check;\n", 0),
        (
            "validate-in-do",
            "DO $$ BEGIN ALTER TABLE account VALIDATE CONSTRAINT account_status_check; END $$;\n",
            0,
        ),
        ("drop-constraint", "ALTER TABLE account DROP CONSTRAINT IF EXISTS account_status_check;\n", 0),
        ("drop-column", "ALTER TABLE account DROP COLUMN IF EXISTS status;\n", 0),
        ("drop-table", "DROP TABLE IF EXISTS other, account;\n", 0),
        (
            "drop-table-in-do",
            "DO $$ BEGIN IF TRUE THEN DROP TABLE IF EXISTS account; END IF; END $$;\n",
            0,
        ),
        (
            "rename-table-then-validate",
            (
                "ALTER TABLE account RENAME TO customer;\n"
                "ALTER TABLE customer VALIDATE CONSTRAINT account_status_check;\n"
            ),
            0,
        ),
        (
            "rename-constraint-then-validate",
            (
                "ALTER TABLE account RENAME CONSTRAINT account_status_check TO customer_status_check;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT customer_status_check;\n"
            ),
            0,
        ),
        (
            "set-schema-then-validate",
            (
                "ALTER TABLE account SET SCHEMA billing;\n"
                "ALTER TABLE billing.account VALIDATE CONSTRAINT account_status_check;\n"
            ),
            0,
        ),
        ("unrelated-table", "ALTER TABLE other VALIDATE CONSTRAINT account_status_check;\n", 1),
        (
            "only-down-section",
            "-- migrate:up\nSELECT 1;\n-- migrate:down\nALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n",
            1,
        ),
        (
            "only-in-function-body",
            (
                "CREATE OR REPLACE FUNCTION validate_later() RETURNS void LANGUAGE plpgsql AS $$\n"
                "BEGIN\n"
                "  PERFORM 1;\n"
                "  ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n"
                "END;\n"
                "$$;\n"
            ),
            1,
        ),
        (
            "commented-set-config-does-not-abstain",
            "-- do not call set_config('search_path', 'other', false)\nALTER TABLE account ADD COLUMN extra TEXT;\n",
            1,
        ),
    ]
    for label, later_sql, expected in later_cases:
        with subtests.test(case=label):
            root = tmp_path / label / "supabase" / "migrations"
            root.mkdir(parents=True)
            first = root / "002_add.sql"
            first.write_text(add_sql, encoding="utf-8")
            (root / "003_later.sql").write_text(later_sql, encoding="utf-8")
            assert len(_check(add_sql, first)) == expected


def test_tracks_quoted_names_and_schema_renames_across_siblings(tmp_path: Path) -> None:
    root = tmp_path / "supabase" / "migrations"
    root.mkdir(parents=True)
    add_sql = (
        'ALTER TABLE billing."Account"\n'
        "  ADD COLUMN \"Status\" TEXT DEFAULT 'open',\n"
        "  ADD CONSTRAINT \"AccountStatusCheck\" CHECK (\"Status\" IN ('open', 'closed')) NOT VALID;\n"
    )
    first = root / "002_add.sql"
    first.write_text(add_sql, encoding="utf-8")
    (root / "003_rename_schema.sql").write_text("ALTER\n  SCHEMA billing RENAME TO finance;\n", encoding="utf-8")
    (root / "004_validate.sql").write_text(
        'ALTER TABLE finance."Account" VALIDATE CONSTRAINT "AccountStatusCheck";\n', encoding="utf-8"
    )
    assert _check(add_sql, first) == []


def test_ignores_later_dump_files_and_earlier_validations(tmp_path: Path) -> None:
    root = tmp_path / "supabase" / "migrations"
    root.mkdir(parents=True)
    (root / "001_earlier.sql").write_text(
        "ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n", encoding="utf-8"
    )
    add_sql = (
        "ALTER TABLE account\n"
        "  ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
        "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
    )
    current = root / "002_add.sql"
    current.write_text(add_sql, encoding="utf-8")
    (root / "schema.sql").write_text(
        "-- PostgreSQL database dump\nDROP TABLE IF EXISTS public.account;\n", encoding="utf-8"
    )
    assert len(_check(add_sql, current)) == 1


def test_excludes_dumps_generated_rollbacks_copy_and_non_postgres(subtests: pytest.Subtests) -> None:
    add_sql = (
        "ALTER TABLE account\n"
        "  ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
        "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
    )
    cases = [
        (Path("db/structure.sql"), add_sql),
        (Path("drizzle/0001_init.sql"), f"--> statement-breakpoint\n{add_sql}"),
        (Path("supabase/migrations/002_add.down.sql"), add_sql),
        (Path("supabase/migrations/down/002_add.sql"), add_sql),
        (Path("sqlite/migrations/002_add.sql"), add_sql),
        (_PATH, f"-- dialect: mysql\n{add_sql}"),
        (_PATH, f"-- +goose Up\nSELECT 1;\n-- +goose Down\n{add_sql}"),
        (_PATH, f"COPY seed FROM STDIN;\nrow;\n{add_sql}\\.\n"),
    ]
    for path, source in cases:
        with subtests.test(path=str(path), prefix=source[:24]):
            assert _check(source, path) == []
