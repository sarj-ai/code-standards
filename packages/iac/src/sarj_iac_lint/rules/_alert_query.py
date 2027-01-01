import re
from typing import TYPE_CHECKING, Final

from sarj_iac_lint._hcl import call_arguments, object_members, strip_outer_parentheses, tokens
from sarj_iac_lint.rules._literal_policy import group_body, resolve_local_tokens


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_iac_lint._hcl import Attribute, Block


CONDITION: Final = "condition_prometheus_query_language"
_PREFIXED_KEY: Final[re.Pattern[str]] = re.compile(r'"([\w-]+)\$\{\w+\}"')


def prometheus_conditions(block: Block) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == CONDITION:
            yield child
        elif child.type == "dynamic" and child.labels == (CONDITION,):
            if (content := child.child("content")) is not None:
                yield content
        else:
            yield from prometheus_conditions(child)


def loop_values(resource: Block, attribute: Attribute, local_values: Mapping[str, str]) -> Iterator[tuple[str, ...]]:
    each = resource.attribute("for_each")
    match strip_outer_parentheses(tokens(attribute.value)):
        case (reference,) if each is not None and reference.startswith("each.value."):
            field = reference.removeprefix("each.value.")
        case _:
            return
    collection = resolve_local_tokens(tokens(each.value), local_values)
    if not collection or not field.isidentifier():
        return
    for value in _policy_entries(collection, local_values).values():
        fields = object_members(value)
        if fields and field in fields:
            yield fields[field]


def _policy_entries(collection: tuple[str, ...], local_values: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    arguments = call_arguments(collection) if collection[:1] == ("merge",) else (collection,)
    entries: dict[str, tuple[str, ...]] = {}
    for argument in arguments or ():
        parts = resolve_local_tokens(argument, local_values) or ()
        members = object_members(parts) if group_body(parts, "{", "}") is not None else None
        if members is not None and all("$" not in key and "%" not in key for key in members):
            entries.update(members)
            continue
        prefix = _key_prefix(parts)
        entries = {key: value for key, value in entries.items() if not key.startswith(prefix)}
    return entries


def _key_prefix(parts: tuple[str, ...]) -> str:
    match group_body(parts, "{", "}"):
        case ("for", _, "in", _, ":", key, "=", ">", *_) if match := _PREFIXED_KEY.fullmatch(key):
            return match[1]
        case _:
            return ""
