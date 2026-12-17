from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.shell_ast import SHELL_SCRIPT_SUFFIXES, parse_shell, shell_comments
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_standards.libs.linting.shell_ast import ShellComment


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


@final
class NoShellComments(Rule):
    id = "no-shell-comments"
    documentation = RuleMeta(
        code="SARJ325",
        default_level=DefaultLevel.ERROR,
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
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix.casefold() not in SHELL_SCRIPT_SUFFIXES:
            return []
        lines = source.split("\n")
        comments = sorted(shell_comments(parse_shell(source)), key=lambda comment: comment.position.line)
        standalone = _standalone_comments(lines, comments)
        legal = _legal_header_lines(lines, standalone)
        code = self.documentation.code
        findings: list[Finding] = []
        previous = -1
        suppressed = -1
        for comment in comments:
            line = comment.position.line
            text = comment.text.strip()
            if suppression := _SUPPRESSION.match(text):
                suppressed_codes = {token.strip().upper() for token in suppression["codes"].split(",")}
                if code in suppressed_codes:
                    suppressed = line
                continue
            is_standalone = line in standalone
            if (
                line in legal
                or _is_tool_directive(text, inline=not is_standalone)
                or (line == 1 and _SHEBANG.match(lines[0]))
            ):
                continue
            if (not is_standalone or previous != line - 1) and suppressed != line - 1:
                findings.append(Finding(path, line, code, _MESSAGE))
            previous = line if is_standalone else -1
        return findings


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
