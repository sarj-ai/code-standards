import ast
from fractions import Fraction
from math import floor
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_iac_lint._hcl import call_arguments, structural_tokens, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block, StructuralToken


_EMPTY_SESSION = TerraformSession({})
_DASHBOARD = "google_monitoring_dashboard"
_IGNORED = frozenset({"all", "dashboard_json"})
_POSITION = re.compile(r'"?([xy]Pos)"?')
_NUMBER_OR_NAME = re.compile(r"\w+(?:\.\d+)?")
_INDEX_AND_VALUE = 2
_LONGEST_VALUE = 64
_CHOICES = frozenset({"if", "?"})
_ARITHMETIC = frozenset("()+-*/%")
_CLOSING: Final[Mapping[str, str]] = {"{": "}", "[": "]", "(": ")"}


def _dashboard(tiles: str) -> str:
    return (
        "locals {\n"
        '  charts = ["CPU", "Memory", "Requests", "Errors"]\n'
        "}\n\n"
        'resource "google_monitoring_dashboard" "service" {\n'
        "  dashboard_json = jsonencode({\n"
        '    displayName = "Service"\n'
        "    mosaicLayout = {\n"
        "      columns = 12\n"
        f"      tiles = [for i, title in local.charts : {tiles}]\n"
        "    }\n"
        "  })\n"
        "}\n"
    )


@final
class NoZeroDashboardPosition(Rule):
    id = "no-zero-dashboard-position"
    code = "SARJ295"
    documentation = RuleDocumentation(
        summary="Leave xPos and yPos out of a dashboard tile when they are 0.",
        rationale=(
            "Cloud Monitoring drops zero positions when it saves a dashboard. Terraform finds them missing on the next read "
            "and plans to add them again, so the plan never becomes empty. A release that checks for an empty plan after "
            "its apply fails every time."
        ),
        remediation=(
            "Leave the key out of tiles in the first column or row. Write the positions out, or merge the computed ones "
            "only where they are above 0. Don't set the key to null: jsonencode writes null into the JSON."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only modules that declare a google_monitoring_dashboard are checked, in .tf files, and only if at least one of its dashboards does not ignore changes of dashboard_json. Dashboards in JSON files, heredocs and templates are not read.",
            "A computed position is reported when it uses only numbers, floor() and the index of a surrounding for expression over a list or a range from 0, and the first element gets 0. Positions that read other values are skipped, and so are computed ones where the for expression contains an if or a conditional.",
            "A zero that a later expression removes again is still reported. Other dashboard fields with the value 0 are not checked.",
        ),
        examples={
            "computed-position": RuleExample(
                title="The first tile of each row gets xPos = 0",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": _dashboard("{ xPos = i % 2 * 6, yPos = 1 + floor(i / 2) * 4, width = 6, height = 4 }")
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "merged-position": RuleExample(
                title="Only tiles in the second column get xPos",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": _dashboard(
                        "merge(\n"
                        "        { yPos = 1 + floor(i / 2) * 4, width = 6, height = 4 },\n"
                        "        i % 2 == 0 ? {} : { xPos = 6 },\n"
                        "      )"
                    )
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix != ".tf" or "Pos" not in source or is_terraform_override(path):
            return []
        try:
            here = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        if not any(
            block.type == "resource" and block.labels[:1] == (_DASHBOARD,) and not _ignores_changes(block)
            for block in self.session.blocks(path) or here
        ):
            return []
        return [
            Diagnostic(
                path,
                position.line,
                position.col,
                self.code,
                f"Cloud Monitoring drops a zero {position.axis}, so every later plan adds it again. Leave {position.axis} out of this tile.",
            )
            for position in _zero_positions(structural_tokens(source))
        ]


def _ignores_changes(dashboard: Block) -> bool:
    lifecycle = dashboard.child("lifecycle")
    ignored = None if lifecycle is None else lifecycle.attribute("ignore_changes")
    return ignored is not None and not _IGNORED.isdisjoint(tokens(ignored.value))


class _Position(NamedTuple):
    axis: str
    line: int
    col: int


class _Scope(NamedTuple):
    closing: str
    names: frozenset[str]
    counter: str | None


def _zero_positions(toks: Sequence[StructuralToken]) -> list[_Position]:
    found: list[_Position] = []
    scopes: list[_Scope] = []
    for at, token in enumerate(toks):
        if token.text in _CLOSING:
            scopes.append(_scope(toks, at))
        elif scopes and token.text == scopes[-1].closing:
            scopes.pop()
        elif (axis := _axis(toks, at)) is not None and _is_zero(_value(toks, at + 2), scopes):
            found.append(_Position(axis, token.line, token.col))
    return found


def _axis(toks: Sequence[StructuralToken], at: int) -> str | None:
    key = _POSITION.fullmatch(toks[at].text)
    if key is None or at == 0 or at + 2 >= len(toks) or toks[at + 1].text not in {"=", ":"}:
        return None
    starts_member = toks[at].after_newline or toks[at - 1].text in {"{", ","}
    return key[1] if starts_member else None


def _scope(toks: Sequence[StructuralToken], start: int) -> _Scope:
    closing = _CLOSING[toks[start].text]
    if start + 1 >= len(toks) or toks[start + 1].text != "for" or toks[start].text == "(":
        return _Scope(closing, frozenset(), None)
    names: list[str] = []
    at = start + 2
    while at < len(toks) and toks[at].text != "in":
        if toks[at].text != ",":
            names.append(toks[at].text)
        at += 1
    collection = _until(toks, at + 1, frozenset({":"}))
    body = _until(toks, at + 2 + len(collection), frozenset({closing}))
    counted = collection[:1] != ("{",) if len(names) == _INDEX_AND_VALUE else _range_from_zero(collection)
    return _Scope(closing, frozenset(names), names[0] if names and counted and _CHOICES.isdisjoint(body) else None)


def _range_from_zero(collection: tuple[str, ...]) -> bool:
    if collection[:1] != ("range",) or (arguments := call_arguments(collection)) is None:
        return False
    return len(arguments) == 1 or arguments[0] == ("0",)


def _until(toks: Sequence[StructuralToken], start: int, ends: frozenset[str]) -> tuple[str, ...]:
    depth = 0
    taken: list[str] = []
    for token in toks[start:]:
        if depth == 0 and token.text in ends:
            break
        depth += (token.text in _CLOSING) - (token.text in {"}", "]", ")"})
        taken.append(token.text)
    return tuple(taken)


def _value(toks: Sequence[StructuralToken], start: int) -> tuple[str, ...]:
    depth = 0
    taken: list[str] = []
    for offset, token in enumerate(toks[start : start + _LONGEST_VALUE]):
        if depth == 0 and (token.text in {",", "}"} or (offset and token.after_newline)):
            break
        depth += (token.text in _CLOSING) - (token.text in {"}", "]", ")"})
        taken.append(token.text)
    return tuple(taken)


def _is_zero(value: tuple[str, ...], scopes: Sequence[_Scope]) -> bool:
    if not 0 < len(value) < _LONGEST_VALUE or any(
        part not in _ARITHMETIC and _NUMBER_OR_NAME.fullmatch(part) is None for part in value
    ):
        return False
    first = " ".join("0" if _first_index(part, scopes) else part for part in value)
    try:
        expression = ast.parse(first, mode="eval").body
    except SyntaxError:
        return False
    return _evaluate(expression) == 0


def _first_index(name: str, scopes: Sequence[_Scope]) -> bool:
    binding = next((scope for scope in reversed(scopes) if name in scope.names), None)
    return binding is not None and binding.counter == name


def _evaluate(node: ast.expr) -> Fraction | None:
    match node:
        case ast.Constant(value=int() | float() as number):
            return Fraction(str(number))
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return None if (value := _evaluate(operand)) is None else -value
        case ast.Call(func=ast.Name(id="floor"), args=[argument], keywords=[]):
            return None if (value := _evaluate(argument)) is None else Fraction(floor(value))
        case ast.BinOp(left=left, op=operator, right=right):
            return _combine(_evaluate(left), operator, _evaluate(right))
        case _:
            return None


def _combine(left: Fraction | None, operator: ast.operator, right: Fraction | None) -> Fraction | None:
    if left is None or right is None:
        return None
    match operator:
        case ast.Add():
            return left + right
        case ast.Sub():
            return left - right
        case ast.Mult():
            return left * right
        case ast.Div() if right:
            return left / right
        case ast.Mod() if left >= 0 and right > 0:
            return left % right
        case _:
            return None
