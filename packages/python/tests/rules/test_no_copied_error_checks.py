from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_copied_error_checks import NoCopiedErrorChecks


_IMPORTS = "from http import HTTPStatus\n\nfrom app.errors import LoanError\n\n\n"
_START = """\
def start(settings):
    if not settings.desk:
        raise LoanError("A loan needs a desk", HTTPStatus.CONFLICT)
    if settings.days < 1:
        msg = f"A loan of {settings.days} days is too short"
        raise LoanError(msg)
"""
_RENEW = """\
async def renew(plan, loan):
    if plan.desk is None:
        msg = "A loan needs a desk"
        raise LoanError(msg, HTTPStatus.CONFLICT)
    try:
        loan.extend(plan.days)
    except ValueError as error:
        raise LoanError(f"A loan of {plan.days} days is too short") from error
"""


def _findings(root: Path, modules: dict[str, str]) -> list[Diagnostic]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\nversion = "1"\n',
        "app/__init__.py": "",
        "app/errors.py": "class LoanError(Exception):\n    pass\n",
        **modules,
    }
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return analyze([NoCopiedErrorChecks.id], [root / name for name in files])


def _pair(root: Path, renew: str, *, path: str = "app/renewals.py") -> list[Diagnostic]:
    return _findings(root, {"app/loans.py": _IMPORTS + _START, path: renew})


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedErrorChecks, analyze)


@pytest.mark.parametrize(
    "renew",
    [
        pytest.param(_IMPORTS + _RENEW, id="other-conditions-and-variables"),
        pytest.param(
            (_IMPORTS + _RENEW)
            .replace("import LoanError", "import LoanError as Refused")
            .replace("raise LoanError", "raise Refused"),
            id="renamed-import",
        ),
        pytest.param(
            (_IMPORTS + _RENEW)
            .replace("from app.errors import LoanError", "import app.errors")
            .replace("raise LoanError", "raise app.errors.LoanError"),
            id="dotted-import",
        ),
        pytest.param(_IMPORTS + "class Renewals:\n    " + _RENEW.replace("\n", "\n    ").rstrip() + "\n", id="method"),
        pytest.param(
            _IMPORTS + _RENEW + '    if loan.lost:\n        raise LoanError("This loan is already lost")\n',
            id="one-check-more",
        ),
    ],
)
def test_reports_both_copies(tmp_path: Path, renew: str) -> None:
    first, second = sorted(_pair(tmp_path, renew), key=lambda finding: finding.path.name)

    assert (first.path.name, second.path.name) == ("loans.py", "renewals.py")
    assert "`start` raises the same errors as `renew` in `app.renewals`" in first.message
    assert "`renew` raises the same errors as `start` in `app.loans`" in second.message


@pytest.mark.parametrize(
    "renew",
    [
        pytest.param(_IMPORTS + _RENEW.replace("needs a desk", "must have a desk"), id="one-shared-error"),
        pytest.param(_IMPORTS.replace("app.errors", "app.audit") + _RENEW, id="another-class-with-the-same-name"),
        pytest.param(_IMPORTS + _RENEW.replace("CONFLICT", "NOT_FOUND"), id="another-status"),
        pytest.param(
            _IMPORTS + _RENEW.replace('msg = "A loan needs a desk"', "msg = plan.refusal"), id="text-from-elsewhere"
        ),
        pytest.param(
            _IMPORTS + "def renew(plan):\n"
            '    raise LoanError("A loan needs a desk", HTTPStatus.CONFLICT)\n\n\n'
            "def extend(plan):\n"
            '    raise LoanError(f"A loan of {plan.days} days is too short")\n',
            id="split-over-two-functions",
        ),
    ],
)
def test_accepts_other_errors(tmp_path: Path, renew: str) -> None:
    assert _pair(tmp_path, renew) == []


def test_short_texts_do_not_count(tmp_path: Path) -> None:
    source = 'def {name}(store):\n    raise ValueError("Loan not found")\n    raise ValueError("Reader not found")\n'

    assert _findings(tmp_path, {f"app/{name}.py": source.format(name=name) for name in ("loans", "renewals")}) == []


def test_argument_checks_count_once(tmp_path: Path) -> None:
    source = (
        "def {name}(loan_id, desk_id):\n"
        "    if not loan_id:\n"
        '        raise ValueError(f"Expected a value for loan_id but got {{loan_id!r}}")\n'
        "    if not desk_id:\n"
        '        raise ValueError(f"Expected a value for desk_id but got {{desk_id!r}}")\n'
    )

    assert _findings(tmp_path, {f"app/{name}.py": source.format(name=name) for name in ("loans", "renewals")}) == []


def test_functions_of_one_module_are_not_compared(tmp_path: Path) -> None:
    assert _findings(tmp_path, {"app/loans.py": _IMPORTS + _START + "\n\n" + _RENEW}) == []


def test_unlinked_packages_are_not_compared(tmp_path: Path) -> None:
    modules = {
        "pyproject.toml": '[tool.uv.workspace]\nmembers = ["desk", "van"]\n',
        "desk/pyproject.toml": '[project]\nname = "desk"\nversion = "1"\ndependencies = []\n',
        "desk/desk/__init__.py": "",
        "desk/desk/loans.py": _START.replace("LoanError", "ValueError").replace(", HTTPStatus.CONFLICT", ""),
        "van/pyproject.toml": '[project]\nname = "van"\nversion = "1"\ndependencies = []\n',
        "van/van/__init__.py": "",
        "van/van/loans.py": _START.replace("LoanError", "ValueError").replace(", HTTPStatus.CONFLICT", ""),
    }
    assert _findings(tmp_path, modules) == []

    modules["van/pyproject.toml"] = modules["van/pyproject.toml"].replace("[]", '["desk"]')
    assert len(_findings(tmp_path, modules)) == 2


@pytest.mark.parametrize("path", ["tests/test_renewals.py", "app/migrations/renewals.py", "scripts/renewals.py"])
def test_ignores_code_that_does_not_ship(tmp_path: Path, path: str) -> None:
    assert _pair(tmp_path, _IMPORTS + _RENEW, path=path) == []


def test_can_be_suppressed(tmp_path: Path) -> None:
    renew = _RENEW.replace("loan):\n", "loan):  # sarj-noqa: SARJ845 -- Renewals get their own rules in May.\n")

    [finding] = _pair(tmp_path, _IMPORTS + renew)

    assert finding.path.name == "loans.py"
