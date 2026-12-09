from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_all_string_record import NoAllStringRecord


def test_documented_examples() -> None:
    verify_native_rule(NoAllStringRecord, analyze)


@pytest.mark.parametrize(
    "header",
    [
        "from typing import TypedDict\nclass PlatformEntry(TypedDict):",
        "from typing import NamedTuple\nclass PlatformEntry(NamedTuple):",
        "from dataclasses import dataclass\n@dataclass\nclass PlatformEntry:",
        "from pydantic import BaseModel\nclass PlatformEntry(BaseModel, frozen=True):",
    ],
)
def test_all_string_record_is_advisory(header: str) -> None:
    source = header + "\n    env: str\n    project: str\n    bucket: str\n    terraform_sa: str\n    workspace: str\n"
    [finding] = NoAllStringRecord().check(Path("app/matrix.py"), source)
    assert finding.severity is Severity.WARNING


@pytest.mark.parametrize(
    ("base", "field"),
    [
        ("BaseModel", ""),
        ("BaseModel", "    workspace: Literal['prod', 'dev']\n"),
        ("HasCount", "    workspace: str\n"),
    ],
)
def test_small_or_typed_records_abstain(base: str, field: str) -> None:
    source = (
        "from typing import Literal\nfrom pydantic import BaseModel\n"
        f"class HasCount(BaseModel):\n    retries: int\nclass Entry({base}):\n"
        "    env: str\n    project: str\n    bucket: str\n    terraform_sa: str\n" + field
    )
    assert NoAllStringRecord().check(Path("app/matrix.py"), source) == []
