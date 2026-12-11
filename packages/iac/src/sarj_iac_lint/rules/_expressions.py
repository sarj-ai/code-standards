from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import tokens


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_iac_lint._hcl import Attribute, Block


_GUARDS = frozenset({"validation", "precondition", "postcondition"})


def expressions(blocks: Iterable[Block], *, guards: bool = False) -> Iterator[tuple[Attribute, tuple[str, ...]]]:
    for block in blocks:
        for attribute in block.attributes:
            try:
                yield attribute, tokens(attribute.value)
            except ValueError:
                continue
        yield from expressions((child for child in block.blocks if guards or child.type not in _GUARDS), guards=guards)


def references(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w.]){re.escape(name)}(?![\w-])")


def variables(blocks: Iterable[Block]) -> dict[str, Block]:
    return {block.labels[0]: block for block in blocks if block.type == "variable" and len(block.labels) == 1}


def type_text(block: Block) -> str:
    kind = block.attribute("type")
    return "" if kind is None else "".join(kind.value.split())
