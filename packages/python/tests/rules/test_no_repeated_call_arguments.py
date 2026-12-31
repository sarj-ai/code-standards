from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_repeated_call_arguments import NoRepeatedCallArguments


_CALL = "Receipt(loan.id, reader.email, due=loan.due_on, branch=reader.branch.name)"


def _functions(first: str = _CALL, second: str = _CALL, *, parameters: str = "loan, reader") -> str:
    return (
        f"def renew(loan, reader):\n    return {first}\n\n\n"
        f"async def close({parameters}):\n    await loan.close()\n    return {second}\n"
    )


def _methods(first: str, second: str, *, between: str = "") -> str:
    return (
        f"class Desk(Base):\n    def renew(self, loan):\n        return {first}\n\n{between}"
        f"    def close(self, loan):\n        return {second}\n"
    )


def _findings(root: Path, source: str, name: str = "app/loans.py") -> list[Diagnostic]:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return analyze([NoRepeatedCallArguments.id], [path])


def test_documented_examples() -> None:
    verify_native_rule(NoRepeatedCallArguments, analyze)


_OWN = "Receipt(loan.id, loan.due_on, self.branch, self.clock.now())"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_functions(), id="functions"),
        pytest.param(_methods(_OWN, _OWN), id="methods-of-one-class"),
        pytest.param(
            _functions(f"send({_CALL}, retry=True)", f"[{_CALL}]"),
            id="inside-different-expressions",
        ),
        pytest.param(
            f"def renew(loan, reader):\n    def send():\n        return {_CALL}\n    return send\n\n\n"
            f"def close(loan, reader):\n    return {_CALL}\n",
            id="nested-function",
        ),
        pytest.param(
            _functions(
                *["Receipt(str(loan.id), [reader.email], loan.fee + 1, f'{reader.name}', None)"] * 2,
            ),
            id="computed-values",
        ),
        pytest.param(
            _functions().replace("(loan, reader)", "(loan: Loan, reader: Reader)"),
            id="same-annotations",
        ),
        pytest.param(_functions(parameters="loan: Loan, reader"), id="one-annotation"),
        pytest.param(
            _functions(
                *["Receipt(loan.id, loan.fee, loan.due_on, loan.branch, reader)"] * 2, parameters="loan, reader: Reader"
            ).replace("renew(loan, reader)", "renew(loan, reader: Reader | None)"),
            id="passed-on-with-another-annotation",
        ),
    ],
)
def test_the_second_function_to_make_the_call_is_reported(tmp_path: Path, source: str) -> None:
    found = _findings(tmp_path, source)

    assert len(found) == 1
    assert "`close` repeats the whole `Receipt(...)` call that `renew` makes" in found[0].message
    assert "the same 4 values" in found[0].message


_LONG = (
    "Notice(kind, sorted(loan.titles.names()), due=sorted(loan.dates.names()), "
    "late=[fee for fee in loan.fees if fee.open])"
)
_AT_THE_LIMIT = "Notice(loan.id, reader.email, str(loan.desk.name) if reader else None)"


@pytest.mark.parametrize("call", [pytest.param(_LONG, id="long"), pytest.param(_AT_THE_LIMIT, id="at-the-limit")])
def test_three_long_values_are_enough(tmp_path: Path, call: str) -> None:
    found = _findings(tmp_path, _functions(call, call))

    assert len(found) == 1
    assert "`close` repeats the whole `Notice(...)` call that `renew` makes" in found[0].message
    assert "the same 3 values" in found[0].message


def test_an_outer_call_is_reported_without_the_calls_inside_it(tmp_path: Path) -> None:
    outer = f"send({_CALL}, loan.desk, reader.phone, loan.language)"

    found = _findings(tmp_path, _functions(outer, outer))

    assert [diagnostic.message.split("`")[3] for diagnostic in found] == ["send(...)"]


def test_every_later_function_is_reported_once(tmp_path: Path) -> None:
    source = "\n\n".join(f"def {name}(loan, reader):\n    {_CALL}\n    return {_CALL}\n" for name in ("a", "b", "c"))

    assert [diagnostic.message.split("`")[1] for diagnostic in _findings(tmp_path, source)] == ["b", "c"]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_functions(second=_CALL.replace("loan.due_on", "loan.paid_on")), id="one-value-differs"),
        pytest.param(_functions(second=_CALL.replace("due=", "paid=")), id="one-keyword-differs"),
        pytest.param(_functions(second=_CALL.replace("Receipt", "Notice")), id="another-callee"),
        pytest.param(
            _functions(*["Receipt(loan.id, reader.email, loan.due_on, branch)"] * 2), id="three-values-and-a-name"
        ),
        pytest.param(
            _functions(*["Receipt(loan.id, reader.email, loan.due_on, Kind.PAID, 1, 'x')"] * 2),
            id="three-values-and-constants",
        ),
        pytest.param(_functions(*[_AT_THE_LIMIT.replace(".desk", "")] * 2), id="three-values-one-part-short"),
        pytest.param(
            _functions(_LONG, _LONG.replace("fee.open", "fee.late")), id="three-long-values-with-a-difference-inside"
        ),
        pytest.param(
            _functions(*["show(sorted(loan.titles.names()), [fee for fee in loan.fees if fee.open], 'x')"] * 2),
            id="two-long-values",
        ),
        pytest.param(
            _functions(*["log.info('x', kind=loan.kind.value, id=str(loan.id), desk=str(loan.desk_id))"] * 2),
            id="three-short-values",
        ),
        pytest.param(_functions(*["Receipt(loan.id, loan.id, loan.id, loan.id)"] * 2), id="one-value-four-times"),
        pytest.param(_functions(*["Receipt(Kind.A, Size.B, Tone.C, Unit.D)"] * 2), id="constants-only"),
        pytest.param(_functions(*["Receipt(*loan.ids, loan.a, loan.b, reader.a, reader.b)"] * 2), id="star-arguments"),
        pytest.param(
            f"def close(loan, reader):\n    if loan.late:\n        return {_CALL}\n    return {_CALL}\n",
            id="one-function",
        ),
        pytest.param(
            _functions(parameters="loan: Rental, reader").replace("renew(loan,", "renew(loan: Loan,"),
            id="another-annotation",
        ),
        pytest.param(_methods(_OWN, _OWN, between="class Shelf(Base):\n"), id="self-of-two-classes"),
        pytest.param(
            _methods(
                *["super().receive(loan.id, loan.due_on, loan.fee, loan.desk)"] * 2, between="class Shelf(Base):\n"
            ),
            id="super-of-two-classes",
        ),
        pytest.param(
            "@route(loan.a, loan.b, loan.c, loan.d)\ndef renew(loan):\n    pass\n\n\n"
            "@route(loan.a, loan.b, loan.c, loan.d)\ndef close(loan):\n    pass\n",
            id="decorators",
        ),
        pytest.param(f"RENEWED = {_CALL}\nCLOSED = {_CALL}\n", id="module-level"),
    ],
)
def test_near_misses_are_not_reported(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, source) == []


@pytest.mark.parametrize("name", ["tests/test_loans.py", "scripts/loans.py", "app/generated/loans.py"])
def test_tests_scripts_and_generated_files_are_not_checked(tmp_path: Path, name: str) -> None:
    assert _findings(tmp_path, _functions(), name) == []


def test_a_finding_can_be_suppressed(tmp_path: Path) -> None:
    marked = _functions().removesuffix("\n") + "  # sarj-noqa: SARJ843 -- the two receipts will differ next month\n"

    assert _findings(tmp_path, marked) == []
