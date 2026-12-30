from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.prefer_uuidv7_default import PreferUuidv7Default


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


def _check(source: str) -> list[Diagnostic]:
    return PreferUuidv7Default().check(Path("migration.sql"), source)


_PUBLIC_EXAMPLES = PreferUuidv7Default.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(PreferUuidv7Default().check(Path(example.focus_path), example.focus_source)) == example.expected_count


_LEGACY_UUID_CALL = "gen_random_uuid()"
_OSSP_UUID_NAME = "uuid_generate_v4"


def _legacy_uuid_sql(template: str) -> str:
    return template.replace("__LEGACY_UUID_CALL__", _LEGACY_UUID_CALL)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            f"CREATE TABLE IF NOT EXISTS call (id UUID PRIMARY KEY DEFAULT {_LEGACY_UUID_CALL});",
            id="create-table-default",
        ),
        pytest.param(
            f"ALTER TABLE call ALTER COLUMN id SET DEFAULT {_LEGACY_UUID_CALL};",
            id="alter-column-default",
        ),
        pytest.param(
            _legacy_uuid_sql("INSERT INTO call (id) VALUES (__LEGACY_UUID_CALL__) ON CONFLICT DO NOTHING;"),
            id="insert-values",
        ),
        pytest.param(f"SELECT {_LEGACY_UUID_CALL.upper()};", id="uppercase"),
        pytest.param(f"SELECT {_LEGACY_UUID_CALL.replace('(', ' (')};", id="space-before-paren"),
        pytest.param(f"SELECT {_LEGACY_UUID_CALL.replace('(', '\n (')};", id="newline-before-paren"),
        pytest.param(f"SELECT {_LEGACY_UUID_CALL.replace('(', ' /* call */\n (')};", id="comment-before-paren"),
    ],
)
def test_flags_gen_random_uuid(source: str):
    diags = _check(source)
    assert len(diags) == 1
    assert diags[0].code == "SARJ109"
    assert "uuidv7()" in diags[0].message


def test_reports_each_occurrence():
    src = f"CREATE TABLE t (\n  a UUID DEFAULT {_LEGACY_UUID_CALL},\n  b UUID DEFAULT {_LEGACY_UUID_CALL}\n);"
    assert [d.line for d in _check(src)] == [2, 3]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("CREATE TABLE t (id UUID PRIMARY KEY DEFAULT uuidv7());", id="already-uuidv7"),
        pytest.param("-- was DEFAULT gen_random_uuid()\nSELECT 1;", id="line-comment"),
        pytest.param("/* DEFAULT gen_random_uuid() */\nSELECT 1;", id="block-comment"),
        pytest.param("INSERT INTO note (body) VALUES ('gen_random_uuid()');", id="quoted-value"),
        pytest.param('SELECT "gen_random_uuid()" FROM t;', id="quoted-identifier"),
        pytest.param("SELECT gen_random_uuid_v7();", id="different-identifier"),
    ],
)
def test_allows(source: str):
    assert _check(source) == []


def test_dollar_quoted_body_is_masked():
    src = "CREATE FUNCTION f() RETURNS text AS $$ SELECT 'gen_random_uuid()' $$ LANGUAGE sql;"
    assert _check(src) == []


def test_column_is_one_based():
    assert _check(f"SELECT {_LEGACY_UUID_CALL};")[0].col == 8


def test_multiline_call_keeps_the_function_name_location() -> None:
    source = f"SELECT\n  {_LEGACY_UUID_CALL.replace('(', '\n (')};"
    assert [(item.line, item.col) for item in _check(source)] == [(2, 3)]


@pytest.mark.parametrize(
    "source",
    ["SELECT 'gen_random_uuid\n ()';", 'SELECT "gen_random_uuid\n ()" FROM t;', "/* gen_random_uuid\n () */ SELECT 1;"],
)
def test_multiline_call_text_in_noncode_is_preserved(source: str) -> None:
    assert _check(source) == []


def test_flags_schema_qualified_gen_random_uuid():
    assert len(_check(f"SELECT public.{_LEGACY_UUID_CALL};")) == 1


def test_quoted_builtin_function_preserves_detection_and_position() -> None:
    source = 'SELECT "gen_random_uuid"();'
    findings = _check(source)
    assert len(findings) == 1
    assert (findings[0].line, findings[0].col) == (1, 8)


@pytest.mark.parametrize(
    "source", ['SELECT "GEN_RANDOM_UUID"();', 'SELECT "gen_random_uuid()" FROM note;', "SELECT 'gen_random_uuid()';"]
)
def test_case_sensitive_function_and_quoted_call_decoys_are_inert(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize("call", ['"gen_random_uuid"()', 'public."gen_random_uuid"\n/* call */ ()'])
def test_flags_a_quoted_native_function_call(call: str) -> None:
    [finding] = _check(f"SELECT {call};")
    assert finding.line == 1


@pytest.mark.parametrize(
    "source",
    [
        'SELECT "GEN_RANDOM_UUID"();',
        'SELECT "gen_random_uuid" FROM item;',
        'SELECT "gen_random_uuid()" FROM item;',
        "SELECT 'gen_random_uuid()';",
    ],
)
def test_does_not_confuse_a_quoted_name_or_value_with_the_native_call(source: str) -> None:
    assert _check(source) == []


def test_dollar_identifier_suffix_does_not_become_a_native_uuid_call() -> None:
    assert _check("SELECT custom$gen_random_uuid();") == []


@pytest.mark.parametrize("prefix", ["α", "café", "a\u0301", "😀", "custom$"])
def test_custom_identifier_suffix_is_not_the_native_uuid_function(prefix: str) -> None:
    assert _check(f"SELECT {prefix}gen_random_uuid();") == []
    assert len(_check(f"SELECT {prefix}.gen_random_uuid();")) == 1


@pytest.mark.parametrize("name", ["gen_random_uu\u0130d", "gen_random_uuid\u00a0"])
def test_unicode_function_names_are_not_native_uuid_calls(name: str) -> None:
    assert PreferUuidv7Default().check(Path("queries.sql"), f"SELECT {name}();") == []


@pytest.mark.parametrize(
    "source",
    [
        f"CREATE TABLE role (id UUID PRIMARY KEY DEFAULT {_OSSP_UUID_NAME.upper()}());",
        f"SELECT public.{_OSSP_UUID_NAME} ();",
        'SELECT "uuid_generate_v4"();',
    ],
)
def test_flags_uuid_ossp_random_uuid(source: str) -> None:
    [finding] = _check(source)
    assert "uuid_generate_v4()" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        "SELECT uuid_generate_v1mc();",
        "SELECT uuid_generate_v4_custom();",
        'SELECT "UUID_GENERATE_V4"();',
        "SELECT 'uuid_generate_v4()';",
        "SELECT custom$uuid_generate_v4();",
        "-- uuid_generate_v4()\nSELECT 1;",
        "/* uuid_generate_v4() */ SELECT 1;",
    ],
)
def test_uuid_ossp_decoys_remain_allowed(source: str) -> None:
    assert _check(source) == []


def test_existing_random_uuid_message_is_preserved() -> None:
    [finding] = _check(f"SELECT {_LEGACY_UUID_CALL};")
    assert finding.message == (
        "`gen_random_uuid()` generates a random UUIDv4 — use `uuidv7()` (Postgres 18). "
        "Random keys scatter inserts across every B-tree leaf page; UUIDv7 is "
        "time-ordered, so inserts append to the index's right edge."
    )


def test_flags_postgres_18_uuidv4() -> None:
    [finding] = _check('CREATE TABLE role (id UUID DEFAULT UUIDV4(), "uuidv4" TEXT);')
    assert "`uuidv4()`" in finding.message


_DECLARATIONS = (
    f"CREATE TABLE job (key UUID DEFAULT uuidv7(), id UUID PRIMARY KEY DEFAULT {_LEGACY_UUID_CALL}, size INTEGER);",
    f"ALTER TABLE job ADD COLUMN size INTEGER, ADD COLUMN id UUID NOT NULL DEFAULT {_LEGACY_UUID_CALL};",
)


_SWEEP = """DO $$
DECLARE
    ddl text;
BEGIN
    SELECT string_agg(
        format('ALTER TABLE %I.%I ALTER COLUMN %I SET DEFAULT uuidv7();',
               table_schema, table_name, column_name),
        ' '
    )
    INTO ddl
    FROM information_schema.columns
    WHERE table_schema = 'public' AND column_default = 'gen_random_uuid()';
    IF ddl IS NOT NULL THEN
        EXECUTE ddl;
    END IF;
END $$;"""
_LOOP_SWEEP = """DO $sweep$
DECLARE col record;
BEGIN
    FOR col IN SELECT * FROM information_schema.columns
        WHERE table_schema = 'public' AND column_default = 'gen_random_uuid()' LOOP
        EXECUTE format('ALTER TABLE %I.%I ALTER COLUMN %I SET DEFAULT uuidv7()',
                       col.table_schema, col.table_name, col.column_name);
    END LOOP;
END $sweep$;"""


@pytest.mark.parametrize("declaration", _DECLARATIONS)
@pytest.mark.parametrize(
    "later",
    [
        ("ALTER TABLE public.job ALTER COLUMN size TYPE BIGINT, ALTER id SET DEFAULT UUIDV7();",),
        ("ALTER TABLE job ALTER COLUMN id DROP DEFAULT;",),
        ("ALTER TABLE job RENAME TO task;", "ALTER TABLE task ALTER COLUMN id SET DEFAULT uuidv7();"),
        ("ALTER TABLE job DROP COLUMN id;",),
        ("DROP TABLE job;",),
        (_SWEEP,),
        (_LOOP_SWEEP,),
        ("ALTER TABLE job RENAME TO task;", _SWEEP),
        ("CREATE TABLE job_new (LIKE job INCLUDING ALL);\nDROP TABLE job;\nALTER TABLE job_new RENAME TO job;", _SWEEP),
        ("CREATE TABLE job_new (LIKE job INCLUDING ALL EXCLUDING DEFAULTS);\nDROP TABLE job;",),
        (
            "CREATE TABLE backup (LIKE job INCLUDING DEFAULTS);",
            "ALTER TABLE job ALTER COLUMN id SET DEFAULT uuidv7();",
        ),
        ("CREATE TEMP TABLE staged (LIKE job INCLUDING DEFAULTS);\nDROP TABLE job;",),
    ],
)
def test_accepts_a_default_that_a_later_migration_replaces(
    tmp_path: Path, declaration: str, later: tuple[str, ...]
) -> None:
    assert _check_migrations(tmp_path, declaration, later) == []


@pytest.mark.parametrize("declaration", _DECLARATIONS)
@pytest.mark.parametrize(
    "later",
    [
        ("ALTER TABLE job ALTER COLUMN key SET DEFAULT uuidv7();",),
        ("ALTER TABLE task ALTER COLUMN id SET DEFAULT uuidv7();",),
        ("ALTER TABLE job ALTER COLUMN id SET NOT NULL;",),
        ("ALTER TABLE job ALTER COLUMN id SET DEFAULT uuidv4();",),
        (_SWEEP, f"ALTER TABLE job ALTER COLUMN id SET DEFAULT {_LEGACY_UUID_CALL};"),
        ("SELECT 1;\n-- migrate:down\nALTER TABLE job ALTER COLUMN id SET DEFAULT uuidv7();",),
        (f"SELECT 1;\n-- migrate:down\n{_SWEEP}",),
        (f"SELECT 1;\n-- +goose Down\n{_SWEEP}",),
        (_SWEEP.replace("'public'", "'audit'"),),
        (_SWEEP.replace("gen_random_uuid()", "uuid_generate_v4()"),),
        (_SWEEP.replace("uuidv7()", "uuidv4()"),),
        (_SWEEP.replace("uuid()';", "uuid()' AND table_name = 'task';"),),
        (_SWEEP.replace("EXECUTE ddl;", "RAISE NOTICE '%', ddl;"),),
        (_SWEEP.replace("EXECUTE ddl;", "-- EXECUTE ddl;"),),
        (_SWEEP.replace("DO $$", "CREATE FUNCTION f() RETURNS void LANGUAGE plpgsql AS $$"),),
        ("ALTER TABLE job SET SCHEMA audit;", _SWEEP),
        (_SWEEP.replace("' '\n    )", "' '\n    ) FILTER (WHERE table_name <> 'job')"),),
        (_SWEEP.replace("EXECUTE ddl;", "RAISE NOTICE 'EXECUTE ddl;';"),),
        (_LOOP_SWEEP.replace("LOOP\n", "LOOP\n        CONTINUE WHEN col.table_name = 'job';\n"),),
        ("CREATE TABLE job_new (LIKE job INCLUDING ALL);\nDROP TABLE job;\nALTER TABLE job_new RENAME TO job;",),
        ("CREATE TABLE IF NOT EXISTS job_new (LIKE public.job INCLUDING DEFAULTS, note TEXT);", "DROP TABLE job;"),
    ],
)
def test_reports_a_default_that_no_later_migration_replaces(
    tmp_path: Path, declaration: str, later: tuple[str, ...]
) -> None:
    [finding] = _check_migrations(tmp_path, declaration, later)
    assert finding.col == declaration.index(_LEGACY_UUID_CALL) + 1


def test_sweep_leaves_a_default_with_other_catalog_text(tmp_path: Path) -> None:
    declaration = f"CREATE TABLE job (id TEXT DEFAULT {_LEGACY_UUID_CALL}::TEXT, key UUID DEFAULT {_LEGACY_UUID_CALL});"
    [finding] = _check_migrations(tmp_path, declaration, (_SWEEP,))
    assert finding.col == declaration.index(_LEGACY_UUID_CALL) + 1


def test_a_replaced_default_does_not_hide_a_written_value(tmp_path: Path) -> None:
    declaration = f"{_DECLARATIONS[0]}\nINSERT INTO job (id) SELECT {_LEGACY_UUID_CALL};"
    [finding] = _check_migrations(tmp_path, declaration, (_SWEEP,))
    assert finding.line == 3


@pytest.mark.parametrize(
    ("name", "marker"),
    [
        ("001_job.sql", "-- migrate:up\nDROP TABLE job;\n-- migrate:down"),
        ("001_job.sql", "-- +goose Down"),
        ("001_job.down.sql", ""),
        ("down/001_job.sql", ""),
    ],
)
def test_skips_a_rollback_that_restores_a_default(name: str, marker: str) -> None:
    assert PreferUuidv7Default().check(Path("migrations", name), f"{marker}\n{_DECLARATIONS[0]}") == []


def _check_migrations(tmp_path: Path, declaration: str, later: tuple[str, ...]) -> list[Diagnostic]:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for index, source in enumerate((declaration, *later), start=2):
        (migrations / f"{index:03}_job.sql").write_text(f"-- migrate:up\n{source}\n", encoding="utf-8")
    path = migrations / "002_job.sql"
    return PreferUuidv7Default().check(path, path.read_text(encoding="utf-8"))
