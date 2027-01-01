from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_repeated_route_dependency_annotation import NoRepeatedRouteDependencyAnnotation


_PROJECT = '[project]\nname = "example"\n'
_PARAMS = """\
class ItemKey: ...

def item_key(item_id: str) -> ItemKey: ...
def alternate_key() -> ItemKey: ...
"""
_IMPORTS = """\
from typing import Annotated
from fastapi import APIRouter, Depends, Security
from app.params import ItemKey, alternate_key, item_key
"""
_INLINE = "Annotated[ItemKey, Depends(item_key)]"


def _routes(*annotations: str) -> str:
    return (
        _IMPORTS
        + "\nrouter = APIRouter()\n"
        + "".join(
            f'\n@router.get("/{index}")\ndef route_{index}(key: {annotation}): ...\n'
            for index, annotation in enumerate(annotations)
        )
    )


def _findings(root: Path, files: dict[str, str]) -> list[str]:
    (root / ".git").mkdir()
    all_files = {"pyproject.toml": _PROJECT, "app/params.py": _PARAMS, **files}
    paths: list[Path] = []
    for name, content in all_files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        if path.suffix == ".py":
            paths.append(path)
    return sorted(
        f"{finding.path.relative_to(root).as_posix()}:{finding.line}:{finding.severity.value}"
        for finding in analyze([NoRepeatedRouteDependencyAnnotation.id], paths)
    )


@pytest.mark.parametrize(
    ("alias_path", "expected"),
    [
        ("/alias", [f"app/b.py:12:{Severity.WARNING.value}", f"app/b.py:16:{Severity.WARNING.value}"]),
        ("/alias/{item_id}", []),
    ],
    ids=["distinct-handlers", "one-registration-hides-path"],
)
def test_groups_decorated_nested_and_explicit_handlers(tmp_path: Path, alias_path: str, expected: list[str]) -> None:
    explicit = """\
import fastapi as api
from typing_extensions import Annotated as WithMetadata
import app.params as params

class ItemRouter:
    def build(self):
        router = api.APIRouter()
        router.add_api_route("/first", self.first)
        router.add_api_route("/alias", endpoint=self.first)

        @router.get("/second")
        async def second(key: WithMetadata[params.ItemKey, api.Depends(params.item_key)]): ...

        return router

    def first(self, key: WithMetadata[params.ItemKey, api.Depends(params.item_key)]): ...
"""
    explicit = explicit.replace("/alias", alias_path)
    assert _findings(tmp_path, {"app/a.py": _routes(_INLINE), "app/b.py": explicit}) == expected


@pytest.mark.parametrize(
    ("annotation", "extra"),
    [
        ("Annotated[ItemKey, Depends(alternate_key)]", ""),
        ("Annotated[ItemKey, Depends(item_key, use_cache=False)]", ""),
        ('Annotated[ItemKey, Depends(item_key, scope="function")]', ""),
        ('Annotated[ItemKey, Depends(item_key), "description"]', ""),
        ("Annotated[ItemKey, Security(item_key)]", ""),
        ("Annotated[ItemKey, Depends(item_key())]", ""),
        (f"{_INLINE} = None", ""),
        ("KeyParam", f"KeyParam = {_INLINE}"),
        (_INLINE, "item_key = alternate_key"),
        ("Annotated[ItemKey, Depends(local_key)]", "def local_key(): ..."),
        ("Annotated[ItemKey, Depends(unknown)]", "from app.params import unknown"),
    ],
    ids=[
        "different-provider",
        "cache",
        "scope",
        "metadata",
        "security",
        "factory",
        "default",
        "alias",
        "rebound",
        "local",
        "unresolved",
    ],
)
def test_skips_different_or_unresolved_contracts(tmp_path: Path, annotation: str, extra: str) -> None:
    assert (
        _findings(
            tmp_path,
            {"app/a.py": _routes(_INLINE, _INLINE), "app/b.py": _routes(annotation) + extra + "\n"},
        )
        == []
    )


def test_one_handler_counts_once_and_the_router_must_be_resolved(tmp_path: Path) -> None:
    source = (
        _IMPORTS
        + f"""
router = APIRouter()

@router.get("/first")
@router.get("/alias")
def first(key: {_INLINE}, second_key: {_INLINE}): ...

def helper(key: {_INLINE}): ...

class Fake:
    def build(self, router):
        router.add_api_route("/first", self.endpoint)
        router = APIRouter()
        return router

    def endpoint(self, key: {_INLINE}): ...
"""
    )
    assert _findings(tmp_path, {"app/a.py": _routes(_INLINE), "app/b.py": source}) == []


def test_nested_import_shadow_is_excluded(tmp_path: Path) -> None:
    source = (
        _IMPORTS
        + f"""
def build_router(item_key):
    router = APIRouter()

    @router.get("/first")
    def first(key: {_INLINE}): ...

    return router
"""
    )
    assert _findings(tmp_path, {"app/a.py": _routes(_INLINE, _INLINE), "app/b.py": source}) == []


@pytest.mark.parametrize(
    "routes",
    [
        f"""
router = APIRouter()

@router.get("/first")
def first[ItemKey](key: {_INLINE}): ...
""",
        f"""
class Routes[ItemKey]:
    router = APIRouter()

    @router.get("/first")
    def first(key: {_INLINE}): ...
""",
    ],
    ids=["handler", "enclosing-class"],
)
def test_type_parameter_shadows_the_import(tmp_path: Path, routes: str) -> None:
    assert _findings(tmp_path, {"app/a.py": _routes(_INLINE, _INLINE), "app/b.py": _IMPORTS + routes}) == []


def test_stub_beside_its_module_is_not_another_handler(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    files = {
        "pyproject.toml": _PROJECT,
        "app/params.py": _PARAMS,
        "app/a.py": _routes(_INLINE, _INLINE),
        "app/a.pyi": _routes(_INLINE),
    }
    for name, content in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(content, encoding="utf-8")
    sources = [tmp_path / name for name in files if name != "pyproject.toml"]
    assert analyze([NoRepeatedRouteDependencyAnnotation.id], sources) == []


def test_groups_by_distribution(tmp_path: Path) -> None:
    assert (
        _findings(
            tmp_path,
            {
                "app/a.py": _routes(_INLINE, _INLINE),
                "service/pyproject.toml": '[project]\nname = "service"\n',
                "service/service/router.py": _routes(_INLINE),
                "tests/test_router.py": _routes(_INLINE),
            },
        )
        == []
    )


def test_ignores_class_router_outside_its_lexical_scope(tmp_path: Path) -> None:
    source = (
        _IMPORTS
        + f"""
router = build_recorder()

class FauxRouter:
    router = APIRouter()

    def build(self):
        router.add_api_route("/first", self.endpoint)

    def endpoint(self, key: {_INLINE}): ...
"""
    )
    assert _findings(tmp_path, {"app/a.py": _routes(_INLINE, _INLINE), "app/b.py": source}) == []


@pytest.mark.parametrize(
    ("router", "path", "expected"),
    [
        ("APIRouter()", '"/items/{item_id}"', []),
        ('APIRouter(prefix="/{item_id}")', '"/items"', []),
        ("APIRouter()", "ITEM_PATH", []),
        (
            "APIRouter()",
            '"/items/{key}"',
            [f"app/a.py:11:{Severity.WARNING.value}", f"app/a.py:14:{Severity.WARNING.value}"],
        ),
    ],
    ids=["dependency-path", "prefix-path", "dynamic-path", "declared-path-parameter"],
)
def test_requires_path_parameters_to_be_declared_on_the_handler(
    tmp_path: Path, router: str, path: str, expected: list[str]
) -> None:
    routes = _routes(_INLINE, _INLINE, _INLINE)
    routes = routes.replace("APIRouter()", router).replace('"/2"', path)
    assert _findings(tmp_path, {"app/a.py": routes}) == expected
