from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rule_base import is_suppressed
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
ADD_CHECK = "ALTER TABLE account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) NOT VALID;"
VALIDATE_CHECK = "ALTER TABLE account VALIDATE CONSTRAINT positive_limit;"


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


def test_keyword_whitespace_preserves_mixed_phase_findings(subtests: pytest.Subtests) -> None:
    for separator in ["\n", "\t", "  ", "\r\n"]:
        with subtests.test(separator=separator):
            source = MIXED_PHASES.replace(" ", separator)
            assert len(_check(source)) == 1


def test_conditional_table_creation_does_not_claim_existing_table_is_fresh(subtests: pytest.Subtests) -> None:
    for separator in ["\n", "\t", "  ", "\r\n"]:
        with subtests.test(separator=separator):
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


def test_lock_check_requires_a_same_transaction_existing_table_backfill(subtests: pytest.Subtests) -> None:
    for case, ddl, update in [
        ("metadata-only", "ALTER TABLE account ADD COLUMN normalized TEXT;", ""),
        ("separate-backfill", "", "UPDATE account SET normalized = LOWER(name) WHERE id >= 5 AND id < 10;"),
        (
            "targeted-update",
            "ALTER TABLE account ADD COLUMN normalized TEXT;",
            "UPDATE account SET normalized = LOWER(name) WHERE id = 1 AND normalized IS NULL;",
        ),
        (
            "other-schema",
            "ALTER TABLE archive.account ADD COLUMN normalized TEXT;",
            "UPDATE public.account SET normalized = LOWER(name);",
        ),
        (
            "other-quoted-table",
            'ALTER TABLE "Account" ADD COLUMN normalized TEXT;',
            "UPDATE account SET normalized = LOWER(name);",
        ),
        (
            "fresh-table",
            "CREATE TABLE account (name TEXT); ALTER TABLE account ADD COLUMN normalized TEXT;",
            "UPDATE account SET normalized = LOWER(name);",
        ),
        (
            "non-null-default",
            "ALTER TABLE account ADD COLUMN normalized TEXT DEFAULT 'unknown';",
            "UPDATE account SET normalized = LOWER(name) WHERE normalized IS NULL;",
        ),
        (
            "commit-boundary",
            "ALTER TABLE account ADD COLUMN normalized TEXT; COMMIT;",
            "UPDATE account SET normalized = LOWER(name);",
        ),
        (
            "down-section",
            "ALTER TABLE account ADD COLUMN normalized TEXT;\n-- migrate:down",
            "UPDATE account SET normalized = LOWER(name);",
        ),
        (
            "joined-update",
            "ALTER TABLE account ADD COLUMN normalized TEXT;",
            "UPDATE account SET normalized = source.name FROM source WHERE account.id = source.id;",
        ),
        ("malformed-ddl", "ALTER TABLE account ADD COLUMN;", "UPDATE account SET normalized = LOWER(name);"),
    ]:
        with subtests.test(case):
            assert _check(f"-- migrate:up transaction:false\n{ddl}\n{update}\n") == []


@pytest.mark.parametrize("option", ["", " transaction:false"])
def test_reports_adjacent_check_validation_under_dbmate_schema_lock(option: str) -> None:
    source = (
        f"-- migrate:up{option}\n"
        "SET LOCAL lock_timeout = '5s';\n"
        "SET LOCAL statement_timeout = '60s';\n"
        "ALTER TABLE account ADD COLUMN IF NOT EXISTS spending_limit INTEGER;\n"
        f"{ADD_CHECK} {VALIDATE_CHECK}\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.col, finding.code) == (
        5,
        source.splitlines()[4].index("VALIDATE CONSTRAINT") + 1,
        "SARJ119",
    )
    assert "ACCESS EXCLUSIVE" in finding.message


def test_matches_one_check_added_with_other_actions_and_decodes_quoted_names() -> None:
    source = """\
-- migrate:up
ALTER TABLE "billing;v1".Account
  ADD COLUMN spending_limit INTEGER,
  DROP CONSTRAINT IF EXISTS "Limit""Check",
  ADD CONSTRAINT "Limit""Check" CHECK (COALESCE(spending_limit, 1) > 0) NO INHERIT NOT /* deferred */ VALID;
ALTER TABLE "billing;v1"."account" VALIDATE /* scanner */ CONSTRAINT "Limit""Check";
"""
    [finding] = _check(source)
    assert finding.line == 6
    assert "ACCESS EXCLUSIVE" in finding.message


def test_adjacent_check_validation_does_not_cross_transaction_or_dbmate_sections(subtests: pytest.Subtests) -> None:
    for boundary in ["COMMIT;", "END;", "ROLLBACK;", "ABORT;", "-- migrate:down", "-- migrate:up"]:
        with subtests.test(boundary=boundary):
            assert _check(f"-- migrate:up transaction:false\n{ADD_CHECK}\n{boundary}\n{VALIDATE_CHECK}") == []


def test_check_validation_requires_same_relation_and_named_deferred_check(subtests: pytest.Subtests) -> None:
    for case, add, validate in [
        (
            "different-schema",
            ADD_CHECK.replace("account", "archive.account"),
            VALIDATE_CHECK.replace("account", "public.account"),
        ),
        ("quoted-case-sensitive-name", ADD_CHECK.replace("positive_limit", '"Positive_Limit"'), VALIDATE_CHECK),
        ("different-name", ADD_CHECK, VALIDATE_CHECK.replace("positive_limit", "another_limit")),
        ("qualified-constraint-name", ADD_CHECK, VALIDATE_CHECK.replace("positive_limit", "public.positive_limit")),
        ("not-valid-in-literal", ADD_CHECK.replace(") NOT VALID", " AND note = 'NOT VALID')"), VALIDATE_CHECK),
        ("quoted-keyword", ADD_CHECK.replace("NOT VALID", '"NOT" VALID'), VALIDATE_CHECK),
        ("literal-in-suffix", ADD_CHECK.replace("NOT VALID", "NOT 'comment' VALID"), VALIDATE_CHECK),
        ("empty-check", ADD_CHECK.replace("spending_limit > 0", ""), VALIDATE_CHECK),
        ("invalid-check-expression", ADD_CHECK.replace("spending_limit > 0", ">"), VALIDATE_CHECK),
        ("unclosed-check", ADD_CHECK.replace(") NOT VALID", " NOT VALID"), VALIDATE_CHECK),
        ("extra-validation-argument", ADD_CHECK, VALIDATE_CHECK.replace(";", " 'invalid';")),
    ]:
        with subtests.test(case):
            assert _check(f"-- migrate:up\n{add}\n{validate}") == []


def test_check_validation_requires_existing_table_and_executable_dbmate_pair(subtests: pytest.Subtests) -> None:
    for source in [
        f"{ADD_CHECK}\n{VALIDATE_CHECK}",
        f"-- +goose Up\n{ADD_CHECK}\n{VALIDATE_CHECK}",
        f"-- dialect: mysql\n-- migrate:up\n{ADD_CHECK}\n{VALIDATE_CHECK}",
        f"-- migrate:up\nCREATE TABLE account (spending_limit int);\n{ADD_CHECK}\n{VALIDATE_CHECK}",
        (
            "-- migrate:up\nCREATE TABLE account (spending_limit int);\n"
            f"SAVEPOINT retained; ROLLBACK TO retained;\n{ADD_CHECK}\n{VALIDATE_CHECK}"
        ),
        f"-- migrate:up\nDO $$ BEGIN {ADD_CHECK} {VALIDATE_CHECK} END $$;",
        f"-- migrate:up\nCREATE PROCEDURE rollout() LANGUAGE SQL BEGIN ATOMIC SELECT 1; {ADD_CHECK} {VALIDATE_CHECK} END;",
        f"-- migrate:up\n/* {ADD_CHECK} {VALIDATE_CHECK} */ SELECT 1;",
        f"-- migrate:up\nSELECT '{ADD_CHECK} {VALIDATE_CHECK}';",
        f"-- migrate:up\nCOPY notes FROM STDIN;\n{ADD_CHECK}\n{VALIDATE_CHECK}\n\\.\nSELECT 1;",
        f"-- migrate:up\n{ADD_CHECK}\n",
        f"-- migrate:up\n{VALIDATE_CHECK}\n",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_existing_phase_warning_takes_precedence_over_adjacent_check_validation() -> None:
    source = (
        "-- migrate:up\n"
        "ALTER TABLE account ADD COLUMN spending_limit integer;\n"
        "ALTER TABLE account DROP COLUMN legacy_limit;\n"
        f"{ADD_CHECK}\n{VALIDATE_CHECK}\n"
    )
    [finding] = _check(source)
    assert "mixes deployment phases" in finding.message


def test_sarj119_suppression_applies_on_the_check_validation_line() -> None:
    source = f"-- migrate:up\n{ADD_CHECK}\n{VALIDATE_CHECK} -- sarj-noqa: SARJ119 — rehearsal bounds the scan.\n"
    [finding] = _check(source)
    assert is_suppressed(source, finding.line, finding.code)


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


REWRITE = "UPDATE account SET status = 'open';"
SWAPPED_CHECK = "DROP CONSTRAINT IF EXISTS account_status_check"
WIDER_CHECK = "ADD CONSTRAINT account_status_check CHECK (status IN ('open', 'closed')) NOT VALID"


@pytest.mark.parametrize(
    "swap",
    [
        pytest.param(f"ALTER TABLE account {SWAPPED_CHECK}, {WIDER_CHECK};", id="one-statement"),
        pytest.param(f"ALTER TABLE account {WIDER_CHECK}, {SWAPPED_CHECK};", id="added-first"),
        pytest.param(f"ALTER TABLE account {SWAPPED_CHECK}; ALTER TABLE account {WIDER_CHECK};", id="two-statements"),
        pytest.param(
            f'ALTER TABLE "account" DROP CONSTRAINT "account_status_check" RESTRICT; ALTER TABLE account {WIDER_CHECK};',
            id="quoted",
        ),
        pytest.param(
            "ALTER TABLE account DROP CONSTRAINT owner_fk, "
            "ADD CONSTRAINT owner_fk FOREIGN KEY (owner_id) REFERENCES owner (id) ON DELETE CASCADE NOT VALID;",
            id="foreign-key",
        ),
    ],
)
def test_constraint_swap_is_not_a_contract_phase(swap: str) -> None:
    source = (
        "-- migrate:up transaction:false\nBEGIN;\n"
        f"{swap}\nALTER TABLE account ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ;\nCOMMIT;\n"
        "ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n"
    )
    assert _check(source) == []


def test_dropped_constraint_without_a_swap_stays_a_contract_phase(subtests: pytest.Subtests) -> None:
    for case, contract in [
        ("never-added-back", f"ALTER TABLE account {SWAPPED_CHECK};"),
        ("other-table", f"ALTER TABLE account {SWAPPED_CHECK}; ALTER TABLE archive {WIDER_CHECK};"),
        ("other-name", f"ALTER TABLE account {SWAPPED_CHECK}, {WIDER_CHECK.replace('account_status', 'state')};"),
        ("dropped-last", f"ALTER TABLE account {WIDER_CHECK}; ALTER TABLE account {SWAPPED_CHECK};"),
        ("other-transaction", f"ALTER TABLE account {SWAPPED_CHECK}; COMMIT; ALTER TABLE account {WIDER_CHECK};"),
        ("rewrite-between", f"ALTER TABLE account {SWAPPED_CHECK}; {REWRITE} ALTER TABLE account {WIDER_CHECK};"),
        ("cascade", f"ALTER TABLE account {SWAPPED_CHECK} CASCADE, {WIDER_CHECK};"),
        ("dropped-column", f"ALTER TABLE account {SWAPPED_CHECK}, {WIDER_CHECK}, DROP COLUMN legacy;"),
        (
            "unique-key",
            "ALTER TABLE account DROP CONSTRAINT account_key, ADD CONSTRAINT account_key UNIQUE (tenant_id, name);",
        ),
    ]:
        with subtests.test(case):
            [finding] = _check(f"{REWRITE}\n{contract}\n")
            assert "CONTRACT" in finding.message


def test_only_narrowing_column_actions_are_contract(subtests: pytest.Subtests) -> None:
    for action, contracts in [
        ("ADD COLUMN type TEXT", False),
        ("ADD COLUMN kind TEXT CHECK (type <> kind)", False),
        ("ALTER COLUMN type SET DEFAULT 'person'", False),
        ("ALTER COLUMN name DROP NOT NULL", False),
        ("ALTER COLUMN name DROP DEFAULT", True),
        ("ALTER COLUMN name TYPE VARCHAR(20)", True),
        ("ALTER name SET DATA TYPE VARCHAR(20)", True),
        ('ALTER COLUMN "name" TYPE VARCHAR(20)', True),
        ("ALTER COLUMN type TYPE VARCHAR(20)", True),
    ]:
        with subtests.test(action=action, contracts=contracts):
            source = f"{REWRITE}\nALTER TABLE account {action};\n"
            assert len(_check(source)) == contracts


def test_reports_check_validation_after_several_tables_are_altered() -> None:
    source = (
        f"-- migrate:up\n{ADD_CHECK}\n"
        "ALTER TABLE ledger ADD CONSTRAINT positive_total CHECK (total > 0) NOT VALID;\n"
        f"{VALIDATE_CHECK}\n"
        "ALTER TABLE ledger VALIDATE CONSTRAINT positive_total;\n"
    )
    [finding] = _check(source)
    assert finding.line == 4
    assert "ACCESS EXCLUSIVE" in finding.message
    assert _check(source.replace(VALIDATE_CHECK, f"COMMIT;\n{VALIDATE_CHECK}")) == []


def test_idempotent_constraint_drop_adds_no_phase() -> None:
    source = (
        "UPDATE account SET status = 'open';\n"
        "ALTER TABLE account DROP CONSTRAINT IF EXISTS account_status_check RESTRICT;\n"
        "ALTER TABLE account ADD CONSTRAINT account_status_check CHECK (status IN ('open', 'closed'));\n"
    )
    assert _check(source) == []


def test_reports_foreign_key_and_not_null_validation_in_same_transaction(subtests: pytest.Subtests) -> None:
    cases = [
        (
            "fk-basic",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile (id) NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
            "SHARE ROW EXCLUSIVE",
        ),
        (
            "fk-clauses",
            (
                "-- migrate:up\n"
                "ALTER TABLE public.account ADD CONSTRAINT account_profile_fk "
                "FOREIGN KEY (organization_id, profile_id) REFERENCES public.profile (organization_id, id) "
                "MATCH SIMPLE ON DELETE SET NULL (profile_id) DEFERRABLE INITIALLY DEFERRED NOT VALID;\n"
                "ALTER TABLE public.account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
            "SHARE ROW EXCLUSIVE",
        ),
        (
            "not-null-pg18",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_limit_nn NOT NULL spending_limit NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_limit_nn;\n"
            ),
            "ACCESS EXCLUSIVE",
        ),
        (
            "not-null-no-inherit",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_limit_nn NOT NULL spending_limit NO INHERIT NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_limit_nn;\n"
            ),
            "ACCESS EXCLUSIVE",
        ),
        (
            "intervening-statement",
            f"-- migrate:up\n{ADD_CHECK}\nSELECT 1;\n{VALIDATE_CHECK}\n",
            "ACCESS EXCLUSIVE",
        ),
        (
            "multi-action-same-statement",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) NOT VALID, "
                "VALIDATE CONSTRAINT positive_limit;\n"
            ),
            "ACCESS EXCLUSIVE",
        ),
        (
            "explicit-begin-in-tx-false",
            (
                "-- migrate:up transaction:false\nBEGIN;\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile (id) NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\nCOMMIT;\n"
            ),
            "SHARE ROW EXCLUSIVE",
        ),
        (
            "fk-inline-comment",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN /* c */ KEY (profile_id) REFERENCES profile (id) NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
            "SHARE ROW EXCLUSIVE",
        ),
        (
            "fk-implicit-pk",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
            "SHARE ROW EXCLUSIVE",
        ),
        (
            "check-not-valid-before-no-inherit",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) NOT VALID NO INHERIT;\n"
                f"{VALIDATE_CHECK}\n"
            ),
            "ACCESS EXCLUSIVE",
        ),
        (
            "check-enforced-not-valid",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) ENFORCED NOT VALID;\n"
                f"{VALIDATE_CHECK}\n"
            ),
            "ACCESS EXCLUSIVE",
        ),
        (
            "rollback-work-to-savepoint",
            (f"-- migrate:up\n{ADD_CHECK}\nSAVEPOINT s; ROLLBACK WORK TO SAVEPOINT s;\n{VALIDATE_CHECK}\n"),
            "ACCESS EXCLUSIVE",
        ),
        (
            "set-schema-existing-table",
            (
                "-- migrate:up\n"
                "ALTER TABLE public.account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) NOT VALID;\n"
                "ALTER TABLE public.account SET SCHEMA archive;\n"
                "ALTER TABLE archive.account VALIDATE CONSTRAINT positive_limit;\n"
            ),
            "ACCESS EXCLUSIVE",
        ),
    ]
    for case_id, source, expected_lock in cases:
        with subtests.test(case=case_id):
            [finding] = _check(source)
            assert finding.code == "SARJ119"
            assert expected_lock in finding.message


def test_same_tx_validation_near_misses_stay_silent(subtests: pytest.Subtests) -> None:
    cases = [
        (
            "fk-committed-between",
            (
                "-- migrate:up transaction:false\nBEGIN;\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile (id) NOT VALID;\n"
                "COMMIT;\nBEGIN;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\nCOMMIT;\n"
            ),
        ),
        (
            "not-null-committed-between",
            (
                "-- migrate:up transaction:false\nBEGIN;\n"
                "ALTER TABLE account ADD CONSTRAINT account_limit_nn NOT NULL spending_limit NOT VALID;\n"
                "COMMIT;\nALTER TABLE account VALIDATE CONSTRAINT account_limit_nn;\n"
            ),
        ),
        (
            "fk-not-enforced",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk "
                "FOREIGN KEY (profile_id) REFERENCES profile (id) NOT ENFORCED NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
        ),
        (
            "fk-fresh-table",
            (
                "-- migrate:up\n"
                "CREATE TABLE account (id UUID PRIMARY KEY, profile_id UUID);\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile (id) NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
        ),
        (
            "fk-garbage-tail",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk "
                "FOREIGN KEY (profile_id) REFERENCES profile (id) NOT 'comment' VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
        ),
        (
            "fresh-table-renamed",
            (
                "-- migrate:up\n"
                "CREATE TABLE staging (spending_limit INTEGER);\n"
                "ALTER TABLE staging RENAME TO account;\n"
                f"{ADD_CHECK}\n{VALIDATE_CHECK}\n"
            ),
        ),
        (
            "fresh-table-set-schema",
            (
                "-- migrate:up\n"
                "CREATE TABLE public.account (spending_limit INTEGER);\n"
                "ALTER TABLE public.account SET SCHEMA archive;\n"
                "ALTER TABLE archive.account ADD CONSTRAINT positive_limit CHECK (spending_limit > 0) NOT VALID;\n"
                "ALTER TABLE archive.account VALIDATE CONSTRAINT positive_limit;\n"
            ),
        ),
        (
            "dropped-then-replaced-not-enforced",
            (
                "-- migrate:up\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile (id) NOT VALID;\n"
                "ALTER TABLE account DROP CONSTRAINT account_profile_fk;\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile (id) NOT ENFORCED NOT VALID;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
        ),
        (
            "end-work-and-commit-transaction",
            (
                "-- migrate:up transaction:false\n"
                f"{ADD_CHECK}\nEND WORK;\n{VALIDATE_CHECK}\n"
                "ALTER TABLE account ADD CONSTRAINT account_profile_fk FOREIGN KEY (profile_id) REFERENCES profile (id) NOT VALID;\n"
                "COMMIT TRANSACTION;\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_profile_fk;\n"
            ),
        ),
    ]
    for case_id, source in cases:
        with subtests.test(case=case_id):
            assert _check(source) == []
