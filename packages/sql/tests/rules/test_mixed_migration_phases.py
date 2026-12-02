from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.mixed_migration_phases import MixedMigrationPhases


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic


MIGRATION = Path("db/migrations/004_transition.sql")
ATOMICITY_DIRECTIVE = (
    "-- sarj-migration-atomicity: lock=exclusive DDL lock bounded by 5 seconds; "
    "runtime=production rehearsal completed in 30 seconds; "
    "rollback=restore the previous column from snapshot OPS-812; "
    "postcondition=SELECT count(*) of null normalized values returns zero\n"
)
MIXED_PHASES = (
    "ALTER TABLE credential ADD COLUMN token TEXT;\n"
    "UPDATE credential SET token = legacy_token;\n"
    "ALTER TABLE credential DROP COLUMN legacy_token;\n"
)


def _check(source: str, path: Path = MIGRATION) -> list[Diagnostic]:
    return MixedMigrationPhases().check(path, source)


def test_reports_backfill_followed_by_contract() -> None:
    source = """
ALTER TABLE credential ADD COLUMN token TEXT;
UPDATE credential SET token = legacy_token;
ALTER TABLE credential DROP COLUMN legacy_token;
"""
    [finding] = _check(source)
    assert finding.line == 4
    assert "BACKFILL" in finding.message
    assert "CONTRACT" in finding.message


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_complete_atomicity_comment_cannot_waive_phase_review(newline: str) -> None:
    assert len(_check((ATOMICITY_DIRECTIVE + MIXED_PHASES).replace("\n", newline))) == 1


def test_reports_third_substantive_phase_once() -> None:
    source = """
ALTER TABLE account ADD COLUMN normalized TEXT;
UPDATE account SET normalized = lower(name);
ALTER TABLE account VALIDATE CONSTRAINT account_normalized_check;
"""
    assert len(_check(source)) == 1


def test_folds_fresh_table_seed_indexes_and_constraints_into_expand() -> None:
    source = """
CREATE TABLE status (id UUID PRIMARY KEY, name TEXT NOT NULL);
INSERT INTO status VALUES ('00000000-0000-0000-0000-000000000001', 'ready');
CREATE INDEX status_name_idx ON status(name);
ALTER TABLE status ADD CONSTRAINT status_name_unique UNIQUE(name);
"""
    assert _check(source) == []


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_ignores_down_section(newline: str) -> None:
    source = """
-- migrate:up
ALTER TABLE account ADD COLUMN normalized TEXT;
-- migrate:down
UPDATE account SET name = normalized;
ALTER TABLE account DROP COLUMN normalized;
"""
    assert _check(source.replace("\n", newline)) == []


def test_ignores_keywords_in_comments_literals_and_dollar_bodies() -> None:
    source = """
CREATE TABLE note (body TEXT);
COMMENT ON TABLE note IS 'UPDATE old SET value = 1; DROP TABLE old';
DO $$ BEGIN UPDATE old SET value = 1; DROP TABLE old; END $$;
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "path",
    [
        pytest.param(Path("queries/report.sql"), id="query-directory"),
        pytest.param(Path("tests/migrations/004.sql"), id="test-migration"),
        pytest.param(Path("schema.sql"), id="schema-file"),
    ],
)
def test_excludes_non_production_migration_sources(path: Path) -> None:
    source = "UPDATE account SET name = normalized; ALTER TABLE account DROP COLUMN normalized;"
    assert _check(source, path) == []


def test_clickhouse_exchange_is_contract() -> None:
    source = """-- dialect: clickhouse
INSERT INTO audit_new SELECT * FROM audit;
EXCHANGE TABLES audit AND audit_new;
"""
    [finding] = _check(source, Path("clickhouse/migrations/004.sql"))
    assert "CONTRACT" in finding.message


def test_quoted_tables_preserve_mixed_phase_detection() -> None:
    assert len(_check(MIXED_PHASES.replace("credential", '"credential"'))) == 1


def test_quoted_lowercase_fresh_table_matches_unquoted_seed() -> None:
    assert (
        _check(
            'CREATE TABLE "status" (id INT); INSERT INTO status VALUES (1); ALTER TABLE "status" ADD COLUMN note TEXT;'
        )
        == []
    )


def test_quoted_case_sensitive_fresh_table_is_not_a_different_seed_target() -> None:
    source = 'CREATE TABLE "Status" (id INT); INSERT INTO status VALUES (1); ALTER TABLE status DROP COLUMN old;'
    assert len(_check(source)) == 1


def test_quoted_contract_keyword_does_not_change_phase() -> None:
    assert _check('ALTER TABLE "credential" ADD COLUMN "DROP old" TEXT; CREATE TABLE helper (id INT);') == []


@pytest.mark.parametrize("separator", ["\n", "\t", "  ", "\r\n"])
def test_keyword_whitespace_preserves_mixed_phase_findings(separator: str) -> None:
    source = MIXED_PHASES.replace(" ", separator)
    assert len(_check(source)) == 1


@pytest.mark.parametrize("separator", ["\n", "\t", "  ", "\r\n"])
def test_conditional_table_creation_does_not_claim_existing_table_is_fresh(separator: str) -> None:
    source = (
        'CREATE TABLE IF NOT EXISTS "status" (id INT);\nINSERT INTO "status" VALUES (1);\nDROP TABLE "legacy_status";\n'
    ).replace(" ", separator)
    assert len(_check(source)) == 1


@pytest.mark.parametrize("separator", ["\n", "\t", "  ", "\r\n"])
def test_multiline_constraint_enforcement_remains_a_distinct_phase(separator: str) -> None:
    source = (
        'ALTER TABLE "account" ADD COLUMN normalized TEXT;\n'
        'UPDATE "account" SET normalized = name;\n'
        'ALTER TABLE "account" ADD CONSTRAINT normalized_unique UNIQUE (normalized);\n'
    ).replace(" ", separator)
    assert len(_check(source)) == 1


def test_reports_backfill_and_contract_for_quoted_identifiers() -> None:
    source = (
        'ALTER TABLE "credential" ADD COLUMN "token" TEXT;\n'
        'UPDATE "credential" SET "token" = "legacy_token";\n'
        'ALTER TABLE "credential" DROP COLUMN "legacy_token";\n'
    )
    [finding] = _check(source)
    assert finding.line == 3


def test_quoted_fresh_table_keeps_seed_and_constraints_in_expand() -> None:
    source = (
        'CREATE TABLE "status" (id UUID PRIMARY KEY, name TEXT);\n'
        "INSERT INTO \"status\" VALUES ('value', 'ready');\n"
        'ALTER TABLE "status" ADD COLUMN "drop" TEXT;\n'
    )
    assert _check(source) == []


def test_quoted_table_case_and_quoted_clause_words_preserve_distinct_phases() -> None:
    distinct_table = (
        'CREATE TABLE "Status" (id UUID PRIMARY KEY);\n'
        'UPDATE "status" SET value = 1;\n'
        'ALTER TABLE "status" DROP COLUMN legacy;\n'
    )
    assert len(_check(distinct_table)) == 1
    assert _check('UPDATE "status" SET value = 1;\nALTER TABLE "status" ADD COLUMN "drop" TEXT;\n') == []


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_dollar_body_section_markers_do_not_hide_forward_phases(newline: str) -> None:
    source = "DO $body$\nBEGIN\n-- migrate:down\nPERFORM 1;\nEND;\n$body$;\n" + MIXED_PHASES
    [finding] = _check(source.replace("\n", newline))
    assert finding.line == 9


@pytest.mark.parametrize(
    ("section", "update"),
    [
        ("-- migrate:up", "UPDATE public.account SET normalized = LOWER(name) WHERE normalized IS NULL;"),
        ("-- migrate:up transaction:false", "UPDATE public.account SET normalized = LOWER(name);"),
        ("-- migrate:up", 'UPDATE "public".account AS a SET normalized = LOWER(name) WHERE (a.normalized IS NULL);'),
    ],
    ids=("existing-rows", "implicit-dbmate-batch", "qualified-alias"),
)
def test_reports_backfill_under_dbmate_schema_lock(section: str, update: str) -> None:
    source = f"{section}\nALTER TABLE public.account ADD COLUMN IF NOT EXISTS normalized TEXT;\n{update}\n"
    [finding] = _check(source)
    assert finding.line == 3
    assert finding.code == "SARJ119"
    assert "ACCESS EXCLUSIVE" in finding.message


@pytest.mark.parametrize(
    ("ddl", "update"),
    [
        ("ALTER TABLE account ADD COLUMN normalized TEXT;", ""),
        ("", "UPDATE account SET normalized = LOWER(name) WHERE id >= 5 AND id < 10;"),
        (
            "ALTER TABLE account ADD COLUMN normalized TEXT;",
            "UPDATE account SET normalized = LOWER(name) WHERE id = 1 AND normalized IS NULL;",
        ),
        (
            "ALTER TABLE archive.account ADD COLUMN normalized TEXT;",
            "UPDATE public.account SET normalized = LOWER(name);",
        ),
        ('ALTER TABLE "Account" ADD COLUMN normalized TEXT;', "UPDATE account SET normalized = LOWER(name);"),
        (
            "CREATE TABLE account (name TEXT); ALTER TABLE account ADD COLUMN normalized TEXT;",
            "UPDATE account SET normalized = LOWER(name);",
        ),
        (
            "ALTER TABLE account ADD COLUMN normalized TEXT DEFAULT 'unknown';",
            "UPDATE account SET normalized = LOWER(name) WHERE normalized IS NULL;",
        ),
        (
            "ALTER TABLE account ADD COLUMN normalized TEXT; COMMIT;",
            "UPDATE account SET normalized = LOWER(name);",
        ),
        (
            "ALTER TABLE account ADD COLUMN normalized TEXT;\n-- migrate:down",
            "UPDATE account SET normalized = LOWER(name);",
        ),
        (
            "ALTER TABLE account ADD COLUMN normalized TEXT;",
            "UPDATE account SET normalized = source.name FROM source WHERE account.id = source.id;",
        ),
        ("ALTER TABLE account ADD COLUMN;", "UPDATE account SET normalized = LOWER(name);"),
    ],
    ids=(
        "metadata-only",
        "separate-backfill",
        "targeted-update",
        "other-schema",
        "other-quoted-table",
        "fresh-table",
        "non-null-default",
        "commit-boundary",
        "down-section",
        "joined-update",
        "malformed-ddl",
    ),
)
def test_lock_check_requires_a_same_transaction_existing_table_backfill(ddl: str, update: str) -> None:
    assert _check(f"-- migrate:up transaction:false\n{ddl}\n{update}\n") == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "ALTER TABLE account ADD COLUMN normalized TEXT; UPDATE account SET normalized = name;", id="unmarked"
        ),
        pytest.param(
            "-- dialect: sqlite\n-- migrate:up\n"
            "ALTER TABLE account ADD COLUMN normalized TEXT; UPDATE account SET normalized = name;",
            id="sqlite",
        ),
    ],
)
def test_lock_check_requires_postgresql_dbmate_execution(source: str) -> None:
    assert _check(source) == []
