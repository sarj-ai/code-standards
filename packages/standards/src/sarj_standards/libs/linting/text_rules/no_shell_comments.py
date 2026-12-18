from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from io import StringIO
import re
from typing import TYPE_CHECKING, final, override

from sarj_rule_contracts import TextEdit, apply_edits

from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    ShellParseError,
    ShellSyntaxError,
    parse_shell,
    shell_comments,
)
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import (
    AutofixPolicy,
    DefaultLevel,
    ExpectedOutcome,
    Language,
    RuleCategory,
    RuleExample,
)


if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import JsonValue

    from sarj_standards.libs.linting.shell_ast import ShellComment


_CODE = "SARJ325"
_HORIZONTAL_WS = re.compile(r"[ \t]*")
_POSITION_KEYS = frozenset({"Offset", "Line", "Col"})
_COMMENT_LIST_KEYS = frozenset({"Comments", "Last"})
_SHEBANG = re.compile(r"^#![ \t]*/\S+")
_TOOL_DIRECTIVE = re.compile(
    r"^(?:shellcheck[ \t]+[\w-]+=|shfmt[ \t]+--?\w|(?:SBATCH|PBS|BSUB)[ \t]+\S)", re.IGNORECASE
)
_INLINE_TOOL_DIRECTIVE = re.compile(
    r"(?:pragma: ?allowlist[ -]secret(?:[ \t]+-[ \t]+\S.*)?|codespell:ignore[ \t]+\w+(?:,\w+)*)"
)
_SUPPRESSION = re.compile(
    r"^sarj-noqa:\s*(?P<codes>SARJ[0-9]{3}(?:\s*,\s*SARJ[0-9]{3})*)\s+(?:--|[–—])\s+\S", re.IGNORECASE
)
_LEGAL_LINE = re.compile(
    r"^(?:SPDX-(?:License-Identifier|FileCopyrightText|FileContributor):\s*\S"
    r"|Copyright(?:\s+(?:\(c\)\s*|©\s*|\d{4}\b)|:\s*\S)|©\s*\d{4}\b"
    r"|All rights reserved\b|Permission is hereby granted\b|(?:Licensed under|Licen[cs]e:)\s+\S"
    r"|(?:MIT License|Apache License(?:, Version 2\.0)?|BSD [23]-Clause License|GNU General Public License)\s*$)",
    re.IGNORECASE,
)
_LEGAL_PARAGRAPHS = (
    ("permission is hereby granted, free of charge", "subject to the following conditions:"),
    ("the above copyright notice and this permission notice", "copies or substantial portions of the software."),
    ('the software is provided "as is"', "or other dealings in the software."),
    ("licensed under the apache license", "limitations under the license."),
    ("redistribution and use in source and binary forms", "of the possibility of such damage."),
    ("this program is free software:", "gnu.org/licenses/>."),
    ("this source code form is subject to the terms", "mozilla.org/mpl/2.0/."),
)

_MESSAGE = (
    "Express intent in names, functions, or --help text. Move logic that needs explanation to a Python or .mts script."
)


@dataclass(frozen=True, slots=True)
class _LineLayout:
    raw_lines: tuple[str, ...]
    bodies: tuple[str, ...]
    offsets: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _CommentAnalysis:
    comments: tuple[ShellComment, ...]
    standalone: Mapping[int, str]
    legal: frozenset[int]
    suppressed_lines: frozenset[int]
    has_shebang: bool
    findings: tuple[Finding, ...]


@dataclass(frozen=True, slots=True)
class _CommentSpan:
    line_start: int
    line_end: int
    hash_offset: int
    prefix: str


@dataclass(frozen=True, slots=True)
class _PlannedEdits:
    edits: tuple[TextEdit, ...]
    lines: frozenset[int]


@dataclass(frozen=True, slots=True)
class _FixVerification:
    before_tree: Mapping[str, JsonValue]
    before: _CommentAnalysis
    edited_lines: frozenset[int]
    parse: Callable[[str], Mapping[str, JsonValue]]
    extract_comments: Callable[[Mapping[str, JsonValue]], Iterator[ShellComment]]


@final
class NoShellComments(Rule):
    id = "no-shell-comments"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.ERROR,
        autofix=AutofixPolicy.SAFE,
        summary="Express shell intent in executable code or help output.",
        rationale="Descriptive names, small functions, and help output make script behavior easier to understand and keep user instructions available at runtime.",
        remediation=_MESSAGE,
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash"),
        limitations=(
            "Reports the first line of each consecutive standalone comment block. Trailing comments have their own anchors.",
            "Keeps the shebang, ShellCheck and shfmt directives, SBATCH/PBS/BSUB directives, justified sarj-noqa suppressions, and license notices in the file header.",
            "Keeps inline Detect Secrets allowlist and Codespell word-list directives.",
            "Uses the native shell parser to preserve quoted hashes and heredoc bodies, including usage output. Parser failures propagate.",
            "A preceding justified sarj-noqa directive can suppress its exact rule code. Moving a comment's meaning into code requires a manual edit.",
            (
                "Safe autofix removes only empty shell comments (`#` followed solely by horizontal whitespace): "
                "all-empty standalone comment lines are cleared while preserving LF/CRLF line endings, and trailing "
                "empty comments strip preceding horizontal whitespace unless preceded by an odd trailing backslash. "
                "Nonempty comments, standalone blocks containing any nonempty comment, shebangs, legal header lines, "
                "tool directives, suppressed lines, misaligned spans, and unparseable scripts remain manual."
            ),
        ),
        examples={
            "shell-comment-block": RuleExample(
                title="A shell comment block carries setup intent",
                outcome=ExpectedOutcome.MATCH,
                files={
                    "app.sh": "# Prepare credentials before contacting the service.\n# This uses the deployment account.\nrun\n"
                },
                focus_path="app.sh",
                expected_count=1,
                public=True,
            ),
            "shell-function-and-help": RuleExample(
                title="A function name and help output carry the intent",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    "app.sh": "#!/usr/bin/env bash\n# Licensed under the MIT License.\nprepare_deployment_credentials\nprintf '%s\\n' 'Usage: app # uses the deployment account'\n"
                },
                focus_path="app.sh",
                expected_count=0,
                public=True,
            ),
            "empty-shell-comment": RuleExample(
                scenario="empty-shell-comment",
                title="Remove empty shell comments while keeping executable commands",
                outcome=ExpectedOutcome.MATCH,
                files={"app.sh": "#!/usr/bin/env bash\n#\nrun #\n"},
                fixed_files={"app.sh": "#!/usr/bin/env bash\n\nrun\n"},
                focus_path="app.sh",
                expected_count=2,
                public=True,
            ),
            "empty-shell-comment-fixed": RuleExample(
                scenario="empty-shell-comment",
                title="Executable shell commands remain unchanged after empty comments are removed",
                outcome=ExpectedOutcome.NO_MATCH,
                files={"app.sh": "#!/usr/bin/env bash\n\nrun\n"},
                focus_path="app.sh",
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix.casefold() not in SHELL_SCRIPT_SUFFIXES:
            return []
        return list(_analyze_comments(path, source, parse_shell(source)).findings)


def fix_shell_comments(
    path: Path,
    source: str,
    *,
    parse: Callable[[str], Mapping[str, JsonValue]] = parse_shell,
    extract_comments: Callable[[Mapping[str, JsonValue]], Iterator[ShellComment]] = shell_comments,
) -> str:
    if path.suffix.casefold() not in SHELL_SCRIPT_SUFFIXES or not source:
        return source
    try:
        before_tree = parse(source)
    except ShellSyntaxError, ShellParseError:
        return source
    analysis = _analyze_comments(path, source, before_tree, extract_comments=extract_comments)
    if not analysis.findings or len({comment.position.line for comment in analysis.comments}) != len(analysis.comments):
        return source
    plan = _collect_edits(source, _line_layout(source), analysis)
    if not plan.edits:
        return source
    fixed = apply_edits(source, sorted(plan.edits, key=lambda edit: edit.start))
    if fixed == source:
        return source
    verification = _FixVerification(
        before_tree=before_tree,
        before=analysis,
        edited_lines=plan.lines,
        parse=parse,
        extract_comments=extract_comments,
    )
    return fixed if _verified_fix(path, fixed, verification) else source


def _verified_fix(path: Path, fixed: str, verification: _FixVerification) -> bool:
    try:
        after_tree = verification.parse(fixed)
    except ShellSyntaxError, ShellParseError:
        return False
    if _strip_ast(dict(verification.before_tree)) != _strip_ast(dict(after_tree)):
        return False
    after = _analyze_comments(path, fixed, after_tree, extract_comments=verification.extract_comments)
    expected_comments = tuple(
        (comment.position.line, comment.text)
        for comment in verification.before.comments
        if comment.position.line not in verification.edited_lines
    )
    actual_comments = tuple((comment.position.line, comment.text) for comment in after.comments)
    if actual_comments != expected_comments:
        return False
    before_counts = Counter(verification.before.findings)
    after_counts = Counter(after.findings)
    return not (after_counts - before_counts) and bool(before_counts - after_counts)


def _analyze_comments(
    path: Path,
    source: str,
    tree: Mapping[str, JsonValue],
    *,
    extract_comments: Callable[[Mapping[str, JsonValue]], Iterator[ShellComment]] = shell_comments,
) -> _CommentAnalysis:
    lines = source.split("\n")
    comments = tuple(sorted(extract_comments(tree), key=lambda comment: comment.position.line))
    standalone = _standalone_comments(lines, comments)
    legal = frozenset(_legal_header_lines(lines, standalone))
    has_shebang = bool(lines) and _SHEBANG.match(lines[0]) is not None
    findings: list[Finding] = []
    suppressed_lines: set[int] = set()
    previous = -1
    suppressed = -1
    for comment in comments:
        line = comment.position.line
        text = comment.text.strip()
        if suppression := _SUPPRESSION.match(text):
            suppressed_codes = {token.strip().upper() for token in suppression["codes"].split(",")}
            if _CODE in suppressed_codes:
                suppressed = line
            continue
        is_standalone = line in standalone
        if line in legal or _is_tool_directive(text, inline=not is_standalone) or (line == 1 and has_shebang):
            continue
        if suppressed == line - 1:
            suppressed_lines.add(line)
        elif not is_standalone or previous != line - 1:
            findings.append(Finding(path, line, _CODE, _MESSAGE))
        previous = line if is_standalone else -1
    return _CommentAnalysis(
        comments=comments,
        standalone=standalone,
        legal=legal,
        suppressed_lines=frozenset(suppressed_lines),
        has_shebang=has_shebang,
        findings=tuple(findings),
    )


def _line_layout(source: str) -> _LineLayout:
    raw_lines = tuple(StringIO(source, newline="\n").readlines())
    bodies = tuple(raw[:-2] if raw.endswith("\r\n") else raw.removesuffix("\n") for raw in raw_lines)
    offsets: list[int] = [0]
    for raw in raw_lines:
        offsets.append(offsets[-1] + len(raw))
    return _LineLayout(raw_lines=raw_lines, bodies=bodies, offsets=tuple(offsets))


def _collect_edits(source: str, layout: _LineLayout, analysis: _CommentAnalysis) -> _PlannedEdits:
    by_line = {comment.position.line: comment for comment in analysis.comments}
    edits: list[TextEdit] = []
    edited_lines: set[int] = set()
    standalone_lines = sorted(line for line in analysis.standalone if not (line == 1 and analysis.has_shebang))
    for block in _consecutive_runs(standalone_lines):
        block_edits = _standalone_block_edits(source, layout, analysis, by_line, block)
        if block_edits:
            edits.extend(block_edits)
            edited_lines.update(block)
    for comment in analysis.comments:
        if not _is_fixable_trailing_comment(comment, analysis):
            continue
        if (edit := _trailing_empty_edit(source, layout, comment)) is not None:
            edits.append(edit)
            edited_lines.add(comment.position.line)
    return _PlannedEdits(edits=tuple(edits), lines=frozenset(edited_lines))


def _is_fixable_trailing_comment(comment: ShellComment, analysis: _CommentAnalysis) -> bool:
    line = comment.position.line
    if line in analysis.standalone or comment.text.strip():
        return False
    return (
        line not in analysis.legal
        and line not in analysis.suppressed_lines
        and not (line == 1 and analysis.has_shebang)
    )


def _standalone_block_edits(
    source: str,
    layout: _LineLayout,
    analysis: _CommentAnalysis,
    by_line: Mapping[int, ShellComment],
    block: Sequence[int],
) -> tuple[TextEdit, ...]:
    if any(analysis.standalone[line] or line in analysis.legal or line in analysis.suppressed_lines for line in block):
        return ()
    edits: list[TextEdit] = []
    for line in block:
        if (edit := _standalone_empty_edit(source, layout, by_line[line])) is None:
            return ()
        edits.append(edit)
    return tuple(edits)


def _consecutive_runs(lines: Sequence[int]) -> list[tuple[int, ...]]:
    runs: list[list[int]] = []
    for line in lines:
        if runs and line == runs[-1][-1] + 1:
            runs[-1].append(line)
        else:
            runs.append([line])
    return [tuple(run) for run in runs]


def _standalone_empty_edit(source: str, layout: _LineLayout, comment: ShellComment) -> TextEdit | None:
    span = _aligned_comment_span(source, layout, comment)
    if span is None or _HORIZONTAL_WS.fullmatch(span.prefix) is None:
        return None
    return TextEdit(span.line_start, span.line_end, "")


def _trailing_empty_edit(source: str, layout: _LineLayout, comment: ShellComment) -> TextEdit | None:
    if (span := _aligned_comment_span(source, layout, comment)) is None:
        return None
    trimmed_prefix = span.prefix.rstrip(" \t")
    if not trimmed_prefix or (len(trimmed_prefix) < len(span.prefix) and _ends_with_odd_backslashes(trimmed_prefix)):
        return None
    trim_start = span.line_start + len(trimmed_prefix)
    return TextEdit(trim_start, span.line_end, "")


def _aligned_comment_span(source: str, layout: _LineLayout, comment: ShellComment) -> _CommentSpan | None:
    line = comment.position.line
    if line < 1 or line > len(layout.bodies) or _HORIZONTAL_WS.fullmatch(comment.text) is None:
        return None
    body = layout.bodies[line - 1]
    body_bytes = body.encode("utf-8")
    byte_col = comment.position.column - 1
    if byte_col < 0 or byte_col >= len(body_bytes):
        return None
    try:
        prefix = body_bytes[:byte_col].decode("utf-8")
    except UnicodeDecodeError:
        return None
    line_start = layout.offsets[line - 1]
    line_end = line_start + len(body)
    hash_offset = line_start + len(prefix)
    if hash_offset >= line_end or source[hash_offset] != "#" or source[hash_offset + 1 : line_end] != comment.text:
        return None
    return _CommentSpan(line_start=line_start, line_end=line_end, hash_offset=hash_offset, prefix=prefix)


def _ends_with_odd_backslashes(text: str) -> bool:
    return (len(text) - len(text.rstrip("\\"))) % 2 == 1


def _strip_ast(value: JsonValue) -> JsonValue | None:
    match value:
        case dict():
            if _is_position_object(value) or "Hash" in value:
                return None
            stripped: dict[str, JsonValue] = {}
            for key, child in value.items():
                if key in _COMMENT_LIST_KEYS and _is_comment_list(child):
                    continue
                cleaned = _strip_ast(child)
                if cleaned is not None:
                    stripped[key] = cleaned
            return stripped
        case list():
            return [cleaned for child in value if (cleaned := _strip_ast(child)) is not None]
        case _:
            return value


def _is_position_object(mapping: Mapping[str, JsonValue]) -> bool:
    return mapping.keys() == _POSITION_KEYS and all(type(val) is int for val in mapping.values())


def _is_comment_list(value: JsonValue) -> bool:
    return isinstance(value, list) and all(isinstance(item, dict) and "Hash" in item for item in value)


def _is_tool_directive(text: str, *, inline: bool) -> bool:
    return _TOOL_DIRECTIVE.match(text) is not None or (inline and _INLINE_TOOL_DIRECTIVE.fullmatch(text) is not None)


def _standalone_comments(lines: Sequence[str], comments: Sequence[ShellComment]) -> dict[int, str]:
    standalone: dict[int, str] = {}
    for comment in comments:
        line = comment.position.line
        if not lines[line - 1].encode()[: comment.position.column - 1].strip():
            standalone[line] = comment.text.strip()
    return standalone


def _legal_header_lines(lines: Sequence[str], standalone: Mapping[int, str]) -> set[int]:
    header: dict[int, str] = {}
    for line, source_line in enumerate(lines, start=1):
        if (value := standalone.get(line)) is not None:
            header[line] = value
        elif source_line.strip():
            break
    legal = {line for line, text in header.items() if _LEGAL_LINE.match(text)}
    for start, end in _LEGAL_PARAGRAPHS:
        legal.update(_legal_paragraph_lines(header, start, end))
    return {
        *legal,
        *(line for line, text in header.items() if not text and line - 1 in legal and line + 1 in legal),
    }


def _legal_paragraph_lines(header: Mapping[int, str], start: str, end: str) -> set[int]:
    lines: set[int] = set()
    paragraph_start = None
    for line, text in header.items():
        if paragraph_start is not None and line - 1 not in header:
            paragraph_start = None
        normalized = text.casefold()
        if normalized.startswith(start):
            paragraph_start = line
        if paragraph_start is not None and normalized.endswith(end):
            lines.update(range(paragraph_start, line + 1))
            paragraph_start = None
    return lines
