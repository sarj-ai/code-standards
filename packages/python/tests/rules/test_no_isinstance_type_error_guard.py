from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_isinstance_type_error_guard import NoIsinstanceTypeErrorGuard


_NEGATED = "def f(x):\n    if not isinstance(x, int):\n        message = 'bad'\n        raise TypeError(message)\n    return x\n"
_POSITIVE = "def f(x):\n    if isinstance(x, int):\n        return x\n    raise TypeError\n"
_CASES = (
    EvaluationCase("negated", Language.PYTHON, _NEGATED, ExpectedOutcome.MATCH),
    EvaluationCase(
        "negated-or", Language.PYTHON, _NEGATED.replace("if not", "if x is None or not"), ExpectedOutcome.MATCH
    ),
    EvaluationCase("positive-next", Language.PYTHON, _POSITIVE, ExpectedOutcome.MATCH),
    EvaluationCase(
        "positive-else",
        Language.PYTHON,
        _POSITIVE.replace("    raise", "    else:\n        raise"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "elif-chain",
        Language.PYTHON,
        _POSITIVE.replace("    raise", "    elif isinstance(x, str):\n        return int(x)\n    else:\n        raise"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "match-wildcard",
        Language.PYTHON,
        "def f(x):\n    match x:\n        case int():\n            return x\n        case _:\n            raise TypeError(x)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "negated-and", Language.PYTHON, _NEGATED.replace("if not", "if x is not None and not"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "negated-issubclass", Language.PYTHON, _NEGATED.replace("isinstance", "issubclass"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "positive-or",
        Language.PYTHON,
        _POSITIVE.replace("if isinstance", "if x is None or isinstance"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "elif-other-check",
        Language.PYTHON,
        _POSITIVE.replace("    raise", "    elif callable(x):\n        return x()\n    else:\n        raise"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "match-class-alternatives",
        Language.PYTHON,
        "match x:\n    case int() | str():\n        pass\n    case _:\n        raise TypeError\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "type-identity",
        Language.PYTHON,
        _NEGATED.replace("not isinstance(x, int)", "type(x) is not int"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "local-type-guard",
        Language.PYTHON,
        "from typing import TypeIs\ndef is_port(x: object) -> TypeIs[int]:\n    return True\n"
        + _NEGATED.replace("isinstance(x, int)", "is_port(x)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "type-checking-guard-import",
        Language.PYTHON,
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from typing import TypeIs\ndef is_port(x: object) -> TypeIs[int]:\n    return True\n"
        + _NEGATED.replace("isinstance(x, int)", "is_port(x)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "positive-then-message",
        Language.PYTHON,
        _POSITIVE.replace("    raise TypeError", "    message = 'bad'\n    raise TypeError(message)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "plain-bool-helper",
        Language.PYTHON,
        "def is_port(x: object) -> bool:\n    return True\n" + _NEGATED.replace("isinstance(x, int)", "is_port(x)"),
    ),
    EvaluationCase(
        "type-shadowed",
        Language.PYTHON,
        _NEGATED.replace("def f(x):", "def f(x, type):").replace("not isinstance(x, int)", "type(x) is not int"),
    ),
    EvaluationCase(
        "positive-then-other-statement",
        Language.PYTHON,
        _POSITIVE.replace("    raise", "    log(x)\n    raise"),
    ),
    EvaluationCase("value-error", Language.PYTHON, _NEGATED.replace("TypeError", "ValueError")),
    EvaluationCase("non-isinstance-check", Language.PYTHON, _NEGATED.replace("not isinstance(x, int)", "x is None")),
    EvaluationCase(
        "success-branch",
        Language.PYTHON,
        _POSITIVE.replace("return x\n    raise TypeError", "raise TypeError\n    return x"),
    ),
    EvaluationCase(
        "match-values", Language.PYTHON, "match x:\n    case 1:\n        pass\n    case _:\n        raise TypeError\n"
    ),
    EvaluationCase("shadowed", Language.PYTHON, "from errors import TypeError\n" + _NEGATED),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _NEGATED),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _NEGATED.replace("raise TypeError(message)", "raise TypeError(message)  # sarj-noqa: SARJ619 -- plugin seam"),
    ),
    EvaluationCase("malformed", Language.PYTHON, "if not isinstance(x, int):\n    raise TypeError\nif ("),
)


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoIsinstanceTypeErrorGuard().check(Path("app/ports.py"), case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


def test_elif_chain_reports_once() -> None:
    source = _POSITIVE.replace(
        "    raise", "    elif isinstance(x, str):\n        return int(x)\n    else:\n        raise"
    )
    assert len(NoIsinstanceTypeErrorGuard().check(Path("app/ports.py"), source)) == 1


@pytest.mark.parametrize(
    ("source", "named"),
    [(_NEGATED, True), (_NEGATED.replace("    if", "    x = load(x)\n    if"), False)],
)
def test_names_only_an_unrebound_parameter(source: str, *, named: bool) -> None:
    [finding] = NoIsinstanceTypeErrorGuard().check(Path("app/ports.py"), source)
    assert finding.message.startswith("Parameter 'x'") is named


def test_documented_examples() -> None:
    verify_native_rule(NoIsinstanceTypeErrorGuard, analyze)
