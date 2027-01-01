from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import (
    call_arguments,
    comma_parts,
    literal_string,
    object_members,
    strip_outer_parentheses,
    structural_tokens,
    tokens,
)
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
from sarj_iac_lint.rules._literal_policy import group_body, local_collections, resolve_local_tokens
from sarj_iac_lint.terraform import is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block, StructuralToken


_FILE_FUNCTIONS = frozenset({"file", "filebase64", "templatefile"})
_STRING_TRANSFORMS = frozenset({"base64encode", "chomp", "lower", "trimspace", "upper"})
_SECRET_VERSIONS = frozenset({"google_secret_manager_secret_version", "google_secret_manager_regional_secret_version"})
_LOCAL_PREFIX = "local."
_MAX_RENDER_DEPTH = 2
_MAX_LOCAL_ALIAS_DEPTH = 16
_OPENERS = frozenset("([{")
_CLOSERS = frozenset(")]}")
_MIN_OBJECT_ITEM_TOKENS = 3
_STATIC_IDENT_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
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
            "secret_data = file(...) of a Google Secret Manager version is assumed to seed a secret kept outside the repository and is not reported. A direct templatefile(), path.module or path.root still is.",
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
        local_tokens = _local_token_map(blocks, source)
        findings: list[Diagnostic] = []
        for block in blocks:
            lifecycle = block.child("lifecycle") if block.type == "resource" else None
            ignored = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
            if ignored is None:
                continue
            rendered = next(
                (
                    item.name
                    for item in _ignored_values(block, ignored.value, local_values, local_tokens)
                    if not _seeds_secret(block, item) and _rendered(item.value, local_values)
                ),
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


def _seeds_secret(block: Block, item: _IgnoredValue) -> bool:
    return (
        item.name == "secret_data"
        and not _SECRET_VERSIONS.isdisjoint(block.labels[:1])
        and "file" in item.value
        and not any("templatefile" in part or "path." in part for part in item.value)
    )


def _ignored_values(
    block: Block,
    expression: str,
    local_values: Mapping[str, str],
    local_tokens: Mapping[str, tuple[StructuralToken, ...]],
) -> Iterator[_IgnoredValue]:
    parts = strip_outer_parentheses(tokens(expression))
    if parts == ("all",):
        yield from _configured_values(block, "")
        return
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return
    for entry in comma_parts(parts[1:-1]):
        name = "".join(entry)
        value = _resolve(block, name, local_values, local_tokens)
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


def _resolve(
    block: Block,
    path: str,
    local_values: Mapping[str, str],
    local_tokens: Mapping[str, tuple[StructuralToken, ...]],
) -> tuple[str, ...] | None:
    current = block
    for step in _steps(path):
        if (attribute := current.attribute(step.name)) is not None:
            top_level_key = step.index is not None and path == f"{step.name}[{step.index}]"
            key_locals: Mapping[str, str] = local_values if top_level_key else {}
            key_tokens: Mapping[str, tuple[StructuralToken, ...]] = local_tokens if top_level_key else {}
            return _member_value(tokens(attribute.value), step.index, key_locals, key_tokens)
        children = [child for child in current.blocks if child.type == step.name]
        offset = int(step.index) if step.index is not None and step.index.isdecimal() else 0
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


def _member_value(
    value: tuple[str, ...],
    index: str | None,
    local_values: Mapping[str, str],
    local_tokens: Mapping[str, tuple[StructuralToken, ...]],
) -> tuple[str, ...] | None:
    key = literal_string(index) if index is not None else None
    if key is None:
        return value
    unwrapped = strip_outer_parentheses(value)
    if group_body(unwrapped, "{", "}") is not None and (members := object_members(unwrapped)) is not None:
        return members.get(key)
    resolved = _resolve_local_located(unwrapped, local_tokens)
    if resolved is None or (member := (_located_object_members(resolved) or {}).get(key)) is None:
        return None
    return _file_source(member, local_values)


def _local_token_map(blocks: tuple[Block, ...], source: str) -> dict[str, tuple[StructuralToken, ...]]:
    attrs = [attr for block in blocks if block.type == "locals" and not block.labels for attr in block.attributes]
    counts = Counter(attr.name for attr in attrs)
    unique = [attr for attr in attrs if counts[attr.name] == 1]
    if not unique:
        return {}
    file_tokens = structural_tokens(source)
    positions = {(token.line, token.col): index for index, token in enumerate(file_tokens)}
    result: dict[str, tuple[StructuralToken, ...]] = {}
    for attr in unique:
        index = positions.get((attr.line, attr.col))
        if index is None or index + 1 >= len(file_tokens) or file_tokens[index + 1].text != "=":
            continue
        result[attr.name] = _read_value_tokens(file_tokens, index + 2)
    return result


def _read_value_tokens(file_tokens: tuple[StructuralToken, ...], start: int) -> tuple[StructuralToken, ...]:
    index = start
    depth = 0
    while index < len(file_tokens):
        token = file_tokens[index]
        if token.text in _OPENERS:
            depth += 1
        elif token.text in _CLOSERS:
            if depth == 0:
                break
            depth -= 1
        index += 1
        if depth == 0 and (index >= len(file_tokens) or file_tokens[index].after_newline):
            break
    return file_tokens[start:index]


def _resolve_local_located(
    parts: tuple[str, ...],
    local_tokens: Mapping[str, tuple[StructuralToken, ...]],
) -> tuple[StructuralToken, ...] | None:
    if len(parts) != 1 or not parts[0].startswith(_LOCAL_PREFIX):
        return None
    name = parts[0].removeprefix(_LOCAL_PREFIX)
    seen: set[str] = set()
    for _ in range(_MAX_LOCAL_ALIAS_DEPTH):
        if name in seen or name not in local_tokens:
            return None
        seen.add(name)
        resolved = _strip_outer_parentheses_tokens(local_tokens[name])
        if len(resolved) != 1 or not resolved[0].text.startswith(_LOCAL_PREFIX):
            return resolved
        name = resolved[0].text.removeprefix(_LOCAL_PREFIX)
    return None


def _strip_outer_parentheses_tokens(value: tuple[StructuralToken, ...]) -> tuple[StructuralToken, ...]:
    texts = tuple(token.text for token in value)
    stripped = strip_outer_parentheses(texts)
    removed = (len(texts) - len(stripped)) // 2
    return value[removed : len(value) - removed] if removed else value


def _located_object_members(value: tuple[StructuralToken, ...]) -> dict[str, tuple[str, ...]] | None:
    if group_body(tuple(token.text for token in value), "{", "}") is None:
        return None
    members: dict[str, tuple[str, ...]] = {}
    for item in _object_items(value[1:-1]):
        if len(item) < _MIN_OBJECT_ITEM_TOKENS or item[1].text not in {"=", ":"}:
            return None
        key = _static_object_key(item[0].text)
        if key is None or key in members:
            return None
        members[key] = tuple(token.text for token in item[2:])
    return members


def _object_items(body: tuple[StructuralToken, ...]) -> list[tuple[StructuralToken, ...]]:
    items: list[tuple[StructuralToken, ...]] = []
    current: list[StructuralToken] = []
    depth = 0
    for token in body:
        if depth == 0 and token.text == ",":
            if current:
                items.append(tuple(current))
                current = []
            continue
        if depth == 0 and current and token.after_newline:
            items.append(tuple(current))
            current = []
        current.append(token)
        depth += (token.text in _OPENERS) - (token.text in _CLOSERS)
    if current:
        items.append(tuple(current))
    return items


def _static_object_key(token: str) -> str | None:
    if token.startswith('"'):
        return literal_string(token)
    return token if _STATIC_IDENT_KEY_RE.fullmatch(token) is not None else None


def _file_source(value: tuple[str, ...], local_values: Mapping[str, str]) -> tuple[str, ...] | None:
    for _ in range(_MAX_RENDER_DEPTH + 1):
        resolved = resolve_local_tokens(value, local_values)
        if resolved is None or (arguments := call_arguments(resolved)) is None:
            return None
        function = resolved[0]
        if function in _FILE_FUNCTIONS:
            argument_count = 2 if function == "templatefile" else 1
            return resolved if len(arguments) == argument_count and all(arguments) else None
        if function not in _STRING_TRANSFORMS or len(arguments) != 1 or not arguments[0]:
            return None
        (value,) = arguments
    return None


def _rendered(value: tuple[str, ...], local_values: Mapping[str, str], depth: int = 0) -> bool:
    if any(name in _FILE_FUNCTIONS and following == "(" for name, following in pairwise(value)):
        return True
    return depth < _MAX_RENDER_DEPTH and any(
        part.startswith(_LOCAL_PREFIX)
        and (local := part.removeprefix(_LOCAL_PREFIX).split(".", 1)[0]) in local_values
        and _rendered(tokens(local_values[local]), local_values, depth + 1)
        for part in value
    )
