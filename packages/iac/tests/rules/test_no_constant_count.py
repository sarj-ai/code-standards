from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_constant_count import NoConstantCount


def test_documented_examples() -> None:
    verify_native_rule(NoConstantCount, analyze)


@pytest.mark.parametrize(
    ("block", "count", "expected"),
    [
        ('module "m"', "1", 1),
        ('data "d" "x"', "1", 1),
        ('resource "r" "x"', "3", 0),
        ('resource "r" "x"', "var.enabled ? 1 : 0", 0),
        ('resource "r" "x"', "length(r.y)", 0),
    ],
)
def test_reports_literal_count_one(tmp_path: Path, block: str, count: str, expected: int) -> None:
    path = tmp_path / "main.tf"
    path.write_text(f"{block} {{\n  count = {count}\n}}\n")

    assert len(analyze([NoConstantCount.id], [path])) == expected
