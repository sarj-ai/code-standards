from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExampleFile, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_MIN_WORDS = 10
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`\"'(\[])")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_MARKUP = re.compile(r"[`*_#>\[\]()|~]")
_SPACES = re.compile(r"\s+")
_SUFFIXES = frozenset({".md", ".mdx", ".prompt"})
_HISTORY_NAME = re.compile(r"^(?:changelog|history|news|releases?)\b", re.IGNORECASE)
_BRANCH = re.compile(r"^\s*\{%-?\s*(?:else|elif|endif)\b")
_INDENTED = re.compile(r"^(?: {4,}|\t)")
_PROMPT_SUFFIXES = frozenset({".txt", ".j2", ".jinja", ".jinja2"})
_EXAMPLE_PATH = PurePosixPath("AGENTS.md")
_RULE_TEXT = "Always run the focused test suite for the changed package before asking anyone for a review."
_BAD = f"# Rules\n\n{_RULE_TEXT}\n\n## Review\n\n{_RULE_TEXT}\n"
_GOOD = f"# Rules\n\n{_RULE_TEXT}\n\n## Review\n\nRequest review once the focused tests pass.\n"


@dataclass(frozen=True, slots=True)
class _Unit:
    line: int
    end_line: int
    key: str
    kind: str


@final
class RepeatedInstructionText(Rule):
    id = "repeated-instruction-text"
    documentation = RuleMeta(
        code="SARJ323",
        default_level=DefaultLevel.WARNING,
        summary="Do not repeat the same paragraph or sentence within one Markdown or prompt file.",
        rationale=(
            "Repeated instructions inflate the context an agent loads, drift apart when only one copy is edited, "
            "and weaken the other constraints around them."
        ),
        remediation="Keep the instruction once, in the place a reader meets it first, and refer to it elsewhere.",
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.MARKDOWN}),
        file_patterns=("**/*.{md,mdx,prompt}", "**/prompts/**/*.{txt,j2,jinja,jinja2}"),
        since="9.217.0",
        limitations=(
            (
                f"Compares normalized text (case, punctuation and Markdown markup ignored) of whole paragraphs, list "
                f"items and sentences of at least {_MIN_WORDS} words. Reworded repetition and near duplicates are not "
                "found."
            ),
            (
                "Code fences, indented code, blockquotes, tables, headings, HTML comments and front matter are skipped, "
                "as are changelog and history files. A repeated paragraph is reported once, not once per sentence. "
                "Jinja templates are compared per branch (`else`, `elif`, `endif` start a new one). Deliberate repetition "
                "such as few-shot examples is still reported."
            ),
            "Compares within one file only; repetition across files is not checked.",
        ),
        examples=(
            RuleExample(
                example_id="repeated-sentence",
                title="The same instruction appears twice in one file",
                outcome=ExpectedOutcome.MATCH,
                files=(ExampleFile(path=_EXAMPLE_PATH, source=_BAD),),
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="distinct-instructions",
                title="Each instruction appears once",
                outcome=ExpectedOutcome.NO_MATCH,
                files=(ExampleFile(path=_EXAMPLE_PATH, source=_GOOD),),
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not _is_prompt(path):
            return []
        return [
            Finding(
                path=path,
                line=unit.line,
                code=self.documentation.code,
                message=f"This {unit.kind} repeats the one on line {original}; keep a single copy.",
            )
            for segment in _branches(path, source)
            for unit, original in _repeats(segment)
        ]


def _branches(path: Path, source: str) -> list[str]:
    if path.suffix.casefold() not in _PROMPT_SUFFIXES or "{%" not in source:
        return [source]
    lines = source.splitlines()
    cuts = [0, *(i for i, line in enumerate(lines) if _BRANCH.match(line)), len(lines)]
    return [
        "\n".join(line if start <= i < end else "" for i, line in enumerate(lines)) for start, end in pairwise(cuts)
    ]


def _is_prompt(path: Path) -> bool:
    suffix = path.suffix.casefold()
    parts = {part.casefold() for part in path.parts}
    if _HISTORY_NAME.match(path.name) or not parts.isdisjoint({"changelog", "changelogs"}):
        return False
    return suffix in _SUFFIXES or (suffix in _PROMPT_SUFFIXES and not parts.isdisjoint({"prompt", "prompts"}))


def _repeats(source: str) -> list[tuple[_Unit, int]]:
    first: dict[str, tuple[int, int]] = {}
    covered: set[int] = set()
    repeats: list[tuple[_Unit, int]] = []
    ordered = sorted(_units(source), key=lambda unit: (unit.line, unit.kind != "paragraph"))
    for unit in ordered:
        if unit.line in covered and unit.kind == "sentence":
            continue
        original, original_end = first.setdefault(unit.key, (unit.line, unit.end_line))
        if original <= unit.line <= original_end:
            continue
        repeats.append((unit, original))
        covered.update(range(unit.line, unit.end_line + 1))
    return repeats


def _units(source: str) -> list[_Unit]:
    units: list[_Unit] = []
    for _, block in _prose_blocks(source):
        text = " ".join(_LIST_ITEM.sub("", line, count=1) for _, line in block)
        key = _normalize(text)
        if len(key.split()) >= _MIN_WORDS:
            units.append(_Unit(block[0][0], block[-1][0], key, "paragraph"))
        units.extend(_sentence_units(block))
    return units


def _prose_blocks(source: str) -> list[tuple[int, list[tuple[int, str]]]]:
    blocks: list[tuple[int, list[tuple[int, str]]]] = []
    current: list[tuple[int, str]] = []
    fence: str | None = None
    comment = False
    indented = False
    previous_blank = True
    lines = source.splitlines()
    start = 1 if lines[:1] == ["---"] and "---" in lines[1:] else 0
    if start:
        start = lines.index("---", 1) + 1
    for number, line in enumerate(lines[start:], start=start + 1):
        stripped = line.strip()
        if fence is not None:
            fence = None if stripped.startswith(fence) else fence
            continue
        indented = (
            bool(stripped)
            and _LIST_ITEM.match(line) is None
            and _INDENTED.match(line) is not None
            and (previous_blank or indented)
        )
        previous_blank = not stripped
        if indented:
            current = _flush(blocks, current)
            continue
        if (opening := _FENCE.match(line)) is not None:
            fence = opening.group(1)
            current = _flush(blocks, current)
            continue
        comment = _comment_state(stripped, inside=comment)
        skipped = comment or stripped.startswith(("<!--", "|", "#", "---", "***", "<", ">")) or not stripped
        if skipped:
            current = _flush(blocks, current)
            continue
        if _LIST_ITEM.match(line):
            current = _flush(blocks, current)
        current.append((number, stripped))
    _flush(blocks, current)
    return blocks


def _flush(blocks: list[tuple[int, list[tuple[int, str]]]], current: list[tuple[int, str]]) -> list[tuple[int, str]]:
    if current:
        blocks.append((current[0][0], current))
    return []


def _comment_state(stripped: str, *, inside: bool) -> bool:
    if inside:
        return "-->" not in stripped
    return stripped.startswith("<!--") and "-->" not in stripped


def _normalize(text: str) -> str:
    return _SPACES.sub(" ", _MARKUP.sub(" ", text)).strip().casefold().rstrip(".!?:;, ")


def _sentence_units(block: list[tuple[int, str]]) -> list[_Unit]:
    units: list[_Unit] = []
    for number, line in block:
        for sentence in _SENTENCE_END.split(_LIST_ITEM.sub("", line, count=1)):
            key = _normalize(sentence)
            if len(key.split()) >= _MIN_WORDS:
                units.append(_Unit(number, number, key, "sentence"))
    return units
