from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_empty_nominal_id import NoEmptyNominalId


_PREFIX = 'from typing import NewType\nAccountId = NewType("AccountId", str)\nToken = NewType("Token", str)\n'


def test_documented_examples() -> None:
    verify_native_rule(NoEmptyNominalId, analyze)


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        pytest.param('AccountId("")', 1, id="empty-literal"),
        pytest.param('Token("   ")', 1, id="whitespace-only-literal"),
        pytest.param('AccountId(raw or "  ")', 1, id="or-whitespace-fallback"),
        pytest.param('AccountId(raw if raw is not None else "")', 1, id="ternary-else-empty"),
        pytest.param('AccountId("" if raw is None else raw)', 1, id="ternary-body-empty"),
        pytest.param('AccountId(row.get("id", ""))', 1, id="mapping-get-empty-default"),
        pytest.param('AccountId(getattr(obj, "id", ""))', 1, id="getattr-empty-default"),
        pytest.param('AccountId(row.get("id", "acct_1"))', 0, id="mapping-get-nonempty-default"),
        pytest.param('AccountId(raw if raw is not None else "acct_1")', 0, id="ternary-nonempty"),
        pytest.param('Token("bearer token")', 0, id="non-id-display-text-allowed"),
    ],
)
def test_empty_and_fallback_sentinels(expr: str, expected: int) -> None:
    source = _PREFIX + f"def load(raw: str | None, row: dict[str, str], obj: object) -> object:\n    return {expr}\n"
    findings = NoEmptyNominalId().check(Path("app/accounts.py"), source)
    assert len(findings) == expected
