from pathlib import Path

from pydantic import NonNegativeInt
import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.set_not_null_requires_validated_constraint import SetNotNullRequiresValidatedConstraint


_PATH = Path("supabase/migrations/004_require.sql")
_SET = "ALTER TABLE account ALTER COLUMN email SET NOT NULL;\n"


def _count(source: str, path: Path = _PATH) -> NonNegativeInt:
    return len(SetNotNullRequiresValidatedConstraint().check(path, source))


def test_documented_examples() -> None:
    verify_native_rule(SetNotNullRequiresValidatedConstraint, analyze)


def test_reports_the_action_that_scans() -> None:
    source = "ALTER TABLE account\n  ALTER COLUMN name DROP DEFAULT,\n  ALTER COLUMN email SET NOT NULL;\n"
    [finding] = SetNotNullRequiresValidatedConstraint().check(_PATH, source)
    assert (finding.code, finding.severity, finding.line, finding.col) == ("SARJ150", DefaultLevel.WARNING, 3, 3)
    assert "scans all of `account`" in finding.message
    assert "`CHECK (email IS NOT NULL) NOT VALID`" in finding.message


def test_points_to_add_column_when_the_same_migration_adds_a_default() -> None:
    source = "ALTER TABLE account ADD COLUMN email TEXT DEFAULT 'none';\n" + _SET
    [finding] = SetNotNullRequiresValidatedConstraint().check(_PATH, source)
    assert "next to the DEFAULT in ADD COLUMN" in finding.message


def test_reports_scans_of_existing_tables(subtests: pytest.Subtests) -> None:
    for source in [
        "ALTER TABLE IF EXISTS ONLY public.account ALTER email SET NOT NULL;",
        'ALTER TABLE "account" ALTER COLUMN "email" SET NOT NULL;',
        "DO $$ BEGIN IF TRUE THEN ALTER TABLE account ALTER COLUMN email SET NOT NULL; END IF; END $$;",
        "ALTER TABLE account ADD CONSTRAINT email_present NOT NULL email;",
        "ALTER TABLE account ADD NOT NULL email;",
        "ALTER TABLE account ADD COLUMN email TEXT;\nUPDATE public.account SET email = name;\n" + _SET,
        "CREATE TABLE other (id BIGINT);\n" + _SET,
        "-- migrate:up\n" + _SET + "-- migrate:down\nSELECT 1;\n",
    ]:
        with subtests.test(source=source):
            assert _count(source) == 1


def test_reports_when_the_constraint_proves_nothing(subtests: pytest.Subtests) -> None:
    for constraint in [
        "CHECK (email IS NOT NULL) NOT VALID",
        "CHECK (email IS NOT NULL OR name IS NOT NULL)",
        "CHECK (email IS NOT NULL AND id > 0 OR name IS NOT NULL)",
        "CHECK (name IS NOT NULL)",
        "CHECK (length(email) > 0)",
        "CHECK (email IS NOT NULL) NOT ENFORCED",
        "NOT NULL email NOT VALID",
    ]:
        with subtests.test(constraint=constraint):
            assert _count(f"ALTER TABLE account ADD CONSTRAINT present {constraint};\n" + _SET) == 1


def test_accepts_a_constraint_validated_first(subtests: pytest.Subtests) -> None:
    for constraint in [
        "CHECK (email IS NOT NULL)",
        "CHECK ((id > 0) AND (account.email IS NOT NULL)) NOT VALID",
        "NOT NULL email NO INHERIT NOT VALID",
    ]:
        with subtests.test(constraint=constraint):
            validated = f"ALTER TABLE account ADD CONSTRAINT present {constraint};\nALTER TABLE account VALIDATE CONSTRAINT present;\n"
            assert _count(validated + _SET) == 0
            assert _count(validated + "ALTER TABLE account DROP CONSTRAINT IF EXISTS present;\n" + _SET) == 1


def test_accepts_changes_that_scan_nothing(subtests: pytest.Subtests) -> None:
    for source in [
        "CREATE TABLE account (email TEXT);\n" + _SET,
        "CREATE TABLE IF NOT EXISTS public.account (email TEXT);\n" + _SET,
        "CREATE TABLE next (LIKE account);\nALTER TABLE next RENAME TO account;\n" + _SET,
        "ALTER TABLE account ADD COLUMN email TEXT;\n" + _SET,
        "ALTER TABLE account ADD COLUMN IF NOT EXISTS email TEXT;\nUPDATE other SET name = 'x';\n" + _SET,
        "ALTER TABLE account ADD CONSTRAINT present NOT NULL email NOT VALID;",
        "ALTER TABLE account ALTER COLUMN email DROP NOT NULL;",
        "ALTER TABLE account ADD COLUMN email TEXT NOT NULL DEFAULT 'none';",
        "-- migrate:up\nSELECT 1;\n-- migrate:down\n" + _SET,
        "-- " + _SET,
    ]:
        with subtests.test(source=source):
            assert _count(source) == 0


def test_ignores_rollbacks_and_other_databases() -> None:
    assert _count(_SET, Path("supabase/migrations/004_require.down.sql")) == 0
    assert _count("-- dialect: mysql\n" + _SET) == 0


def test_reads_validation_from_earlier_migrations_only(tmp_path: Path) -> None:
    root = tmp_path / "supabase" / "migrations"
    root.mkdir(parents=True)
    (root / "002_add.sql").write_text("ALTER TABLE account ADD CHECK (email IS NOT NULL) NOT VALID;\n")
    later = root / "009_validate.sql"
    later.write_text("ALTER TABLE account VALIDATE CONSTRAINT account_email_check;\n")
    current = root / "004_require.sql"
    current.write_text(_SET)
    assert _count(_SET, current) == 1
    later.rename(root / "003_validate.sql")
    assert _count(_SET, current) == 0
