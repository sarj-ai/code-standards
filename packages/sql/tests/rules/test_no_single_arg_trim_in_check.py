from pathlib import Path
from typing import TYPE_CHECKING

from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_single_arg_trim_in_check import NoSingleArgTrimInCheck


if TYPE_CHECKING:
    import pytest


_MIGRATION = Path("supabase/migrations/20270102000000_check_trim.sql")


def test_flags_single_arg_trim_forms_in_check_constraints(subtests: pytest.Subtests) -> None:
    rule = NoSingleArgTrimInCheck()
    cases = (
        (
            "inline-btrim",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (btrim(name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "inline-ltrim",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (ltrim(name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "inline-rtrim",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (rtrim(name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "inline-trim",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (trim(name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "trim-both-from",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (TRIM(BOTH FROM name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "trim-leading-from",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (TRIM(LEADING FROM name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "trim-trailing-from",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (TRIM(TRAILING FROM name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "trim-bare-from",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (TRIM(FROM name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "trim-both-nested-block-comment-from",
            "CREATE TABLE t (name TEXT NOT NULL CHECK (TRIM(BOTH /* a /* b */ c */ FROM name) <> ''));\n",
            [(1, 43)],
        ),
        (
            "trim-case-distinct-from",
            "CREATE TABLE t (name TEXT CHECK (TRIM(CASE WHEN name IS DISTINCT FROM '' THEN name END) <> ''));\n",
            [(1, 34)],
        ),
        (
            "btrim-array-subscript",
            "CREATE TABLE t (tags TEXT[] CHECK (btrim(ARRAY['a', 'b'][1]) <> ''));\n",
            [(1, 36)],
        ),
        (
            "quoted-semicolon-table-name",
            "CREATE TABLE \"a;b\" (name TEXT CHECK (btrim(name) <> ''));\n",
            [(1, 38)],
        ),
        (
            "nested-length-trim",
            "CREATE TABLE t (name TEXT NOT NULL, CONSTRAINT c CHECK (LENGTH(TRIM(name)) BETWEEN 1 AND 100));\n",
            [(1, 64)],
        ),
        (
            "nested-char-length-btrim",
            "CREATE TABLE t (name TEXT CHECK (name IS NULL OR char_length(btrim(name)) BETWEEN 1 AND 128));\n",
            [(1, 62)],
        ),
        (
            "pg-catalog-btrim",
            "CREATE TABLE t (name TEXT CHECK (pg_catalog.btrim(name) <> ''));\n",
            [(1, 34)],
        ),
        (
            "quoted-pg-catalog-btrim",
            'CREATE TABLE t (name TEXT CHECK ("pg_catalog"."btrim"(name) <> \'\'));\n',
            [(1, 34)],
        ),
        (
            "quoted-lowercase-btrim",
            "CREATE TABLE t (name TEXT CHECK (\"btrim\"(name) <> ''));\n",
            [(1, 34)],
        ),
        (
            "alter-table-add-constraint",
            "ALTER TABLE t ADD CONSTRAINT t_name_check CHECK (BTRIM(name) <> '') NOT VALID;\n",
            [(1, 50)],
        ),
        (
            "alter-table-add-column",
            "ALTER TABLE t ADD COLUMN name TEXT CHECK (TRIM(name) <> '');\n",
            [(1, 43)],
        ),
        (
            "create-domain-check",
            "CREATE DOMAIN non_blank AS TEXT CHECK (btrim(VALUE) <> '');\n",
            [(1, 40)],
        ),
        (
            "alter-domain-check",
            "ALTER DOMAIN non_blank ADD CONSTRAINT non_blank_check CHECK (btrim(VALUE) <> '');\n",
            [(1, 62)],
        ),
        (
            "multiple-calls-in-one-check",
            "CREATE TABLE t (a TEXT, b TEXT, CHECK (btrim(a) <> '' AND ltrim(b) <> ''));\n",
            [(1, 40), (1, 59)],
        ),
        (
            "utf8-bom-crlf-and-dbmate-up-trailing-text",
            "\ufeff-- migrate:up transaction:false note:customers\r\nCREATE TABLE t (a TEXT CHECK (btrim(a) <> ''));\r\n",
            [(2, 31)],
        ),
        (
            "goose-up-only",
            "-- +goose Up\nCREATE TABLE t (a TEXT CHECK (btrim(a) <> ''));\n-- +goose Down\nCREATE TABLE t2 (a TEXT CHECK (btrim(a) <> ''));\n",
            [(2, 31)],
        ),
        (
            "goose-down-inside-string-literal-does-not-truncate",
            "-- +goose Up\nCREATE TABLE t1 (note TEXT DEFAULT 'a\n-- +goose Down\nb');\nCREATE TABLE t2 (a TEXT CHECK (btrim(a) <> ''));\n",
            [(5, 32)],
        ),
        (
            "goose-down-inside-do-block-does-not-truncate",
            "-- +goose Up\nDO $$\nBEGIN\n-- +goose Down\nPERFORM 1;\nEND $$;\nCREATE TABLE t2 (a TEXT CHECK (btrim(a) <> ''));\n",
            [(7, 32)],
        ),
        (
            "after-copy-payload",
            "COPY seed FROM STDIN;\nCREATE TABLE x (a TEXT CHECK (btrim(a) <> ''));\n\\.\nCREATE TABLE t (a TEXT CHECK (btrim(a) <> ''));\n",
            [(4, 31)],
        ),
        (
            "dbmate-with-zero-timeouts",
            "-- migrate:up\nSET statement_timeout = 0;\nSET lock_timeout = 0;\nCREATE TABLE t (a TEXT CHECK (btrim(a) <> ''));\n",
            [(4, 31)],
        ),
    )

    for label, sql, expected in cases:
        with subtests.test(case=label):
            diagnostics = rule.check(_MIGRATION, sql)
            assert [(d.line, d.col) for d in diagnostics] == expected
            assert all(d.code == "SARJ153" and d.severity is DefaultLevel.WARNING for d in diagnostics)


def test_allows_explicit_charset_and_non_check_contexts(subtests: pytest.Subtests) -> None:
    rule = NoSingleArgTrimInCheck()
    cases = (
        (
            "btrim-explicit-whitespace",
            _MIGRATION,
            "CREATE TABLE t (name TEXT NOT NULL CHECK (btrim(name, E' \\t\\r\\n') <> ''));\n",
        ),
        (
            "btrim-unicode-whitespace",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (btrim(name, E' \\t\\n\\r\\f\\u000b\\u00a0') <> ''));\n",
        ),
        (
            "ltrim-explicit-chars",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (ltrim(name, E' \\t\\r\\n') <> ''));\n",
        ),
        (
            "rtrim-explicit-chars",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (rtrim(name, '/') <> ''));\n",
        ),
        (
            "trim-both-chars-from",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (TRIM(BOTH E' \\t\\r\\n' FROM name) <> ''));\n",
        ),
        (
            "trim-both-dollar-quoted-chars-from",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (TRIM(BOTH $$ \t\r\n$$ FROM name) <> ''));\n",
        ),
        (
            "trim-plain-literal-chars-from",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (TRIM(' \t' FROM name) <> ''));\n",
        ),
        (
            "trim-leading-literal-chars-from",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (TRIM(LEADING ' \t' FROM name) <> ''));\n",
        ),
        (
            "trim-two-arg-comma",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (TRIM(name, E' \\t\\r\\n') <> ''));\n",
        ),
        (
            "trim-both-from-comma",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (TRIM(BOTH FROM name, E' \\t\\r\\n') <> ''));\n",
        ),
        (
            "pg-catalog-btrim-two-arg",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (pg_catalog.btrim(name, E' \\t\\r\\n') <> ''));\n",
        ),
        (
            "btrim-variadic",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (btrim(VARIADIC ARRAY[name, E' \\t']) <> ''));\n",
        ),
        (
            "custom-schema-btrim",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (app_util.btrim(name) <> ''));\n",
        ),
        (
            "non-ascii-prefixed-function-name",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (btrim(name, E' \\t') <> '' AND \u00e9btrim(name) <> ''));\n",
        ),
        (
            "quoted-uppercase-btrim",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (\"BTRIM\"(name) <> ''));\n",
        ),
        (
            "pg-catalog-trim-not-builtin",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (pg_catalog.trim(name) <> ''));\n",
        ),
        (
            "quoted-trim-not-sql-keyword",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (\"trim\"(name) <> ''));\n",
        ),
        (
            "create-table-as-select",
            _MIGRATION,
            "CREATE TABLE t AS SELECT check(btrim(name)) FROM s;\n",
        ),
        (
            "create-index-expression",
            _MIGRATION,
            "CREATE UNIQUE INDEX idx_name ON report (organization_id, LOWER(BTRIM(name)));\n",
        ),
        (
            "update-backfill",
            _MIGRATION,
            "UPDATE users SET name = BTRIM(name) WHERE name IS NOT NULL;\n",
        ),
        (
            "policy-with-check",
            _MIGRATION,
            "CREATE POLICY p ON t FOR INSERT WITH CHECK (btrim(name) <> '');\n",
        ),
        (
            "column-default-not-check",
            _MIGRATION,
            "CREATE TABLE t (name TEXT DEFAULT btrim('abc'));\n",
        ),
        (
            "dbmate-down-section",
            _MIGRATION,
            "-- migrate:up\nSELECT 1;\n-- migrate:down\nCREATE TABLE t (name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "dbmate-down-after-block-comment-preamble",
            _MIGRATION,
            "/* header */\n-- migrate:up\nSELECT 1;\n-- migrate:down\nCREATE TABLE t (name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "standalone-dbmate-down-section",
            _MIGRATION,
            "-- migrate:down\nCREATE TABLE t (name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "down-sql-file",
            Path("supabase/migrations/001_init.down.sql"),
            "CREATE TABLE t (id UUID PRIMARY KEY, name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "schema-dump",
            Path("supabase/migrations/schema.sql"),
            "CREATE TABLE t (id UUID PRIMARY KEY, name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "explicit-pg-dump",
            _MIGRATION,
            "-- PostgreSQL database dump\nCREATE TABLE t (id UUID PRIMARY KEY, name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "generated-migration",
            Path("supabase/migrations/0001_init.sql"),
            "--> statement-breakpoint\nCREATE TABLE t (id UUID PRIMARY KEY, name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "test-directory",
            Path("tests/supabase/migrations/001_init.sql"),
            "CREATE TABLE t (id UUID PRIMARY KEY, name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "mysql-dialect",
            _MIGRATION,
            "-- dialect: mysql\nCREATE TABLE t (name TEXT CHECK (btrim(name) <> ''));\n",
        ),
        (
            "sqlite-migration-excluded",
            Path("sqlite/migrations/001_init.sql"),
            "CREATE TABLE t (name TEXT CHECK (trim(name) <> ''));\n",
        ),
        (
            "ambiguous-generic-sql-excluded",
            Path("db/migrations/001_init.sql"),
            "CREATE TABLE t (name TEXT CHECK (trim(name) <> ''));\n",
        ),
        (
            "dollar-quoted-function",
            _MIGRATION,
            "CREATE FUNCTION f() RETURNS void LANGUAGE plpgsql AS $$ BEGIN EXECUTE 'CREATE TABLE t (a TEXT CHECK (btrim(a) <> ''''))'; END $$;\n",
        ),
        (
            "string-literal-comment-only",
            _MIGRATION,
            "CREATE TABLE t (name TEXT DEFAULT 'CHECK (btrim(name) <> '''')');\n",
        ),
        (
            "malformed-unclosed-paren",
            _MIGRATION,
            "CREATE TABLE t (name TEXT CHECK (btrim(name) <> '';\n",
        ),
    )

    for label, path, sql in cases:
        with subtests.test(case=label):
            assert rule.check(path, sql) == []
