from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_default_only_field import NoDefaultOnlyField


_PATH = Path("settings.py")
_HEADER = "from pydantic import BaseModel, Field\nclass Policy(BaseModel):\n"
_FIELD = "    count: int = Field(default=3)\n"


def _case(name: str, field: str) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, f"{_HEADER}    {field}\n", ExpectedOutcome.NO_MATCH)


CASES = (
    EvaluationCase("literal", Language.PYTHON, _HEADER + _FIELD, ExpectedOutcome.MATCH),
    _case("constraint", "count: int = Field(default=3, ge=1)"),
    _case("alias", "count: int = Field(3, alias='n')"),
    _case("factory", "count: int = Field(default_factory=int)"),
    _case("required", "count: int = Field(default=...)"),
    _case("sentinel", "count: int = Field(default=PydanticUndefined)"),
    _case("annotated", "count: Annotated[int, Positive] = Field(default=3)"),
    _case("typed-dict", "count: NotRequired[int] = Field(default=3)"),
    _case("class-variable", "count: ClassVar[int] = Field(default=3)"),
    _case("private", "_count: int = Field(default=3)"),
    _case("untyped", "count = Field(default=3)"),
    _case("mutable", "items: list[int] = Field(default=[])"),
    _case("coercion", "count: int = Field(default='3')"),
    _case("bool-is-an-int", "count: int = Field(default=True)"),
    _case("expression", "count: int = Field(default=choose())"),
    _case("optional-required", "count: int = Field(default=None)"),
    _case("spread", "count: int = Field(**options)"),
    _case("preserve-comment", "count: int = Field(\n        default=3,  # limit\n    )"),
    _case("suppressed", "count: int = Field(3)  # sarj-noqa: SARJ820 -- inspected by a custom tool"),
    _case("direct", "count: int = 3"),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoDefaultOnlyField().check(_PATH, case.source)
    assert [finding.severity for finding in findings] == (
        [Severity.WARNING] if case.expected is ExpectedOutcome.MATCH else []
    )


def test_other_bindings_stay_silent(subtests: pytest.Subtests) -> None:
    for case, header in (
        ("foreign-field", "from pydantic import BaseModel\nfrom other import Field\nclass Policy(BaseModel):\n"),
        ("foreign-base", "from pydantic import Field\nfrom other import BaseModel\nclass Policy(BaseModel):\n"),
        ("class-import", _HEADER + "    from other import Field\n"),
        ("shadowed", _HEADER + "    Field = other\n"),
        ("shadowed-scalar", "int = CustomInt\n" + _HEADER),
        ("decorated", _HEADER.replace("class", "@register\nclass")),
        ("metaclass", _HEADER.replace("(BaseModel)", "(BaseModel, metaclass=Custom)")),
        ("generated", "# @generated\n" + _HEADER),
        ("wildcard", "from other import *\n" + _HEADER),
    ):
        with subtests.test(case):
            assert NoDefaultOnlyField().check(_PATH, header + _FIELD) == []


def test_qualified_field_can_be_replaced_by_a_wrapper() -> None:
    source = "import pydantic as pd\nclass Policy(pd.BaseModel):\n    count: int = pd.Field(3)\n"
    assert len(NoDefaultOnlyField().check(_PATH, source)) == 1
    patched = source.replace("class Policy", "pd.Field = constrained_field\nclass Policy")
    assert NoDefaultOnlyField().check(_PATH, patched) == []


def test_keeps_field_info_read_during_class_creation() -> None:
    source = _HEADER + _FIELD + "    limit: int = count.default\n"
    assert NoDefaultOnlyField().check(_PATH, source) == []


def test_replaces_only_the_call_and_preserves_source_spelling() -> None:
    header = "from pydantic import Field as F\nfrom pydantic_settings import BaseSettings as Settings\nclass Policy(Settings):\n    kept: int = F(3, ge=1)\n"
    source = header + "    café: str = F(default='thé')  # label\n    active: bool | None = F(default=None)\n"
    fixed = fix_source(_PATH, source, rule_ids=["no-default-only-field"])
    assert fixed == header + "    café: str = 'thé'  # label\n    active: bool | None = None\n"
    assert fix_source(_PATH, fixed, rule_ids=["no-default-only-field"]) == fixed


def test_only_suggests_edits_that_leave_another_finding(subtests: pytest.Subtests) -> None:
    kept = "    kept: int = Field(3, ge=1)\n"
    for case, source in (
        ("unused-import", _HEADER + _FIELD + _FIELD.replace("count", "limit")),
        ("credential", _HEADER + kept + "    api_token: str = Field(default='local')\n"),
        ("positional", _HEADER + kept + "    count: int = Field(3)\n"),
        ("type-ignore", _HEADER + kept + _FIELD.rstrip() + "  # pyright: ignore[reportArgumentType]\n"),
        ("noqa", _HEADER + kept + _FIELD.rstrip() + "  # NOQA: FBT003\n"),
        ("line-above", _HEADER + kept + "    # ruff: ignore[FBT003] -- reason\n" + _FIELD),
        ("region", "# ruff: disable[FBT003]\n" + _HEADER + kept + _FIELD),
        ("file", "# ruff: noqa: FBT003\n" + _HEADER + kept + _FIELD),
        ("type-parameter", _HEADER + _FIELD + "def same[Field](value: Field) -> Field: ...\n"),
        (
            "submodule",
            "import pydantic\nimport pydantic.fields\nclass Policy(pydantic.BaseModel):\n    count: int = pydantic.fields.Field(default=3)\n",
        ),
    ):
        with subtests.test(case):
            findings = NoDefaultOnlyField().check(_PATH, source)
            assert {fix.safety for finding in findings for fix in finding.fixes} == {AutofixPolicy.SUGGESTION}
            assert fix_source(_PATH, source, rule_ids=["no-default-only-field"]) == source


def test_keeps_the_import_that_a_suppressed_call_still_needs() -> None:
    source = _HEADER + _FIELD + "    limit: int = Field(3)  # sarj-noqa: SARJ820 -- inspected by a custom tool\n"
    fixed = fix_source(_PATH, source, rule_ids=["no-default-only-field"])
    assert fixed == source.replace("count: int = Field(default=3)", "count: int = 3")


def test_reports_a_file_with_carriage_return_line_ends() -> None:
    source = (_HEADER + "    kept: int = Field(3, ge=1)\n" + _FIELD).replace("\n", "\r")
    assert [finding.line for finding in NoDefaultOnlyField().check(_PATH, source)] == [4]
