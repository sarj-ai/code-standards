from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_fastapi_default_parameter_marker import NoFastapiDefaultParameterMarker


if TYPE_CHECKING:
    from pathlib import Path


_FASTAPI_095 = '[project]\nname = "example"\nversion = "0.1"\ndependencies = ["fastapi>=0.95"]\n'
_FASTAPI_094 = '[project]\nname = "example"\nversion = "0.1"\ndependencies = ["fastapi>=0.90,<0.95"]\n'


def _diagnose(
    tmp_path: Path, source: str, *, rel: str = "app/deps.py", pyproject: str | None = _FASTAPI_095
) -> list[Diagnostic]:
    if pyproject is not None:
        (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return analyze([NoFastapiDefaultParameterMarker.id], [target])


def _run(tmp_path: Path, source: str, *, rel: str = "app/deps.py", pyproject: str | None = _FASTAPI_095) -> list[str]:
    return [
        f"{diag.line}:{diag.col}:{diag.message}" for diag in _diagnose(tmp_path, source, rel=rel, pyproject=pyproject)
    ]


def test_documented_examples() -> None:
    verify_native_rule(NoFastapiDefaultParameterMarker, analyze)


@pytest.mark.parametrize(
    ("marker", "call"),
    [
        ("Depends", "Depends(get_dep)"),
        ("Security", "Security(get_dep)"),
        ("Query", "Query(default=None)"),
        ("Path", "Path(...)"),
        ("Header", "Header(default=None)"),
        ("Cookie", "Cookie(default=None)"),
        ("Body", "Body(...)"),
        ("Form", "Form(default='wav')"),
        ("File", "File(...)"),
    ],
)
def test_flags_all_nine_fastapi_markers_as_warnings_in_non_route_functions(
    tmp_path: Path, marker: str, call: str
) -> None:
    source = (
        f"from fastapi import {marker}\n\n"
        "def get_dep() -> str:\n"
        '    return "ok"\n\n'
        f"async def helper(value: str | None = {call}) -> str | None:\n"
        "    return value\n"
    )
    (diag,) = _diagnose(tmp_path, source)
    assert diag.severity is Severity.WARNING
    assert f"`{marker}(...)`" in diag.message
    assert "`value`" in diag.message


def test_flags_add_api_route_handlers_including_aliased_path_and_form(tmp_path: Path) -> None:
    source = (
        "from fastapi import APIRouter, Depends, File, Form, Path as PathParam, UploadFile\n\n"
        "router = APIRouter()\n\n"
        "def _get_service() -> object:\n"
        "    return object()\n\n"
        "async def update_profile(\n"
        "    profile_id: str = PathParam(...),\n"
        "    audio: UploadFile | None = File(default=None),\n"
        "    enhance: bool = Form(default=False),\n"
        "    svc: object = Depends(_get_service),\n"
        ") -> None:\n"
        "    _ = (profile_id, audio, enhance, svc)\n\n"
        'router.add_api_route("/profiles/{profile_id}", update_profile, methods=["PATCH"])\n'
    )
    findings = _run(tmp_path, source, rel="app/routers/profiles.py")
    assert len(findings) == 4
    assert "`Path(...)`" in findings[0]
    assert "`File(...)`" in findings[1]
    assert "`Form(...)`" in findings[2]
    assert "`Depends(...)`" in findings[3]


def test_flags_websocket_hidden_route_class_dependency_and_kwonly_defaults(tmp_path: Path) -> None:
    source = (
        "from fastapi import APIRouter, Depends, Header, Query, WebSocket\n\n"
        "router = APIRouter()\n\n"
        "def get_user() -> str:\n"
        '    return "u"\n\n'
        '@router.websocket("/ws")\n'
        "async def ws_endpoint(ws: WebSocket, user: str = Depends(get_user)) -> None:\n"
        "    await ws.accept()\n\n"
        '@router.get("/internal", include_in_schema=False)\n'
        "async def hidden_endpoint(*, token: str | None = Header(default=None)) -> str | None:\n"
        "    return token\n\n"
        "class CommonQuery:\n"
        "    def __init__(self, q: str | None = Query(default=None)) -> None:\n"
        "        self.q = q\n"
    )
    findings = _run(tmp_path, source, rel="app/routers/ws.py")
    assert len(findings) == 3
    assert "`user`" in findings[0]
    assert "`token`" in findings[1]
    assert "`q`" in findings[2]


def test_flags_module_qualified_and_submodule_imports(tmp_path: Path) -> None:
    source = (
        "import fastapi\n"
        "from fastapi import params\n"
        "import fastapi.param_functions as pf\n\n"
        "def get_dep() -> str:\n"
        '    return "x"\n\n'
        "def dep(\n"
        "    a: str = fastapi.Depends(get_dep),\n"
        "    b: str | None = params.Query(default=None),\n"
        "    c: str | None = pf.Form(default=None),\n"
        ") -> tuple[str, str | None, str | None]:\n"
        "    return a, b, c\n"
    )
    findings = _run(tmp_path, source)
    assert len(findings) == 3
    assert "`Depends(...)`" in findings[0]
    assert "`Query(...)`" in findings[1]
    assert "`Form(...)`" in findings[2]


def test_flags_duplicate_marker_in_default_even_when_annotated(tmp_path: Path) -> None:
    source = (
        "from typing import Annotated\n"
        "from fastapi import Query\n\n"
        "def helper(q: Annotated[str | None, Query()] = Query(default=None)) -> str | None:\n"
        "    return q\n"
    )
    findings = _run(tmp_path, source)
    assert len(findings) == 1


def test_skips_visible_decorated_http_routes_owned_by_sarj094(tmp_path: Path) -> None:
    source = (
        "from fastapi import APIRouter, Depends, Form\n\n"
        "router = APIRouter()\n\n"
        "def get_user() -> str:\n"
        '    return "u"\n\n'
        '@router.get("/items")\n'
        "async def list_items(user: str = Depends(get_user)) -> str:\n"
        "    return user\n\n"
        "class ServiceRouter:\n"
        "    def __init__(self) -> None:\n"
        "        self.router = APIRouter()\n\n"
        "    def build(self) -> APIRouter:\n"
        '        @self.router.post("/items")\n'
        "        async def create_item(name: str = Form(default='a')) -> str:\n"
        "            return name\n"
        "        return self.router\n"
    )
    assert _run(tmp_path, source, rel="app/routes.py") == []


def test_accepts_annotated_markers_and_router_dependencies(tmp_path: Path) -> None:
    source = (
        "from typing import Annotated\n"
        "from fastapi import APIRouter, Depends, File, Form, Path, UploadFile\n\n"
        "def get_user() -> str:\n"
        '    return "u"\n\n'
        "router = APIRouter(dependencies=[Depends(get_user)])\n\n"
        "async def require_admin(user: Annotated[str, Depends(get_user)]) -> str:\n"
        "    return user\n\n"
        "async def upload(\n"
        "    item_id: Annotated[str, Path()],\n"
        "    audio: Annotated[UploadFile, File()],\n"
        "    enhance: Annotated[bool, Form()] = False,\n"
        ") -> tuple[str, UploadFile, bool]:\n"
        "    return item_id, audio, enhance\n"
    )
    assert _run(tmp_path, source) == []


def test_ignores_non_fastapi_lookalikes_and_shadowed_imports(tmp_path: Path) -> None:
    lookalike = (
        "from pathlib import Path\n"
        "from fastapi import APIRouter\n\n"
        "def Query(default: str | None = None) -> str | None:\n"
        "    return default\n\n"
        "def helper(out: Path = Path('dist'), q: str | None = Query(default=None)) -> tuple[Path, str | None]:\n"
        "    return out, q\n"
    )
    assert _run(tmp_path, lookalike) == []

    inner_import_shadow = (
        "from fastapi import Path\n\n"
        "def outer() -> object:\n"
        "    from pathlib import Path\n"
        "    def inner(out: Path = Path('dist')) -> Path:\n"
        "        return out\n"
        "    return inner\n"
    )
    assert _run(tmp_path, inner_import_shadow, rel="app/shadow_inner.py") == []

    conditional_shadow = (
        "from fastapi import Path\n\n"
        "if True:\n"
        "    from pathlib import Path\n\n"
        "def helper(out: Path = Path('dist')) -> Path:\n"
        "    return out\n"
    )
    assert _run(tmp_path, conditional_shadow, rel="app/shadow_cond.py") == []

    class_shadow = (
        "from fastapi import Depends\n\n"
        "class Box:\n"
        "    from pathlib import Path as Depends\n"
        "    def method(self, out: object = Depends('dist')) -> object:\n"
        "        return out\n"
    )
    assert _run(tmp_path, class_shadow, rel="app/shadow_class.py") == []

    wildcard_shadow = (
        "from fastapi import Path\n"
        "from pathlib import *\n\n"
        "def helper(out: object = Path('dist')) -> object:\n"
        "    return out\n"
    )
    assert _run(tmp_path, wildcard_shadow, rel="app/shadow_star.py") == []


def test_respects_fastapi_version_floor_tests_docs_generated_and_suppressions(tmp_path: Path) -> None:
    source = (
        "from fastapi import Depends\n\n"
        "def get_user() -> str:\n"
        '    return "u"\n\n'
        "async def require_admin(user: str = Depends(get_user)) -> str:\n"
        "    return user\n"
    )
    assert _run(tmp_path, source, pyproject=_FASTAPI_094) == []
    assert _run(tmp_path, source, pyproject=None) == []
    assert _run(tmp_path, source, rel="tests/test_deps.py") == []
    assert _run(tmp_path, source, rel="tests/conftest.py") == []
    assert _run(tmp_path, source, rel="docs_src/deps.py") == []
    assert _run(tmp_path, "# @generated\n" + source) == []
    assert (
        NoFastapiDefaultParameterMarker().check(
            tmp_path / "app/syntax_error.py",
            "from fastapi import Depends\ndef broken(:\n",
        )
        == []
    )

    suppressed = (
        "from fastapi import Depends\n\n"
        "def get_user() -> str:\n"
        '    return "u"\n\n'
        "async def require_admin(\n"
        "    user: str = Depends(get_user),  # sarj-noqa: SARJ885\n"
        ") -> str:\n"
        "    return user\n"
    )
    assert _run(tmp_path, suppressed) == []

    multiline_suppressed = (
        "from fastapi import Form\n\n"
        "async def handler(\n"
        "    item_id: str = Form(\n"
        "        ...,\n"
        '        description="id",\n'
        "    ),  # sarj-noqa: SARJ885\n"
        ") -> str:\n"
        "    return item_id\n"
    )
    assert _run(tmp_path, multiline_suppressed) == []
