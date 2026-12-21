from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import comma_parts, literal_string, object_members, strip_outer_parentheses, tokens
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
from sarj_iac_lint.rules._literal_policy import local_collections
from sarj_iac_lint.terraform import is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_FILE_FUNCTIONS = frozenset({"file", "filebase64", "templatefile"})
_LOCAL_PREFIX = "local."
_MAX_LOCAL_DEPTH = 2
_STEP_RE = re.compile(r'(?P<name>[A-Za-z_][\w-]*)|\[\s*(?P<index>\d+|"[^"]*")\s*\]')
_STARTUP = (
    'resource "google_compute_instance" "bridge" {\n'
    '  name                    = "bridge"\n'
    '  metadata_startup_script = templatefile("${path.module}/startup.sh.tftpl", { port = 8080 })\n'
)


@final
class NoIgnoredRenderedFile(Rule):
    id = "no-ignored-rendered-file"
    code = "SARJ237"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Do not ignore changes to an attribute rendered from a repository file.",
        rationale=(
            "When lifecycle.ignore_changes names an attribute whose value comes from file(), filebase64() or "
            "templatefile(), edits to that file merge and plan clean but never reach the resource. The repository "
            "then describes a script or configuration the running resource does not have, and the real change "
            "happens later by hand or not at all."
        ),
        remediation=(
            "Remove the attribute from ignore_changes so a template edit shows up in the plan. Prefer an attribute "
            "whose new value takes effect without a rebuild, such as metadata.startup-script on a Compute Engine "
            "instance, which runs on every boot. cloud-init user data (Azure custom_data or user_data, AWS "
            "user_data) runs only on first boot, so make an edit replace the machine (Azure custom_data does; on AWS "
            "set user_data_replace_on_change) or deliver the file another way, such as a VM extension."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks resource lifecycle blocks in native .tf files; override files are skipped.",
            "Resolves top-level attributes, nested blocks, string map keys and locals declared in the same file.",
            "ignore_changes = all is reported when any configured attribute of the resource is rendered from a file.",
        ),
        examples={
            "ignored-startup-script": RuleExample(
                title="Edits to the startup template never reach the instance",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _STARTUP + "  lifecycle {\n    ignore_changes = [metadata_startup_script]\n  }\n}\n"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "planned-startup-script": RuleExample(
                title="Template edits show up in the plan",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _STARTUP + "}\n"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix != ".tf" or "ignore_changes" not in source or is_terraform_override(path):
            return []
        try:
            blocks = terraform_blocks(path, source)
        except ValueError:
            return []
        local_values = local_collections(blocks)
        findings: list[Diagnostic] = []
        for block in blocks:
            lifecycle = block.child("lifecycle") if block.type == "resource" else None
            ignored = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
            if ignored is None:
                continue
            rendered = next(
                (item.name for item in _ignored_values(block, ignored.value) if _rendered(item.value, local_values)),
                None,
            )
            if rendered is not None:
                findings.append(
                    Diagnostic(
                        path,
                        ignored.line,
                        ignored.col,
                        self.code,
                        f"ignore_changes hides edits to {rendered}, which is rendered from a repository file, so a "
                        "merged change to that file never reaches the resource. Render it into an attribute that "
                        "updates in place and stop ignoring it.",
                    )
                )
        return findings


@dataclass(frozen=True, slots=True)
class _IgnoredValue:
    name: str
    value: tuple[str, ...]


def _ignored_values(block: Block, expression: str) -> Iterator[_IgnoredValue]:
    parts = strip_outer_parentheses(tokens(expression))
    if parts == ("all",):
        yield from _configured_values(block, "")
        return
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return
    for entry in comma_parts(parts[1:-1]):
        name = "".join(entry)
        value = _resolve(block, name)
        if value is not None:
            yield _IgnoredValue(name, value)


def _configured_values(block: Block, prefix: str) -> Iterator[_IgnoredValue]:
    for attribute in block.attributes:
        yield _IgnoredValue(f"{prefix}{attribute.name}", tokens(attribute.value))
    for child in block.blocks:
        if child.type not in {"lifecycle", "provisioner", "connection"}:
            yield from _configured_values(child, f"{prefix}{child.type}.")


@dataclass(frozen=True, slots=True)
class _Step:
    name: str
    index: str | None


def _resolve(block: Block, path: str) -> tuple[str, ...] | None:
    current = block
    for step in _steps(path):
        if (attribute := current.attribute(step.name)) is not None:
            return _member_value(tokens(attribute.value), step.index)
        children = [child for child in current.blocks if child.type == step.name]
        offset = int(step.index) if step.index is not None and step.index.isdigit() else 0
        if offset >= len(children):
            return None
        current = children[offset]
    return None


def _steps(path: str) -> list[_Step]:
    steps: list[_Step] = []
    for match in _STEP_RE.finditer(path):
        index = match.group("index")
        if index is None:
            steps.append(_Step(match.group("name"), None))
        elif steps and steps[-1].index is None:
            steps[-1] = _Step(steps[-1].name, index)
    return steps


def _member_value(value: tuple[str, ...], index: str | None) -> tuple[str, ...] | None:
    key = literal_string(index) if index is not None else None
    if key is None:
        return value
    return (object_members(strip_outer_parentheses(value)) or {}).get(key)


def _rendered(value: tuple[str, ...], local_values: Mapping[str, str], depth: int = 0) -> bool:
    if any(name in _FILE_FUNCTIONS and following == "(" for name, following in pairwise(value)):
        return True
    return depth < _MAX_LOCAL_DEPTH and any(
        part.startswith(_LOCAL_PREFIX)
        and (local := part.removeprefix(_LOCAL_PREFIX).split(".", 1)[0]) in local_values
        and _rendered(tokens(local_values[local]), local_values, depth + 1)
        for part in value
    )
