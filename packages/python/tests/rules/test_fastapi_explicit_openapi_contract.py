from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.fastapi_explicit_openapi_contract import FastapiExplicitOpenapiContract
from sarj_python_lint.rules.named_record_at_boundaries import NamedRecordAtBoundaries


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


_PUBLIC_EXAMPLES = FastapiExplicitOpenapiContract.public_examples()


def _check(source: str, path: str = "api.py") -> list[Diagnostic]:
    return FastapiExplicitOpenapiContract().check(Path(path), source)


def test_undecorated_functions_do_not_build_route_index() -> None:
    source = """
async def handler(items: list[int]) -> str:
    return str(len(items))

class Helpers:
    def display(self, value: str) -> str:
        return value

def outer():
    async def inner() -> str:
        return "ready"
    return inner
"""
    context = PythonFileContext(Path("service.py"), source)

    assert FastapiExplicitOpenapiContract().check_context(context) == []
    assert "fastapi" not in vars(context)


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_deep_annotation_preserves_openapi_contract_examples(example: RuleExample) -> None:
    annotation = " | ".join(["str"] * 3001 + ["None"])
    source = f"{example.focus_source}\nclass AnnotationCarrier:\n    payload: {annotation}\n"
    assert len(_check(source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize(
    "example",
    tuple(_PUBLIC_EXAMPLES.values()),
    ids=tuple(_PUBLIC_EXAMPLES),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:

    findings = FastapiExplicitOpenapiContract().check(Path(example.focus_path), example.focus_source)

    assert len(findings) == example.expected_count


_PRELUDE = """
from typing import Annotated, Any, Optional
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Query, Request, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

router = APIRouter()
"""


def _source(suffix: str) -> str:
    return f"{_PRELUDE}{suffix}"


def _temporary_package(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir(exist_ok=True)
    package = tmp_path / "app"
    package.mkdir()
    return package


def test_complete_operation_is_clean():
    source = (
        _PRELUDE
        + """
@router.get(
    "/users/{user_id}",
    summary="Read a user",
    description="Returns the public user profile.",
    status_code=status.HTTP_200_OK,
    responses={404: {"description": "User not found"}},
)
async def read_user(
    user_id: Annotated[str, Path(description="Stable user identifier")],
    verbose: Annotated[bool, Query(description="Include optional details")] = False,
    request: Request = None,
) -> UserResponse:
    if not verbose:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return UserResponse(user_id=user_id)
"""
    )
    assert _check(source) == []


def test_success_status_is_required_per_visible_operation():
    source = _source("""
@router.get("/users")
async def users() -> list[UserResponse]:
    return []
""")
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert "[metadata]" in diagnostics[0].message
    assert "status_code" in diagnostics[0].message


def test_descriptive_handler_name_does_not_require_redundant_prose():
    source = _source("""
@router.get("/users", status_code=200)
async def read_visible_users() -> list[UserResponse]:
    return []
""")
    assert _check(source) == []


def test_typed_parameter_does_not_require_redundant_description():
    source = _source("""
@router.get("/users", status_code=200)
async def read_users(limit: Annotated[int, Query()] = 100) -> list[UserResponse]:
    return []
""")
    assert _check(source) == []


@pytest.mark.parametrize(
    "path",
    [
        "docs_src/tutorial/body/tutorial001.py",
        "/repo/docs_src/dependencies/tutorial008.py",
        "/repo/DOCS_SRC/response_model/example.py",
    ],
)
def test_documentation_source_examples_are_excluded(path: str):
    source = _source("""
@router.get("/users")
async def users() -> list[UserResponse]:
    return []
""")

    assert _check(source, path) == []


def test_similarly_named_application_directory_is_still_checked():
    source = _source("""
@router.get("/users")
async def users() -> list[UserResponse]:
    return []
""")

    assert _check(source, "/repo/docs_source/api.py")


@pytest.mark.parametrize(
    ("parameter", "fragment"),
    [
        ("term: str", "explicit Annotated"),
        ("payload: Annotated[dict[str, Any], Body(description='Payload')]", "schema-erasing"),
        ("other: Annotated[str, Path(description='Other')]", "not present in route path"),
    ],
)
def test_request_parameter_contract(parameter: str, fragment: str):
    source = (
        _PRELUDE
        + f"""
@router.post("/items", summary="Create item", description="Creates one item.", status_code=201)
async def create_item({parameter}) -> ItemResponse:
    return ItemResponse()
"""
    )
    diagnostics = _check(source)
    assert any("[parameter]" in diagnostic.message and fragment in diagnostic.message for diagnostic in diagnostics)


def test_dependency_marker_does_not_require_description():
    source = _source("""
@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: Annotated[User, Depends(current_user)]) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    assert _check(source) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "from vendor import Any as Payload",
        "from vendor import object as Payload",
        "class Payload: ...",
    ],
)
def test_foreign_or_named_types_are_not_mistaken_for_schema_erasing_builtins(declaration: str) -> None:
    source = f"""
from fastapi import APIRouter
{declaration}
router = APIRouter()
@router.get('/items', summary='Read items', description='Returns items.', status_code=200)
def items() -> Payload:
    return Payload()
"""
    assert _check(source) == []


def test_pydantic_json_value_is_explicitly_schema_erasing_for_openapi() -> None:
    source = """
from fastapi import APIRouter
from pydantic import JsonValue
router = APIRouter()
@router.get('/items', summary='Read items', description='Returns items.', status_code=200)
def items() -> JsonValue:
    return None
"""
    assert any("erases its OpenAPI schema" in finding.message for finding in _check(source))


def test_same_file_dependency_alias_is_resolved():
    source = _source("""
CurrentUser = Annotated[User, Depends(current_user)]
Actor = CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: Actor) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    assert _check(source) == []


def test_imported_relative_dependency_alias_is_resolved_from_source(tmp_path: Path):
    package = _temporary_package(tmp_path)
    (package / "dependencies.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    source = _source("""
from .dependencies import CurrentUser as Actor

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: Actor) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    assert _check(source, str(package / "api.py")) == []


@pytest.mark.parametrize(
    ("enclosing", "indent", "expected_count"),
    [
        ("def install(Actor):", "    ", 1),
        ("def install(unrelated):", "    ", 0),
        ("class Routes:\n    Actor = User", "    ", 1),
        ("class Routes:\n    Actor = User\n    def install(self):", "        ", 0),
    ],
    ids=("enclosing-parameter", "unshadowed", "class-namespace", "method-skips-class"),
)
def test_imported_dependency_alias_respects_annotation_scope(
    tmp_path: Path, enclosing: str, indent: str, expected_count: int
) -> None:
    package = _temporary_package(tmp_path)
    (package / "dependencies.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    source = _source(f"""
from .dependencies import CurrentUser as Actor
{enclosing}
{indent}@router.get('/me', summary='Read me', description='Returns caller.', status_code=200)
{indent}async def me(user: Actor) -> UserResponse:
{indent}    return UserResponse.model_validate(user)
""")
    diagnostics = _check(source, str(package / "api.py"))
    assert sum("explicit Annotated metadata" in finding.message for finding in diagnostics) == expected_count


def test_imported_absolute_same_package_dependency_alias_is_resolved(tmp_path: Path):
    package = _temporary_package(tmp_path)
    (package / "dependencies.py").write_text(
        "from typing_extensions import Annotated\nimport fastapi as fa\n"
        "CurrentUser = Annotated[User, fa.Security(current_user)]\n",
        encoding="utf-8",
    )
    source = _source("""
import app.dependencies as dependencies

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: dependencies.CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    assert _check(source, str(package / "api.py")) == []


def test_imported_dependency_reexport_is_resolved(tmp_path: Path):
    package = _temporary_package(tmp_path)
    (package / "dependencies.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    (package / "contracts.py").write_text(
        "from .dependencies import CurrentUser as Actor\n",
        encoding="utf-8",
    )
    source = _source("""
from .contracts import Actor

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: Actor) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    assert _check(source, str(package / "api.py")) == []


@pytest.mark.parametrize("style", ["relative", "absolute", "module-root"])
def test_imported_dependency_alias_is_resolved_without_a_git_ancestor(tmp_path: Path, style: str):
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    package = isolated / "app" if style != "module-root" else isolated
    if package != isolated:
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "dependencies.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    imported = {
        "relative": "from .dependencies import CurrentUser",
        "absolute": "from app.dependencies import CurrentUser",
        "module-root": "from dependencies import CurrentUser",
    }[style]
    source = _source(f"""
{imported}

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")

    assert _check(source, str(package / "api.py")) == []


def test_detached_relative_import_cannot_escape_its_package(tmp_path: Path):
    package = tmp_path / "isolated" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package.parent / "dependencies.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    source = _source("""
from ..dependencies import CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")

    diagnostics = _check(source, str(package / "api.py"))

    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


@pytest.mark.parametrize(
    "dependency_source",
    [
        "UserId = str\n",
        "class User: ...\n",
        (
            "from typing import Annotated\nfrom fastapi import Depends\n"
            "CurrentUser = Annotated[User, Depends(first), Depends(second)]\n"
        ),
        "CurrentUser =\n",
        "CurrentUser = Other\nOther = CurrentUser\n",
    ],
    ids=("scalar-alias", "model", "multiple-markers", "malformed-module", "alias-cycle"),
)
def test_unproven_imported_annotations_remain_diagnostic(tmp_path: Path, dependency_source: str):
    package = _temporary_package(tmp_path)
    (package / "dependencies.py").write_text(dependency_source, encoding="utf-8")
    imported = "UserId" if dependency_source.startswith("UserId") else "User"
    if dependency_source.startswith(("from typing", "CurrentUser")):
        imported = "CurrentUser"
    source = _source(f"""
from .dependencies import {imported}

@router.get("/items", summary="Read items", description="Returns items.", status_code=200)
async def items(value: {imported}) -> ItemResponse:
    return ItemResponse()
""")
    diagnostics = _check(source, str(package / "api.py"))
    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


@pytest.mark.parametrize("rebind_target", ["consumer", "dependency"])
def test_rebound_imported_dependency_alias_remains_diagnostic(tmp_path: Path, rebind_target: str):
    package = _temporary_package(tmp_path)
    dependency_source = (
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n"
    )
    if rebind_target == "dependency":
        dependency_source += "CurrentUser = User\n"
    (package / "dependencies.py").write_text(dependency_source, encoding="utf-8")
    consumer_rebind = "CurrentUser = User\n" if rebind_target == "consumer" else ""
    source = _source(f"""
from .dependencies import CurrentUser
{consumer_rebind}
@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    diagnostics = _check(source, str(package / "api.py"))
    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


def test_unresolved_third_party_alias_remains_diagnostic():
    source = _source("""
from external_package.dependencies import CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    diagnostics = _check(source)
    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


def test_quoted_imported_alias_remains_diagnostic_without_scope_guessing(tmp_path: Path):
    package = _temporary_package(tmp_path)
    (package / "dependencies.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    source = _source("""
from .dependencies import CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: "CurrentUser") -> UserResponse:
    return UserResponse.model_validate(user)
""")
    diagnostics = _check(source, str(package / "api.py"))
    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


def test_symlinked_dependency_module_remains_diagnostic(tmp_path: Path):
    package = _temporary_package(tmp_path)
    target = tmp_path / "real_dependencies.py"
    target.write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    (package / "dependencies.py").symlink_to(target)
    source = _source("""
from .dependencies import CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    diagnostics = _check(source, str(package / "api.py"))
    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


def test_relative_import_cannot_escape_checkout(tmp_path: Path):
    package = _temporary_package(tmp_path)
    routes = package / "routes"
    routes.mkdir()
    outside = tmp_path.parent / "outside_dependencies.py"
    outside.write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    source = _source("""
from ....outside_dependencies import CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    diagnostics = _check(source, str(routes / "api.py"))
    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


def test_dependency_reexport_depth_is_bounded(tmp_path: Path):
    package = _temporary_package(tmp_path)
    for index in range(8):
        (package / f"dependency_{index}.py").write_text(
            f"from .dependency_{index + 1} import CurrentUser\n",
            encoding="utf-8",
        )
    (package / "dependency_8.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    source = _source("""
from .dependency_0 import CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
""")
    diagnostics = _check(source, str(package / "api.py"))
    assert any("explicit Annotated metadata" in diagnostic.message for diagnostic in diagnostics)


def test_imported_module_is_read_once_per_source_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    package = _temporary_package(tmp_path)
    dependency = package / "dependencies.py"
    dependency.write_text(
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(current_user)]\n",
        encoding="utf-8",
    )
    original_read_bytes = Path.read_bytes
    reads: list[Path] = []

    def counted_read_bytes(path: Path) -> bytes:
        if path == dependency:
            reads.append(path)
        return original_read_bytes(path)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- native Python source reads are intercepted to verify cache behavior through the public rule.
        Path, "read_bytes", counted_read_bytes
    )
    source = _source("""
from .dependencies import CurrentUser

@router.get("/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me(actor: CurrentUser, auditor: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(actor)
""")
    assert _check(source, str(package / "api.py")) == []
    assert reads == [dependency]


def test_ruff_owned_annotation_defects_do_not_duplicate():
    source = _source("""
@router.get("/users", summary="Read users", description="Returns users.", status_code=200)
async def users(limit = Query(10)):
    return []
""")
    assert _check(source) == []


@pytest.mark.parametrize(
    ("annotation", "extra"),
    [
        ("Any", ""),
        ("object", ""),
        ("dict[str, Any]", ""),
        ("UserResponse", ", response_model=None"),
        ("Optional[UserResponse]", ", response_model=None"),
        ("StreamingResponse", ""),
    ],
)
def test_response_contract_rejects_openapi_erasing_shapes(annotation: str, extra: str):
    source = (
        _PRELUDE
        + f"""
@router.get("/users", summary="Read users", description="Returns users.", status_code=200{extra})
async def users() -> {annotation}:
    raise NotImplementedError
"""
    )
    diagnostics = _check(source)
    assert any("[return]" in diagnostic.message for diagnostic in diagnostics)


def test_explicit_file_response_is_clean():
    source = (
        _PRELUDE
        + """
@router.get(
    "/report",
    summary="Download report",
    description="Returns the generated report.",
    status_code=200,
    response_class=FileResponse,
    response_model=None,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def report() -> FileResponse:
    return FileResponse("report.pdf")
"""
    )
    assert _check(source) == []


def test_no_content_response_has_no_schema():
    source = (
        _PRELUDE
        + """
@router.delete(
    "/items/{item_id}",
    summary="Delete item",
    description="Deletes one item.",
    status_code=204,
    response_model=None,
)
async def delete_item(item_id: Annotated[str, Path(description="Item identifier")]) -> None:
    return None
"""
    )
    assert _check(source) == []


def test_no_content_none_return_does_not_require_redundant_response_model_none():
    source = _source("""
@router.delete("/items", summary="Delete items", description="Deletes items.", status_code=204)
async def delete_items() -> None:
    return None
""")
    assert _check(source) == []


@pytest.mark.parametrize(
    "status_code",
    [
        "204",
        "205",
        "304",
        "status.HTTP_204_NO_CONTENT",
        "status.HTTP_205_RESET_CONTENT",
        "status.HTTP_304_NOT_MODIFIED",
    ],
)
def test_no_content_response_does_not_require_response_class(status_code: str):
    source = _source(f"""
@router.delete("/items", summary="Delete items", description="Deletes items.", status_code={status_code})
async def delete_items() -> Response:
    return Response(status_code={status_code})
""")
    assert _check(source) == []


def test_reset_content_does_not_add_a_custom_response_annotation_requirement():
    source = _source("""
class EmptyResponse(Response):
    pass

@router.delete("/items", status_code=205)
async def delete_items() -> EmptyResponse:
    return EmptyResponse(status_code=205)
""")
    assert _check(source) == []


def test_reset_content_accepts_inherited_response_metadata_without_a_body_schema():
    source = _source("""
reset_router = APIRouter(default_response_class=Response, responses={205: {"description": "Reset view"}})

@reset_router.post("/reset", status_code=status.HTTP_205_RESET_CONTENT)
async def reset() -> Response:
    return Response(status_code=status.HTTP_205_RESET_CONTENT)
""")
    assert _check(source) == []


@pytest.mark.parametrize(
    ("setup", "status"),
    [
        ("MODULE_LABEL = str(status)", "status.HTTP_204_NO_CONTENT"),
        ("alias = status; alias.HTTP_204_NO_CONTENT = selected", "status.HTTP_204_NO_CONTENT"),
        ("def select_status(): return 204", "select_status()"),
    ],
)
def test_unresolved_explicit_status_does_not_guess_a_response_body(setup: str, status: str):
    source = _source(f"""
{setup}

@router.delete("/items", status_code={status})
async def delete_items() -> Response:
    return Response(status_code=204)
""")
    assert _check(source) == []


def test_unresolved_status_does_not_guess_the_status_of_a_documented_record():
    source = _source("""
MODULE_LABEL = str(status)

@router.post("/items", status_code=status.HTTP_201_CREATED, responses={201: {"model": ItemResponse}})
async def create_item():
    return {"id": "item-1"}
""")
    assert _check(source) == []


@pytest.mark.parametrize("status", ["", ", status_code=None", ", status_code=200"])
def test_known_default_status_keeps_record_inference_on_its_primary_response(status: str):
    source = _source(f"""
@router.post("/items", responses={{201: {{"model": ItemResponse}}}}{status})
async def create_item():
    return {{"id": "item-1"}}
""")
    assert any("fixed-shape dictionary" in finding.message for finding in _check(source))


@pytest.mark.parametrize("status", ["", ", status_code=None", ", status_code=200"])
def test_known_default_status_preserves_response_metadata_requirements(status: str):
    source = _source(f"""
@router.get("/items"{status})
async def read_items() -> Response:
    return Response("items")
""")
    assert any("response_class" in finding.message for finding in _check(source))


def test_unpacked_metadata_does_not_guess_a_missing_alternate_response():
    source = _source("""
OPTIONS = {"responses": {404: {"description": "Missing"}}}

@router.get("/items", status_code=200, **OPTIONS)
async def read_items() -> ItemResponse:
    raise HTTPException(status_code=404)
""")
    assert _check(source) == []


@pytest.mark.parametrize("status", ["", ", status_code=None"])
def test_redirect_response_default_is_its_native_status(status: str):
    source = _source(f"""
@router.get("/redirect", response_class=RedirectResponse{status})
async def redirect() -> RedirectResponse:
    return RedirectResponse("/target", status_code=307)
""")
    assert all("[metadata]" in finding.message for finding in _check(source))


@pytest.mark.parametrize("constructor", ["default_response_class=RedirectResponse", "**OPTIONS"])
def test_inherited_response_default_does_not_guess_a_json_body(constructor: str):
    source = _source(f"""
OPTIONS = {{"default_response_class": RedirectResponse}}
redirect_router = APIRouter({constructor})
alias = redirect_router

@alias.get("/redirect")
async def redirect() -> RedirectResponse:
    return RedirectResponse("/target", status_code=307)
""")
    assert all("[metadata]" in finding.message for finding in _check(source))


def test_custom_response_default_is_not_assumed_to_be_200():
    source = _source("""
class ResetResponse(Response):
    def __init__(self, content=None, status_code=205):
        super().__init__(content=content, status_code=status_code)

@router.get("/reset", response_class=ResetResponse)
async def reset() -> Response:
    return Response(status_code=205)
""")
    assert all("[metadata]" in finding.message for finding in _check(source))


@pytest.mark.parametrize("metadata", ["", ", status_code=None", ", status_code=200"])
def test_unstable_response_provider_does_not_guess_default_body_metadata(metadata: str):
    source = _source(f"""
import fastapi.responses as wire
wire.JSONResponse.media_type = None

@router.get("/items"{metadata})
async def read_items() -> Response:
    return Response("items")
""")
    assert all("[metadata]" in finding.message for finding in _check(source))


def test_response_provider_uncertainty_keeps_literal_status_validation():
    source = _source("""
import fastapi.responses as wire
mutate(wire)

@router.get("/items", status_code=700)
async def read_items() -> Response:
    return Response("items", status_code=700)
""")
    assert any("[status]" in finding.message for finding in _check(source))


def test_response_provider_uncertainty_keeps_known_alternate_response_validation():
    source = _source("""
import fastapi.responses as wire
mutate(wire)

@router.get("/items", status_code=200)
async def read_items() -> ItemsResponse:
    raise HTTPException(status_code=404)
""")
    assert any("404" in finding.message and "responses" in finding.message for finding in _check(source))


def test_constructor_unpacked_responses_do_not_guess_an_omitted_alternate():
    source = _source("""
OPTIONS = {"responses": {404: {"description": "Missing"}}}
configured = APIRouter(**OPTIONS)

@configured.get("/items", status_code=200)
async def read_items() -> ItemResponse:
    raise HTTPException(status_code=404)
""")
    assert _check(source) == []


@pytest.mark.parametrize(
    "shadow",
    [
        "status = provider",
        "from project import status",
        "status.HTTP_404_NOT_FOUND = replacement",
        "del status.HTTP_404_NOT_FOUND",
        "setattr(status, 'HTTP_404_NOT_FOUND', replacement)",
        "alias = status; alias.HTTP_404_NOT_FOUND = replacement",
    ],
)
def test_local_status_changes_do_not_guess_an_escaping_response_code(shadow: str):
    source = _source(f"""
@router.get("/items", status_code=200)
async def read_items() -> ItemResponse:
    {shadow}
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
""")
    assert _check(source) == []


def test_conflicting_status_enum_import_does_not_guess_an_escaping_response_code():
    source = _source("""
from http import HTTPStatus as Codes
from project import HTTPStatus as Codes

@router.get("/items", status_code=200)
async def read_items() -> ItemResponse:
    raise HTTPException(status_code=Codes.NOT_FOUND)
""")
    assert _check(source) == []


def test_mutation_through_an_imported_alias_does_not_guess_an_escaping_response_code():
    source = _source("""
from starlette import status as codes

@router.get("/items", status_code=200)
async def read_items() -> ItemResponse:
    codes.HTTP_404_NOT_FOUND = replacement
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
""")
    assert _check(source) == []


def test_content_response_still_requires_response_class():
    source = _source("""
@router.get("/items", summary="Read items", description="Returns items.", status_code=200)
async def read_items() -> Response:
    return Response(content="items")
""")
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert "response_class" in diagnostics[0].message


def test_no_content_response_rejects_model():
    source = _source("""
@router.delete("/items", summary="Delete items", description="Deletes items.", status_code=204)
async def delete_items() -> ItemResponse:
    return ItemResponse()
""")
    assert any("[return]" in diagnostic.message for diagnostic in _check(source))


@pytest.mark.parametrize("method", ["get", "head"])
def test_get_and_head_body_are_rejected(method: str):
    source = (
        _PRELUDE
        + f"""
@router.{method}("/search", summary="Search", description="Searches items.", status_code=200)
async def search(payload: Annotated[SearchBody, Body(description="Search criteria")]) -> SearchResponse:
    return SearchResponse()
"""
    )
    assert any(
        "[parameter]" in diagnostic.message and "request body" in diagnostic.message for diagnostic in _check(source)
    )


def test_response_projection_is_rejected():
    source = (
        _PRELUDE
        + """
@router.get(
    "/users",
    summary="Read users",
    description="Returns users.",
    status_code=200,
    response_model=UserResponse,
    response_model_exclude={"secret"},
)
async def users() -> UserResponse:
    return UserResponse()
"""
    )
    assert any(
        "[return]" in diagnostic.message and "dedicated output model" in diagnostic.message
        for diagnostic in _check(source)
    )


def test_direct_http_exception_requires_documented_response():
    source = (
        _PRELUDE
        + """
@router.get("/users/{user_id}", summary="Read user", description="Returns a user.", status_code=200)
async def user(user_id: Annotated[str, Path(description="User identifier")]) -> UserResponse:
    raise HTTPException(status_code=404)
"""
    )
    assert any("[responses]" in diagnostic.message and "404" in diagnostic.message for diagnostic in _check(source))


def test_http_status_enum_is_resolved():
    source = _source("""
from http import HTTPStatus as HS

@router.get("/users", summary="Read users", description="Returns users.", status_code=HS.OK)
async def users() -> UserResponse:
    raise HTTPException(status_code=HS.NOT_FOUND)
""")
    assert any("[responses]" in diagnostic.message and "404" in diagnostic.message for diagnostic in _check(source))


@pytest.mark.parametrize(
    ("imports", "status_expr"),
    [
        ("from starlette.status import HTTP_404_NOT_FOUND", "HTTP_404_NOT_FOUND"),
        ("from fastapi import status as http_status", "http_status.HTTP_404_NOT_FOUND"),
        ("import http", "http.HTTPStatus.NOT_FOUND"),
    ],
)
def test_proven_status_import_forms_are_resolved(imports: str, status_expr: str):
    source = (
        _PRELUDE
        + f"""
{imports}

@router.get("/users", summary="Read users", description="Returns users.", status_code=200)
async def users() -> UserResponse:
    raise HTTPException(status_code={status_expr})
"""
    )
    assert any("[responses]" in diagnostic.message and "404" in diagnostic.message for diagnostic in _check(source))


def test_string_response_code_documents_direct_exception():
    source = (
        _PRELUDE
        + """
@router.get(
    "/users",
    summary="Read users",
    description="Returns users.",
    status_code=200,
    responses={"404": {"description": "Not found"}},
)
async def users() -> UserResponse:
    raise HTTPException(status_code=404)
"""
    )
    assert _check(source) == []


def test_direct_alternate_response_requires_documentation():
    source = _source("""
@router.get("/exports", summary="Read export", description="Returns an export.", status_code=200)
async def export() -> ExportResponse:
    return FileResponse("pending.txt", status_code=202)
""")
    assert any("[responses]" in diagnostic.message and "202" in diagnostic.message for diagnostic in _check(source))


def test_dynamic_responses_are_accepted_as_unverifiable():
    source = (
        _PRELUDE
        + """
@router.get(
    "/users/{user_id}",
    summary="Read user",
    description="Returns a user.",
    status_code=200,
    responses=COMMON_RESPONSES,
)
async def user(user_id: Annotated[str, Path(description="User identifier")]) -> UserResponse:
    raise HTTPException(status_code=404)
"""
    )
    assert _check(source) == []


def test_raw_request_body_requires_openapi_extra():
    source = _source("""
@router.post("/events", summary="Receive event", description="Receives an event.", status_code=202)
async def event(request: Request) -> Ack:
    payload = await request.json()
    return Ack(payload=payload)
""")
    assert any(
        "[parameter]" in diagnostic.message and "requestBody" in diagnostic.message for diagnostic in _check(source)
    )


def test_local_duplicate_and_shadowed_routes_are_rejected():
    source = (
        _PRELUDE
        + """
@router.get("/users/{user_id}", summary="Read user", description="Returns a user.", status_code=200)
async def user(user_id: Annotated[str, Path(description="User identifier")]) -> UserResponse: ...

@router.get("/users/me", summary="Read me", description="Returns the caller.", status_code=200)
async def me() -> UserResponse: ...

@router.get("/users/me", summary="Read me again", description="Returns the caller.", status_code=200)
async def me_again() -> UserResponse: ...
"""
    )
    messages = [diagnostic.message for diagnostic in _check(source)]
    assert any("[routing]" in message and "shadowed" in message for message in messages)
    assert any("[routing]" in message and "duplicate" in message for message in messages)


@pytest.mark.parametrize("first_path", ["/items", "/{item_id}"])
def test_mutually_exclusive_routes_do_not_imply_a_duplicate_or_shadow(first_path: str):
    parameter = "item_id: Annotated[str, Path()]" if "{" in first_path else ""
    source = _source(f"""
if enabled:
    @router.get("{first_path}", status_code=200)
    async def preferred({parameter}) -> str:
        return "preferred"
else:
    @router.get("/items", status_code=200)
    async def fallback() -> str:
        return "fallback"
""")
    assert _check(source) == []


def test_conditional_route_does_not_hide_an_unconditional_duplicate():
    source = _source("""
if enabled:
    @router.get("/items", status_code=200)
    async def optional() -> str:
        return "optional"

@router.get("/items", status_code=200)
async def first() -> str:
    return "first"

@router.get("/items", status_code=200)
async def second() -> str:
    return "second"
""")
    [finding] = _check(source)
    assert finding.message == "[routing] duplicate GET /items route."


def test_independent_router_factories_do_not_conflict():
    source = _source("""
def first() -> APIRouter:
    router = APIRouter()

    @router.get("/items", summary="Read first", description="Returns first items.", status_code=200)
    async def items() -> FirstResponse: ...
    return router

def second() -> APIRouter:
    router = APIRouter()

    @router.get("/items", summary="Read second", description="Returns second items.", status_code=200)
    async def items() -> SecondResponse: ...
    return router
""")
    assert _check(source) == []


@pytest.mark.parametrize(
    "decorators",
    [
        pytest.param(('get("/items")', 'get("/other")'), id="different-paths"),
        pytest.param(('get("/items")', 'post("/items")'), id="different-methods"),
        pytest.param(('api_route("/items", methods=["GET", "POST", "DELETE"])',), id="multiple-methods"),
    ],
)
def test_literal_operation_ids_must_be_unique(decorators: tuple[str, ...]):
    operations = "\n".join(
        f"@router.{decorator[:-1]}, status_code=200, operation_id='items')\n"
        f"async def operation_{index}() -> ItemResponse: ...\n"
        for index, decorator in enumerate(decorators)
    )
    findings = _check(_source(operations))
    assert len(findings) == 1
    assert findings[0].message == ("[operation-id] duplicate operation_id `items`; use a unique ID for each operation.")


def test_operation_id_conflicts_follow_router_and_decorator_aliases():
    source = _source("""
alias = router
read = alias.get
@read('/items', status_code=200, operation_id='items')
async def items() -> ItemResponse: ...
@router.post('/items', status_code=200, operation_id='items')
async def create_item() -> ItemResponse: ...
""")
    findings = _check(source)
    assert len(findings) == 1
    assert "[operation-id]" in findings[0].message


def test_stacked_operations_cannot_share_a_literal_operation_id():
    source = _source("""
@router.get('/items', status_code=200, operation_id='items')
@router.post('/items', status_code=200, operation_id='items')
async def items() -> ItemResponse: ...
""")
    findings = _check(source)
    assert len(findings) == 1
    assert "[operation-id]" in findings[0].message


@pytest.mark.parametrize(
    ("first_options", "second_options"),
    [
        pytest.param("operation_id='items'", "operation_id='other_items'", id="unique"),
        pytest.param("", "", id="generated-ids"),
        pytest.param("operation_id=''", "operation_id=''", id="empty-ids-use-generated-default"),
        pytest.param("operation_id='items'", "operation_id='Items'", id="case-sensitive"),
        pytest.param("operation_id=operation_name", "operation_id=operation_name", id="dynamic-ids"),
        pytest.param("operation_id='items', include_in_schema=False", "operation_id='items'", id="hidden-first"),
        pytest.param("operation_id='items'", "operation_id='items', include_in_schema=False", id="hidden-second"),
        pytest.param(
            "operation_id='items'", "operation_id='items', openapi_extra={'operationId': 'other'}", id="override"
        ),
        pytest.param("operation_id='items'", "operation_id='items', openapi_extra=metadata", id="opaque-override"),
        pytest.param("operation_id='items', **options", "operation_id='items'", id="unpacked-first"),
        pytest.param("operation_id='items'", "operation_id='items', **options", id="unpacked-second"),
    ],
)
def test_operation_ids_preserve_valid_and_unverifiable_contracts(first_options: str, second_options: str):
    source = _source(f"""
@router.get('/items', status_code=200, {first_options})
async def items() -> ItemResponse: ...
@router.post('/items', status_code=200, {second_options})
async def create_item() -> ItemResponse: ...
""")
    assert _check(source) == []


def test_duplicate_route_uses_existing_diagnostic_instead_of_operation_id_conflict():
    source = _source("""
@router.get('/items', status_code=200, operation_id='items')
async def items() -> ItemResponse: ...
@router.get('/items', status_code=200, operation_id='items')
async def other_items() -> ItemResponse: ...
""")
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].message == "[routing] duplicate GET /items route."


def test_operation_ids_do_not_assume_independent_routers_share_a_schema():
    source = _source("""
other = APIRouter()
@router.get('/items', status_code=200, operation_id='items')
async def items() -> ItemResponse: ...
@other.post('/items', status_code=200, operation_id='items')
async def other_items() -> ItemResponse: ...

def factory() -> APIRouter:
    router = APIRouter()
    @router.get('/items', status_code=200, operation_id='items')
    async def items() -> ItemResponse: ...
    return router
""")
    assert _check(source) == []


def test_hidden_router_operation_ids_are_excluded():
    source = """
from fastapi import APIRouter
router = APIRouter(include_in_schema=False)
@router.get('/items', status_code=200, operation_id='items')
async def items() -> ItemResponse: ...
@router.post('/items', status_code=200, operation_id='items')
async def other_items() -> ItemResponse: ...
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "decorator",
    [
        pytest.param("get(route_path)", id="unknown-path"),
        pytest.param('api_route("/items", methods=methods)', id="unknown-methods"),
        pytest.param('api_route("/items", methods=["GET", "GET"])', id="repeated-same-method"),
    ],
)
def test_operation_ids_require_distinct_known_operations(decorator: str):
    source = _source(f"""
@router.get('/items', status_code=200, operation_id='items')
async def items() -> ItemResponse: ...
@router.{decorator[:-1]}, status_code=200, operation_id='items')
async def other_items() -> ItemResponse: ...
""")
    assert not any("[operation-id]" in finding.message for finding in _check(source))


@pytest.mark.parametrize(
    "registration",
    [
        pytest.param(
            "if condition:\n"
            "    @router.get('/one', status_code=200, operation_id='items')\n"
            "    def one() -> ItemResponse: ...\n"
            "else:\n"
            "    @router.post('/two', status_code=200, operation_id='items')\n"
            "    def two() -> ItemResponse: ...\n",
            id="exclusive-branches",
        ),
        pytest.param(
            "try:\n"
            "    initialize()\n"
            "    @router.get('/one', status_code=200, operation_id='items')\n"
            "    def one() -> ItemResponse: ...\n"
            "except RuntimeError:\n"
            "    @router.post('/two', status_code=200, operation_id='items')\n"
            "    def two() -> ItemResponse: ...\n",
            id="fallback-registration",
        ),
        pytest.param(
            "match mode:\n"
            "    case 'one':\n"
            "        @router.get('/one', status_code=200, operation_id='items')\n"
            "        def one() -> ItemResponse: ...\n"
            "    case 'two':\n"
            "        @router.post('/two', status_code=200, operation_id='items')\n"
            "        def two() -> ItemResponse: ...\n",
            id="exclusive-match-cases",
        ),
        pytest.param(
            "@router.get('/one', status_code=200, operation_id='items')\n"
            "def one() -> ItemResponse: ...\n"
            "for value in values:\n"
            "    @router.post('/two', status_code=200, operation_id='items')\n"
            "    def two() -> ItemResponse: ...\n",
            id="possibly-empty-loop",
        ),
    ],
)
def test_operation_ids_do_not_assume_conditional_registrations_coexist(registration: str):
    assert _check(_source(registration)) == []


def test_handler_body_conditions_do_not_hide_operation_id_conflicts():
    source = _source("""
@router.get('/one', status_code=200, operation_id='items')
def one() -> ItemResponse:
    if condition:
        return ItemResponse()
    return ItemResponse()
@router.post('/two', status_code=200, operation_id='items')
def two() -> ItemResponse: ...
""")
    [finding] = _check(source)
    assert "[operation-id]" in finding.message


@pytest.mark.parametrize(
    ("binding", "indent"),
    [
        pytest.param(
            "from fastapi import APIRouter\nAPIRouter = OtherRouter\nrouter = APIRouter()", "", id="rebound-constructor"
        ),
        pytest.param("import fastapi as api\napi = other\nrouter = api.APIRouter()", "", id="rebound-module"),
        pytest.param(
            "from fastapi import APIRouter\ndef register(APIRouter):\n    router = APIRouter()",
            "    ",
            id="parameter-shadow",
        ),
    ],
)
def test_operation_ids_require_proven_fastapi_constructors(binding: str, indent: str):
    source = f"""
{binding}
{indent}@router.get('/one', status_code=200, operation_id='items')
{indent}def one() -> ItemResponse: ...
{indent}@router.post('/two', status_code=200, operation_id='items')
{indent}def two() -> ItemResponse: ...
"""
    assert _check(source) == []


def test_hidden_websocket_test_generated_and_unrelated_routes_are_ignored():
    hidden = _source("""
@router.get("/internal", include_in_schema=False)
async def internal(value):
    return value

@router.websocket("/ws")
async def ws(socket): ...
""")
    assert _check(hidden) == []
    assert _check(_source("@router.get('/x')\nasync def x(): ...\n"), "tests/api.py") == []
    assert _check(f"# Generated by openapi-generator\n{_source("@router.get('/x')\nasync def x(): ...\n")}") == []
    assert _check("@client.get('/x')\ndef x(): return {}\n") == []


def test_router_level_schema_exclusion_is_inherited_without_cross_scope_leakage():
    source = """
from fastapi import APIRouter

def hidden_factory() -> APIRouter:
    router = APIRouter(include_in_schema=False)

    @router.get("/internal")
    async def internal(value):
        return value
    return router

def visible_factory() -> APIRouter:
    router = APIRouter()

    @router.get("/public")
    async def public() -> PublicResponse:
        return PublicResponse()
    return router
"""
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 15
    assert "[metadata]" in diagnostics[0].message


def test_path_marker_alias_matches_the_route_contract_name():
    source = (
        _PRELUDE
        + """
@router.get(
    "/items/{item_id}",
    summary="Read item",
    description="Returns an item.",
    status_code=200,
)
async def item(identifier: Annotated[str, Path(alias="item_id", description="Item identifier")]) -> ItemResponse:
    return ItemResponse()
"""
    )
    assert _check(source) == []


def test_proven_self_router_is_recognized_but_unproven_attribute_is_not():
    source = """
from fastapi import APIRouter

class Routes:
    def __init__(self) -> None:
        self.router = APIRouter()

        @self.router.get("/items")
        async def items() -> ItemResponse:
            return ItemResponse()

class Client:
    def register(self) -> None:
        @self.router.get("/remote")
        async def remote():
            return {}
"""
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 8
    assert "[metadata]" in diagnostics[0].message


def test_typed_legacy_parameter_marker_requires_annotated():
    source = _source("""
@router.post("/items", summary="Create item", description="Creates an item.", status_code=201)
async def create_item(payload: dict[str, str] = Body(description="Payload")) -> ItemResponse:
    return ItemResponse()
""")
    diagnostics = _check(source)
    assert any("[parameter]" in diagnostic.message and "Annotated" in diagnostic.message for diagnostic in diagnostics)


def test_file_response_class_documents_its_wire_format_without_a_response_model():
    clean = (
        _PRELUDE
        + """
@router.get(
    "/report",
    summary="Download report",
    description="Returns the generated report.",
    status_code=200,
    response_class=FileResponse,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def report() -> FileResponse:
    return FileResponse("report.pdf")
"""
    )
    assert _check(clean) == []

    without_redundant_content = clean.replace('    responses={200: {"content": {"application/pdf": {}}}},\n', "")
    assert _check(without_redundant_content) == []


def test_no_content_return_contract_problems_are_aggregated_per_handler():
    source = _source("""
@router.get(
    "/stream",
    summary="Stream report",
    description="Streams the generated report.",
    status_code=204,
    response_model=ItemResponse,
)
async def stream() -> StreamingResponse:
    return StreamingResponse(iter(()))
""")
    diagnostics = [diagnostic for diagnostic in _check(source) if "[return]" in diagnostic.message]
    assert len(diagnostics) == 1
    assert "response_class" not in diagnostics[0].message
    assert "must not declare a response model" in diagnostics[0].message


def test_unrelated_framework_shaped_symbols_are_ignored():
    source = """
from typing import Annotated as RealAnnotated
from fastapi import APIRouter
import aiohttp
import fake

router = APIRouter()

class Query: ...
class Annotated:
    def __class_getitem__(cls, value): ...

@router.get("/items", summary="Read items", description="Returns items.", status_code=200)
async def items(
    request: fake.Request,
    value: Annotated[str, Query(description="Fake")],
) -> aiohttp.Response:
    raise fake.HTTPException(status_code=fake.NOT_HTTP_404_VALUE)
"""
    diagnostics = _check(source)
    messages = [diagnostic.message for diagnostic in diagnostics]
    assert messages == [
        "[parameter] `request` requires explicit Annotated metadata.",
        "[parameter] `value` requires explicit Annotated metadata.",
    ]


def test_api_route_literal_methods_drive_body_and_conflict_checks():
    source = _source("""
@router.api_route(
    "/items",
    methods=["GET"],
    summary="Read items",
    description="Returns items.",
    status_code=200,
)
async def items(payload: Annotated[ItemBody, Body(description="Filter")]) -> ItemResponse: ...

@router.get("/items", summary="Read items again", description="Returns items.", status_code=200)
async def items_again() -> ItemResponse: ...
""")
    messages = [diagnostic.message for diagnostic in _check(source)]
    assert any("GET operations must not declare a request body" in message for message in messages)
    assert any("duplicate GET /items" in message for message in messages)


def test_path_placeholder_requires_path_marker_and_dynamic_alias_is_unverifiable():
    wrong = (
        _PRELUDE
        + """
@router.get("/items/{item_id}", summary="Read item", description="Returns an item.", status_code=200)
async def item(item_id: Annotated[str, Query(description="Item identifier")]) -> ItemResponse: ...
"""
    )
    assert any("requires a Path marker" in diagnostic.message for diagnostic in _check(wrong))

    dynamic = (
        _PRELUDE
        + """
@router.get("/items/{item_id}", summary="Read item", description="Returns an item.", status_code=200)
async def item(identifier: Annotated[str, Path(alias=PATH_NAME, description="Item identifier")]) -> ItemResponse: ...
"""
    )
    assert _check(dynamic) == []


@pytest.mark.parametrize(
    ("parameter", "expected"),
    [
        ("item_id: str", "explicit Annotated metadata"),
        ("item_id: Annotated[str, Metadata()]", "exactly one FastAPI parameter marker"),
    ],
)
def test_invalid_path_parameter_metadata_has_one_actionable_diagnostic(parameter: str, expected: str):
    source = _source(f"""
@router.get("/items/{{item_id}}", summary="Read item", description="Returns an item.", status_code=200)
async def item({parameter}) -> ItemResponse: ...
""")
    diagnostics = [diagnostic for diagnostic in _check(source) if "[parameter]" in diagnostic.message]
    assert [diagnostic.message for diagnostic in diagnostics] == [f"[parameter] `item_id` requires {expected}."]


def test_absent_path_parameter_still_requires_path_marker():
    source = _source("""
@router.get("/items/{item_id}", summary="Read item", description="Returns an item.", status_code=200)
async def item() -> ItemResponse: ...
""")
    diagnostics = [diagnostic for diagnostic in _check(source) if "[parameter]" in diagnostic.message]
    assert [diagnostic.message for diagnostic in diagnostics] == [
        "[parameter] route path `item_id` requires a Path marker."
    ]


def test_typed_path_converter_does_not_shadow_incompatible_static_route():
    source = (
        _PRELUDE
        + """
@router.get("/users/{user_id:int}", summary="Read user", description="Returns a user.", status_code=200)
async def user(user_id: Annotated[int, Path(description="User identifier")]) -> UserResponse: ...

@router.get("/users/me", summary="Read me", description="Returns me.", status_code=200)
async def me() -> UserResponse: ...
"""
    )
    assert _check(source) == []


def test_receiver_resolution_obeys_shadowing_classes_and_closure_scopes():
    shadowed = """
from fastapi import APIRouter
router = APIRouter()

def attach(router):
    @router.get("/remote")
    async def remote():
        return {}
"""
    assert _check(shadowed) == []

    classes = """
from fastapi import APIRouter

class Hidden:
    router = APIRouter(include_in_schema=False)

    @router.get("/hidden")
    async def hidden(self): ...

class Visible:
    router = APIRouter()

    @router.get("/visible")
    async def visible(self) -> VisibleResponse: ...
"""
    diagnostics = _check(classes)
    assert len(diagnostics) == 1
    assert "[metadata]" in diagnostics[0].message


def test_scoped_import_and_loop_targets_shadow_outer_router():
    source = """
from fastapi import APIRouter
router = APIRouter()

def imported() -> None:
    import client as router

    @router.get("/remote")
    async def remote(): ...

def looped(clients) -> None:
    for router in clients:
        @router.get("/remote")
        async def remote(): ...
"""
    assert _check(source) == []


def test_hidden_routes_still_participate_in_runtime_ordering():
    source = (
        _PRELUDE
        + """
@router.get("/users/{name}", include_in_schema=False)
async def hidden(name): ...

@router.get("/users/me", summary="Read me", description="Returns me.", status_code=200)
async def me() -> UserResponse: ...
"""
    )
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert "[routing]" in diagnostics[0].message
    assert "shadowed" in diagnostics[0].message


def test_direct_response_class_must_match_concrete_return_type():
    source = (
        _PRELUDE
        + """
from fastapi.responses import JSONResponse

@router.get(
    "/report",
    summary="Download report",
    description="Returns the generated report.",
    status_code=200,
    response_class=JSONResponse,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def report() -> FileResponse:
    return FileResponse("report.pdf")
"""
    )
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert "conflicts with response_class" in diagnostics[0].message

    closure = """
from fastapi import APIRouter

def factory() -> APIRouter:
    router = APIRouter()

    def register() -> None:
        @router.get("/items")
        async def items() -> ItemResponse: ...

    register()
    return router
"""
    diagnostics = _check(closure)
    assert len(diagnostics) == 1
    assert "[metadata]" in diagnostics[0].message


def test_aliases_are_resolved_without_receiver_name_guesses():
    source = """
import fastapi as fa
from typing import Annotated as A

api = fa.FastAPI()
read = api.get

@read("/items/{item_id}", summary="Read item", description="Returns an item.", status_code=200)
async def item(item_id: A[str, fa.Path(description="Item identifier")]) -> ItemResponse:
    return ItemResponse()
"""
    assert _check(source) == []


def test_sarj008_cedes_proven_routes_to_sarj094():
    source = (
        _PRELUDE
        + """
@router.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok"}
"""
    )
    assert NamedRecordAtBoundaries().check(Path("api.py"), source) == []
    assert FastapiExplicitOpenapiContract().check(Path("api.py"), source)


@pytest.mark.parametrize("response_model", ["", ", response_model=None"])
def test_sarj094_owns_visible_unannotated_record_routes(response_model: str):
    hidden = """
from fastapi import APIRouter
from typing import Any
router = APIRouter(include_in_schema=False)

@router.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok"}
"""
    assert FastapiExplicitOpenapiContract().check(Path("api.py"), hidden) == []
    assert len(NamedRecordAtBoundaries().check(Path("api.py"), hidden)) == 1

    unannotated = _source(f"""
@router.get("/health", status_code=200{response_model})
async def health():
    return {{"status": "ok"}}
""")
    assert NamedRecordAtBoundaries().check(Path("api.py"), unannotated) == []
    diagnostics = _check(unannotated)
    assert any("fixed-shape dictionary" in diagnostic.message for diagnostic in diagnostics)


def test_unannotated_record_route_accepts_concrete_response_model():
    source = _source("""
@router.get("/health", status_code=200, response_model=HealthResponse)
async def health():
    return {"status": "ok"}
""")
    assert _check(source) == []


def test_unannotated_route_detects_statically_built_record() -> None:
    source = _source("""
@router.get("/health", status_code=200)
async def health():
    result = {}
    result["status"] = "ok"
    return result
""")

    assert any("fixed-shape dictionary" in diagnostic.message for diagnostic in _check(source))


def test_unannotated_route_abstains_for_mixed_opaque_return_path() -> None:
    source = _source("""
@router.get("/health", status_code=200)
async def health():
    if cached:
        return cache.load()
    return {"status": "ok"}
""")

    assert _check(source) == []


def test_concrete_response_model_overrides_erased_return_annotation():
    source = _source("""
@router.get("/health", status_code=200, response_model=HealthResponse)
async def health() -> dict[str, Any]:
    return {"status": "ok"}
""")
    assert _check(source) == []
    assert NamedRecordAtBoundaries().check(Path("api.py"), source) == []


def test_error_only_response_does_not_document_default_success_body():
    source = _source("""
@router.get("/health", responses={404: {"model": ErrorResponse}})
async def health():
    return {"status": "ok"}
""")
    diagnostics = _check(source)
    assert any("explicit status_code" in diagnostic.message for diagnostic in diagnostics)
    assert any("fixed-shape dictionary" in diagnostic.message for diagnostic in diagnostics)


def test_hidden_route_with_concrete_response_model_is_not_reopened_by_sarj008():
    source = _source("""
@router.get("/health", include_in_schema=False, response_model=HealthResponse)
async def health() -> dict[str, Any]:
    return {"status": "ok"}
""")
    assert _check(source) == []
    assert NamedRecordAtBoundaries().check(Path("api.py"), source) == []


def test_concretely_typed_mapping_preserves_schema_but_erased_members_do_not():
    typed_response = _source("""
@router.get("/items", status_code=200)
async def read_items() -> dict[str, str]:
    return {"status": "ok"}
""")
    assert _check(typed_response) == []

    typed_body = _source("""
@router.post("/items", status_code=201)
async def create_item(payload: Annotated[dict[str, str], Body()]) -> ItemResponse:
    return ItemResponse()
""")
    assert _check(typed_body) == []

    erased = _source("""
@router.get("/items", status_code=200)
async def read_items() -> dict[str, Any]:
    return {}
""")
    assert any("schema" in finding.message for finding in _check(erased))


@pytest.mark.parametrize(
    "response_class", ["HTMLResponse", "PlainTextResponse", "RedirectResponse", "StreamingResponse"]
)
def test_non_json_response_class_documents_its_wire_format(response_class: str):
    source = _source(f"""
@router.get("/items", status_code=200, response_class={response_class})
async def read_items() -> {response_class}:
    return {response_class}("ok")
""")
    assert _check(source) == []


def test_router_default_response_class_is_inherited():
    source = """
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(default_response_class=HTMLResponse)

@router.get("/", status_code=200)
async def home() -> HTMLResponse:
    return HTMLResponse("ok")
"""
    assert _check(source) == []


def test_router_level_responses_document_direct_exception():
    source = """
from fastapi import APIRouter, HTTPException

router = APIRouter(responses={404: {"description": "Missing"}})

@router.get("/items", status_code=200)
async def read_item() -> ItemResponse:
    raise HTTPException(status_code=404)
"""
    assert _check(source) == []


def test_route_responses_merge_with_router_level_responses():
    source = """
from fastapi import APIRouter, HTTPException

router = APIRouter(responses={404: {"description": "Missing"}})

@router.get("/items", status_code=200, responses={409: {"description": "Conflict"}})
async def read_item(conflict: bool) -> ItemResponse:
    if conflict:
        raise HTTPException(status_code=409)
    raise HTTPException(status_code=404)
"""
    findings = _check(source)
    assert [finding for finding in findings if "[responses]" in finding.message] == []


def test_unresolved_custom_response_class_is_treated_as_dynamic():
    source = """
from fastapi import APIRouter
from fastapi.responses import Response
from project.responses import CsvResponse

router = APIRouter()

@router.get("/export", status_code=200, response_class=CsvResponse)
async def export() -> Response:
    return CsvResponse("id,name")
"""
    assert _check(source) == []


def test_response_mapping_model_documents_direct_json_response():
    source = _source("""
@router.get(
    "/items",
    status_code=200,
    response_class=JSONResponse,
    responses={200: {"model": ItemResponse}},
)
async def read_item() -> JSONResponse:
    return JSONResponse({"id": "item-1"})
""")
    assert _check(source) == []


def test_caught_http_exception_does_not_escape_into_operation_contract():
    source = _source("""
@router.get("/items", status_code=200)
async def read_item() -> ItemResponse:
    try:
        raise HTTPException(status_code=404)
    except HTTPException:
        return ItemResponse()
""")
    assert _check(source) == []


def test_undocumented_status_is_an_error_alongside_metadata_warnings() -> None:
    findings = _check(
        _source("""
@router.get("/items/{item_id}")
async def read_item(item_id: str) -> ItemResponse:
    raise HTTPException(status_code=404)
""")
    )
    assert [(finding.message, finding.severity) for finding in findings] == [
        ("[metadata] operation requires explicit status_code.", Severity.WARNING),
        ("[responses] document directly raised status codes: 404.", Severity.ERROR),
        ("[parameter] `item_id` requires explicit Annotated metadata.", Severity.WARNING),
    ]


@pytest.mark.parametrize(
    ("route", "body", "invalid"),
    [
        ('@router.get("/items", status_code=99)', "return ItemResponse()", "99"),
        ('@router.get("/items", status_code=50, **route_options)', "return ItemResponse()", "50"),
        (
            '@router.get("/items", status_code=200)',
            'raise HTTPException(status_code=50, detail="model unavailable")',
            "50",
        ),
        (
            '@router.get("/items", status_code=200)',
            "return Response(status_code=700)",
            "700",
        ),
        ('@router.get("/items", status_code=200, responses={600: {}})', "return ItemResponse()", "600"),
    ],
    ids=("primary", "primary-with-unpack", "raised", "returned", "response-map"),
)
def test_rejects_status_codes_outside_http_range(route: str, body: str, invalid: str) -> None:
    source = _source(f"""
{route}
async def read_items() -> ItemResponse:
    {body}
""")

    findings = _check(source)

    assert any("[status]" in finding.message and invalid in finding.message for finding in findings)


def test_empty_accepted_response_needs_no_content_schema() -> None:
    source = _source("""
@router.post("/support", status_code=202, response_class=Response, responses={503: {"description": "Unavailable"}})
async def accept_support_event() -> Response:
    if unavailable():
        raise HTTPException(status_code=503)
    return Response(status_code=202)
""")

    assert _check(source) == []


@pytest.mark.parametrize(
    "body",
    [
        'return Response("accepted", status_code=202)',
        "return Response(status_code=202, **response_options)",
        'if has_content():\n        return Response("accepted", status_code=202)\n    return Response(status_code=202)',
        "if alternate_response():\n        raise HTTPException(status_code=202)\n    return Response(status_code=202)",
    ],
    ids=["content", "unpacked-options", "mixed-content", "same-status-exception"],
)
def test_accepted_response_with_possible_content_still_needs_a_schema(body: str) -> None:
    source = _source(f"""
@router.post("/support", status_code=202, response_class=Response)
async def accept_support_event() -> Response:
    {body}
""")

    assert any("responses content schema" in finding.message for finding in _check(source))


@pytest.mark.parametrize(
    ("prefix", "findings"),
    [
        ('"/calls/{call_id}"', 0),
        ('"/calls/{other_id}"', 1),
        ("configured_prefix", 0),
    ],
    ids=["matching-prefix", "different-prefix", "unknown-prefix"],
)
def test_path_marker_accounts_for_the_router_prefix(prefix: str, findings: int) -> None:
    source = _source(f"""
calls = APIRouter(prefix={prefix})

@calls.get("/flags", status_code=200)
def list_flags(call_id: Annotated[str, Path()]) -> list[str]:
    return [call_id]
""")

    diagnostics = _check(source)
    assert len(diagnostics) == findings
    assert all("is not present in route path" in finding.message for finding in diagnostics)
