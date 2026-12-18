from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fnmatch import fnmatchcase
from io import StringIO
import re
from typing import TYPE_CHECKING, final, override

from sarj_rule_contracts import TextEdit, apply_edits

from sarj_standards.libs.adoption import review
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
    from collections.abc import Mapping, Sequence
    from pathlib import Path


_CODE = "SARJ320"
_EXAMPLE_PATH = ".gitattributes"
_HIDING = frozenset({"linguist-generated", "linguist-vendored"})
_SIZE_EXCLUDED = re.compile(r"(?:^|-)size-(?:excluded?|exclusion|ignored?)$")
_BASELINE_NAMES = (
    ".secrets.baseline",
    "secrets.baseline",
    ".secrets.baseline.json",
    ".secrets-baseline",
    ".secrets-baseline.json",
    "secrets-baseline.json",
    ".secrets_baseline",
    "secrets_baseline.json",
)
_FALSE_VALUES = frozenset({"false", "0", ""})
_PROSE_SUFFIXES = (".md", ".mdx", ".txt", ".rst", ".adoc")
_ATTR_MACRO_PREFIX = "[attr]"
_GLOB_CHARS = frozenset({"*", "?", "["})
_DISALLOWED_LINE_CHARS = frozenset({"\\", '"', "'", "#", "\ufeff", "\v", "\f", "\x85", "\u2028", "\u2029"})
_NON_UI_ATTRIBUTE_TOKENS = frozenset({"binary", "-binary", "!binary", "-diff"})
_MIN_ENTRY_TOKENS = 2
_TOKEN_RE = re.compile(r"[^ \t]+")
_SUPPRESSION_RE = re.compile(
    r"^#\s*sarj-noqa\s*:\s*(?P<codes>SARJ\d+(?:\s*,\s*SARJ\d+)*)(?:\s+(?:--|[–—])\s+\S.*|\s*)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _Entry:
    line: int
    attributes: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Repair:
    edit: TextEdit
    finding: Finding


@dataclass(frozen=True, slots=True)
class _FixContext:
    bodies: Sequence[str]
    offsets: Sequence[int]
    pattern_counts: Mapping[str, int]


@final
class NoCollapsedSecretsBaseline(Rule):
    id = "no-collapsed-secrets-baseline"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        autofix=AutofixPolicy.SAFE,
        summary="Keep the secrets baseline visible in review: do not mark it generated or size-excluded.",
        rationale=(
            "A baseline that is collapsed in diffs or excluded from review-size accounting lets a newly allowed "
            "credential pass without a reviewer ever seeing the entry."
        ),
        remediation=(
            "Remove the generated, vendored, diff-suppressing or size-excluded attribute from the secrets baseline "
            "pattern, or add a later line that unsets it."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/.gitattributes",),
        since="9.217.0",
        limitations=(
            "Reads `.gitattributes` only. Size exclusions kept in other configuration files are not inspected.",
            (
                "A pattern is treated as naming the secrets baseline when its last path segment contains the text "
                "`secret` and either spells a baseline name or matches a common secrets baseline file name. Broad "
                "patterns without that text, such as `*.json`, are not reported."
            ),
            (
                "Attributes are tracked per identical pattern text: a later line with the same pattern that unsets "
                "the attribute clears it, and `!diff` or `diff` clears `-diff`. Overrides written under a different "
                "pattern, `[attr]` macros, a bare `*` pattern and baselines whose name lacks the text `secret` "
                "(for example `baseline.json` in a `secrets/` directory) are not followed. Documentation files "
                "(`.md`, `.txt`, `.rst`) are never treated as the baseline."
            ),
            (
                "Safe autofix only repairs non-glob `.gitattributes` entries that appear once in the file and set "
                "review/UI-only hiding attributes (`linguist-generated`, `linguist-vendored`, or `size-excluded` "
                "variants), removing only those tokens or blanking the line while preserving its original line ending "
                "when no other attributes remain. Entries with `binary` or `-diff`, glob patterns, repeated patterns, "
                "inline escaping, quoting, or `#` text, preceding `# sarj-noqa: SARJ320` comments, and files "
                "containing `[attr]` macros or a code-standards managed review defaults block are left unchanged for "
                "review."
            ),
        ),
        references=("https://git-scm.com/docs/gitattributes",),
        examples={
            "generated-secrets-baseline": RuleExample(
                title="A collapsed secrets baseline hides new entries",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: ".secrets.baseline linguist-generated=true\n"},
                fixed_files={_EXAMPLE_PATH: "\n"},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "visible-secrets-baseline": RuleExample(
                title="Only unrelated generated files are collapsed",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: "dist/** linguist-generated=true\n"},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.name != ".gitattributes":
            return []
        return [_finding(path, pattern, entry) for pattern, entry in _entries(source).items() if entry.attributes]


def fix_collapsed_secrets_baseline(path: Path, source: str) -> str:
    if path.name != ".gitattributes":
        return source
    raw_lines = _physical_lines(source, keepends=True)
    if not raw_lines:
        return source
    bodies = [_strip_line_ending(raw) for raw in raw_lines]
    if _has_unsafe_file_context(bodies):
        return source

    context = _FixContext(bodies=bodies, offsets=_line_offsets(raw_lines), pattern_counts=_pattern_counts(bodies))
    repairs = [
        repair
        for pattern, entry in _entries(source).items()
        if (repair := _entry_repair(path, pattern, entry, context)) is not None
    ]
    if not repairs:
        return source

    rule = NoCollapsedSecretsBaseline()
    before = Counter(rule.check(path, source))
    removed = Counter(repair.finding for repair in repairs)
    if removed - before:
        return source
    fixed = apply_edits(source, sorted((repair.edit for repair in repairs), key=lambda edit: edit.start))
    if Counter(rule.check(path, fixed)) != before - removed:
        return source
    return fixed


def _entry_repair(path: Path, pattern: str, entry: _Entry, context: _FixContext) -> _Repair | None:
    line_index = entry.line - 1
    if (
        not entry.attributes
        or not _all_ui_only_hiding(entry.attributes)
        or _has_unsafe_pattern(pattern)
        or context.pattern_counts.get(pattern, 0) != 1
        or _suppressed_by_previous_line(context.bodies, line_index, _CODE)
    ):
        return None
    body = context.bodies[line_index]
    if (rewritten := _rewrite_line(body, pattern)) is None:
        return None
    start = context.offsets[line_index]
    return _Repair(TextEdit(start, start + len(body), rewritten), _finding(path, pattern, entry))


def _all_ui_only_hiding(attributes: frozenset[str]) -> bool:
    return all(_is_ui_only_hiding_name(name) for name in attributes)


def _has_unsafe_pattern(pattern: str) -> bool:
    return pattern.startswith("!") or any(char in _GLOB_CHARS for char in pattern)


def _finding(path: Path, pattern: str, entry: _Entry) -> Finding:
    return Finding(
        path=path,
        line=entry.line,
        code=_CODE,
        message=(
            f"`{pattern}` marks the secrets baseline as {', '.join(sorted(entry.attributes))}, "
            "so new entries are collapsed or excluded from review; unset the attribute."
        ),
    )


def _physical_lines(source: str, *, keepends: bool = False) -> list[str]:
    lines = StringIO(source, newline="").readlines()
    if keepends:
        return lines
    return [line.removesuffix("\n").removesuffix("\r") for line in lines]


def _strip_line_ending(raw: str) -> str:
    if raw.endswith("\r\n"):
        return raw[:-2]
    if raw.endswith(("\n", "\r")):
        return raw[:-1]
    return raw


def _line_offsets(raw_lines: Sequence[str]) -> list[int]:
    offsets = [0]
    for raw in raw_lines:
        offsets.append(offsets[-1] + len(raw))
    return offsets


def _has_unsafe_file_context(bodies: Sequence[str]) -> bool:
    for body in bodies:
        if review.START in body or review.END in body:
            return True
        stripped = body.strip()
        if stripped and not stripped.startswith("#") and stripped.startswith(_ATTR_MACRO_PREFIX):
            return True
    return False


def _pattern_counts(bodies: Sequence[str]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for body in bodies:
        stripped = body.strip()
        if not stripped or stripped.startswith("#"):
            continue
        counts[stripped.split(maxsplit=1)[0]] += 1
    return counts


def _suppressed_by_previous_line(bodies: Sequence[str], index: int, code: str) -> bool:
    if index <= 0:
        return False
    match = _SUPPRESSION_RE.fullmatch(bodies[index - 1].strip())
    return match is not None and code in {item.strip().upper() for item in match.group("codes").split(",")}


def _rewrite_line(body: str, pattern: str) -> str | None:
    if any(char in _DISALLOWED_LINE_CHARS for char in body):
        return None
    matches = list(_TOKEN_RE.finditer(body))
    if (
        len(matches) < _MIN_ENTRY_TOKENS
        or matches[0].group(0) != pattern
        or any(match.group(0) in _NON_UI_ATTRIBUTE_TOKENS for match in matches[1:])
    ):
        return None
    removed_indices = {idx for idx in range(1, len(matches)) if _is_ui_only_hiding_token(matches[idx].group(0))}
    if not removed_indices:
        return None
    if len(removed_indices) == len(matches) - 1:
        return ""
    pieces: list[str] = []
    cursor = 0
    last_index = len(matches) - 1
    for idx in range(1, len(matches)):
        if idx not in removed_indices:
            continue
        delete_start = matches[idx - 1].end()
        delete_end = len(body) if idx == last_index else matches[idx].end()
        pieces.append(body[cursor:delete_start])
        cursor = delete_end
    pieces.append(body[cursor:])
    return "".join(pieces)


def _entries(source: str) -> dict[str, _Entry]:
    entries: dict[str, _Entry] = {}
    for number, raw in enumerate(_physical_lines(source), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        pattern, *tokens = line.split()
        if not tokens or not _names_secrets_baseline(pattern):
            continue
        previous = entries.get(pattern)
        active: set[str] = set(previous.attributes) if previous else set()
        added = [_apply(active, token) for token in tokens]
        entries[pattern] = _Entry(
            line=number if any(added) or previous is None else previous.line, attributes=frozenset(active)
        )
    return entries


def _apply(active: set[str], token: str) -> bool:
    if token.startswith(("-", "!")):
        name = token[1:]
        active.discard(name)
        if name in {"binary", "diff"}:
            active.discard("-diff")
        if token.startswith("-") and name == "diff":
            active.add("-diff")
            return True
        return False
    name, separator, value = token.partition("=")
    if separator and value.casefold() in _FALSE_VALUES:
        active.discard(name)
        return False
    if name == "diff":
        active.discard("-diff")
        return False
    if not _hides_review(name):
        return False
    active.add(name)
    if name == "binary":
        active.add("-diff")
    return True


def _is_ui_only_hiding_name(name: str) -> bool:
    return name in _HIDING or _SIZE_EXCLUDED.search(name) is not None


def _is_ui_only_hiding_token(token: str) -> bool:
    if token.startswith(("-", "!")):
        return False
    name, separator, value = token.partition("=")
    if separator and value.casefold() in _FALSE_VALUES:
        return False
    return _is_ui_only_hiding_name(name)


def _hides_review(name: str) -> bool:
    return name in {*_HIDING, "binary", "-diff"} or _SIZE_EXCLUDED.search(name) is not None


def _names_secrets_baseline(pattern: str) -> bool:
    leaf = pattern.rstrip("/").rpartition("/")[2].casefold()
    if "secret" not in leaf or leaf.endswith(_PROSE_SUFFIXES):
        return False
    if "baseline" in leaf and not any(char in leaf for char in "*?["):
        return True
    return any(fnmatchcase(name, leaf) for name in _BASELINE_NAMES)
