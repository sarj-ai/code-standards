from __future__ import annotations

from itertools import pairwise
import re
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Sequence


SECRET_WORDS = frozenset(
    {
        "token",
        "secret",
        "password",
        "passwd",
        "jwt",
        "secrets",
        "passwords",
        "credential",
        "credentials",
        "authorization",
        "signature",
        "hmac",
        "digest",
        "hash",
        "apikey",
        "bearer",
    }
)

_INNOCUOUS_WORDS = frozenset(
    {
        "count",
        "counts",
        "budget",
        "limit",
        "limits",
        "id",
        "ids",
        "enabled",
        "disabled",
        "flag",
        "flags",
        "present",
        "set",
        "unset",
        "configured",
        "missing",
        "required",
        "valid",
        "invalid",
        "exists",
        "type",
        "types",
    }
)

_FLAG_PREFIXES = frozenset({"is", "has", "was", "are", "can", "should"})
_PAGINATION_WORDS = frozenset({"page", "cursor"})

_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_SEGMENT_RE = re.compile(r"[^A-Za-z0-9]+")


def identifier_tokens(identifier: str) -> list[str]:
    tokens: list[str] = []
    for segment in _SEGMENT_RE.split(identifier):
        if not segment:
            continue
        tokens.append(segment.lower())
        camel_parts: list[str] = _CAMEL_RE.findall(segment)
        tokens.extend(part.lower() for part in camel_parts)
    return tokens


def leading_word(identifier: str) -> str | None:
    for segment in _SEGMENT_RE.split(identifier):
        if not segment:
            continue
        parts: list[str] = _CAMEL_RE.findall(segment)
        return parts[0].lower() if parts else segment.lower()
    return None


def is_secret_name(identifier: str) -> bool:
    tokens = identifier_tokens(identifier)
    if tokens and tokens[-1] in _INNOCUOUS_WORDS:
        return False
    if (
        tokens
        and tokens[-1] == "token"
        and any(qualifier in _PAGINATION_WORDS and noun == "token" for qualifier, noun in pairwise(tokens))
    ):
        return False
    if leading_word(identifier) in _FLAG_PREFIXES:
        return False
    if any(tok in SECRET_WORDS for tok in tokens):
        return True
    return _has_api_key(tokens)


def _has_api_key(tokens: Sequence[str]) -> bool:
    return any(a == "api" and b == "key" for a, b in pairwise(tokens))
