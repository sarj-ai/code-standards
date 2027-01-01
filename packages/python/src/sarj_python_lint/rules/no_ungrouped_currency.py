import ast
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._declared_types import DeclaredTypes
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_CODE: Final = r"(?:SAR|USD|EUR|GBP|AED|KWD|BHD|QAR|OMR|EGP|JOD)"
_GAP: Final = r"[^\S\n]*"
_ARABIC: Final = r"(?:ريالا?ً?|ر\.س|دولار)"
_MENTIONS_CURRENCY: Final = re.compile(rf"[$€£¥₹﷼⃁]|{_CODE}|{_ARABIC}")
_CURRENCY_BEFORE: Final = re.compile(rf"(?:[$€£¥₹﷼⃁]|(?<![\w/→]){_CODE}){_GAP}\Z")
_CURRENCY_AFTER: Final = re.compile(rf"{_GAP}(?:[€﷼⃁]|(?:{_CODE}|{_ARABIC})(?!\w|/{_CODE}))")
_NOT_AN_AMOUNT_AFTER: Final = re.compile(
    r"\s*(?:[%$^\\]|(?:[KMBT]|bn|mn|mm|million|billion|trillion|thousand|ألف|مليون|مليار)(?!\w))", re.IGNORECASE
)
_RATE_BEFORE_NUMBER: Final = re.compile(rf"(?:=|(?<![\w.,])1(?:\.0+)?\s*{_CODE}\s*(?:≈|:|is|equals))\s*$")
_RATE_BEFORE_CURRENCY: Final = re.compile(r"(?:^|(?<![\w.,])1(?:\.0+)?\s*[^\W\d]*)\s*=\s*\S+\s*$")
_FIXED_POINT: Final = re.compile(r"[-+ ]?0?(?:\.\d+)?[fF]")
_LOGGER: Final = re.compile(r"(?:^|_)(?:log|logger|logging)$", re.IGNORECASE)
_UNGROUPED: Final = (
    "This amount has no thousands separators, so a large one reads like 1234567.50. Add a comma to the format, as in "
    "`:,.2f`, or call the shared money formatter."
)
_RAW_FLOAT: Final = (
    "A float without a format reads 50.0 for fifty and 1234567.5 for a large amount. Give it separators and the decimals "
    "this amount needs, as in `:,.2f`, or call the shared money formatter."
)
_PATH: Final = "app/receipts.py"
_BODY: Final = """\
def receipt(amount: float) -> str:
    return f"Paid SAR {{amount{spec}}}"
"""


@final
class NoUngroupedCurrency(Rule):
    id = "no-ungrouped-currency"
    code = "SARJ867"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Show money with thousands separators, not as a raw float or a bare `:.2f`.",
        rationale=(
            "An f-string writes a float the way Python does: fifty riyals become `SAR 50.0`. The format `:.2f` fixes "
            "the decimals, but a large amount still reads `SAR 1234567.50`, where a missing digit is easy to overlook."
        ),
        remediation=(
            "Add a comma to the format, as in `{amount:,.2f}`; it does not change the rounding. For a float without a "
            "format, also choose the decimals: two for riyals, three for Kuwaiti dinars, more for a cost below one "
            "cent. If the app has a money formatter, call that. There is no autofix because a program may read the text back."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an f-string value directly beside a currency sign or code. The codes are SAR, USD, EUR, GBP, "
                "AED, KWD, BHD, QAR, OMR, EGP and JOD, and the Arabic words for riyal and dollar after the number."
            ),
            (
                "A value without a format is reported only when its declared type is `float`, also through a function "
                "or class in another file of the project. `Decimal`, `int` and unknown types are silent."
            ),
            (
                "Does not follow an amount that is turned into text first, `str.format()`, `%` formatting, or a "
                "currency held in a variable. A computed value such as `{a + b}` is silent without a format. A negative amount still shows its minus sign after the currency."
            ),
            (
                "Skips scaled amounts such as `$1.2M`, exchange rates such as `1 USD = 3.75 SAR`, calls on a logger, "
                "tests, test support code, generated files and files below `scripts`. Text that only a program reads, "
                "such as a product feed, is reported too."
            ),
        ),
        examples={
            "raw-float": RuleExample(
                title="A receipt for fifty riyals says SAR 50.0",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(spec="")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "grouped": RuleExample(
                title="The format sets the decimals and the separators",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(spec=":,.2f")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not _MENTIONS_CURRENCY.search(context.source) or context.generated or _is_internal(path):
            return []
        types = DeclaredTypes(context)
        return [
            Diagnostic(path, value.lineno, value.col_offset + 1, self.code, message, severity=Severity.WARNING)
            for text in context.nodes(ast.JoinedStr)
            for value in _amounts(text)
            if (message := _problem(value, types)) is not None and not _is_logged(text, context)
        ]


def _is_internal(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path) or "scripts" in path.parts


def _amounts(text: ast.JoinedStr) -> Iterator[ast.FormattedValue]:
    for index, value in enumerate(text.values):
        if isinstance(value, ast.FormattedValue) and _shows_money(
            before=_fixed_text(text, index - 1), after=_fixed_text(text, index + 1)
        ):
            yield value


def _fixed_text(text: ast.JoinedStr, index: int) -> str:
    match text.values[index : index + 1] if index >= 0 else []:
        case [ast.Constant(value=str() as fixed)]:
            return fixed
        case _:
            return ""


def _shows_money(*, before: str, after: str) -> bool:
    if _CURRENCY_BEFORE.search(before):
        return not _NOT_AN_AMOUNT_AFTER.match(after) and not _RATE_BEFORE_CURRENCY.search(before)
    return _CURRENCY_AFTER.match(after) is not None and not _RATE_BEFORE_NUMBER.search(before)


def _problem(value: ast.FormattedValue, types: DeclaredTypes) -> str | None:
    match value.format_spec:
        case None if value.conversion == -1:
            known = types.of(value.value)
            return _RAW_FLOAT if known is not None and known.head == "float" else None
        case ast.JoinedStr(values=[ast.Constant(value=str() as spec)]) if _FIXED_POINT.fullmatch(spec):
            return _UNGROUPED
        case _:
            return None


def _is_logged(text: ast.JoinedStr, context: PythonFileContext) -> bool:
    node: ast.AST | None = text
    while node is not None and not isinstance(node, ast.stmt):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name) | ast.Attribute(attr=name))) if _LOGGER.search(
                name
            ):
                return True
            case _:
                node = context.parents.get(node)
    return False
