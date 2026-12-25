from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_email_field_type import PreferEmailFieldType


def test_documented_examples() -> None:
    verify_native_rule(PreferEmailFieldType, analyze)


def test_bare_email_annotations_in_models(subtests: pytest.Subtests) -> None:
    for field, expected in [
        ("email: str", 1),
        ("published_by_email: str | None = None", 1),
        ("email_address: str", 1),
        ("primary_email_address: str | None = None", 1),
        ("email: EmailStr", 0),
        ("email_address: ProviderEmail", 0),
        ("email_address_id: str", 0),
        ("ip_address: str", 0),
        ("email: ProviderEmail", 0),
        ("emails: list[str]", 0),
        ("email_template: str", 0),
        ("email: str  # sarj-noqa: SARJ701 -- provider schema", 0),
    ]:
        with subtests.test(field=field, expected=expected):
            source = f"from pydantic import BaseModel, EmailStr\ntype ProviderEmail = str\nclass Contact(BaseModel):\n    {field}\n"
            assert [item.severity for item in PreferEmailFieldType().check(Path("app/models.py"), source)] == [
                Severity.ERROR
            ] * expected


def test_qualified_builtins_str_email_field() -> None:
    source = "import builtins\nfrom pydantic import BaseModel\nclass Contact(BaseModel):\n    email: builtins.str\n"
    assert [item.severity for item in PreferEmailFieldType().check(Path("app/models.py"), source)] == [Severity.ERROR]


@pytest.mark.parametrize(
    ("use", "expected"),
    [
        ("def ids() -> builtins.list[str]: ...", 1),
        ("builtins.str = bytes", 0),
        ("setattr(builtins, 'str', bytes)", 0),
        ("builtins.__dict__['str'] = bytes", 0),
        ("__builtins__['str'] = bytes", 0),
    ],
)
def test_builtins_import_hides_a_field_only_when_it_can_change_str(use: str, expected: int) -> None:
    source = f"import builtins\nfrom pydantic import BaseModel\n{use}\nclass Contact(BaseModel):\n    email: str\n"
    assert len(PreferEmailFieldType().check(Path("app/models.py"), source)) == expected


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("from pydantic_settings import BaseSettings\nclass Model(BaseSettings):", 1),
        ("from dataclasses import dataclass\n@dataclass\nclass Model:", 0),
        ("from typing import TypedDict\nclass Model(TypedDict):", 0),
    ],
)
def test_email_rule_requires_pydantic_validation(header: str, expected: int) -> None:
    assert len(PreferEmailFieldType().check(Path("app/models.py"), f"{header}\n    email: str\n")) == expected
