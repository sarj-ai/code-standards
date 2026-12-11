from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_precise_variable_type import RequirePreciseVariableType


def test_documented_examples() -> None:
    verify_native_rule(RequirePreciseVariableType, analyze)


@pytest.mark.parametrize(
    ("declaration", "reader", "expected"),
    [
        ('type = string\n  default = "true"', "locals {\n  a = var.x\n}\n", 1),
        ("type = string", 'locals {\n  a = var.x != "false"\n}\n', 1),
        ('type = string\n  default = "1500m"', "locals {\n  a = var.x\n}\n", 0),
        ("type = string", 'locals {\n  a = [for t in split(",", var.x) : trimspace(t)]\n}\n', 1),
        ("type = string", 'locals {\n  a = split("-", var.x)\n}\n', 0),
        ("type = any", 'module "m" {\n  source = "./m"\n  depends_on = [var.x]\n}\n', 1),
        ("type = any", 'module "m" {\n  source = "./m"\n  name = var.x\n  depends_on = [var.x]\n}\n', 0),
        ("type = list(string)", 'module "m" {\n  source = "./m"\n  depends_on = [var.x]\n}\n', 0),
        ("type = any", "", 0),
    ],
)
def test_reports_variables_wider_than_their_readers(
    tmp_path: Path, declaration: str, reader: str, expected: int
) -> None:
    (tmp_path / "variables.tf").write_text(f'variable "x" {{\n  {declaration}\n}}\n')
    (tmp_path / "main.tf").write_text(reader)

    assert len(analyze([RequirePreciseVariableType.id], [tmp_path / "variables.tf"])) == expected
