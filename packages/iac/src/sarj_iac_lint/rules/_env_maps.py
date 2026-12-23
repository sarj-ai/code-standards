from dataclasses import dataclass
from itertools import accumulate, starmap
import re
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import call_arguments, conditional_branches, object_members, strip_outer_parentheses, tokens


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_iac_lint._hcl import Attribute, Block


@dataclass(frozen=True, slots=True)
class EnvLoop:
    item: str
    entries: Attribute
    content: Block


@dataclass(frozen=True, slots=True)
class EnvMember:
    name: str
    value: tuple[str, ...]


def env_loops(block: Block) -> Iterator[EnvLoop]:
    for child in block.blocks:
        if child.type == "dynamic" and child.labels == ("env",):
            iterator = child.attribute("iterator")
            item = iterator.value.strip() if iterator is not None else "env"
            content = child.child("content")
            entries = child.attribute("for_each")
            name = content.attribute("name") if content is not None else None
            if content is not None and entries is not None and name is not None and name.value.strip() == f"{item}.key":
                yield EnvLoop(item, entries, content)
        yield from env_loops(child)


def env_map_members(
    parts: tuple[str, ...], local_values: Mapping[str, str], visited: set[str] | None = None
) -> Iterator[EnvMember]:
    visited = set() if visited is None else visited
    parts = strip_outer_parentheses(parts)
    if len(parts) == 1 and parts[0].startswith("local."):
        name = parts[0].removeprefix("local.")
        if name in visited:
            return
        visited.add(name)
        sources = (tokens(local_values.get(name, "")),)
    elif parts[:1] in {("merge",), ("tomap",)} and (arguments := call_arguments(parts)) is not None:
        sources = arguments
    elif (copied := _copied_map(parts)) is not None:
        sources = (copied,)
    elif branches := conditional_branches(parts):
        sources = branches
    else:
        yield from starmap(EnvMember, (object_members(parts) or {}).items())
        return
    for source in sources:
        yield from env_map_members(source, local_values, visited)


def _copied_map(parts: tuple[str, ...]) -> tuple[str, ...] | None:
    match parts:
        case ("{", "for", key, ",", value, "in", *rest, "}") if _is_one_group(parts):
            colon = _top_level_colon(rest)
            return tuple(rest[:colon]) if _copies_entry(rest[colon + 1 :], key, value) else None
        case _:
            return None


def _is_one_group(parts: tuple[str, ...]) -> bool:
    depths = accumulate((part in {"(", "[", "{"}) - (part in {")", "]", "}"}) for part in parts)
    return next((index for index, depth in enumerate(depths) if depth == 0), None) == len(parts) - 1


def _top_level_colon(parts: Sequence[str]) -> int:
    depth = 0
    conditionals = 0
    for index, part in enumerate(parts):
        depth += (part in {"(", "[", "{"}) - (part in {")", "]", "}"})
        if depth > 0 or part not in {"?", ":"}:
            continue
        if part == ":" and conditionals == 0:
            return index
        conditionals += 1 if part == "?" else -1
    return len(parts)


def _copies_entry(result: Sequence[str], key: str, value: str) -> bool:
    match result:
        case (name, "=", ">", "tostring", "(", item, ")", *condition):
            pass
        case (name, "=", ">", item, *condition):
            pass
        case _:
            return False
    if (name, item) != (key, value):
        return False
    beyond_empty_values = re.sub(rf'\b{re.escape(value)} != (?:null|"")(?= |$)', "", " ".join(condition))
    return not condition or (
        condition[0] == "if" and re.search(rf"\b(?:{re.escape(key)}|{re.escape(value)})\b", beyond_empty_values) is None
    )
