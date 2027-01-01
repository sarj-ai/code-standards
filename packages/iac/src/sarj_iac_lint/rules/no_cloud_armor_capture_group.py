from dataclasses import dataclass
from itertools import pairwise
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_rule_contracts import TextEdit, apply_edits

from sarj_iac_lint._hcl import literal_string, physical_lines, template_pieces, tokens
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
from sarj_iac_lint.terraform import terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_POLICY_RESOURCES = frozenset(
    {
        "google_compute_security_policy",
        "google_compute_security_policy_rule",
        "google_compute_region_security_policy",
        "google_compute_region_security_policy_rule",
    }
)
_MATCHES_RE = re.compile(r"""\.matches\(\s*(?:'(?P<single>(?:[^'\\]|\\.)*)'|"(?P<double>(?:[^"\\]|\\.)*)")\s*\)""")
_CEL_ESCAPE_RE = re.compile(r"\\(.)")
_FIRST_PLACEHOLDER: Final = 0xF0000
_NAMED_GROUP_PREFIXES = ("?P<", "?<")
_NAMED_GROUP_RE = re.compile(r"\(\?P?<[A-Za-z0-9_]+>")
_RE2_FLAG_GROUP_RE = re.compile(r"\(\?(?:[imsU]+(?:-[imsU]+)?|-[imsU]+)(?P<term>[:)])")
_RE2_POSIX_CLASS_RE = re.compile(r"\[:\^?[A-Za-z]+:\]")
_HEREDOC_HEADER_RE = re.compile(r"<<-?([^\W\d][\w-]*)\r?\n")
_HCL_SIMPLE_ESCAPES: Final = MappingProxyType({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"})
_CEL_SAFE_ESCAPES = frozenset({"\\", "'", '"'})
_RE2_UNSAFE_ESCAPES = frozenset({"1", "2", "3", "4", "5", "6", "7", "8", "9", "Q", "k", "g"})
_SHORT_UNICODE_ESCAPE_LEN = 6
_LONG_UNICODE_ESCAPE_LEN = 10
_TRIPLE_QUOTE_LENGTH = 3
_EXAMPLE = (
    'resource "google_compute_security_policy" "edge" {\n'
    '  name = "edge"\n\n'
    "  rule {\n"
    '    action   = "deny(403)"\n'
    "    priority = 1000\n\n"
    "    match {\n"
    "      expr {\n"
    "        expression = \"request.path.matches('^/api/(%s)/')\"\n"
    "      }\n"
    "    }\n"
    "  }\n"
    "}\n"
)


@dataclass(frozen=True, slots=True)
class _Point:
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class _MappedChar:
    char: str
    start: int
    end: int
    unicode_escape: bool = False


@dataclass(frozen=True, slots=True)
class _DecodedText:
    text: str
    mapped: tuple[_MappedChar, ...]


@dataclass(frozen=True, slots=True)
class _CelLiteral:
    start: int
    end: int
    quote: str


@dataclass(frozen=True, slots=True)
class _CelStringStart:
    prefixed: bool
    is_raw: bool
    quote_pos: int


@dataclass(frozen=True, slots=True)
class _CelStringScan:
    next_pos: int
    literal: _CelLiteral | None


@dataclass(frozen=True, slots=True)
class _GroupOpenStep:
    edit: TextEdit | None
    next_pos: int
    paren_delta: int


class _PatternState:
    __slots__ = ("cursor", "in_class", "open_parens")

    def __init__(self) -> None:
        self.cursor = 0
        self.in_class = False
        self.open_parens = 0


@final
class NoCloudArmorCaptureGroup(Rule):
    id = "no-cloud-armor-capture-group"
    code = "SARJ238"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Use non-capturing groups in Cloud Armor matches() patterns.",
        rationale=(
            "Cloud Armor rejects a rule whose matches() pattern contains a capturing group with Error 400 when the "
            "rule is created or updated. terraform validate and the provider accept the expression, so the defect "
            "first fails the apply in an environment."
        ),
        remediation="Write each group as (?:...) instead of (...) or a named (?P<name>...) group.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Checks expr.expression in Google security policy resources and their rule resources in native and JSON Terraform files.",
            "Reads quoted matches() arguments; patterns built by concatenation or Terraform interpolation are not inspected.",
            "The safe fix rewrites capturing groups in literal native .tf strings and plain heredocs, skipping .tf.json, interpolated or non-literal expressions, backreferences, unbalanced patterns, and ambiguous escapes.",
        ),
        examples={
            "capturing-group": RuleExample(
                title="The API rejects the capturing group at apply",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _EXAMPLE % "traces|observations"},
                fixed_files={"main.tf": _EXAMPLE % "?:traces|observations"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "non-capturing-group": RuleExample(
                title="A non-capturing group applies",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _EXAMPLE % "?:traces|observations"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if "matches" not in source or "security_policy" not in source:
            return []
        try:
            blocks = terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                expression.line,
                expression.col,
                self.code,
                f"Cloud Armor rejects the capturing group in matches('{pattern}') at apply; write the group as (?:...).",
            )
            for block in blocks
            if block.type == "resource" and block.labels[:1] and block.labels[0] in _POLICY_RESOURCES
            for expression in _expressions(block)
            for pattern in _capturing_patterns(expression.value)
        ]


def _expressions(block: Block) -> Iterator[Attribute]:
    for child in block.blocks:
        if child.type == "expr" and (expression := child.attribute("expression")) is not None:
            yield expression
        yield from _expressions(child)


def _capturing_patterns(value: str) -> Iterator[str]:
    pieces = template_pieces(value.strip())
    placeholders = {_FIRST_PLACEHOLDER + index: piece for index, piece in enumerate(pieces) if index % 2}
    text = "".join(chr(_FIRST_PLACEHOLDER + index) if index % 2 else piece for index, piece in enumerate(pieces))
    for pattern in _patterns(text):
        if _has_capture_group(pattern):
            yield pattern.translate(placeholders)
    for piece in placeholders.values():
        yield from _capturing_patterns(piece[len("${") : -1])


def _patterns(text: str) -> Iterator[str]:
    if text.startswith("<<"):
        cel = text.partition("\n")[2].rpartition("\n")[0]
    else:
        decoded = literal_string(text)
        cel = decoded if decoded is not None else text.strip('"').replace('\\"', '"').replace("\\\\", "\\")
    for match in _MATCHES_RE.finditer(cel):
        raw = match.group("single") if match.group("single") is not None else match.group("double")
        yield _CEL_ESCAPE_RE.sub(r"\1", raw)


def _has_capture_group(pattern: str) -> bool:
    index = 0
    in_class = False
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            index += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
            if pattern[index + 1 : index + 2] == "]":
                index += 1
        elif char == "(":
            following = pattern[index + 1 :]
            if not following.startswith("?") or following.startswith(_NAMED_GROUP_PREFIXES):
                return True
        index += 1
    return False


def cloud_armor_capture_group_edits(path: Path, source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    if not diagnostics or path.suffix.lower() != ".tf":
        return []
    try:
        parsed_blocks = terraform_blocks(path, source)
    except ValueError:
        return []
    allowed = {_Point(finding.line, finding.col) for finding in diagnostics}
    offsets = _line_offsets(source)
    edits: list[TextEdit] = []
    rewritten_points: set[_Point] = set()
    for expression in _policy_expressions(parsed_blocks):
        point = _Point(expression.line, expression.col)
        if point not in allowed:
            continue
        expr_edits = _expression_edits(source, offsets, expression)
        if expr_edits:
            edits.extend(expr_edits)
            rewritten_points.add(point)
    return _verified_edits(path, source, edits, rewritten_points)


def _line_offsets(source: str) -> list[int]:
    offsets = [0]
    for line in physical_lines(source, keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets


def _policy_expressions(parsed_blocks: Sequence[Block]) -> Iterator[Attribute]:
    for block in parsed_blocks:
        if block.type == "resource" and block.labels[:1] and block.labels[0] in _POLICY_RESOURCES:
            yield from _expressions(block)


def _verified_edits(
    path: Path, source: str, edits: Sequence[TextEdit], rewritten_points: Collection[_Point]
) -> list[TextEdit]:
    if not edits:
        return []
    ordered = sorted(set(edits), key=lambda item: (item.start, item.end))
    if any(previous.end > current.start for previous, current in pairwise(ordered)):
        return []
    fixed = apply_edits(source, ordered)
    rule = NoCloudArmorCaptureGroup()
    before_points = {_Point(finding.line, finding.col) for finding in rule.check(path, source)}
    after_points = {_Point(finding.line, finding.col) for finding in rule.check(path, fixed)}
    if not after_points.isdisjoint(rewritten_points) or not after_points.issubset(before_points):
        return []
    return ordered


def _expression_edits(source: str, offsets: Sequence[int], expression: Attribute) -> list[TextEdit]:
    if (decoded := _decode_hcl_expression(source, offsets, expression)) is None:
        return []
    matches = _cel_matches_literals(decoded.text)
    if not matches:
        return []
    edits: list[TextEdit] = []
    for literal in matches:
        if (pattern_data := _decode_cel_pattern(decoded, literal)) is None or (
            pattern_edits := _pattern_edits(source, pattern_data)
        ) is None:
            return []
        edits.extend(pattern_edits)
    return edits


def _decode_hcl_expression(source: str, offsets: Sequence[int], expression: Attribute) -> _DecodedText | None:
    if not 1 <= expression.line < len(offsets) or expression.col < 1:
        return None
    attr_start = offsets[expression.line - 1] + expression.col - 1
    if not source.startswith(expression.name, attr_start):
        return None
    cursor = attr_start + len(expression.name)
    while cursor < len(source) and source[cursor] in " \t":
        cursor += 1
    if cursor >= len(source) or source[cursor] != "=":
        return None
    cursor += 1
    while cursor < len(source) and source[cursor] in " \t":
        cursor += 1
    raw = expression.value.strip()
    if not raw or not source.startswith(raw, cursor) or "${" in raw or "%{" in raw:
        return None
    try:
        if tokens(raw) != (raw,):
            return None
    except ValueError:
        return None
    if raw.startswith('"') and raw.endswith('"'):
        return None if literal_string(raw) is None else _decode_hcl_quoted(raw, cursor)
    if raw.startswith("<<"):
        return _decode_hcl_heredoc(raw, cursor)
    return None


def _decode_hcl_quoted(raw: str, val_start: int) -> _DecodedText | None:
    mapped: list[_MappedChar] = []
    index = 1
    limit = len(raw) - 1
    while index < limit:
        char = raw[index]
        if char != "\\":
            mapped.append(_MappedChar(char, val_start + index, val_start + index + 1))
            index += 1
            continue
        if index + 1 >= limit:
            return None
        esc = raw[index + 1]
        if (simple := _HCL_SIMPLE_ESCAPES.get(esc)) is not None:
            mapped.append(_MappedChar(simple, val_start + index, val_start + index + 2))
            index += 2
            continue
        span_len = _SHORT_UNICODE_ESCAPE_LEN if esc == "u" else _LONG_UNICODE_ESCAPE_LEN if esc == "U" else 0
        if span_len and index + span_len <= limit:
            codepoint = int(raw[index + 2 : index + span_len], 16)
            mapped.append(
                _MappedChar(chr(codepoint), val_start + index, val_start + index + span_len, unicode_escape=True)
            )
            index += span_len
            continue
        return None
    return _DecodedText("".join(item.char for item in mapped), tuple(mapped))


def _decode_hcl_heredoc(raw: str, val_start: int) -> _DecodedText | None:
    if (header := _HEREDOC_HEADER_RE.match(raw)) is None:
        return None
    body_start = header.end()
    last_newline = raw.rfind("\n")
    if last_newline < body_start:
        return None
    marker = header.group(1)
    closing = raw[last_newline + 1 :]
    if closing.strip() != marker or (not raw.startswith("<<-") and closing != marker):
        return None
    body = raw[body_start:last_newline]
    mapped = tuple(
        _MappedChar(char, val_start + body_start + offset, val_start + body_start + offset + 1)
        for offset, char in enumerate(body)
    )
    return _DecodedText(body, mapped)


def _cel_matches_literals(cel: str) -> list[_CelLiteral] | None:
    expected = [
        _CelLiteral(match.start("single"), match.end("single"), "'")
        if match.group("single") is not None
        else _CelLiteral(match.start("double"), match.end("double"), '"')
        for match in _MATCHES_RE.finditer(cel)
    ]
    if not expected:
        return []
    plain_strings = _cel_plain_string_literals(cel)
    if plain_strings is None or any(item not in plain_strings for item in expected):
        return None
    return expected


def _cel_plain_string_literals(cel: str) -> set[_CelLiteral] | None:
    found: set[_CelLiteral] = set()
    index = 0
    length = len(cel)
    while index < length:
        if cel.startswith("//", index):
            newline = cel.find("\n", index + 2)
            index = length if newline < 0 else newline + 1
            continue
        if (quote_start := _cel_string_start(cel, index)) is None:
            index += 1
            continue
        if (scanned := _scan_cel_string(cel, quote_start)) is None:
            return None
        index = scanned.next_pos
        if scanned.literal is not None:
            found.add(scanned.literal)
    return found


def _cel_string_start(cel: str, index: int) -> _CelStringStart | None:
    char = cel[index]
    if char in {"'", '"'}:
        return _CelStringStart(prefixed=False, is_raw=False, quote_pos=index)
    if char not in {"r", "R", "b", "B"} or (index > 0 and (cel[index - 1].isalnum() or cel[index - 1] == "_")):
        return None
    probe = index + 1
    if probe < len(cel) and cel[probe] in {"r", "R", "b", "B"} and cel[probe].lower() != char.lower():
        probe += 1
    if probe < len(cel) and cel[probe] in {"'", '"'}:
        return _CelStringStart(prefixed=True, is_raw="r" in cel[index:probe].lower(), quote_pos=probe)
    return None


def _scan_cel_string(cel: str, start: _CelStringStart) -> _CelStringScan | None:
    quote = cel[start.quote_pos]
    triple = cel.startswith(quote * _TRIPLE_QUOTE_LENGTH, start.quote_pos)
    delimiter = quote * _TRIPLE_QUOTE_LENGTH if triple else quote
    body_start = start.quote_pos + len(delimiter)
    cursor = body_start
    length = len(cel)
    while cursor < length:
        if not start.is_raw and cel[cursor] == "\\":
            cursor += 2
            continue
        if cel.startswith(delimiter, cursor):
            literal = None if (triple or start.prefixed) else _CelLiteral(body_start, cursor, quote)
            return _CelStringScan(next_pos=cursor + len(delimiter), literal=literal)
        cursor += 1
    return None


def _decode_cel_pattern(decoded: _DecodedText, literal: _CelLiteral) -> _DecodedText | None:
    cel = decoded.text
    mapped = decoded.mapped
    if (
        literal.start < 1
        or literal.end >= len(mapped)
        or any(mapped[pos].unicode_escape for pos in range(literal.start - 1, literal.end + 1))
        or "\n" in cel[literal.start : literal.end]
        or "\r" in cel[literal.start : literal.end]
    ):
        return None
    result: list[_MappedChar] = []
    index = literal.start
    while index < literal.end:
        if cel[index] != "\\":
            result.append(mapped[index])
            index += 1
            continue
        if index + 1 >= literal.end or cel[index + 1] not in _CEL_SAFE_ESCAPES:
            return None
        result.append(_MappedChar(cel[index + 1], mapped[index].start, mapped[index + 1].end))
        index += 2
    return _DecodedText("".join(item.char for item in result), tuple(result))


def _pattern_edits(source: str, decoded: _DecodedText) -> list[TextEdit] | None:
    edits: list[TextEdit] = []
    state = _PatternState()
    while state.cursor < len(decoded.text):
        if not _step_pattern(source, decoded, state, edits):
            return None
    return None if (state.in_class or state.open_parens != 0) else edits


def _step_pattern(source: str, decoded: _DecodedText, state: _PatternState, edits: list[TextEdit]) -> bool:
    pattern = decoded.text
    char = pattern[state.cursor]
    if char == "\\":
        return _step_escape(pattern, state)
    if state.in_class:
        _advance_char_class(pattern, state)
        return True
    if char == "[":
        state.in_class = True
        state.cursor = _enter_char_class(pattern, state.cursor)
        return True
    if char == "]":
        return False
    if char == ")":
        if state.open_parens == 0:
            return False
        state.open_parens -= 1
        state.cursor += 1
        return True
    if char == "(":
        return _step_group_open(source, decoded, state, edits)
    state.cursor += 1
    return True


def _step_escape(pattern: str, state: _PatternState) -> bool:
    if state.cursor + 1 >= len(pattern) or (not state.in_class and pattern[state.cursor + 1] in _RE2_UNSAFE_ESCAPES):
        return False
    state.cursor += 2
    return True


def _step_group_open(source: str, decoded: _DecodedText, state: _PatternState, edits: list[TextEdit]) -> bool:
    if (opened := _group_open_edit(source, decoded.text, decoded.mapped, state.cursor)) is None:
        return False
    state.open_parens += opened.paren_delta
    state.cursor = opened.next_pos
    if opened.edit is not None:
        edits.append(opened.edit)
    return True


def _enter_char_class(pattern: str, index: int) -> int:
    cursor = index + 1
    if cursor < len(pattern) and pattern[cursor] == "^":
        cursor += 1
    if cursor < len(pattern) and pattern[cursor] == "]":
        cursor += 1
    return cursor


def _advance_char_class(pattern: str, state: _PatternState) -> None:
    index = state.cursor
    if (
        pattern[index] == "["
        and pattern[index + 1 : index + 2] == ":"
        and (posix := _RE2_POSIX_CLASS_RE.match(pattern, index)) is not None
    ):
        state.cursor = posix.end()
        return
    if pattern[index] == "]":
        state.in_class = False
    state.cursor = index + 1


def _group_open_edit(source: str, pattern: str, mapped: Sequence[_MappedChar], index: int) -> _GroupOpenStep | None:
    if index + 1 >= len(pattern):
        return None
    if pattern[index + 1] != "?":
        span = mapped[index]
        if span.end - span.start != 1 or source[span.start : span.end] != "(":
            return None
        return _GroupOpenStep(TextEdit(span.start, span.end, "(?:"), index + 1, 1)
    if pattern.startswith("?:", index + 1):
        return _GroupOpenStep(None, index + 3, 1)
    if pattern.startswith(_NAMED_GROUP_PREFIXES, index + 1):
        if (named := _NAMED_GROUP_RE.match(pattern, index)) is None:
            return None
        start_offset = mapped[index].start
        end_offset = mapped[named.end() - 1].end
        if source[start_offset:end_offset] != named.group(0):
            return None
        return _GroupOpenStep(TextEdit(start_offset, end_offset, "(?:"), named.end(), 1)
    if (flags := _RE2_FLAG_GROUP_RE.match(pattern, index)) is not None:
        return _GroupOpenStep(None, flags.end(), 0 if flags.group("term") == ")" else 1)
    return None
