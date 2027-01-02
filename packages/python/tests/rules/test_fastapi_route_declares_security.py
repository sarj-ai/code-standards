from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._fastapi import FastapiIndex
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit
from sarj_python_lint.rules.fastapi_route_declares_security import FastapiRouteDeclaresSecurity


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


_ROUTER = "from fastapi import APIRouter, Depends, Security\nrouter = APIRouter()\n"
_ANNOTATED = "from typing import Annotated\n" + _ROUTER
_CLASS_ROUTER = (
    "from fastapi import APIRouter, Depends, Security\n"
    "class ItemRouter:\n"
    "    def build(self) -> APIRouter:\n"
    "        router = APIRouter()\n"
)

_CASES = (
    EvaluationCase(
        "decorator-depends-only",
        Language.PYTHON,
        _ROUTER + "@router.post('/items', dependencies=[Depends(require_user)])\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "no-dependencies",
        Language.PYTHON,
        _ROUTER + "@router.post('/items')\ndef create(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "parameter-depends-only",
        Language.PYTHON,
        _ANNOTATED + "@router.post('/items')\ndef items(user: Annotated[User, Depends(require_user)]): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "router-depends-only",
        Language.PYTHON,
        "from fastapi import APIRouter, Depends\nrouter = APIRouter(dependencies=[Depends(require_user)])\n"
        "@router.post('/items')\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "hidden-route-still-serves",
        Language.PYTHON,
        _ROUTER + "@router.patch('/marker', include_in_schema=False)\ndef marker(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "application-route",
        Language.PYTHON,
        "from fastapi import FastAPI\napp = FastAPI()\n@app.post('/')\ndef welcome(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "class-router-without-security",
        Language.PYTHON,
        _CLASS_ROUTER + "        @router.post('/items')\n        def items(): ...\n        return router\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "alias-of-depends-list",
        Language.PYTHON,
        _ROUTER
        + "can_read = [Depends(require_user)]\n@router.post('/items', dependencies=can_read)\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "alias-rebound-without-security",
        Language.PYTHON,
        _ROUTER
        + "guards = [Security(require_admin)]\nif relaxed:\n    guards = []\n"
        + "@router.post('/items', dependencies=guards)\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "alias-shadowed-by-parameter",
        Language.PYTHON,
        "from fastapi import APIRouter, Security\nguards = [Security(require_admin)]\n"
        "def build(guards):\n    router = APIRouter()\n"
        "    @router.post('/items', dependencies=guards)\n    def items(): ...\n    return router\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "outer-class-attribute-is-not-in-scope",
        Language.PYTHON,
        "from fastapi import APIRouter, Security\n"
        "class ItemRouter:\n    guards = [Security(require_admin)]\n"
        "    def build(self) -> APIRouter:\n        router = APIRouter()\n"
        "        @router.post('/items', dependencies=guards)\n        def items(): ...\n        return router\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "security-from-another-library",
        Language.PYTHON,
        "from fastapi import APIRouter\nfrom auth import Security\nrouter = APIRouter()\n"
        "@router.post('/items', dependencies=[Security(require_admin)])\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "depends-beyond-two-functions",
        Language.PYTHON,
        _ROUTER
        + "def require_user(scope: Scope = Security(read_scope)) -> User: ...\n"
        + "def require_member(user: User = Depends(require_user)) -> User: ...\n"
        + "def require_admin(user: User = Depends(require_member)) -> User: ...\n"
        + "@router.post('/items', dependencies=[Depends(require_admin)])\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "depends-on-function-without-security",
        Language.PYTHON,
        _ROUTER
        + "def require_key(key: str = Header()) -> None: ...\n"
        + "@router.post('/items', dependencies=[Depends(require_key)])\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "depends-on-non-scheme-security-class",
        Language.PYTHON,
        "from fastapi.security import OAuth2PasswordRequestForm\n"
        + _ROUTER
        + "@router.post('/token')\ndef token(form: OAuth2PasswordRequestForm = Depends(OAuth2PasswordRequestForm)): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "depends-on-rebound-security-function",
        Language.PYTHON,
        _ROUTER
        + "def require_user(scope: Scope = Security(read_scope)) -> User: ...\n"
        + "if relaxed:\n    require_user = allow_all\n"
        + "@router.post('/items', dependencies=[Depends(require_user)])\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "depends-on-security-factory-call",
        Language.PYTHON,
        _ROUTER
        + "def require_permission(permission: Permission) -> Guard: ...\n"
        + "@router.post('/items', dependencies=[Depends(require_permission(Permission.READ))])\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "handler-raises-not-found-only",
        Language.PYTHON,
        _ROUTER
        + "from fastapi import HTTPException\n"
        + "@router.post('/items')\ndef create(item: Item):\n    if item is None:\n        raise HTTPException(404)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "inline-check-beyond-two-functions",
        Language.PYTHON,
        _ROUTER
        + "from fastapi import HTTPException\n"
        + "def deny(key):\n    raise HTTPException(401)\n"
        + "def check(key):\n    deny(key)\n"
        + "def guard(key):\n    check(key)\n"
        + "@router.post('/items')\ndef create(key: str = Header()):\n    guard(key)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "path-prefixed-by-router",
        Language.PYTHON,
        "from fastapi import APIRouter\nrouter = APIRouter(prefix='/hooks')\n@router.post('called')\ndef called(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "read-only-route",
        Language.PYTHON,
        _ROUTER + "@router.get('/items')\ndef items(): ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "metadata-only-route",
        Language.PYTHON,
        _ROUTER + "@router.head('/items')\n@router.options('/items')\ndef items(): ...\n",
    ),
    EvaluationCase(
        "handler-rejects-unauthorized",
        Language.PYTHON,
        _ROUTER
        + "from fastapi import HTTPException, status\n"
        + "@router.post('/items')\ndef create(key: str = Header()):\n"
        + "    if key != SECRET:\n        raise HTTPException(status.HTTP_401_UNAUTHORIZED)\n",
    ),
    EvaluationCase(
        "handler-calls-rejecting-helper",
        Language.PYTHON,
        _ROUTER
        + "from http import HTTPStatus\nfrom fastapi import HTTPException\n"
        + "def require_secret(key):\n    if key != SECRET:\n        raise HTTPException(HTTPStatus.FORBIDDEN)\n"
        + "def check(key):\n    require_secret(key)\n"
        + "@router.post('/items')\ndef create(key: str = Header()):\n    check(key)\n",
    ),
    EvaluationCase(
        "depends-on-rejecting-function",
        Language.PYTHON,
        _ROUTER
        + "from fastapi import HTTPException\n"
        + "def require_key(key: str = Header()) -> None:\n    if key != SECRET:\n        raise HTTPException(403)\n"
        + "@router.post('/items', dependencies=[Depends(require_key)])\ndef create(): ...\n",
    ),
    EvaluationCase(
        "unserved-webhook-description",
        Language.PYTHON,
        _ROUTER + "@router.post('callEnded')\ndef called(): ...\n",
    ),
    EvaluationCase(
        "decorator-security",
        Language.PYTHON,
        _ROUTER + "@router.post('/items', dependencies=[Security(require_user)])\ndef items(): ...\n",
    ),
    EvaluationCase(
        "fastapi-module-attribute",
        Language.PYTHON,
        "import fastapi\nrouter = fastapi.APIRouter()\n"
        "@router.post('/items', dependencies=[fastapi.Security(require_user)])\ndef items(): ...\n",
    ),
    EvaluationCase(
        "renamed-security-import",
        Language.PYTHON,
        "from fastapi import APIRouter, Security as Guard\nrouter = APIRouter()\n"
        "@router.post('/items', dependencies=[Guard(require_user)])\ndef items(): ...\n",
    ),
    EvaluationCase(
        "parameter-security",
        Language.PYTHON,
        _ANNOTATED + "@router.post('/items')\ndef items(scope: Annotated[Scope, Security(require_user)]): ...\n",
    ),
    EvaluationCase(
        "parameter-default-security",
        Language.PYTHON,
        _ROUTER + "@router.post('/items')\ndef items(scope: Scope = Security(require_user)): ...\n",
    ),
    EvaluationCase(
        "local-annotated-alias",
        Language.PYTHON,
        _ANNOTATED
        + "CurrentScope = Annotated[Scope, Security(require_user)]\n"
        + "@router.post('/items')\ndef items(scope: CurrentScope): ...\n",
    ),
    EvaluationCase(
        "postponed-annotations",
        Language.PYTHON,
        "from __future__ import annotations\n"
        + _ANNOTATED
        + "@router.post('/items')\ndef items(scope: Annotated[Scope, Security(require_user)]): ...\n",
    ),
    EvaluationCase(
        "alias-of-security-list-in-build",
        Language.PYTHON,
        _CLASS_ROUTER
        + "        can_write = [Security(require_writer)]\n"
        + "        @router.post('/items', dependencies=can_write)\n        def create(): ...\n        return router\n",
    ),
    EvaluationCase(
        "starred-alias",
        Language.PYTHON,
        _ROUTER
        + "guards = [Security(require_admin)]\n"
        + "@router.post('/items', dependencies=[*guards, Depends(load_item)])\ndef items(): ...\n",
    ),
    EvaluationCase(
        "concatenated-alias",
        Language.PYTHON,
        _ROUTER
        + "guards = [Security(require_admin)]\n"
        + "@router.post('/items', dependencies=[Depends(load_item)] + guards)\ndef items(): ...\n",
    ),
    EvaluationCase(
        "router-security",
        Language.PYTHON,
        "from fastapi import APIRouter, Security\nrouter = APIRouter(dependencies=[Security(require_admin)])\n"
        "@router.delete('/items/{item_id}')\ndef delete(item_id: str): ...\n",
    ),
    EvaluationCase(
        "class-router-level-security",
        Language.PYTHON,
        "from fastapi import APIRouter, Security\n"
        "class TaskRouter:\n    def build(self) -> APIRouter:\n"
        "        router = APIRouter(prefix='/tasks', dependencies=[Security(self._guard)])\n"
        "        @router.post('/run')\n        def run(): ...\n        return router\n",
    ),
    EvaluationCase(
        "explicit-public-marker",
        Language.PYTHON,
        _ROUTER + "@router.post('/health', dependencies=[Security(public_route)])\ndef health(): ...\n",
    ),
    EvaluationCase(
        "depends-on-security-function",
        Language.PYTHON,
        _ANNOTATED
        + "def require_user(scope: Annotated[Scope, Security(read_scope)]) -> User: ...\n"
        + "@router.post('/items', dependencies=[Depends(require_user)])\ndef items(): ...\n",
    ),
    EvaluationCase(
        "depends-on-scheme-parameter",
        Language.PYTHON,
        "from fastapi.security import HTTPBearer\n"
        + _ROUTER
        + "bearer = HTTPBearer()\ndef require_user(credentials: Credentials = Depends(bearer)) -> User: ...\n"
        + "@router.post('/items')\ndef items(user: User = Depends(require_user)): ...\n",
    ),
    EvaluationCase(
        "depends-through-one-more-dependency",
        Language.PYTHON,
        _ANNOTATED
        + "def require_user(scope: Scope = Security(read_scope)) -> User: ...\n"
        + "def require_admin(user: User = Depends(require_user)) -> User: ...\n"
        + "CurrentAdmin = Annotated[User, Depends(require_admin)]\n"
        + "@router.post('/items')\ndef items(admin: CurrentAdmin): ...\n",
    ),
    EvaluationCase(
        "router-depends-on-security-function",
        Language.PYTHON,
        "from fastapi import APIRouter, Depends, Security\n"
        "def require_user(scope: Scope = Security(read_scope)) -> User: ...\n"
        "router = APIRouter(dependencies=[Depends(require_user)])\n@router.post('/items')\ndef items(): ...\n",
    ),
    EvaluationCase("plain-function", Language.PYTHON, "def items(): ...\n"),
    EvaluationCase(
        "non-fastapi-decorator",
        Language.PYTHON,
        "from flask import Flask\napp = Flask(__name__)\n@app.post('/items')\ndef items(): ...\n",
    ),
    EvaluationCase(
        "unpacked-decorator-options",
        Language.PYTHON,
        _ROUTER + "@router.post('/items', **route_options)\ndef items(): ...\n",
    ),
    EvaluationCase("malformed-input", Language.PYTHON, "@router.post('/items'\ndef items(:\n"),
)


def _check(source: str, path: str = "app/routes.py") -> list[Diagnostic]:
    return FastapiRouteDeclaresSecurity().check(Path(path), source)


@pytest.mark.parametrize("case", _CASES, ids=[case.case_id for case in _CASES])
def test_labeled_route_cases(case: EvaluationCase) -> None:
    assert bool(_check(case.source)) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    "example",
    tuple(FastapiRouteDeclaresSecurity.public_examples().values()),
    ids=tuple(FastapiRouteDeclaresSecurity.public_examples()),
)
def test_public_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


def test_reads_are_warnings_and_health_checks_are_exempt(subtests: pytest.Subtests) -> None:
    for prefix, path, severities in (
        ("", "/runs/{run_id}", [Severity.WARNING]),
        ("", "/patients/{patient_id}/health", [Severity.WARNING]),
        ("", "/healthcare", [Severity.WARNING]),
        ("prefix='/runs'", "/health", [Severity.WARNING]),
        ("prefix=BASE", "/runs", [Severity.WARNING]),
        ("dependencies=[Security(public_route)]", "/runs", []),
        ("", "/health", []),
        ("", "/health/voice", []),
        ("", "/api/v1/readyz", []),
        ("prefix='/health'", "", []),
    ):
        with subtests.test(prefix=prefix, path=path):
            findings = _check(
                "from fastapi import APIRouter, Security\n"
                f"router = APIRouter({prefix})\n@router.get('{path}')\ndef read(): ...\n"
            )

            assert [finding.severity for finding in findings] == severities


def test_finding_points_at_the_decorator_and_names_the_route() -> None:
    [finding] = _check(_ROUTER + "\n@router.delete('/items/{item_id}')\ndef delete(item_id: str): ...\n")

    assert (finding.code, finding.line, finding.col, finding.severity) == ("SARJ563", 4, 2, Severity.ERROR)
    assert finding.message.startswith("`DELETE /items/{item_id}` declares no `Security()` dependency")


def test_multi_method_route_reports_once() -> None:
    [finding] = _check(_ROUTER + "@router.api_route('/items', methods=['GET', 'POST'])\ndef items(): ...\n")

    assert finding.message.startswith("`GET/POST /items`")


def test_each_route_decorator_is_judged_on_its_own() -> None:
    source = (
        _ROUTER
        + "@router.post('/items', dependencies=[Security(require_user)])\n"
        + "@router.post('/legacy-items')\ndef items(): ...\n"
    )

    [finding] = _check(source)
    assert "/legacy-items" in finding.message


def _package(tmp_path: Path, dependencies: str) -> Path:
    (tmp_path / ".git").mkdir()
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "dependencies.py").write_text(dependencies, encoding="utf-8")
    return package


def test_imported_security_alias_is_resolved_from_source(tmp_path: Path) -> None:
    package = _package(
        tmp_path,
        "from typing import Annotated\nfrom fastapi import Security\n"
        "CurrentScope = Annotated[Scope, Security(require_user)]\n",
    )
    source = (
        _ROUTER
        + "from .dependencies import CurrentScope\n@router.post('/items')\ndef items(scope: CurrentScope): ...\n"
    )

    assert _check(source, str(package / "routes.py")) == []


@pytest.mark.parametrize(("marker", "expected"), [("Security", 0), ("Depends", 1)])
def test_alias_read_through_its_module_is_resolved(tmp_path: Path, marker: str, expected: int) -> None:
    package = _package(
        tmp_path,
        f"from typing import Annotated\nfrom fastapi import {marker}\n"
        f"type CurrentScope = Annotated[Scope, {marker}(require_user)]\n",
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "access-fixture"\nversion = "0.0.0"\n')
    (package / "routes.py").write_text(
        _ROUTER + "from app import dependencies\n"
        "@router.post('/items')\ndef items(scope: dependencies.CurrentScope): ...\n"
        "from fastapi import FastAPI\napp = FastAPI()\napp.include_router(router)\n"
    )

    assert len(analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])) == expected


@pytest.mark.parametrize(
    ("definition", "import_line", "dependencies_arg", "expected"),
    [
        (
            "from fastapi import Security\nWRITE_GUARD = Security(require_user)\n",
            "from app.dependencies import WRITE_GUARD\n",
            "[WRITE_GUARD]",
            0,
        ),
        (
            "from fastapi import Security\nWRITE_GUARD = Security(require_user)\n",
            "from app import dependencies\n",
            "[dependencies.WRITE_GUARD]",
            0,
        ),
        (
            "from fastapi import Security\nWRITE_DEPS = (Security(require_user),)\n",
            "from app.dependencies import WRITE_DEPS\n",
            "[*WRITE_DEPS]",
            0,
        ),
        (
            "from fastapi import Depends\nPLAIN_DEP = Depends(require_user)\n",
            "from app.dependencies import PLAIN_DEP\n",
            "[PLAIN_DEP]",
            1,
        ),
        (
            (
                "from fastapi import Security\nfrom fastapi.security import HTTPBearer\n"
                "OPTIONAL_GUARD = Security(HTTPBearer(auto_error=False))\n"
            ),
            "from app.dependencies import OPTIONAL_GUARD\n",
            "[OPTIONAL_GUARD]",
            1,
        ),
        (
            "from fastapi import Security\nMUTABLE_DEPS = [Security(require_user)]\nMUTABLE_DEPS.clear()\n",
            "from app.dependencies import MUTABLE_DEPS\n",
            "MUTABLE_DEPS",
            1,
        ),
        (
            "from fastapi import Security\nMUTABLE_DEPS = [Security(require_user)]\n",
            "from app.dependencies import MUTABLE_DEPS\nMUTABLE_DEPS.clear()\n",
            "MUTABLE_DEPS",
            1,
        ),
        (
            "from fastapi import Security\nMUTABLE_DEPS = [Security(require_user)]\n",
            "from app import dependencies\ndependencies.MUTABLE_DEPS.clear()\n",
            "dependencies.MUTABLE_DEPS",
            1,
        ),
    ],
    ids=[
        "imported-guard",
        "module-attr-guard",
        "imported-starred-tuple",
        "imported-depends",
        "optional-scheme",
        "mutated-in-owner",
        "mutated-in-importer",
        "mutated-module-attr-list",
    ],
)
def test_imported_route_dependency_constants_are_resolved(
    tmp_path: Path, definition: str, import_line: str, dependencies_arg: str, expected: int
) -> None:
    package = _package(tmp_path, definition)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "access-fixture"\nversion = "0.0.0"\n')
    (package / "routes.py").write_text(
        _ROUTER + import_line + f"@router.post('/items', dependencies={dependencies_arg})\ndef items(): ...\n"
        "from fastapi import FastAPI\napp = FastAPI()\napp.include_router(router)\n"
    )

    assert len(analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])) == expected


def test_shared_guard_constant_in_add_api_route_is_not_treated_as_mutated(tmp_path: Path) -> None:
    package = _package(tmp_path, "from fastapi import Security\nWRITE_GUARD = Security(require_user)\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "access-fixture"\nversion = "0.0.0"\n')
    (package / "routes.py").write_text(
        "from fastapi import APIRouter, FastAPI\n"
        "from app.dependencies import WRITE_GUARD\n"
        "class Items:\n"
        "    def build(self) -> APIRouter:\n"
        "        router = APIRouter()\n"
        "        router.add_api_route('/items', self.create, methods=['POST'], dependencies=[WRITE_GUARD])\n"
        "        return router\n"
        "    def create(self): ...\n"
        "app = FastAPI()\napp.include_router(Items().build())\n"
    )

    assert analyze([FastapiRouteDeclaresSecurity.id], [tmp_path]) == []


def test_local_relative_import_shadow_does_not_fall_back_to_module_guard(tmp_path: Path) -> None:
    package = _package(tmp_path, "from fastapi import Security\nGUARD = Security(require_user)\n")
    (package / "unsecured.py").write_text("from fastapi import Depends\nGUARD = Depends(noop)\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "access-fixture"\nversion = "0.0.0"\n')
    (package / "routes.py").write_text(
        "from fastapi import APIRouter, FastAPI\n"
        "from app.dependencies import GUARD\n"
        "def build() -> APIRouter:\n"
        "    from .unsecured import GUARD\n"
        "    router = APIRouter()\n"
        "    @router.post('/items', dependencies=[GUARD])\n"
        "    def items(): ...\n"
        "    return router\n"
        "app = FastAPI()\napp.include_router(build())\n"
    )

    assert len(analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])) == 1


def test_imported_depends_alias_is_not_security(tmp_path: Path) -> None:
    package = _package(
        tmp_path,
        "from typing import Annotated\nfrom fastapi import Depends\n"
        "CurrentUser = Annotated[User, Depends(require_user)]\n",
    )
    source = (
        _ROUTER + "from .dependencies import CurrentUser\n@router.post('/items')\ndef items(user: CurrentUser): ...\n"
    )

    assert len(_check(source, str(package / "routes.py"))) == 1


@pytest.mark.parametrize("path", ["tests/test_routes.py", "generated/routes.py", "app/mock_routes.py"])
def test_tests_and_generated_code_are_excluded(path: str) -> None:
    assert _check(_ROUTER + "@router.post('/items')\ndef items(): ...\n", path) == []


@pytest.mark.parametrize(
    ("mounts", "expected"),
    [
        ("app = FastAPI(dependencies=[Security(require_user)])\napp.include_router(router)\n", 0),
        ("app = FastAPI()\napp.include_router(router, dependencies=[Security(require_user)])\n", 0),
        (
            "parent = APIRouter(dependencies=[Security(require_user)])\nparent.include_router(router)\napp = FastAPI()\napp.include_router(parent)\n",
            0,
        ),
        ("app = FastAPI()\napp.include_router(router)\n", 1),
        ("app = FastAPI()\napp.include_router(router, dependencies=[Depends(require_user)])\n", 1),
        (
            "app = FastAPI()\napp.include_router(router, dependencies=[Security(require_user)])\nother = FastAPI()\nother.include_router(router)\n",
            0,
        ),
        ("app = FastAPI(**options)\napp.include_router(router)\n", 0),
        ("app = FastAPI()\napp.include_router(router, **options)\n", 0),
        ("parent = APIRouter()\nparent.include_router(router)\nrouter.include_router(parent)\n", 0),
    ],
)
def test_effective_router_mount_dependencies(mounts: str, expected: int) -> None:
    source = "from fastapi import FastAPI\n" + _ROUTER
    source += "@router.post('/items')\ndef items(): ...\n" + mounts

    assert len(_check(source)) == expected


@pytest.mark.parametrize("guarded", [False, True])
@pytest.mark.parametrize("reexport", [False, True])
def test_imported_router_inherits_application_dependencies(tmp_path: Path, *, guarded: bool, reexport: bool) -> None:
    package = _package(tmp_path, "")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    route = package / "routes.py"
    route.write_text(_ROUTER + "@router.post('/items')\ndef items(): ...\n", encoding="utf-8")
    (package / "exports.py").write_text("from .routes import router\n", encoding="utf-8")
    imported = "exports" if reexport else "routes"
    dependencies = "dependencies=[Security(require_user)]" if guarded else ""
    (package / "main.py").write_text(
        f"from fastapi import FastAPI, Security\nfrom .{imported} import router as items\napp = FastAPI({dependencies})\napp.include_router(items)\n",
        encoding="utf-8",
    )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [route], jobs=1)

    assert len(findings) == (0 if guarded else 1)
    assert all(finding.severity is Severity.ERROR for finding in findings)


@pytest.mark.parametrize(
    "setup",
    [
        "Security = other\n",
        "guards = [Security(require_user)]\nguards.clear()\n",
    ],
)
def test_rebound_or_mutated_security_is_not_borrowed(setup: str) -> None:
    dependency = "guards" if "guards" in setup else "[Security(require_user)]"
    source = _ROUTER + setup + f"@router.post('/items', dependencies={dependency})\ndef items(): ...\n"

    assert len(_check(source)) == 1


@pytest.mark.parametrize("mutation", ["alias = guards; alias.clear()", "unknown(guards)", "unknown([guards])"])
def test_dependency_aliases_do_not_hide_mutation_or_escape(mutation: str) -> None:
    source = _ROUTER + "guards = [Security(require_user)]\n" + mutation + "\n"
    source += "@router.post('/items', dependencies=guards)\ndef items(): ...\n"

    assert len(_check(source)) == 1


def test_unrelated_local_mutation_does_not_poison_a_global_declaration() -> None:
    source = _ROUTER + "guards = [Security(require_user)]\n"
    source += "def clear_local(guards):\n    guards.clear()\n"
    source += "@router.post('/items', dependencies=guards)\ndef items(): ...\n"

    assert _check(source) == []


_APP = "from fastapi import FastAPI, Request\nfrom fastapi.responses import JSONResponse\n" + _ROUTER


@pytest.mark.parametrize(
    ("gate", "expected"),
    [
        (
            (
                "@app.middleware('http')\nasync def auth(request: Request, call_next):\n"
                "    if not valid(request):\n        return JSONResponse({}, status_code=401)\n"
                "    return await call_next(request)\n"
            ),
            0,
        ),
        (
            "@app.middleware('http')\nasync def timing(request: Request, call_next):\n    return await call_next(request)\n",
            1,
        ),
        (
            (
                "from starlette.middleware.base import BaseHTTPMiddleware\n"
                "class KeyMiddleware(BaseHTTPMiddleware):\n    async def dispatch(self, request, call_next):\n"
                "        if not valid(request):\n            return JSONResponse({}, 403)\n"
                "        return await call_next(request)\n"
                "app.add_middleware(KeyMiddleware)\n"
            ),
            0,
        ),
        ("from fastapi.middleware.gzip import GZipMiddleware\napp.add_middleware(GZipMiddleware)\n", 1),
        ("import uvicorn\nuvicorn.run(app, host='127.0.0.1')\n", 0),
        ("import uvicorn\nuvicorn.run(app, host='0.0.0.0')\n", 1),
    ],
)
def test_application_gates_cover_included_routes(gate: str, expected: int) -> None:
    source = _APP + "@router.post('/items')\ndef create(): ...\napp = FastAPI()\napp.include_router(router)\n" + gate

    assert len(_check(source)) == expected


@pytest.mark.parametrize(
    ("mount", "expected"),
    [
        ("app.include_router(ItemRouter().build(), dependencies=[Security(require_user)])\n", 0),
        ("app.include_router(ItemRouter().build())\n", 1),
        ("app.include_router(make_router(), dependencies=[Security(require_user)])\n", 0),
        ("def register(app: FastAPI) -> None:\n    app.include_router(ItemRouter().build())\n", 1),
    ],
)
def test_routers_returned_by_factories_inherit_their_mount(mount: str, expected: int) -> None:
    source = (
        "from fastapi import FastAPI\n"
        + _CLASS_ROUTER
        + "        @router.post('/items')\n        def create(): ...\n        return router\n"
        + "def make_router() -> APIRouter:\n    return ItemRouter().build()\n"
        + "app = FastAPI()\n"
        + mount
    )

    assert len(_check(source)) == expected


@pytest.mark.parametrize(("check", "expected"), [("raise HTTPException(401)", 0), ("return None", 1)])
def test_depends_on_an_annotated_callable_instance(check: str, expected: int) -> None:
    source = (
        "from fastapi import APIRouter, Depends, HTTPException\n"
        f"class TokenAuth:\n    def __call__(self, request: Request) -> None:\n        {check}\n"
        "class ItemRouter:\n    def __init__(self, auth: TokenAuth) -> None:\n        self.auth: TokenAuth = auth\n"
        "    def build(self) -> APIRouter:\n        router = APIRouter(dependencies=[Depends(self.auth)])\n"
        "        @router.post('/items')\n        def create(): ...\n        return router\n"
    )

    assert len(_check(source)) == expected


def test_asgi_mount_does_not_inherit_parent_application_dependencies() -> None:
    source = (
        "from fastapi import FastAPI, Security\n"
        "child = FastAPI()\n@child.post('/items')\ndef items(): ...\n"
        "parent = FastAPI(dependencies=[Security(require_user)])\nparent.mount('/sub', child)\n"
    )

    assert len(_check(source)) == 1


def test_shared_mount_paths_are_resolved_without_repeating_each_path() -> None:
    fragments = [
        "from fastapi import APIRouter, Security\nrouter = APIRouter()\n",
        "@router.post('/items')\ndef items(): ...\n",
    ]
    children = ["router"]
    for level in range(6):
        parents = [f"parent_{level}_{index}" for index in range(8)]
        for parent in parents:
            dependencies = "dependencies=[Security(require_user)]" if level == 5 else ""
            fragments.append(f"{parent} = APIRouter({dependencies})\n")
            fragments.extend(f"{parent}.include_router({child})\n" for child in children)
        children = parents

    assert _check("".join(fragments)) == []


def test_chained_dependency_bindings_do_not_hide_mutation() -> None:
    source = _ROUTER + "guards = alias = [Security(require_user)]\nalias.clear()\n"
    source += "@router.post('/items', dependencies=guards)\ndef items(): ...\n"

    assert len(FastapiRouteDeclaresSecurity().check(Path("app/routes.py"), source)) == 1


@pytest.mark.parametrize("guarded", [True, False], ids=["guarded-production", "unguarded-production"])
def test_test_application_mount_does_not_change_production_access(tmp_path: Path, *, guarded: bool) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="access-fixture"\nversion="0.0.0"\n')
    (tmp_path / "routes.py").write_text(_ROUTER + "@router.post('/items')\ndef items(): ...\n")
    dependency = "dependencies=[Security(require_user)]"
    imports = "from fastapi import FastAPI, Security\nfrom routes import router\n"
    (tmp_path / "app.py").write_text(
        imports + f"app = FastAPI({dependency if guarded else ''})\napp.include_router(router)\n"
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text(
        imports + f"app = FastAPI({'' if guarded else dependency})\napp.include_router(router)\n"
    )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])

    assert len(findings) == (0 if guarded else 1)


@pytest.mark.parametrize(
    ("imports", "parameter", "expected"),
    [
        ("from fastapi import Security", "user: User = Security(require_user)", 0),
        ("from fastapi import Security as Guard", "user: User = Guard(require_user)", 0),
        ("from typing import Annotated", "user: Annotated[User, Security(require_user)]", 0),
        ("from typing import Annotated", "user: 'Annotated[User, Security(require_user)]'", 0),
        ("from auth import Security", "user: User = Security(require_user)", 1),
        ("from vendor import Annotated", "user: Annotated[User, Security(require_user)]", 1),
        ("Annotated = other", "user: Annotated[User, Security(require_user)]", 1),
        ("CurrentUser = other", "user: CurrentUser", 1),
    ],
)
def test_dependency_markers_follow_their_lexical_imports(imports: str, parameter: str, expected: int) -> None:
    source = _ANNOTATED + "CurrentUser = Annotated[User, Security(require_user)]\n"
    source += f"def build():\n    {imports}\n    router = APIRouter()\n"
    source += f"    @router.post('/items')\n    def items({parameter}): ...\n    return router\n"

    assert len(_check(source)) == expected


def test_annotation_alias_reuse_is_not_dependency_list_mutation() -> None:
    source = _ANNOTATED + "CurrentUser = Annotated[User, Security(require_user)]\n"
    source += "Users = list[CurrentUser]\n@router.post('/items')\ndef items(user: CurrentUser): ...\n"

    assert _check(source) == []


@pytest.mark.parametrize("guarded", [True, False])
def test_imported_dependency_aliases_follow_the_dependency_function(tmp_path: Path, *, guarded: bool) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="access-fixture"\nversion="0.0.0"\n')
    scheme = "Depends(header)" if guarded else "Header()"
    (tmp_path / "deps.py").write_text(
        "from typing import Annotated\nfrom fastapi import Depends, Header\nfrom fastapi.security import APIKeyHeader\n"
        "header = APIKeyHeader(name='X-Key')\n"
        f"def require_key(key: Annotated[str, {scheme}]) -> str: ...\n"
        "def require_admin(key: str = Depends(require_key)) -> str: ...\n"
        "RequireAdmin = Annotated[str, Depends(require_admin)]\n"
    )
    (tmp_path / "routes.py").write_text(
        _ROUTER + "from deps import RequireAdmin, require_key\n"
        "@router.post('/items')\ndef items(admin: RequireAdmin): ...\n"
        "@router.post('/other', dependencies=[Depends(require_key)])\ndef other(): ...\n"
        "from fastapi import FastAPI\napp = FastAPI()\napp.include_router(router)\n"
    )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])

    assert len(findings) == (0 if guarded else 2)


@pytest.mark.parametrize(
    ("mount", "expected"),
    [
        ("", 0),
        ("def register(app: FastAPI) -> None:\n    app.include_router(ItemRouter().build())\n", 1),
    ],
    ids=["never-included", "included-on-parameter-app"],
)
def test_project_router_that_nothing_includes_is_not_served(tmp_path: Path, mount: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="access-fixture"\nversion="0.0.0"\n')
    (tmp_path / "items.py").write_text(
        _CLASS_ROUTER + "        @router.post('/items')\n        def create(): ...\n        return router\n"
    )
    (tmp_path / "app.py").write_text("from fastapi import FastAPI\nfrom items import ItemRouter\n" + mount)

    assert len(analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])) == expected


@pytest.fixture
def indexed_fastapi_paths(monkeypatch: pytest.MonkeyPatch) -> set[Path]:
    indexed: set[Path] = set()
    constructor = FastapiIndex.__init__

    def record_index(index: FastapiIndex, tree: ast.Module, *, path: Path | None = None) -> None:
        if path is not None:
            indexed.add(path)
        constructor(index, tree, path=path)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Observe the real index construction boundary; injecting an index would bypass the measured work.
        FastapiIndex, "__init__", record_index
    )
    return indexed


def test_route_local_decision_defers_unrelated_topology(tmp_path: Path, indexed_fastapi_paths: set[Path]) -> None:
    local = SourceUnit.lazy(
        tmp_path / "local.py",
        "app.local",
        "from fastapi import FastAPI, Security\napp = FastAPI()\n"
        "@app.post('/items', dependencies=[Security(require_user)])\ndef create(): ...\n",
    )
    other = SourceUnit.lazy(
        tmp_path / "other.py",
        "app.other",
        "from fastapi import FastAPI\napp = FastAPI()\n@app.post('/items')\ndef create(): ...\n",
    )
    session = AnalysisSession()
    session.single_file_analysis = True
    session.project = ProjectIndexSet({unit.path: unit for unit in (local, other)})
    local_context = PythonFileContext(local.path, local.source, session)
    rule = FastapiRouteDeclaresSecurity()
    assert rule.check_context(local_context) == []
    assert other.path not in indexed_fastapi_paths
    graph = session.fastapi_access.for_context(local_context)
    receiver = next(iter(local_context.fastapi.access_dependencies))
    assert graph.defaults[local.path, receiver] is False
    assert other.path in indexed_fastapi_paths
    assert graph.protected(local.path, receiver) is False
    assert len(rule.check_context(graph.contexts[other.path])) == 1


def test_divergent_focus_retains_prepared_mutation_facts(tmp_path: Path) -> None:
    snapshot = SourceUnit.lazy(tmp_path / "app.py", "app", "import fastapi\nitems = []\n")
    session = AnalysisSession()
    session.project = ProjectIndexSet({snapshot.path: snapshot})
    focus = PythonFileContext(snapshot.path, snapshot.source + "items.append(1)\n", session)

    graph = session.fastapi_access.for_context(focus, defer_topology=True)
    assert graph.mutations(focus) == frozenset()


def test_eager_context_retains_prepared_mutation_facts(tmp_path: Path) -> None:
    snapshot = SourceUnit.lazy(tmp_path / "app.py", "app", "import fastapi\nitems = []\n")
    session = AnalysisSession()
    session.project = ProjectIndexSet({snapshot.path: snapshot})
    prepared = PythonFileContext(snapshot.path, snapshot.source, session)
    focus = PythonFileContext(snapshot.path, snapshot.source + "items.append(1)\n", session)

    graph = session.fastapi_access.for_context(prepared)
    assert graph.mutations(focus) == frozenset()


def test_deferred_lookup_preserves_eager_context_order(tmp_path: Path) -> None:
    roots = [
        SourceUnit.lazy(
            tmp_path / f"{name}.py",
            f"app.{name}",
            f"from fastapi import APIRouter\nfrom app.helper_{name} import build\n"
            "router = APIRouter()\nguards = []\nbuild().include_router(router, dependencies=guards)\n",
        )
        for name in ("a", "z")
    ]
    helpers = [
        SourceUnit.lazy(tmp_path / f"helper_{name}.py", f"app.helper_{name}", "def build(): return external_app\n")
        for name in ("a", "z")
    ]
    session = AnalysisSession()
    session.project = ProjectIndexSet({unit.path: unit for unit in [*roots, *helpers]})
    focus = PythonFileContext(roots[1].path, roots[1].source, session)
    graph = session.fastapi_access.for_context(focus, defer_topology=True)
    graph.resolver(focus)
    assert helpers[1].path in graph.contexts
    assert helpers[0].path not in graph.contexts

    assert session.fastapi_access.for_context(focus) is graph
    assert tuple(graph.contexts) == tuple(unit.path for unit in [*roots, *helpers])


def test_deferred_lookup_retains_imported_source_context(tmp_path: Path) -> None:
    source = SourceUnit.lazy(
        tmp_path / "main.py",
        "app.main",
        "from fastapi import FastAPI\nfrom app.helper import build\napp = FastAPI()\ndef run(): build()\n",
    )
    helper = SourceUnit.lazy(
        tmp_path / "helper.py", "app.helper", "items = []\nitems.append(1)\ndef build(): return external_app\n"
    )
    session = AnalysisSession()
    session.project = ProjectIndexSet({unit.path: unit for unit in (source, helper)})
    focus = PythonFileContext(source.path, source.source, session)
    graph = session.fastapi_access.for_context(focus, defer_topology=True)
    call = next(node for node in focus.nodes(ast.Call) if isinstance(node.func, ast.Name) and node.func.id == "build")
    assert graph.callee(focus, call.func) is not None
    imported_context = graph.contexts[helper.path]
    mutation_facts = graph.mutations(imported_context)
    assert mutation_facts

    assert session.fastapi_access.for_context(focus) is graph
    assert graph.contexts[helper.path] is imported_context
    assert graph.mutations(imported_context) is mutation_facts


_REGISTERED = (
    "from fastapi import APIRouter, Depends, FastAPI, HTTPException, Security\n"
    "class Items:\n"
    "    def __init__(self) -> None:\n"
    "        self.router = APIRouter({router})\n"
    "        self.router.add_api_route({call})\n"
    "    def create(self) -> None: {create}\n"
    "    def _admit(self) -> None: raise HTTPException(status_code=401)\n"
)


def test_add_api_route_registrations(subtests: pytest.Subtests) -> None:
    for call, router, create, expected in (
        ("'/items', self.create, methods=['POST']", "", "...", 1),
        ("path='/items', endpoint=self.create, methods=('GET', 'DELETE')", "", "...", 1),
        ("'/items', self.create, methods=['POST'], dependencies=[Depends(require_user)]", "", "...", 1),
        ("'/items', self.create, methods=['POST'], dependencies=[Security(require_user)]", "", "...", 0),
        ("'/items', self.create, methods=['POST'], dependencies=[Depends(self._admit)]", "", "...", 0),
        ("'/items', self.create, methods=['POST']", "dependencies=[Security(require_user)]", "...", 0),
        ("'/items', self.create, methods=['POST']", "**options", "...", 0),
        ("'/items', self.create, methods=['POST'], **options", "", "...", 0),
        ("'/items', self.create, methods=['POST']", "", "raise HTTPException(status_code=403)", 0),
        ("'/items', self.create, methods=['POST']", "", "self._admit()", 0),
        ("'/items', self.create", "", "...", 1),
        ("'/items', self.create, methods=['GET']", "", "...", 1),
        ("'/items', self.create, methods=verbs", "", "...", 0),
        ("'/items', self.inherited, methods=['POST']", "", "...", 0),
        ("'/items', handlers['create'], methods=['POST']", "", "...", 0),
    ):
        with subtests.test(call=call, router=router, create=create):
            findings = _check(_REGISTERED.format(call=call, router=router, create=create))

            assert [finding.line for finding in findings] == [5] * expected


@pytest.mark.parametrize(
    ("parameter", "expected"), [("", 1), ("user=Security(require_user)", 0)], ids=["open", "guarded"]
)
def test_add_api_route_registers_a_function(parameter: str, expected: int) -> None:
    source = (
        "from fastapi import FastAPI, Security\napp = FastAPI()\n"
        f"def create({parameter}): ...\n"
        "app.add_api_route('/items', create, methods=['POST'])\n"
    )

    assert len(_check(source)) == expected


def test_add_api_route_on_another_object_is_not_a_route() -> None:
    source = (
        _ROUTER + "def create(): ...\ndef install(server): server.add_api_route('/items', create, methods=['POST'])\n"
    )

    assert _check(source) == []


@pytest.mark.parametrize("guard", ["", "user=Security(require_user)"], ids=["open", "guarded"])
def test_add_api_route_follows_an_imported_endpoint(tmp_path: Path, guard: str) -> None:
    package = _package(tmp_path, "")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    (package / "handlers.py").write_text(f"from fastapi import Security\ndef create({guard}): ...\n", encoding="utf-8")
    main = package / "main.py"
    main.write_text(
        "from fastapi import FastAPI\nfrom .handlers import create\napp = FastAPI()\n"
        "app.add_api_route('/items', create, methods=['POST'])\n",
        encoding="utf-8",
    )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [main], jobs=1)

    assert len(findings) == int(not guard)


@pytest.mark.parametrize(("host", "expected"), [("127.0.0.1", 0), ("10.0.0.5", 1)])
def test_loopback_server_imports_the_factory_inside_main(tmp_path: Path, host: str, expected: int) -> None:
    package = _package(tmp_path, "")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    factory = package / "factory.py"
    factory.write_text(
        "from fastapi import APIRouter, FastAPI\n"
        "class Items:\n"
        "    def build(self) -> APIRouter:\n"
        "        router = APIRouter()\n"
        "        router.add_api_route('/items', self.create, methods=['POST'])\n"
        "        return router\n"
        "    def create(self): ...\n"
        "def create_app() -> FastAPI:\n"
        "    app = FastAPI()\n"
        "    app.include_router(Items().build())\n"
        "    return app\n",
        encoding="utf-8",
    )
    server = package / "server.py"
    server.write_text(
        "def main():\n"
        "    import uvicorn\n"
        f"    from {package.name}.factory import create_app\n"
        f"    uvicorn.run(create_app(), host='{host}')\n",
        encoding="utf-8",
    )

    assert len(analyze([FastapiRouteDeclaresSecurity.id], [factory, server], jobs=1)) == expected


_MOUNTED_ITEMS = (
    "from fastapi import APIRouter\n"
    "class Items:\n"
    "    def __init__(self) -> None:\n"
    "        self.direct = APIRouter()\n"
    "        self.direct.add_api_route('/direct', self.create, methods=['POST'])\n"
    "        self.built = self.build()\n"
    "        self.rebound = self.build()\n"
    "        self.rebound = pick()\n"
    "    def build(self) -> APIRouter:\n"
    "        router = APIRouter()\n"
    "        router.add_api_route('/built', self.create, methods=['POST'])\n"
    "        return router\n"
    "    def create(self) -> None: ...\n"
    "shared = Items()\n"
    "router = Items().build()\n"
    "swapped = Items().build()\n"
    "swapped = pick()\n"
)


@pytest.mark.parametrize(
    ("setup", "router", "line"),
    [
        ("", "Items().direct", 5),
        ("", "Items().built", 11),
        ("items = Items()", "items.direct", 5),
        ("items = Items()", "items.built", 11),
        ("items = Items()", "items.build()", 11),
        ("items: Items = Items()", "items.build()", 11),
        ("built = Items().build()", "built", 11),
        ("", "module.router", 11),
        ("", "router", 11),
        ("", "shared.build()", 11),
        ("", "Items().rebound", None),
        ("", "Items().missing", None),
        ("", "module.swapped", None),
        ("items = Items()\n    items = pick()", "items.build()", None),
        ("items = loop = Items()", "items.missing()", None),
        ("first = second\n    second = first", "first", None),
    ],
)
@pytest.mark.parametrize("guard", ["", ", dependencies=[Security(require_user)]"], ids=["open", "guarded"])
def test_routers_held_by_an_instance_or_a_name_are_mounted(
    tmp_path: Path, setup: str, router: str, line: int | None, guard: str
) -> None:
    package = _package(tmp_path, "")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\nversion = "0"\n', encoding="utf-8")
    (package / "items.py").write_text(_MOUNTED_ITEMS, encoding="utf-8")
    (package / "main.py").write_text(
        "from fastapi import FastAPI, Security\nfrom . import items as module\n"
        "from .items import Items, router, shared\n"
        f"def create_app() -> FastAPI:\n    app = FastAPI()\n    {setup or 'pass'}\n"
        f"    app.include_router({router}{guard})\n    return app\n",
        encoding="utf-8",
    )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [package], jobs=1)

    assert [finding.line for finding in findings] == ([] if guard or line is None else [line])


_LOOP_SETUP = "ROUTERS = (Items().direct, router)\nGROWN = [router]\nGROWN = [*GROWN, Items().direct]\n"


@pytest.mark.parametrize(
    ("loop", "lines"),
    [
        ("for item in (Items().direct, router): app.include_router(item{guard})", [5, 11]),
        ("for item in [Items(), shared]: app.include_router(item.build(){guard})", [11]),
        ("for item in (Items(),): app.include_router(router=item.direct{guard})", [5]),
        ("for item in (module,): app.include_router(item.router{guard})", [11]),
        ("for item in (shared,): app.include_router(item.build(){guard})", [11]),
        ("for item in ROUTERS: app.include_router(item{guard})", [5, 11]),
        ("for item in (*pick(), router): app.include_router(item{guard})", [11]),
        ("for router in (Items().direct,): app.include_router(router{guard})", [5]),
        (
            "for item in (Items().direct,):\n        app.include_router(item{guard})\n    for item in (router,): app.include_router(item{guard})",
            [5, 11],
        ),
        ("for item in GROWN: app.include_router(item{guard})", []),
        ("for item in pick(): app.include_router(item{guard})", []),
        ("for item, prefix in ((router, '/a'),): app.include_router(item, prefix=prefix{guard})", []),
        ("for item in (router,):\n        item = pick(item)\n        app.include_router(item{guard})", []),
    ],
)
@pytest.mark.parametrize("guard", ["", ", dependencies=[Security(require_user)]"], ids=["open", "guarded"])
def test_routers_included_in_a_loop_are_mounted(tmp_path: Path, loop: str, lines: list[int], guard: str) -> None:
    package = _package(tmp_path, "")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\nversion = "0"\n', encoding="utf-8")
    (package / "items.py").write_text(_MOUNTED_ITEMS, encoding="utf-8")
    (package / "main.py").write_text(
        "from fastapi import FastAPI, Security\nfrom . import items as module\n"
        f"from .items import Items, router, shared\n{_LOOP_SETUP}"
        f"def create_app() -> FastAPI:\n    app = FastAPI()\n    {loop.format(guard=guard)}\n    return app\n",
        encoding="utf-8",
    )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [package], jobs=1)

    assert [finding.line for finding in findings] == ([] if guard else lines)


def test_dependencies_chosen_by_the_caller_are_not_judged(subtests: pytest.Subtests) -> None:
    for include, expected in (
        ("def register(app, checks): app.include_router(router, dependencies=checks)", 0),
        ("def register(app): app.include_router(router)", 1),
        ("def register(app): app.include_router(router, dependencies=[])", 1),
        ("app = FastAPI()\nfor checks in pick(): app.include_router(router, dependencies=checks)", 0),
        ("app = FastAPI()\nchecks = []\napp.include_router(router, dependencies=checks)", 1),
    ):
        with subtests.test(include):
            source = (
                "from fastapi import APIRouter, FastAPI, Security\nrouter = APIRouter()\n"
                f"@router.post('/items')\ndef create(): ...\n{include}\n"
            )

            assert len(_check(source)) == expected


@pytest.mark.parametrize("guard", ["", "dependencies=[Security(require_user)]"], ids=["open", "guarded"])
def test_submodule_router_resolves_when_two_services_share_a_package_name(tmp_path: Path, guard: str) -> None:
    for service in ("first", "second"):
        package = tmp_path / service / "src"
        (package / "routers").mkdir(parents=True)
        (tmp_path / service / "pyproject.toml").write_text(
            f'[project]\nname = "{service}"\nversion = "0"\n', encoding="utf-8"
        )
        for init in (package / "__init__.py", package / "routers" / "__init__.py"):
            init.write_text("", encoding="utf-8")
        (package / "routers" / "items.py").write_text(
            _ROUTER + "@router.post('/items')\ndef create(): ...\n", encoding="utf-8"
        )
        (package / "app.py").write_text(
            "from fastapi import FastAPI, Security\nfrom .routers import items\n"
            f"app = FastAPI({guard})\napp.include_router(items.router)\n",
            encoding="utf-8",
        )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [tmp_path], jobs=1)

    assert len(findings) == (0 if guard else 2)


_SCHEMES = (
    _ANNOTATED + "from fastapi.security import HTTPBearer\n"
    "optional = HTTPBearer(auto_error=False)\nrequired = HTTPBearer()\nchosen = HTTPBearer(auto_error=FLAG)\n"
    "documented = Security(optional)\n"
    "def require_user(): raise HTTPException(status_code=401)\n"
)


@pytest.mark.parametrize(
    ("dependencies", "expected"),
    [
        ("[Security(HTTPBearer(auto_error=False))]", 1),
        ("[Security(HTTPBearer(auto_error=0))]", 1),
        ("[Security(optional)]", 1),
        ("[Security(dependency=optional)]", 1),
        ("[Depends(optional)]", 1),
        ("[documented]", 1),
        ("[Security(HTTPBearer(auto_error=True))]", 0),
        ("[Security(required)]", 0),
        ("[Security(chosen)]", 0),
        ("[Security(unresolved)]", 0),
        ("[documented, Security(require_user)]", 0),
    ],
)
@pytest.mark.parametrize("on_router", [True, False])
def test_optional_scheme_in_a_dependency_list_refuses_nobody(
    dependencies: str, expected: int, *, on_router: bool
) -> None:
    router, route = (dependencies, "[]") if on_router else ("[]", dependencies)
    source = _SCHEMES + f"items = APIRouter(dependencies={router})\n"
    source += f"@items.post('/items', dependencies={route})\ndef create(): ...\n"

    findings = _check(source)

    assert len(findings) == expected
    assert all("only documents its credential" in finding.message for finding in findings)


@pytest.mark.parametrize("marker", ["Security", "Depends"])
def test_optional_scheme_as_a_parameter_can_be_checked_by_its_reader(marker: str) -> None:
    source = _SCHEMES + "@router.post('/items')\n"
    source += f"def create(token: Annotated[Token | None, {marker}(HTTPBearer(auto_error=False))]): ...\n"

    assert _check(source) == []


@pytest.mark.parametrize(("auto_error", "expected"), [(False, 1), (True, 0)])
def test_imported_scheme_on_an_include_keeps_its_auto_error(tmp_path: Path, *, auto_error: bool, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="access-fixture"\nversion="0.0.0"\n')
    (tmp_path / "schemes.py").write_text(
        f"from fastapi.security import HTTPBearer\nbearer = HTTPBearer(auto_error={auto_error})\n"
    )
    (tmp_path / "routes.py").write_text(
        _ROUTER + "@router.post('/items')\ndef items(): ...\n"
        "from fastapi import FastAPI\nfrom schemes import bearer\napp = FastAPI()\n"
        "app.include_router(router, dependencies=[Security(bearer)])\n"
    )

    assert len(analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])) == expected


@pytest.mark.parametrize(
    ("setup", "signature", "body", "expected", "param_name"),
    [
        (
            "",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "",
            "_token: Annotated[Token | None, Depends(HTTPBearer(auto_error=False))]",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "",
            "_token: Token | None = Security(HTTPBearer(auto_error=False))",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "",
            "_token: Token | None = Depends(HTTPBearer(auto_error=False))",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "chained = optional\n",
            "_token: Annotated[Token | None, Security(chained)]",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "_Creds = Annotated[Token | None, Security(HTTPBearer(auto_error=False))]\n",
            "_token: _Creds",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "type _Creds = Annotated[Token | None, Security(HTTPBearer(auto_error=False))]\n",
            "_token: _Creds",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "AUTO_ERROR = False\n",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=AUTO_ERROR))]",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=0))]",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=None))]",
            "return {'ok': True}",
            1,
            "_token",
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "token = None\n    return {'ok': True}",
            1,
            "token",
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "del token\n    return {'ok': True}",
            1,
            "token",
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "def inner(token): return token\n    return inner(1)",
            1,
            "token",
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "def inner():\n        global token\n        return token\n    return inner()",
            1,
            "token",
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "def inner():\n        nonlocal token\n        return token\n    return inner()",
            0,
            None,
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "return [token for token in items]",
            1,
            "token",
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "return verify(token)",
            0,
            None,
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "def inner(): return token\n    return inner()",
            0,
            None,
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "def inner():\n        labels = [token for token in items]\n        return verify(token)\n    return inner()",
            0,
            None,
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "def inner():\n        return [token := item for item in items]\n    return inner()",
            1,
            "token",
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "return [token for _ in items]",
            0,
            None,
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "return [x for x in token]",
            0,
            None,
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "def inner(value=token): return value\n    return inner()",
            0,
            None,
        ),
        (
            "",
            "token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "return inspect(locals())",
            0,
            None,
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "pass",
            0,
            None,
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            '"""Stub docstring."""\n    ...',
            0,
            None,
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]",
            "raise HTTPException(status_code=401)",
            0,
            None,
        ),
        (
            "",
            (
                "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))], "
                "user: Annotated[User, Security(require_user)]"
            ),
            "return {'ok': True}",
            0,
            None,
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(optional), Security(require_user)]",
            "return {'ok': True}",
            0,
            None,
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=True))]",
            "return {'ok': True}",
            0,
            None,
        ),
        (
            "",
            "_token: Annotated[Token | None, Security(chosen)]",
            "return {'ok': True}",
            0,
            None,
        ),
        (
            "flag = False\nflag = True\n",
            "_token: Annotated[Token | None, Security(HTTPBearer(auto_error=flag))]",
            "return {'ok': True}",
            0,
            None,
        ),
    ],
)
def test_optional_scheme_parameter_must_be_read_in_non_stub_handler(
    setup: str, signature: str, body: str, expected: int, param_name: str | None
) -> None:
    source = (
        "from __future__ import annotations\n"
        + _SCHEMES
        + setup
        + "@router.post('/items')\n"
        + f"def create({signature}):\n    {body}\n"
    )

    findings = _check(source)

    assert len(findings) == expected
    expected_fragment = (
        () if param_name is None else (f"never reads its `auto_error=False` security parameter `{param_name}`",)
    )
    assert all(fragment in findings[0].message for fragment in expected_fragment)


def test_depends_target_with_unused_optional_scheme_parameter_does_not_guard(subtests: pytest.Subtests) -> None:
    for dep_body, expected in (
        ("return None", 1),
        ("verify(token)", 0),
        ("...", 0),
        ("raise HTTPException(status_code=401)", 0),
    ):
        with subtests.test(dep_body):
            source = (
                _SCHEMES
                + "def require_token(token: Annotated[Token | None, Security(HTTPBearer(auto_error=False))]) -> None:\n"
                + f"    {dep_body}\n"
                + "@router.post('/items', dependencies=[Depends(require_token)])\n"
                + "def create() -> dict[str, bool]:\n"
                + "    return {'ok': True}\n"
            )

            assert len(_check(source)) == expected


def test_add_api_route_and_get_route_report_unused_optional_scheme_parameter() -> None:
    source = (
        _SCHEMES
        + "from fastapi import FastAPI\n"
        + "class Items:\n"
        + "    def build(self) -> APIRouter:\n"
        + "        items = APIRouter()\n"
        + "        items.add_api_route('/items', self.create, methods=['POST'])\n"
        + "        items.add_api_route('/items', self.list_items, methods=['GET'])\n"
        + "        return items\n"
        + "    def create(self, _creds: Annotated[Token | None, Security(optional)]) -> dict[str, bool]:\n"
        + "        return {'ok': True}\n"
        + "    def list_items(self, _creds: Annotated[Token | None, Security(optional)]) -> list[str]:\n"
        + "        return []\n"
        + "app = FastAPI()\napp.include_router(Items().build())\n"
    )

    findings = _check(source)

    assert [(finding.severity, "`_creds`" in finding.message) for finding in findings] == [
        (Severity.ERROR, True),
        (Severity.WARNING, True),
    ]


@pytest.mark.parametrize(("body", "expected"), [("return {'ok': True}", 1), ("return verify(creds)", 0)])
def test_imported_optional_scheme_alias_requires_parameter_read(tmp_path: Path, body: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="access-fixture"\nversion="0.0.0"\n')
    (tmp_path / "auth.py").write_text(
        "from typing import Annotated\n"
        "from fastapi import Security\n"
        "from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer\n"
        "AUTO = False\n"
        "OptionalCreds = Annotated[HTTPAuthorizationCredentials | None, Security(HTTPBearer(auto_error=AUTO))]\n"
    )
    (tmp_path / "routes.py").write_text(
        "from fastapi import FastAPI\n"
        "from auth import OptionalCreds\n"
        "app = FastAPI()\n"
        "@app.post('/items')\n"
        f"def create(creds: OptionalCreds):\n    {body}\n"
    )

    findings = analyze([FastapiRouteDeclaresSecurity.id], [tmp_path])

    assert [
        "never reads its `auto_error=False` security parameter `creds`" in finding.message for finding in findings
    ] == [True] * expected
