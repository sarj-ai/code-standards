from __future__ import annotations

from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from functools import lru_cache
from io import StringIO
import re
import tokenize
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._suppression_comments import scan_comments_or_none
from sarj_python_lint.suppression_policy import PROTECTED_SUPPRESSION_CODES


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._suppression_comments import Comment


_SARJ_NOQA_START_RE: Final = re.compile(
    r"^#\s*sarj-noqa\b:\s*([A-Za-z0-9_, ]+)",
    re.IGNORECASE,
)
_OTHER_DIRECTIVE_RE: Final = re.compile(
    r"\b(?:noqa\b|ruff\s*:|type\s*:\s*ignore\b|pyright\s*:|mypy\s*:|fmt\s*:|pragma\s*:|pylint\s*:)",
    re.IGNORECASE,
)

_PATH = "app/payload.py"
_BAD = (
    "def first(values: dict[str, int]) -> int | None:\n"
    '    return values.get("a")  # sarj-noqa: SARJ521 -- the vendor payload has no schema\n'
)
_FIXED = 'def first(values: dict[str, int]) -> int | None:\n    return values.get("a")\n'
_GOOD = _BAD.replace("dict[str, int]) -> int | None", "dict) -> object")


@dataclass(frozen=True, slots=True)
class _ParsedNoqa:
    parts: tuple[str, ...]
    codes_start: int
    codes_end: int
    trailing_ws: str


@dataclass(frozen=True, slots=True)
class _FixSource:
    source: str
    source_hash: str
    physical_lines: tuple[str, ...]
    raw_comments: Mapping[int, tokenize.TokenInfo]


@final
class NoUnusedSuppression(Rule):
    id = "no-unused-suppression"
    code = "SARJ709"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Delete sarj-noqa codes that suppress nothing on their line.",
        rationale=(
            "A `# sarj-noqa` code whose rule no longer reports that line is dead: it outlived a fix or a rule "
            "change, and it will silently hide the next real finding of that rule on the line."
        ),
        remediation="Delete the unused code from the comment, and the comment when no code remains.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Judges each code against the full default Python rule set of this run, even under a rule "
                "selection. A code is unused when its rule reports the same findings with the code lifted and with "
                "the comment gone, also for rules that read suppressions themselves."
            ),
            "Codes of other engines, retired or opt-in rules and protected suppression codes are not judged.",
            (
                "Safe autofix removes only unused non-project rule codes (or any unused code when project "
                "analysis is active) from standalone `# sarj-noqa:` comments, bailing out when prose precedes "
                "`# sarj-noqa` or another tool directive (`noqa`, `ruff:`, `type: ignore`, `pyright:`, "
                "`mypy:`, `fmt:`, `pragma:`, `pylint:`) appears in the comment."
            ),
        ),
        examples={
            "unused-code": RuleExample(
                title="The named rule reports nothing on the line",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                fixed_files={_PATH: _FIXED},
            ),
            "used-code": RuleExample(
                title="The comment suppresses the named rule's finding",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary
    _uses: frozenset[tuple[int, str]] = frozenset()
    _judged: frozenset[str] = frozenset()

    def judge(self, uses: AbstractSet[tuple[int, str]], judged: frozenset[str]) -> None:
        self._uses, self._judged = frozenset(uses), judged

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        comments = scan_comments_or_none(context.source)
        if not comments:
            return []
        diagnostics: list[Diagnostic] = []
        fix_source: _FixSource | None = None
        fix_source_loaded = False
        for comment in comments:
            all_codes = context.suppressions.codes(comment.line)
            unused = self._unused_codes(comment.line, all_codes)
            if not unused:
                continue
            removable = _removable_codes(unused, has_project=context.session.project is not None)
            line_fix: Fix | None = None
            if removable and self.code not in all_codes:
                if not fix_source_loaded:
                    fix_source = _load_fix_source(context.source)
                    fix_source_loaded = True
                if fix_source is not None:
                    line_fix = _build_line_fix(fix_source, comment.line, removable)
            diagnostics.extend(_line_diagnostics(context, comment, unused, removable, line_fix, rule_code=self.code))
        return diagnostics

    def _unused_codes(self, line: int, all_codes: frozenset[str]) -> list[str]:
        return [
            code
            for code in sorted(all_codes)
            if code in self._judged
            and code not in PROTECTED_SUPPRESSION_CODES
            and code != self.code
            and (line, code) not in self._uses
        ]


def _removable_codes(unused: Sequence[str], *, has_project: bool) -> frozenset[str]:
    if has_project:
        return frozenset(unused)
    project_codes = _project_rule_codes()
    return frozenset(code for code in unused if code not in project_codes)


@lru_cache(maxsize=1)
def _project_rule_codes() -> frozenset[str]:
    from sarj_python_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- avoids registry import cycle.

    return frozenset(rule.code for rule in REGISTRY.values() if issubclass(rule, ProjectRule))


def _load_fix_source(source: str) -> _FixSource | None:
    try:
        raw_comments = {
            token.start[0]: token
            for token in tokenize.generate_tokens(StringIO(source, newline="").readline)
            if token.type == tokenize.COMMENT
        }
    except tokenize.TokenError, IndentationError, SyntaxError:
        return None
    return _FixSource(
        source=source,
        source_hash=python_source_hash(source),
        physical_lines=tuple(StringIO(source, newline="").readlines()),
        raw_comments=raw_comments,
    )


def _line_diagnostics(
    context: PythonFileContext,
    comment: Comment,
    unused: Sequence[str],
    removable: frozenset[str],
    line_fix: Fix | None,
    *,
    rule_code: str,
) -> list[Diagnostic]:
    result: list[Diagnostic] = []
    fix_attached = False
    for code in unused:
        fixes: tuple[Fix, ...] = ()
        if line_fix is not None and not fix_attached and code in removable:
            fixes = (line_fix,)
            fix_attached = True
        result.append(
            Diagnostic(
                context.path,
                comment.line,
                comment.col,
                rule_code,
                f"`# sarj-noqa: {code}` suppresses nothing on this line; delete {code} from the comment.",
                severity=Severity.ERROR,
                fixes=fixes,
            )
        )
    return result


def _build_line_fix(fix_source: _FixSource, line: int, removable_codes: frozenset[str]) -> Fix | None:
    token = fix_source.raw_comments.get(line)
    if (
        token is None
        or not removable_codes
        or (line_no_eol := _line_without_eol(fix_source.source, fix_source.physical_lines, token)) is None
        or (parsed := _parse_noqa_codes(token.string)) is None
    ):
        return None
    remaining = tuple(part for part in parsed.parts if part.upper() not in removable_codes)
    if len(remaining) == len(parsed.parts):
        return None
    comment_start = token.start[1]
    if not remaining:
        edit_start = _utf8_col(line_no_eol, len(line_no_eol[:comment_start].rstrip(" \t")))
        edit = TextEdit(line, edit_start, line, _utf8_col(line_no_eol, token.end[1]), "")
        title = "Remove unused sarj-noqa comment"
    else:
        replacement = ", ".join(remaining) + parsed.trailing_ws
        edit = TextEdit(
            line,
            _utf8_col(line_no_eol, comment_start + parsed.codes_start),
            line,
            _utf8_col(line_no_eol, comment_start + parsed.codes_end),
            replacement,
        )
        title = f"Remove unused sarj-noqa code {', '.join(sorted(removable_codes))}"
    return Fix(title, AutofixPolicy.SAFE, fix_source.source_hash, (edit,))


def _line_without_eol(source: str, physical_lines: Sequence[str], token: tokenize.TokenInfo) -> str | None:
    line = token.start[0]
    if token.end[0] != line or line < 1 or line > len(physical_lines) or (line == 1 and source.startswith("\ufeff")):
        return None
    raw_line = physical_lines[line - 1]
    if "\r" in raw_line.replace("\r\n", ""):
        return None
    line_no_eol = raw_line.rstrip("\r\n")
    return line_no_eol if line_no_eol[token.start[1] : token.end[1]] == token.string else None


def _parse_noqa_codes(comment_text: str) -> _ParsedNoqa | None:
    match = _SARJ_NOQA_START_RE.match(comment_text)
    if match is None:
        return None
    codes_str = match.group(1)
    trailing = comment_text[match.end() :]
    reason = trailing.lstrip()
    single_dash_reason = reason.startswith("-") and (codes_str[-1:].isspace() or trailing[:1].isspace())
    if (reason and not reason.startswith(("--", "—", "–")) and not single_dash_reason) or (
        _OTHER_DIRECTIVE_RE.search(trailing) is not None
    ):
        return None
    codes_body = codes_str.rstrip(" ")
    parts = tuple(part.strip() for part in codes_body.split(","))
    if any(not part for part in parts):
        return None
    trailing_ws = codes_str[len(codes_body) :] if trailing else ""
    return _ParsedNoqa(parts=parts, codes_start=match.start(1), codes_end=match.end(1), trailing_ws=trailing_ws)


def _utf8_col(line_text: str, char_index: int) -> int:
    return len(line_text[:char_index].encode("utf-8")) + 1
