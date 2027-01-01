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


def test_flags_file_metadata_on_other_table(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("alter-two-adds", "ALTER TABLE invoice ADD COLUMN storage_key TEXT, ADD COLUMN mime_type TEXT;"),
        ("add-without-column-keyword", "ALTER TABLE invoice ADD storage_key TEXT, ADD size BIGINT;"),
        (
            "qualified-if-not-exists",
            "ALTER TABLE IF EXISTS ONLY public.invoice ADD COLUMN IF NOT EXISTS file_name TEXT, ADD COLUMN path TEXT;",
        ),
        ("create-table", "CREATE TABLE upload (id BIGINT PRIMARY KEY, file_name TEXT NOT NULL, size BIGINT NOT NULL);"),
        (
            "quoted-column",
            (
                'CREATE TABLE IF NOT EXISTS upload (\n  id BIGINT,\n  "path" TEXT,\n  mime_type TEXT,\n'
                "  CONSTRAINT attachment_pk PRIMARY KEY (id)\n);"
            ),
        ),
        ("all-five", "CREATE TABLE upload (file_name TEXT, size INT, mime_type TEXT, path TEXT, storage_key TEXT);"),
    ]:
        with subtests.test(case):
            [finding] = _check(body)

            assert finding.code == "SARJ141"
            assert finding.severity is DefaultLevel.WARNING


def test_accepts_safe_forms(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("single-column", "ALTER TABLE invoice ADD COLUMN storage_key TEXT;"),
        ("split-statements", "ALTER TABLE invoice ADD COLUMN size BIGINT;\nALTER TABLE invoice ADD COLUMN path TEXT;"),
        ("files-table", "CREATE TABLE files (id BIGINT, file_name TEXT, size BIGINT, mime_type TEXT);"),
        ("file-table-qualified", "CREATE TABLE public.file (id BIGINT, path TEXT, storage_key TEXT);"),
        ("alter-files-table", "ALTER TABLE files ADD COLUMN path TEXT, ADD COLUMN storage_key TEXT;"),
        ("reference-to-files", "ALTER TABLE invoice ADD COLUMN file_id BIGINT REFERENCES files (id);"),
        (
            "names-only-in-constraints",
            "CREATE TABLE invoice (id BIGINT, CONSTRAINT size_ok CHECK (size > 0), UNIQUE (path, file_name));",
        ),
        ("temp-table", "CREATE TEMP TABLE staging (path TEXT, size INT, mime_type TEXT);"),
        ("attachments-table", "CREATE TABLE attachments (file_name TEXT, mime_type TEXT, size INT);"),
        ("suffix-files", "CREATE TABLE uploaded_files (file_name TEXT, mime_type TEXT, size INT);"),
        ("schema-files", "CREATE TABLE app.files (file_name TEXT, mime_type TEXT, size INT);"),
        ("generic-columns-only", "CREATE TABLE http_request_log (path TEXT, size INTEGER);"),
        ("public-files", "CREATE TABLE public.files (path TEXT, size INT);"),
        ("keywords-in-comment", "-- ADD COLUMN path TEXT, ADD COLUMN size INT\nCREATE TABLE tile (id INT);"),
        ("one-generic-column", "CREATE TABLE tile (id BIGINT, size INT, label TEXT);"),
        ("constraint-only", "ALTER TABLE invoice ADD CONSTRAINT size_path CHECK (size > 0 AND path <> '');"),
        (
            "down-section",
            "CREATE TABLE invoice (id BIGINT);\n-- migrate:down\nCREATE TABLE upload (file_name TEXT, size INT);",
        ),
    ]:
        with subtests.test(case):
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
