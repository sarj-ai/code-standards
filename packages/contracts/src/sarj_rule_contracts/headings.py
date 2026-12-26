import re
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet


_PLAIN_HEADING = re.compile(r"[-=#*~_.+\s]*(?:[A-Za-z]+[\s&,/-]+){0,2}[A-Za-z]*[-=#*~_.+\s]*")
_INSTRUCTION = re.compile(
    r"\b(?:after|always|before|by|caution|danger|do|dont|down|first|important|keep|last|must|never|no|not|note|only|"
    r"undo|until|up|warning|with|without)\b",
    re.IGNORECASE,
)
_STRUCTURE_WORDS = frozenset(
    {
        "and",
        "columns",
        "config",
        "configuration",
        "constraints",
        "data",
        "for",
        "functions",
        "helpers",
        "iam",
        "indexes",
    }
    | {"indices", "locals", "network", "networking", "of", "old", "outputs", "policies", "providers", "resources"}
    | {"schema", "section", "seed", "setup", "storage", "tables", "the", "triggers", "types", "unused", "variables"}
    | {"views"}
)


def is_plain_heading(body: str, code_words: AbstractSet[str]) -> bool:
    return (
        _PLAIN_HEADING.fullmatch(body) is not None
        and _INSTRUCTION.search(body) is None
        and _words(body) <= code_words | _STRUCTURE_WORDS
    )


def heading_words(code: str) -> frozenset[str]:
    words = _words(code)
    return words | {word.removesuffix("s") for word in words} | {f"{word}s" for word in words}


def _words(text: str) -> frozenset[str]:
    return frozenset(match.group() for match in re.finditer(r"[a-z]+", text.lower()))
