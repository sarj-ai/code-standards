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
        "called-provider",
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


_SECURED_PROVIDERS = """\
from enum import Enum
from typing import Annotated
import fastapi as api
from fastapi import APIRouter, Security

class Scope: ...

class Access(Enum):
    READ = "read"
    WRITE = "write"

def allowed() -> Scope: ...

def allow(access: Access):
    def provider() -> Scope: ...
    return provider

router = APIRouter()
"""


@pytest.mark.parametrize(
    ("first", "third", "expected"),
    [
        ("Security(allowed)", "api.Security(allowed)", 2),
        ("Security(allow(Access.READ))", "Security(allow(Access.READ))", 2),
        ("Security(allow(Access.READ))", "Security(allow(Access.WRITE))", 0),
        ("Security(allowed)", "api.Depends(allowed)", 0),
        ("Security(allowed)", 'Security(allowed, scopes=["items"])', 0),
        ('Security(allowed, scopes=["items"])', 'Security(allowed, scopes=["items"])', 0),
    ],
    ids=["function", "factory", "other-permission", "depends", "other-scopes", "scopes"],
)
def test_compares_security_declarations(tmp_path: Path, first: str, third: str, expected: int) -> None:
    annotations = [f"Annotated[Scope, {marker}]" for marker in (first, first, third)]
    source = _handlers(_SECURED_PROVIDERS, *annotations)
    assert len(_findings(tmp_path, {"app/items.py": source})) == expected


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


_LOCAL_PROVIDERS = """\
from enum import Enum
from typing import Annotated
from fastapi import APIRouter, Depends, Query

class ItemKey: ...

class Access(Enum):
    READ = "read"
    WRITE = "write"

def item_key() -> ItemKey: ...

def key_for(access: Access, *, strict: bool = False):
    'Return a provider.'
    def provider(item: Annotated[str | None, Query()] = None) -> ItemKey: ...
    return provider

router = APIRouter()
"""
_IMPORTED_PROVIDERS = """\
from typing import Annotated
from fastapi import APIRouter, Depends
import app.local as local
from app.local import Access, ItemKey, item_key, key_for

router = APIRouter()
"""


def _handlers(header: str, *annotations: str) -> str:
    return header + "".join(
        f'\n@router.get("/{index}")\ndef route_{index}(key: {annotation}): ...\n'
        for index, annotation in enumerate(annotations)
    )


@pytest.mark.parametrize(
    ("local", "imported"),
    [
        (_INLINE, "Annotated[local.ItemKey, Depends(local.item_key)]"),
        (
            "Annotated[ItemKey, Depends(key_for(Access.READ))]",
            "Annotated[local.ItemKey, Depends(local.key_for(local.Access.READ))]",
        ),
        (
            "Annotated[ItemKey, Depends(key_for(Access.READ, strict=True))]",
            "Annotated[ItemKey, Depends(key_for(Access.READ, strict=True))]",
        ),
    ],
    ids=["function", "factory", "factory-keyword"],
)
def test_groups_the_defining_module_with_modules_that_import_from_it(tmp_path: Path, local: str, imported: str) -> None:
    files = {
        "app/local.py": _handlers(_LOCAL_PROVIDERS, local, local),
        "app/other.py": _handlers(_IMPORTED_PROVIDERS, imported),
    }
    warning = Severity.WARNING.value
    assert _findings(tmp_path, files) == [f"app/local.py:24:{warning}", f"app/other.py:9:{warning}"]


@pytest.mark.parametrize(
    "different", ["key_for(Access.WRITE)", "key_for(Access.READ, strict=True)", "key_for(access=Access.READ)"]
)
def test_factory_arguments_are_part_of_the_contract(tmp_path: Path, different: str) -> None:
    same = "Annotated[ItemKey, Depends(key_for(Access.READ))]"
    source = _handlers(_LOCAL_PROVIDERS, same, same, f"Annotated[ItemKey, Depends({different})]")
    assert _findings(tmp_path, {"app/local.py": source}) == []


def test_factory_keyword_is_part_of_the_contract(tmp_path: Path) -> None:
    same = "Annotated[ItemKey, Depends(key_for(access=Access.READ, strict=True))]"
    other = "Annotated[ItemKey, Depends(key_for(access=Access.READ, other=True))]"
    assert _findings(tmp_path, {"app/local.py": _handlers(_LOCAL_PROVIDERS, same, same, other)}) == []


def test_factory_argument_read_from_a_module_is_left_alone(tmp_path: Path) -> None:
    annotation = "Annotated[ItemKey, Depends(key_for(config.ACCESS))]"
    header = f"import app.config as config\n{_LOCAL_PROVIDERS}"
    files = {
        "app/config.py": "import os\n\nACCESS = os.environ.get('ACCESS')\n",
        "app/local.py": _handlers(header, annotation, annotation, annotation),
    }
    assert _findings(tmp_path, files) == []


@pytest.mark.parametrize(
    "call",
    [
        "key_for(Access('read'))",
        "key_for(*[Access.READ])",
        "key_for(Access.READ, **{})",
        "key_for(settings.access)",
    ],
    ids=["call", "starred", "double-starred", "instance-attribute"],
)
def test_factory_arguments_that_may_change_are_left_alone(tmp_path: Path, call: str) -> None:
    annotation = f"Annotated[ItemKey, Depends({call})]"
    header = _LOCAL_PROVIDERS + "\nsettings = load()\n"
    source = _handlers(header, annotation, annotation, annotation)
    assert _findings(tmp_path, {"app/local.py": source}) == []


@pytest.mark.parametrize(
    "factory",
    [
        "def limit(count):\n    seen = []\n    def provider() -> ItemKey: ...\n    return provider",
        "def limit(count):\n    def provider() -> ItemKey:\n        nonlocal count\n        count -= 1\n    return provider",
        "def limit(count):\n    def provider(seen=Depends(list)) -> ItemKey: ...\n    return provider",
        "def limit(count):\n    def provider(hits: Annotated[int, Depends(Window(count))]) -> ItemKey: ...\n    return provider",
        "def limit(count):\n    @cache\n    def provider() -> ItemKey: ...\n    return provider",
        "@register\ndef limit(count):\n    def provider() -> ItemKey: ...\n    return provider",
        "def limit(count):\n    def provider() -> ItemKey: ...\n    return count",
        "class limit:\n    def __init__(self, count): ...\n    def __call__(self) -> ItemKey: ...",
    ],
    ids=[
        "local-state",
        "nonlocal",
        "default-call",
        "annotation-call",
        "decorated-provider",
        "decorated-factory",
        "other-result",
        "class",
    ],
)
def test_factory_results_that_may_hold_state_stay_separate(tmp_path: Path, factory: str) -> None:
    annotation = "Annotated[ItemKey, Depends(limit(5))]"
    stateless = "def limit(count):\n    def provider() -> ItemKey: ...\n    return provider"
    files = {
        f"app/{name}.py": _handlers(f"{_LOCAL_PROVIDERS}\n{source}\n", annotation, annotation, annotation)
        for name, source in (("stateful", factory), ("stateless", stateless))
    }
    assert [finding.split(":")[0] for finding in _findings(tmp_path, files)] == ["app/stateless.py"] * 2


def test_provider_local_to_the_router_builder_is_excluded(tmp_path: Path) -> None:
    source = f"""{_LOCAL_PROVIDERS}
def build(store):
    def item_key() -> ItemKey: ...
    @router.get("/first")
    def first(key: {_INLINE}): ...
    @router.get("/second")
    def second(key: {_INLINE}): ...
    @router.get("/third")
    def third(key: {_INLINE}): ...
"""
    assert _findings(tmp_path, {"app/local.py": source}) == []


_DEP_ONLY_HEADER = """\
from enum import Enum
import fastapi as api
from fastapi import APIRouter, Depends, Security

class Access(Enum):
    READ = "read"
    WRITE = "write"

def allowed() -> None: ...

def allow(access: Access):
    def provider() -> None: ...
    return provider

router = APIRouter()
"""


def _dep_routes(header: str, *dependencies: str) -> str:
    return header + "".join(
        f'\n@router.get("/{index}", dependencies=[{dependency}])\ndef route_{index}(): ...\n'
        for index, dependency in enumerate(dependencies)
    )


@pytest.mark.parametrize(
    ("first", "third", "expected"),
    [
        ("Security(allowed)", "api.Security(allowed)", 2),
        ("Security(allow(Access.READ))", "Security(allow(Access.READ))", 2),
        ("Depends(allowed)", "api.Depends(allowed)", 2),
        ("Security(allow(Access.READ))", "Security(allow(Access.WRITE))", 0),
        ("Security(allowed)", "api.Depends(allowed)", 0),
        ("Security(allowed)", 'Security(allowed, scopes=["items"])', 0),
        ("Depends(allowed)", "Depends(allowed, use_cache=False)", 0),
    ],
    ids=["security-fn", "security-factory", "depends-fn", "other-permission", "depends-vs-security", "scopes", "cache"],
)
def test_compares_route_decorator_dependencies_without_annotated(
    tmp_path: Path, first: str, third: str, expected: int
) -> None:
    source = _dep_routes(_DEP_ONLY_HEADER, first, first, third)
    assert len(_findings(tmp_path, {"app/items.py": source})) == expected


def test_groups_route_decorator_dependencies_across_modules_and_explicit_registrations(tmp_path: Path) -> None:
    routes_a = """\
from fastapi import APIRouter, Security
from app.params import item_key

router = APIRouter()

@router.get("/a", dependencies=[Security(item_key)])
def route_a(): ...
"""
    routes_b = """\
from fastapi import APIRouter, Security
from app.params import item_key

class ItemRouter:
    def build(self):
        router = APIRouter()
        router.add_api_route("/b", self.route_b, dependencies=[Security(item_key)])
        return router

    def route_b(self): ...
"""
    routes_c = """\
from fastapi import APIRouter, Security
from app.params import item_key

router = APIRouter()

@router.post("/c", dependencies=(Security(item_key),))
def route_c(item_key: str = "shadow-param-in-body-only"): ...
"""
    warning = Severity.WARNING.value
    assert _findings(tmp_path, {"app/a.py": routes_a, "app/b.py": routes_b, "app/c.py": routes_c}) == [
        f"app/b.py:7:{warning}",
        f"app/c.py:6:{warning}",
    ]


@pytest.mark.parametrize(
    "snippet",
    [
        (
            'SHARED = Security(allowed)\n@router.get("/a", dependencies=[SHARED])\ndef a(): ...\n'
            '@router.get("/b", dependencies=[SHARED])\ndef b(): ...\n'
            '@router.get("/c", dependencies=[SHARED])\ndef c(): ...\n'
        ),
        (
            'SHARED = (Security(allowed),)\n@router.get("/a", dependencies=[*SHARED])\ndef a(): ...\n'
            '@router.get("/b", dependencies=[*SHARED])\ndef b(): ...\n'
            '@router.get("/c", dependencies=[*SHARED])\ndef c(): ...\n'
        ),
        (
            'sub = APIRouter(dependencies=[Security(allowed)])\n@sub.get("/a")\ndef a(): ...\n'
            'sub2 = APIRouter(dependencies=[Security(allowed)])\n@sub2.get("/b")\ndef b(): ...\n'
            'sub3 = APIRouter(dependencies=[Security(allowed)])\n@sub3.get("/c")\ndef c(): ...\n'
        ),
        (
            "def build(allowed):\n    r = APIRouter()\n"
            '    @r.get("/a", dependencies=[Security(allowed)])\n    def a(): ...\n'
            '    @r.get("/b", dependencies=[Security(allowed)])\n    def b(): ...\n'
            '    @r.get("/c", dependencies=[Security(allowed)])\n    def c(): ...\n'
        ),
        (
            "class Fake:\n    def build(self, rec):\n"
            '        rec.add_api_route("/a", self.a, dependencies=[Security(allowed)])\n'
            '        rec.add_api_route("/b", self.b, dependencies=[Security(allowed)])\n'
            '        rec.add_api_route("/c", self.c, dependencies=[Security(allowed)])\n'
            "    def a(self): ...\n    def b(self): ...\n    def c(self): ...\n"
        ),
        (
            "rec = build_recorder()\nclass FauxRouter:\n    rec = APIRouter()\n    def build(self):\n"
            '        rec.add_api_route("/a", self.a, dependencies=[Security(allowed)])\n'
            '        rec.add_api_route("/b", self.b, dependencies=[Security(allowed)])\n'
            '        rec.add_api_route("/c", self.c, dependencies=[Security(allowed)])\n'
            "    def a(self): ...\n    def b(self): ...\n    def c(self): ...\n"
        ),
        (
            "class Late:\n    def build(self, rec):\n"
            '        rec.add_api_route("/a", self.a, dependencies=[Security(allowed)])\n'
            '        rec.add_api_route("/b", self.b, dependencies=[Security(allowed)])\n'
            '        rec.add_api_route("/c", self.c, dependencies=[Security(allowed)])\n'
            "        rec = APIRouter()\n        return rec\n"
            "    def a(self): ...\n    def b(self): ...\n    def c(self): ...\n"
        ),
        (
            "mut = APIRouter()\nmut.get = build_recorder()\n"
            '@mut.get("/a", dependencies=[Security(allowed)])\ndef a(): ...\n'
            '@mut.get("/b", dependencies=[Security(allowed)])\ndef b(): ...\n'
            '@mut.get("/c", dependencies=[Security(allowed)])\ndef c(): ...\n'
        ),
    ],
    ids=[
        "named-shared",
        "starred-shared",
        "router-level",
        "outer-shadow",
        "non-fastapi-add-api-route",
        "class-body-router-leak",
        "late-assigned-router",
        "mutated-router",
    ],
)
def test_skips_shared_router_level_or_unresolved_route_dependencies(tmp_path: Path, snippet: str) -> None:
    assert _findings(tmp_path, {"app/items.py": _DEP_ONLY_HEADER + "\n" + snippet}) == []


def test_decorator_dependency_and_parameter_annotation_stay_separate_groups(tmp_path: Path) -> None:
    source = """\
from typing import Annotated
from fastapi import APIRouter, Security
from app.params import ItemKey, item_key

router = APIRouter()

@router.get("/a", dependencies=[Security(item_key)])
def a(): ...

@router.get("/b", dependencies=[Security(item_key)])
def b(): ...

@router.get("/c")
def c(key: Annotated[ItemKey, Security(item_key)]): ...

@router.get("/d")
def d(key: Annotated[ItemKey, Security(item_key)]): ...
"""
    assert _findings(tmp_path, {"app/items.py": source}) == []
