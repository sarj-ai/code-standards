from bisect import bisect_left
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from io import StringIO
import json
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, NamedTuple

from sarj_iac_lint.json_boundary import parse_json


_HEADER_SCAN_LINES = 20


if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence


def physical_lines(source: str, *, keepends: bool = False) -> list[str]:
    lines = StringIO(source, newline="\n").readlines()
    if keepends:
        return lines
    return [line[:-2] if line.endswith("\r\n") else line.removesuffix("\n") for line in lines]


_MAX_BLOCK_DEPTH = 128
_PARENTHESIS_PAIR_LENGTH = 2
_MIN_CALL_TOKENS = 3
_SURROGATE_START = 0xD800
_SURROGATE_END = 0xDFFF


class _InvalidHCLSourceError(ValueError):  # sarj-noqa: SARJ542 -- Unwind invalid HCL to the parser boundary.
    pass


class _Span(NamedTuple):
    kind: str
    start: int
    end: int
    body_start: int = 0
    body_end: int = 0


@dataclass(frozen=True, slots=True)
class _LexicalDocument:
    values: tuple[_Span, ...]
    comments: tuple[_Span, ...]
    newlines: tuple[int, ...]
    complete: bool
    physical_newlines: tuple[int, ...]
    template_comments: tuple[_Span, ...]
    expressions: tuple[_Span, ...]


@dataclass(slots=True)
class _AnalysisCache:
    sources: frozenset[str]
    lexical: dict[str, _LexicalDocument] = field(default_factory=dict)
    parsed: dict[str, ParsedDocument | RejectedDocument] = field(default_factory=dict)


_ANALYSIS_CACHE: ContextVar[_AnalysisCache | None] = ContextVar("hcl_analysis_cache", default=None)


@contextmanager
def analysis_session(sources: Iterable[str]) -> Generator[None]:
    with _ANALYSIS_CACHE.set(_AnalysisCache(frozenset(sources))):
        yield


type _FrameKind = Literal["expression", "heredoc", "string"]


@dataclass(slots=True)
class _TemplateFrame:
    kind: _FrameKind
    start: int
    marker: str = ""
    body_start: int = 0
    braces: int = 0


_HEREDOC_START_RE = re.compile(r"<<-?([^\W\d][\w-]*)\r?\n")


@dataclass(slots=True)
class _HCLScanner:
    source: str
    index: int = 0
    complete: bool = True
    values: list[_Span] = field(default_factory=list)
    comments: list[_Span] = field(default_factory=list)
    newlines: list[int] = field(default_factory=list)
    stack: list[_TemplateFrame] = field(default_factory=list)
    template_comments: list[_Span] = field(default_factory=list)
    expressions: list[_Span] = field(default_factory=list)

    def scan(self) -> _LexicalDocument:
        while self.index < len(self.source):
            if len(self.stack) > _MAX_BLOCK_DEPTH:
                message = f"HCL nesting exceeds the supported depth of {_MAX_BLOCK_DEPTH}"
                raise ValueError(message)
            frame = self.stack[-1] if self.stack else None
            if frame is not None and frame.kind in {"string", "heredoc"}:
                self._template(frame)
            else:
                self._code(frame)
        if self.stack:
            self.complete = False
            frame = self.stack[0]
            self.values.append(_Span(frame.kind, frame.start, len(self.source), frame.body_start, len(self.source)))
        physical = tuple(match.start() for match in re.finditer(r"\n", self.source))
        return _LexicalDocument(
            tuple(self.values),
            tuple(self.comments),
            tuple(self.newlines),
            self.complete,
            physical,
            tuple(self.template_comments),
            tuple(self.expressions),
        )

    def _template(self, frame: _TemplateFrame) -> None:
        if (frame.kind == "heredoc" and self._finish_heredoc(frame)) or (
            frame.kind == "string" and self._quoted_character(frame)
        ):
            return
        if self.source.startswith(("$${", "%%{"), self.index):
            self.index += 3
            return
        if self.source.startswith(("${", "%{"), self.index):
            self.stack.append(_TemplateFrame("expression", self.index, braces=1))
            self.index += 2
            return
        self._advance_token()

    def _advance_token(self) -> None:
        match = _TOKEN_RE.match(self.source, self.index)
        self.index = match.end() if match is not None else self.index + 1

    def _quoted_character(self, frame: _TemplateFrame) -> bool:
        char = self.source[self.index]
        if char == "\\":
            self.index += 2
            return True
        if char == '"':
            self.stack.pop()
            self.index += 1
            if not self.stack:
                self.values.append(_Span("string", frame.start, self.index))
            return True
        if char in "\r\n":
            self.complete = False
        return False

    def _finish_heredoc(self, frame: _TemplateFrame) -> bool:
        if self.index != 0 and self.source[self.index - 1] != "\n":
            return False
        end = self.source.find("\n", self.index)
        if end == -1:
            end = len(self.source)
        if self.source[self.index : end].strip() != frame.marker:
            return False
        self.stack.pop()
        if not self.stack:
            self.values.append(_Span("heredoc", frame.start, end, frame.body_start, self.index))
        self.index = end
        return True

    def _code(self, frame: _TemplateFrame | None) -> None:
        if self._comment():
            return
        if self.source[self.index] == '"':
            self.stack.append(_TemplateFrame("string", self.index))
            self.index += 1
            return
        if self._begin_heredoc():
            return
        if frame is not None:
            self._expression_character(frame)
        elif self.source[self.index] == "\n":
            self.newlines.append(self.index)
        self._advance_token()

    def _begin_heredoc(self) -> bool:
        if not self.source.startswith("<<", self.index):
            return False
        marker = _HEREDOC_START_RE.match(self.source, self.index)
        if marker is None:
            return False
        self.stack.append(_TemplateFrame("heredoc", self.index, marker[1], marker.end()))
        self.index = marker.end()
        return True

    def _expression_character(self, frame: _TemplateFrame) -> None:
        char = self.source[self.index]
        if char == "{":
            frame.braces += 1
        elif char == "}":
            frame.braces -= 1
            if frame.braces == 0:
                self.stack.pop()
                self.expressions.append(_Span("expression", frame.start + 2, self.index))

    def _comment(self) -> bool:
        if self.source.startswith(("#", "//"), self.index):
            end = self.source.find("\n", self.index)
            self._finish_comment("line-comment", len(self.source) if end == -1 else end)
            return True
        if not self.source.startswith("/*", self.index):
            return False
        end = self.source.find("*/", self.index + 2)
        if end == -1:
            self.complete = False
            end = len(self.source)
        else:
            end += 2
        self._finish_comment("block-comment", end)
        return True

    def _finish_comment(self, kind: str, end: int) -> None:
        comments = self.template_comments if self.stack else self.comments
        comments.append(_Span(kind, self.index, end))
        self.index = end


@lru_cache(maxsize=32)
def _lexical_document(source: str) -> _LexicalDocument:
    cache = _ANALYSIS_CACHE.get()
    if cache is not None and source in cache.lexical:
        return cache.lexical[source]
    result = _HCLScanner(source).scan()
    if cache is not None and source in cache.sources:
        cache.lexical[source] = result
    return result


def comment_locations(source: str, *, include_templates: bool = True) -> tuple[tuple[int, int], ...]:
    lexical = _lexical_document(source)
    if not lexical.complete:
        return ()
    locations: list[tuple[int, int]] = []
    spans = (*lexical.comments, *lexical.template_comments) if include_templates else lexical.comments
    for span in sorted(spans, key=lambda item: item.start):
        line = bisect_left(lexical.physical_newlines, span.start)
        start = lexical.physical_newlines[line - 1] + 1 if line else 0
        locations.append((line + 1, span.start - start + 1))
    return tuple(locations)


def comment_texts(source: str) -> tuple[str, ...]:
    lexical = _lexical_document(source)
    if not lexical.complete:
        message = "Cannot establish comments in incomplete HCL"
        raise ValueError(message)
    spans = sorted((*lexical.comments, *lexical.template_comments), key=lambda span: span.start)
    return tuple(source[span.start : span.end] for span in spans)


def template_expressions(source: str) -> tuple[str, ...]:
    return tuple(source[span.start : span.end] for span in _lexical_document(source).expressions)


def template_pieces(token: str) -> tuple[str, ...]:
    pieces: list[str] = []
    end = 0
    for span in sorted(_lexical_document(token).expressions, key=lambda span: span.start):
        start = span.start - len("${")
        if start >= end:
            pieces += (token[end:start], token[start : span.end + 1])
            end = span.end + 1
    return (*pieces, token[end:])


def strip_inline_comment(line: str) -> str:
    lexical = _lexical_document(line)
    return next((line[: span.start] for span in lexical.comments if span.kind == "line-comment"), line)


def mask_line(line: str) -> str:
    lexical = _lexical_document(line)
    end = next((span.start for span in lexical.comments if span.kind == "line-comment"), len(line))
    output: list[str] = []
    start = 0
    for span in lexical.values:
        if span.start >= end:
            break
        output.extend((line[start : span.start], '""' if span.kind == "string" else line[span.start : span.body_start]))
        start = span.end
    output.append(line[start:end])
    return "".join(output)


def heredoc_body_mask(lines: Sequence[str]) -> tuple[bool, ...]:
    return _cached_heredoc_body_mask(tuple(lines))


@lru_cache(maxsize=32)
def _cached_heredoc_body_mask(lines: tuple[str, ...]) -> tuple[bool, ...]:
    source = "\n".join(lines) + "\n"
    mask = [False] * len(lines)
    for span in _lexical_document(source).values:
        if span.kind != "heredoc":
            continue
        first = bisect_left(_lexical_document(source).physical_newlines, span.body_start)
        final = bisect_left(_lexical_document(source).physical_newlines, span.body_end)
        mask[first:final] = [True] * (final - first)
    return tuple(mask)


def _mask_spans(source: str, spans: tuple[_Span, ...]) -> str:
    chars = list(source)
    for span in spans:
        for index in range(span.start, span.end):
            if chars[index] not in "\r\n":
                chars[index] = " "
    return "".join(chars)


def mask_block_comments(source: str) -> str:
    if "/*" not in source:
        return source
    comments = tuple(span for span in _lexical_document(source).comments if span.kind == "block-comment")
    return _mask_spans(source, comments)


def masked_hcl_lines(source: str) -> list[str]:
    lexical = _lexical_document(source)
    spans = tuple(span for span in lexical.comments if span.kind == "block-comment") + tuple(
        _Span("body", span.body_start, span.end) for span in lexical.values if span.kind == "heredoc"
    )
    return [line if line.strip() else "" for line in physical_lines(_mask_spans(source, spans))]


@lru_cache(maxsize=32)
def suppression_comment_lines(source: str) -> Mapping[int, str]:
    output: dict[int, str] = {}
    lexical = _lexical_document(source)
    for span in lexical.comments:
        first = bisect_left(lexical.physical_newlines, span.start) + 1
        for offset, line in enumerate(physical_lines(source[span.start : span.end])):
            number = first + offset
            output[number] = output.get(number, "") + line
    return MappingProxyType(output)


@lru_cache(maxsize=32)
def header_comment_lines(source: str, *, leading_only: bool = False) -> tuple[str, ...]:
    limit = 0
    for _ in range(_HEADER_SCAN_LINES):
        newline = source.find("\n", limit)
        if newline < 0:
            limit = len(source)
            break
        limit = newline + 1
    lexical = _lexical_document(source[:limit])
    output: list[str] = []
    previous_end = 0
    for span in lexical.comments:
        if span.start >= limit:
            break
        if leading_only:
            if source[previous_end : span.start].strip():
                break
        else:
            line_index = bisect_left(lexical.physical_newlines, span.start)
            line_start = lexical.physical_newlines[line_index - 1] + 1 if line_index else 0
            if source[line_start : span.start].strip():
                continue
        output.extend(physical_lines(source[span.start : min(span.end, limit)]))
        previous_end = span.end
    return tuple(output)


_TOKEN_RE = re.compile(r"[A-Za-z_][\w.\-]*|==|!=|<=|>=|&&|\|\||[{}()\[\]=,]|\S")


def _token_spans(text: str) -> tuple[_Span, ...]:
    lexical = _lexical_document(text)
    if not lexical.complete:
        message = "incomplete HCL value or comment"
        raise _InvalidHCLSourceError(message)
    special = sorted((*lexical.values, *lexical.comments), key=lambda span: span.start)
    result: list[_Span] = []
    start = 0
    for span in special:
        result.extend(
            _Span("token", match.start(), match.end()) for match in _TOKEN_RE.finditer(text, start, span.start)
        )
        if span.kind in {"string", "heredoc"}:
            result.append(span)
        start = span.end
    result.extend(_Span("token", match.start(), match.end()) for match in _TOKEN_RE.finditer(text, start))
    return tuple(result)


@lru_cache(maxsize=32)
def tokens(text: str) -> tuple[str, ...]:
    return tuple(text[span.start : span.end] for span in _token_spans(text))


def balanced_structure(source: str) -> bool:
    closers: list[str] = []
    try:
        structural = tokens(source)
    except ValueError:
        return False
    for lexeme in structural:
        if lexeme in {"{", "[", "("}:
            closers.append({"{": "}", "[": "]", "(": ")"}[lexeme])
        elif lexeme in {"}", "]", ")"} and (not closers or closers.pop() != lexeme):
            return False
    return not closers


_OPENERS = frozenset("([{")
_CLOSERS = frozenset(")]}")


@dataclass(frozen=True, slots=True)
class TernaryParts:
    condition: tuple[str, ...]
    then_branch: tuple[str, ...]
    else_branch: tuple[str, ...]


def top_level_ternary(parts: tuple[str, ...]) -> TernaryParts | None:
    depth = 0
    pending = 0
    question: int | None = None
    for index, part in enumerate(parts):
        if part in _OPENERS:
            depth += 1
        elif part in _CLOSERS:
            depth -= 1
        elif part == "?" and depth == 0:
            if pending == 0:
                question = index
            pending += 1
        elif part == ":" and depth == 0 and pending:
            pending -= 1
            if pending == 0 and question is not None:
                return TernaryParts(parts[:question], parts[question + 1 : index], parts[index + 1 :])
    return None


def comma_parts(parts: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    values: list[tuple[str, ...]] = []
    start, depth = 0, 0
    for index, part in enumerate(parts):
        match part:
            case "(" | "[" | "{":
                depth += 1
            case ")" | "]" | "}":
                depth -= 1
            case "," if depth == 0:
                values.append(parts[start:index])
                start = index + 1
            case _:
                pass
    if start < len(parts):
        values.append(parts[start:])
    return tuple(values)


def strip_outer_parentheses(value: tuple[str, ...]) -> tuple[str, ...]:
    if len(value) < _PARENTHESIS_PAIR_LENGTH or value[0] != "(" or value[-1] != ")":
        return value
    leading = 0
    while leading < len(value) and value[leading] == "(":
        leading += 1
    closing = [-1] * leading
    depth = 0
    for index, part in enumerate(value):
        if part == "(":
            depth += 1
        elif part == ")":
            depth -= 1
            if depth < 0:
                return value
            if depth < leading and closing[depth] == -1:
                closing[depth] = index
    if depth != 0:
        return value
    removed = 0
    while removed < leading and closing[removed] == len(value) - removed - 1:
        removed += 1
    return value[removed : len(value) - removed]


def ungrouped_expression(value: str) -> str:
    if not value.lstrip().startswith("("):
        return value
    matches = _token_spans(value)
    parts = tuple(value[match.start : match.end] for match in matches)
    unwrapped = strip_outer_parentheses(parts)
    removed = (len(parts) - len(unwrapped)) // _PARENTHESIS_PAIR_LENGTH
    if removed == 0:
        return value
    return value[matches[removed].start : matches[-removed - 1].end] if unwrapped else ""


def conditional_branches(parts: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    parts = strip_outer_parentheses(parts)
    depth = 0
    pending = 0
    question = 0
    for index, part in enumerate(parts):
        if part in {"(", "[", "{"}:
            depth += 1
        elif part in {")", "]", "}"}:
            depth -= 1
        elif part == "?" and depth == 0:
            if pending == 0:
                question = index
            pending += 1
        elif part == ":" and depth == 0 and pending:
            pending -= 1
            if pending == 0:
                branches = parts[question + 1 : index], parts[index + 1 :]
                return branches if all(branches) else ()
    return ()


def call_arguments(parts: tuple[str, ...]) -> tuple[tuple[str, ...], ...] | None:
    parts = strip_outer_parentheses(parts)
    if len(parts) < _MIN_CALL_TOKENS or parts[1] != "(" or parts[-1] != ")":
        return None
    depth = 0
    for index, part in enumerate(parts[1:], start=1):
        if part == "(":
            depth += 1
        elif part == ")":
            depth -= 1
            if depth == 0:
                return comma_parts(parts[2:-1]) if index == len(parts) - 1 else None
    return None


def object_members(parts: tuple[str, ...]) -> dict[str, tuple[str, ...]] | None:
    if parts[:1] != ("{",) or parts[-1:] != ("}",):
        return None
    members: dict[str, tuple[str, ...]] = {}
    index = 1
    while index < len(parts) - 1:
        if parts[index] == ",":
            index += 1
            continue
        key = literal_string(parts[index]) or parts[index]
        if index + 1 >= len(parts) - 1 or parts[index + 1] not in {"=", ":"}:
            return None
        start = index + 2
        index = _member_value_end(parts, start=start)
        if key in members or index == start:
            return None
        members[key] = parts[start:index]
    return members


def _member_value_end(parts: tuple[str, ...], *, start: int) -> int:
    index = start
    depth = 0
    conditionals = 0
    while index < len(parts) - 1:
        lexeme = parts[index]
        starts_member = index + 1 < len(parts) - 1 and parts[index + 1] in {"=", ":"}
        if depth == 0 and not conditionals and (lexeme == "," or starts_member):
            break
        if depth == 0 and lexeme == "?":
            conditionals += 1
        elif depth == 0 and lexeme == ":" and conditionals:
            conditionals -= 1
        depth += (lexeme in _OPENERS) - (lexeme in _CLOSERS)
        index += 1
    return index


def group_at(parts: tuple[str, ...], start: int) -> tuple[str, ...]:
    depth = 0
    for end in range(start, len(parts)):
        depth += (parts[end] in _OPENERS) - (parts[end] in _CLOSERS)
        if depth <= 0:
            return parts[start : end + 1]
    return ()


def literal_token(value: str) -> str | None:
    parts = strip_outer_parentheses(tokens(value.strip().rstrip(",")))
    return parts[0] if len(parts) == 1 else None


_HCL_STRING_RE = re.compile(r'"(?:[^"\\\x00-\x1f]|\\(?:[nrt"\\]|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}))*"')
_HCL_TEMPLATE_RE = re.compile(r"\$\$\{|%%\{|(?P<dynamic>\$\{|%\{)")
_HCL_ESCAPE_RE = re.compile(r'\\(?:[nrt"\\]|(?P<short>u[0-9A-Fa-f]{4})|(?P<long>U[0-9A-Fa-f]{8}))')


def literal_string(value: str) -> str | None:
    token = literal_token(value)
    if token is None or _HCL_STRING_RE.fullmatch(token) is None:
        return None
    if "${" in token or "%{" in token:
        if any(match.group("dynamic") is not None for match in _HCL_TEMPLATE_RE.finditer(token)):
            return None
        token = token.replace("$${", "${").replace("%%{", "%{")
    try:
        if "\\" not in token:
            return token[1:-1]
        normalized = _HCL_ESCAPE_RE.sub(_json_unicode_escape, token)
        decoded = parse_json(normalized)
    except ValueError, OverflowError:
        return None
    if not isinstance(decoded, str) or any(_SURROGATE_START <= ord(char) <= _SURROGATE_END for char in decoded):
        return None
    return decoded


def _json_unicode_escape(match: re.Match[str]) -> str:
    escape = match.group("short") or match.group("long")
    if escape is None:
        return match.group(0)
    codepoint = int(escape[1:], 16)
    if _SURROGATE_START <= codepoint <= _SURROGATE_END:
        msg = "HCL escapes must encode Unicode scalar values"
        raise ValueError(msg)
    return json.dumps(chr(codepoint))[1:-1] if escape.startswith("U") else match.group(0)


class _Tok(NamedTuple):
    text: str
    line: int
    col: int
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Attribute:
    name: str
    value: str
    line: int
    col: int
    value_line: int = 0


@dataclass(frozen=True, slots=True)
class Block:
    type: str
    labels: tuple[str, ...]
    depth: int
    line: int
    col: int
    end_line: int
    attributes: tuple[Attribute, ...]
    blocks: tuple[Block, ...]

    def attribute(self, *names: str) -> Attribute | None:
        return next((a for a in self.attributes if a.name in names), None)

    def child(self, block_type: str) -> Block | None:
        return next((b for b in self.blocks if b.type == block_type), None)


def nested_attributes(block: Block) -> Iterator[Attribute]:
    yield from block.attributes
    for child in block.blocks:
        yield from nested_attributes(child)


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    root: Block


@dataclass(frozen=True, slots=True)
class RejectedDocument:
    reason: str
    fallback: Block


class _BodyParseResult(NamedTuple):
    attributes: tuple[Attribute, ...]
    blocks: tuple[Block, ...]
    next_index: int


class _ValueParseResult(NamedTuple):
    value: str
    next_index: int
    line: int


@lru_cache(maxsize=32)
def document_result(source: str) -> ParsedDocument | RejectedDocument:
    cache = _ANALYSIS_CACHE.get()
    if cache is not None and source in cache.parsed:
        return cache.parsed[source]
    root_end = max(len(physical_lines(source)), 1)
    try:
        result: ParsedDocument | RejectedDocument = ParsedDocument(_parsed_document(source, root_end))
    except _InvalidHCLSourceError as exc:
        result = RejectedDocument(str(exc), Block("", (), 0, 1, 1, root_end, (), ()))
    if cache is not None and source in cache.sources:
        cache.parsed[source] = result
    return result


def document(source: str) -> Block:
    result = document_result(source)
    return result.root if isinstance(result, ParsedDocument) else result.fallback


def _parsed_document(source: str, root_end: int) -> Block:
    lexical = _lexical_document(source)
    projected = _mask_spans(source, lexical.comments)
    parsed = _parse_body(_located_tokens(source, lexical.physical_newlines), 0, 0, projected, lexical.newlines)
    return Block("", (), 0, 1, 1, root_end, parsed.attributes, parsed.blocks)


def _located_tokens(source: str, newlines: Sequence[int]) -> list[_Tok]:
    toks: list[_Tok] = []
    for span in _token_spans(source):
        offset = bisect_left(newlines, span.start)
        previous = newlines[offset - 1] if offset else -1
        toks.append(_Tok(source[span.start : span.end], offset + 1, span.start - previous, span.start, span.end))
    return toks


@dataclass(frozen=True, slots=True)
class Token:
    text: str
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class StructuralToken:
    text: str
    line: int
    col: int
    after_newline: bool


def located_tokens(source: str) -> tuple[Token, ...]:
    newlines = _lexical_document(source).physical_newlines
    return tuple(Token(token.text, token.line, token.col) for token in _located_tokens(source, newlines))


def structural_tokens(source: str) -> tuple[StructuralToken, ...]:
    lexical = _lexical_document(source)
    toks = _located_tokens(source, lexical.physical_newlines)
    return tuple(
        StructuralToken(
            token.text,
            token.line,
            token.col,
            index > 0 and _has_newline(lexical.newlines, toks[index - 1].end, token.start),
        )
        for index, token in enumerate(toks)
    )


def blocks(source: str) -> tuple[Block, ...]:
    return document(source).blocks


def _parse_body(toks: Sequence[_Tok], i: int, depth: int, source: str, newlines: tuple[int, ...]) -> _BodyParseResult:
    if depth > _MAX_BLOCK_DEPTH:
        msg = f"HCL nesting exceeds the supported depth of {_MAX_BLOCK_DEPTH}"
        raise ValueError(msg)
    attrs: list[Attribute] = []
    found: list[Block] = []
    while i < len(toks):
        head = toks[i]
        if head.text == "}":
            break
        if not head.text[:1].isalpha() and head.text[:1] != "_":
            i += 1
            continue
        j = i + 1
        if j < len(toks) and toks[j].text == "=":
            parsed_value = _read_value(toks, j + 1, source, newlines)
            i = parsed_value.next_index
            attrs.append(Attribute(head.text, parsed_value.value, head.line, head.col, parsed_value.line))
            continue
        header = _block_header(toks, i, newlines)
        if header is None:
            i += 1
            continue
        labels, brace = header
        parsed_body = _parse_body(toks, brace + 1, depth + 1, source, newlines)
        i = parsed_body.next_index
        end = toks[i].line if i < len(toks) else toks[-1].line
        found.append(
            Block(head.text, labels, depth, head.line, head.col, end, parsed_body.attributes, parsed_body.blocks)
        )
        i += 1
    return _BodyParseResult(tuple(attrs), tuple(found), i)


def _has_newline(newlines: tuple[int, ...], start: int, end: int) -> bool:
    return bisect_left(newlines, start) != bisect_left(newlines, end)


def _block_header(toks: Sequence[_Tok], index: int, newlines: tuple[int, ...]) -> tuple[tuple[str, ...], int] | None:
    following = index + 1
    labels: list[str] = []
    while following < len(toks) and (toks[following].text[:1].isalnum() or toks[following].text[:1] in {'"', "_"}):
        labels.append(_block_label(toks[following].text))
        following += 1
    if following >= len(toks) or toks[following].text != "{":
        return None
    if _has_newline(newlines, toks[index].start, toks[following].start):
        message = "HCL block headers cannot contain structural newlines"
        raise _InvalidHCLSourceError(message)
    return tuple(labels), following


def _block_label(token: str) -> str:
    if not token.startswith('"'):
        return token
    label = literal_string(token)
    if label is None:
        msg = "HCL block labels must be static strings with valid escapes"
        raise ValueError(msg)
    return label


def _read_value(toks: Sequence[_Tok], i: int, source: str, newlines: tuple[int, ...]) -> _ValueParseResult:
    start, nest = i, 0
    while i < len(toks):
        tok = toks[i]
        if tok.text in _OPENERS:
            nest += 1
        elif tok.text in _CLOSERS:
            if nest == 0:
                break
            nest -= 1
        i += 1
        if nest == 0 and (i >= len(toks) or _has_newline(newlines, tok.end, toks[i].start)):
            break
    value_line = toks[start].line if start < len(toks) else 0
    return _ValueParseResult(_rejoin(toks, start, i, source), i, value_line)


def _rejoin(toks: Sequence[_Tok], start: int, end: int, source: str) -> str:
    if any(token.text.startswith("<<") for token in toks[start:end]):
        return source[toks[start].start : toks[end - 1].end].strip()
    parts: list[str] = []
    index = start
    while index < end:
        following = index + 1
        while following < end and toks[following].line == toks[index].line:
            following += 1
        parts.append(source[toks[index].start : toks[following - 1].end].strip())
        index = following
    return " ".join(parts)
