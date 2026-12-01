from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.preserve_json_merge_patch_nulls import PreserveJsonMergePatchNulls


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_ROUTE = """\
from typing import Annotated
from fastapi import APIRouter, Body, Depends
import pydantic

class UpdateTemplate(pydantic.BaseModel):
    label: str | None = None

class Template(pydantic.BaseModel):
    label: str | None

router = APIRouter()

def read_template() -> Template:
    return Template(label="old")

@router.patch("/template")
async def patch_template(
    patch: Annotated[UpdateTemplate, Body(media_type="application/merge-patch+json")],
    current: Annotated[Template, Depends(read_template)],
) -> Template:
    updated = current.model_copy(update=patch.model_dump(exclude_unset=True, exclude_none=True))
    await save(updated)
    return updated
"""


def _findings(tmp_path: Path, source: str, *, name: str = "routes.py") -> list[Diagnostic]:
    path = tmp_path / name
    path.write_text(source)
    return analyze([PreserveJsonMergePatchNulls.id], [path])


def test_reviewed_examples() -> None:
    verify_native_rule(PreserveJsonMergePatchNulls, analyze)


def test_persisted_copy_warns_once_at_the_dump(tmp_path: Path) -> None:
    (finding,) = _findings(tmp_path, _ROUTE)
    line = _ROUTE.splitlines()[finding.line - 1]
    assert line[finding.col - 1 :].startswith("patch.model_dump(")
    assert (finding.code, finding.severity) == ("SARJ631", Severity.WARNING)


def test_import_alias_and_nullable_union_syntax(tmp_path: Path) -> None:
    source = (
        _ROUTE.replace("import Annotated", "import Annotated, Optional")
        .replace("str | None", "Optional[str]")
        .replace("APIRouter, Body, Depends", "APIRouter, Body as RequestBody, Depends")
        .replace("Body(media_type", "RequestBody(media_type")
        .replace("exclude_unset=True, ", "")
    )
    assert [finding.code for finding in _findings(tmp_path, source)] == ["SARJ631"]


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ('@router.patch("/template")', '@router.post("/template")'),
        ("application/merge-patch+json", "application/json"),
        ("Body(media_type=", "Body(embed=True, media_type="),
        ("str | None = None", 'str = "default"'),
        (
            "    label: str | None = None",
            (
                "    model_config = pydantic.ConfigDict(alias_generator=str.upper, serialize_by_alias=True)\n"
                "    label: str | None = None"
            ),
        ),
        ("router = APIRouter()", "Body = custom_body\nrouter = APIRouter()"),
        ("return updated", "return current"),
        ("exclude_none=True", "exclude_none=False"),
        ("exclude_none=True", 'exclude_none=True, include={"other"}'),
        (
            "    updated =",
            (
                '    if "label" in patch.model_fields_set:\n        return current.model_copy(update={"label": patch.label})\n'
                "    updated ="
            ),
        ),
        (
            "    updated =",
            "    patch = build_response()\n    updated =",
        ),
        (
            "    await save(updated)",
            '    updated = current.model_copy(update={"label": "override"})\n    await save(updated)',
        ),
        ("exclude_none=True))", "exclude_none=True))  # sarj-noqa: SARJ631 -- exact exception"),
    ],
    ids=[
        "post-create",
        "intentional-json-null-filter",
        "embedded-body",
        "nonnullable-body",
        "alias-generator",
        "rebound-body-marker",
        "unconsumed-update",
        "disabled-filter",
        "projection",
        "presence-handled-separately",
        "rebound-patch",
        "rebound-result",
        "exact-suppression",
    ],
)
def test_ambiguous_and_intentional_paths_are_clean(tmp_path: Path, original: str, replacement: str) -> None:
    assert _findings(tmp_path, _ROUTE.replace(original, replacement)) == []


def test_test_source_is_outside_the_rule_scope(tmp_path: Path) -> None:
    assert _findings(tmp_path, _ROUTE, name="test_routes.py") == []


def test_malformed_source_retains_the_native_parse_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="selected Python source could not be parsed"):
        _findings(tmp_path, _ROUTE.replace("return updated", "return !"))
