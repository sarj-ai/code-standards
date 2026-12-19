from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_empty_before_validator_return import NoEmptyBeforeValidatorReturn


_PATH = Path("app/events.py")
_BAD = """\
from pydantic import BaseModel, model_validator


class Event(BaseModel):
    kind: str

    @model_validator(mode="before")
    @classmethod
    def route(cls, data):
        if "legacy_kind" in data:
            return None
        return data
"""

CASES = (
    EvaluationCase("return-none", Language.PYTHON, _BAD, ExpectedOutcome.MATCH),
    EvaluationCase("bare-return", Language.PYTHON, _BAD.replace("return None", "return"), ExpectedOutcome.MATCH),
    EvaluationCase("empty-dict", Language.PYTHON, _BAD.replace("return None", "return {}"), ExpectedOutcome.MATCH),
    EvaluationCase("dict-call", Language.PYTHON, _BAD.replace("return None", "return dict()"), ExpectedOutcome.MATCH),
    EvaluationCase(
        "dict-empty-tuple", Language.PYTHON, _BAD.replace("return None", "return dict(())"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "dict-empty-list", Language.PYTHON, _BAD.replace("return None", "return dict([])"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "ordered-dict-empty",
        Language.PYTHON,
        "from collections import OrderedDict\n" + _BAD.replace("return None", "return OrderedDict()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "mapping-proxy-empty",
        Language.PYTHON,
        "from types import MappingProxyType\n" + _BAD.replace("return None", "return MappingProxyType({})"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "mapping-proxy-non-empty",
        Language.PYTHON,
        "from types import MappingProxyType\n" + _BAD.replace("return None", 'return MappingProxyType({"kind": "a"})'),
    ),
    EvaluationCase(
        "posonly-none-guard-lets-defaults-apply",
        Language.PYTHON,
        _BAD.replace("def route(cls, data):", "def route(cls, data, /):")
        .replace('if "legacy_kind" in data:', "if data is None:")
        .replace("return None", "return {}"),
    ),
    EvaluationCase(
        "swapped-none-guard-lets-defaults-apply",
        Language.PYTHON,
        _BAD.replace('if "legacy_kind" in data:', "if None is data:").replace("return None", "return {}"),
    ),
    EvaluationCase(
        "dict-call-empty-guard-lets-defaults-apply",
        Language.PYTHON,
        _BAD.replace('if "legacy_kind" in data:', "if data == dict():").replace("return None", "return {}"),
    ),
    EvaluationCase(
        "try-star-all-branches-terminate",
        Language.PYTHON,
        _BAD.replace(
            '        if "legacy_kind" in data:\n            return None\n        return data',
            '        try:\n            return data\n        except* ValueError:\n            raise ValueError("x")',
        ),
    ),
    EvaluationCase(
        "module-alias",
        Language.PYTHON,
        _BAD.replace("from pydantic import BaseModel, model_validator", "import pydantic")
        .replace("(BaseModel)", "(pydantic.BaseModel)")
        .replace("@model_validator", "@pydantic.model_validator"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "match-branch",
        Language.PYTHON,
        _BAD.replace(
            'if "legacy_kind" in data:\n            return None',
            "match data:\n            case {'legacy_kind': _}:\n                return None",
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "async-validator", Language.PYTHON, _BAD.replace("def route", "async def route"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "return-inside-with",
        Language.PYTHON,
        _BAD.replace(
            '        if "legacy_kind" in data:\n            return None',
            "        with open('x'):\n            return None",
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "none-guard-lets-defaults-apply",
        Language.PYTHON,
        _BAD.replace('if "legacy_kind" in data:', "if data is None:").replace("return None", "return {}"),
    ),
    EvaluationCase(
        "falsy-guard-lets-defaults-apply",
        Language.PYTHON,
        _BAD.replace('if "legacy_kind" in data:', "if not data:").replace("return None", "return {}"),
    ),
    EvaluationCase(
        "guard-on-other-name-still-reported",
        Language.PYTHON,
        _BAD.replace('if "legacy_kind" in data:', "if not cls:"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "implicit-none-fall-through",
        Language.PYTHON,
        _BAD.replace("            return None\n        return data", "            return data"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "all-branches-return-or-raise",
        Language.PYTHON,
        _BAD.replace(
            '        if "legacy_kind" in data:\n            return None\n        return data',
            '        if "legacy_kind" in data:\n            raise ValueError("x")\n        else:\n            return data',
        ),
    ),
    EvaluationCase("pass-through", Language.PYTHON, _BAD.replace("return None", "return data")),
    EvaluationCase("raise-instead", Language.PYTHON, _BAD.replace("return None", 'raise ValueError("legacy_kind")')),
    EvaluationCase("non-empty-dict", Language.PYTHON, _BAD.replace("return None", 'return {"kind": "a"}')),
    EvaluationCase("after-mode", Language.PYTHON, _BAD.replace('mode="before"', 'mode="after"')),
    EvaluationCase("no-mode", Language.PYTHON, _BAD.replace('(mode="before")', "")),
    EvaluationCase(
        "nested-function-return",
        Language.PYTHON,
        _BAD.replace(
            "            return None", "            def helper():\n                return None\n\n            helper()"
        ),
    ),
    EvaluationCase(
        "shadowed-dict",
        Language.PYTHON,
        _BAD.replace("return None", "return dict()").replace("class Event", "dict = list\n\n\nclass Event"),
    ),
    EvaluationCase(
        "unrelated-decorator", Language.PYTHON, _BAD.replace("model_validator(mode", "other_validator(mode")
    ),
    EvaluationCase(
        "exact-suppression",
        Language.PYTHON,
        _BAD.replace("return None", "return None  # sarj-noqa: SARJ671 -- an empty payload is valid here"),
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BAD),
    EvaluationCase("malformed", Language.PYTHON, _BAD.replace("def route(", "def route:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoEmptyBeforeValidatorReturn().check(_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR and not finding.fixes for finding in findings)


def test_diagnostic_points_to_return() -> None:
    [finding] = NoEmptyBeforeValidatorReturn().check(_PATH, _BAD)
    assert _BAD.splitlines()[finding.line - 1].strip() == "return None"


def test_test_sources_are_excluded() -> None:
    assert NoEmptyBeforeValidatorReturn().check(Path("app/test_events.py"), _BAD) == []


def test_documented_examples() -> None:
    verify_native_rule(NoEmptyBeforeValidatorReturn, analyze)
