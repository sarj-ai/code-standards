from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Final

from pydantic import PositiveInt


LIST_ITEM: Final = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_INDENTED = re.compile(r"^(?: {4,}|\t)")
_HISTORY_NAME = re.compile(r"^(?:changelog|history|news|releases?)\b", re.IGNORECASE)
_HISTORY_DIRECTORIES = frozenset({"changelog", "changelogs"})
_NOT_PROSE = ("<!--", "|", "---", "***", "<", ">")


@dataclass(frozen=True, slots=True)
class ProseLine:
    number: PositiveInt
    text: str

    @property
    def is_heading(self) -> bool:
        return self.text.startswith("#")


def is_history(path: Path) -> bool:
    return bool(_HISTORY_NAME.match(path.name)) or any(part.casefold() in _HISTORY_DIRECTORIES for part in path.parts)


def prose_blocks(source: str) -> list[list[ProseLine]]:
    blocks: list[list[ProseLine]] = [[]]
    for line in _lines_outside_code(source):
        if not line.text or line.is_heading or LIST_ITEM.match(f"{line.text} "):
            blocks.append([])
        if line.text:
            blocks[-1].append(line)
        if line.is_heading:
            blocks.append([])
    return [block for block in blocks if block]


def _lines_outside_code(source: str) -> Iterator[ProseLine]:
    fence: str | None = None
    comment = False
    indented = False
    previous_blank = True
    lines = source.splitlines()
    start = lines.index("---", 1) + 1 if lines[:1] == ["---"] and "---" in lines[1:] else 0
    for number, line in enumerate(lines[start:], start=start + 1):
        stripped = line.strip()
        if fence is not None:
            fence = None if stripped.startswith(fence) else fence
            continue
        indented = _is_indented_code(line) and (previous_blank or indented)
        previous_blank = not stripped
        opening = None if indented else _FENCE.match(line)
        if opening is not None:
            fence = opening.group(1)
        elif not indented:
            comment = _comment_state(stripped, inside=comment)
        is_prose = not (indented or opening or comment or stripped.startswith(_NOT_PROSE))
        yield ProseLine(number, stripped if is_prose else "")


def _is_indented_code(line: str) -> bool:
    return bool(line.strip()) and LIST_ITEM.match(line) is None and _INDENTED.match(line) is not None


def _comment_state(stripped: str, *, inside: bool) -> bool:
    if inside:
        return "-->" not in stripped
    return stripped.startswith("<!--") and "-->" not in stripped
