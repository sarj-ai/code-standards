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
    "str-conversion": _shown('f"Paid SAR {str(amount)}"'),
    "bang-s-conversion": _shown('f"Paid SAR {amount!s}"'),
    "round-two-decimals": _shown('f"Paid SAR {round(amount, 2)}"'),
    "round-keyword-ndigits": _shown('f"Paid SAR {round(amount, ndigits=2)}"'),
    "abs-float": _shown('f"Paid SAR {abs(amount)}"'),
    "min-float": _shown('f"Paid SAR {min(amount, other)}"'),
    "sum-floats": _shown('f"Paid SAR {amount + other}"'),
    "true-division": _shown('f"Paid SAR {amount / 100}"', annotation="int"),
    "unary-minus": _shown('f"Paid SAR {-amount}"'),
    "conditional-float": _shown('f"Paid SAR {amount if amount > 0 else 0}"'),
    "local-str-var": "def receipt(amount: float) -> str:\n    text = str(amount)\n    return f'Paid SAR {text}'\n",
    "plain-helper": (
        "def _plain(amount: float) -> str:\n"
        "    return str(int(amount)) if float(amount).is_integer() else str(amount)\n"
        "def receipt(amount: float) -> str:\n"
        "    return f'Paid SAR {_plain(amount)}'\n"
    ),
    "unannotated-plain-helper": (
        "def _plain(amount):\n"
        "    return str(amount)\n"
        "def receipt(amount: float) -> str:\n"
        "    return f'Paid SAR {_plain(amount)}'\n"
    ),
    "compact-scale-str-fallback": (
        "def _compact(v: float) -> str:\n"
        "    if abs(v) >= 1e3:\n"
        "        return f'{v / 1e3:.0f}K'\n"
        "    return str(v)\n"
        "def receipt(amount: float) -> str:\n"
        "    return f'Paid SAR {_compact(amount)}'\n"
    ),
    "optional-float-narrowed": (
        "def receipt(available: float | None) -> str:\n"
        "    if available is None:\n"
        "        return 'none'\n"
        "    return f'Paid SAR {available}'\n"
    ),
    "negative-multiplier": _shown('f"Paid SAR {amount * -1}"'),
    "negative-divisor": _shown('f"Paid SAR {amount / -100}"', annotation="int"),
    "int-sum-division": _shown('f"Paid SAR {(amount + 1) / 100}"', annotation="int"),
    "wrapped-conditional-float": _shown('f"Paid SAR {str(amount if amount > 0 else 0)}"'),
    "round-all-kwargs": _shown('f"Paid SAR {round(number=amount, ndigits=2)}"'),
    "format-one-arg": _shown('f"Paid SAR {format(amount)}"'),
    "str-format-raw": _shown("f\"Paid SAR {'{}'.format(amount)}\""),
    "comprehension-float": (
        "def receipts(amounts: list[float]) -> list[str]:\n    return [f'SAR {amount}' for amount in amounts]\n"
    ),
}

_UNGROUPED_EXPRS = {
    "format-builtin": _shown("f\"Paid SAR {format(amount, '.2f')}\""),
    "str-format-method": _shown("f\"Paid SAR {'{:.2f}'.format(amount)}\""),
    "local-fstring-var": (
        "def receipt(amount: float) -> str:\n    text = f'{amount:.2f}'\n    return f'Paid SAR {text}'\n"
    ),
    "ungrouped-helper": (
        "def _fmt(amount: float) -> str:\n    return f'{amount:.2f}'\n"
        "def receipt(amount: float) -> str:\n    return f'Paid SAR {_fmt(amount)}'\n"
    ),
    "reassigned-after-bound": (
        "def _fmt(v: float) -> str:\n"
        "    if abs(v) >= 1000:\n"
        "        return f'{v / 1000:.0f}K'\n"
        "    v = v * 10000\n"
        "    return f'{v:.2f}'\n"
        "def receipt(amount: float) -> str:\n    return f'Paid SAR {_fmt(amount)}'\n"
    ),
    "strict-gt-thousand-allows-thousand": (
        "def _fmt(v: float) -> str:\n"
        "    if abs(v) > 1000:\n"
        "        return f'{v / 1000:.0f}K'\n"
        "    return f'{v:.0f}'\n"
        "def receipt(amount: float) -> str:\n    return f'Paid SAR {_fmt(amount)}'\n"
    ),
    "reassigned-in-if-after-bound": (
        "def _fmt(v: float, scale: bool) -> str:\n"
        "    if abs(v) >= 1000:\n"
        "        return f'{v / 1000:.0f}K'\n"
        "    if scale:\n"
        "        v = v * 10000\n"
        "    return f'{v:.2f}'\n"
        "def receipt(amount: float) -> str:\n    return f'Paid SAR {_fmt(amount, True)}'\n"
    ),
    "reassigned-in-walrus-after-bound": (
        "def _fmt(v: float) -> str:\n"
        "    if abs(v) >= 1000:\n"
        "        return f'{v / 1000:.0f}K'\n"
        "    if (v := v * 10000):\n"
        "        return f'{v:.2f}'\n"
        "    return '0'\n"
        "def receipt(amount: float) -> str:\n    return f'Paid SAR {_fmt(amount)}'\n"
    ),
    "pre-mutation-local-before-bound": (
        "def _fmt(v: float) -> str:\n"
        "    out = f'{v:.2f}'\n"
        "    v = v / 10000\n"
        "    if abs(v) < 1000:\n"
        "        return out\n"
        "    return 'big'\n"
        "def receipt(amount: float) -> str:\n    return f'Paid SAR {_fmt(amount)}'\n"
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
    "rate-compact-code-first": _shown('f"1USD = SAR {amount:.4f}"'),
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
    "round-to-int": _shown('f"SAR {round(amount)}"'),
    "round-none-ndigits": _shown('f"SAR {round(amount, None)}"'),
    "str-int": _shown('f"SAR {str(amount)}"', annotation="int"),
    "path-division": _shown("f\"SAR {amount / 'file'}\"", annotation="Path", imports="from pathlib import Path\n"),
    "grouped-format-builtin": _shown("f\"SAR {format(amount, ',.2f')}\""),
    "grouped-str-format": _shown("f\"SAR {'{:,.2f}'.format(amount)}\""),
    "grouped-local-helper": (
        "def _display(amount: float) -> str:\n"
        "    return f'{amount:,.0f}' if amount.is_integer() else f'{amount:,.2f}'\n"
        "def receipt(amount: float) -> str:\n"
        "    return f'SAR {_display(amount)}'\n"
    ),
    "compact-scale-helper": (
        "def _compact(v: float) -> str:\n"
        "    if abs(v) >= 1e6:\n"
        "        return f'{v / 1e6:.1f}M'\n"
        "    if abs(v) >= 1e3:\n"
        "        return f'{v / 1e3:.0f}K'\n"
        "    return f'{v:.0f}'\n"
        "def receipt(amount: float) -> str:\n"
        "    return f'{_compact(amount)} SAR'\n"
    ),
    "reassigned-local": (
        "def receipt(amount: float) -> str:\n"
        "    text = str(amount)\n"
        "    text = f'{amount:,.2f}'\n"
        "    return f'SAR {text}'\n"
    ),
    "shadowed-str": (
        "def str(value: float) -> str:\n"
        "    return f'{value:,.2f}'\n"
        "def receipt(amount: float) -> str:\n"
        "    return f'SAR {str(amount)}'\n"
    ),
    "recursive-helper": (
        "def _fmt(amount: float) -> str:\n    return _fmt(amount)\n"
        "def receipt(amount: float) -> str:\n    return f'SAR {_fmt(amount)}'\n"
    ),
    "reassigned-unannotated-param": (
        "def _fmt(v) -> str:\n    v = f'{v:,.2f}'\n    return v\n"
        "def receipt(amount: float) -> str:\n    return f'SAR {_fmt(amount)}'\n"
    ),
    "helper-shadowed-by-local": (
        "def _fmt(v: float) -> str:\n    return f'{v:.2f}'\n"
        "def receipt(amount: float) -> str:\n    _fmt = display_amount\n    return f'SAR {_fmt(amount)}'\n"
    ),
    "helper-reassigned-at-module": (
        "def _fmt(v: float) -> str:\n    return f'{v:.2f}'\n"
        "_fmt = display_amount\n"
        "def receipt(amount: float) -> str:\n    return f'SAR {_fmt(amount)}'\n"
    ),
    "builtin-shadowed-in-outer-fn": (
        "def outer() -> str:\n"
        "    def str(value: float) -> str:\n        return f'{value:,.2f}'\n"
        "    def receipt(amount: float) -> str:\n        return f'SAR {str(amount)}'\n"
        "    return receipt(1000.0)\n"
    ),
    "builtin-shadowed-by-local-import": (
        "def receipt(amount: float) -> str:\n    from my_fmt import str\n    return f'SAR {str(amount)}'\n"
    ),
    "compact-scale-elif": (
        "def _compact(v: float) -> str:\n"
        "    if abs(v) >= 1e6:\n        return f'{v / 1e6:.1f}M'\n"
        "    elif abs(v) >= 1e3:\n        return f'{v / 1e3:.0f}K'\n"
        "    return f'{v:.0f}'\n"
        "def receipt(amount: float) -> str:\n    return f'{_compact(amount)} SAR'\n"
    ),
    "compact-scale-lt-guard-and-ifexp": (
        "def _compact(v: float) -> str:\n"
        "    if abs(v) < 1000:\n        return f'{v:.0f}' if v.is_integer() else f'{v:.2f}'\n"
        "    return f'{v / 1000:.1f}K'\n"
        "def receipt(amount: float) -> str:\n    return f'{_compact(amount)} SAR'\n"
    ),
    "compact-scale-reversed-op": (
        "def _compact(v: float) -> str:\n"
        "    if 1000 <= abs(v):\n        return f'{v / 1000:.1f}K'\n"
        "    out = f'{v:.0f}'\n"
        "    return out\n"
        "def receipt(amount: float) -> str:\n    return f'{_compact(amount)} SAR'\n"
    ),
    "comprehension-shadows-local": (
        "def receipt(amount: float) -> list[str]:\n"
        "    text = str(amount)\n"
        "    return [f'SAR {text}' for text in ['1,000', '2,000']]\n"
    ),
    "lambda-shadows-local": (
        "def receipt(amount: float) -> str:\n"
        "    text = str(amount)\n"
        "    fmt = lambda text: f'SAR {text}'\n"
        "    return fmt('1,000')\n"
    ),
    "lambda-walrus-shadows-local": (
        "def receipt(amount: float) -> str:\n"
        "    text = str(amount)\n"
        "    fmt = lambda: (text := f'{amount:,.2f}', f'SAR {text}')[1]\n"
        "    return fmt()\n"
    ),
    "class-body-shadows-module": ("text = str(1.5)\nclass Config:\n    text = '1,000'\n    label = f'SAR {text}'\n"),
    "walrus-rebinds-local": (
        "def receipt(amount: float) -> str:\n"
        "    text = str(amount)\n"
        "    if (text := f'{amount:,.2f}'):\n        return f'SAR {text}'\n"
        "    return ''\n"
    ),
    "match-rebinds-local": (
        "def receipt(amount: float, label: str) -> str:\n"
        "    text = str(amount)\n"
        "    match label:\n        case text:\n            return f'SAR {text}'\n"
    ),
    "starred-arg-stops-positional-binding": (
        "def _fmt(a, b, c):\n    return str(b)\n"
        "def receipt(pair: tuple[str, str], amount: float) -> str:\n    return f'SAR {_fmt(*pair, amount)}'\n"
    ),
    "round-starred-rest": (
        "def receipt(amount: float, rest: tuple[int, ...]) -> str:\n    return f'SAR {round(amount, *rest)}'\n"
    ),
    "compact-scale-mixed-ifexp": (
        "def _compact(v: float) -> str:\n"
        "    if abs(v) >= 1000:\n        return f'{v / 1000:.1f}K'\n"
        "    return str(int(v)) if v.is_integer() else f'{v:.2f}'\n"
        "def receipt(amount: float) -> str:\n    return f'{_compact(amount)} SAR'\n"
    ),
    "compact-scale-inline-ifexp": (
        "def _compact(v: float) -> str:\n"
        "    return f'{v / 1000:.1f}K' if abs(v) >= 1000 else f'{v:.0f}'\n"
        "def receipt(amount: float) -> str:\n    return f'{_compact(amount)} SAR'\n"
    ),
}


@pytest.mark.parametrize("text", [pytest.param(text, id=name) for name, text in _UNGROUPED.items()])
def test_reports_a_fixed_point_amount_without_separators(text: str) -> None:
    [finding] = NoUngroupedCurrency().check(_PATH, _shown(text))
    assert _GROUPED in finding.message


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _UNGROUPED_EXPRS.items()])
def test_reports_ungrouped_formatted_expressions(source: str) -> None:
    [finding] = NoUngroupedCurrency().check(_PATH, source)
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
