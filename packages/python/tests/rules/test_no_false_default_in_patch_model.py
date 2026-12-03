from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_false_default_in_patch_model import NoFalseDefaultInPatchModel


_PATH = Path("app/schemas.py")
_BAD = """\
from pydantic import BaseModel


class SettingsPatch(BaseModel):
    name: str | None = None
    notify: bool | None = False
"""

CASES = (
    EvaluationCase("pipe-union", Language.PYTHON, _BAD, ExpectedOutcome.MATCH),
    EvaluationCase(
        "reversed-union", Language.PYTHON, _BAD.replace("bool | None", "None | bool"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "optional-typing",
        Language.PYTHON,
        _BAD.replace("bool | None", "Optional[bool]").replace(
            "import BaseModel", "import BaseModel\nfrom typing import Optional"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "typing-union",
        Language.PYTHON,
        _BAD.replace("bool | None", "typing.Union[bool, None]").replace(
            "from pydantic", "import typing\nfrom pydantic"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "field-default",
        Language.PYTHON,
        _BAD.replace("= False", "= Field(default=False)").replace("import BaseModel", "import BaseModel, Field"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "annotated-module-alias",
        Language.PYTHON,
        _BAD.replace("from pydantic import BaseModel", "import pydantic as pd").replace(
            "(BaseModel)", "(pd.BaseModel)"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "inherited-local-base",
        Language.PYTHON,
        _BAD.replace(
            "class SettingsPatch(BaseModel)", "class Base(BaseModel):\n    pass\n\n\nclass SettingsPatch(Base)"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "update-suffix", Language.PYTHON, _BAD.replace("SettingsPatch", "SettingsUpdate"), ExpectedOutcome.MATCH
    ),
    EvaluationCase("none-default", Language.PYTHON, _BAD.replace("= False", "= None")),
    EvaluationCase("plain-bool-false", Language.PYTHON, _BAD.replace("bool | None", "bool")),
    EvaluationCase("true-default", Language.PYTHON, _BAD.replace("= False", "= True")),
    EvaluationCase("other-union", Language.PYTHON, _BAD.replace("bool | None", "int | None").replace("= False", "= 0")),
    EvaluationCase("create-model-name", Language.PYTHON, _BAD.replace("SettingsPatch", "SettingsCreate")),
    EvaluationCase("not-a-pydantic-model", Language.PYTHON, _BAD.replace("(BaseModel)", "(Other)")),
    EvaluationCase("dataclass-not-model", Language.PYTHON, _BAD.replace("(BaseModel)", "")),
    EvaluationCase(
        "annotated-wrapper",
        Language.PYTHON,
        _BAD.replace("bool | None = False", "Annotated[bool | None, Field(description='x')] = False").replace(
            "import BaseModel", "import BaseModel, Field\nfrom typing import Annotated"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "positional-field-default",
        Language.PYTHON,
        _BAD.replace("= False", "= Field(False)").replace("import BaseModel", "import BaseModel, Field"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "positional-field-default-with-keywords",
        Language.PYTHON,
        _BAD.replace("= False", '= Field(False, description="x")').replace(
            "import BaseModel", "import BaseModel, Field"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "annotated-default-without-assignment",
        Language.PYTHON,
        _BAD.replace("bool | None = False", "Annotated[bool | None, Field(default=False)]").replace(
            "import BaseModel", "import BaseModel, Field\nfrom typing import Annotated"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "quoted-annotation",
        Language.PYTHON,
        _BAD.replace("bool | None", '"bool | None"'),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "typing-extensions-optional",
        Language.PYTHON,
        _BAD.replace("bool | None", "Optional[bool]").replace(
            "import BaseModel", "import BaseModel\nfrom typing_extensions import Optional"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "subscripted-base",
        Language.PYTHON,
        _BAD.replace(
            "class SettingsPatch(BaseModel)",
            "class Base(BaseModel, Generic[T]):\n    pass\n\n\nclass SettingsPatch(Base[int])",
        ).replace("import BaseModel", "import BaseModel\nfrom typing import Generic, TypeVar\n\nT = TypeVar('T')"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "update-request-name",
        Language.PYTHON,
        _BAD.replace("SettingsPatch", "UserUpdateRequest"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "noun-model-with-required-field",
        Language.PYTHON,
        _BAD.replace("SettingsPatch", "SoftwareUpdate").replace("    name: str | None = None", "    version: str"),
    ),
    EvaluationCase(
        "exact-suppression",
        Language.PYTHON,
        _BAD.replace("= False", "= False  # sarj-noqa: SARJ670 -- the stored flag has no unset state"),
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BAD),
    EvaluationCase("malformed", Language.PYTHON, _BAD.replace("class SettingsPatch(", "class SettingsPatch:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoFalseDefaultInPatchModel().check(_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.WARNING and not finding.fixes for finding in findings)


def test_diagnostic_points_to_field() -> None:
    [finding] = NoFalseDefaultInPatchModel().check(_PATH, _BAD)
    assert _BAD.splitlines()[finding.line - 1].strip().startswith("notify")


def test_each_defaulted_field_is_reported() -> None:
    source = _BAD + "    archived: bool | None = False\n"
    assert len(NoFalseDefaultInPatchModel().check(_PATH, source)) == 2


def test_test_sources_are_excluded() -> None:
    assert NoFalseDefaultInPatchModel().check(Path("app/test_schemas.py"), _BAD) == []


def test_documented_examples() -> None:
    verify_native_rule(NoFalseDefaultInPatchModel, analyze)
