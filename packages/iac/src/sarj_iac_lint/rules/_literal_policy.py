from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from sarj_iac_lint._hcl import (
    Block,
    balanced_structure,
    blocks,
    call_arguments,
    comma_parts,
    literal_string,
    object_members,
    strip_outer_parentheses,
    tokens,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

_JOIN_ARGUMENT_COUNT = 2
_MAX_LOCAL_ALIAS_DEPTH = 16
_MAX_STATIC_EXPRESSION_DEPTH = 32
_EACH_VALUE_FIELD = "each.value."
_KEY_INTERPOLATION = re.compile(r"\$\{\s*([A-Za-z_]\w*)\s*\}")
NUMERIC_INDEX = re.compile(r"(?<=[\w\]-])\.(\d+)\b")
_UNSAFE_KEY_TEXT = re.compile(r'[\\$%"]')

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
    if count := block.attribute("count"):
        return _counted_roles(block, count.value, value, collections or {})
    field = value.removeprefix(_EACH_VALUE_FIELD)
    if value.startswith(_EACH_VALUE_FIELD) and field.isidentifier() and (each := block.attribute("for_each")):
        return _projected_roles(each.value, field, collections or {})
    if value not in {"each.value", "each.key"} or (each := block.attribute("for_each")) is None:
        return frozenset()
    parts = _role_set_items(each.value, collections)
    values = [literal_string(part) for part in parts if part != ","]
    return frozenset(value for value in values if value is not None) if all(values) else frozenset()


def _counted_roles(block: Block, count: str, role: str, local_values: Mapping[str, str]) -> frozenset[str]:
    names = [attr.name for attr in block.attributes]
    if block.type != "resource" or "for_each" in names or len(names) != len(set(names)):
        return frozenset()
    size = strip_outer_parentheses(tokens(count))
    match size[:1], call_arguments(size):
        case ("length",), (argument,):
            collection = _traversal_field(argument, "local")
        case _:
            return frozenset()
    parts = strip_outer_parentheses(tokens(role))
    bracket = _top_level_index(parts, "[", 0)
    if (
        collection is None
        or bracket is None
        or _traversal_field(parts[:bracket], "local") != collection
        or _traversal_field(group_body(parts[bracket:], "[", "]") or (), "count") != "index"
    ):
        return frozenset()
    body = group_body(resolve_local_tokens((f"local.{collection}",), local_values), "[", "]") or ()
    elements = tuple(strip_outer_parentheses(element) for element in comma_parts(body))
    return frozenset(_literal_strings(elements) or ())


type _TraversalRoot = Literal["count", "local"]


def _traversal_field(parts: tuple[str, ...], root: _TraversalRoot) -> str | None:
    match = re.fullmatch(r"(local|count) ?\. ?([A-Za-z_][\w-]*)", " ".join(strip_outer_parentheses(parts)))
    return match[2] if match and match[1] == root else None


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


def _projected_roles(expression: str, field: str, local_values: Mapping[str, str]) -> frozenset[str]:
    parts = strip_outer_parentheses(tokens(expression))
    match parts[:1], call_arguments(parts):
        case ("merge",), ((*listed, ".", ".", "."),):
            outer = _comprehension(group_body(tuple(listed), "[", "]"))
        case _:
            return frozenset()
    inner = _comprehension(group_body(outer.result, "{", "}")) if outer is not None else None
    match outer, inner:
        case _ForExpression((account, roles), collection), _ForExpression(
            (role,), (iterated,), (key, "=", ">", *projection)
        ) if iterated == roles and len({account, roles, role}) == len((account, roles, role)):
            value = tuple(projection)
        case _:
            return frozenset()
    members = object_members(value)
    sources = _literal_tuple_map(collection, local_values)
    if (
        members is None
        or group_body(value, "{", "}") is None
        or strip_outer_parentheses(members.get(field, ())) != (role,)
        or sources is None
    ):
        return frozenset()
    keys = [_render_key(key, {account: name, role: item}) for name, items in sources.items() for item in items]
    if None in keys or len(set(keys)) != len(keys):
        return frozenset()
    return frozenset(item for items in sources.values() for item in items)


def group_body(parts: tuple[str, ...] | None, opener: str, closer: str) -> tuple[str, ...] | None:
    if parts is None or parts[:1] != (opener,) or parts[-1:] != (closer,):
        return None
    depth = 0
    for index, part in enumerate(parts):
        depth += (part in {"(", "[", "{"}) - (part in {")", "]", "}"})
        if depth == 0:
            return parts[1:-1] if index == len(parts) - 1 else None
    return None


@dataclass(frozen=True, slots=True)
class _ForExpression:
    iterators: tuple[str, ...]
    collection: tuple[str, ...]
    result: tuple[str, ...]


def _comprehension(parts: tuple[str, ...] | None) -> _ForExpression | None:
    if parts is None or parts[:1] != ("for",) or "in" not in parts:
        return None
    split = parts.index("in")
    names = parts[1:split]
    colon = _top_level_index(parts, ":", split + 1)
    if colon is None or len(names) % 2 == 0 or names[1::2] != (",",) * (len(names) // 2):
        return None
    iterators = names[::2]
    if not all(name.isidentifier() for name in iterators):
        return None
    return _ForExpression(iterators, parts[split + 1 : colon], parts[colon + 1 :])


def _top_level_index(parts: tuple[str, ...], target: str, start: int) -> int | None:
    depth = 0
    for index in range(start, len(parts)):
        part = parts[index]
        if depth == 0 and part == target:
            return index
        depth += (part in {"(", "[", "{"}) - (part in {")", "]", "}"})
    return None


def _literal_tuple_map(parts: tuple[str, ...], local_values: Mapping[str, str]) -> dict[str, tuple[str, ...]] | None:
    resolved = resolve_local_tokens(parts, local_values)
    members = object_members(resolved) if resolved is not None else None
    if members is None or any(key.startswith(('"', "(")) or "." in key for key in members):
        return None
    result: dict[str, tuple[str, ...]] = {}
    for key, value in members.items():
        if (elements := _literal_tuple(resolve_local_tokens(value, local_values))) is None:
            return None
        result[key] = elements
    return result


def _literal_tuple(parts: tuple[str, ...] | None) -> tuple[str, ...] | None:
    body = group_body(parts, "[", "]")
    return _literal_strings(comma_parts(body)) if body is not None else None


def _literal_strings(elements: tuple[tuple[str, ...], ...]) -> tuple[str, ...] | None:
    strings = tuple(
        text for element in elements if len(element) == 1 and (text := literal_string(element[0])) is not None
    )
    return strings if len(strings) == len(elements) else None


def _render_key(token: str, bindings: Mapping[str, str]) -> str | None:
    if (bound := bindings.get(token)) is not None:
        return bound
    if (literal := literal_string(token)) is not None or not token.startswith('"') or not token.endswith('"'):
        return literal
    pieces = _KEY_INTERPOLATION.split(token[1:-1])
    if any(_UNSAFE_KEY_TEXT.search(text) for text in pieces[::2]) or any(name not in bindings for name in pieces[1::2]):
        return None
    return "".join(bindings[piece] if index % 2 else piece for index, piece in enumerate(pieces))
