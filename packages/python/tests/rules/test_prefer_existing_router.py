from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_existing_router import PreferExistingRouter


_ACCESS = (
    "from fastapi import APIRouter\n\n\ndef staff_only():\n    pass\n\n\ndef customer():\n    pass\n\n\n"
    "def require(permission):\n    return staff_only\n\n\n"
    "def staff_router(settings) -> APIRouter:\n    return APIRouter(prefix='/v1', dependencies=[])\n"
)
_IMPORTS = "from fastapi import APIRouter, Depends, Security\nfrom app.access import customer, require, staff_only, staff_router\nfrom app.settings import Settings\n"


def _router(*routes: str, construction: str = "APIRouter(prefix='/v1/invoices')", head: str = "") -> str:
    lines = [f"{_IMPORTS}{head}", "class Router:", "    def build(self, settings: Settings) -> APIRouter:"]
    lines.append(f"        router: APIRouter = {construction}")
    for number, route in enumerate(routes):
        decorator, _, parameters = route.partition(" -> ")
        lines.extend((f"        @router.{decorator}", f"        async def route_{number}({parameters}): ..."))
    return "\n".join((*lines, "        return router\n"))


def _get(path: str, guard: str = "staff_only") -> str:
    return f"get('{path}', dependencies=[Security({guard})])"


_EXISTING = _router(_get("/"), _get("/{invoice_id}"))
_NEW = _router(_get("/totals"))


def _findings(root: Path, modules: dict[str, str]) -> list[str]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\nversion = "1"\n',
        "app/__init__.py": "",
        "app/access.py": _ACCESS,
        "app/routers/__init__.py": "",
        "app/routers/invoices.py": _EXISTING,
        **modules,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(item.path.relative_to(root).as_posix() for item in analyze([PreferExistingRouter.id], paths))


def test_documented_examples() -> None:
    verify_native_rule(PreferExistingRouter, analyze)


@pytest.mark.parametrize(
    ("existing", "new"),
    [
        pytest.param(_EXISTING, _NEW, id="dependencies"),
        pytest.param(
            _router(_get("/", "require('read')"), _get("/all", "require('write')")),
            _router(_get("/totals", "require('read')")),
            id="same-permission",
        ),
        pytest.param(
            _EXISTING, _router("get('/totals') -> user: Annotated[User, Depends(staff_only)]"), id="annotated"
        ),
        pytest.param(_EXISTING, _router("get('/totals') -> user: User = Depends(staff_only)"), id="default-value"),
        pytest.param(
            _EXISTING,
            _router(
                "get('/totals')", construction="APIRouter(prefix='/v1/invoices', dependencies=[Security(staff_only)])"
            ),
            id="router-dependencies",
        ),
        pytest.param(
            _EXISTING,
            _router("post('/totals', dependencies=[Security(staff_only)]) -> body: Body", head="class Body: ...\n"),
            id="body-of-a-local-class",
        ),
        pytest.param(
            _router("get('/jobs')", "get('/jobs/{job_id}')", construction="staff_router(settings)"),
            _router("post('/jobs/nightly')", construction="staff_router(settings)"),
            id="shared-router-function",
        ),
        pytest.param(
            _router(
                "get('/jobs')", "get('/jobs/{job_id}')", construction="APIRouter(dependencies=[Depends(staff_only)])"
            ),
            _router("post('/jobs/nightly')", construction="APIRouter(dependencies=[Depends(staff_only)])"),
            id="resource-in-the-path",
        ),
    ],
)
def test_reports_a_router_for_one_more_route(tmp_path: Path, existing: str, new: str) -> None:
    modules = {"app/routers/invoices.py": existing, "app/routers/totals.py": new}

    assert _findings(tmp_path, modules) == ["app/routers/totals.py"]


@pytest.mark.parametrize(
    "new",
    [
        pytest.param(_router(_get("/totals", "customer")), id="other-access"),
        pytest.param(
            _router("get('/totals', dependencies=[Security(staff_only), Depends(customer)])"), id="one-more-check"
        ),
        pytest.param(_router("get('/totals')"), id="no-access-check"),
        pytest.param(_router(_get("/totals", "self.guard")), id="check-from-self"),
        pytest.param(_router(_get("/totals", "gate"), head="gate = require('read')\n"), id="local-check"),
        pytest.param(
            _router(_get("/totals"), head="def staff_only():\n    pass\n"), id="local-check-with-an-imported-name"
        ),
        pytest.param(_router("get('/totals', dependencies=GUARDS)"), id="unknown-dependencies"),
        pytest.param(_router("get('/totals', **options)"), id="unpacked-options"),
        pytest.param(
            _router(
                "get('/totals', dependencies=[Security(staff_only)]) -> user: Staff",
                head="Staff = Annotated[User, Depends(customer)]\n",
            ),
            id="check-in-a-local-alias",
        ),
        pytest.param(_router(_get("/totals"), construction="APIRouter(prefix='/v1/payments')"), id="other-resource"),
        pytest.param(_router(_get("/totals"), construction="APIRouter(prefix=PREFIX)"), id="unknown-prefix"),
        pytest.param(_router(_get("/totals"), construction="make_router()"), id="unknown-router-function"),
        pytest.param(_router(_get("/totals"), _get("/overdue")), id="two-routes"),
        pytest.param(
            _NEW.replace("return router", "router.add_api_route('/overdue', overdue)\n        return router"),
            id="more-routes-added-by-call",
        ),
        pytest.param(_NEW.replace("return router", "router = APIRouter()"), id="router-assigned-twice"),
    ],
)
def test_ignores_a_router_that_may_differ(tmp_path: Path, new: str) -> None:
    assert _findings(tmp_path, {"app/routers/totals.py": new}) == []


@pytest.mark.parametrize(
    ("existing", "new"),
    [
        pytest.param(
            _router("get('/jobs')", "get('/jobs/{job_id}')", construction="staff_router(settings)"),
            _router("post('/reports')", construction="staff_router(settings)"),
            id="shared-function-other-resource",
        ),
        pytest.param(
            _router("get('/jobs')", "get('/jobs/{job_id}')", construction="staff_router(settings)"),
            _router("post('/jobs/nightly')", construction="staff_router(settings, public=True)"),
            id="shared-function-other-options",
        ),
        pytest.param(
            _router(_get("/a"), _get("/b"), construction="APIRouter(prefix='/api/v1')"),
            _router(_get("/c"), construction="APIRouter(prefix='/api/v1')"),
            id="only-the-version-is-shared",
        ),
        pytest.param(
            _router(_get("/jobs"), _get("/jobs/{job_id}"), construction="APIRouter()"),
            _router(_get("/jobs/nightly"), construction="APIRouter()"),
            id="no-prefix-and-no-router-check",
        ),
    ],
)
def test_ignores_routers_that_share_no_resource(tmp_path: Path, existing: str, new: str) -> None:
    modules = {"app/routers/invoices.py": existing, "app/routers/totals.py": new}

    assert _findings(tmp_path, modules) == []


def test_ignores_an_access_check_hidden_in_an_imported_annotation(tmp_path: Path) -> None:
    modules = {
        "app/users.py": (
            "from typing import Annotated\nfrom fastapi import Depends\nfrom app.access import customer\n"
            "Customer = Annotated[str, Depends(customer)]\n"
        ),
        "app/routers/totals.py": _router(
            "get('/totals', dependencies=[Security(staff_only)]) -> user: Customer",
            head="from app.users import Customer\n",
        ),
    }

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize(
    ("existing", "new"),
    [
        pytest.param(
            _router(
                *[f"get('{path}', dependencies=[Security(staff_only, scopes=['read'])])" for path in ("/", "/all")]
            ),
            _router("get('/totals', dependencies=[Security(staff_only, scopes=['write'])])"),
            id="other-scopes",
        ),
        pytest.param(
            _router(*[f"get('{path}') -> user: Annotated[Staff, Depends()]" for path in ("/", "/all")]),
            _router("get('/totals') -> user: Annotated[Customer, Depends()]"),
            id="class-from-the-annotation",
        ),
    ],
)
def test_ignores_checks_that_differ_beyond_the_function(tmp_path: Path, existing: str, new: str) -> None:
    assert _findings(tmp_path, {"app/routers/invoices.py": existing, "app/routers/totals.py": new}) == []


@pytest.mark.parametrize(
    ("path", "expected"),
    [("/{invoice_id}/totals", []), ("/{invoice_id}/lines/totals", ["app/routers/totals.py"])],
)
def test_an_existing_router_for_one_part_takes_only_that_part(tmp_path: Path, path: str, expected: list[str]) -> None:
    modules = {
        "app/routers/invoices.py": _router(_get("/{invoice_id}/lines"), _get("/{invoice_id}/lines/{line_id}")),
        "app/routers/totals.py": _router(_get(path)),
    }

    assert _findings(tmp_path, modules) == expected


def test_ignores_two_routers_with_one_route_each(tmp_path: Path) -> None:
    assert _findings(tmp_path, {"app/routers/invoices.py": _router(_get("")), "app/routers/totals.py": _NEW}) == []


@pytest.mark.parametrize("path", ["app/exports/totals.py", "tests/routers/totals.py"])
def test_ignores_other_directories_and_tests(tmp_path: Path, path: str) -> None:
    assert _findings(tmp_path, {path: _NEW}) == []
