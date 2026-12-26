from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel, Diagnostic
from sarj_sql_lint.rules.no_empty_string_default_sql import NoEmptyStringDefaultSql


_PATH = Path("supabase/migrations/001_group.sql")


def test_documented_examples() -> None:
    verify_native_rule(NoEmptyStringDefaultSql, analyze)


@pytest.mark.parametrize(
    ("ddl", "expected_col"),
    [
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT NOT NULL DEFAULT '');", "description"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, note VARCHAR(255) NOT NULL DEFAULT '');", "note"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, code CHAR(4) NOT NULL DEFAULT '');", "code"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, note TEXT NOT NULL DEFAULT ''::TEXT);", "note"),
        ("CREATE TABLE team_group (id UUID PRIMARY KEY, note TEXT DEFAULT '');", "note"),
        ("ALTER TABLE team_group ADD COLUMN description TEXT NOT NULL DEFAULT '';", "description"),
        ("ALTER TABLE team_group ADD COLUMN IF NOT EXISTS summary TEXT NOT NULL DEFAULT '';", "summary"),
        ("ALTER TABLE team_group ALTER COLUMN summary SET DEFAULT '';", "summary"),
        ("ALTER TABLE team_group ALTER note SET NOT NULL, ALTER summary SET DEFAULT ''::TEXT;", "summary"),
    ],
)
def test_flags_empty_string_default(ddl: str, expected_col: str) -> None:
    findings = NoEmptyStringDefaultSql().check(_PATH, ddl)
    assert len(findings) == 1
    assert findings[0].code == "SARJ147"
    assert findings[0].severity is DefaultLevel.ERROR
    assert f"`{expected_col}`" in findings[0].message


def test_accepts_nullable_non_empty_or_non_text_defaults(subtests: pytest.Subtests) -> None:
    for ddl in [
        "CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT);",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT NOT NULL);",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, description TEXT DEFAULT NULL);",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, status TEXT NOT NULL DEFAULT 'active');",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, tags TEXT[] NOT NULL DEFAULT '{}');",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, payload JSONB NOT NULL DEFAULT '{}');",
        "CREATE TABLE team_group (id UUID PRIMARY KEY, derived TEXT GENERATED ALWAYS AS ('') STORED);",
        "ALTER TABLE team_group ALTER COLUMN status SET DEFAULT 'active';",
        "ALTER TABLE team_group ALTER COLUMN description DROP DEFAULT;",
        "ALTER TABLE team_group ALTER COLUMN attributes SET DEFAULT ''::hstore;",
        "CREATE TABLE team_group (icon BYTEA);\nALTER TABLE team_group ALTER COLUMN icon SET DEFAULT '';",
        """CREATE TABLE "Group" ("dName" TEXT DEFAULT '');\nALTER TABLE "Group" ALTER COLUMN "dName" DROP DEFAULT;""",
    ]:
        with subtests.test(ddl=ddl):
            assert NoEmptyStringDefaultSql().check(_PATH, ddl) == []


def test_excludes_clickhouse_and_down_migrations() -> None:
    ch_sql = "-- dialect: clickhouse\nCREATE TABLE t (note String DEFAULT '') ENGINE = MergeTree ORDER BY note;\n"
    assert NoEmptyStringDefaultSql().check(Path("clickhouse/migrations/001_t.sql"), ch_sql) == []
    down_sql = "-- migrate:up\nSELECT 1;\n-- migrate:down\nALTER TABLE t ADD COLUMN note TEXT NOT NULL DEFAULT '';\n"
    assert NoEmptyStringDefaultSql().check(Path("migrations/001_t.sql"), down_sql) == []


_DECLARATIONS = (
    "CREATE TABLE team_group (id UUID PRIMARY KEY, name TEXT, description TEXT NOT NULL DEFAULT '');",
    "ALTER TABLE team_group ADD COLUMN name TEXT, ADD COLUMN description TEXT NOT NULL DEFAULT '';",
    "ALTER TABLE team_group ALTER COLUMN description SET DEFAULT '';",
)


@pytest.mark.parametrize("declaration", _DECLARATIONS)
@pytest.mark.parametrize(
    "later",
    [
        ("ALTER TABLE public.team_group ALTER COLUMN description DROP DEFAULT;",),
        ("ALTER TABLE team_group ALTER description SET DEFAULT 'none';",),
        ("ALTER TABLE team_group ALTER description SET DEFAULT '''';",),
        ("ALTER TABLE team_group RENAME TO squad;", "ALTER TABLE squad ALTER COLUMN description DROP DEFAULT;"),
        ("ALTER TABLE team_group DROP COLUMN description;",),
        ("DROP TABLE team_group;",),
    ],
    ids=["dropped", "replaced", "replaced-by-quote", "renamed-then-dropped", "column-dropped", "table-dropped"],
)
def test_accepts_a_default_that_a_later_migration_removes(
    tmp_path: Path, declaration: str, later: tuple[str, ...]
) -> None:
    assert _check_migrations(tmp_path, declaration, later) == []


@pytest.mark.parametrize("declaration", _DECLARATIONS)
@pytest.mark.parametrize(
    "later",
    [
        ("ALTER TABLE team_group ALTER COLUMN name DROP DEFAULT;",),
        ("ALTER TABLE squad ALTER COLUMN description DROP DEFAULT;",),
        ("ALTER TABLE team_group ALTER COLUMN description DROP NOT NULL;",),
        ("SELECT 1;\n-- migrate:down\nALTER TABLE team_group ALTER COLUMN description DROP DEFAULT;",),
    ],
    ids=["other-column", "other-table", "nullable", "rollback-only"],
)
def test_reports_a_default_that_no_later_migration_removes(
    tmp_path: Path, declaration: str, later: tuple[str, ...]
) -> None:
    [finding] = _check_migrations(tmp_path, declaration, later)
    assert finding.col == declaration.index("description") + 1


@pytest.mark.parametrize("declaration", _DECLARATIONS)
@pytest.mark.parametrize(
    "default",
    ["''", "''::character varying(20)", "(''::text)", "CAST('' AS TEXT)"],
    ids=["plain", "cast-operator", "parenthesized", "cast-function"],
)
def test_reports_an_empty_default_where_it_was_last_set(tmp_path: Path, declaration: str, default: str) -> None:
    last = f"ALTER TABLE team_group ALTER COLUMN description SET DEFAULT {default};"
    assert _check_migrations(tmp_path, declaration, (last,)) == []
    path = tmp_path / "migrations" / "002_group.sql"
    [finding] = NoEmptyStringDefaultSql().check(path, path.read_text(encoding="utf-8"))
    assert finding.line == 2


def test_accepts_a_backfill_default_dropped_in_the_same_migration() -> None:
    source = f"{_DECLARATIONS[1]}\nALTER TABLE team_group ALTER COLUMN description DROP DEFAULT;"
    assert NoEmptyStringDefaultSql().check(_PATH, source) == []


@pytest.mark.parametrize("directory", ["down", "rollback", "Rollbacks"])
def test_skips_a_rollback_directory(directory: str) -> None:
    path = Path("down/supabase/migrations", directory, "002_group.sql")
    assert NoEmptyStringDefaultSql().check(path, _DECLARATIONS[2]) == []
    assert len(NoEmptyStringDefaultSql().check(Path("down/supabase/migrations/002_group.sql"), _DECLARATIONS[2])) == 1


def test_skips_a_rollback_that_restores_a_default() -> None:
    source = f"-- +goose Up\nSELECT 1;\n-- +goose Down\n{_DECLARATIONS[2]}"
    assert NoEmptyStringDefaultSql().check(_PATH, source) == []


def _check_migrations(tmp_path: Path, declaration: str, later: tuple[str, ...]) -> list[Diagnostic]:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for index, source in enumerate((declaration, *later), start=1):
        (migrations / f"{index:03}_group.sql").write_text(f"-- migrate:up\n{source}\n", encoding="utf-8")
    path = migrations / "001_group.sql"
    return NoEmptyStringDefaultSql().check(path, path.read_text(encoding="utf-8"))
