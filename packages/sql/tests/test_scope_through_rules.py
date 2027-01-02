from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import RuleId

from sarj_sql_lint.rules import REGISTRY
from sarj_sql_lint.rules.enforce_timestamptz import EnforceTimestamptz
from sarj_sql_lint.rules.idempotent_ddl import IdempotentDdl
from sarj_sql_lint.rules.no_analytical_queries_in_transactional_db import NoAnalyticalQueriesInTransactionalDb
from sarj_sql_lint.rules.no_application_schema_check import NoApplicationSchemaCheck
from sarj_sql_lint.rules.no_create_trigger import NoCreateTrigger
from sarj_sql_lint.rules.no_database_functions import NoDatabaseFunctions
from sarj_sql_lint.rules.no_offset_pagination import NoOffsetPagination
from sarj_sql_lint.rules.no_pg_enum import NoPgEnum
from sarj_sql_lint.rules.prefer_jsonb import PreferJsonb
from sarj_sql_lint.rules.prefer_text_over_varchar import PreferTextOverVarchar
from sarj_sql_lint.rules.prefer_uuidv7_default import PreferUuidv7Default


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Rule


_COPY_SIGNALS = (
    (RuleId("combine-alter-table"), "ALTER TABLE item DROP a;\nALTER TABLE item DROP b;"),
    (RuleId("no-null-comparison"), "SELECT value = NULL;"),
    (RuleId("invalid-concurrent-ddl"), "DROP INDEX CONCURRENTLY item_a, item_b;"),
    (RuleId("invalid-postgres-ddl"), "CREATE UNIQUE INDEX item_key ON item USING hash (id);"),
)


@pytest.mark.parametrize(("rule_id", "signal"), _COPY_SIGNALS)
@pytest.mark.parametrize("header", ["COPY seed(body) FROM STDIN;", "COPY étoile(body) FROM stdin;"])
def test_copy_data_does_not_become_executable_rule_input(rule_id: RuleId, signal: str, header: str) -> None:
    rule = REGISTRY[rule_id]()
    path = Path("supabase/migrations/001_copy.sql")
    assert len(rule.check(path, signal)) == 1
    source = f"{header}\nrow;\n{signal}\n\\.\n{signal}"
    assert rule.check(path, source) == []


@pytest.mark.parametrize(("rule_id", "signal"), _COPY_SIGNALS)
def test_copy_boundary_preserves_prior_findings(rule_id: RuleId, signal: str) -> None:
    rule = REGISTRY[rule_id]()
    path = Path("supabase/migrations/001_copy.sql")
    expected = rule.check(path, signal)
    source = f"{signal}\nCOPY seed FROM STDIN;\nrow;\n{signal}\n\\."
    assert rule.check(path, source) == expected


@pytest.mark.parametrize(("rule_id", "signal"), _COPY_SIGNALS)
@pytest.mark.parametrize(
    "prefix",
    [
        "COPY seed TO STDOUT;",
        "COPY (SELECT body FROM stdin) TO STDOUT;",
        "SELECT 'COPY seed FROM STDIN;';",
        "DO $$ BEGIN RAISE NOTICE 'COPY seed FROM STDIN;'; END $$;",
    ],
)
def test_copy_output_or_opaque_text_does_not_hide_later_findings(rule_id: RuleId, signal: str, prefix: str) -> None:
    rule = REGISTRY[rule_id]()
    path = Path("supabase/migrations/001_copy.sql")
    assert len(rule.check(path, f"{prefix}\n{signal}")) == 1


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_copy_records_cannot_change_column_diagnostics_on_either_side(newline: str) -> None:
    statement = "CREATE TABLE event (details JSON);"
    source = newline.join(
        (statement, "COPY seed(body) FROM STDIN;", "'unclosed; -- dialect: mysql", statement, r"\.", statement)
    )
    path = Path("supabase/migrations/001_data.sql")
    diagnostics = PreferJsonb().check(path, source)
    assert [(item.line, item.col) for item in diagnostics] == [
        (1, statement.index("JSON") + 1),
        (6, statement.index("JSON") + 1),
    ]


def test_copy_data_cannot_supply_migration_checks_or_hide_later_indexes() -> None:
    path = Path("supabase/migrations/001_indexes.sql")
    statement = "CREATE INDEX item_key ON item (key);"
    source = f"-- migrate:up\nCOPY seed FROM STDIN;\n{statement}\n-- PostgreSQL database dump\n\\.\n{statement}\n"
    assert [item.line for item in REGISTRY[RuleId("index-concurrently")]().check(path, source)] == [6]


# Each legacy migration rule must emit once; timeout-header rules are excluded from this fixture's contract.
_LEGACY_UUID_DEFAULT = "gen_random_uuid()"
_ALL_RULES_TEMPLATE = """CREATE TYPE mood AS ENUM ('sad', 'ok');
-- Create the children table used by the application in this database.
-- The table stores each child row used by the application service.
-- The next statement defines identifiers, ownership, names, and timestamps.
-- The final statement creates those columns and their database constraints.

-- DROP TABLE legacy_children;
CREATE TABLE IF NOT EXISTS children (
    id uuid PRIMARY KEY,
    owner_id uuid DEFAULT __LEGACY_UUID_DEFAULT__,
    parent_id uuid REFERENCES parents (id) ON DELETE CASCADE,
    name VARCHAR(50),
    payload JSON,
    status TEXT CHECK (jsonb_typeof(payload) = 'object'),
    created_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_orders_total ON orders (total);
CREATE INDEX IF NOT EXISTS children_name_a ON children (name);
CREATE INDEX IF NOT EXISTS children_owner ON children (owner_id);
CREATE INDEX IF NOT EXISTS children_payload ON children (payload);
CREATE INDEX IF NOT EXISTS children_created ON children (created_at);
CREATE INDEX IF NOT EXISTS children_name_b ON children (name);
ALTER TABLE accounts ADD CONSTRAINT chk_name CHECK (name <> '');
INSERT INTO children (id) VALUES ('a');
SELECT * FROM children LIMIT 10 OFFSET 100;
CREATE TRIGGER audit_child AFTER INSERT ON children EXECUTE FUNCTION audit_child();
CREATE FUNCTION audit_child() RETURNS int LANGUAGE SQL AS $$ SELECT 1 $$;
CREATE TABLE inline_contract (id uuid);
ALTER TABLE inline_contract ADD PRIMARY KEY (id);
SET lock_timeout = '3s';
ALTER TABLE retired_scope DROP COLUMN IF EXISTS legacy_a;
ALTER TABLE retired_scope DROP COLUMN IF EXISTS legacy_b;
SELECT id FROM scoped_event WHERE deleted_at = NULL;
DROP INDEX CONCURRENTLY IF EXISTS retired_scope_a, retired_scope_b;
CREATE UNIQUE INDEX CONCURRENTLY invalid_scope_hash
    ON scoped_event USING hash (id);
"""
ALL_RULES = _ALL_RULES_TEMPLATE.replace("__LEGACY_UUID_DEFAULT__", _LEGACY_UUID_DEFAULT)

HAND_WRITTEN = Path("db/migrations/0001_init.sql")

# Newly authored rules carry their own paired scope fixtures; this fixture retains
# one signal for each legacy migration rule.
MIGRATION_RULES = tuple(
    rule_cls
    for rule_cls in REGISTRY.values()
    if rule_cls.code
    not in {
        "SARJ107",
        "SARJ122",
        "SARJ127",
        "SARJ128",
        "SARJ129",
        "SARJ130",
        "SARJ132",
        "SARJ133",
        "SARJ134",
        "SARJ135",
        "SARJ136",
        "SARJ140",
        "SARJ141",
        "SARJ142",
        "SARJ143",
        "SARJ144",
        "SARJ145",
        "SARJ146",
        "SARJ147",
        "SARJ148",
        "SARJ149",
        "SARJ150",
        "SARJ151",
        "SARJ152",
        "SARJ153",
        "SARJ154",
    }
)
DUMP_EXEMPT = MIGRATION_RULES

MODEL_REDIRECTING = (
    EnforceTimestamptz,
    IdempotentDdl,
    NoPgEnum,
    PreferTextOverVarchar,
    PreferJsonb,
    PreferUuidv7Default,
    NoCreateTrigger,
    NoDatabaseFunctions,
    NoApplicationSchemaCheck,
)


def _ids(classes: tuple[type[Rule], ...]) -> list[str]:
    return [cls.code for cls in classes]


def _total(path: Path, source: str) -> int:
    return sum(len(cls().check(path, source)) for cls in MIGRATION_RULES)


def test_the_shared_source_fires_every_migration_rule_exactly_once() -> None:
    fired = {cls.code: len(cls().check(HAND_WRITTEN, ALL_RULES)) for cls in MIGRATION_RULES}
    assert fired == {**dict.fromkeys(fired, 1), "SARJ113": 2}
    assert len(fired) == 22


@pytest.mark.parametrize("rule_cls", DUMP_EXEMPT, ids=_ids(DUMP_EXEMPT))
def test_each_rule_takes_the_dump_exemption(rule_cls: type[Rule]) -> None:
    assert rule_cls().check(HAND_WRITTEN, ALL_RULES) != []
    assert rule_cls().check(Path("db/structure.sql"), ALL_RULES) == []


def test_the_dump_exemption_suppresses_all_migration_findings() -> None:
    assert _total(HAND_WRITTEN, ALL_RULES) == 23
    assert _total(Path("db/structure.sql"), ALL_RULES) == 0


@pytest.mark.parametrize(
    ("rule_cls", "query"),
    [
        (NoOffsetPagination, "SELECT id FROM event ORDER BY id LIMIT $1 OFFSET $2;"),
        (NoAnalyticalQueriesInTransactionalDb, "SELECT COUNT(*) FROM event;"),
    ],
)
def test_query_policies_enforce_authored_queries_and_exempt_dump_content(rule_cls: type[Rule], query: str) -> None:
    path = Path("queries/events.sql")
    assert len(rule_cls().check(path, query)) == 1
    assert rule_cls().check(path, f"-- PostgreSQL database dump\n{query}") == []


@pytest.mark.parametrize("path", ["db/schema.sql", "db/structure.sql", "db/restore/001.sql", "db/migrations/001.sql"])
def test_analytical_query_policy_checks_authored_sql_at_dump_like_paths(path: str) -> None:
    assert len(NoAnalyticalQueriesInTransactionalDb().check(Path(path), "SELECT COUNT(*) FROM event;")) == 1


@pytest.mark.parametrize("name", ["structure.sql", "schema.sql"])
def test_the_dump_filename_set_is_a_dump_signal(name: str) -> None:
    assert _total(Path("db") / name, ALL_RULES) == 0


def test_the_dump_sql_suffix_is_a_dump_signal() -> None:
    assert _total(Path("db/prod_dump.sql"), ALL_RULES) == 0


def test_a_restore_directory_is_a_dump_signal() -> None:
    assert _total(Path("db/restore/0001.sql"), ALL_RULES) == 0


def test_a_hand_written_migration_next_to_those_names_is_still_judged() -> None:
    assert _total(Path("db/migrations/schema_changes.sql"), ALL_RULES) == 23


GENERATED = f"--> statement-breakpoint\n{ALL_RULES}"


@pytest.mark.parametrize("rule_cls", MODEL_REDIRECTING, ids=_ids(MODEL_REDIRECTING))
def test_each_schema_rule_redirects_a_generated_migration_to_the_model(rule_cls: type[Rule]) -> None:
    plain = rule_cls().check(HAND_WRITTEN, ALL_RULES)
    generated = rule_cls().check(Path("drizzle/0000_init.sql"), GENERATED)
    assert len(generated) == len(plain) == 1
    assert "schema.prisma" in generated[0].message
    assert "schema.prisma" not in plain[0].message


@pytest.mark.parametrize("rule_cls", MODEL_REDIRECTING, ids=_ids(MODEL_REDIRECTING))
def test_the_redirect_suppresses_nothing(rule_cls: type[Rule]) -> None:
    generated = rule_cls().check(Path("drizzle/0000_init.sql"), GENERATED)
    assert [d.line for d in generated] == [d.line + 1 for d in rule_cls().check(HAND_WRITTEN, ALL_RULES)]
