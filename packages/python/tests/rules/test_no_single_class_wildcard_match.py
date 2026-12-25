from dataclasses import replace
from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_single_class_wildcard_match import NoSingleClassWildcardMatch
from sarj_python_lint.rules.prefer_match_type_dispatch import PreferMatchTypeDispatch


_PATH = Path("dispatcher.py")


def _function(body: str) -> str:
    return f"def handle(value: object) -> object:\n{body}"


def _case(name: str, body: str, expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, _function(body), expected)


CASES = (
    _case(
        "terminating-return-with-wildcard",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            return 'default'\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "guarded-terminating-with-wildcard",
        "    match value:\n        case FallbackAdapter() if value.ready:\n            return value.name\n        case _:\n            return 'default'\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "class-or-terminating-raise-with-wildcard",
        "    match value:\n        case TimeoutError() | ValueError():\n            raise\n        case _:\n            raise RuntimeError from value\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "walrus-subject-terminating-with-wildcard",
        "    match tts := get_tts():\n        case FallbackAdapter():\n            return tts.name\n        case _:\n            return None\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "pass-class-arm-with-wildcard",
        "    match value:\n        case FallbackAdapter():\n            pass\n        case _:\n            return None\n",
        ExpectedOutcome.MATCH,
    ),
    _case(
        "wildcard-pass-owned-by-sarj808",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            pass\n",
    ),
    _case(
        "single-arm-no-wildcard-owned-by-sarj808",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n",
    ),
    _case(
        "non-terminating-first-arm-with-wildcard",
        "    match value:\n        case FallbackAdapter():\n            wire(value)\n        case _:\n            fallback(value)\n",
    ),
    _case(
        "terminating-with-assert-never-wildcard",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            assert_never(value)\n",
    ),
    _case(
        "terminating-with-qualified-assert-never-wildcard",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            typing.assert_never(value)\n",
    ),
    EvaluationCase(
        "terminating-with-aliased-assert-never-wildcard",
        Language.PYTHON,
        "from typing import assert_never as never\n\n"
        + _function(
            "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            never(value)\n"
        ),
        ExpectedOutcome.NO_MATCH,
    ),
    EvaluationCase(
        "nested-function-assert-never-in-wildcard",
        Language.PYTHON,
        "from typing import Never, assert_never\n\n"
        + _function(
            "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            def fail(item: Never) -> None:\n                assert_never(item)\n            return fail\n"
        ),
        ExpectedOutcome.MATCH,
    ),
    _case(
        "wildcard-starts-with-same-subject-isinstance",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            if isinstance(value, DirectAdapter):\n                return 'direct'\n            return 'default'\n",
    ),
    _case(
        "wildcard-starts-with-or-isinstance",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            if isinstance(value, DirectAdapter) or value is None:\n                return 'direct'\n            return 'default'\n",
    ),
    _case(
        "wildcard-starts-with-or-isinstance-and-guard",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            if (isinstance(value, DirectAdapter) or value is None) and flag:\n                return 'direct'\n            return 'default'\n",
    ),
    _case(
        "wildcard-starts-with-nested-and-isinstance",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            if (isinstance(value, DirectAdapter) and a) and b:\n                return 'direct'\n            return 'default'\n",
    ),
    _case(
        "wildcard-none-then-isinstance",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            if value is None:\n                return 'none'\n            if isinstance(value, DirectAdapter):\n                return 'direct'\n            return 'default'\n",
    ),
    _case(
        "wildcard-none-elif-isinstance",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            if value is None:\n                return 'none'\n            elif isinstance(value, DirectAdapter):\n                return 'direct'\n            return 'default'\n",
    ),
    _case(
        "pass-arm-with-assert-never-wildcard",
        "    match value:\n        case FallbackAdapter():\n            pass\n        case _:\n            assert_never(value)\n",
    ),
    _case(
        "guarded-pass-arm-with-wildcard",
        "    match value:\n        case FallbackAdapter() if value.ready:\n            pass\n        case _:\n            return None\n",
    ),
    _case(
        "two-class-arms",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case DirectAdapter():\n            return 'direct'\n",
    ),
    _case(
        "wildcard-has-guard",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _ if flag:\n            return 'default'\n",
    ),
    _case(
        "wildcard-binds-name",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case other:\n            return other\n",
    ),
    _case(
        "class-with-as-capture",
        "    match value:\n        case FallbackAdapter() as adapter:\n            return adapter.name\n        case _:\n            return None\n",
    ),
    _case(
        "class-with-keyword-subpattern",
        "    match value:\n        case ChatMessage(role='assistant'):\n            return value\n        case _:\n            return None\n",
    ),
    _case(
        "class-with-positional-subpattern",
        "    match value:\n        case Wrapper(inner):\n            return inner\n        case _:\n            return None\n",
    ),
    _case(
        "or-with-none-singleton",
        "    match value:\n        case FallbackAdapter() | None:\n            return value\n        case _:\n            return 'default'\n",
    ),
    _case(
        "or-with-subpattern",
        "    match value:\n        case FunctionTool() | RawFunctionTool(name='x'):\n            return value\n        case _:\n            return None\n",
    ),
    _case(
        "mapping-pattern",
        "    match value:\n        case {'key': found}:\n            return found\n        case _:\n            return None\n",
    ),
    _case(
        "literal-value-pattern",
        "    match value:\n        case 'ready':\n            return True\n        case _:\n            return False\n",
    ),
    _case(
        "three-arms",
        "    match value:\n        case FallbackAdapter():\n            return value.name\n        case DirectAdapter():\n            return 'direct'\n        case _:\n            return 'default'\n",
    ),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoSingleClassWildcardMatch().check(_PATH, case.source)
    assert [finding.severity for finding in findings] == (
        [Severity.WARNING] if case.expected is ExpectedOutcome.MATCH else []
    )


def test_documented_examples() -> None:
    verify_native_rule(NoSingleClassWildcardMatch, analyze)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            "    match value:\n        case FallbackAdapter():\n            return value.name\n        case _:\n            return 'default'\n",
            "    if isinstance(value, FallbackAdapter):\n        return value.name\n    return 'default'\n",
            id="simple-terminating-return",
        ),
        pytest.param(
            "    match value.adapter:\n        case FallbackAdapter() | DirectAdapter():\n            return value.adapter.name\n        case _:\n            return None\n",
            "    if isinstance(value.adapter, FallbackAdapter | DirectAdapter):\n        return value.adapter.name\n    return None\n",
            id="attribute-chain-class-or",
        ),
        pytest.param(
            "    match value:\n        case FallbackAdapter() if value.a or value.b:\n            return value.name\n        case _:\n            return None\n",
            "    if isinstance(value, FallbackAdapter) and (value.a or value.b):\n        return value.name\n    return None\n",
            id="or-guard-parenthesized",
        ),
        pytest.param(
            "    match value:\n        case FallbackAdapter() if lambda: True:\n            return value.name\n        case _:\n            return None\n",
            "    if isinstance(value, FallbackAdapter) and (lambda: True):\n        return value.name\n    return None\n",
            id="lambda-guard-parenthesized",
        ),
        pytest.param(
            "    match value:\n        case FallbackAdapter() if (ready := check(value)):\n            return ready\n        case _:\n            return None\n",
            "    if isinstance(value, FallbackAdapter) and (ready := check(value)):\n        return ready\n    return None\n",
            id="named-expr-guard-single-parens",
        ),
        pytest.param(
            "    match value:\n        case TimeoutError() | ValueError():\n            raise\n        case _:\n            log(value)\n            raise RuntimeError from value\n",
            "    if isinstance(value, TimeoutError | ValueError):\n        raise\n    log(value)\n    raise RuntimeError from value\n",
            id="multiline-wildcard-fallback",
        ),
        pytest.param(
            "    match greeting := 'مرحبا café':\n        case (\n            str()\n        ):\n            return greeting\n        case _:\n            return ''\n",
            "    greeting = 'مرحبا café'\n    if isinstance(greeting, str):\n        return greeting\n    return ''\n",
            id="non-ascii-walrus-multiline-case",
        ),
        pytest.param(
            '    match value:\n        case FallbackAdapter():\n            return """line1\n    line2"""\n        case _:\n            log(value)\n            # Keep inner comment\n            return """other1\n    other2"""\n',
            '    if isinstance(value, FallbackAdapter):\n        return """line1\n    line2"""\n    log(value)\n    # Keep inner comment\n    return """other1\n    other2"""\n',
            id="multiline-string-and-inner-comment-preserved",
        ),
        pytest.param(
            "    match value:\n        case FallbackAdapter():\n            pass\n        case _:\n            return None\n",
            "    if not isinstance(value, FallbackAdapter):\n        return None\n",
            id="skipped-class-negated-guard",
        ),
        pytest.param(
            "    match stt := get_stt():\n        case FallbackAdapter():\n            pass\n        case _:\n            return None\n",
            "    stt = get_stt()\n    if not isinstance(stt, FallbackAdapter):\n        return None\n",
            id="skipped-class-walrus-subject",
        ),
    ],
)
def test_suggests_isinstance_guard(before: str, after: str) -> None:
    source = _function(before)
    (finding,) = NoSingleClassWildcardMatch().check(_PATH, source)
    (fix,) = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == _function(after)
    assert NoSingleClassWildcardMatch().check(_PATH, fixed) == []
    assert PreferMatchTypeDispatch().check(_PATH, fixed) == []
    assert fix_source(_PATH, source, rule_ids=["no-single-class-wildcard-match"]) == source


def test_reports_without_a_suggestion(subtests: pytest.Subtests) -> None:
    for case, body in [
        (
            "call-subject",
            "    match get_adapter():\n        case FallbackAdapter():\n            return True\n        case _:\n            return False\n",
        ),
        (
            "first-body-on-case-line",
            "    match value:\n        case FallbackAdapter(): return value\n        case _:\n            return None\n",
        ),
        (
            "wildcard-body-on-case-line",
            "    match value:\n        case FallbackAdapter():\n            return value\n        case _: return None\n",
        ),
        (
            "comment-on-case",
            "    match value:\n        case FallbackAdapter():  # check\n            return value\n        case _:\n            return None\n",
        ),
        (
            "comment-on-wildcard",
            "    match value:\n        case FallbackAdapter():\n            return value\n        case _:  # fallback\n            return None\n",
        ),
        (
            "comment-before-wildcard-body",
            "    match value:\n        case FallbackAdapter():\n            return value\n        case _:\n            # leading comment\n            return None\n",
        ),
        (
            "decorated-def-in-wildcard",
            "    match value:\n        case FallbackAdapter():\n            return None\n        case _:\n            @wrap\n            def inner(): ...\n            return inner\n",
        ),
        (
            "trailing-backslash-in-first-arm",
            "    match value:\n        case FallbackAdapter():\n            return value \\\n\n        case _:\n            return None\n",
        ),
        (
            "pass-arm-comment-on-pass",
            "    match value:\n        case FallbackAdapter():\n            pass  # keep\n        case _:\n            return None\n",
        ),
        (
            "no-final-newline",
            "    match value:\n        case FallbackAdapter():\n            return value\n        case _:\n            return None",
        ),
    ]:
        with subtests.test(case):
            (finding,) = NoSingleClassWildcardMatch().check(_PATH, _function(body))
            assert finding.fixes == ()
