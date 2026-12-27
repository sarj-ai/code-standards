import re
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import comma_parts, tokens


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_iac_lint._hcl import Block


_NAME = re.compile(r"[a-z_]+")


def ignored_settings(resource: Block) -> Iterator[tuple[str, ...]]:
    lifecycle = resource.child("lifecycle")
    ignore = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    if ignore is None:
        return
    for entry in comma_parts(tokens(ignore.value.strip().removeprefix("[").removesuffix("]"))):
        if names := _NAME.findall(" ".join(entry)):
            yield tuple(names)
