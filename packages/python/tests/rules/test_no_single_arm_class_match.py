from dataclasses import replace
from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_single_arm_class_match import NoSingleArmClassMatch


_PATH = Path("dispatcher.py")


def _function(body: str) -> str:
    return f"def handle(value: object) -> None:\n{body}"


def _case(name: str, body: str, expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, _function(body), expected)


CASES = (
    _case(
        "plain-class-with-wildcard-pass",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:\n            pass\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "plain-class-single-arm-no-wildcard",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n",
    ),
    _case(
        "class-or-with-wildcard-pass",
        "    match value:\n        case FunctionTool() | RawFunctionTool():\n            use(value)\n        case _:\n            pass\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "guarded-class-with-wildcard-pass",
        "    match value:\n        case FallbackAdapter() if value.ready:\n            wire(value)\n        case _:\n            pass\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "walrus-subject-with-wildcard-pass",
        "    match tts := get_tts():\n        case FallbackAdapter():\n            wire(tts)\n        case _:\n            pass\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "two-class-arms-second-pass",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case DirectAdapter():\n            pass\n",
    ),
    _case(
        "wildcard-runs-code",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:\n            fallback(value)\n",
    ),
    _case(
        "wildcard-pass-then-code",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:\n            pass\n            fallback(value)\n",
    ),
    _case(
        "wildcard-has-guard",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _ if flag:\n            pass\n",
    ),
    _case(
        "wildcard-binds-name",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case other:\n            pass\n",
    ),
    _case(
        "class-with-as-capture",
        "    match value:\n        case FallbackAdapter() as adapter:\n            wire(adapter)\n        case _:\n            pass\n",
    ),
    _case(
        "class-with-keyword-subpattern",
        "    match value:\n        case ChatMessage(role='assistant'):\n            use(value)\n        case _:\n            pass\n",
    ),
    _case(
        "class-with-positional-subpattern",
        "    match value:\n        case Wrapper(inner):\n            use(inner)\n        case _:\n            pass\n",
    ),
    _case(
        "or-with-none-singleton",
        "    match value:\n        case FallbackAdapter() | None:\n            use(value)\n        case _:\n            pass\n",
    ),
    _case(
        "or-with-subpattern",
        "    match value:\n        case FunctionTool() | RawFunctionTool(name='x'):\n            use(value)\n        case _:\n            pass\n",
    ),
    _case(
        "or-with-positional-subpattern",
        "    match value:\n        case FunctionTool() | Wrapper(_):\n            use(value)\n        case _:\n            pass\n",
    ),
    _case(
        "mapping-pattern",
        "    match value:\n        case {'key': found}:\n            use(found)\n        case _:\n            pass\n",
    ),
    _case(
        "literal-value-pattern",
        "    match value:\n        case 'ready':\n            use(value)\n        case _:\n            pass\n",
    ),
    _case(
        "three-arms",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case DirectAdapter():\n            skip(value)\n        case _:\n            pass\n",
    ),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoSingleArmClassMatch().check(_PATH, case.source)
    assert [finding.severity for finding in findings] == (
        [Severity.WARNING] if case.expected is ExpectedOutcome.MATCH else []
    )


def test_documented_examples() -> None:
    verify_native_rule(NoSingleArmClassMatch, analyze)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:\n            pass\n",
            "    if isinstance(value, FallbackAdapter):\n        wire(value)\n",
            id="simple-name-wildcard-pass",
        ),
        pytest.param(
            "    match value.adapter:\n        case FallbackAdapter():\n            wire(value.adapter)\n        case _:\n            pass\n",
            "    if isinstance(value.adapter, FallbackAdapter):\n        wire(value.adapter)\n",
            id="attribute-chain",
        ),
        pytest.param(
            "    match value:\n        case FunctionTool() | RawFunctionTool():\n            use(value)\n        case _:\n            pass\n",
            "    if isinstance(value, FunctionTool | RawFunctionTool):\n        use(value)\n",
            id="class-or-union",
        ),
        pytest.param(
            "    match value:\n        case FallbackAdapter() if value.a or value.b:\n            wire(value)\n        case _:\n            pass\n",
            "    if isinstance(value, FallbackAdapter) and (value.a or value.b):\n        wire(value)\n",
            id="or-guard-parenthesized",
        ),
        pytest.param(
            "    match value:\n        case FallbackAdapter() if lambda: True:\n            wire(value)\n        case _:\n            pass\n",
            "    if isinstance(value, FallbackAdapter) and (lambda: True):\n        wire(value)\n",
            id="lambda-guard-parenthesized",
        ),
        pytest.param(
            "    match value:\n        case FallbackAdapter() if (ready := check(value)):\n            wire(ready)\n        case _:\n            pass\n",
            "    if isinstance(value, FallbackAdapter) and (ready := check(value)):\n        wire(ready)\n",
            id="named-expr-guard-single-parens",
        ),
        pytest.param(
            "    match value:\n        case (\n            FallbackAdapter()\n        ):\n            wire(value)\n        case _:\n            pass\n",
            "    if isinstance(value, FallbackAdapter):\n        wire(value)\n",
            id="multiline-case-pattern-dedented",
        ),
        pytest.param(
            "    match greeting := 'مرحبا café':\n        case (\n            str()\n        ):\n            wire(greeting)\n        case _:\n            pass\n",
            "    greeting = 'مرحبا café'\n    if isinstance(greeting, str):\n        wire(greeting)\n",
            id="non-ascii-walrus-multiline-case",
        ),
        pytest.param(
            "    match tts := get_tts():\n        case FallbackAdapter():\n            wire(tts)\n        case _:\n            pass\n",
            "    tts = get_tts()\n    if isinstance(tts, FallbackAdapter):\n        wire(tts)\n",
            id="walrus-subject-split",
        ),
        pytest.param(
            '    match value:\n        case FallbackAdapter():\n            log("""line1\n    line2""")\n            # Keep inner comment\n\n            wire(value)\n        case _:\n            pass\n',
            '    if isinstance(value, FallbackAdapter):\n        log("""line1\n    line2""")\n        # Keep inner comment\n\n        wire(value)\n',
            id="multiline-string-and-inner-comment-preserved",
        ),
    ],
)
def test_suggests_isinstance_if(before: str, after: str) -> None:
    source = _function(before)
    (finding,) = NoSingleArmClassMatch().check(_PATH, source)
    (fix,) = finding.fixes
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == _function(after)
    assert NoSingleArmClassMatch().check(_PATH, fixed) == []


def test_reports_without_a_suggestion(subtests: pytest.Subtests) -> None:
    for case, body in [
        (
            "call-subject",
            "    match get_adapter():\n        case FallbackAdapter():\n            use()\n        case _:\n            pass\n",
        ),
        (
            "body-on-case-line",
            "    match value:\n        case FallbackAdapter(): wire(value)\n        case _:\n            pass\n",
        ),
        (
            "comment-on-case",
            "    match value:\n        case FallbackAdapter():  # check\n            wire(value)\n        case _:\n            pass\n",
        ),
        (
            "comment-before-body",
            "    match value:\n        case FallbackAdapter():\n            # leading comment\n            wire(value)\n        case _:\n            pass\n",
        ),
        (
            "comment-on-wildcard",
            "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:  # ignored\n            pass\n",
        ),
        (
            "comment-on-pass",
            "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:\n            pass  # noop\n",
        ),
        (
            "decorated-function-first",
            "    match value:\n        case FallbackAdapter():\n            @wrap\n            def inner(): ...\n        case _:\n            pass\n",
        ),
        (
            "trailing-backslash-in-body",
            "    match value:\n        case FallbackAdapter():\n            x = value \\\n\n        case _:\n            pass\n",
        ),
        (
            "multiline-guard-inline-body",
            "    match value:\n        case FallbackAdapter() if (\n            value.ready\n        ): wire(value)\n        case _:\n            pass\n",
        ),
        (
            "no-final-newline",
            "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:\n            pass",
        ),
    ]:
        with subtests.test(case):
            (finding,) = NoSingleArmClassMatch().check(_PATH, _function(body))
            assert finding.fixes == ()


def _suggested(source: str) -> str:
    (finding,) = NoSingleArmClassMatch().check(_PATH, source)
    return apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE) for fix in finding.fixes])


def test_copies_the_guard_as_written() -> None:
    source = _function(
        "    match value:\n        case FallbackAdapter() if value.kind != 'a' and value.n > 0x10:\n            wire(value)\n        case _:\n            pass\n"
    )

    assert "if isinstance(value, FallbackAdapter) and value.kind != 'a' and value.n > 0x10:\n" in _suggested(source)


@pytest.mark.parametrize("guard", ["yield 1", "yield call(1)", "yield (1, 2)", "yield from call(1)"])
def test_keeps_yield_guards_in_parentheses(guard: str) -> None:
    source = _function(
        f"    match value:\n        case FallbackAdapter() if ({guard}):\n            wire(value)\n        case _:\n            pass\n"
    )

    assert f"FallbackAdapter) and ({guard}):\n" in _suggested(source)


def test_chained_walrus_subjects_have_no_edit() -> None:
    chained = _function(
        "    match (first := (second := value)):\n        case FallbackAdapter():\n            wire(first, second)\n        case _:\n            pass\n"
    )

    assert _suggested(chained) == chained
