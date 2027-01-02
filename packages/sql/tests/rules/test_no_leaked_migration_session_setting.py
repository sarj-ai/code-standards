from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_leaked_migration_session_setting import NoLeakedMigrationSessionSetting


if TYPE_CHECKING:
    import pytest


@dataclass(frozen=True, slots=True)
class _ExpectedLeak:
    line: int
    setting: str


@dataclass(frozen=True, slots=True)
class _LeakCase:
    name: str
    path: Path
    source: str
    expected: tuple[_ExpectedLeak, ...]


@dataclass(frozen=True, slots=True)
class _SafeCase:
    name: str
    path: Path
    source: str


_RULE = NoLeakedMigrationSessionSetting()
_MIGRATION = Path("db/migrations/20260101000001_example.sql")


def test_documented_examples() -> None:
    verify_native_rule(NoLeakedMigrationSessionSetting, analyze)


def test_flags_unreset_session_settings(subtests: pytest.Subtests) -> None:
    cases: tuple[_LeakCase, ...] = (
        _LeakCase(
            name="transactional-set-timeouts",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET lock_timeout = '1s';\n"
                "SET statement_timeout = '5s';\n"
                "ALTER TABLE account ADD COLUMN label TEXT;\n"
                "-- migrate:down\n"
                "ALTER TABLE account DROP COLUMN label;\n"
            ),
            expected=(_ExpectedLeak(2, "lock_timeout"), _ExpectedLeak(3, "statement_timeout")),
        ),
        _LeakCase(
            name="zero-timeouts-in-dbmate-migration-not-exempted-as-dump",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET statement_timeout = 0;\n"
                "SET lock_timeout = 0;\n"
                "UPDATE account SET active = true;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(_ExpectedLeak(2, "statement_timeout"), _ExpectedLeak(3, "lock_timeout")),
        ),
        _LeakCase(
            name="explicit-session-keyword-and-to-syntax",
            path=_MIGRATION,
            source="-- migrate:up\nSET SESSION search_path TO app, public;\nSELECT 1;\n-- migrate:down\nSELECT 1;\n",
            expected=(_ExpectedLeak(2, "search_path"),),
        ),
        _LeakCase(
            name="down-section-leak",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET LOCAL lock_timeout = '1s';\n"
                "ALTER TABLE account ADD COLUMN label TEXT;\n"
                "-- migrate:down\n"
                "SET lock_timeout = '1s';\n"
                "ALTER TABLE account DROP COLUMN label;\n"
            ),
            expected=(_ExpectedLeak(5, "lock_timeout"),),
        ),
        _LeakCase(
            name="nontx-set-before-begin-unreset",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "SET lock_timeout = '5s';\n"
                "BEGIN;\n"
                "CREATE TABLE account (id UUID PRIMARY KEY);\n"
                "COMMIT;\n"
                "-- migrate:down\n"
                "DROP TABLE account;\n"
            ),
            expected=(_ExpectedLeak(2, "lock_timeout"),),
        ),
        _LeakCase(
            name="nontx-set-inside-committed-begin-leaks",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "BEGIN;\n"
                "SET statement_timeout = '0';\n"
                "UPDATE account SET active = true;\n"
                "COMMIT;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(_ExpectedLeak(3, "statement_timeout"),),
        ),
        _LeakCase(
            name="committed-first-tx-survives-second-rolled-back-tx",
            path=Path("supabase/migrations/20260101_two_tx.sql"),
            source=("BEGIN;\nSET lock_timeout = '1s';\nCOMMIT;\nBEGIN;\nSET statement_timeout = '5s';\nROLLBACK;\n"),
            expected=(_ExpectedLeak(2, "lock_timeout"),),
        ),
        _LeakCase(
            name="rollback-prepared-does-not-clear-active-tx-set",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "SET lock_timeout = '1s';\n"
                "ROLLBACK PREPARED 'gid-1';\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(_ExpectedLeak(2, "lock_timeout"),),
        ),
        _LeakCase(
            name="multiple-sets-of-same-setting-without-reset",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET statement_timeout = '5s';\n"
                "SET statement_timeout = '60s';\n"
                "SET statement_timeout = '5s';\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(
                _ExpectedLeak(2, "statement_timeout"),
                _ExpectedLeak(3, "statement_timeout"),
                _ExpectedLeak(4, "statement_timeout"),
            ),
        ),
        _LeakCase(
            name="reset-then-set-again",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET lock_timeout = '1s';\n"
                "RESET lock_timeout;\n"
                "SET lock_timeout = '5s';\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(_ExpectedLeak(4, "lock_timeout"),),
        ),
        _LeakCase(
            name="set-role-not-cleared-by-reset-all",
            path=_MIGRATION,
            source="-- migrate:up\nSET ROLE app_owner;\nRESET ALL;\n-- migrate:down\nSELECT 1;\n",
            expected=(_ExpectedLeak(2, "role"),),
        ),
        _LeakCase(
            name="set-session-authorization-not-cleared-by-reset-all",
            path=_MIGRATION,
            source="-- migrate:up\nSET SESSION AUTHORIZATION app_owner;\nRESET ALL;\n-- migrate:down\nSELECT 1;\n",
            expected=(_ExpectedLeak(2, "session_authorization"),),
        ),
        _LeakCase(
            name="set-schema-alias",
            path=_MIGRATION,
            source="-- migrate:up\nSET SCHEMA 'app';\n-- migrate:down\nSELECT 1;\n",
            expected=(_ExpectedLeak(2, "search_path"),),
        ),
        _LeakCase(
            name="set-time-zone-and-names-and-xml-option",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET TIME ZONE 'UTC';\n"
                "SET NAMES 'UTF8';\n"
                "SET XML OPTION CONTENT;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(
                _ExpectedLeak(2, "timezone"),
                _ExpectedLeak(3, "client_encoding"),
                _ExpectedLeak(4, "xmloption"),
            ),
        ),
        _LeakCase(
            name="set-custom-dotted-guc",
            path=_MIGRATION,
            source="-- migrate:up\nSET app.migration_mode = 'backfill';\n-- migrate:down\nSELECT 1;\n",
            expected=(_ExpectedLeak(2, "app.migration_mode"),),
        ),
        _LeakCase(
            name="set-default-string-literal-is-not-keyword-default",
            path=_MIGRATION,
            source="-- migrate:up\nSET application_name = 'DEFAULT';\n-- migrate:down\nSELECT 1;\n",
            expected=(_ExpectedLeak(2, "application_name"),),
        ),
        _LeakCase(
            name="set-config-false-null-and-quoted-identifiers",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SELECT set_config('search_path', 'app, public', false), "
                "pg_catalog.\"set_config\"('lock_timeout', '2s', 'f'::boolean), "
                "\"set_config\"('statement_timeout', '5s', NULL);\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(
                _ExpectedLeak(2, "search_path"),
                _ExpectedLeak(2, "lock_timeout"),
                _ExpectedLeak(2, "statement_timeout"),
            ),
        ),
        _LeakCase(
            name="set-session-characteristics",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL SERIALIZABLE;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(_ExpectedLeak(2, "default_transaction_isolation"),),
        ),
        _LeakCase(
            name="down-multi-section-wrong-order-leaks",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "SELECT 1;\n"
                "-- migrate:down transaction:false\n"
                "SET lock_timeout = '1s';\n"
                "-- migrate:down transaction:false\n"
                "RESET lock_timeout;\n"
            ),
            expected=(_ExpectedLeak(4, "lock_timeout"),),
        ),
        _LeakCase(
            name="utf8-bom-before-directives-preserves-sections",
            path=_MIGRATION,
            source=(
                "\ufeff-- migrate:up transaction:false\n"
                "SET lock_timeout = '1s';\n"
                "-- migrate:down\n"
                "RESET lock_timeout;\n"
            ),
            expected=(_ExpectedLeak(2, "lock_timeout"),),
        ),
        _LeakCase(
            name="set-after-copy-from-stdin-and-poisoned-payload-still-flagged",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "COPY seed (body) FROM STDIN;\n"
                "-- PostgreSQL database dump\n"
                "-- dialect: mysql\n"
                "\\.\n"
                "SET lock_timeout = '1s';\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(_ExpectedLeak(6, "lock_timeout"),),
        ),
        _LeakCase(
            name="plain-postgres-migration-without-dbmate-directives",
            path=Path("supabase/migrations/20260101_add_col.sql"),
            source="SET lock_timeout = '2s';\nALTER TABLE account ADD COLUMN label TEXT;\n",
            expected=(_ExpectedLeak(1, "lock_timeout"),),
        ),
        _LeakCase(
            name="goose-migration-with-bom-and-down-leak",
            path=Path("migrations/001_goose.sql"),
            source=(
                "\ufeff-- +goose Up\n"
                "-- +goose NO TRANSACTION\n"
                "SET lock_timeout = '2s';\n"
                "SELECT 1;\n"
                "-- +goose Down\n"
                "SET statement_timeout = '5s';\n"
            ),
            expected=(_ExpectedLeak(3, "lock_timeout"), _ExpectedLeak(6, "statement_timeout")),
        ),
        _LeakCase(
            name="quoted-savepoint-case-sensitivity",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "BEGIN;\n"
                'SAVEPOINT "SP";\n'
                "SET lock_timeout = '1s';\n"
                "ROLLBACK TO SAVEPOINT sp;\n"
                "COMMIT;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
            expected=(_ExpectedLeak(4, "lock_timeout"),),
        ),
    )
    for case in cases:
        with subtests.test(name=case.name):
            findings = _RULE.check(case.path, case.source)
            assert [(f.code, f.severity, f.line) for f in findings] == [
                ("SARJ152", DefaultLevel.WARNING, item.line) for item in case.expected
            ]
            assert [item.setting in f.message for f, item in zip(findings, case.expected, strict=True)] == [True] * len(
                case.expected
            )


def test_accepts_scoped_reset_and_excluded_cases(subtests: pytest.Subtests) -> None:
    cases: tuple[_SafeCase, ...] = (
        _SafeCase(
            name="set-local-in-tx",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET LOCAL lock_timeout = '2s';\n"
                "SET LOCAL statement_timeout = '30s';\n"
                "SET LOCAL search_path = app, public;\n"
                "SET LOCAL ROLE app_owner;\n"
                "SET LOCAL TIME ZONE 'UTC';\n"
                "SET LOCAL SESSION AUTHORIZATION app_owner;\n"
                "-- migrate:down\n"
                "SET LOCAL lock_timeout = '2s';\n"
            ),
        ),
        _SafeCase(
            name="set-local-inside-explicit-begin-commit",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "BEGIN;\n"
                "SET LOCAL lock_timeout = '5s';\n"
                "SET LOCAL statement_timeout = '60s';\n"
                "ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n"
                "COMMIT;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="set-with-matching-reset-and-to-default-and-role-variants",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET lock_timeout = '1s';\n"
                "SET statement_timeout = '5s';\n"
                "SET SCHEMA 'app';\n"
                "SET TIME ZONE 'Asia/Riyadh';\n"
                "SET ROLE app_owner;\n"
                "SET ROLE = DEFAULT;\n"
                "SET ROLE app_owner;\n"
                "SET ROLE TO NONE;\n"
                "SET ROLE app_owner;\n"
                "SET ROLE 'none';\n"
                "SET ROLE app_owner;\n"
                "SET SESSION AUTHORIZATION app_owner;\n"
                "SET SESSION AUTHORIZATION DEFAULT;\n"
                "SET NAMES 'UTF8';\n"
                "SET NAMES;\n"
                "RESET lock_timeout;\n"
                "SET statement_timeout TO DEFAULT;\n"
                "RESET search_path;\n"
                "SET TIME ZONE LOCAL;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="reset-all-and-discard-all",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "SET lock_timeout = '1s';\n"
                "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY;\n"
                "RESET ALL;\n"
                "SET ROLE app_owner;\n"
                "SET SESSION AUTHORIZATION app_owner;\n"
                "DISCARD ALL;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="multi-section-up-and-reverse-down-reset",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "SET lock_timeout = '1s';\n"
                "SET statement_timeout = '60s';\n"
                "\n"
                "-- migrate:down transaction:false\n"
                "RESET lock_timeout;\n"
                "RESET statement_timeout;\n"
                "\n"
                "-- migrate:up transaction:false\n"
                "DROP INDEX CONCURRENTLY IF EXISTS idx_a;\n"
                "\n"
                "-- migrate:down transaction:false\n"
                "CREATE INDEX CONCURRENTLY idx_a ON account (id);\n"
                "\n"
                "-- migrate:up transaction:false\n"
                "RESET lock_timeout;\n"
                "RESET statement_timeout;\n"
                "\n"
                "-- migrate:down transaction:false\n"
                "SET lock_timeout = '1s';\n"
                "SET statement_timeout = '60s';\n"
            ),
        ),
        _SafeCase(
            name="rolled-back-abort-and-chain-transactions",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "START TRANSACTION;\n"
                "SET statement_timeout = '50ms';\n"
                "ABORT;\n"
                "BEGIN;\n"
                "COMMIT AND CHAIN;\n"
                "SET lock_timeout = '50ms';\n"
                "ROLLBACK AND CHAIN;\n"
                "SET search_path = app;\n"
                "ROLLBACK;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="savepoint-release-and-rollback-to",
            path=_MIGRATION,
            source=(
                "-- migrate:up transaction:false\n"
                "BEGIN;\n"
                "SAVEPOINT outer_sp;\n"
                "SAVEPOINT inner_sp;\n"
                "SET statement_timeout = '50ms';\n"
                "RELEASE SAVEPOINT inner_sp;\n"
                "ROLLBACK TO SAVEPOINT outer_sp;\n"
                "END;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="reset-after-copy-from-stdin",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET lock_timeout = '1s';\n"
                "COPY seed (body) FROM STDIN;\n"
                "SET statement_timeout = '5s';\n"
                "\\.\n"
                "RESET lock_timeout;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="set-config-true-null-reset-dynamic-and-non-builtin",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SELECT set_config('lock_timeout', '2s', true);\n"
                "SELECT set_config('statement_timeout', '5s', false);\n"
                "SELECT set_config('statement_timeout', NULL, false);\n"
                "SELECT set_config('lock_timeout', '2s', is_local_flag);\n"
                "SELECT app.set_config('lock_timeout', '2s', false);\n"
                "SELECT \"PG_CATALOG\".set_config('lock_timeout', '2s', false);\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="non-executing-ddl-and-explain-set-config-excluded",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "CREATE VIEW v AS SELECT set_config('lock_timeout', '2s', false);\n"
                "CREATE MATERIALIZED VIEW mv AS SELECT set_config('lock_timeout', '2s', false) WITH NO DATA;\n"
                "CREATE FUNCTION f() RETURNS text LANGUAGE sql RETURN set_config('lock_timeout', '2s', false);\n"
                "PREPARE q AS SELECT set_config('lock_timeout', '2s', false);\n"
                "EXPLAIN SELECT set_config('lock_timeout', '2s', false);\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="set-transaction-constraints-and-malformed-empty-guc",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;\n"
                "SET CONSTRAINTS ALL DEFERRED;\n"
                "SET \"\" = '1';\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="alter-role-update-comments-strings-and-dollar-bodies-ignored",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "-- SET lock_timeout = '1s';\n"
                "SELECT 'SET statement_timeout = 0;';\n"
                "ALTER ROLE app_reader SET lock_timeout = '1s';\n"
                "UPDATE account SET lock_timeout = '1s';\n"
                "DO $$ BEGIN PERFORM set_config('lock_timeout', '1s', false); END $$;\n"
                "CREATE FUNCTION f() RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$\n"
                "  SET statement_timeout = '1s';\n"
                "$$;\n"
                "-- migrate:down\n"
                "SELECT 1;\n"
            ),
        ),
        _SafeCase(
            name="begin-atomic-and-unbalanced-section-abstain",
            path=_MIGRATION,
            source=(
                "-- migrate:up\n"
                "SET lock_timeout = '1s';\n"
                "CREATE FUNCTION f() RETURNS int LANGUAGE sql BEGIN ATOMIC RETURN 1; END;\n"
                "-- migrate:down\n"
                "SET statement_timeout = '1s';\n"
                "SELECT (1;\n"
            ),
        ),
        _SafeCase(
            name="generated-migration-excluded",
            path=_MIGRATION,
            source="--> statement-breakpoint\nSET lock_timeout = '1s';\n",
        ),
        _SafeCase(
            name="pg-dump-and-schema-sql-excluded",
            path=Path("db/schema.sql"),
            source=(
                "-- PostgreSQL database dump\n"
                "SET statement_timeout = 0;\n"
                "SET lock_timeout = 0;\n"
                "SELECT pg_catalog.set_config('search_path', '', false);\n"
            ),
        ),
        _SafeCase(
            name="non-migration-script-excluded",
            path=Path("scripts/postgres/bootstrap_role.sql"),
            source="SET lock_timeout = '5s';\nSET statement_timeout = '30s';\n",
        ),
        _SafeCase(
            name="test-directory-excluded",
            path=Path("tests/migrations/001_fixture.sql"),
            source="-- migrate:up\nSET lock_timeout = '1s';\n-- migrate:down\nSELECT 1;\n",
        ),
        _SafeCase(
            name="clickhouse-excluded",
            path=Path("clickhouse/migrations/001_ch.sql"),
            source="-- migrate:up\nSET max_execution_time = 60;\n-- migrate:down\nSELECT 1;\n",
        ),
        _SafeCase(
            name="mysql-excluded",
            path=Path("mysql/migrations/001_my.sql"),
            source="-- dialect: mysql\n-- migrate:up\nSET sql_mode = 'STRICT_TRANS_TABLES';\n-- migrate:down\nSELECT 1;\n",
        ),
    )
    for case in cases:
        with subtests.test(name=case.name):
            assert _RULE.check(case.path, case.source) == []


def test_messages_tailored_for_tx_nontx_and_set_config() -> None:
    tx_findings = _RULE.check(_MIGRATION, "-- migrate:up\nSET lock_timeout = '1s';\n-- migrate:down\nSELECT 1;\n")
    assert len(tx_findings) == 1
    assert "use SET LOCAL" in tx_findings[0].message

    nontx_findings = _RULE.check(
        _MIGRATION,
        "-- migrate:up transaction:false\nSET lock_timeout = '1s';\n-- migrate:down\nSELECT 1;\n",
    )
    assert len(nontx_findings) == 1
    assert "BEGIN; SET LOCAL ...; COMMIT;" in nontx_findings[0].message

    cfg_findings = _RULE.check(
        _MIGRATION,
        "-- migrate:up\nSELECT set_config('lock_timeout', '1s', false);\n-- migrate:down\nSELECT 1;\n",
    )
    assert len(cfg_findings) == 1
    assert "pass true for transaction-local scope" in cfg_findings[0].message
