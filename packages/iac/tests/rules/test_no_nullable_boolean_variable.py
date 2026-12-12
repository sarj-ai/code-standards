from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_nullable_boolean_variable import NoNullableBooleanVariable


def test_documented_examples() -> None:
    verify_native_rule(NoNullableBooleanVariable, analyze)


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ('variable "flag" {\n  type    = bool\n  default = null\n}\n', 1),
        ('variable "flag" {\n  type    = (bool)\n  default = (null)\n}\n', 1),
        ('variable "flag" {\n  type    = bool\n  default = false\n}\n', 0),
        ('variable "flag" {\n  type    = bool\n  default = true\n}\n', 0),
        ('variable "flag" {\n  type     = bool\n  nullable = false\n}\n', 0),
        ('variable "flag" {\n  type = bool\n}\n', 0),
        ('variable "mode" {\n  type    = string\n  default = null\n}\n', 0),
    ],
)
def test_reports_nullable_boolean_variables(tmp_path: Path, declaration: str, expected: int) -> None:
    target = tmp_path / "variables.tf"
    target.write_text(declaration)

    findings = analyze([NoNullableBooleanVariable.id], [target])

    assert len(findings) == expected
    assert all(item.code == "SARJ256" and item.severity is DefaultLevel.WARNING for item in findings)
