from __future__ import annotations

from collections import Counter
from functools import lru_cache
import re
from types import MappingProxyType
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import (
    Block,
    balanced_structure,
    blocks,
    comma_parts,
    literal_string,
    strip_outer_parentheses,
    tokens,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

_JOIN_ARGUMENT_COUNT = 2
_MAX_LOCAL_ALIAS_DEPTH = 16
_MAX_STATIC_EXPRESSION_DEPTH = 32

DEPLOYMENT_SCOPE_ATTRIBUTES = MappingProxyType(
    {
        "google": frozenset({"project", "project_id", "region", "zone", "location", "org_id", "folder_id"}),
        "aws": frozenset({"region", "availability_zone"}),
        "azurerm": frozenset({"subscription_id", "tenant_id", "location", "resource_group_name"}),
        "azuread": frozenset({"tenant_id"}),
        "azapi": frozenset({"subscription_id", "tenant_id", "location"}),
        "cloudflare": frozenset({"account_id", "zone_id"}),
    }
)


@lru_cache(maxsize=32)
def balanced_blocks(source: str) -> tuple[Block, ...]:
    if not balanced_structure(source):
        message = "unbalanced HCL delimiters"
        raise ValueError(message)
    return blocks(source)


def object_key_indices(parts: tuple[str, ...]) -> Iterator[int]:
    openers: list[str] = []
    ternaries: list[int] = []
    for index, part in enumerate(parts):
        if part in {"{", "[", "("}:
            openers.append(part)
            ternaries.append(0)
        elif part in {"}", "]", ")"}:
            if openers:
                openers.pop()
                ternaries.pop()
        elif not openers:
            continue
        elif part == "?":
            ternaries[-1] += 1
        elif part == ":" and ternaries[-1]:
            ternaries[-1] -= 1
        elif openers[-1] == "{" and index + 1 < len(parts):
            following = parts[index + 1]
            if following == "=" or (following == ":" and not ternaries[-1]):
                yield index


_LOCAL_REFERENCE = re.compile(r"\$\{\s*local\.(\w+)\s*\}")
_MAX_LOCAL_EXPANSIONS = 4


def expand_locals(text: str, local_values: Mapping[str, str]) -> str:
    for _ in range(_MAX_LOCAL_EXPANSIONS):
        expanded = _LOCAL_REFERENCE.sub(lambda match: local_values.get(match.group(1), match.group(0)), text)
        if expanded == text:
            break
        text = expanded
    return text


def local_collections(top: tuple[Block, ...]) -> dict[str, str]:
    attributes = [attr for block in top if block.type == "locals" and not block.labels for attr in block.attributes]
    counts = Counter(attr.name for attr in attributes)
    return {attr.name: attr.value for attr in attributes if counts[attr.name] == 1}


def resolve_local_tokens(parts: tuple[str, ...], local_values: Mapping[str, str]) -> tuple[str, ...] | None:
    seen: set[str] = set()
    for _ in range(_MAX_LOCAL_ALIAS_DEPTH):
        parts = strip_outer_parentheses(parts)
        if len(parts) != 1 or not parts[0].startswith("local."):
            return parts
        name = parts[0].removeprefix("local.")
        if name in seen or name not in local_values:
            return None
        seen.add(name)
        parts = tokens(local_values[name])
    return None


def grant_roles(block: Block, collections: Mapping[str, str] | None = None) -> frozenset[str]:
    attr = block.attribute("role")
    if attr is None:
        return frozenset()
    value = attr.value.strip()
    literal = None if value.endswith(",") else static_string(tokens(value), collections or {})
    if literal is not None:
        return frozenset({literal})
    if attr.value.strip() not in {"each.value", "each.key"} or (each := block.attribute("for_each")) is None:
        return frozenset()
    parts = _role_set_items(each.value, collections)
    values = [literal_string(part) for part in parts if part != ","]
    return frozenset(value for value in values if value is not None) if all(values) else frozenset()


def static_string(
    parts: tuple[str, ...], local_values: Mapping[str, str], seen: frozenset[str] = frozenset(), depth: int = 0
) -> str | None:
    if depth >= _MAX_STATIC_EXPRESSION_DEPTH:
        return None
    parts = strip_outer_parentheses(parts)
    if len(parts) == 1:
        literal = literal_string(parts[0])
        if literal is not None:
            return literal
        alias = parts[0].removeprefix("local.") if parts[0].startswith("local.") else ""
        if alias in local_values and alias not in seen and len(seen) < _MAX_LOCAL_ALIAS_DEPTH:
            return static_string(tokens(local_values[alias]), local_values, seen | {alias}, depth + 1)
        return None
    return _static_join(parts, local_values, seen, depth)


def _static_join(
    parts: tuple[str, ...], local_values: Mapping[str, str], seen: frozenset[str], depth: int
) -> str | None:
    if parts[:2] != ("join", "(") or parts[-1:] != (")",):
        return None
    arguments = comma_parts(parts[2:-1])
    if len(arguments) != _JOIN_ARGUMENT_COUNT:
        return None
    separator = static_string(arguments[0], local_values, seen, depth + 1)
    collection = arguments[1]
    if separator is None or collection[:1] != ("[",) or collection[-1:] != ("]",):
        return None
    elements = [static_string(element, local_values, seen, depth + 1) for element in comma_parts(collection[1:-1])]
    return (
        separator.join(element for element in elements if element is not None)
        if all(element is not None for element in elements)
        else None
    )


def _role_set_items(expression: str, collections: Mapping[str, str] | None) -> tuple[str, ...]:
    parts = tokens(expression)
    as_set = parts[:2] == ("toset", "(") and parts[-1:] == (")",)
    if as_set:
        parts = parts[2:-1]
    if len(parts) == 1 and parts[0].startswith("local."):
        expression = collections.get(parts[0][len("local.") :], "") if collections is not None else ""
        parts = tokens(expression)
        local_set = parts[:2] == ("toset", "(") and parts[-1:] == (")",)
        if not as_set and not local_set:
            return ()
        if local_set:
            parts = parts[2:-1]
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return ()
    return parts[1:-1]
