from pathlib import Path
import subprocess
import sys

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


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_fix_multiline_boolean_guard_before_assignment(newline: str) -> None:
    source = (
        "def select(a, b, check):\n"
        "    if (\n        a\n        or b\n    ):\n        return False\n"
        "    if (check(a) and check(b)) or check(\n        a, b\n    ):\n        return False\n"
        "    result = check(a, b)\n    return result\n"
    ).replace("\n", newline)
    expected = (
        "def select(a, b, check):\n"
        "    if (\n        a\n        or b\n        or (check(a) and check(b)) or check(\n"
        "            a, b\n        )\n    ):\n        return False\n"
        "    result = check(a, b)\n    return result\n"
    ).replace("\n", newline)
    path = Path("app/service.py")
    fixed = fix_source(path, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert MergeConvergingAdjacentGuards().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed


def test_fix_multiline_non_boolean_guard() -> None:
    source = _BASE.replace("if b:", "if (\n        b\n        and a\n    ):")
    expected = "def select(a, b):\n    if (\n        a\n        or (b\n            and a)\n    ):\n        return None\n    return a\n"
    path = Path("app/service.py")
    fixed = fix_source(path, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert MergeConvergingAdjacentGuards().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed


def test_fix_multiline_guard_returning_parameter() -> None:
    source = _BASE.replace("return None", "return a").replace("if b:", "if (\n        b\n        or a\n    ):")
    expected = (
        "def select(a, b):\n    if (\n        a\n        or b\n        or a\n    ):\n        return a\n    return a\n"
    )
    path = Path("app/service.py")
    fixed = fix_source(path, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert MergeConvergingAdjacentGuards().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed


def test_fix_preserves_frame_order_across_passes() -> None:
    source = (
        "def f(a, b, c, d, snapshot):\n"
        "    if a:\n        if c or d:\n            return False\n"
        "        z = 1\n        return tuple(snapshot())\n"
        "    if (w := b) is not None:\n"
        "        if c:\n            return False\n        if d:\n            return False\n"
        "        z = 1\n        return tuple(snapshot())\n    return None\n"
    )
    expected = source.replace(
        "        if c:\n            return False\n        if d:\n            return False\n",
        "        if (\n            c\n            or d\n        ):\n            return False\n",
    )
    path = Path("app/service.py")
    fixed = fix_source(path, source, rule_ids=_RULE_IDS)
    assert fixed == expected
    assert len(MergeConvergingAdjacentGuards().check(path, fixed)) == 1
    assert fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed


@pytest.mark.parametrize(
    ("source", "warning_count"),
    [
        (
            (
                "def count(c, d, record):\n"
                "    for x in (1, 2):\n"
                "        if x == 1:\n            if c or d:\n                return False\n"
                "            record()\n            continue\n"
                "        if x == 2:\n            if c:\n                return False\n"
                "            if d:\n                return False\n"
                "            record()\n            continue\n"
                "    return True\n"
            ),
            2,
        ),
        (
            (
                "def count(c, d, record):\n"
                "    if record() or record():\n        return False\n"
                "    if c:\n        return False\n    n = True\n    return n\n"
            ),
            1,
        ),
    ],
    ids=["distinct-outer-bodies", "same-line-conditions"],
)
def test_fix_preserves_warning_locations(source: str, warning_count: int, tmp_path: Path) -> None:
    path = Path("app/service.py")
    fixed = fix_source(path, source, rule_ids=_RULE_IDS)
    assert fixed != source
    assert fix_source(path, fixed, rule_ids=_RULE_IDS) == fixed
    script = tmp_path / "guard_warning_locations.py"
    script.write_text(
        f"{fixed}\nimport warnings\n"
        'def record():\n    warnings.warn("probe", stacklevel=2)\n    return False\n'
        "with warnings.catch_warnings(record=True) as seen:\n"
        '    warnings.simplefilter("default")\n'
        f"    count(False, False, record)\n    assert len(seen) == {warning_count}\n",
        encoding="utf-8",
    )
    completed = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, check=False, timeout=10)
    assert completed.returncode == 0, completed.stderr


def test_fix_other_rules_before_reconsidering_guard_order() -> None:
    source = _BASE + "\n\ndef send(publish):\n    options = {'ready': True}\n    publish(options)\n"
    expected = (
        "def select(a, b):\n    if a or b:\n        return None\n    return a\n"
        "\n\ndef send(publish):\n    publish({'ready': True})\n"
    )
    path = Path("app/service.py")
    rules = [*_RULE_IDS, "inline-single-use-local"]
    fixed = fix_source(path, source, rule_ids=rules)
    assert fixed == expected
    assert fix_source(path, fixed, rule_ids=rules) == fixed


@pytest.mark.parametrize(
    "expression",
    ["a" + ("\n        " + " + a" * 16) * 64, "a\n        " + "\n        ".join([".a" * 32] * 32)],
    ids=["addition-chain", "attribute-chain"],
)
def test_deep_guard_does_not_block_unrelated_fix(expression: str) -> None:
    source = (
        f"def f(a, b):\n    if (\n        {expression}\n    ):\n        return False\n"
        "    if b:\n        return False\n    x = 1\n    return x\n"
    )
    path = Path("app/service.py")
    assert fix_source(path, source, rule_ids=_RULE_IDS) == source
    mixed = source + "\n\ndef send(publish):\n    options = {'ready': True}\n    publish(options)\n"
    expected = source + "\n\ndef send(publish):\n    publish({'ready': True})\n"
    rules = [*_RULE_IDS, "inline-single-use-local"]
    fixed = fix_source(path, mixed, rule_ids=rules)
    assert fixed == expected
    assert fix_source(path, fixed, rule_ids=rules) == fixed


def test_deep_guard_preview_preserves_other_fixes() -> None:
    expression = "a" + ("\n            " + ".a" * 20) * 49 + ".a" * 6
    source = (
        f"def f(a, b):\n    if b:\n        if (\n            {expression}\n        ):\n            return False\n"
        "        if b:\n            return False\n        x = 1\n        return x\n"
        "    if a:\n        return 3\n    return 4\n"
    )
    path = Path("app/service.py")
    guard_only = fix_source(path, source, rule_ids=_RULE_IDS)
    assert fix_source(path, guard_only, rule_ids=_RULE_IDS) == guard_only
    assert guard_only == source or not MergeConvergingAdjacentGuards().check(path, guard_only)
    mixed = source + "\n\ndef send(publish):\n    options = {'ready': True}\n    publish(options)\n"
    expected_tail = "\n\ndef send(publish):\n    publish({'ready': True})\n"
    rules = [*_RULE_IDS, "inline-single-use-local"]
    fixed = fix_source(path, mixed, rule_ids=rules)
    assert fixed in {source + expected_tail, guard_only + expected_tail}
    assert fix_source(path, fixed, rule_ids=rules) == fixed


def test_ordinary_pass_preserves_recursion_budget(tmp_path: Path) -> None:
    expression = "a" + ("\n        " + ".a" * 20) * 16 + ".a" * 6
    source = (
        f"def f(a, b):\n    if (\n        {expression}\n    ):\n        return False\n"
        "    if b:\n        return False\n    for i in b:\n        a += i\n    return a\n"
        "\n\ndef send(publish):\n    options = {'ready': True}\n    publish(options)\n"
    )
    expected = source.replace("    options = {'ready': True}\n    publish(options)\n", "    publish({'ready': True})\n")
    script = tmp_path / "recursion_boundary.py"
    script.write_text(
        "from pathlib import Path\n"
        "from sarj_python_lint._autofix import fix_source\n"
        "def apply(source):\n    return fix_source(Path('app/service.py'), source)\n"
        "def check(source):\n    return apply(source)\n"
        f"assert check({source!r}) == {expected!r}\n"
        f"assert check({expected!r}) == {expected!r}\n",
        encoding="utf-8",
    )
    completed = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, check=False, timeout=10)
    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize(("final_member", "expected"), [("a", 1), ("b", 0)], ids=["identical", "different"])
def test_detector_compares_deep_exit_expressions(final_member: str, expected: int) -> None:
    expression = "a\n            " + "\n            ".join([".a" * 24] * 44)
    other = expression[:-1] + final_member
    source = (
        f"def f(a, b):\n    if a:\n        return (\n            {expression}\n        )\n"
        f"    if b:\n        return (\n            {other}\n        )\n    return None\n"
    )
    assert len(MergeConvergingAdjacentGuards().check(Path("app/service.py"), source)) == expected


@pytest.mark.parametrize(
    "source",
    [
        _BASE.replace("return None", "return True"),
        _BASE.replace("if b:", "if (b := a):"),
        _BASE.replace("if a:", "if a if b else b:"),
        "import warnings as diagnostics\n\n" + _BASE,
        "from warnings import warn as notify\n\n" + _BASE,
        "from inspect import currentframe as frame\n\n" + _BASE,
        "def f(a, b, work):\n    if a:\n        work()\n        return None\n    if b:\n        work()\n        return None\n    return a\n",
        _BASE.replace("if b:", 'if check("""first\nsecond"""):').replace("if a:", "if (\n        a\n    ):"),
        _BASE.replace("if b:", "if (\n        b \\\n        and a\n    ):"),
        _BASE.replace("if a:", "if (\n        a \\\n        or b\n    ):"),
        "def f(a, b):\n    if a:\n        return (z := 1)\n    if (w := b) in (\n        1,\n        2,\n    ):\n        return (z := 1)\n    z = 3\n    return list(locals())\n",
        "def f(a, b):\n    if a:\n        return z\n    if (w := b) in (\n        1,\n        2,\n    ):\n        return z\n    z = 3\n    return z\n",
        _BASE.replace("if b:", "if (\n        b\n        or a\n    ):").replace(
            "    return a\n", "    return list(locals())\n"
        ),
        "def f(a, b, c, work):\n    if a:\n        return \\\n\n    if (\n        b\n        or c\n    ):\n        return\n    work()\n",
        "def f(a, b, work):\n    if a:\n        return \\\n\n    if b:\n        return\n    work()\n",
        "def f(a, b, work):\n    if a:\n        return True \\\n\n    if b:\n        return True\n    result = work()\n    return result\n",
        "def f(a, b, work):\n    if a:\n        return\n    \\\n    if b:\n        return\n    work()\n",
        "def f(a, b, snapshot):\n    if a:\n        return z\n    if (w := b) is None:\n        return z\n    z = 3\n    return tuple(snapshot())\n",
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
        "warning-module",
        "warning-import",
        "frame-observer",
        "multi-statement-exit",
        "multiline-string",
        "explicit-continuation",
        "continuation-between-or-operands",
        "assignment-exit-local-order",
        "local-return-order",
        "visible-namespace-observation",
        "continued-return-before-multiline-guard",
        "continued-return-before-inline-guard",
        "continued-boolean-return-before-assignment",
        "continuation-between-guards",
        "inline-guard-local-order",
        "long-header",
        "boolean-limit",
        "preceding-comment",
    ],
)
def test_fix_abstains(source: str) -> None:
    assert fix_source(Path("app/service.py"), source, rule_ids=_RULE_IDS) == source
