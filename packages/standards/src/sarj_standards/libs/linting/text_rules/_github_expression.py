import re
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Iterable


_EXPRESSION_RE: Final = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
_TEXT_RE: Final = re.compile(r"(?<!\[)'(?:[^']|'')*'")
_CALL_RE: Final = re.compile(r"(\w+)\s*\((.*)\)", re.DOTALL)
_SECRET_RE: Final = re.compile(r"secrets\b(?:\s*\.\s*([\w-]+)|\['([\w-]+)'\])?", re.IGNORECASE)
_BOOLEAN_CALLS: Final = frozenset({"contains", "endswith", "startswith"})
_COMPARISONS: Final = ("==", "!=", "<", ">")
_UNKNOWN_NAME: Final = "*"


def secrets_in_value(text: str) -> frozenset[str]:
    return _secrets_in_any(_TEXT_RE.sub("''", match.group(1)) for match in _EXPRESSION_RE.finditer(text))


def _secrets_in_result(expression: str) -> frozenset[str]:
    expression = expression.strip()
    alternatives = split_expression(expression, "||")
    if len(alternatives) > 1:
        return _secrets_in_any(alternatives)
    expression = split_expression(expression, "&&")[-1].strip()
    if any(len(split_expression(expression, sign)) > 1 for sign in _COMPARISONS):
        return frozenset()
    if expression.startswith("("):
        return _secrets_in_result(expression[1:-1])
    if (call := _CALL_RE.fullmatch(expression)) is not None:
        return frozenset() if call[1].lower() in _BOOLEAN_CALLS else _secrets_in_any(split_expression(call[2], ","))
    if (secret := _SECRET_RE.match(expression)) is None:
        return frozenset()
    return frozenset({(secret[1] or secret[2] or _UNKNOWN_NAME).upper()})


def _secrets_in_any(expressions: Iterable[str]) -> frozenset[str]:
    return frozenset[str]().union(*map(_secrets_in_result, expressions))


def split_expression(expression: str, separator: str) -> list[str]:
    parts: list[str] = []
    depth = start = 0
    for index, character in enumerate(expression):
        depth += (character in "([") - (character in ")]")
        if depth == 0 and expression.startswith(separator, index):
            parts.append(expression[start:index])
            start = index + len(separator)
    return [*parts, expression[start:]]
