from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Sequence


_GAP: Final = r"(?:[ \t\f]|\\\r?\n)*"
_IMPORTED_FROM: Final = re.compile(rf"\bfrom\b{_GAP}((?:\.{_GAP})*(?:\w+(?:\.\w+)*)?){_GAP}\bimport\b(?!{_GAP}\*)")
_IMPORTED: Final = re.compile(r"\bimport\b((?:[^\n\\]|\\\r?\n|\\)*)")
_ALIAS: Final = re.compile(rf"\bas\b{_GAP}(\w+)")
_LAST_WORD: Final = re.compile(r"(\w*)[\s\\)]*\Z")
_LOOK_BACK: Final = 200


@dataclass(frozen=True, slots=True)
class ModuleHolder:
    packages: frozenset[str]
    is_any: bool

    def may_hold(self, module: Sequence[str]) -> bool:
        return self.is_any or len(module) == 1 or module[-2] in self.packages


def module_holder(name: str, source: bytes) -> ModuleHolder | None:
    text = source.decode("utf-8", errors="replace")
    origins = {origin.group(1).rstrip(" \t\f\r\n\\") for origin in _IMPORTED_FROM.finditer(text)}
    rest = _IMPORTED_FROM.sub(" ", text)
    if re.search(rf"\b{name}\b", rest) is None:
        return None
    owners = {_word_before(rest, member.start()) for member in re.finditer(rf"\.[\s\\]*{name}\b", rest)}
    renamed = {_word_before(text, alias.start()) for alias in _ALIAS.finditer(text) if alias.group(1) in owners}
    return ModuleHolder(
        packages=frozenset({*owners, *renamed, *(origin.rpartition(".")[2] for origin in origins)}),
        is_any=not owners.isdisjoint({"", "from"})
        or any(origin.endswith(".") for origin in origins)
        or any(re.search(rf"\b{name}\b", statement.group(1)) for statement in _IMPORTED.finditer(rest)),
    )


def _word_before(text: str, end: int) -> str:
    found = _LAST_WORD.search(text, max(0, end - _LOOK_BACK), end)
    return "" if found is None else found.group(1)
