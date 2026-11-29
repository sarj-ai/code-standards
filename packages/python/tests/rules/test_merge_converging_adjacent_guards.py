from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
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


def test_three_guards_emit_one_finding() -> None:
    source = _BASE.replace("    return a\n", "    if a is b:\n        return None\n    return a\n")
    assert [
        (item.line, item.col) for item in MergeConvergingAdjacentGuards().check(Path("app/service.py"), source)
    ] == [(4, 5)]


def test_documented_examples() -> None:
    verify_native_rule(MergeConvergingAdjacentGuards, analyze)
