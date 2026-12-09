from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_digest_field_type import PreferDigestFieldType


def test_documented_examples() -> None:
    verify_native_rule(PreferDigestFieldType, analyze)


@pytest.mark.parametrize(
    "header",
    [
        "from typing import TypedDict\nclass Artifact(TypedDict):",
        "from typing import NamedTuple\nclass Artifact(NamedTuple):",
        "from dataclasses import dataclass\n@dataclass\nclass Artifact:",
        "from pydantic import BaseModel\nclass Artifact(BaseModel, frozen=True):",
        "from pydantic_settings import BaseSettings\nclass Artifact(BaseSettings):",
    ],
)
def test_digest_scope_includes_records(header: str) -> None:
    source = f"{header}\n    source_sha: str | None\n"
    [finding] = PreferDigestFieldType().check(Path("app/evidence.py"), source)
    assert finding.severity is Severity.WARNING
    assert "Outside Pydantic" in finding.message


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("sha1: str", 1),
        ("sha256: str", 1),
        ("payload_md5: str", 1),
        ("expected_sha256: Digest", 0),
        ("plan_hash: str", 0),
        ("request_fingerprint: str", 0),
        ("source_sha: bytes", 0),
        ("sha256: str  # sarj-noqa: SARJ702 -- carried without validation", 0),
    ],
)
def test_digest_requires_bare_text_and_an_algorithm_token(field: str, expected: int) -> None:
    source = (
        "from typing import Annotated, TypedDict\nfrom pydantic import StringConstraints\n"
        "type Digest = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]\n"
        "class Artifact(TypedDict):\n"
        f"    {field}\n"
    )
    assert len(PreferDigestFieldType().check(Path("app/evidence.py"), source)) == expected
