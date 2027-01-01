from pathlib import Path

import pytest

from sarj_python_lint.rules.no_ungrouped_currency import NoUngroupedCurrency


_PATH = Path("app/receipts.py")
_GROUPED = "no thousands separators"
_RAW = "float without a format"


def _shown(text: str, *, annotation: str = "float", imports: str = "") -> str:
    return f"{imports}def receipt(amount: {annotation}, other: float) -> str:\n    return {text}\n"


_UNGROUPED = {
    "code-before": 'f"Paid SAR {amount:.2f}"',
    "code-after": 'f"{amount:.2f} SAR left the account"',
    "dollar": 'f"total ${amount:.4f}"',
    "signed": 'f"SAR {amount:+.2f}"',
    "no-decimals": 'f"SAR {amount:.0f}"',
    "arabic-word": 'f"رصيدك {amount:.2f} ريال"',
    "arabic-accusative": 'f"{amount:.2f} ريالاً"',
    "zero-width": 'f"SAR {amount:0.2f}"',
    "default-decimals": 'f"SAR {amount:f}"',
    "price-per-unit": 'f"{amount:.2f} SAR/month"',
    "on-screen-error": 'st.error(f"You are short SAR {amount:.2f}")',
    "arabic-abbreviation": 'f"{amount:.2f} ر.س"',
    "riyal-sign": 'f"\u20c1{amount:.2f}"',
    "joined-literals": '("Paid " "SAR " f"{amount:.2f}")',
    "nested": "f\"Done{f', SAR {amount:.2f} charged' if amount > 0 else ''}\"",
    "amount-after-equals": 'f"Total = SAR {amount:.2f}"',
}

_RAW_FLOATS = {
    "parameter": _shown('f"Paid SAR {amount}"'),
    "after": _shown('f"{amount} ريال"'),
    "float-call": _shown('f"Paid SAR {float(amount)}"', annotation="str"),
    "assigned": "def receipt(row: str) -> str:\n    total = float(row)\n    return f'Paid SAR {total}'\n",
    "helper": "def total() -> float: ...\ndef receipt() -> str:\n    return f'Paid SAR {total()}'\n",
    "field": (
        "from dataclasses import dataclass\n@dataclass\nclass Bill:\n    due: float\n"
        "def receipt(bill: Bill) -> str:\n    return f'Pay SAR {bill.due}'\n"
    ),
}

_SILENT = {
    "grouped": _shown('f"SAR {amount:,.2f}"'),
    "grouped-whole": _shown('f"SAR {amount:,.0f}"'),
    "formatter": _shown('f"SAR {display_amount(amount)}"'),
    "integer": _shown('f"SAR {amount}"', annotation="int"),
    "decimal": _shown('f"SAR {amount}"', annotation="Decimal", imports="from decimal import Decimal\n"),
    "text": _shown('f"SAR {amount}"', annotation="str"),
    "unknown": "def receipt(amount):\n    return f'SAR {amount}'\n",
    "no-currency": _shown('f"{amount:.2f} seconds"'),
    "part-of-a-word": _shown('f"{amount:.2f} SARs, XUSD{other:.2f}"'),
    "another-value-between": _shown('f"SAR {name}{amount:.2f}"'),
    "scaled": _shown('f"${amount:.1f}M and SAR {other:.1f} million"'),
    "rate": _shown('f"1 USD = {amount:.4f} SAR"'),
    "rate-with-code-first": _shown('f"1 USD = SAR {amount:.4f}"'),
    "rate-in-words": _shown('f"1 USD is {amount:.4f} SAR"'),
    "rate-as-pair": _shown('f"{amount:.4f} SAR/USD"'),
    "percentage": _shown('f"Change in SAR {amount:.2f}%"'),
    "code-on-the-line-above": _shown('f"Totals in SAR\\n{amount:.1f} seconds"'),
    "code-on-the-next-line": _shown('f"took {amount:.2f}\\nUSD accounts: 3"'),
    "math-text": _shown('f"${amount:.2f} \\\\pm {other:.2f}$"'),
    "pair": _shown('f"EUR/USD {amount:.4f}"'),
    "width": _shown('f"SAR {amount:10.2f}"'),
    "debug": _shown('f"SAR {amount=}"'),
    "log": _shown('logger.info(f"SAR {amount:.2f}")'),
    "log-field": _shown('self._logger.info("paid", extra={"a": f"SAR {amount:.2f}"})'),
    "template-dollar": _shown('f"${{{amount}}}"'),
}


@pytest.mark.parametrize("text", [pytest.param(text, id=name) for name, text in _UNGROUPED.items()])
def test_reports_a_fixed_point_amount_without_separators(text: str) -> None:
    [finding] = NoUngroupedCurrency().check(_PATH, _shown(text))
    assert _GROUPED in finding.message


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _RAW_FLOATS.items()])
def test_reports_a_float_without_a_format(source: str) -> None:
    [finding] = NoUngroupedCurrency().check(_PATH, source)
    assert _RAW in finding.message


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _SILENT.items()])
def test_leaves_other_text_alone(source: str) -> None:
    assert NoUngroupedCurrency().check(_PATH, source) == []


def test_reports_each_amount_at_its_own_place() -> None:
    findings = NoUngroupedCurrency().check(_PATH, _shown('f"SAR {amount:.2f} plus SAR {other}"'))
    assert [(finding.line, _RAW in finding.message) for finding in findings] == [(2, False), (2, True)]


def test_reads_the_type_of_a_helper_in_another_file(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "amounts.py").write_text("def total() -> float: ...\n")
    receipt = package / "receipts.py"
    receipt.write_text("from app.amounts import total\ndef receipt() -> str:\n    return f'SAR {total()}'\n")
    [finding] = NoUngroupedCurrency().check(receipt, receipt.read_text())
    assert _RAW in finding.message


def test_skips_files_no_customer_reads(subtests: pytest.Subtests) -> None:
    for path in ("tests/test_receipts.py", "scripts/costs.py", "app/bank_stub.py"):
        with subtests.test(path=path):
            assert NoUngroupedCurrency().check(Path(path), _shown('f"SAR {amount:.2f}"')) == []
