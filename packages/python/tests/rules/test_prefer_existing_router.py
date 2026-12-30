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


_SWITCHED = _router(_get("/totals", "self.staff_when_enabled"))
_TAGGED = "['invoices']"


def _main(*registrations: str, more: str = "") -> str:
    return (
        "from fastapi import FastAPI\nfrom app.routers import invoices, totals\n"
        "from app.routers.invoices import Router as InvoiceRouter\n"
        "from app.routers.totals import Router as TotalsRouter\n\n\n"
        "def create_app(settings) -> FastAPI:\n    app = FastAPI()\n"
        + "".join(f"    {line}\n" for line in (*registrations, *more.splitlines()))
        + "    return app\n"
    )


def _include(router: str, options: str = f", tags={_TAGGED}") -> str:
    return f"app.include_router({router}{options})"


_INVOICES = _include("InvoiceRouter().build(settings)")
_TOTALS = _include("TotalsRouter().build(settings)")


@pytest.mark.parametrize(
    ("new", "main"),
    [
        pytest.param(_SWITCHED, _main(_INVOICES, _TOTALS), id="check-from-self"),
        pytest.param(
            _SWITCHED,
            _main("built = TotalsRouter()", _INVOICES, _include("built.build(settings)")),
            id="router-in-a-variable",
        ),
        pytest.param(
            _SWITCHED,
            _main(_include("invoices.Router().build(settings)"), _include("totals.Router().build(settings)")),
            id="router-through-its-module",
        ),
        pytest.param(
            _router(_get("/totals", "self.gate"), construction=f"APIRouter(prefix='/v1/invoices', tags={_TAGGED})"),
            _main(_INVOICES, _include("TotalsRouter().build(settings)", "")),
            id="tag-on-the-router",
        ),
        pytest.param(
            _SWITCHED,
            _main(
                _include("InvoiceRouter().build(settings)", f", tags={_TAGGED}, dependencies=[Security(signed_in)]"),
                _include("TotalsRouter().build(settings)", f", dependencies=[Security(signed_in)], tags={_TAGGED}"),
            ),
            id="same-options",
        ),
    ],
)
def test_reports_an_unreadable_access_check_when_both_routers_have_one_tag(tmp_path: Path, new: str, main: str) -> None:
    modules = {"app/routers/totals.py": new, "app/main.py": main}

    assert _findings(tmp_path, modules) == ["app/routers/totals.py"]


@pytest.mark.parametrize(
    "main",
    [
        pytest.param(_main(_INVOICES, _include("TotalsRouter().build(settings)", ", tags=['totals']")), id="other-tag"),
        pytest.param(
            _main(*[_include(f"{name}Router().build(settings)", "") for name in ("Invoice", "Totals")]), id="no-tag"
        ),
        pytest.param(
            _main(*[_include(f"{name}Router().build(settings)", ", tags=[TAG]") for name in ("Invoice", "Totals")]),
            id="tag-not-written-out",
        ),
        pytest.param(
            _main(*[_include(f"{name}Router().build(settings)", ", **options") for name in ("Invoice", "Totals")]),
            id="unpacked-options",
        ),
        pytest.param(
            _main(
                _INVOICES,
                _include("TotalsRouter().build(settings)", f", tags={_TAGGED}, dependencies=[Security(signed_in)]"),
            ),
            id="other-dependencies",
        ),
        pytest.param(
            _main(_INVOICES, _include("TotalsRouter().build(settings)", f", tags={_TAGGED}, prefix='/internal'")),
            id="other-prefix",
        ),
        pytest.param(_main(_INVOICES, _TOTALS.replace("app.", "internal.")), id="other-application"),
        pytest.param(
            _main(_INVOICES) + _main(_TOTALS).replace("create_app", "create_internal_app"), id="other-function"
        ),
        pytest.param(_main(_INVOICES), id="never-registered"),
        pytest.param(_main(_INVOICES, _TOTALS, _TOTALS), id="registered-twice"),
        pytest.param(
            _main("built = TotalsRouter()", "built = other(built)", _INVOICES, _include("built.build(settings)")),
            id="variable-assigned-twice",
        ),
    ],
)
def test_ignores_an_unreadable_access_check_without_one_shared_tag(tmp_path: Path, main: str) -> None:
    assert _findings(tmp_path, {"app/routers/totals.py": _SWITCHED, "app/main.py": main}) == []


@pytest.mark.parametrize(
    ("existing", "new"),
    [
        pytest.param(_EXISTING, _router(_get("/totals", "customer")), id="readable-and-different-check"),
        pytest.param(_EXISTING, _router("get('/totals')"), id="no-access-check"),
        pytest.param(
            _EXISTING,
            _router(
                _get("/totals", "self.gate"), construction="APIRouter(prefix='/v1/invoices', include_in_schema=False)"
            ),
            id="hidden-from-the-docs",
        ),
        pytest.param(
            _EXISTING,
            _router(_get("/totals", "self.gate"), _get("/overdue", "self.gate")),
            id="two-routes",
        ),
        pytest.param(
            _router(
                _get("/"),
                _get("/all"),
                construction="APIRouter(prefix='/v1/invoices', dependencies=[Depends(self.enabled)])",
            ),
            _SWITCHED,
            id="existing-router-has-its-own-gate",
        ),
        pytest.param(
            _router(_get("/jobs"), _get("/jobs/all"), construction="APIRouter(prefix='/api/v1')"),
            _router(_get("/totals", "self.gate"), construction="APIRouter(prefix='/api/v1')"),
            id="only-the-version-is-shared",
        ),
    ],
)
def test_one_tag_is_not_enough(tmp_path: Path, existing: str, new: str) -> None:
    modules = {
        "app/routers/invoices.py": existing,
        "app/routers/totals.py": new,
        "app/main.py": _main(_INVOICES, _TOTALS),
    }

    assert _findings(tmp_path, modules) == []


_READS = _router(_get("/", "gate"), _get("/{invoice_id}", "gate"), head="gate = require('read')\n")


@pytest.mark.parametrize(
    ("existing", "new", "expected"),
    [
        pytest.param(
            _READS, _router(_get("/totals", "gate"), head="gate = require('totals')\n"), 1, id="same-function"
        ),
        pytest.param(_READS, _router(_get("/totals", "gate"), head="gate = customer()\n"), 0, id="another-function"),
        pytest.param(
            _READS,
            _router(
                "get('/totals', dependencies=[Security(gate), Depends(also)])",
                head="gate = require('totals')\nalso = customer()\n",
            ),
            0,
            id="one-more-function",
        ),
        pytest.param(_READS, _router(_get("/totals", "self.gate")), 1, id="new-check-from-self"),
        pytest.param(_READS, _router(_get("/totals", "customer(self.enabled)")), 1, id="switch-from-self"),
        pytest.param(
            _router(_get("/", "gate"), _get("/{invoice_id}", "self.gate"), head="gate = require('read')\n"),
            _router(_get("/totals", "gate"), head="gate = customer()\n"),
            1,
            id="existing-check-from-self",
        ),
        pytest.param(
            _READS,
            _router(_get("/totals", "gate"), head="gate = customer()\ngate = require('totals')\n"),
            1,
            id="assigned-twice",
        ),
        pytest.param(
            _READS,
            _router(_get("/totals", "gate"), head="def customer():\n    pass\n\n\ngate = customer()\n"),
            1,
            id="function-of-this-module",
        ),
        pytest.param(
            _READS, _router(_get("/totals", "gate"), head="gate = other()\nother = gate()\n"), 1, id="names-in-a-circle"
        ),
    ],
)
def test_one_tag_does_not_join_routes_whose_checks_are_known_to_differ(
    tmp_path: Path, existing: str, new: str, expected: int
) -> None:
    modules = {
        "app/routers/invoices.py": existing,
        "app/routers/totals.py": new,
        "app/main.py": _main(_INVOICES, _TOTALS),
    }

    assert len(_findings(tmp_path, modules)) == expected


def test_a_check_in_an_imported_annotation_of_the_existing_router_is_unknown(tmp_path: Path) -> None:
    alias = "from typing import Annotated\nfrom fastapi import Depends\nCustomer = Annotated[str, Depends(customer)]\n"
    modules = {
        "app/access.py": f"{_ACCESS}{alias}",
        "app/routers/invoices.py": _router(
            "get('/') -> user: Customer",
            "get('/{invoice_id}') -> user: Customer",
            head="from app.access import Customer\n",
        ),
        "app/routers/totals.py": _router(_get("/totals", "gate"), head="gate = customer()\n"),
        "app/main.py": _main(_INVOICES, _TOTALS),
    }

    assert _findings(tmp_path, modules) == ["app/routers/totals.py"]


def test_one_tag_covers_every_part_of_the_resource(tmp_path: Path) -> None:
    modules = {
        "app/routers/invoices.py": _router(_get("/{invoice_id}/lines"), _get("/{invoice_id}/lines/all")),
        "app/routers/totals.py": _router(_get("/{invoice_id}/totals", "self.gate")),
        "app/main.py": _main(_INVOICES, _TOTALS),
    }

    assert _findings(tmp_path, modules) == ["app/routers/totals.py"]


def test_reports_a_gate_that_both_routers_carry(tmp_path: Path) -> None:
    gated = "APIRouter(prefix='/v1/invoices', dependencies=[Depends(self.enabled)])"
    modules = {
        "app/routers/invoices.py": _router(_get("/"), _get("/all"), construction=gated),
        "app/routers/totals.py": _router(_get("/totals"), construction=gated),
        "app/main.py": _main(_INVOICES, _TOTALS),
    }

    assert _findings(tmp_path, modules) == ["app/routers/totals.py"]
