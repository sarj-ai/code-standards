from enum import StrEnum
import re
from typing import TYPE_CHECKING

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


PIPEFAIL_SHELL = re.compile(r"(?:(?:/usr)?/bin/)?bash(?:\s(?:.*\s)?-[a-zA-Z]*o\s+pipefail\b.*)?")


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
        yield from _mapping_sequence(steps)
        return
    jobs = mapping_value(root, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for _, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            yield from _mapping_sequence(mapping_value(job, "steps"))


def _mapping_sequence(node: Node | None) -> Iterator[MappingNode]:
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
