from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_shared_nonempty_str import PreferSharedNonemptyStr


_HEADER = "from typing import Annotated\nimport pydantic\nfrom pydantic import BaseModel, Field, StringConstraints, field_validator\n"


def test_documented_examples() -> None:
    verify_native_rule(PreferSharedNonemptyStr, analyze)


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("phone_number: str = Field(min_length=1)", 1),
        ("phrase: str = Field(min_length=1, description='spoken phrase')", 1),
        ("phrase: Annotated[str, Field(min_length=1)]", 1),
        ("phrase: Annotated[str, StringConstraints(min_length=1)] | None = None", 1),
        ("phrase: Annotated[str, pydantic.StringConstraints(min_length=1)]", 1),
        ("phrase: str = Field(min_length=1, max_length=40)", 0),
        ("phrase: str = Field(min_length=1, pattern=r'\\S')", 0),
        ("phrase: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]", 0),
        ("phrase: str = Field(min_length=2)", 0),
        ("phrase: str", 0),
        ("phrases: list[str] = Field(min_length=1)", 0),
        ("count: int = Field(ge=1)", 0),
    ],
)
def test_lone_min_length_on_str_fields(declaration: str, expected: int) -> None:
    source = _HEADER + "class Message(BaseModel):\n    " + declaration + "\n"
    diagnostics = PreferSharedNonemptyStr().check(Path("app/models.py"), source)
    assert [item.severity for item in diagnostics] == [Severity.WARNING] * expected


def test_field_with_its_own_validator_is_left_alone() -> None:
    source = (
        _HEADER
        + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n"
        + "    @field_validator('phrase')\n    @classmethod\n    def _strip(cls, value: str) -> str:\n        return value.strip()\n"
    )
    assert PreferSharedNonemptyStr().check(Path("app/models.py"), source) == []


def test_message_names_the_shared_alias_found_by_structure(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "text.py").write_text(
        "from typing import Annotated\nimport pydantic\nRequiredText = Annotated[str, pydantic.Field(min_length=1)]\n",
        encoding="utf-8",
    )
    model = tmp_path / "app" / "models.py"
    model.write_text(_HEADER + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n", encoding="utf-8")
    [item] = [entry for entry in analyze([PreferSharedNonemptyStr.id], [model]) if entry.code == "SARJ645"]
    assert "shared `RequiredText` from `app.text`" in item.message


@pytest.mark.parametrize(
    "declaration",
    [
        "variable_id: str = Field(min_length=1)",
        "expected: Annotated[str, pydantic.BeforeValidator(lambda x: x.strip())] = Field(min_length=1)",
        "phone_number: str = Field(min_length=1)",
    ],
    ids=["identifier", "transforming-validator", "named-type-exists"],
)
def test_fields_owned_by_other_types_are_left_alone(declaration: str) -> None:
    source = (
        _HEADER
        + "PhoneNumber = Annotated[str, pydantic.AfterValidator(str.strip)]\nclass Message(BaseModel):\n    "
        + declaration
        + "\n"
    )
    assert PreferSharedNonemptyStr().check(Path("app/models.py"), source) == []
