from __future__ import annotations

from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    is_dump_file,
    is_postgres_migration,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    source_location,
    sql_code_matches,
)
from sarj_sql_lint.rules._review_scan import QUALIFIED_NAME, matching_paren, plain_identifier, split_commas


if TYPE_CHECKING:
    from pathlib import Path


_FILES_TABLE_NAME = re.compile(r"(?:file|files|attachment|attachments)\Z")
_DOWN_FILE = re.compile(r"\.down\.sql$", re.IGNORECASE)
FILE_METADATA_COLUMNS = frozenset({"file_name", "size", "mime_type", "path", "storage_key"})
FILE_ONLY_COLUMNS = frozenset({"file_name", "mime_type", "storage_key"})
_MIN_COLUMNS = 2

_CREATE_TABLE = re.compile(
    rf"\bCREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<table>{QUALIFIED_NAME})\s*\(",
    re.IGNORECASE,
)
_ALTER_TABLE = re.compile(
    rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?P<table>{QUALIFIED_NAME})\s+(?=ADD\b)",
    re.IGNORECASE,
)
_ADD_COLUMN = re.compile(
    rf"\bADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?P<column>{POSTGRES_IDENTIFIER_PART})\s+[A-Za-z_\"]",
    re.IGNORECASE,
)
_TABLE_ITEM_KEYWORD = re.compile(r"\s*(?:CONSTRAINT|PRIMARY|UNIQUE|CHECK|FOREIGN|LIKE|EXCLUDE)\b", re.IGNORECASE)
_ADD_NON_COLUMN = re.compile(r"\bADD\s+(?:CONSTRAINT|PRIMARY|UNIQUE|CHECK|FOREIGN|EXCLUDE)\b", re.IGNORECASE)
_DOWN_MARKER = re.compile(r"--\s*migrate:down\b", re.IGNORECASE)


def _is_files_table(table: str) -> bool:
    return _FILES_TABLE_NAME.search(table.rsplit(".", 1)[-1].strip('"')) is not None


def _created_columns(masked: str, open_index: int) -> set[str] | None:
    close = matching_paren(masked, open_index)
    if close is None:
        return None
    names: set[str] = set()
    for item in split_commas(masked[open_index + 1 : close]):
        if _TABLE_ITEM_KEYWORD.match(item):
            continue
        first = item.strip().split(None, 1)[0] if item.strip() else ""
        if (name := plain_identifier(first)) is not None:
            names.add(name)
    return names


def _added_columns(masked: str, start: int) -> set[str]:
    end = masked.find(";", start)
    end = len(masked) if end == -1 else end
    return {
        normalize_sql_identifier(match.group("column"))
        for match in sql_code_matches(_ADD_COLUMN, masked[start:end])
        if _ADD_NON_COLUMN.match(masked, start + match.start()) is None
    }


@final
class NoFileMetadataOutsideFilesTable(Rule):
    id = "no-file-metadata-outside-files-table"
    code = "SARJ141"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="File metadata columns belong in the shared files table, not repeated on another table.",
        rationale=(
            "A table that carries its own file_name, size, mime_type, path or storage_key columns starts a second "
            "copy of the file model. Each copy needs its own upload, validation, deletion and access rules, and "
            "they drift apart."
        ),
        remediation=(
            "Store the file once in the shared files table and reference it by a foreign key. Keep a column here "
            "only when it describes something other than the stored file, and use an exact SARJ141 suppression "
            "saying why."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only authored PostgreSQL migrations are checked. Tables whose name ends in file, files, attachment or attachments (in any schema) are treated as the shared file model and skipped, as are temporary tables and *.down.sql files; a CREATE TABLE inside a DO body is still checked.",
            (
                "The columns are matched by exact name (file_name, size, mime_type, path, storage_key); two of them in "
                "one CREATE TABLE or ADD COLUMN statement are required, and at least one must be file_name, "
                "mime_type or storage_key, so a table with only path and size is not reported. Other spellings are not matched."
            ),
            "Columns added by separate ALTER TABLE statements are counted per statement.",
        ),
        examples=(
            RuleExample(
                example_id="file-columns-on-other-table",
                title="Two file metadata columns added to a business table",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/20260101000000_invoice_pdf.sql",
                        "-- migrate:up\nALTER TABLE invoice ADD COLUMN storage_key TEXT, ADD COLUMN mime_type TEXT;\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/20260101000000_invoice_pdf.sql"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="file-reference-column",
                title="Business table references the shared files table",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/20260101000000_invoice_pdf.sql",
                        "-- migrate:up\nALTER TABLE invoice ADD COLUMN file_id BIGINT REFERENCES files (id);\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/20260101000000_invoice_pdf.sql"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if is_dump_file(source, path) or _DOWN_FILE.search(path.name) or not is_postgres_migration(path, source):
            return []
        masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
        down = _DOWN_MARKER.search(source)
        limit = len(masked) if down is None else down.start()
        diags: list[Diagnostic] = []
        for offset, table, columns in self._statements(masked[:limit]):
            matched = sorted(columns & FILE_METADATA_COLUMNS)
            if len(matched) < _MIN_COLUMNS or not FILE_ONLY_COLUMNS & columns or _is_files_table(table):
                continue
            location = source_location(source, offset)
            diags.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=(
                        f"Table {table} gets file metadata columns ({', '.join(matched)}); store the file in the "
                        f"shared files table and reference it, or add an exact SARJ141 suppression."
                    ),
                    severity=DefaultLevel.WARNING,
                )
            )
        return diags

    @staticmethod
    def _statements(masked: str) -> list[tuple[int, str, set[str]]]:
        found: list[tuple[int, str, set[str]]] = []
        for create in sql_code_matches(_CREATE_TABLE, masked):
            parsed = _created_columns(masked, create.end() - 1)
            if parsed is not None:
                table = normalize_sql_identifier(create.group("table"))
                found.append((create.start(), table, parsed))
        for alter in sql_code_matches(_ALTER_TABLE, masked):
            names = _added_columns(masked, alter.end())
            table = normalize_sql_identifier(alter.group("table"))
            found.append((alter.start(), table, names))
        return found
