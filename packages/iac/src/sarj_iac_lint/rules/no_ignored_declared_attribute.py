from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import comma_parts, literal_string, object_members, tokens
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_META = frozenset({"count", "for_each", "depends_on", "provider", "lifecycle", "provisioner", "connection"})

type _Path = tuple[str, ...]


@final
class NoIgnoredDeclaredAttribute(Rule):
    id = "no-ignored-declared-attribute"
    code = "SARJ252"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Do not ignore changes to a map or map key that the same resource declares.",
        rationale=(
            "ignore_changes on a whole map stops Terraform enforcing every entry the body declares in it, and"
            " an ignored map key that the body assigns is never applied after create, so the code shows a "
            "value the deployed resource does not have."
        ),
        remediation=(
            'Ignore only the keys another owner writes, for example annotations["cloud.google.com/neg"], or stop '
            "declaring the value and name its owner. Read the plan before you apply: it can overwrite the live value and "
            "remove live keys that are neither declared nor ignored."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports an ignore_changes entry that names a whole map attribute whose keys the resource body declares, or a string-keyed map entry the body assigns.",
            "ignore_changes = all, whole blocks such as traffic or node_config, and leaf attributes such as image or replicas are not reported.",
            "Map keys are read only from object literals written in the body.",
            "A value that a deploy pipeline owns after create, or that sits on an immutable field, is reported too.",
        ),
        examples={
            "whole-map": RuleExample(
                title="The ignored map hides the declared annotation",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "kubernetes_service_v1" "edge" {\n  metadata {\n'
                    '    annotations = { "networking.gke.io/load-balancer-ip-addresses" = var.address_name }\n  }\n'
                    "  lifecycle {\n    ignore_changes = [metadata[0].annotations]\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "controller-key": RuleExample(
                title="Ignore only the key the controller writes",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "kubernetes_service_v1" "edge" {\n  metadata {\n'
                    '    annotations = { "networking.gke.io/load-balancer-ip-addresses" = var.address_name }\n  }\n'
                    '  lifecycle {\n    ignore_changes = [metadata[0].annotations["cloud.google.com/neg-status"]]\n'
                    "  }\n}\n"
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
        if path.suffix.lower() != ".tf" or "ignore_changes" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                ignored.line,
                ignored.col,
                self.code,
                f"ignore_changes covers {'.'.join(entry)}, which this resource declares; the declared value is never "
                "enforced after create, so ignore only the keys another owner writes. Read the plan before you apply: it can "
                "overwrite the live value and remove live keys that are neither declared nor ignored",
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource"
            and (lifecycle := block.child("lifecycle")) is not None
            and (ignored := lifecycle.attribute("ignore_changes")) is not None
            for entry in _declared_entries(block, ignored.value)
        ]


def _declared_entries(block: Block, ignored: str) -> Iterator[_Path]:
    keys = set(_map_keys(block, ()))
    for entry in _entries(ignored):
        keyed = any(segment.startswith('"') for segment in entry)
        plain = tuple(segment.strip('"') for segment in entry)
        if any(key[: len(plain)] == plain and len(plain) == len(key) - (not keyed) for key in keys):
            yield plain


def _entries(value: str) -> Iterator[_Path]:
    parts = tokens(value)
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return
    for item in comma_parts(parts[1:-1]):
        segments: list[str] = []
        for part in item:
            if part in {"[", "]", "."} or part.isdigit():
                continue
            if literal_string(part) is not None:
                segments.append(f'"{literal_string(part)}"')
            elif part.replace("_", "").replace(".", "").isalnum():
                segments.extend(part.split("."))
            else:
                segments = []
                break
        if segments:
            yield tuple(segments)


def _map_keys(block: Block, prefix: _Path) -> Iterator[_Path]:
    for attribute in block.attributes:
        members = object_members(tokens(attribute.value)) if attribute.value.lstrip().startswith("{") else None
        for key in members or {}:
            yield (*prefix, attribute.name, literal_string(key) or key)
    for child in block.blocks:
        if child.type in _META and not prefix:
            continue
        if child.type == "dynamic" and child.labels:
            content = child.child("content")
            if content is not None:
                yield from _map_keys(content, (*prefix, child.labels[0]))
        else:
            yield from _map_keys(child, (*prefix, child.type))
