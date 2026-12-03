from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.no_file_metadata_outside_files_table import NoFileMetadataOutsideFilesTable


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic


_PATH = "migrations/20260101000000_attachment.sql"


def _check(body: str, path: str = _PATH) -> list[Diagnostic]:
    source = body if "migrate:" in body else f"-- migrate:up\n{body}"
    return NoFileMetadataOutsideFilesTable().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoFileMetadataOutsideFilesTable, analyze)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "ALTER TABLE invoice ADD COLUMN storage_key TEXT, ADD COLUMN mime_type TEXT;", id="alter-two-adds"
        ),
        pytest.param("ALTER TABLE invoice ADD storage_key TEXT, ADD size BIGINT;", id="add-without-column-keyword"),
        pytest.param(
            "ALTER TABLE IF EXISTS ONLY public.invoice ADD COLUMN IF NOT EXISTS file_name TEXT, ADD COLUMN path TEXT;",
            id="qualified-if-not-exists",
        ),
        pytest.param(
            "CREATE TABLE upload (id BIGINT PRIMARY KEY, file_name TEXT NOT NULL, size BIGINT NOT NULL);",
            id="create-table",
        ),
        pytest.param(
            'CREATE TABLE IF NOT EXISTS upload (\n  id BIGINT,\n  "path" TEXT,\n  mime_type TEXT,\n'
            "  CONSTRAINT attachment_pk PRIMARY KEY (id)\n);",
            id="quoted-column",
        ),
        pytest.param(
            "CREATE TABLE upload (file_name TEXT, size INT, mime_type TEXT, path TEXT, storage_key TEXT);",
            id="all-five",
        ),
    ],
)
def test_flags_file_metadata_on_other_table(body: str) -> None:
    findings = _check(body)

    assert len(findings) == 1
    assert findings[0].code == "SARJ141"
    assert findings[0].severity is DefaultLevel.WARNING


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("ALTER TABLE invoice ADD COLUMN storage_key TEXT;", id="single-column"),
        pytest.param(
            "ALTER TABLE invoice ADD COLUMN size BIGINT;\nALTER TABLE invoice ADD COLUMN path TEXT;",
            id="split-statements",
        ),
        pytest.param("CREATE TABLE files (id BIGINT, file_name TEXT, size BIGINT, mime_type TEXT);", id="files-table"),
        pytest.param("CREATE TABLE public.file (id BIGINT, path TEXT, storage_key TEXT);", id="file-table-qualified"),
        pytest.param("ALTER TABLE files ADD COLUMN path TEXT, ADD COLUMN storage_key TEXT;", id="alter-files-table"),
        pytest.param("ALTER TABLE invoice ADD COLUMN file_id BIGINT REFERENCES files (id);", id="reference-to-files"),
        pytest.param(
            "CREATE TABLE invoice (id BIGINT, CONSTRAINT size_ok CHECK (size > 0), UNIQUE (path, file_name));",
            id="names-only-in-constraints",
        ),
        pytest.param("CREATE TEMP TABLE staging (path TEXT, size INT, mime_type TEXT);", id="temp-table"),
        pytest.param("CREATE TABLE attachments (file_name TEXT, mime_type TEXT, size INT);", id="attachments-table"),
        pytest.param("CREATE TABLE uploaded_files (file_name TEXT, mime_type TEXT, size INT);", id="suffix-files"),
        pytest.param("CREATE TABLE app.files (file_name TEXT, mime_type TEXT, size INT);", id="schema-files"),
        pytest.param("CREATE TABLE http_request_log (path TEXT, size INTEGER);", id="generic-columns-only"),
        pytest.param("CREATE TABLE public.files (path TEXT, size INT);", id="public-files"),
        pytest.param(
            "-- ADD COLUMN path TEXT, ADD COLUMN size INT\nCREATE TABLE tile (id INT);", id="keywords-in-comment"
        ),
        pytest.param("CREATE TABLE tile (id BIGINT, size INT, label TEXT);", id="one-generic-column"),
        pytest.param(
            "ALTER TABLE invoice ADD CONSTRAINT size_path CHECK (size > 0 AND path <> '');", id="constraint-only"
        ),
        pytest.param(
            "CREATE TABLE invoice (id BIGINT);\n-- migrate:down\nCREATE TABLE upload (file_name TEXT, size INT);",
            id="down-section",
        ),
    ],
)
def test_accepts_safe_forms(body: str) -> None:
    assert _check(body) == []


def test_non_migration_sql_is_ignored() -> None:
    assert _check("CREATE TABLE upload (file_name TEXT, size INT);", "queries/attachment.sql") == []


def test_dump_files_are_skipped() -> None:
    assert _check("-- PostgreSQL database dump\nCREATE TABLE upload (file_name TEXT, size INT);\n") == []


def test_names_the_columns_found() -> None:
    findings = _check("ALTER TABLE invoice ADD COLUMN storage_key TEXT, ADD COLUMN mime_type TEXT;")

    assert "invoice" in findings[0].message
    assert "mime_type, storage_key" in findings[0].message


def test_generic_columns_with_one_file_column_are_flagged() -> None:
    assert len(_check("CREATE TABLE upload (path TEXT, size INT, storage_key TEXT);")) == 1


def test_later_migration_alter_is_checked_on_its_own() -> None:
    assert (
        len(_check("ALTER TABLE invoice ADD COLUMN path TEXT, ADD COLUMN mime_type TEXT;", "migrations/10_later.sql"))
        == 1
    )


def test_down_migration_files_are_excluded() -> None:
    assert (
        _check("CREATE TABLE upload (file_name TEXT, size INT);", "migrations/20260101000000_attachment.down.sql") == []
    )
