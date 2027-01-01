from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_copied_record_expression import NoCopiedRecordExpression


_ENDS_ON = "loan.extended_to or loan.due_on"
_FILES = {
    "pyproject.toml": '[project]\nname = "library"\nversion = "1"\n',
    "app/__init__.py": "",
    "app/clock.py": "OPENED = 1\nCLOSED = 2\n",
    "app/loans.py": "class Loan:\n    due_on: int\n    extended_to: int | None\n    copies: int\n\n\n"
    "class LongLoan(Loan): ...\n\n\nclass Hold:\n    due_on: int\n    extended_to: int | None\n",
}


def _function(
    value: str = _ENDS_ON, *, parameters: str = "loan: Loan", before: str = "pass", name: str = "ends"
) -> str:
    return f"def {name}({parameters}):\n    {before}\n    return {value}\n\n\n"


def _module(*functions: str, imports: str = "from app.loans import Hold, Loan, LongLoan") -> str:
    return f"{imports}\n\n\n{''.join(functions or (_function(),))}"


def _findings(root: Path, modules: dict[str, str]) -> list[str]:
    paths: list[Path] = []
    for name, source in {**_FILES, **modules}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    found = analyze([NoCopiedRecordExpression.id], [path for path in paths if path.suffix == ".py"])
    assert all((item.code, item.severity) == ("SARJ844", Severity.WARNING) for item in found)
    return sorted(item.path.relative_to(root).as_posix() for item in found)


def _with_two_copies(third: str) -> dict[str, str]:
    return {"app/fines.py": _module(), "app/notices.py": _module(), "app/shelf.py": third}


_ALL = ["app/fines.py", "app/notices.py", "app/shelf.py"]


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedRecordExpression, analyze)


@pytest.mark.parametrize(
    "third",
    [
        pytest.param(_module(), id="same-text"),
        pytest.param(_module(_function("item.extended_to or item.due_on", parameters="item: Loan")), id="other-name"),
        pytest.param(_module(_function(parameters="self, *, loan: Loan | None = None")), id="optional-keyword"),
        pytest.param(_module(_function(parameters="loan: None | Loan")), id="none-first"),
        pytest.param(_module(_function(f"show(({_ENDS_ON}) + days)", parameters="loan: Loan, days: int")), id="inside"),
        pytest.param(_module(_function().replace("def ", "async def ")), id="async"),
        pytest.param(
            _module(_function(parameters="loan: loans.Loan"), imports="import app.loans as loans"),
            id="qualified-annotation",
        ),
        pytest.param(_module(imports="from app import Loan"), id="re-exported-class"),
    ],
)
def test_reports_every_place(tmp_path: Path, third: str) -> None:
    modules = _with_two_copies(third)
    if "from app import Loan" in third:
        modules["app/__init__.py"] = "from app.loans import Loan\n"

    assert _findings(tmp_path, modules) == _ALL


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("loan.due_on <= loan.extended_to", id="comparison"),
        pytest.param("loan.due_on if loan.extended_to is None else loan.extended_to", id="conditional"),
        pytest.param("loan.due_on - loan.copies", id="arithmetic"),
        pytest.param("not loan.copies and not loan.extended_to", id="negated"),
        pytest.param("loan.copies == OPENED and loan.due_on", id="imported-constant"),
    ],
)
def test_reports_other_operators(tmp_path: Path, value: str) -> None:
    source = _module(_function(value), imports="from app.clock import OPENED\nfrom app.loans import Loan")

    assert _findings(tmp_path, _with_two_copies(source) | {"app/fines.py": source, "app/notices.py": source}) == _ALL


@pytest.mark.parametrize(
    "third",
    [
        pytest.param(_module(_function("loan.due_on or loan.extended_to")), id="other-order"),
        pytest.param(_module(_function("loan.extended_to and loan.due_on")), id="other-operator"),
        pytest.param(_module(_function(parameters="loan: Hold")), id="other-class"),
        pytest.param(_module(_function(parameters="loan: LongLoan")), id="subclass"),
        pytest.param(_module(_function(parameters="loan")), id="no-annotation"),
        pytest.param(_module(_function(parameters="loan: Loan | Hold")), id="union"),
        pytest.param(_module(_function(parameters="loan: list[Loan]")), id="container"),
        pytest.param(_module(_function(before="loan = renew(loan)")), id="assigned-again"),
        pytest.param(_module(_function(before="for loan in loan.renewals: pass")), id="loop-variable"),
        pytest.param(_module(_function(f"[{_ENDS_ON} for loan in loan.renewals]")), id="comprehension-variable"),
        pytest.param(_module(_function(f"lambda loan: {_ENDS_ON}")), id="lambda-parameter"),
        pytest.param(_module(imports="from other.loans import Loan"), id="class-of-another-project"),
        pytest.param(_module(_function(before=f"def inner(loan):\n        return {_ENDS_ON}", value="1")), id="nested"),
        pytest.param(_module(_function("loan.ends_on")), id="property"),
    ],
)
def test_does_not_count_a_place_that_may_differ(tmp_path: Path, third: str) -> None:
    assert _findings(tmp_path, _with_two_copies(third)) == []


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("loan.due_on", id="one-field"),
        pytest.param("loan.due_on or loan.due_on", id="one-field-twice"),
        pytest.param("loan.due_on or 0", id="default"),
        pytest.param("loan.extended_to or other.due_on", id="second-parameter"),
        pytest.param("loan.extended_to or today", id="local-name"),
        pytest.param("loan.extended_to or min(loan.due_on, 1)", id="call"),
        pytest.param("(loan.extended_to, loan.due_on)", id="tuple"),
    ],
)
def test_ignores_an_expression_that_is_not_only_about_the_record(tmp_path: Path, value: str) -> None:
    source = _module(_function(value, parameters="loan: Loan, other: Loan", before="today = 1"))

    assert _findings(tmp_path, dict.fromkeys(_ALL, source)) == []


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("if loan.extended_to is None or loan.due_on is None: return", id="missing-values"),
        pytest.param("if not (loan.extended_to and loan.due_on): return", id="empty-values"),
        pytest.param("while loan.copies > 1 and (loan.extended_to or not loan.due_on): pass", id="nested"),
        pytest.param("assert loan.extended_to is not None and loan.due_on", id="assertion"),
        pytest.param("show(renew(loan) if loan.extended_to and loan.due_on else 2)", id="conditional-value"),
        pytest.param("show(day for day in days() if loan.extended_to and loan.due_on)", id="filter"),
    ],
)
def test_ignores_a_condition_that_proves_that_fields_are_set(tmp_path: Path, statement: str) -> None:
    source = _module(_function("1", before=statement))

    assert _findings(tmp_path, dict.fromkeys(_ALL, source)) == []


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("if loan.extended_to == loan.due_on: return", id="two-fields"),
        pytest.param("if loan.copies > 1 and loan.extended_to == loan.due_on: return", id="part-of-a-condition"),
        pytest.param("show(loan.extended_to is None and loan.due_on is None)", id="answer-as-a-value"),
        pytest.param(f"if ({_ENDS_ON}) > 3: return", id="value-inside-a-condition"),
    ],
)
def test_reports_a_condition_that_a_property_can_replace(tmp_path: Path, statement: str) -> None:
    source = _module(_function("1", before=statement))

    assert _findings(tmp_path, dict.fromkeys(_ALL, source)) == _ALL


def test_compares_imported_names_by_their_import(tmp_path: Path) -> None:
    value = "loan.copies == STATE and loan.due_on"
    opened = _module(_function(value), imports="from app.clock import OPENED as STATE\nfrom app.loans import Loan")
    closed = opened.replace("OPENED", "CLOSED")

    assert _findings(tmp_path, {"app/fines.py": opened, "app/notices.py": opened, "app/shelf.py": closed}) == []


@pytest.mark.parametrize(
    "function",
    [
        pytest.param(_function("loan.copies == OPENED and loan.due_on", before="OPENED = 4"), id="local-variable"),
        pytest.param(
            _function("loan.copies == OPENED and loan.due_on", parameters="loan: Loan, OPENED"), id="parameter"
        ),
    ],
)
def test_ignores_a_local_name_that_hides_an_import(tmp_path: Path, function: str) -> None:
    source = _module(function, imports="from app.clock import OPENED\nfrom app.loans import Loan")

    assert _findings(tmp_path, dict.fromkeys(_ALL, source)) == []


def test_needs_three_places_in_two_modules(tmp_path: Path) -> None:
    twice = _module(_function(), _function(name="again"))

    assert _findings(tmp_path / "two", {"app/fines.py": _module(), "app/notices.py": _module()}) == []
    assert _findings(tmp_path / "one", {"app/fines.py": twice + _function(name="third")}) == []
    assert _findings(tmp_path / "three", {"app/fines.py": twice, "app/notices.py": _module()}) == [
        "app/fines.py",
        "app/fines.py",
        "app/notices.py",
    ]


def test_reports_the_outer_expression_once(tmp_path: Path) -> None:
    source = _module(_function(f"({_ENDS_ON}) > loan.copies"))

    assert _findings(tmp_path, dict.fromkeys(_ALL, source)) == _ALL


@pytest.mark.parametrize(
    ("path", "source"),
    [
        pytest.param("tests/test_shelf.py", _module(), id="test"),
        pytest.param("scripts/shelf.py", _module(), id="script"),
        pytest.param("app/shelf.py", f"# Code generated by a tool. DO NOT EDIT.\n{_module()}", id="generated"),
    ],
)
def test_does_not_count_code_that_is_not_the_application(tmp_path: Path, path: str, source: str) -> None:
    assert _findings(tmp_path, {"app/fines.py": _module(), "app/notices.py": _module(), path: source}) == []


def test_a_suppressed_place_still_counts_for_the_others(tmp_path: Path) -> None:
    suppressed = _module().replace(_ENDS_ON, f"{_ENDS_ON}  # sarj-noqa: SARJ844 -- the shelf keeps its own date.")

    assert _findings(tmp_path, _with_two_copies(suppressed)) == ["app/fines.py", "app/notices.py"]


_OWNER = "class Loan:\n    due_on: int\n    extended_to: int | None\n    copies: int\n\n"
_PROPERTY = "    @property\n    def ends_on(self):\n        return self.extended_to or self.due_on\n\n"


def _loans(*members: str) -> str:
    return _OWNER + "".join(members or (_PROPERTY,))


def _method(body: str = "self.extended_to or self.due_on", *, receiver: str = "self", decorator: str = "") -> str:
    return f"    {decorator or '# own'}\n    def show({receiver}):\n        return {body}\n\n"


def test_reports_one_place_when_the_class_has_the_property(tmp_path: Path) -> None:
    modules = {"app/loans.py": _loans(), "app/fines.py": _module(imports="from app.loans import Loan")}

    assert _findings(tmp_path, modules) == ["app/fines.py"]


@pytest.mark.parametrize(
    ("loans", "fines", "expected"),
    [
        pytest.param(_loans(), _module(imports="from loans import Loan"), "read that property.", id="public"),
        pytest.param(
            _loans(_PROPERTY.replace("ends_on", "_ends_on")),
            _module(imports="from loans import Loan"),
            "give that property a public name and read it.",
            id="private",
        ),
        pytest.param(
            _loans(_PROPERTY.replace("ends_on", "_ends_on"), _method(receiver="self: Loan")),
            "",
            "read that property.",
            id="private-in-its-class",
        ),
    ],
)
def test_says_how_to_read_the_property(tmp_path: Path, loans: str, fines: str, expected: str) -> None:
    paths = [tmp_path / name for name in ("pyproject.toml", "loans.py", "fines.py")]
    for path, source in zip(paths, (_FILES["pyproject.toml"], loans, fines), strict=True):
        path.write_text(source, encoding="utf-8")

    [found] = analyze([NoCopiedRecordExpression.id], paths[1:])

    assert "ends_on` already combines `due_on` and `extended_to`" in found.message
    assert found.message.endswith(expected)


@pytest.mark.parametrize(
    "loans",
    [
        pytest.param(_loans(_PROPERTY, _method()), id="method"),
        pytest.param(_loans(_method(), _PROPERTY), id="method-before-the-property"),
        pytest.param(_loans(_PROPERTY, _method("days(this.extended_to or this.due_on)", receiver="this")), id="this"),
        pytest.param(
            _loans(_PROPERTY.replace("ends_on(self):", 'ends_on(self):\n        """End."""')) + _method(),
            id="docstring",
        ),
    ],
)
def test_reports_a_method_that_repeats_a_property_of_its_class(tmp_path: Path, loans: str) -> None:
    assert _findings(tmp_path, {"app/loans.py": loans}) == ["app/loans.py"]


@pytest.mark.parametrize(
    "loans",
    [
        pytest.param(_loans(), id="property-itself"),
        pytest.param(_loans(_PROPERTY.replace("(self)", "(self: Loan)")), id="property-with-its-class-as-annotation"),
        pytest.param(_loans(_PROPERTY, _PROPERTY.replace("ends_on", "back_by")), id="second-name-for-the-property"),
        pytest.param(_loans(_PROPERTY.replace("property", "cached_property"), _method()), id="cached-property"),
        pytest.param(_loans(_PROPERTY.replace("@property", "@final"), _method()), id="plain-method"),
        pytest.param(
            _loans(_PROPERTY.replace("        return", "        self.read()\n        return"), _method()),
            id="does-more-than-return",
        ),
        pytest.param(_loans(_PROPERTY, _method("self.due_on or self.extended_to")), id="other-order"),
        pytest.param(_loans(_PROPERTY, _method("self.due_on")), id="one-field"),
        pytest.param(_loans(_PROPERTY, _method("self.ends_on")), id="reads-the-property"),
        pytest.param(
            _loans(
                _PROPERTY, _method("other.extended_to or other.due_on", receiver="other", decorator="@staticmethod")
            ),
            id="static-method",
        ),
        pytest.param(
            _loans(_PROPERTY, _method("cls.extended_to or cls.due_on", receiver="cls", decorator="@classmethod")),
            id="class-method",
        ),
        pytest.param(_loans() + "\nclass Renewal(Loan):\n" + _method(), id="subclass"),
        pytest.param(_loans() + "\nclass Shelf:\n" + _method(), id="other-class"),
        pytest.param(_loans(_PROPERTY, _method("1 if self.extended_to and self.due_on else 2")), id="condition"),
    ],
)
def test_ignores_a_method_that_does_not_repeat_the_property(tmp_path: Path, loans: str) -> None:
    assert _findings(tmp_path, {"app/loans.py": loans}) == []


def test_a_suppressed_copy_of_the_property_stays_silent(tmp_path: Path) -> None:
    kept = _method("self.extended_to or self.due_on  # sarj-noqa: SARJ844 -- subclasses override the property.")

    assert _findings(tmp_path, {"app/loans.py": _loans(_PROPERTY, kept)}) == []
