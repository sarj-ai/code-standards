from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_dict_literal_from_dict import NoDictLiteralFromDict


_CALL = 'Body.from_dict({"name": name})'


def test_documented_examples() -> None:
    verify_native_rule(NoDictLiteralFromDict, analyze)


@pytest.mark.parametrize(
    "source",
    [
        "Body.from_dict(payload)",
        'Body.from_dict({**base, "name": name})',
        "Body.from_dict({})",
        'Body.model_validate({"name": name})',
    ],
)
def test_ignores_near_misses(source: str) -> None:
    assert NoDictLiteralFromDict().check(Path("case.py"), source) == []


def test_reports_at_call() -> None:
    (finding,) = NoDictLiteralFromDict().check(Path("case.py"), f"body = {_CALL}\n")
    assert (finding.line, finding.col) == (1, 8)


def test_skips_test_file() -> None:
    assert NoDictLiteralFromDict().check(Path("tests/test_body.py"), f"body = {_CALL}\n") == []


def test_skips_generated_file() -> None:
    assert NoDictLiteralFromDict().check(Path("case.py"), f"# @generated\n{_CALL}\n") == []


def test_honours_suppression() -> None:
    source = f"{_CALL}  # sarj-noqa: {NoDictLiteralFromDict.code}\n"
    assert NoDictLiteralFromDict().check(Path("case.py"), source) == []
