from dataclasses import dataclass
import json
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import blocks, literal_string, located_tokens, physical_lines
from sarj_iac_lint.json_boundary import is_object_list, is_object_mapping, parse_json
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Token

_ESCAPED_JSON: Final = re.compile(r'"\s*[\[{].*\\"')
_IDENTIFIER: Final = re.compile(r"(?!(?:for|null|true|false)\b)[A-Za-z_][A-Za-z0-9_]*")
_REWRITTEN_BY_JSONENCODE: Final = re.compile(r"[<>&\u2028\u2029\x00-\x1f\x7f]|[$%]\{")
_WITHOUT_FUNCTIONS: Final = frozenset({"variable", "terraform"})


@dataclass(frozen=True, slots=True)
class _EscapedJson:
    token: Token
    replacement: str | None


def _origins(value: str) -> dict[str, str]:
    return {"main.tf": f"locals {{\n  allowed_origins = {value}\n}}\n"}


@final
class NoEscapedJson(Rule):
    id = "no-escaped-json"
    code = "SARJ270"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Write JSON values with jsonencode() instead of an escaped string.",
        rationale=(
            "Terraform passes an escaped JSON string on without reading it, so validate and plan accept a missing "
            "bracket or quote. The mistake shows up in the program or controller that parses the value."
        ),
        remediation="Replace the string with `jsonencode(...)` around the same list or object.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only complete quoted strings in .tf files that parse as a JSON object or list are reported.",
            "Strings with interpolation, heredocs and JSON that is already broken are not reported.",
            "Variable defaults and terraform blocks are skipped because functions are not allowed there.",
            "The fix applies only when jsonencode() returns exactly the same text.",
        ),
        examples={
            "escaped-list": RuleExample(
                title="Nothing checks the brackets and quotes",
                outcome=ExampleOutcome.MATCH,
                files=_origins(r'"[\"https://example.com\"]"'),
                fixed_files=_origins('jsonencode(["https://example.com"])'),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "metric-selector": RuleExample(
                title="Braces and quotes that are not JSON",
                outcome=ExampleOutcome.NO_MATCH,
                files=_origins(r'"{job=\"api\"}"'),
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf":
            return []
        return [
            Diagnostic(
                path,
                found.token.line,
                found.token.col,
                self.code,
                "write this JSON with jsonencode(); Terraform does not check the syntax of an escaped string",
                severity=DefaultLevel.WARNING,
            )
            for found in _escaped_json(source)
        ]


def _escaped_json(source: str) -> Iterator[_EscapedJson]:
    if '\\"' not in source:
        return
    skipped = [(block.line, block.end_line) for block in blocks(source) if block.type in _WITHOUT_FUNCTIONS]
    found = located_tokens(source)
    for index, token in enumerate(found):
        if (
            _ESCAPED_JSON.match(token.text) is None
            or any(first <= token.line <= last for first, last in skipped)
            or _is_key_or_decoded(found, index)
        ):
            continue
        text = literal_string(token.text)
        value = None if text is None else _json_container(text)
        if text is not None and value is not None:
            yield _EscapedJson(token, _same_text_call(text, value))


def _is_key_or_decoded(found: Sequence[Token], index: int) -> bool:
    before = [token.text for token in found[max(index - 2, 0) : index]]
    after = found[index + 1].text if index + 1 < len(found) else ""
    return after == "=" or (after == ":" and before[-1:] != ["?"]) or before == ["jsondecode", "("]


def _json_container(text: str) -> object | None:
    try:
        value = parse_json(text)
    except ValueError, RecursionError:
        return None
    return value if is_object_mapping(value) or is_object_list(value) else None


def _same_text_call(text: str, value: object) -> str | None:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if canonical != text or _REWRITTEN_BY_JSONENCODE.search(text) is not None:
        return None
    expression = _expression(value)
    return None if expression is None else f"jsonencode({expression})"


def _expression(value: object) -> str | None:
    if is_object_mapping(value):
        members = [(str(key), _expression(member)) for key, member in value.items()]
        if any(member is None for _, member in members):
            return None
        body = ", ".join(f"{_key(key)} = {member}" for key, member in members)
        return f"{{ {body} }}" if body else "{}"
    if is_object_list(value):
        items = [item for item in map(_expression, value) if item is not None]
        return f"[{', '.join(items)}]" if len(items) == len(value) else None
    return None if isinstance(value, float) else json.dumps(value, ensure_ascii=False)


def _key(name: str) -> str:
    return name if _IDENTIFIER.fullmatch(name) else json.dumps(name, ensure_ascii=False)


def escaped_json_edits(source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    allowed = {(diagnostic.line, diagnostic.col) for diagnostic in diagnostics}
    offsets = [0]
    for line in physical_lines(source, keepends=True):
        offsets.append(offsets[-1] + len(line))
    edits: list[TextEdit] = []
    for found in _escaped_json(source):
        token = found.token
        if found.replacement is not None and (token.line, token.col) in allowed:
            start = offsets[token.line - 1] + token.col - 1
            edits.append(TextEdit(start, start + len(token.text), found.replacement))
    return edits
