from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_empty_nominal_id import NoEmptyNominalId


_PREFIX = (
    'import os\nfrom typing import NewType\nAccountId = NewType("AccountId", str)\nToken = NewType("Token", str)\n'
)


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
        pytest.param("AccountId(str())", 1, id="empty-str-call"),
        pytest.param('AccountId(f"")', 1, id="empty-fstring"),
        pytest.param('AccountId(row.pop("id", ""))', 1, id="mapping-pop-empty-default"),
        pytest.param('AccountId((raw or "").strip())', 1, id="stripped-empty-fallback"),
        pytest.param('AccountId(f"Account {raw}")', 1, id="fstring-display-text"),
        pytest.param('AccountId("Account " + str(raw))', 1, id="concat-display-text"),
        pytest.param('AccountId(f"acct_{raw}")', 0, id="fstring-no-whitespace"),
        pytest.param('AccountId(row.get("id", "acct_1"))', 0, id="mapping-get-nonempty-default"),
        pytest.param('AccountId(raw if raw is not None else "acct_1")', 0, id="ternary-nonempty"),
        pytest.param('Token("bearer token")', 0, id="non-id-display-text-allowed"),
        pytest.param('AccountId(os.getenv("ACCOUNT_ID", ""))', 1, id="os-getenv-empty-default"),
        pytest.param('AccountId(os.getenv("ACCOUNT_ID", default=""))', 1, id="os-getenv-kw-empty-default"),
        pytest.param('AccountId(row.get("id", default=""))', 1, id="mapping-get-kw-empty-default"),
        pytest.param('AccountId("" + "   ")', 1, id="concat-empty-literals"),
        pytest.param('AccountId((raw or "").strip("/"))', 1, id="stripped-with-chars-empty-fallback"),
        pytest.param('AccountId(raw or "Savings Account")', 1, id="or-display-text-fallback"),
        pytest.param('AccountId(raw if raw else "Savings Account")', 1, id="ternary-display-text-fallback"),
    ],
)
def test_empty_and_fallback_sentinels(expr: str, expected: int) -> None:
    source = _PREFIX + f"def load(raw: str | None, row: dict[str, str], obj: object) -> object:\n    return {expr}\n"
    findings = NoEmptyNominalId().check(Path("app/accounts.py"), source)
    assert len(findings) == expected


def test_qualified_builtins_str_empty_sentinel() -> None:
    source = (
        "import builtins\n"
        "from typing import NewType\n"
        'AccountId = NewType("AccountId", builtins.str)\n'
        "def load() -> AccountId:\n"
        "    return AccountId(builtins.str())\n"
    )
    findings = NoEmptyNominalId().check(Path("app/accounts.py"), source)
    assert len(findings) == 1
