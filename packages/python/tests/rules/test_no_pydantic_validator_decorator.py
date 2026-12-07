from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_pydantic_validator_decorator import NoPydanticValidatorDecorator


_FIELD = "from pydantic import BaseModel, field_validator\nclass M(BaseModel):\n    a: int\n    @field_validator('a')\n    @classmethod\n    def f(cls, a: int) -> int:\n        return a\n"
_CASES = (
    EvaluationCase("field", Language.PYTHON, _FIELD, ExpectedOutcome.MATCH),
    EvaluationCase(
        "model",
        Language.PYTHON,
        _FIELD.replace("field_validator('a')", "model_validator(mode='after')").replace(
            "field_validator", "model_validator"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-attribute",
        Language.PYTHON,
        _FIELD.replace(
            "from pydantic import BaseModel, field_validator", "import pydantic\nfrom pydantic import BaseModel"
        ).replace("@field_validator", "@pydantic.field_validator"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "v1-validator", Language.PYTHON, _FIELD.replace("field_validator", "validator"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "inline-metadata",
        Language.PYTHON,
        "from typing import Annotated\nfrom pydantic import AfterValidator, BaseModel\nclass M(BaseModel):\n    a: Annotated[str, AfterValidator(str.strip)]\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "named-alias",
        Language.PYTHON,
        "from typing import Annotated\nfrom pydantic import AfterValidator, BaseModel\nName = Annotated[str, AfterValidator(str.strip)]\nclass M(BaseModel):\n    a: Name\n",
    ),
    EvaluationCase(
        "other-library",
        Language.PYTHON,
        _FIELD.replace(
            "from pydantic import BaseModel, field_validator",
            "from pydantic import BaseModel\nfrom attrs import field_validator",
        ),
    ),
    EvaluationCase("serializer", Language.PYTHON, _FIELD.replace("field_validator", "field_serializer")),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _FIELD),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _FIELD.replace("@field_validator('a')", "@field_validator('a')  # sarj-noqa: SARJ618 -- upstream schema"),
    ),
    EvaluationCase("malformed", Language.PYTHON, "from pydantic import field_validator\n@field_validator(\n"),
)


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoPydanticValidatorDecorator().check(Path("app/models.py"), case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    ("decorator", "statement", "advice"),
    [
        ("field_validator('a')", "return a", "Field validators"),
        ("field_validator('a', mode='before')", "return a", "Before and plain validators"),
        ("model_validator(mode='after')", "return a", "Model validators"),
        ("model_validator(mode='before')", "return a", "Before and plain validators"),
        pytest.param(
            "field_validator('a', mode='after')",
            "if len(a) != len(set(a)): raise ValueError",
            "This validator rejects duplicates",
            id="unique",
        ),
        pytest.param(
            "field_validator('a', mode='before')",
            "return Kind(a) if isinstance(a, str) else a",
            "This before validator rebuilds",
            id="strict",
        ),
        pytest.param(
            "field_validator('a', mode='before')",
            "return parse(a)",
            "Before and plain validators",
            id="strict-near-miss",
        ),
        pytest.param(
            "field_validator('a')",
            "if not a.strip(): raise ValueError",
            "This field validator rejects blank",
            id="blank",
        ),
        pytest.param(
            "field_validator('a')",
            "if a not in {'x', 'y'}: raise ValueError",
            "This field validator admits",
            id="closed",
        ),
        pytest.param("field_validator('a')", "if a < 1: raise ValueError", "This validator checks", id="bound"),
        pytest.param(
            "field_validator('a')", "if len(a) > MAX_ITEMS: raise ValueError", "This validator checks", id="len-bound"
        ),
        pytest.param(
            "field_validator('a')", "if a < other: raise ValueError", "Field validators", id="bound-near-miss"
        ),
    ],
)
def test_advice_matches_hook_kind(decorator: str, statement: str, advice: str) -> None:
    source = (
        _FIELD.replace("field_validator('a')", decorator)
        .replace("import BaseModel, field_validator", "import BaseModel, field_validator, model_validator")
        .replace("return a", statement)
    )
    [finding] = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert finding.message.startswith(advice)


@pytest.mark.parametrize(
    ("test", "advice"),
    [
        ("self.a is None", "This model validator only"),
        ("self.a < 0", "This validator checks a numeric or length bound"),
        pytest.param("len(self.a) > 3", "This validator checks a numeric or length bound", id="model-len-bound"),
        ("self.a < limit", "Model validators"),
        pytest.param("self.a != sum(self.b)", "This model validator checks a stored field", id="derived"),
        pytest.param("self.c is not None and self.a != self.c.a", "Model validators", id="derived-guarded"),
        pytest.param("self.a > self.b", "This model validator orders two fields", id="ordering"),
        pytest.param(
            "self.a is not None and self.b is not None and self.a >= self.b",
            "This model validator orders two fields",
            id="ordering-guarded",
        ),
        pytest.param(
            "self.a is not None and self.b is not Kind.X",
            "This model validator allows an optional field",
            id="selection",
        ),
    ],
)
def test_model_advice_matches_check(test: str, advice: str) -> None:
    source = (
        _FIELD.replace("field_validator('a')", "model_validator(mode='after')")
        .replace("field_validator", "model_validator")
        .replace("        return a", f"        if {test}:\n            raise ValueError\n        return self")
    )
    [finding] = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert finding.message.startswith(advice)


def test_inline_field_reports_once() -> None:
    source = "from typing import Annotated\nfrom pydantic import AfterValidator, BaseModel\nclass M(BaseModel):\n    a: Annotated[str, AfterValidator(str.strip), AfterValidator(str.lower)]\n"
    assert len(NoPydanticValidatorDecorator().check(Path("app/models.py"), source)) == 1


def test_documented_examples() -> None:
    verify_native_rule(NoPydanticValidatorDecorator, analyze)


@pytest.mark.parametrize(
    ("body", "reports"),
    [
        ("return a if info.context else a", False),
        ("check(info, a)\n        return a", False),
        ("return a if info.field_name else a", True),
    ],
    ids=("reads-context", "passes-info", "reads-field-name"),
)
def test_validation_context_hooks_are_exempt(body: str, *, reports: bool) -> None:
    source = _FIELD.replace("from pydantic import", "from pydantic import ValidationInfo,").replace(
        "def f(cls, a: int) -> int:\n        return a",
        f"def f(cls, a: int, info: ValidationInfo) -> int:\n        {body}",
    )
    assert bool(NoPydanticValidatorDecorator().check(Path("app/models.py"), source)) is reports
