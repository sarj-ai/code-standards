from pathlib import Path
from typing import TYPE_CHECKING

from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_nan_vulnerable_numeric_check import NoNanVulnerableNumericCheck


if TYPE_CHECKING:
    import pytest


_MIGRATION = Path("supabase/migrations/20270102000000_check_nan.sql")


def test_flags_nan_vulnerable_numeric_and_float_checks(subtests: pytest.Subtests) -> None:
    rule = NoNanVulnerableNumericCheck()
    cases = (
        (
            "numeric-precision-gte-zero",
            "CREATE TABLE t (amount NUMERIC(10, 4) NOT NULL CHECK (amount >= 0));\n",
            [(1, 48)],
            "NUMERIC(p, s)",
        ),
        (
            "decimal-precision-gt-zero",
            "CREATE TABLE t (amount DECIMAL(8, 2) CHECK (amount > 0));\n",
            [(1, 38)],
            "NUMERIC(p, s)",
        ),
        (
            "unbounded-numeric-gte-zero",
            "CREATE TABLE t (rate NUMERIC NOT NULL CHECK (rate >= 0));\n",
            [(1, 39)],
            "NUMERIC",
        ),
        (
            "double-precision-gt-zero",
            "CREATE TABLE t (lag DOUBLE PRECISION NOT NULL CHECK (lag > 0));\n",
            [(1, 47)],
            "DOUBLE PRECISION",
        ),
        (
            "real-gte-zero",
            "CREATE TABLE t (score REAL NOT NULL CHECK (score >= 0));\n",
            [(1, 37)],
            "REAL",
        ),
        (
            "float24-labeled-real",
            "CREATE TABLE t (score FLOAT(24) NOT NULL CHECK (score >= 0));\n",
            [(1, 42)],
            "REAL",
        ),
        (
            "float53-labeled-double-precision",
            "CREATE TABLE t (score FLOAT(53) NOT NULL CHECK (score >= 0));\n",
            [(1, 42)],
            "DOUBLE PRECISION",
        ),
        (
            "float8-reversed-lower-bound",
            "CREATE TABLE t (lag FLOAT8 NOT NULL CHECK (0 < lag));\n",
            [(1, 37)],
            "DOUBLE PRECISION",
        ),
        (
            "unary-minus-infinity-lower-bound",
            "CREATE TABLE t (x DOUBLE PRECISION CHECK (x > -'Infinity'::double precision));\n",
            [(1, 36)],
            "DOUBLE PRECISION",
        ),
        (
            "pg-catalog-numeric",
            "CREATE TABLE t (amount pg_catalog.numeric(10, 2) CHECK (amount >= 0));\n",
            [(1, 50)],
            "NUMERIC(p, s)",
        ),
        (
            "nullable-or-gte-zero",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (amount IS NULL OR amount >= 0));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "is-not-null-and-gte-zero",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (amount IS NOT NULL AND amount >= 0));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "not-is-null-and-gte-zero",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (NOT (amount IS NULL) AND amount >= 0));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "not-eq-finite-and-gte-zero",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (amount >= 0 AND NOT (amount = 5)));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "not-between-and-gte-zero",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (amount >= 0 AND amount NOT BETWEEN 1 AND 2));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "between-zero-and-nan",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (amount BETWEEN 0 AND 'NaN'::numeric));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "lte-nan-does-not-guard",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (amount >= 0 AND amount <= 'NaN'::numeric));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "nullable-int-partner-does-not-guard",
            "CREATE TABLE t (max_cap INTEGER, spend NUMERIC(10, 2) CHECK (spend >= 0 AND spend <= max_cap));\n",
            [(1, 55)],
            "NUMERIC(p, s)",
        ),
        (
            "de-morgan-not-lt-zero",
            "CREATE TABLE t (amount NUMERIC(10, 2) CHECK (NOT (amount < 0)));\n",
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "range-check-two-decimal-columns",
            "CREATE TABLE t (lo DECIMAL(15, 4), hi DECIMAL(15, 4), CHECK (lo IS NULL OR hi IS NULL OR lo <= hi));\n",
            [(1, 55)],
            "NUMERIC(p, s)",
        ),
        (
            "strict-range-check-upper-still-allows-nan",
            "CREATE TABLE t (lo DOUBLE PRECISION, hi DOUBLE PRECISION, CHECK (lo < hi));\n",
            [(1, 59)],
            "DOUBLE PRECISION",
        ),
        (
            "unreserved-column-named-exclude",
            "CREATE TABLE t (exclude NUMERIC(10, 2) CHECK (exclude >= 0));\n",
            [(1, 40)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-add-column-named-exclude",
            "ALTER TABLE t ADD COLUMN exclude NUMERIC(10, 2) CHECK (exclude >= 0);\n",
            [(1, 49)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-add-column-check",
            "ALTER TABLE t ADD COLUMN cost NUMERIC(10, 2) CHECK (cost >= 0);\n",
            [(1, 46)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-drop-int-readd-numeric",
            "CREATE TABLE t (cost INTEGER);\nALTER TABLE t DROP COLUMN cost, ADD COLUMN cost NUMERIC(10, 2) CHECK (cost >= 0);\n",
            [(2, 64)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-add-constraint-same-migration",
            "CREATE TABLE public.t (cost NUMERIC(10, 2));\nALTER TABLE t ADD CONSTRAINT t_cost_ck CHECK (cost >= 0) NOT VALID;\n",
            [(2, 40)],
            "NUMERIC(p, s)",
        ),
        (
            "quoted-mixed-case-table-does-not-collide-with-lowercase",
            'CREATE TABLE "MyTable" (cost NUMERIC(10, 2) CHECK (cost >= 0));\nCREATE TABLE mytable (cost INTEGER CHECK (cost <= 100));\n',
            [(1, 45)],
            "NUMERIC(p, s)",
        ),
        (
            "create-domain-numeric-check",
            "CREATE DOMAIN positive_usd AS NUMERIC(10, 2) CHECK (VALUE > 0);\n",
            [(1, 46)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-domain-adds-vulnerable-check",
            "CREATE DOMAIN positive_usd AS NUMERIC(10, 2);\nALTER DOMAIN positive_usd ADD CONSTRAINT pos CHECK (VALUE >= 0);\n",
            [(2, 46)],
            "NUMERIC(p, s)",
        ),
        (
            "utf8-bom-crlf-dbmate-up",
            "\ufeff-- migrate:up transaction:false note:costs\r\nCREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0));\r\n",
            [(2, 37)],
            "NUMERIC(p, s)",
        ),
        (
            "goose-up-only",
            "-- +goose Up\nCREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0));\n-- +goose Down\nCREATE TABLE t2 (cost NUMERIC(10, 2) CHECK (cost >= 0));\n",
            [(2, 37)],
            "NUMERIC(p, s)",
        ),
        (
            "after-copy-payload",
            "COPY seed FROM STDIN;\nCREATE TABLE x (cost NUMERIC(10, 2) CHECK (cost >= 0));\n\\.\nCREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0));\n",
            [(4, 37)],
            "NUMERIC(p, s)",
        ),
        (
            "quoted-column-and-semicolon-table",
            'CREATE TABLE "a;b" ("Cost" NUMERIC(10, 2) CHECK ("Cost" >= 0));\n',
            [(1, 43)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-rename-to-does-not-duplicate",
            "CREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0));\nALTER TABLE t RENAME TO t2;\n",
            [(1, 37)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-rename-to-quoted-table",
            'CREATE TABLE t (cost NUMERIC(10, 2));\nALTER TABLE t RENAME TO "NewTable";\nALTER TABLE "NewTable" ADD CONSTRAINT ck CHECK (cost >= 0);\n',
            [(3, 42)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-rename-column-after-inline-check",
            "CREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0));\nALTER TABLE t RENAME COLUMN cost TO amt;\n",
            [(1, 37)],
            "NUMERIC(p, s)",
        ),
        (
            "alter-table-rename-quoted-column-after-inline-check",
            'CREATE TABLE t ("Cost" NUMERIC(10, 2) CHECK ("Cost" >= 0));\nALTER TABLE t RENAME COLUMN "Cost" TO "Amt";\n',
            [(1, 39)],
            "NUMERIC(p, s)",
        ),
        (
            "between-with-nullable-integer-upper-bound",
            "CREATE TABLE t (max_cap INTEGER, spend NUMERIC(10, 2) CHECK (spend BETWEEN 0 AND max_cap));\n",
            [(1, 55)],
            "NUMERIC(p, s)",
        ),
        (
            "between-referencing-unbounded-high-column-does-not-suppress",
            "CREATE TABLE t (hi NUMERIC(10, 2) CHECK (hi >= 0), x NUMERIC(10, 2), CHECK (x BETWEEN 0 AND hi));\n",
            [(1, 35), (1, 70)],
            "NUMERIC(p, s)",
        ),
    )

    for label, sql, expected, expected_type in cases:
        with subtests.test(case=label):
            diagnostics = rule.check(_MIGRATION, sql)
            assert [(d.line, d.col) for d in diagnostics] == expected
            assert all(
                d.code == "SARJ154" and d.severity is DefaultLevel.WARNING and expected_type in d.message
                for d in diagnostics
            )


def test_mixed_column_types_in_one_check_report_per_type() -> None:
    rule = NoNanVulnerableNumericCheck()
    sql = "CREATE TABLE t (a NUMERIC(10, 2), b DOUBLE PRECISION, CHECK (a >= 0 AND b >= 0));\n"
    diagnostics = rule.check(_MIGRATION, sql)
    assert len(diagnostics) == 2
    assert any("NUMERIC(p, s)" in d.message and "`a`" in d.message for d in diagnostics)
    assert any("DOUBLE PRECISION" in d.message and "`b`" in d.message for d in diagnostics)


def test_allows_guarded_numeric_checks_and_excluded_contexts(subtests: pytest.Subtests) -> None:
    rule = NoNanVulnerableNumericCheck()
    cases = (
        (
            "numeric-with-finite-upper-bound",
            _MIGRATION,
            "CREATE TABLE t (budget NUMERIC(8, 2) NOT NULL CHECK (budget > 0 AND budget <= 100));\n",
        ),
        (
            "numeric-with-between",
            _MIGRATION,
            "CREATE TABLE t (pct NUMERIC(5, 2) NOT NULL CHECK (pct BETWEEN 0 AND 100));\n",
        ),
        (
            "numeric-with-between-symmetric",
            _MIGRATION,
            "CREATE TABLE t (pct NUMERIC(5, 2) NOT NULL CHECK (pct BETWEEN SYMMETRIC 0 AND 100));\n",
        ),
        (
            "numeric-with-explicit-nan-neq",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 4) NOT NULL CHECK (cost >= 0 AND cost <> 'NaN'::numeric));\n",
        ),
        (
            "numeric-with-text-cast-nan-neq-abstains",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 4) NOT NULL CHECK (cost >= 0 AND cost::text <> 'NaN'));\n",
        ),
        (
            "numeric-with-pg-array-literal-neq-all-abstains",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC NOT NULL CHECK (cost >= 0 AND cost <> ALL('{NaN,Infinity}'::numeric[])));\n",
        ),
        (
            "numeric-with-is-distinct-from-nan",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 4) CHECK (cost IS NULL OR (cost >= 0 AND cost IS DISTINCT FROM 'NaN'::numeric)));\n",
        ),
        (
            "numeric-with-not-eq-nan",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 4) CHECK (cost >= 0 AND NOT (cost = 'NaN'::numeric)));\n",
        ),
        (
            "numeric-with-not-in-nan",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 4) CHECK (cost >= 0 AND cost NOT IN ('NaN'::numeric)));\n",
        ),
        (
            "numeric-with-neq-all-nan-array",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC CHECK (cost >= 0 AND cost <> ALL(ARRAY['NaN'::numeric, 'Infinity'::numeric])));\n",
        ),
        (
            "double-precision-lt-infinity",
            _MIGRATION,
            "CREATE TABLE t (lag DOUBLE PRECISION NOT NULL CHECK (lag > 0 AND lag < 'Infinity'::double precision));\n",
        ),
        (
            "sibling-check-on-same-table-guards-nan",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0), CHECK (cost <= 10000));\n",
        ),
        (
            "later-alter-constraint-public-vs-unqualified-guards-nan",
            _MIGRATION,
            "CREATE TABLE public.t (cost NUMERIC(10, 2) CHECK (cost >= 0));\nALTER TABLE t ADD CONSTRAINT t_cost_max CHECK (cost <= 1000);\n",
        ),
        (
            "later-alter-column-type-to-integer",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0));\nALTER TABLE t ALTER COLUMN cost TYPE INTEGER;\n",
        ),
        (
            "later-alter-domain-adds-upper-bound",
            _MIGRATION,
            "CREATE DOMAIN bounded_usd AS NUMERIC(10, 2) CHECK (VALUE >= 0);\nALTER DOMAIN bounded_usd ADD CONSTRAINT max_usd CHECK (VALUE <= 1000);\n",
        ),
        (
            "range-check-when-upper-bound-column-is-not-null-and-bounded",
            _MIGRATION,
            "CREATE TABLE t (lo DECIMAL(15, 4), hi DECIMAL(15, 4) NOT NULL CHECK (hi <= 100), CHECK (lo <= hi));\n",
        ),
        (
            "or-null-range-check-when-upper-column-is-not-null-and-bounded",
            _MIGRATION,
            "CREATE TABLE t (lo DECIMAL(15, 4), hi DECIMAL(15, 4) NOT NULL CHECK (hi <= 100), CHECK (lo IS NULL OR hi IS NULL OR lo <= hi));\n",
        ),
        (
            "numeric-between-not-null-integer-column",
            _MIGRATION,
            "CREATE TABLE t (max_cap INTEGER NOT NULL, spend NUMERIC(10, 2) CHECK (spend BETWEEN 0 AND max_cap));\n",
        ),
        (
            "numeric-bounded-by-not-null-integer-column",
            _MIGRATION,
            "CREATE TABLE t (max_cap INTEGER NOT NULL, spend NUMERIC(10, 2) CHECK (spend >= 0 AND spend <= max_cap));\n",
        ),
        (
            "integer-lower-bound-cannot-be-nan",
            _MIGRATION,
            "CREATE TABLE t (count INTEGER NOT NULL CHECK (count >= 0), total BIGINT CHECK (total > 0));\n",
        ),
        (
            "numeric-array-column-excluded",
            _MIGRATION,
            "CREATE TABLE t (weights NUMERIC[] NOT NULL CHECK (cardinality(weights) > 0));\n",
        ),
        (
            "numeric-equality-literal",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost = 0));\n",
        ),
        (
            "numeric-in-finite-literals",
            _MIGRATION,
            "CREATE TABLE t (rate NUMERIC(5, 2) CHECK (rate IN (0, 0.5, 1.0)));\n",
        ),
        (
            "complex-function-check-abstains",
            _MIGRATION,
            "CREATE TABLE t (delta DOUBLE PRECISION CHECK (delta >= 0 AND abs(delta) < 100));\n",
        ),
        (
            "check-on-other-column-only",
            _MIGRATION,
            "CREATE TABLE t (confidence REAL NOT NULL, status TEXT CHECK (status IN ('a', 'b')));\n",
        ),
        (
            "dbmate-down-section",
            _MIGRATION,
            "-- migrate:up\nSELECT 1;\n-- migrate:down\nCREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0));\n",
        ),
        (
            "down-sql-file",
            Path("supabase/migrations/001_init.down.sql"),
            "CREATE TABLE t (id UUID PRIMARY KEY, cost NUMERIC(10, 2) CHECK (cost >= 0));\n",
        ),
        (
            "schema-dump",
            Path("supabase/migrations/schema.sql"),
            "CREATE TABLE t (id UUID PRIMARY KEY, cost NUMERIC(10, 2) CHECK (cost >= 0));\n",
        ),
        (
            "generated-migration",
            Path("supabase/migrations/0001_init.sql"),
            "--> statement-breakpoint\nCREATE TABLE t (id UUID PRIMARY KEY, cost NUMERIC(10, 2) CHECK (cost >= 0));\n",
        ),
        (
            "test-directory",
            Path("tests/supabase/migrations/001_init.sql"),
            "CREATE TABLE t (id UUID PRIMARY KEY, cost NUMERIC(10, 2) CHECK (cost >= 0));\n",
        ),
        (
            "sqlite-migration-excluded",
            Path("sqlite/migrations/001_init.sql"),
            "CREATE TABLE t (amount REAL NOT NULL CHECK (amount >= 0));\n",
        ),
        (
            "mysql-dialect-excluded",
            _MIGRATION,
            "-- dialect: mysql\nCREATE TABLE t (cost DECIMAL(10, 2) CHECK (cost >= 0));\n",
        ),
        (
            "malformed-unclosed-check",
            _MIGRATION,
            "CREATE TABLE t (cost NUMERIC(10, 2) CHECK (cost >= 0;\n",
        ),
    )

    for label, path, sql in cases:
        with subtests.test(case=label):
            assert rule.check(path, sql) == []
