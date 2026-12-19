from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.insert_requires_on_conflict import InsertRequiresOnConflict


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


P = Path("supabase/migrations/001_seed.sql")


def _check(source: str, path: Path = P) -> list[Diagnostic]:
    return InsertRequiresOnConflict().check(path, source)


_PUBLIC_EXAMPLES = InsertRequiresOnConflict.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(InsertRequiresOnConflict().check(Path(example.focus_path), example.focus_source)) == example.expected_count
    )


def test_flags_bare_insert():
    src = "INSERT INTO plan (name) VALUES ('free');"
    diags = _check(src)
    assert len(diags) == 1
    assert "replay policy" in diags[0].message


def test_allows_insert_with_on_conflict_same_line():
    src = "INSERT INTO plan (name) VALUES ('free') ON CONFLICT (name) DO NOTHING;"
    assert _check(src) == []


def test_allows_multiline_insert_with_on_conflict_later_in_statement():
    src = """
INSERT INTO plan (name, price)
VALUES
    ('free', 0),
    ('pro', 99)
ON CONFLICT (name)
DO UPDATE SET price = EXCLUDED.price;
"""
    assert _check(src) == []


def test_flags_multiline_insert_without_on_conflict():
    src = """
INSERT INTO plan (name, price)
VALUES
    ('free', 0),
    ('pro', 99);
"""
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].line == 2


def test_on_conflict_in_next_statement_does_not_excuse_previous():
    src = """
INSERT INTO plan (name) VALUES ('free');
INSERT INTO plan (name) VALUES ('pro') ON CONFLICT (name) DO NOTHING;
"""
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].line == 2


def test_flags_each_bare_insert_statement():
    src = """
INSERT INTO plan (name) VALUES ('free');
INSERT INTO plan (name) VALUES ('pro');
"""
    assert len(_check(src)) == 2


def test_large_cte_statement_keeps_each_writes_conflict_policy() -> None:
    protected = " ON CONFLICT DO NOTHING"
    writes = [
        f"seed_{index} AS (INSERT INTO plan (name) VALUES ({index}){protected if index % 2 else ''} RETURNING name)"  # ruff: ignore[suspicious-sql-string-construction] -- Fixed local lint input; never executed as SQL.
        for index in range(200)
    ]
    source = "WITH\n" + ",\n".join(writes) + "\nSELECT * FROM seed_0;"
    assert [finding.line for finding in _check(source)] == list(range(2, 202, 2))


def test_on_conflict_in_trailing_comment_does_not_count():
    src = "INSERT INTO plan (name) VALUES ('free'); -- TODO add ON CONFLICT"
    assert len(_check(src)) == 1


def test_on_conflict_inside_string_does_not_excuse_insert():
    source = "INSERT INTO plan(name) VALUES ('ON CONFLICT');"
    assert len(_check(source)) == 1


def test_insert_select_guarded_against_its_target_is_idempotent() -> None:
    source = """
    INSERT INTO plan (name)
    SELECT source.name FROM source
    WHERE NOT EXISTS (SELECT 1 FROM plan WHERE plan.name = source.name);
    """
    assert _check(source) == []


def test_insert_select_guarded_against_an_unrelated_table_still_fires() -> None:
    source = """
    INSERT INTO plan (name)
    SELECT source.name FROM source
    WHERE NOT EXISTS (SELECT 1 FROM audit WHERE audit.name = source.name);
    """
    assert len(_check(source)) == 1


def test_commented_not_exists_guard_does_not_excuse_insert_select() -> None:
    source = """
    INSERT INTO plan (name)
    SELECT source.name FROM source
    -- WHERE NOT EXISTS (SELECT 1 FROM plan WHERE plan.name = source.name)
    ;
    """
    assert len(_check(source)) == 1


def test_semicolon_inside_string_does_not_mis_split():
    src = "INSERT INTO plan (name) VALUES ('a;b') ON CONFLICT (name) DO NOTHING;"
    assert _check(src) == []


def test_semicolon_inside_string_keeps_single_violation():
    src = "INSERT INTO plan (name) VALUES ('a;b');"
    assert len(_check(src)) == 1


def test_skips_pure_comment_lines():
    src = """
-- INSERT INTO plan must always be an upsert;
/* not a real statement */
"""
    assert _check(src) == []


def test_is_case_insensitive():
    src = """
insert into plan (name)
values ('free')
on conflict (name) do nothing;
"""
    assert _check(src) == []


def test_statement_without_trailing_semicolon_is_still_checked():
    src = "INSERT INTO plan (name) VALUES ('free')"
    assert len(_check(src)) == 1


# These fixtures keep this rule aligned with Python SARJ018 and its TypeScript twin.

ALREADY_IDEMPOTENT = {
    "postgres_on_conflict": "INSERT INTO t (a) VALUES (1) ON CONFLICT (a) DO NOTHING;",
    "mysql_on_duplicate_key": ("INSERT INTO t (a, b) VALUES (1, 2) ON DUPLICATE KEY UPDATE b = VALUES(b);"),
    "sqlite_insert_or_ignore": "INSERT OR IGNORE INTO t (a) VALUES (1);",
    "sqlite_insert_or_replace": "INSERT OR REPLACE INTO t (a) VALUES (1);",
}


@pytest.mark.parametrize("source", ALREADY_IDEMPOTENT.values(), ids=list(ALREADY_IDEMPOTENT))
def test_every_idempotent_insert_form_is_excused(source: str):
    assert _check(source) == []


def test_insert_or_abort_is_not_excused():
    assert len(_check("INSERT OR ABORT INTO t (a) VALUES (1);")) == 1


WRITE_VERB_REQUIRED = {
    "grant_insert": "GRANT INSERT ON TABLE t TO app_role;",
    "insert_without_write_verb": "INSERT INTO t;",
}


@pytest.mark.parametrize("source", WRITE_VERB_REQUIRED.values(), ids=list(WRITE_VERB_REQUIRED))
def test_insert_keyword_without_a_write_verb_does_not_fire(source: str):
    assert _check(source) == []


_GUARDED_SEED = """
DO $$
DECLARE
    raw_key TEXT;
BEGIN
    IF EXISTS (SELECT 1 FROM partner WHERE code = 'exp') THEN
        RETURN;
    END IF;

    INSERT INTO partner (name, code, api_key)
    VALUES ('Example Partner', 'exp', raw_key);
END $$;
"""

_UNGUARDED_SEED = """
DO $$
BEGIN
    INSERT INTO partner (name, code)
    VALUES ('Example Partner', 'exp');
END $$;
"""


def test_guarded_dollar_quoted_seed_block_is_exempt():
    assert _check(_GUARDED_SEED) == []


def test_unguarded_dollar_quoted_insert_still_fires():
    diags = _check(_UNGUARDED_SEED)
    assert len(diags) == 1
    assert "replay policy" in diags[0].message


def test_guard_in_one_block_does_not_excuse_another_block():
    diags = _check(f"{_GUARDED_SEED}\n{_UNGUARDED_SEED}")
    assert len(diags) == 1


def test_commented_out_guard_does_not_excuse_the_block():
    src = """
DO $$
BEGIN
    -- IF EXISTS (SELECT 1 FROM partner WHERE code = 'exp') THEN RETURN; END IF;
    INSERT INTO partner (name, code) VALUES ('Example Partner', 'exp');
END $$;
"""
    assert len(_check(src)) == 1


def test_bare_insert_outside_any_dollar_body_still_fires():
    src = f"{_GUARDED_SEED}\nINSERT INTO plan (name) VALUES ('free');"
    diags = _check(src)
    assert len(diags) == 1


def test_tagged_guard_preserves_mixed_case_insert_with_bind_parameter() -> None:
    source = _GUARDED_SEED.replace("$$", "$seed$") + "\niNsErT INTO plan (name) VALUES ($1);"
    assert [(finding.line, finding.col) for finding in _check(source)] == [(source.count("\n") + 1, 1)]


def test_mixed_case_insert_without_dollar_quotes_still_fires() -> None:
    source = "SELECT 1;\niNsErT INTO plan (name) VALUES ('free');"
    assert [(finding.line, finding.col) for finding in _check(source)] == [(2, 1)]


@pytest.mark.parametrize(
    "path",
    [
        Path("queries/create_plan.sql"),
        Path("testdata/insert_plan.sql"),
        Path("fixtures/migrations/001_seed.sql"),
        Path("mocks/migrations/001_seed.sql"),
        Path("snapshots/migrations/001_seed.sql"),
    ],
    ids=["query", "testdata", "fixture", "mock", "snapshot"],
)
def test_all_developer_authored_sql_requires_an_explicit_replay_policy(path: Path) -> None:
    assert len(_check("INSERT INTO plan (name) VALUES ('free');", path)) == 1


@pytest.mark.parametrize(
    ("path", "source"),
    [
        (Path("clickhouse/migrations/001.sql"), "-- migrate:up\nINSERT INTO plan (name) VALUES ('free');"),
        (Path("d1/migrations/001.sql"), "INSERT INTO plan (name) VALUES ('free');"),
        (Path("migrations/001.sql"), "-- dialect: sqlite\nINSERT INTO plan (name) VALUES ('free');"),
        (Path("migrations/001.sql"), "-- dialect: mysql\nINSERT INTO plan (name) VALUES ('free');"),
        (Path("migrations/001.sql"), "INSERT INTO plan (name) VALUES ('free');"),
    ],
)
def test_every_supported_sql_dialect_requires_replay_policy(path: Path, source: str) -> None:
    assert len(_check(source, path)) == 1


@pytest.mark.parametrize(
    ("path", "source"),
    [
        (Path("stdin"), "-- migrate:up\nINSERT INTO plan (name) VALUES ('free');"),
        (Path("db/migrations/001.sql"), "-- dialect: postgresql\nINSERT INTO plan (name) VALUES ('free');"),
        (Path("db/migrations/001.sql"), "CREATE TABLE events (id UUID); INSERT INTO plan (name) VALUES ('free');"),
    ],
)
def test_positive_migration_and_postgres_evidence_preserves_detection(path: Path, source: str) -> None:
    assert len(_check(source, path)) == 1


@pytest.mark.parametrize("table", ['"plan"', '"billing" . "plan"', '"ON CONFLICT"', '"plan with spaces"'])
def test_quoted_insert_target_requires_its_own_replay_policy(table: str) -> None:
    findings = _check(f"INSERT INTO {table} (name) VALUES ('free');")  # ruff: ignore[suspicious-sql-string-construction] -- literal table-name parser fixtures
    assert len(findings) == 1
    assert (findings[0].line, findings[0].col) == (1, 1)


def test_quoted_target_specific_replay_guard_is_recognized() -> None:
    assert (
        _check(
            'INSERT INTO "plan" SELECT name FROM pending WHERE NOT EXISTS (SELECT 1 FROM "plan" WHERE id = pending.id);'
        )
        == []
    )


def test_quoted_sql_keywords_are_inert() -> None:
    assert _check('SELECT "INSERT INTO plan VALUES", "ON CONFLICT" FROM notes;') == []


def test_semicolon_in_quoted_identifier_does_not_create_an_insert() -> None:
    assert _check('SELECT "notes; INSERT INTO plan VALUES (1)";') == []


@pytest.mark.parametrize(
    ("target", "guard"), [("public.plan", "plan"), ('"public" . "plan"', '"plan"'), ('"plan.dot"', '"plan.dot"')]
)
def test_qualified_replay_targets_retain_the_existing_basename_guard(target: str, guard: str) -> None:
    source = (
        f"INSERT INTO {target} SELECT name FROM pending WHERE NOT EXISTS (SELECT 1 FROM {guard} WHERE id = pending.id);"  # ruff: ignore[suspicious-sql-string-construction] -- static replay-guard parser fixtures
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "INSERT INTO account AS a (id) VALUES (1);",
        "INSERT INTO account (id) OVERRIDING SYSTEM VALUE VALUES (1);",
        "INSERT INTO account (id) OVERRIDING USER VALUE VALUES (1);",
        'INSERT INTO "account" AS "a" (id) VALUES (1);',
        "WITH added AS (INSERT INTO account (id) VALUES (1) ON CONFLICT DO NOTHING RETURNING id) INSERT INTO audit (id) SELECT id FROM added;",
        "WITH added AS (INSERT INTO account (id) VALUES (1) RETURNING id) INSERT INTO audit (id) SELECT id FROM added ON CONFLICT DO NOTHING;",
    ],
)
def test_each_insert_owns_its_header_and_conflict_policy(source: str) -> None:
    assert len(_check(source)) == 1


def test_both_unprotected_cte_writes_report_once() -> None:
    source = (
        "WITH added AS (INSERT INTO account (id) VALUES (1) RETURNING id)\nINSERT INTO audit (id) SELECT id FROM added;"
    )
    assert [(finding.line, finding.col) for finding in _check(source)] == [(1, 16), (2, 1)]


@pytest.mark.parametrize(
    "source",
    [
        "INSERT INTO account AS a (id) VALUES (1) ON CONFLICT (id) DO NOTHING;",
        "INSERT INTO account (id) OVERRIDING SYSTEM VALUE VALUES (1) ON CONFLICT DO NOTHING;",
        "WITH added AS (INSERT INTO account (id) VALUES (1) ON CONFLICT DO NOTHING RETURNING id) INSERT INTO audit (id) SELECT id FROM added ON CONFLICT DO NOTHING;",
        "INSERT OR IGNORE INTO account (id) VALUES (1);",
        'SELECT "INSERT INTO account AS a (id) VALUES (1)";',
    ],
)
def test_valid_replay_policies_and_quoted_text_stay_clean(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "INSERT INTO live.plan SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM archive.plan WHERE id = pending.id);\n",
        'INSERT INTO "Live".plan SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM live.plan WHERE id = pending.id);',
        'INSERT INTO live."Plan" SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM archive."Plan" WHERE id = pending.id);',
        'INSERT INTO "live.plan" SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM live.plan WHERE id = pending.id);',
    ],
)
def test_different_explicit_relation_owners_do_not_prove_replay(source: str) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ105"


@pytest.mark.parametrize(
    "source",
    [
        "INSERT INTO live.plan SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM live.plan WHERE id = pending.id);\n",
        'INSERT INTO "live"."plan" SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM live.plan WHERE id = pending.id);',
        "INSERT INTO live.plan SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM plan WHERE id = pending.id);",
        "INSERT INTO plan SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM live.plan WHERE id = pending.id);",
        'INSERT INTO "live.plan" SELECT id FROM pending WHERE NOT EXISTS (SELECT 1 FROM "live.plan" WHERE id = pending.id);',
    ],
)
def test_same_owner_and_legacy_unqualified_replay_guards_are_retained(source: str) -> None:
    assert _check(source) == []
