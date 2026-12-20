from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.merge_converging_adjacent_guards import MergeConvergingAdjacentGuards


_BASE = "def select(a, b):\n    if a:\n        return None\n    if b:\n        return None\n    return a\n"
_CASES = (
    EvaluationCase("return", Language.PYTHON, _BASE, ExpectedOutcome.MATCH),
    EvaluationCase("raise", Language.PYTHON, _BASE.replace("return None", "raise ValueError"), ExpectedOutcome.MATCH),
    EvaluationCase(
        "loop-continue",
        Language.PYTHON,
        "for a, b in items:\n    if a:\n        continue\n    if b:\n        continue\n    use(a)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("different-exit", Language.PYTHON, _BASE.replace("return None\n    return", "return b\n    return")),
    EvaluationCase("non-exiting-body", Language.PYTHON, "if a:\n    count += 1\nif b:\n    count += 1\n"),
    EvaluationCase("elif-upstream", Language.PYTHON, _BASE.replace("    if b:", "    elif b:")),
    EvaluationCase("else-branch", Language.PYTHON, _BASE.replace("    return a\n", "    else:\n        return a\n")),
    EvaluationCase("intervening-statement", Language.PYTHON, _BASE.replace("    if b:", "    log(a)\n    if b:")),
    EvaluationCase(
        "comment", Language.PYTHON, _BASE.replace("    if b:", "    # Independent rollout guard.\n    if b:")
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BASE),
    EvaluationCase(
        "suppressed", Language.PYTHON, _BASE.replace("    if b:", "    if b:  # sarj-noqa: SARJ615 -- seam")
    ),
    EvaluationCase("malformed", Language.PYTHON, "if a:\n    return\nif ("),
)


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = MergeConvergingAdjacentGuards().check(Path("app/service.py"), case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)
    if findings:
        assert all(item.severity is Severity.ERROR for item in findings)


def test_three_guards_emit_one_finding() -> None:
    source = _BASE.replace("    return a\n", "    if a is b:\n        return None\n    return a\n")
    assert [
        (item.line, item.col) for item in MergeConvergingAdjacentGuards().check(Path("app/service.py"), source)
    ] == [(4, 5)]


def test_documented_examples() -> None:
    verify_native_rule(MergeConvergingAdjacentGuards, analyze)


_RULE_IDS = ["merge-converging-adjacent-guards"]


@pytest.mark.parametrize(
    ("source", "fixed"),
    [
        (_BASE, "def select(a, b):\n    if a or b:\n        return None\n    return a\n"),
        (
            _BASE.replace("\n    if b:", "\n\n    if b:"),
            "def select(a, b):\n    if a or b:\n        return None\n    return a\n",
        ),
        (
            _BASE.replace("    return a\n", "    if a is b:\n        return None\n    return a\n"),
            "def select(a, b):\n    if a or b or a is b:\n        return None\n    return a\n",
        ),
        (
            "for a, b in items:\n    if a and b:\n        continue\n    if (not b):\n        continue\n    use(a)\n",
            "for a, b in items:\n    if (a and b) or not b:\n        continue\n    use(a)\n",
        ),
    ],
    ids=["pair", "blank-line", "run", "loop"],
)
def test_fix_joins_conditions_in_order(source: str, fixed: str) -> None:
    path = Path("app/service.py")
    assert fix_source(path, source, rule_ids=_RULE_IDS) == fixed
    assert MergeConvergingAdjacentGuards().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_fix_wraps_long_header_without_reordering_conditions(newline: str) -> None:
    first = "first_condition_with_a_long_name(a) and second_condition_with_a_long_name(b)"
    second = "(result := third_condition_with_a_long_name(a, b)) is None"
    source = _BASE.replace("if a:", f"if {first}:").replace("if b:", f"if {second}:")
    expected = (
        f"def select(a, b):\n    if (\n        ({first})\n        or {second}\n    ):\n"
        "        return None\n    return a\n"
    ).replace("\n", newline)
    path = Path("app/service.py")
    fixed = fix_source(path, source.replace("\n", newline), rule_ids=_RULE_IDS)
    assert fixed == expected
    assert MergeConvergingAdjacentGuards().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize(
    "source",
    [
        _BASE.replace("return None", "return True"),
        _BASE.replace("if b:", "if (b := a):"),
        _BASE.replace("if a:", "if a if b else b:"),
        _BASE.replace("if b:", "if (\n        b\n        and a\n    ):"),
        _BASE.replace("if b:", f"if {'b' * 95}:"),
        _BASE.replace("if a:", "if first_long_condition or second_long_condition or third_long_condition:").replace(
            "if b:", "if fourth_long_condition or fifth_long_condition or sixth_long_condition:"
        ),
        _BASE.replace(
            "if a:",
            "# Existing rationale.\n    if first_condition_with_a_long_name and second_condition_with_a_long_name:",
        ).replace("if b:", "if third_condition_with_a_long_name:"),
    ],
    ids=[
        "boolean-return",
        "assignment-expression",
        "conditional-expression",
        "multiline",
        "long-header",
        "boolean-limit",
        "preceding-comment",
    ],
)
def test_fix_abstains(source: str) -> None:
    assert fix_source(Path("app/service.py"), source, rule_ids=_RULE_IDS) == source
