from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import blocks, comma_parts, comment_locations, physical_lines, template_expressions, tokens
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
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_ADDRESS = re.compile(r"(?:data\.)?(?!module\.|var\.|local\.)[a-z][a-z0-9_]*\.[^\W\d][\w-]*")
_LOCAL = re.compile(r"local\.([^\W\d][\w-]*)")
_TRAVERSAL_PART = re.compile(r"[\w-]+(?:\.[\w-]+)*")


@dataclass(frozen=True, slots=True)
class Position:
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class RedundantEntry:
    attribute: Attribute
    last_line: int
    entries: tuple[str, ...]
    redundant: Mapping[str, Position]


@final
class RedundantDependsOn(Rule):
    id = "redundant-depends-on"
    code = "SARJ243"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Remove depends_on entries that a reference in the same resource already implies.",
        rationale=(
            "Terraform orders a resource after every resource or data source its arguments reference. Listing the "
            "same object in depends_on adds no edge to the dependency graph, so the entry is text that changes no "
            "plan and suggests an ordering need that the configuration already states."
        ),
        remediation="Delete the entry; delete the whole depends_on argument when every entry is implied.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Only resource blocks are checked. Module and data blocks keep depends_on: on a module it orders "
                "every object inside the module, and on a data source it defers the read, which a reference does not."
            ),
            "Module entries are never reported; depending on a whole module is wider than referencing one output.",
            "References inside the lifecycle block, including replace_triggered_by and conditions, are not counted.",
            "A reference through locals counts when those locals are in the same file; locals in other files are not read.",
            "Transitive ordering through another resource is not inferred.",
            "The safe fix deletes whole lines or rewrites a single-line list, and skips arguments that carry comments.",
        ),
        examples={
            "referenced-namespace": RuleExample(
                title="A reference already orders the resource after its namespace",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "kubernetes_service_account" "agent" {\n'
                    "  metadata {\n"
                    "    namespace = kubernetes_namespace.voice.metadata[0].name\n"
                    "  }\n"
                    "  depends_on = [kubernetes_namespace.voice]\n"
                    "}\n"
                },
                fixed_files={
                    "main.tf": 'resource "kubernetes_service_account" "agent" {\n'
                    "  metadata {\n"
                    "    namespace = kubernetes_namespace.voice.metadata[0].name\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "unreferenced-dependency": RuleExample(
                title="Keep an ordering that no argument expresses",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "google_project_iam_member" "grant" {\n'
                    '  member     = "group:ops@example.com"\n'
                    "  depends_on = [google_iam_workload_identity_pool.pool]\n"
                    "}\n"
                },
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
                path=path,
                line=position.line,
                col=position.col,
                code=self.code,
                message=(
                    f"depends_on entry {entry} is already implied by a reference to it in this resource; "
                    "delete the entry"
                ),
            )
            for found in redundant_entries(source)
            for entry, position in found.redundant.items()
        ]


def redundant_entries(source: str) -> tuple[RedundantEntry, ...]:
    try:
        top = blocks(source)
    except ValueError:
        return ()
    lines = physical_lines(source)
    local_values = _local_values(top)
    found: list[RedundantEntry] = []
    for block in top:
        if block.type != "resource" or (attribute := block.attribute("depends_on")) is None:
            continue
        entries = _entries(attribute.value)
        if not entries:
            continue
        references = _with_locals(set(_references(block, top=True)), local_values)
        last = _last_line(lines, attribute)
        redundant = {
            entry: _entry_position(lines, attribute, last, entry)
            for entry in entries
            if _ADDRESS.fullmatch(entry) and _referenced(entry, references)
        }
        if redundant:
            found.append(RedundantEntry(attribute, last, entries, redundant))
    return tuple(found)


def drop_depends_on_entries(
    block: Block,
    *,
    targets: AbstractSet[str],
    lines: Sequence[str],
    plain_lines: Sequence[str],
    offsets: Sequence[int],
    commented_lines: AbstractSet[int],
) -> list[TextEdit] | None:
    if (attribute := block.attribute("depends_on")) is None:
        return []
    entries = _entries(attribute.value)
    if not entries:
        joined = join_dot_tokens(tokens(attribute.value))
        return None if any(target in joined or target in attribute.value for target in targets) else []
    redundant = [entry for entry in entries if entry in targets]
    if not redundant:
        return []
    last = _last_line(plain_lines, attribute)
    if not commented_lines.isdisjoint(range(attribute.line, last + 1)):
        return None
    edits = _attribute_edits(RedundantEntry(attribute, last, entries, {}), redundant, lines, offsets)
    return edits or None


def local_values_map(top: Sequence[Block]) -> dict[str, str]:
    return _local_values(top)


def expand_local_references(references: set[str], local_values: Mapping[str, str]) -> set[str]:
    return _with_locals(references, local_values)


def expression_lexemes(value: str) -> Iterator[str]:
    return _lexemes(value)


def join_dot_tokens(raw_tokens: Sequence[str]) -> tuple[str, ...]:
    joined: list[str] = []
    idx = 0
    while idx < len(raw_tokens):
        tok = raw_tokens[idx]
        if (
            tok == "."
            and joined
            and idx + 1 < len(raw_tokens)
            and _can_join_across_dot(joined[-1], raw_tokens[idx + 1])
        ):
            joined[-1] = f"{joined[-1]}.{raw_tokens[idx + 1]}"
            idx += 2
            continue
        if joined and _is_adjacent_dot_join(joined[-1], tok):
            joined[-1] = f"{joined[-1]}{tok}"
            idx += 1
            continue
        joined.append(tok)
        idx += 1
    return tuple(joined)


def _is_dot_part(tok: str) -> bool:
    stripped = tok.strip(".")
    return bool(stripped) and ".." not in tok and _TRAVERSAL_PART.fullmatch(stripped) is not None


def _is_dot_tail(tok: str) -> bool:
    return _is_dot_part(tok.removesuffix("..."))


def _can_join_across_dot(prev: str, nxt: str) -> bool:
    return not prev.endswith(".") and not nxt.startswith(".") and _is_dot_part(prev) and _is_dot_tail(nxt)


def _is_adjacent_dot_join(prev: str, tok: str) -> bool:
    return (prev.endswith(".") ^ tok.startswith(".")) and _is_dot_part(prev) and _is_dot_tail(tok)


def attribute_last_line(lines: Sequence[str], attribute: Attribute) -> int:
    return _last_line(lines, attribute)


def depends_on_edits(source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    allowed = {Position(diagnostic.line, diagnostic.col) for diagnostic in diagnostics}
    lines = physical_lines(source, keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    commented = {line for line, _ in comment_locations(source)}
    edits: list[TextEdit] = []
    for found in redundant_entries(source):
        redundant = [entry for entry, position in found.redundant.items() if position in allowed]
        if redundant and commented.isdisjoint(range(found.attribute.line, found.last_line + 1)):
            edits.extend(_attribute_edits(found, redundant, lines, offsets))
    return edits


def _attribute_edits(
    found: RedundantEntry, redundant: Sequence[str], lines: Sequence[str], offsets: Sequence[int]
) -> list[TextEdit]:
    first, last = found.attribute.line, found.last_line
    target_set = frozenset(redundant)
    kept = [entry for entry in found.entries if entry not in target_set]
    if kept and first == last:
        return _single_line_edit(lines[first - 1], offsets[first - 1], kept)
    if kept:
        expected = Counter(entry for entry in found.entries if entry in target_set)
        return _multi_line_edits(lines, offsets, first, last, expected)
    if not lines[first - 1][: found.attribute.col - 1].strip() and not lines[last - 1].rstrip().rsplit("]", 1)[-1]:
        return [TextEdit(offsets[first - 1], offsets[last], "")]
    return []


def _single_line_edit(line: str, start: int, kept: Sequence[str]) -> list[TextEdit]:
    match = re.fullmatch(r"(\s*depends_on\s*=\s*)\[[^\]]*\](\s*)", line)
    if match is None:
        return []
    replacement = f"{match.group(1)}[{', '.join(kept)}]{match.group(2)}"
    return [TextEdit(start, start + len(line), replacement)]


def _multi_line_edits(
    lines: Sequence[str], offsets: Sequence[int], first: int, last: int, expected: Counter[str]
) -> list[TextEdit]:
    if lines[last - 1].strip().startswith(","):
        return []
    non_empty = [number for number in range(first + 1, last) if lines[number - 1].strip()]
    for pos, number in enumerate(non_empty):
        stripped = lines[number - 1].strip()
        if stripped.startswith(",") or (pos < len(non_empty) - 1 and not stripped.endswith(",")):
            return []
    matched: Counter[str] = Counter()
    edits: list[TextEdit] = []
    for number in non_empty:
        entry = lines[number - 1].strip().removesuffix(",").strip()
        if entry in expected:
            matched[entry] += 1
            edits.append(TextEdit(offsets[number - 1], offsets[number], ""))
    return edits if matched == expected else []


def _entries(value: str) -> tuple[str, ...]:
    parts = join_dot_tokens(tokens(value))
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return ()
    entries = tuple("".join(part) for part in comma_parts(parts[1:-1]) if part)
    return entries if all(len(part) == 1 for part in comma_parts(parts[1:-1]) if part) else ()


def _references(block: Block, *, top: bool) -> Iterator[str]:
    for attribute in block.attributes:
        if not (top and attribute.name == "depends_on"):
            yield from _lexemes(attribute.value)
    for child in block.blocks:
        if not (top and child.type == "lifecycle"):
            yield from _references(child, top=False)


def _local_values(top: Sequence[Block]) -> dict[str, str]:
    return {
        attribute.name: attribute.value for block in top if block.type == "locals" for attribute in block.attributes
    }


def _with_locals(references: set[str], local_values: Mapping[str, str]) -> set[str]:
    pending = list(references)
    while pending:
        match = _LOCAL.match(pending.pop())
        if match is not None and (value := local_values.get(match.group(1))) is not None:
            added = set(_lexemes(value)) - references
            references |= added
            pending.extend(added)
    return references


def _lexemes(value: str) -> Iterator[str]:
    yield from (
        token for previous, token in pairwise(("", *join_dot_tokens(tokens(value)))) if not previous.endswith(".")
    )
    for expression in template_expressions(value):
        yield from _lexemes(expression)


def _referenced(entry: str, references: AbstractSet[str]) -> bool:
    return any(token == entry or token.startswith((f"{entry}.", f"{entry}[")) for token in references)


def _entry_position(lines: Sequence[str], attribute: Attribute, last: int, entry: str) -> Position:
    for number in range(attribute.line, last + 1):
        if (match := re.search(rf"(?<![\w.]){re.escape(entry)}(?![\w.\[-])", lines[number - 1])) is not None:
            return Position(number, match.start() + 1)
    return Position(attribute.line, attribute.col)


def _last_line(lines: Sequence[str], attribute: Attribute) -> int:
    depth = 0
    for number in range(attribute.line, len(lines) + 1):
        text = lines[number - 1][attribute.col - 1 :] if number == attribute.line else lines[number - 1]
        depth += text.count("[") - text.count("]")
        if depth <= 0:
            return number
    return attribute.line
