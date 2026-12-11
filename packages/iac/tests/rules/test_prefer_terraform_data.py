from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.prefer_terraform_data import PreferTerraformData


def test_documented_examples() -> None:
    verify_native_rule(PreferTerraformData, analyze)
