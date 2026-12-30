from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_constant_route_dependency import NoConstantRouteDependency


_ACCESS = """\
def require_member():
    raise PermissionError


def require_staff():
    raise PermissionError


def member_check(branch):
    return require_member


ALIAS = require_member
"""
_ROUTER = """\
from fastapi import APIRouter, Depends, Security


class LoanRouter{bases}:
    def __init__(self, loans, {parameter}):
        self.loans = loans
        {assignment}

    def build(self):
        router = APIRouter({options})
        {statement}

        @router.get("/loans")
        async def list_loans():
            return await self.loans.list()

        return router
"""
_MAIN = """\
from app.access import member_check, require_member, require_staff
from app.routers.loans import LoanRouter


def create_app(loans, branch):
    {before}
    return LoanRouter({arguments}).build()
"""


def _router(
    *,
    parameter: str = "check",
    assignment: str = "self.check = check",
    options: str = "dependencies=[Depends(self.check)]",
    statement: str = "pass",
    bases: str = "",
) -> str:
    return _ROUTER.format(parameter=parameter, assignment=assignment, options=options, statement=statement, bases=bases)


def _main(arguments: str = "loans, require_member", before: str = "pass") -> str:
    return _MAIN.format(arguments=arguments, before=before)


def _findings(root: Path, modules: dict[str, str]) -> list[str]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\nversion = "1"\n',
        "app/__init__.py": "",
        "app/access.py": _ACCESS,
        "app/main.py": _main(),
        "app/routers/__init__.py": "",
        "app/routers/loans.py": _router(),
        **modules,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return [
        f"{item.path.relative_to(root).as_posix()}: {item.message}"
        for item in analyze([NoConstantRouteDependency.id], paths)
    ]


def test_documented_examples() -> None:
    verify_native_rule(NoConstantRouteDependency, analyze)


@pytest.mark.parametrize(
    "modules",
    [
        pytest.param({}, id="positional"),
        pytest.param({"app/main.py": _main("loans, check=require_member")}, id="keyword"),
        pytest.param(
            {
                "app/routers/loans.py": _router(parameter="*, check: Callable[..., None]"),
                "app/main.py": _main("loans, check=require_member"),
            },
            id="keyword-only",
        ),
        pytest.param(
            {"app/routers/loans.py": _router(options="", statement="guards = [Security(self.check)]")}, id="security"
        ),
        pytest.param(
            {
                "app/routers/loans.py": _router(
                    options="", statement="def allowed(who: Annotated[str, Depends(dependency=self.check)]): ..."
                )
            },
            id="annotated-parameter",
        ),
        pytest.param(
            {"app/routers/loans.py": _router(assignment="self.guards = [Depends(check)]", options="")},
            id="used-in-the-constructor",
        ),
        pytest.param(
            {
                "app/main.py": "from app import access\nfrom app.routers import loans as module\n"
                "from app.routers.loans import LoanRouter\n\nrouter = LoanRouter(module, access.require_member)\n"
            },
            id="function-of-an-imported-module",
        ),
        pytest.param(
            {
                "app/main.py": "import app.routers.loans as loans\nfrom app.access import require_member\n\n"
                "router = loans.LoanRouter(1, require_member)\n"
            },
            id="class-of-an-imported-module",
        ),
        pytest.param(
            {"tests/test_loans.py": _main().replace("create_app", "test_loans")}, id="a-test-passes-the-same-function"
        ),
        pytest.param(
            {
                "app/setup.py": "from app.routers.loans import LoanRouter\n\n\n"
                "def register(app, router: LoanRouter | None) -> list[LoanRouter]: ...\n"
            },
            id="annotated-elsewhere",
        ),
        pytest.param(
            {
                "app/other.py": "from app.main import create_app\n\n\nclass LoanRouter:\n    pass\n\n\nplain = [LoanRouter]\n"
            },
            id="another-class-with-the-name",
        ),
    ],
)
def test_reports_a_dependency_that_never_changes(tmp_path: Path, modules: dict[str, str]) -> None:
    assert _findings(tmp_path, modules) == [
        (
            "app/routers/loans.py: Every construction of `LoanRouter` passes `require_member` for `check`; "
            "import it from `app.access` and remove the parameter."
        )
    ]


@pytest.mark.parametrize(
    "modules",
    [
        pytest.param({"app/main.py": _main("loans, member_check(branch)")}, id="built-check"),
        pytest.param({"app/main.py": _main("loans, check", before="check = member_check(branch)")}, id="local-value"),
        pytest.param(
            {"app/main.py": _main(before="require_member = member_check(branch)")}, id="imported-name-bound-again"
        ),
        pytest.param({"app/main.py": _main("loans, lambda: None")}, id="lambda"),
        pytest.param({"app/main.py": _main("*loans")}, id="unpacked-arguments"),
        pytest.param({"app/main.py": _main("loans, **branch")}, id="unpacked-keywords"),
        pytest.param(
            {
                "app/main.py": "from app.access import ALIAS\nfrom app.routers.loans import LoanRouter\n\nLoanRouter(1, ALIAS)\n"
            },
            id="not-a-function",
        ),
        pytest.param(
            {
                "app/main.py": "from vendor import require_member\nfrom app.routers.loans import LoanRouter\n\n"
                "LoanRouter(1, require_member)\n"
            },
            id="function-from-another-package",
        ),
        pytest.param(
            {
                "app/main.py": "from app.routers.loans import LoanRouter\n\n\ndef check(): ...\n\n\nLoanRouter(1, check)\n"
            },
            id="function-of-the-calling-module",
        ),
        pytest.param({"app/staff.py": _main("loans, require_staff")}, id="two-functions"),
        pytest.param(
            {"tests/test_loans.py": _main("loans, lambda: None").replace("create_app", "test_loans")},
            id="a-test-passes-another",
        ),
        pytest.param({"app/main.py": "", "tests/test_loans.py": _main()}, id="only-tests-create-it"),
        pytest.param({"app/main.py": ""}, id="never-created"),
        pytest.param(
            {"app/routers/loans.py": _router(parameter="check=None"), "app/staff.py": _main("loans")},
            id="argument-left-out",
        ),
        pytest.param({"app/routers/loans.py": _router(statement="self.check()")}, id="also-called"),
        pytest.param(
            {"app/routers/loans.py": _router(assignment="self.check = check; self.name = check.__name__")},
            id="also-read-in-the-constructor",
        ),
        pytest.param({"app/routers/loans.py": _router(options="")}, id="stored-and-not-injected"),
        pytest.param(
            {"app/routers/loans.py": _router(options="dependencies=[Depends(self.loans.check)]")},
            id="method-of-a-store",
        ),
        pytest.param(
            {
                "app/routers/loans.py": _router().replace(
                    "from fastapi import APIRouter, Depends", "from other import Depends"
                )
            },
            id="another-depends",
        ),
        pytest.param({"app/routers/loans.py": _router(bases="(Base)")}, id="base-class"),
        pytest.param(
            {"app/staff.py": "from app.routers.loans import LoanRouter\n\n\nclass Staff(LoanRouter): ...\n"},
            id="subclass",
        ),
        pytest.param(
            {"app/staff.py": "from app.routers.loans import LoanRouter\n\nROUTERS = [LoanRouter]\n"},
            id="class-as-a-value",
        ),
        pytest.param(
            {"app/staff.py": "from app.routers.loans import LoanRouter as Loans\n\nLoans(1, 2)\n"}, id="renamed-import"
        ),
        pytest.param(
            {
                "app/staff.py": "def create():\n    from app.routers.loans import LoanRouter\n\n    return LoanRouter(1, 2)\n"
            },
            id="import-inside-a-function",
        ),
        pytest.param({"app/access.py": f"from app.routers.loans import LoanRouter\n\n\n{_ACCESS}"}, id="import-cycle"),
    ],
)
def test_accepts_other_dependencies(tmp_path: Path, modules: dict[str, str]) -> None:
    assert _findings(tmp_path, modules) == []


def test_reports_each_parameter_once(tmp_path: Path) -> None:
    modules = {
        "app/routers/loans.py": _router(
            parameter="check, staff",
            assignment="self.check = check; self.staff = staff",
            options="dependencies=[Depends(self.check), Depends(self.staff)]",
        ),
        "app/main.py": _main("loans, require_member, staff=require_staff"),
    }

    findings = _findings(tmp_path, modules)

    assert [finding.partition("; ")[0] for finding in findings] == [
        "app/routers/loans.py: Every construction of `LoanRouter` passes `require_member` for `check`",
        "app/routers/loans.py: Every construction of `LoanRouter` passes `require_staff` for `staff`",
    ]


def test_stays_silent_when_suppressed(tmp_path: Path) -> None:
    modules = {
        "app/routers/loans.py": _router().replace(
            "def __init__(self, loans, check):", "def __init__(self, loans, check):  # sarj-noqa: SARJ842 -- public API"
        )
    }

    assert _findings(tmp_path, modules) == []
