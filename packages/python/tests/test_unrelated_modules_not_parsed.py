from collections.abc import Sequence
from pathlib import Path

import pytest

from sarj_python_lint.__main__ import check_source
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint.rule_base import ProjectRule, Rule
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit
from sarj_python_lint.rules.duplicate_module_helper import DuplicateModuleHelper
from sarj_python_lint.rules.no_copied_error_checks import NoCopiedErrorChecks
from sarj_python_lint.rules.no_copied_record_expression import NoCopiedRecordExpression
from sarj_python_lint.rules.no_copied_route_guard import NoCopiedRouteGuard
from sarj_python_lint.rules.no_unused_private_default import NoUnusedPrivateDefault
from sarj_python_lint.rules.prefer_existing_factory import PreferExistingFactory
from sarj_python_lint.rules.prefer_named_field_constraint_alias import PreferNamedFieldConstraintAlias
from sarj_python_lint.rules.prefer_named_union_alias import PreferNamedUnionAlias
from sarj_python_lint.rules.prefer_read_only_container_attribute import PreferReadOnlyContainerAttribute
from sarj_python_lint.rules.require_explicit_contract_implementation import RequireExplicitContractImplementation


_UNRELATED = (
    "from app.parts import Left, Middle, Right, Whole\n\n\n"
    "def build_whole_{number}(pool) -> Whole:\n"
    "    return Whole(left=Left(pool), middle=Middle(pool), right=Right(pool))\n\n\n"
    "def check_whole_{number}(whole: Whole) -> None:\n"
    "    if whole.left is None:\n"
    '        raise ValueError("The whole needs a left part")\n'
    "    if whole.right is None:\n"
    '        raise ValueError("The whole needs a right part")\n'
)
_PARTS = "class Left:\n    pass\n\n\nclass Middle:\n    pass\n\n\nclass Right:\n    pass\n\n\nclass Whole:\n    pass\n"
_FOCUS = (
    "def greeting(name: str) -> str:\n"
    "    if not name:\n"
    '        raise ValueError("A greeting needs a name to use")\n'
    '    return f"Hello, {name.strip()}"\n\n\n'
    "def farewell(name: str) -> str:\n"
    "    if not name:\n"
    '        raise ValueError("A farewell needs a name to use")\n'
    '    return f"Goodbye, {name.strip()}"\n'
)
_CLOCKS = (
    "from abc import ABC, abstractmethod\n\n\n"
    "class Clock(ABC):\n    @abstractmethod\n    def now(self) -> int: ...\n\n\n"
    "class SystemClock(Clock):\n    def now(self) -> int:\n        return 0\n\n\n"
    "class Report:\n    def __init__(self, clock: Clock) -> None:\n        self.clock = clock\n"
)
_ROUTES = (
    "from fastapi import APIRouter, Depends, HTTPException\n\nfrom app.stock import current_user, find\n\n"
    "router = APIRouter()\n\n\n"
    "def check_{name}(user: str = Depends(current_user)) -> str:\n"
    '    if not find(user):\n        raise HTTPException(404, "{name}")\n    return user\n\n\n'
    '@router.get("/{name}")\n'
    "def read_{name}(user: str = Depends(check_{name})) -> str:\n    return user\n"
)
_OTHERS = {
    "other_loans.py": (
        "from app.loans import Loan\n\n\ndef loan_end(loan: Loan) -> int:\n    return loan.paid_on or loan.closed_on\n"
    ),
    "other_parts.py": _UNRELATED.format(number=0),
    "other_reports.py": "from app import clocks\n\nREPORT = clocks.Report\nprint(vars(REPORT))\n",
    "other_types.py": (
        "from typing import TypeVar\n\nfrom app.parts import Left, Right\n\n"
        'Kind = TypeVar("Kind")\n\n\ndef first(kind: Left | Right | bytes) -> Left | Kind | None:\n    return None\n'
    ),
    "other_unions.py": (
        "from app.loans import Loan\nfrom app.parts import Left\n\n\n"
        "def second(kind: Loan | Left | bytes) -> Loan | int | None:\n    return None\n"
    ),
    "other_models.py": (
        "from pydantic import BaseModel, Field\n\nfrom app.loans import Loan\n\n\n"
        "class Shelf(BaseModel):\n    loans: list[Loan] = Field(min_length=9)\n"
    ),
    "other_routes.py": _ROUTES.format(name="stock"),
}


def _check_alone(path: Path, rules: Sequence[Rule]) -> ProjectIndexSet:
    source = path.read_text(encoding="utf-8")
    session = AnalysisSession()
    session.single_file_analysis = True
    project = ProjectIndexSet.build([path], {path: source}, facts=session.first_party, lazy_sources=True)
    session.project = project
    for rule in rules:
        rule.prepare_session(session)
        if isinstance(rule, ProjectRule):
            rule.prepare(project)
    check_source(rules, path, source, session=session)
    return project


def _was_parsed(unit: SourceUnit) -> bool:
    return unit.parsed_tree_if_loaded() is not None or "imports" in vars(unit)


def test_checking_one_module_does_not_parse_unrelated_modules(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "1"\n', encoding="utf-8")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "parts.py").write_text(_PARTS, encoding="utf-8")
    for number in range(8):
        (package / f"stock_sync_{number}.py").write_text(_UNRELATED.format(number=number), encoding="utf-8")
    focus = package / "greeting.py"
    focus.write_text(_FOCUS, encoding="utf-8")

    every_rule = [rule() for rule in DEFAULT_REGISTRY.values()]

    parsed = {unit.path.name: _was_parsed(unit) for unit in _check_alone(focus, every_rule).source_units}

    assert parsed == {"parts.py": False, "greeting.py": True} | {
        f"stock_sync_{number}.py": False for number in range(8)
    }


@pytest.mark.parametrize(
    ("rule", "focus"),
    [
        pytest.param(
            RequireExplicitContractImplementation,
            "from app.clocks import Report, SystemClock\n\n\n"
            "def daily() -> Report:\n    return Report(clock=SystemClock())\n",
            id="implementation-that-inherits-its-contract",
        ),
        pytest.param(
            NoCopiedRecordExpression,
            "from app.loans import Loan\n\n\ndef due(loan: Loan) -> int:\n    return loan.extended_to or loan.due_on\n",
            id="fields-that-no-other-module-names",
        ),
        pytest.param(
            PreferExistingFactory,
            "from app.parts import Basket, Left, Middle, Right\n\n\n"
            "def basket(pool) -> Basket:\n    return Basket(Left(pool), Middle(pool), Right(pool))\n",
            id="class-that-no-other-module-builds",
        ),
        pytest.param(
            NoCopiedRouteGuard,
            "from fastapi import APIRouter, Depends, HTTPException\n\nfrom app.stock import current_user\n\n"
            'router = APIRouter()\n\n\n@router.get("/orders")\n'
            "def orders(user: str = Depends(current_user)) -> str:\n    return user\n\n\n"
            'def missing() -> HTTPException:\n    return HTTPException(404, "No order")\n',
            id="route-without-a-check-to-share",
        ),
        pytest.param(
            PreferReadOnlyContainerAttribute,
            "class Shelf:\n    def __init__(self) -> None:\n        self._labels = ['a', 'b']\n\n"
            "    def first(self) -> str:\n        return self._labels[0]\n",
            id="class-that-no-other-module-names",
        ),
        pytest.param(
            PreferNamedUnionAlias,
            "from app.clocks import Report\nfrom app.loans import Loan\n\n\n"
            "def due(item: Loan | Report | int) -> str | bytes | bool:\n    return str(item)\n",
            id="union-of-types-that-no-other-module-names-together",
        ),
        pytest.param(
            PreferNamedFieldConstraintAlias,
            "from pydantic import BaseModel, Field\n\nfrom app.clocks import Report\nfrom app.loans import Loan\n\n\n"
            "class Desk(BaseModel):\n    loans: list[Loan] = Field(max_length=9)\n    report: Report = Field(strict=True)\n",
            id="constrained-types-that-no-other-module-names-together",
        ),
        pytest.param(
            NoCopiedErrorChecks,
            "def lend(loan) -> None:\n"
            '    raise ValueError("The whole needs a left part")\n'
            '    raise ValueError("A loan needs a desk that is open")\n',
            id="errors-that-no-other-module-raises",
        ),
        pytest.param(
            NoCopiedErrorChecks,
            "from app.loans import DeskError, LoanError\n\n\ndef lend(loan) -> None:\n    try:\n        loan.start()\n"
            "    except LoanError as error:\n        raise ValueError(error.reason) from error\n"
            "    except DeskError as error:\n        raise ValueError(error.reason) from error\n",
            id="errors-that-no-other-module-catches",
        ),
        pytest.param(
            DuplicateModuleHelper,
            "def refuse(loan) -> None:\n"
            '    if loan.left is None:\n        raise ValueError("The loan needs a left part")\n'
            '    if loan.right is None:\n        raise ValueError("The loan needs a right part")\n',
            id="helper-with-the-names-of-another-but-not-its-text",
        ),
        pytest.param(
            NoUnusedPrivateDefault,
            "def _end(loan, days=1):\n    return loan, days\n\n\nprint(_end('first', 2))\n",
            id="name-that-other-modules-only-have-inside-longer-names",
        ),
    ],
)
def test_one_rule_does_not_parse_modules_it_cannot_need(tmp_path: Path, rule: type[ProjectRule], focus: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "1"\n', encoding="utf-8")
    package = tmp_path / "app"
    package.mkdir()
    own = {
        "__init__.py": "",
        "clocks.py": _CLOCKS,
        "loans.py": "class Loan:\n    extended_to: int\n    due_on: int\n    paid_on: int\n    closed_on: int\n",
        "focus.py": focus,
    }
    for name, source in (own | _OTHERS).items():
        (package / name).write_text(source, encoding="utf-8")

    checked = _check_alone(package / "focus.py", [rule()])

    others = {unit.path.name: _was_parsed(unit) for unit in checked.source_units if unit.path.name in _OTHERS}
    assert others == dict.fromkeys(_OTHERS, False)
