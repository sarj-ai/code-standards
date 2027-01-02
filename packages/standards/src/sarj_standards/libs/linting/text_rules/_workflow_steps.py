from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path


PIPEFAIL_SHELL = re.compile(r"(?:(?:/usr)?/bin/)?bash(?:\s(?:.*\s)?-[a-zA-Z]*o\s+pipefail\b.*)?")
_HEREDOC_TOKEN: Final = re.compile(r"(?<!<)<<-?(?!<)\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_.-]+))")


class WorkflowTargetKind(StrEnum):
    WORKFLOW = "workflow"
    ACTION = "action"


def workflow_steps(path: Path, source: str, *, needle: str) -> list[MappingNode]:
    kind = target_kind(path)
    if kind is None or needle not in source.lower():
        return []
    try:
        root = compose_yaml(source)
    except yaml.YAMLError:
        return []
    if not isinstance(root, MappingNode):
        return []
    return list(_step_nodes(root, kind))


def target_kind(path: Path) -> WorkflowTargetKind | None:
    if path.suffix.lower() not in {".yml", ".yaml"}:
        return None
    if path.parent.name == "workflows" and path.parent.parent.name == ".github":
        return WorkflowTargetKind.WORKFLOW
    parts = path.parts
    if path.name.lower() in {"action.yml", "action.yaml"} and any(
        parts[index : index + 2] == (".github", "actions") for index in range(len(parts) - 2)
    ):
        return WorkflowTargetKind.ACTION
    return None


def _step_nodes(root: MappingNode, kind: WorkflowTargetKind) -> Iterator[MappingNode]:
    if kind is WorkflowTargetKind.ACTION:
        runs = mapping_value(root, "runs")
        steps = mapping_value(runs, "steps") if isinstance(runs, MappingNode) else None
        yield from mapping_sequence(steps)
        return
    jobs = mapping_value(root, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for _, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            yield from mapping_sequence(mapping_value(job, "steps"))


def mapping_sequence(node: Node | None) -> Iterator[MappingNode]:
    if not isinstance(node, SequenceNode):
        return
    for item in sequence_items(node):
        if isinstance(item, MappingNode):
            yield item


def with_input_node(step: MappingNode, input_name: str) -> Node | None:
    with_node = mapping_value(step, "with")
    if not isinstance(with_node, MappingNode):
        return None
    lower = input_name.lower()
    return next(
        (value for key, value in reversed(mapping_items(with_node)) if scalar_text(key).lower() == lower),
        None,
    )


def uses_action(step: MappingNode, actions: frozenset[str]) -> ScalarNode | None:
    uses = mapping_value(step, "uses")
    if not isinstance(uses, ScalarNode):
        return None
    action, separator, ref = scalar_text(uses).strip().partition("@")
    if not (separator and ref.strip()) or action.lower() not in actions:
        return None
    return uses


def is_github_expression(text: str) -> bool:
    start = text.find("${{")
    if start == -1:
        return False
    end = text.find("}}", start + 3)
    return end != -1 and bool(text[start + 3 : end].strip())


def mapping_value(node: MappingNode, name: str) -> Node | None:
    return next((value for key, value in mapping_items(node) if scalar_text(key) == name), None)


def find_heredoc_delimiter(line: str) -> str | None:
    unquoted = _strip_arithmetic_and_quotes(line)
    if (match := _HEREDOC_TOKEN.search(unquoted)) is None:
        return None
    return match.group(1) or match.group(2) or match.group(3)


def _strip_arithmetic_and_quotes(line: str) -> str:
    cleaned = re.sub(r"\$\(\([^)]*\)\)", "", line)
    out: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(cleaned):
        char = cleaned[index]
        if quote is None and char in {"'", '"'}:
            if _follows_heredoc_operator(out):
                end = cleaned.find(char, index + 1)
                if end != -1:
                    out.append(cleaned[index : end + 1])
                    index = end + 1
                    continue
            quote = char
            out.append(" ")
        elif quote is not None:
            if char == "\\" and quote == '"' and index + 1 < len(cleaned):
                index += 1
            elif char == quote:
                quote = None
            out.append(" ")
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _follows_heredoc_operator(chars: Sequence[str]) -> bool:
    return "".join(chars).rstrip().endswith(("<<", "<<-"))


def strip_inline_comment(raw_line: str) -> str:
    quote: str | None = None
    index = 0
    while index < len(raw_line):
        char = raw_line[index]
        if quote is None:
            if char in {"'", '"'}:
                quote = char
            elif char == "\\" and index + 1 < len(raw_line):
                index += 1
            elif char == "#" and (index == 0 or raw_line[index - 1].isspace()):
                return raw_line[:index].strip()
        elif char == "\\" and quote == '"' and index + 1 < len(raw_line):
            index += 1
        elif char == quote:
            quote = None
        index += 1
    return raw_line.strip()
