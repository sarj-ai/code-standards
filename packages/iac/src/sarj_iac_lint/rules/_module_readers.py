import re
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import call_arguments, header_comment_lines, literal_string, tokens
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.terraform import is_terraform


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_FIXTURE_DIRS = frozenset({"fixture", "fixtures", "testdata", "generated"})
_GENERATED = re.compile(r"generated.{0,80}(?:do not edit|don't edit)", re.IGNORECASE)
_GUARDS = frozenset({"validation", "precondition", "postcondition"})


def authored_hcl(path: Path, source: str) -> bool:
    return (
        is_terraform(path)
        and path.suffix == ".tf"
        and not any(part.lower() in _FIXTURE_DIRS for part in path.parts)
        and not _GENERATED.search(" ".join(header_comment_lines(source, leading_only=True)))
    )


def file_top_blocks(path: Path, source: str, cached_top: tuple[Block, ...] | None) -> tuple[Block, ...] | None:
    if cached_top is not None:
        return cached_top
    if not authored_hcl(path, source):
        return None
    try:
        return balanced_blocks(source)
    except ValueError:
        return None


def safe_tokens(value: str) -> tuple[str, ...]:
    try:
        return tokens(value)
    except ValueError:
        return ()


type Expression = tuple[str, Attribute, tuple[str, ...]]


def reader_expressions(blocks: Iterable[Block], text: str = "") -> Iterator[Expression]:
    for block in blocks:
        if block.type not in {"variable", "check"}:
            yield from _expressions(block.type, block, text)


def _expressions(kind: str, block: Block, text: str) -> Iterator[Expression]:
    for attribute in block.attributes:
        if text not in attribute.value:
            continue
        try:
            yield kind, attribute, tokens(attribute.value)
        except ValueError:
            continue
    for child in block.blocks:
        if child.type not in _GUARDS:
            yield from _expressions(kind, child, text)


def compared_literals(parts: tuple[str, ...], subject: str) -> Iterator[str]:
    for index in range(1, len(parts) - 1):
        if parts[index] not in {"==", "!="}:
            continue
        left, right = parts[index - 1], parts[index + 1]
        if left == ")" and parts[max(index - 4, 0) : index] == ("trimspace", "(", subject, ")"):
            left = subject
        if subject in {left, right} and (literal := literal_string(right if left == subject else left)) is not None:
            yield literal


def calls(parts: tuple[str, ...], name: str) -> Iterator[tuple[tuple[str, ...], ...]]:
    for start in range(len(parts) - 1):
        if parts[start] != name or parts[start + 1] != "(":
            continue
        depth = 0
        for end in range(start + 1, len(parts)):
            depth += (parts[end] == "(") - (parts[end] == ")")
            if depth == 0:
                if (args := call_arguments(parts[start : end + 1])) is not None:
                    yield args
                break
