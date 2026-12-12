from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_fail_open_settings import NoFailOpenSettings


def test_documented_examples() -> None:
    verify_native_rule(NoFailOpenSettings, analyze)
