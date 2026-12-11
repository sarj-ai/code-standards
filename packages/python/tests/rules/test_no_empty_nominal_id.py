from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_empty_nominal_id import NoEmptyNominalId


def test_documented_examples() -> None:
    verify_native_rule(NoEmptyNominalId, analyze)
