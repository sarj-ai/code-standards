from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, Literal, final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._markdown_prose import LIST_ITEM, ProseLine, is_history, prose_blocks
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_MIN_WORDS = 10
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`\"'(\[])")
_MARKUP = re.compile(r"[`*_#>\[\]()|~]")
_SPACES = re.compile(r"\s+")
_SUFFIXES = frozenset({".md", ".mdx", ".prompt"})
_BRANCH = re.compile(r"^\s*\{%-?\s*(?:else|elif|endif)\b")
_PROMPT_SUFFIXES = frozenset({".txt", ".j2", ".jinja", ".jinja2"})
_EXAMPLE_PATH = "AGENTS.md"
_RULE_TEXT = "Always run the focused test suite for the changed package before asking anyone for a review."
_BAD = f"# Rules\n\n{_RULE_TEXT}\n\n## Review\n\n{_RULE_TEXT}\n"
_GOOD = f"# Rules\n\n{_RULE_TEXT}\n\n## Review\n\nRequest review once the focused tests pass.\n"


type _UnitKind = Literal["paragraph", "sentence"]


@dataclass(frozen=True, slots=True)
class _Unit:
    line: int
    end_line: int
    key: str
    kind: _UnitKind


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
        examples={
            "repeated-sentence": RuleExample(
                title="The same instruction appears twice in one file",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _BAD},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "distinct-instructions": RuleExample(
                title="Each instruction appears once",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _GOOD},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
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
    if is_history(path):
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
    for block in prose_blocks(source):
        if block[0].is_heading:
            continue
        text = " ".join(LIST_ITEM.sub("", line.text, count=1) for line in block)
        key = _normalize(text)
        if len(key.split()) >= _MIN_WORDS:
            units.append(_Unit(block[0].number, block[-1].number, key, "paragraph"))
        units.extend(_sentence_units(block))
    return units


def _normalize(text: str) -> str:
    return _SPACES.sub(" ", _MARKUP.sub(" ", text)).strip().casefold().rstrip(".!?:;, ")


def _sentence_units(block: Sequence[ProseLine]) -> list[_Unit]:
    units: list[_Unit] = []
    for line in block:
        for sentence in _SENTENCE_END.split(LIST_ITEM.sub("", line.text, count=1)):
            key = _normalize(sentence)
            if len(key.split()) >= _MIN_WORDS:
                units.append(_Unit(line.number, line.number, key, "sentence"))
    return units
