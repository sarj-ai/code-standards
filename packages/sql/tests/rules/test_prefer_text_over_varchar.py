from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.prefer_text_over_varchar import PreferTextOverVarchar


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


def _check(source: str) -> list[Diagnostic]:
    return PreferTextOverVarchar().check(Path("migration.sql"), source)


_PUBLIC_EXAMPLES = PreferTextOverVarchar.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(PreferTextOverVarchar().check(Path(example.focus_path), example.focus_source)) == example.expected_count


def test_flags_varchar_with_length():
    src = "CREATE TABLE IF NOT EXISTS u (name VARCHAR(255) NOT NULL);"
    diags = _check(src)
    assert len(diags) == 1
    assert "TEXT" in diags[0].message


def test_flags_character_varying_with_length():
    src = "ALTER TABLE u ADD COLUMN IF NOT EXISTS bio CHARACTER VARYING(1024);"
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "type_source",
    ["CHARACTER\n VARYING(255)", "VARCHAR\n (255)", "CHARACTER /* type */\n VARYING\n (255)"],
)
def test_multiline_bounded_type_reports_its_keyword_location(type_source: str) -> None:
    source = f"CREATE TABLE users (\n  name {type_source});"
    assert [(item.line, item.col) for item in _check(source)] == [(2, 8)]


def test_reports_mixed_case_type_after_copy_payload() -> None:
    source = (
        "COPY records FROM STDIN;\n"
        "VARCHAR(255)\n"
        "\\.\n"
        "CREATE TABLE names (name CHARACTER /* keep the limit */\n"
        "  VaRyInG(100));\n"
    )
    assert [(item.line, item.col) for item in _check(source)] == [(4, 26)]


@pytest.mark.parametrize(
    "source",
    [
        "CREATE TABLE users (name CHARACTER\n VARYING);",
        "SELECT 'VARCHAR\n (255)';",
        "/* CHARACTER\n VARYING(255) */ SELECT 1;",
        "-- dialect: mysql\nCREATE TABLE users (name VARCHAR\n (255));",
    ],
)
def test_multiline_non_bounded_or_non_postgres_source_is_preserved(source: str) -> None:
    assert _check(source) == []


def test_is_case_insensitive_and_tolerates_spacing():
    src = "name varchar (64) not null"
    assert len(_check(src)) == 1


def test_flags_each_occurrence():
    src = """
CREATE TABLE IF NOT EXISTS u (
    first_name VARCHAR(50),
    last_name VARCHAR(50)
);
"""
    assert len(_check(src)) == 2


def test_allows_text():
    src = """
CREATE TABLE IF NOT EXISTS u (
    name TEXT NOT NULL CHECK (char_length(name) <= 255)
);
"""
    assert _check(src) == []


def test_allows_bare_varchar_identifier_substrings():
    src = "SELECT my_varchar(255) FROM helper_functions"
    assert _check(src) == []


def test_skips_comment_lines():
    src = """
-- VARCHAR(255) is forbidden; use TEXT
/* CHARACTER VARYING(10) too */
"""
    assert _check(src) == []


def test_skips_trailing_inline_comment():
    src = "name TEXT NOT NULL -- was VARCHAR(255)"
    assert _check(src) == []


def test_skips_varchar_inside_string_literal():
    src = "INSERT INTO doc (body) VALUES ('column type VARCHAR(255)');"
    assert _check(src) == []


def test_allows_varchar_in_mysql():
    src = """
CREATE TABLE `deployments` (
  `id` varchar(256) NOT NULL,
  `runtime` varchar(256) NOT NULL DEFAULT 'node'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""
    assert _check(src) == []


def test_allows_varchar_in_sqlite():
    src = "CREATE TABLE `t` (`name` varchar(64) NOT NULL, `id` integer AUTOINCREMENT);"
    assert _check(src) == []


def test_flags_varchar_with_no_dialect_marker():
    src = 'CREATE TABLE "users" (email VARCHAR(255) NOT NULL);'
    assert len(_check(src)) == 1


def test_allows_varchar_in_a_pg_dump_snapshot():
    src = """
-- PostgreSQL database dump
-- Dumped by pg_dump version 16.2
CREATE TABLE public.users (email character varying(255));
"""
    assert PreferTextOverVarchar().check(Path("migration.sql"), src) == []


def test_generated_migration_is_redirected_not_silenced(tmp_path: Path) -> None:
    root = tmp_path / "prisma" / "migrations"
    (root / "20240101000000_init").mkdir(parents=True)
    (root / "migration_lock.toml").write_text('provider = "postgresql"\n')
    migration = root / "20240101000000_init" / "migration.sql"
    src = 'CREATE TABLE "User" ("email" VARCHAR(255) NOT NULL);'
    migration.write_text(src)

    diags = PreferTextOverVarchar().check(migration, src)
    assert len(diags) == 1
    assert "schema.prisma" in diags[0].message


@pytest.mark.parametrize("type_name", ["VARCHAR", "CHARACTER\nVARYING", "CHAR VARYING"])
def test_flags_multiline_length_limited_type(type_name: str) -> None:
    source = f"CREATE TABLE users (\n  name {type_name}\n  /* maximum length */ (255) NOT NULL\n);"
    [finding] = _check(source)
    assert finding.line == 2
    assert finding.col == 8


@pytest.mark.parametrize(
    "source",
    [
        "SELECT custom.varchar(255);",
        'SELECT custom."varchar"(255);',
        "SELECT varchar(255);",
        "CREATE TABLE t (value app.varchar(32));",
        'CREATE TABLE t (value "App"."varchar"(32));',
        'CREATE TABLE t (value "VARCHAR"(32));',
    ],
)
def test_function_and_custom_type_names_do_not_prove_a_bounded_builtin(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize("type_name", ['"varchar"', "pg_catalog.varchar", '"pg_catalog"."varchar"'])
def test_proven_quoted_and_catalog_bounded_builtins_report(type_name: str) -> None:
    source = f"CREATE TABLE t (value {type_name}(32));"
    [finding] = _check(source)
    assert finding.line == 1
    assert finding.col == source.index("varchar") + 1


@pytest.mark.parametrize(
    "source",
    [
        'CREATE TABLE "événements" ("résumé" VARCHAR(32));',
        "SELECT varchar, value::VARCHAR(32) FROM records;",
        "SELECT app.varchar(255), value::VARCHAR(32) FROM records;",
    ],
)
def test_bounded_builtin_location_survives_identifiers_functions_and_unicode(source: str) -> None:
    [finding] = _check(source)
    assert (finding.line, finding.col) == (1, source.index("VARCHAR") + 1)


_DECLARATIONS = (
    "CREATE TABLE job (id UUID, name VARCHAR(50) NOT NULL DEFAULT 'a'::VARCHAR(9));",
    "ALTER TABLE job ADD COLUMN size INTEGER, ADD COLUMN name CHARACTER VARYING(50) DEFAULT 'a'::VARCHAR(9);",
)


@pytest.mark.parametrize("declaration", _DECLARATIONS)
@pytest.mark.parametrize(
    "later",
    [
        ("ALTER TABLE public.job ALTER COLUMN size TYPE BIGINT, ALTER name SET DATA TYPE TEXT USING name::TEXT;",),
        ("ALTER TABLE job RENAME TO task;", "ALTER TABLE task ALTER COLUMN name TYPE TEXT;"),
        ("ALTER TABLE job SET SCHEMA old;", "ALTER TABLE IF EXISTS old.job ALTER COLUMN name TYPE TEXT;"),
        ("DO $$ BEGIN IF TRUE THEN ALTER TABLE job ALTER COLUMN name TYPE TEXT; END IF; END $$;",),
        ("ALTER TABLE job DROP COLUMN name;",),
        ("DROP TABLE job;",),
    ],
)
def test_accepts_a_column_type_that_a_later_migration_replaces(
    tmp_path: Path, declaration: str, later: tuple[str, ...]
) -> None:
    [cast] = _check_migrations(tmp_path, declaration, later)
    assert cast.col == declaration.rindex("VARCHAR") + 1


@pytest.mark.parametrize("declaration", _DECLARATIONS)
@pytest.mark.parametrize(
    "later",
    [
        "ALTER TABLE job ALTER COLUMN title TYPE TEXT;",
        "ALTER TABLE task ALTER COLUMN name TYPE TEXT;",
        "ALTER TABLE old.job ALTER COLUMN name TYPE TEXT;",
        "ALTER TABLE job ALTER COLUMN name SET NOT NULL;",
        "SELECT 1;\n-- migrate:down\nALTER TABLE job ALTER COLUMN name TYPE TEXT;",
    ],
)
def test_reports_a_column_type_that_no_later_migration_replaces(tmp_path: Path, declaration: str, later: str) -> None:
    assert len(_check_migrations(tmp_path, declaration, (later,))) == 2


@pytest.mark.parametrize("replaced", ["CHAR VARYING(50)", '"VARCHAR"(50)'], ids=["char-varying", "custom-type"])
def test_reports_the_next_column_when_only_the_first_is_replaced(tmp_path: Path, replaced: str) -> None:
    declaration = f"CREATE TABLE job (name {replaced}, title VARCHAR(9));"
    [finding] = _check_migrations(tmp_path, declaration, ("ALTER TABLE job ALTER COLUMN name TYPE TEXT;",))
    assert finding.col == declaration.rindex("VARCHAR") + 1


def _check_migrations(tmp_path: Path, declaration: str, later: tuple[str, ...]) -> list[Diagnostic]:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for index, source in enumerate((declaration, *later), start=2):
        (migrations / f"{index:03}_job.sql").write_text(f"-- migrate:up\n{source}\n", encoding="utf-8")
    path = migrations / "002_job.sql"
    return PreferTextOverVarchar().check(path, path.read_text(encoding="utf-8"))
