from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import blocks, located_tokens, physical_lines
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
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import Final

    from sarj_iac_lint._hcl import Block, Token


_TO_SET = frozenset({"toset", "tolist"})
_CONVERTED_BY: Final[Mapping[str, frozenset[str]]] = {
    "sort": frozenset({"tolist"}),
    "toset": _TO_SET,
    "setunion": _TO_SET,
    "setintersection": _TO_SET,
    "setsubtract": _TO_SET,
}
_CLOSING: Final[Mapping[str, str]] = {"(": ")", "[": "]", "{": "}"}
_GUARDS = frozenset({"validation", "precondition", "postcondition", "assert"})


class _Conversion(NamedTuple):
    outer: str
    name: Token
    opening: Token
    closing: Token


def _filter(expression: str) -> dict[str, str]:
    return {"main.tf": f'locals {{\n  project_filter = join(" OR ", {expression})\n}}\n'}


@final
class NoRedundantCollectionConversion(Rule):
    id = "no-redundant-collection-conversion"
    code = "SARJ296"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Pass a collection directly to a function that already converts it.",
        rationale=(
            "sort() turns its argument into a list of strings, and toset(), setunion(), setintersection() and "
            "setsubtract() turn theirs into sets. Converting a list or set first gives the same result and makes the "
            "reader look for a reason."
        ),
        remediation="Remove the inner tolist() or toset() and keep its argument.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "sort(toset(x)) is not reported, because toset() removes duplicates.",
            "tolist([...]) is not reported, because it can refuse mixed element types that the outer function accepts.",
            "For values unknown until apply, a plan can show more after the fix, such as the length of a sorted list.",
            "Only a conversion that is the whole argument is reported, not tolist(x)[0] or a branch of a conditional.",
            "Expressions inside strings and heredocs are not checked.",
            "validation, precondition, postcondition and assert blocks are not checked.",
        ),
        examples={
            "sorted-list-of-set": RuleExample(
                title="sort() already accepts a set",
                outcome=ExampleOutcome.MATCH,
                files=_filter("sort(tolist(var.projects))"),
                fixed_files=_filter("sort(var.projects)"),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "deduplicated-before-sort": RuleExample(
                title="toset() removes duplicates before the sort",
                outcome=ExampleOutcome.NO_MATCH,
                files=_filter("sort(toset(var.projects))"),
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
                found.name.line,
                found.name.col,
                self.code,
                f"{found.outer}() converts its argument itself; remove {found.name.text}() around it",
                severity=DefaultLevel.WARNING,
            )
            for found in _conversions(source)
        ]


def redundant_conversion_edits(source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    allowed = {(diagnostic.line, diagnostic.col) for diagnostic in diagnostics}
    offsets = [0]
    for line in physical_lines(source, keepends=True):
        offsets.append(offsets[-1] + len(line))
    edits: list[TextEdit] = []
    for found in _conversions(source):
        if (found.name.line, found.name.col) in allowed:
            for token in (found.name, found.opening, found.closing):
                start = offsets[token.line - 1] + token.col - 1
                edits.append(TextEdit(start, start + len(token.text), ""))
    return edits


def _conversions(source: str) -> Iterator[_Conversion]:
    if "tolist" not in source and "toset" not in source:
        return
    toks = located_tokens(source)
    closings = _closings(toks)
    guarded = [range(block.line, block.end_line + 1) for block in _guards(blocks(source))]
    for at, token in enumerate(toks):
        inner = _CONVERTED_BY.get(token.text)
        if inner is None or at + 1 not in closings or (at and toks[at - 1].text == ":" == toks[at - 2].text):
            continue
        for start in _arguments(toks, closings, at + 1):
            if (
                toks[start].text in inner
                and start + 1 in closings
                and not (toks[start].text == "tolist" and toks[start + 2].text == "[")
                and _is_whole_argument(toks, closings, start + 1)
                and not any(toks[start].line in lines for lines in guarded)
            ):
                yield _Conversion(token.text, toks[start], toks[start + 1], toks[closings[start + 1]])


def _is_whole_argument(toks: Sequence[Token], closings: Mapping[int, int], opening: int) -> bool:
    end = closings[opening]
    last = toks[end - 1].text
    return (
        toks[end + 1].text in {",", ")"}
        and len(_arguments(toks, closings, opening)) == 1
        and last != ","
        and not last.endswith("...")
    )


def _closings(toks: Sequence[Token]) -> dict[int, int]:
    opened: list[int] = []
    pairs: dict[int, int] = {}
    for at, token in enumerate(toks):
        if token.text in _CLOSING:
            opened.append(at)
        elif opened and token.text == _CLOSING[toks[opened[-1]].text]:
            pairs[opened.pop()] = at
    return pairs


def _arguments(toks: Sequence[Token], closings: Mapping[int, int], opening: int) -> list[int]:
    end = closings[opening]
    starts = [opening + 1]
    at = opening + 1
    while at < end:
        if toks[at].text == ",":
            starts.append(at + 1)
        at = closings.get(at, at) + 1
    return [start for start in starts if start < end]


def _guards(found: Iterable[Block]) -> Iterator[Block]:
    for block in found:
        if block.type in _GUARDS:
            yield block
        else:
            yield from _guards(block.blocks)
