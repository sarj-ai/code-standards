from __future__ import annotations

from pathlib import Path

import pytest

from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_narrow_one_to_one_table import NoNarrowOneToOneTable


_PATH = Path("db/migrations/002_extension.sql")
_KEY = "invoice_id UUID PRIMARY KEY REFERENCES invoice (id)"


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [hit.line for hit in NoNarrowOneToOneTable().check(path, f"-- migrate:up\n{source}")]


@pytest.mark.parametrize(
    ("body", "stored"),
    [
        (_KEY, "only a yes/no fact"),
        (f"{_KEY}, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()", "only a yes/no fact"),
        (f"{_KEY}, paused BOOLEAN NOT NULL DEFAULT FALSE", "only `paused`"),
        (f"{_KEY}, organization_id UUID NOT NULL, attempts INTEGER NOT NULL", "only `attempts`"),
        (
            f"{_KEY}, archived_by UUID REFERENCES app_user (id), archived_at TIMESTAMPTZ",
            "`archived_by` and `archived_at`",
        ),
        (
            "invoice_id UUID, paid_on DATE, PRIMARY KEY (invoice_id), FOREIGN KEY (invoice_id) REFERENCES invoice (id)",
            "only `paid_on`",
        ),
    ],
)
def test_reports_small_values_kept_one_to_one_with_a_parent(body: str, stored: str) -> None:
    [finding] = NoNarrowOneToOneTable().check(_PATH, f"-- migrate:up\nCREATE TABLE invoice_extra ({body});")
    assert (finding.code, finding.line, finding.severity) == ("SARJ149", 2, DefaultLevel.WARNING)
    assert stored in finding.message
    assert "nullable columns on `invoice`" in finding.message


@pytest.mark.parametrize("head", ["CREATE TABLE IF NOT EXISTS", "CREATE UNLOGGED TABLE"])
@pytest.mark.parametrize("name", ["billing.invoice_extra", '"invoice_extra"'])
def test_reports_every_spelling_of_a_new_table(head: str, name: str) -> None:
    assert _lines(f"{head} {name} ({_KEY}, paid_at TIMESTAMPTZ);") == [2]


def test_reports_each_table_where_it_starts() -> None:
    source = f"-- first\nCREATE TABLE invoice_a ({_KEY});\n\nCREATE TABLE note (id UUID PRIMARY KEY);\nCREATE TABLE invoice_b ({_KEY});"
    assert _lines(source) == [3, 6]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(f"{_KEY}, a BOOLEAN, b BOOLEAN, c BOOLEAN", id="three-values"),
        pytest.param(f"{_KEY}, body TEXT NOT NULL", id="text-can-be-wide-or-secret"),
        pytest.param(f"{_KEY}, body JSONB NOT NULL, read_at TIMESTAMPTZ", id="json"),
        pytest.param(f"{_KEY}, sent_at TIMESTAMPTZ[] NOT NULL", id="array"),
        pytest.param(f"{_KEY}, digest BYTEA", id="binary"),
        pytest.param("invoice_id UUID REFERENCES invoice (id), paid_at TIMESTAMPTZ", id="one-to-many"),
        pytest.param(
            "invoice_id UUID REFERENCES invoice (id), day DATE, PRIMARY KEY (invoice_id, day)", id="composite-key"
        ),
        pytest.param("id UUID PRIMARY KEY, invoice_id UUID REFERENCES invoice (id)", id="own-identity"),
        pytest.param("invoice_id UUID PRIMARY KEY, paid_at TIMESTAMPTZ", id="no-parent"),
        pytest.param("id UUID PRIMARY KEY REFERENCES invoice_extra (id)", id="self-reference"),
        pytest.param(f"LIKE template, {_KEY}", id="copies-columns"),
    ],
)
def test_accepts_tables_that_need_their_own_rows(body: str) -> None:
    assert _lines(f"CREATE TABLE invoice_extra ({body});") == []


@pytest.mark.parametrize(
    ("source", "path"),
    [
        (f"CREATE TEMPORARY TABLE invoice_extra ({_KEY});", _PATH),
        (f"SELECT 1;\n-- migrate:down\nCREATE TABLE invoice_extra ({_KEY});", _PATH),
        (f"CREATE TABLE invoice_extra ({_KEY});", Path("db/migrations/002_extension.down.sql")),
        (f"CREATE TABLE invoice_extra ({_KEY});", Path("tests/fixtures/migrations/002_extension.sql")),
        (f"CREATE TABLE invoice_extra ({_KEY});", Path("db/structure.sql")),
        ("ALTER TABLE invoice ADD COLUMN paid_at TIMESTAMPTZ;", _PATH),
    ],
)
def test_ignores_other_statements_and_files(source: str, path: Path) -> None:
    assert _lines(source, path) == []
