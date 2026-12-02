from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.require_fk_on_delete import RequireFkOnDelete


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic


_PATH = "migrations/20260101000000_child.sql"


def _check(source: str, path: str = _PATH) -> list[Diagnostic]:
    if "migrate:" not in source and "database dump" not in source:
        source = f"-- migrate:up\n{source}"
    return RequireFkOnDelete().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(RequireFkOnDelete, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "CREATE TABLE child (id BIGINT PRIMARY KEY, parent_id BIGINT REFERENCES parent);", id="inline-bare"
        ),
        pytest.param("CREATE TABLE child (parent_id BIGINT NOT NULL REFERENCES parent (id));", id="inline-columns"),
        pytest.param(
            "CREATE TABLE IF NOT EXISTS child (\n  parent_id BIGINT,\n  FOREIGN KEY (parent_id) REFERENCES app.parent(id)\n);",
            id="table-constraint",
        ),
        pytest.param("ALTER TABLE child ADD COLUMN parent_id BIGINT REFERENCES parent (id);", id="add-column"),
        pytest.param(
            "ALTER TABLE ONLY child ADD CONSTRAINT child_parent_fk FOREIGN KEY (parent_id) REFERENCES parent (id) NOT VALID;",
            id="add-constraint-not-valid",
        ),
        pytest.param(
            "ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES parent ON UPDATE CASCADE;", id="update-only"
        ),
        pytest.param(
            "ALTER TABLE child ADD CONSTRAINT c FOREIGN KEY (a, b) REFERENCES parent (a, b) MATCH FULL DEFERRABLE INITIALLY DEFERRED;",
            id="composite-attributes",
        ),
        pytest.param('CREATE TABLE child (parent_id UUID REFERENCES "Parent" ("Id"));', id="quoted-target"),
        pytest.param("create table child (parent_id bigint references parent);", id="lowercase"),
        pytest.param("CREATE UNLOGGED TABLE child (parent_id BIGINT REFERENCES parent);", id="unlogged"),
    ],
)
def test_flags_reference_without_delete_action(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ133"
    assert findings[0].severity is DefaultLevel.WARNING
    assert "ON DELETE" in findings[0].message


@pytest.mark.parametrize(
    "action",
    [
        "ON DELETE CASCADE",
        "ON DELETE SET NULL",
        "ON DELETE SET NULL (parent_id)",
        "ON DELETE SET DEFAULT",
        "ON DELETE RESTRICT",
        "ON DELETE NO ACTION",
        "ON UPDATE CASCADE ON DELETE CASCADE",
        "MATCH SIMPLE ON DELETE CASCADE",
        "on delete cascade",
        "ON\n  DELETE\n  CASCADE",
        "/* owned */ ON DELETE CASCADE",
    ],
)
def test_accepts_explicit_delete_action(action: str) -> None:
    assert (
        _check(f"ALTER TABLE child ADD CONSTRAINT c FOREIGN KEY (parent_id) REFERENCES parent (id) {action} NOT VALID;")
        == []
    )
    assert _check(f"CREATE TABLE child (parent_id BIGINT REFERENCES parent {action});") == []


def test_reports_each_reference_separately() -> None:
    source = (
        "CREATE TABLE child (\n"
        "  owner_id BIGINT REFERENCES owner ON DELETE CASCADE,\n"
        "  creator_id BIGINT REFERENCES account,\n"
        "  editor_id BIGINT REFERENCES account (id)\n"
        ");\n"
    )
    assert [(finding.line, finding.col) for finding in _check(source)] == [(4, 21), (5, 20)]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("GRANT REFERENCES ON parent TO app_role;", id="grant-privilege"),
        pytest.param("REVOKE REFERENCES ON parent FROM app_role;", id="revoke-privilege"),
        pytest.param("COMMENT ON COLUMN child.parent_id IS 'REFERENCES parent';", id="string-literal"),
        pytest.param("-- REFERENCES parent\nSELECT 1;", id="comment"),
        pytest.param('CREATE TABLE child ("references" TEXT);', id="quoted-column-name"),
        pytest.param(
            "DO $$ BEGIN EXECUTE 'ALTER TABLE child ADD FOREIGN KEY (p) REFERENCES parent'; END $$;",
            id="dynamic-sql",
        ),
        pytest.param("ALTER TABLE child DROP CONSTRAINT child_parent_fk;", id="drop-constraint"),
        pytest.param("ALTER TABLE child VALIDATE CONSTRAINT child_parent_fk;", id="validate-constraint"),
    ],
)
def test_ignores_non_foreign_key_references(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'c') THEN\n"
            "    ALTER TABLE child ADD CONSTRAINT c FOREIGN KEY (parent_id) REFERENCES parent (id) NOT VALID;\n"
            "END IF;",
            id="guarded-add-constraint",
        ),
        pytest.param("ALTER TABLE child ADD COLUMN parent_id BIGINT REFERENCES parent;", id="plain-body"),
        pytest.param(
            "ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES parent;\n"
            "EXCEPTION WHEN duplicate_object THEN NULL;",
            id="exception-handler",
        ),
    ],
)
def test_flags_static_ddl_inside_do_block(body: str) -> None:
    assert len(_check(f"DO $$\nBEGIN\n{body}\nEND $$;\n")) == 1


def test_accepts_static_ddl_inside_do_block_with_delete_action() -> None:
    source = (
        "DO $$\nBEGIN\nIF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'c') THEN\n"
        "ALTER TABLE child ADD CONSTRAINT c FOREIGN KEY (parent_id) REFERENCES parent (id) ON DELETE SET NULL NOT VALID;\n"
        "END IF;\nEND $$;\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "header",
    [
        pytest.param("CREATE FUNCTION add_child_fk() RETURNS void LANGUAGE plpgsql AS $$", id="create-function"),
        pytest.param(
            "CREATE OR REPLACE PROCEDURE add_child_fk() LANGUAGE plpgsql AS $body$", id="create-or-replace-procedure"
        ),
    ],
)
def test_ignores_ddl_inside_function_body(header: str) -> None:
    tag = header.rsplit(" ", 1)[1]
    source = (
        f"{header}\nBEGIN\n"
        "PERFORM 1;\n"
        "ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES parent (id);\n"
        f"END {tag};\n"
    )
    assert _check(source) == []


def test_flags_do_block_after_function_definition() -> None:
    source = (
        "CREATE FUNCTION noop() RETURNS void LANGUAGE plpgsql AS $$\nBEGIN\nPERFORM 1;\nEND $$;\n"
        "DO $$\nBEGIN\nPERFORM 1;\n"
        "ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES parent (id);\n"
        "END $$;\n"
    )
    assert [finding.line for finding in _check(source)] == [9]


def test_ignores_dbmate_down_section_that_restores_previous_constraint() -> None:
    source = (
        "-- migrate:up\n"
        "ALTER TABLE child DROP CONSTRAINT child_parent_fk;\n"
        "ALTER TABLE child ADD CONSTRAINT child_parent_fk FOREIGN KEY (parent_id) REFERENCES parent (id) ON DELETE CASCADE;\n"
        "\n"
        "-- migrate:down\n"
        "ALTER TABLE child DROP CONSTRAINT child_parent_fk;\n"
        "ALTER TABLE child ADD CONSTRAINT child_parent_fk FOREIGN KEY (parent_id) REFERENCES parent (id);\n"
    )
    assert _check(source) == []


def test_still_checks_dbmate_up_section() -> None:
    source = (
        "-- migrate:up\n"
        "ALTER TABLE child ADD COLUMN parent_id BIGINT REFERENCES parent (id);\n"
        "-- migrate:down\n"
        "ALTER TABLE child DROP COLUMN parent_id;\n"
    )
    assert [finding.line for finding in _check(source)] == [2]


@pytest.mark.parametrize(
    "path",
    [
        "migrations/000002_child.down.sql",
        "queries/child.sql",
        "testdata/migrations/001_child.sql",
        "fixtures/migrations/001_child.sql",
        "clickhouse/migrations/001_child.sql",
    ],
)
def test_ignores_paths_outside_authored_postgres_migrations(path: str) -> None:
    assert _check("CREATE TABLE child (parent_id BIGINT REFERENCES parent);", path) == []


@pytest.mark.parametrize(
    "path",
    [
        "migrations/20261130000000_roll_down.sql",
        "migrations/20261130000000_shutdown.sql",
        "migrations/20261130000000_cool-down.sql",
    ],
)
def test_checks_up_section_of_migration_whose_name_ends_in_down(path: str) -> None:
    source = (
        "-- migrate:up\n"
        "ALTER TABLE child ADD COLUMN parent_id BIGINT REFERENCES parent (id);\n"
        "-- migrate:down\n"
        "ALTER TABLE child DROP COLUMN parent_id;\n"
    )
    assert [finding.line for finding in _check(source, path)] == [2]


def test_ignores_down_section_of_migration_whose_name_ends_in_down() -> None:
    source = (
        "-- migrate:up\n"
        "ALTER TABLE child DROP COLUMN parent_id;\n"
        "-- migrate:down\n"
        "ALTER TABLE child ADD COLUMN parent_id BIGINT REFERENCES parent (id);\n"
    )
    assert _check(source, "migrations/20261130000000_roll_down.sql") == []


def test_ignores_schema_dump() -> None:
    source = (
        "--\n-- PostgreSQL database dump\n--\n\n"
        "ALTER TABLE ONLY public.child\n    ADD CONSTRAINT child_parent_fk FOREIGN KEY (parent_id) REFERENCES public.parent(id);\n"
    )
    assert _check(source, "migrations/schema.sql") == []
