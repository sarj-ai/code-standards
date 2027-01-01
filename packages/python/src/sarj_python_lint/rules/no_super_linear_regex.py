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
from sarj_python_lint.rules._api_contract import call_argument
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._regex_backtracking import UNREAD, Backtracking, Growth, find_backtracking
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


_FLAGS_POSITION: Final[Mapping[str, int]] = {
    "re.compile": 1,
    "re.search": 2,
    "re.match": 2,
    "re.fullmatch": 2,
    "re.findall": 2,
    "re.finditer": 2,
    "re.split": 3,
    "re.sub": 4,
    "re.subn": 4,
}
_MAX_PATTERN_STEPS: Final = 256
_MAX_JOINED_LENGTH: Final = 5_000
_PATH: Final = "app/amounts.py"
_BODY: Final = """\
import re

_AMOUNT_LABEL = re.compile(r"amount{spaces}$")


def ends_with_label(text: str) -> bool:
    return _AMOUNT_LABEL.search(text) is not None
"""
_CURRENCY_BODY: Final = """\
import re

_CURRENCIES = ("SAR", "USD")
_SPACES = r"\\s*"
_AMOUNT = re.compile(rf"\\d+{spaces}(?:{{'|'.join(_CURRENCIES)}})")


def amounts(text: str) -> list[str]:
    return _AMOUNT.findall(text)
"""
_NESTED: Final = """\
import re


def is_slug(text: str) -> bool:
    return re.fullmatch(r"{pattern}", text) is not None
"""


@final
class NoSuperLinearRegex(Rule):
    id = "no-super-linear-regex"
    code = "SARJ879"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not write a regular expression that retries the same characters in many ways.",
        rationale=(
            "When two repeats in a row can match the same character, a text that does not match makes Python try every "
            "way to divide the run between them. `\\s*:?\\s*$` on a few thousand spaces takes hundreds of milliseconds, "
            "three such repeats take seconds, and a repeat inside a repeat, such as `(?:\\w+-?)+$`, does not finish on "
            "fifty characters. Python holds the GIL all that time, so one long input stops the whole process."
        ),
        remediation=(
            "Let only one repeat match the character. Move the second one into the optional part: `\\s*(?::\\s*)?$`. Or "
            "make the first one possessive, `\\s*+:?\\s*$`, when giving characters back can never help the match. To "
            "drop spaces around a captured text, capture it with them and call `strip()`."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reads string literals, f-strings and `+` in calls to the standard `re` functions with known flags, and "
                "follows a name that is assigned once and never changed with `+=` or `global`. A part it cannot read, such as `{'|'.join(words)}`, "
                "counts as text that must be there, so a pattern whose unread part can be empty may be reported. "
                "Repeats on both sides of an unread character class or repeat count are not compared. Patterns joined "
                "from very many parts or longer than 5,000 characters, bytes, `%`, `format` and the `regex` package "
                "are not read."
            ),
            (
                "Reports two unbounded repeats of single characters when one character fits both and everything between "
                "them, and the rest of the pattern can still fail after them. Reports an unbounded group when one "
                "character fits its whole body in two ways. Repeats with an upper bound are ignored."
            ),
            (
                "Does not know how long the text can be. A pattern whose input is always short is reported too. "
                "`pattern.fullmatch(...)` on a compiled pattern counts only when the pattern itself can fail at its end."
            ),
            (
                "Silent after a lookahead that can limit the length, such as `(?=.{1,64}$)`, and inside atomic groups "
                "and lookarounds. A search that starts again at every character, as `\\s+$` does, is not reported. Tests, "
                "test support code and generated files are excluded."
            ),
        ),
        examples={
            "two-space-repeats": RuleExample(
                title="Both repeats can match the same spaces",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(spaces=r"\s*:?\s*")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "spaces-belong-to-the-colon": RuleExample(
                title="The second repeat starts only after a colon",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(spaces=r"\s*(?::\s*)?")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "spaces-around-an-optional-name": RuleExample(
                scenario="joined-pattern",
                title="Spaces in two parts of an f-string meet when the sign is missing",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _CURRENCY_BODY.format(spaces=r"{_SPACES}-?{_SPACES}")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "spaces-after-the-sign": RuleExample(
                scenario="joined-pattern",
                title="The second spaces in the f-string need the sign",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _CURRENCY_BODY.format(spaces=r"{_SPACES}(?:-{_SPACES})?")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "repeat-in-a-repeat": RuleExample(
                scenario="nested-repeat",
                title="A word can be divided between the repeats in many ways",
                outcome=ExampleOutcome.MATCH,
                files={"app/slugs.py": _NESTED.format(pattern="(?:[a-z]+-?)+")},
                focus_path="app/slugs.py",
                expected_count=1,
                public=True,
            ),
            "separated-words": RuleExample(
                scenario="nested-repeat",
                title="Each further word needs its own hyphen",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/slugs.py": _NESTED.format(pattern="[a-z]+(?:-[a-z]+)*-?")},
                focus_path="app/slugs.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        names = RuntimeNames(context)
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                message=_message(found),
                severity=Severity.WARNING,
            )
            for call in context.nodes(ast.Call)
            if (found := _backtracking(call, names)) is not None
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _message(found: Backtracking) -> str:
    parts = [part.replace(UNREAD, "{...}") for part in found.parts]
    if found.growth is Growth.EXPONENTIAL:
        return (
            f"`{parts[0]}` can match a run of {found.repeated!r} in many ways, so the time doubles with every few "
            "characters when the text does not match. Let only one repeat match that character."
        )
    first, second = parts
    possessive = (
        ""
        if first.endswith("?")
        else ", or make the first one possessive (add `+`) if it never has to give characters back"
    )
    return (
        f"`{first}` and the later `{second}` can both match {found.repeated!r}, so a long run of it that does not match "
        f"takes time that grows with at least the square of its length. Let only one repeat match that character{possessive}."
    )


def _backtracking(call: ast.Call, names: RuntimeNames) -> Backtracking | None:
    if not isinstance(call.func, ast.Name | ast.Attribute) or (function := names.qualified(call.func)) is None:
        return None
    position = _FLAGS_POSITION.get(function)
    if position is None or (pattern := _text(call_argument(call, 0, "pattern"), names)) is None:
        return None
    flags = _flags(call_argument(call, position, "flags"), names)
    return None if flags is None else find_backtracking(pattern, flags, whole=function == "re.fullmatch")


def _text(pattern: ast.expr | None, names: RuntimeNames) -> str | None:
    pending = [pattern]
    parts: list[str] = []
    for _ in range(_MAX_PATTERN_STEPS):
        if not pending:
            text = "".join(parts)
            return text if len(parts) == 1 or len(text) <= _MAX_JOINED_LENGTH else None
        match pending.pop():
            case ast.Constant(value=str() as value):
                parts.append(value)
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                pending.extend((right, left))
            case ast.JoinedStr(values=values):
                pending.extend(reversed(values))
            case ast.FormattedValue(value=value, conversion=-1, format_spec=None):
                pending.append(value)
            case ast.Name() as name if (
                len(names.declarations(name)) == 1 and (assigned := names.assigned_value(name)) is not None
            ):
                pending.append(assigned)
            case _:
                parts.append(UNREAD)
    return None


def _flags(node: ast.expr | None, names: RuntimeNames) -> int | None:
    match node:
        case ast.Constant(value=int() as value):
            return value
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            first, second = _flags(left, names), _flags(right, names)
            return None if first is None or second is None else first | second
        case ast.Name() | ast.Attribute():
            module, _, name = (names.qualified(node) or "").rpartition(".")
            flag = re.RegexFlag.__members__.get(name) if module in {"re", "re.RegexFlag"} else None
            return None if flag is None else int(flag)
        case None:
            return 0
        case _:
            return None
