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


def test_reports_texts_that_are_spelled_differently(tmp_path: Path) -> None:
    start = (
        "def start(desk, loan):\n"
        '    raise ValueError("The desk isn\'t open for \\"new\\" loans\\nTry again")\n'
        '    raise ValueError("Café loans need a reader’s card")\n'
    )
    renew = (
        "def renew(desk, loan):\n"
        "    raise ValueError(\n        'The desk isn\\'t open '\n        'for \"new\" loans\\x0aTry again'\n    )\n"
        "    raise ValueError('Cafe\\u0301 loans need ' 'a reader\\u2019s card')\n"
    )

    found = _findings(tmp_path, {"app/loans.py": start, "app/renewals.py": renew})

    assert sorted(finding.path.name for finding in found) == ["loans.py", "renewals.py"]


def test_reports_every_one_of_many_copies(tmp_path: Path) -> None:
    modules = {f"app/loans_{number}.py": _IMPORTS + _START for number in range(7)}

    assert sorted(f"app/{finding.path.name}" for finding in _findings(tmp_path, modules)) == sorted(modules)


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


_ROUTE_IMPORTS = """\
from contextlib import contextmanager
from http import HTTPStatus

from app.errors import DeskError, LoanError
from app.http import Refusal


"""
_BORROW = """\
async def borrow(book, loans):
    try:
        return await loans.start(book)
    except LoanError as error:
        raise Refusal(HTTPStatus.CONFLICT, str(error)) from error
    except DeskError:
        raise Refusal(HTTPStatus.LOCKED) from None
"""
_EXTEND = """\
async def extend(loan, loans):
    try:
        found = await loans.get(loan)
        await found.extend()
    except KeyError as missing:
        raise Refusal(HTTPStatus.NOT_FOUND) from missing
    except DeskError:
        raise Refusal(HTTPStatus.LOCKED) from None
    except LoanError as refused:
        raise Refusal(HTTPStatus.CONFLICT, str(refused)) from refused
"""
_MANAGER = """\
@contextmanager
def loan_errors():
    try:
        yield
    except LoanError as error:
        raise Refusal(HTTPStatus.CONFLICT, str(error)) from error
    except DeskError:
        raise Refusal(HTTPStatus.LOCKED) from None
"""


def _routes(root: Path, *functions: str) -> list[Diagnostic]:
    return _findings(root, {"app/routes.py": _ROUTE_IMPORTS + "\n\n".join(functions)})


def test_reports_equal_except_blocks_in_one_module(tmp_path: Path) -> None:
    borrow, extend = _routes(tmp_path, _BORROW, _EXTEND)

    assert "`borrow` and `extend` in `app.routes` have the same `except` blocks" in borrow.message
    assert "`extend` and `borrow` in `app.routes` have the same `except` blocks" in extend.message


@pytest.mark.parametrize(
    "extend",
    [
        pytest.param(
            _EXTEND.replace("except LoanError", "except Refused").replace(
                "except DeskError", "except app.errors.DeskError"
            ),
            id="other-spelling-of-the-import",
        ),
        pytest.param(
            "class Loans:\n    " + _EXTEND.replace("(loan,", "(self, loan,").replace("\n", "\n    ").rstrip() + "\n",
            id="method",
        ),
        pytest.param(
            "def build(router):\n    @router.post('/loans')\n    " + _EXTEND.replace("\n", "\n    ").rstrip() + "\n",
            id="nested-route",
        ),
    ],
)
def test_reports_equal_except_blocks_in_two_modules(tmp_path: Path, extend: str) -> None:
    imports = _ROUTE_IMPORTS + "import app.errors\nfrom app.errors import LoanError as Refused\n\n\n"

    first, second = _findings(tmp_path, {"app/loans.py": _ROUTE_IMPORTS + _BORROW, "app/renewals.py": imports + extend})

    assert {first.path.name, second.path.name} == {"loans.py", "renewals.py"}


@pytest.mark.parametrize("path", ["app/routes.py", "app/shared.py"])
def test_names_the_context_manager_that_exists(tmp_path: Path, path: str) -> None:
    files = {"app/routes.py": _ROUTE_IMPORTS + _BORROW + "\n\n" + _EXTEND}
    files[path] = files.get(path, _ROUTE_IMPORTS) + "\n\n" + _MANAGER

    borrow, extend = _findings(tmp_path, files)

    advice = (
        f"repeats the `except` blocks of `loan_errors` in `{path.removesuffix('.py').replace('/', '.')}`; run its work"
    )
    assert f"`borrow` {advice}" in borrow.message
    assert f"`extend` {advice}" in extend.message


@pytest.mark.parametrize(
    "extend",
    [
        pytest.param(_EXTEND.replace("except DeskError", "except ValueError"), id="one-equal-block"),
        pytest.param(_EXTEND.replace("LOCKED", "CONFLICT"), id="another-answer"),
        pytest.param(
            _EXTEND.replace(
                "        raise Refusal(HTTPStatus.LOCKED", "        log(loan)\n        raise Refusal(HTTPStatus.LOCKED"
            ),
            id="another-step",
        ),
        pytest.param(_EXTEND.replace("raise Refusal(HTTPStatus.LOCKED) from None", "return None"), id="no-new-error"),
        pytest.param(_EXTEND.replace("async def", "def").replace("await ", ""), id="ordinary-function"),
        pytest.param(_EXTEND.replace("(loan, loans)", "(loan, loans, Refusal)"), id="parameter-hides-the-import"),
        pytest.param(
            _EXTEND.replace("    try:", "    from app.other import DeskError\n\n    try:"),
            id="local-import-hides-the-import",
        ),
        pytest.param(
            _EXTEND.replace("    except LoanError", "    try:\n        await loans.log(loan)\n    except LoanError"),
            id="split-over-two-tries",
        ),
    ],
)
def test_accepts_other_except_blocks(tmp_path: Path, extend: str) -> None:
    assert _routes(tmp_path, _BORROW, extend) == []


@pytest.mark.parametrize(
    "detail",
    [
        pytest.param("self.desk", id="self"),
        pytest.param("found", id="local-variable"),
        pytest.param("unknown", id="unknown-name"),
    ],
)
def test_ignores_blocks_that_need_the_function(tmp_path: Path, detail: str) -> None:
    source = _BORROW.replace("(book,", "(self, book,").replace("return ", "found = ")
    needs = source.replace("(HTTPStatus.LOCKED)", f"(HTTPStatus.LOCKED, {detail})")

    assert len(_routes(tmp_path, source, source.replace("def borrow", "def renew"))) == 2
    assert _routes(tmp_path, needs, needs.replace("def borrow", "def renew")) == []


@pytest.mark.parametrize("step", ["return None", "yield book", "continue", "break"])
def test_ignores_blocks_that_can_leave_without_raising(tmp_path: Path, step: str) -> None:
    source = """\
def borrow(books, loans):
    for book in books:
        try:
            loans.start(book)
        except LoanError as error:
            if error.args:
                print(error)
            raise Refusal(HTTPStatus.CONFLICT, str(error)) from error
        except DeskError:
            raise Refusal(HTTPStatus.LOCKED) from None
"""
    leaves = source.replace("print(error)", step)

    assert len(_routes(tmp_path, source, source.replace("def borrow", "def renew"))) == 2
    assert _routes(tmp_path, leaves, leaves.replace("def borrow", "def renew")) == []


def test_a_parameter_can_be_passed_to_the_shared_blocks(tmp_path: Path) -> None:
    source = _BORROW.replace("(HTTPStatus.LOCKED)", "(HTTPStatus.LOCKED, book)")

    assert len(_routes(tmp_path, source, source.replace("def borrow", "def renew"))) == 2


def test_an_ordinary_function_cannot_use_an_asynchronous_manager(tmp_path: Path) -> None:
    manager = _MANAGER.replace("@contextmanager\ndef", "@asynccontextmanager\nasync def")
    imports = _ROUTE_IMPORTS.replace("contextmanager", "asynccontextmanager")
    ordinary = _BORROW.replace("async def", "def").replace("await ", "")

    assert _findings(tmp_path, {"app/routes.py": "\n\n".join((imports + manager, ordinary))}) == []
    assert len(_findings(tmp_path, {"app/routes.py": "\n\n".join((imports + manager, _BORROW))})) == 1


def test_two_context_managers_are_reported(tmp_path: Path) -> None:
    assert len(_routes(tmp_path, _MANAGER, _MANAGER.replace("def loan_errors", "def desk_errors"))) == 2


def test_a_function_is_reported_once(tmp_path: Path) -> None:
    blocks = _BORROW.replace("str(error)", '"This loan has already ended"').replace(
        "HTTPStatus.LOCKED", 'HTTPStatus.LOCKED, "This desk is closed today"'
    )

    loans, renewals = _findings(tmp_path, {f"app/{name}.py": _ROUTE_IMPORTS + blocks for name in ("loans", "renewals")})

    assert all("raises the same errors" in finding.message for finding in (loans, renewals))
