from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_model_fields_set_merge import NoModelFieldsSetMerge


def test_documented_examples() -> None:
    verify_native_rule(NoModelFieldsSetMerge, analyze)


def test_reports_first_of_multiple_fallbacks_with_both_fields() -> None:
    source = """\
from app.models import ConfirmUploadRequest, File

SOURCE_TYPE = "source_type"

async def resolve(upload: ConfirmUploadRequest, replaced: File) -> tuple[str | None, str]:
    original_key = upload.original_file_key
    if original_key is None and "original_file_key" not in upload.model_fields_set:
        original_key = replaced.original_storage_path
    source_type = upload.source_type
    if SOURCE_TYPE not in upload.model_fields_set:
        source_type = replaced.source_type
    return original_key, source_type
"""
    findings = NoModelFieldsSetMerge().check(Path("app/file_lifecycle.py"), source)

    assert [(finding.line, finding.col, finding.code, finding.severity) for finding in findings] == [
        (7, 33, "SARJ783", Severity.ERROR)
    ]
    assert "`original_file_key`, `source_type`" in findings[0].message


def test_reports_early_return_and_copy_in_nested_function() -> None:
    source = """\
from app.models import ExecutableTool, Tool

def resolve(tool: Tool, previous: Tool | None) -> Tool:
    def use_stored_execution() -> Tool:
        if not isinstance(previous, ExecutableTool) or "execution" in tool.model_fields_set:
            return tool
        return tool.model_copy(update={"execution": previous.execution})
    return use_stored_execution()
"""
    findings = NoModelFieldsSetMerge().check(Path("app/scenario_tool_service.py"), source)

    assert [(finding.line, finding.col) for finding in findings] == [(5, 56)]
    assert "`execution`" in findings[0].message


@pytest.mark.parametrize(
    ("reassignment", "expected"),
    [
        ("", [3]),
        ("    fields = elsewhere\n", []),
        ("    handoff = elsewhere\n", []),
    ],
)
def test_follows_a_stable_local_field_set_alias(reassignment: str, expected: list[int]) -> None:
    source = """\
def merge_handoff(current, handoff, elsewhere):
    fields = handoff.model_fields_set
REASSIGNMENT    phrase = handoff.handoff_phrase if "handoff_phrase" in fields else current.exit_message
    return current.model_copy(update={"exit_message": phrase})
""".replace("REASSIGNMENT", reassignment)
    findings = NoModelFieldsSetMerge().check(Path("app/handoffs.py"), source)

    assert [finding.line for finding in findings] == expected


def test_reports_flag_used_to_apply_a_patch_mapping_in_test_helper() -> None:
    source = """\
def update(patch, stored):
    changes = {}
    if stored:
        supplied = "title" in patch.model_fields_set
        if supplied:
            changes["title"] = patch.title.strip()
    return stored.model_copy(update=changes)
"""
    findings = NoModelFieldsSetMerge().check(Path("tests/fakes/book_store.py"), source)

    assert [finding.line for finding in findings] == [4]


def test_reports_direct_copy_into_stored_model() -> None:
    source = """\
def update(patch, stored):
    if "title" in patch.model_fields_set:
        return stored.model_copy(update={"title": patch.title})
    return stored
"""
    findings = NoModelFieldsSetMerge().check(Path("app/books.py"), source)

    assert [finding.line for finding in findings] == [2]


@pytest.mark.parametrize(
    ("parameters", "expected"),
    [
        ("(supplied, patch.title, patch.id)", [4]),
        ("(True, patch.title, supplied)", []),
    ],
)
def test_reports_flag_at_sql_fallback_position(parameters: str, expected: list[int]) -> None:
    source = """\
from psycopg.sql import SQL

async def update(cursor, patch):
    supplied = "title" in patch.model_fields_set
    await cursor.execute(
        SQL("UPDATE books SET title = CASE WHEN %s THEN %s ELSE title END WHERE id = %s"),
        PARAMETERS,
    )
""".replace("PARAMETERS", parameters)
    findings = NoModelFieldsSetMerge().check(Path("app/book_store.py"), source)

    assert [finding.line for finding in findings] == expected


@pytest.mark.parametrize(
    "source",
    [
        """\
def apply(patch, stored):
    for name in patch.model_fields_set:
        setattr(stored, name, getattr(patch, name))
""",
        """\
def apply(patch, stored, fields):
    for name in fields:
        if name in patch.model_fields_set:
            setattr(stored, name, getattr(patch, name))
""",
        """\
def test_explicit_null(patch):
    assert "title" in patch.model_fields_set
    assert patch.title is None
""",
        """\
def serialize(patch):
    result = {}
    if "title" in patch.model_fields_set:
        result["title"] = patch.title
    return result
""",
        """\
def validate(patch):
    supplied = "title" in patch.model_fields_set
    if not supplied:
        raise ValueError("title required")
""",
        """\
from typing import Annotated

from fastapi import APIRouter, Body as RequestBody
from pydantic import BaseModel


router = APIRouter()

class Book(BaseModel):
    title: str | None = None

@router.patch("/book")
def apply(patch: Annotated[Book, RequestBody(media_type="application/merge-patch+json")], stored: Book) -> Book:
    title = patch.title if "title" in patch.model_fields_set else stored.title
    return stored.model_copy(update={"title": title})
""",
        """\
from enum import Enum, auto
from pydantic import BaseModel

class Unset(Enum):
    VALUE = auto()

class BookPatch(BaseModel):
    title: Unset | str | None = Unset.VALUE

def apply(patch: BookPatch, stored: str | None) -> str | None:
    return stored if patch.title is Unset.VALUE else patch.title
""",
        "def malformed(\n    model_fields_set",
    ],
)
def test_accepts_non_merge_membership_and_typed_patches(source: str) -> None:
    assert NoModelFieldsSetMerge().check(Path("app/books.py"), source) == []
