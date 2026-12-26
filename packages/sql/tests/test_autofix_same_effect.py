from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sarj_rule_contracts import RuleId

from sarj_sql_lint.autofix import fix_source


if TYPE_CHECKING:
    import pytest


_PATH = Path("supabase/migrations/001_change.sql")
_KEYS = RuleId("new-table-inline-constraints")
_GUARDS = RuleId("idempotent-ddl")
_COMBINE = RuleId("combine-alter-table")
_CRUFT = RuleId("no-migration-comment-cruft")


def _fix(source: str, rule_id: RuleId) -> str:
    return fix_source(_PATH, source, rule_ids=[rule_id])


def test_a_second_key_over_the_same_columns_stays_separate(subtests: pytest.Subtests) -> None:
    for columns, added in [
        ("id UUID PRIMARY KEY", "CONSTRAINT account_id_key UNIQUE (id)"),
        ("id UUID UNIQUE", "PRIMARY KEY (id)"),
        ('"id" UUID CONSTRAINT first UNIQUE', "CONSTRAINT second UNIQUE NULLS NOT DISTINCT (id)"),
        ("id UUID, email TEXT, UNIQUE (id, email)", "CONSTRAINT account_pkey PRIMARY KEY (id, email)"),
        ("id UUID, email TEXT, CONSTRAINT pair PRIMARY KEY (id, email)", "UNIQUE (email, id)"),
    ]:
        with subtests.test(columns=columns, added=added):
            source = f"CREATE TABLE account ({columns});\nALTER TABLE account ADD {added};\n"

            assert _fix(source, _KEYS) == source


def test_a_key_over_other_columns_moves_into_the_table(subtests: pytest.Subtests) -> None:
    for columns, added in [
        ("id UUID PRIMARY KEY, email TEXT", "CONSTRAINT account_email_key UNIQUE (email)"),
        ("id UUID UNIQUE, email TEXT", "PRIMARY KEY (id, email)"),
        ("id UUID PRIMARY KEY, email TEXT", "CHECK (id IS NOT NULL)"),
    ]:
        with subtests.test(columns=columns, added=added):
            source = f"CREATE TABLE account ({columns});\nALTER TABLE account ADD {added};\n"

            assert _fix(source, _KEYS) == f"CREATE TABLE account ({columns},\n    {added});\n"


def test_a_guard_is_not_written_into_a_stored_routine(subtests: pytest.Subtests) -> None:
    for header in ["CREATE FUNCTION fill() RETURNS void", "CREATE OR REPLACE PROCEDURE fill()"]:
        with subtests.test(header=header):
            routine = (
                f"{header} LANGUAGE plpgsql AS $$\nBEGIN\n  CREATE TEMP TABLE work AS SELECT 1 AS id;\n"
                "  PERFORM 1;\n  DROP TABLE work;\nEND $$;\n"
            )

            assert _fix(f"{routine}DROP TABLE stale;\n", _GUARDS) == f"{routine}DROP TABLE IF EXISTS stale;\n"


def test_statements_on_two_sides_of_a_tool_directive_stay_apart(subtests: pytest.Subtests) -> None:
    for directive in [
        "-- +goose StatementEnd\n-- +goose StatementBegin",
        "-- +migrate Down",
        "-- Down Migration",
        "-- //@UNDO",
        "---- Down Migration",
        "---- create above / drop below ----",
        "-- !Downs",
        "-- Down",
        "--rollback ALTER TABLE account ADD COLUMN email TEXT;",
    ]:
        with subtests.test(directive=directive):
            drops = f"ALTER TABLE account DROP COLUMN email;\n{directive}\nALTER TABLE account DROP COLUMN phone;\n"
            created = f"CREATE TABLE account (id UUID);\n{directive}\nALTER TABLE account ADD PRIMARY KEY (id);\n"

            assert _fix(drops, _COMBINE) == drops
            assert _fix(created, _KEYS) == created


def test_statements_around_an_ordinary_comment_are_combined() -> None:
    source = (
        "ALTER TABLE account DROP COLUMN email;\n-- Unused since the import.\nALTER TABLE account DROP COLUMN phone;\n"
    )

    assert _fix(source, _COMBINE) == (
        "ALTER TABLE account DROP COLUMN email,\n-- Unused since the import.\n    DROP COLUMN phone;\n"
    )


def test_a_banner_that_states_a_reason_is_kept(subtests: pytest.Subtests) -> None:
    statement = "SELECT id FROM audit_logs;\n"
    for banner, fixed in [
        ("-- ==== Keep this before the grants below ====\n", "-- ==== Keep this before the grants below ====\n"),
        ("-- ==== Never rename ====\n", "-- ==== Never rename ====\n"),
        ("-- ==== Expires 2027-01-31 ====\n", "-- ==== Expires 2027-01-31 ====\n"),
        ("-- ==== 実行しないでください ====\n", "-- ==== 実行しないでください ====\n"),
        ("-- ---- Down Migration ----\n", "-- ---- Down Migration ----\n"),
        ("-- ==== Irreversible ====\n", "-- ==== Irreversible ====\n"),
        ("-- ==== Unused indexes ====\n", "-- ==== Unused indexes ====\n"),
        ("-- ==== Requires superuser ====\n", "-- ==== Requires superuser ====\n"),
        ("-- ==== Audit log tables ====\n", "\n"),
        ("-- ==========\n", "\n"),
    ]:
        with subtests.test(banner=banner):
            assert _fix(banner + statement, _CRUFT) == fixed + statement


def test_prose_that_starts_like_sql_is_kept(subtests: pytest.Subtests) -> None:
    for prose in [
        "-- Delete from users where they never logged in;",
        "-- With t as (the base) select only live rows;",
        "-- Call finance (they own this);",
        "-- select rows;",
    ]:
        with subtests.test(prose=prose):
            source = f"{prose}\nSELECT 1;\n"

            assert _fix(source, _CRUFT) == source


def test_an_unnamed_constraint_does_not_meet_another_kind_with_its_default_name(subtests: pytest.Subtests) -> None:
    for named, added in [
        ("seat_a_key FOREIGN KEY (b) REFERENCES row (id)", "UNIQUE (a)"),
        ("seat_a_not_null FOREIGN KEY (b) REFERENCES row (id)", "PRIMARY KEY (a)"),
        ("seat_a_check FOREIGN KEY (b) REFERENCES row (id)", "CHECK (a > 0)"),
        ("seat_pkey UNIQUE (b)", "PRIMARY KEY (a)"),
    ]:
        with subtests.test(named=named):
            source = f"CREATE TABLE seat (a INT, b INT, CONSTRAINT {named});\nALTER TABLE seat ADD {added};\n"

            assert _fix(source, _KEYS) == source


def test_an_unnamed_constraint_moves_beside_a_named_constraint(subtests: pytest.Subtests) -> None:
    for named, added in [
        ("seat_pkey PRIMARY KEY (a)", "UNIQUE (b)"),
        ("seat_pkey PRIMARY KEY (a)", "CHECK (b > 0)"),
        ("seat_pkey PRIMARY KEY (a)", "FOREIGN KEY (b) REFERENCES row (id)"),
        ("seat_b_fkey FOREIGN KEY (b) REFERENCES row (id)", "PRIMARY KEY (a)"),
        ("seat_b_fkey FOREIGN KEY (b) REFERENCES row (id)", "CHECK (a > 0)"),
    ]:
        columns = f"a INT, b INT, CONSTRAINT {named}"
        with subtests.test(named=named, added=added):
            source = f"CREATE TABLE seat ({columns});\nALTER TABLE seat ADD {added};\n"

            assert _fix(source, _KEYS) == f"CREATE TABLE seat ({columns},\n    {added});\n"
