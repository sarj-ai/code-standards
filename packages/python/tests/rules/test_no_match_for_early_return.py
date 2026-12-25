from dataclasses import replace
from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_match_for_early_return import NoMatchForEarlyReturn


_PATH = Path("orders.py")


def _function(body: str) -> str:
    return f"def describe(order: Order | Failed) -> str | Failed:\n{body}"


def _case(name: str, body: str, expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, _function(body), expected)


_FAILED = "        case Failed():\n            return order\n"
_CAPTURED = "        case Failed() as failure:\n            return failure\n"
_GOES_ON = "            pass\n    return order.name\n"
_USES_LOADED = "            pass\n    return loaded.name\n"

CASES = (
    _case(
        "binds-a-field-for-later",
        f"    match load(order):\n{_CAPTURED}        case Order(name=name):\n            pass\n    return name\n",
    ),
    _case(
        "binds-the-value-for-later",
        f"    match load(order):\n{_CAPTURED}        case Order() as loaded:\n            pass\n    return loaded.name\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "second-arm-branches",
        f"    match order:\n{_FAILED}        case Order():\n            if order.paid:\n                return 'paid'\n"
        "            return order.name\n",
        ExpectedOutcome.MATCH,
    ),
    _case("short-second-arm", f"    match order:\n{_FAILED}        case Order():\n            return order.name\n"),
    _case(
        "short-second-arm-with-a-step",
        f"    match order:\n{_FAILED}        case Order():\n            name = order.name\n            return name\n",
    ),
    _case(
        "short-second-arm-raises",
        f"    match order:\n{_FAILED}        case Order():\n            log(order)\n            raise Closed(order)\n",
    ),
    *(
        _case(
            f"second-arm-{name}",
            f"    match order:\n{_FAILED}        case Order():\n{block}            return order.name\n",
            ExpectedOutcome.MATCH,
        )
        for name, block in (
            ("loops", "            for line in order.lines:\n                log(line)\n"),
            ("waits", "            while order.open:\n                order.poll()\n"),
            ("tries", "            try:\n                log(order)\n            finally:\n                flush()\n"),
            ("opens", "            with order.lock:\n                log(order)\n"),
            ("matches", "            match order.state:\n                case _:\n                    log(order)\n"),
        )
    ),
    _case(
        "third-type-handled-after",
        f"    match order:\n{_FAILED}        case Order():\n            if order.paid:\n                return 'paid'\n"
        "            return order.name\n    raise TypeError(order)\n",
    ),
    _case(
        "value-never-read", f"    match order:\n{_FAILED}        case Order():\n            pass\n    return 'saved'\n"
    ),
    _case(
        "loaded-value-never-read",
        f"    match load(order):\n{_CAPTURED}        case Order():\n            pass\n    return order.name\n",
    ),
    _case(
        "bound-value-never-read",
        f"    match load(order):\n{_CAPTURED}        case Order() as loaded:\n            pass\n    return 'saved'\n",
    ),
    _case(
        "guarded-second-arm",
        f"    match order:\n{_FAILED}        case Order() if order.paid:\n{_GOES_ON}",
    ),
    _case(
        "selected-failure-by-position",
        f"    match order:\n        case Failed(True):\n            return order\n        case Order():\n{_GOES_ON}",
    ),
    _case("wildcard-second-arm", f"    match order:\n{_FAILED}        case _:\n{_GOES_ON}"),
    _case(
        "failure-arm-second",
        f"    match order:\n        case Order():\n            log(order)\n{_FAILED}    return order.name\n",
    ),
    _case(
        "three-arms",
        f"    match order:\n{_FAILED}        case Draft():\n            pass\n        case Order():\n{_GOES_ON}",
    ),
    _case(
        "guarded-arm",
        f"    match order:\n        case Failed() if order.final:\n            return order\n        case Order():\n{_GOES_ON}",
    ),
    _case(
        "selected-failure",
        f"    match order:\n        case Failed(final=True):\n            return order\n        case Order():\n{_GOES_ON}",
    ),
    _case("selected-order", f"    match order:\n{_FAILED}        case Order(state='paid'):\n{_GOES_ON}"),
    _case(
        "returns-a-field",
        f"    match order:\n        case Failed(reason=reason):\n            return reason\n        case Order():\n{_GOES_ON}",
    ),
    _case("returns-another-name", f"    match load(order):\n{_FAILED}        case Order():\n{_GOES_ON}"),
    _case(
        "work-before-return",
        "    match order:\n        case Failed():\n            log(order)\n            return order\n"
        f"        case Order():\n{_GOES_ON}",
    ),
    _case(
        "several-classes",
        f"    match order:\n        case Failed() | Missing():\n            return order\n        case Order():\n{_GOES_ON}",
    ),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoMatchForEarlyReturn().check(_PATH, case.source)
    assert [finding.severity for finding in findings] == (
        [Severity.WARNING] if case.expected is ExpectedOutcome.MATCH else []
    )


def test_documented_examples() -> None:
    verify_native_rule(NoMatchForEarlyReturn, analyze)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            "    match order:\n        case Failed():\n            return order\n        case Order():\n"
            '            if order.paid:\n                # Totals include tax.\n                return f"""Paid:\n'
            '    {order.total}"""\n\n            return order.name\n',
            "    if isinstance(order, Failed):\n        return order\n    if order.paid:\n        # Totals include tax.\n"
            '        return f"""Paid:\n    {order.total}"""\n\n    return order.name\n',
            id="string-lines-keep-their-text",
        ),
        pytest.param(
            "    match order:\n        case Failed() as failure:\n            return failure\n"
            "        case Order():\n            pass\n    return order.name\n",
            "    if isinstance(order, Failed):\n        return order\n    return order.name\n",
            id="empty-second-arm",
        ),
        pytest.param(
            f"    match order:\n{_FAILED}        case Order():\n            pass\n            log('''a\n"
            "                b''')\n    return order.name\n",
            "    if isinstance(order, Failed):\n        return order\n    pass\n    log('''a\n"
            "                b''')\n    return order.name\n",
            id="plain-string-and-work-after-pass",
        ),
    ],
)
def test_suggests_a_guard_clause(before: str, after: str) -> None:
    source = _function(before)
    (finding,) = NoMatchForEarlyReturn().check(_PATH, source)
    (fix,) = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == _function(after)
    assert NoMatchForEarlyReturn().check(_PATH, fixed) == []
    assert fix_source(_PATH, source, rule_ids=["no-match-for-early-return"]) == source


def test_reports_without_a_suggestion(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("call-subject", f"    match load(order):\n{_CAPTURED}        case Order() as loaded:\n{_USES_LOADED}"),
        ("second-arm-binds", f"    match order:\n{_CAPTURED}        case Order() as loaded:\n{_GOES_ON}"),
        ("body-on-the-case-line", f"    match order:\n{_CAPTURED}        case Order(): pass\n    return order.name\n"),
        ("comment-in-the-header", f"    match order:\n{_CAPTURED}        case Order():  # loaded\n{_GOES_ON}"),
        (
            "comment-on-pass",
            f"    match order:\n{_CAPTURED}        case Order():\n            pass  # paid later\n    return order.name\n",
        ),
        (
            "decorated-function-first",
            f"    match order:\n{_CAPTURED}        case Order():\n            @retried\n            def send(): log(order)\n",
        ),
        ("no-final-newline", f"    match order:\n{_CAPTURED}        case Order():\n            log(order)"),
    ]:
        with subtests.test(case):
            (finding,) = NoMatchForEarlyReturn().check(_PATH, _function(body))
            assert finding.fixes == ()
