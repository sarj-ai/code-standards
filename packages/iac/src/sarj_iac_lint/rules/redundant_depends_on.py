from __future__ import annotations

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

_ADDRESS = re.compile(r"(?:data\.)?(?!module\.|var\.|local\.)[a-z][a-z0-9_]*\.[A-Za-z_][\w-]*")
_LOCAL = re.compile(r"local\.([A-Za-z_][\w-]*)")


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
            if _ADDRESS.fullmatch(_without_prefix(entry)) and _referenced(entry, references)
        }
        if redundant:
            found.append(RedundantEntry(attribute, last, entries, redundant))
    return tuple(found)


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
    dropped = frozenset(redundant)
    kept = [entry for entry in found.entries if entry not in dropped]
    if kept and first == last:
        return _single_line_edit(lines[first - 1], offsets[first - 1], kept)
    if kept:
        return _multi_line_edits(lines, offsets, first, last, redundant)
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
    lines: Sequence[str], offsets: Sequence[int], first: int, last: int, redundant: Sequence[str]
) -> list[TextEdit]:
    edits: list[TextEdit] = []
    pending = set(redundant)
    for number in range(first + 1, last):
        entry = lines[number - 1].strip().removesuffix(",").strip()
        if entry in pending:
            pending.remove(entry)
            edits.append(TextEdit(offsets[number - 1], offsets[number], ""))
    return [] if pending else edits


def _entries(value: str) -> tuple[str, ...]:
    parts = tokens(value)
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
    yield from (token for previous, token in pairwise(("", *tokens(value))) if previous != ".")
    for expression in template_expressions(value):
        yield from _lexemes(expression)


def _referenced(entry: str, references: AbstractSet[str]) -> bool:
    address = _without_prefix(entry)
    return any(
        token == address or token.startswith((f"{address}.", f"{address}["))
        for token in map(_without_prefix, references)
    )


def _without_prefix(address: str) -> str:
    return address.removeprefix("resource.")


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
