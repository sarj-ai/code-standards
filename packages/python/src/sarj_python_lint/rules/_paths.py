from __future__ import annotations

import ast
from functools import cache
from io import StringIO
from itertools import chain
import re
import tokenize
from typing import TYPE_CHECKING, final


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path


_TEST_DIR_NAMES = frozenset({"integration_tests", "tests", "test"})
_TEST_SUPPORT_DIR_NAMES = frozenset(
    {"testing", "fakes", "mocks", "doubles", "test_fakes", "test_doubles", "test_utils"}
)
_TEST_SUPPORT_STEM_RE = re.compile(r"(?:^|_)(?:fakes?|mocks?|stubs?|doubles?|testing)(?:$|_)")

_GENERATED_RE = re.compile(
    r"(?:^@generated\b|^auto(?:-|matically )?generated(?:[.!]?|\s+file\b.*|\s+by\b.*)$|"
    r"(?:this\s+)?file\s+(?:is|was|has been)\s+(?:auto(?:-|matically )?)?generated\b|"
    r"code\s+generated\s+by\b|^generated\s+(?:by|with)\b|"
    r"\bgenerated\b.*\bdo not edit\b|\bdo not edit\b.*\bgenerated\b|"
    r"\bwarning:\s+auto(?:-|matically )?generated\b.*\ball edits will be lost\b)",
    re.IGNORECASE,
)
_DO_NOT_EDIT_RE = re.compile(r"^do not edit[.!]?$", re.IGNORECASE)

_AI_ATTRIBUTION_RE = re.compile(
    r"\b(?:@?generated|authored|written)(?:\s+\w+){0,2}\s+(?:by|with|using|via)\s+(?:an?\s+)?"
    r"(?:ai|llm|openai|anthropic|chatgpt|claude|codex|(?:github\s+)?copilot|gemini|"
    r"chat-gpt|gpt\s*-?\s*\d[\w.]*|cursor|amazon\s+q|language\s+model|assistant)\b",
    re.IGNORECASE,
)

_GENERATED_HEADER_LINES = 5
_HEADER_SCAN_BYTES = 2_048

_GENERATED_DIR_NAMES = frozenset({".venv", "generated", "site-packages", "vendor", "vendored", "venv"})

_CODEGEN_MARKER_NAMES = (
    ".openapi-generator",
    ".openapi-generator-ignore",
    ".swagger-codegen-ignore",
    "openapi-python-client.yml",
    "openapi-python-client.yaml",
    "codegen.yml",
    "codegen.yaml",
    "codegen.config.yml",
    "codegen.config.yaml",
    "buf.gen.yaml",
    "buf.gen.yml",
)

_REPO_ROOT_MARKERS = (".git",)

_MAX_ANCESTOR_DEPTH = 40


_HEADER_PREFIXES = ("#", '"', "'", 'r"', "r'", 'R"', "R'", 'u"', "u'", 'U"', "U'", 'b"', "b'", 'B"', "B'")
_HEADER_BYTES_PREFIXES = tuple(prefix.encode("ascii") for prefix in _HEADER_PREFIXES)
_STRING_HEADER_PREFIXES = tuple(prefix for prefix in _HEADER_PREFIXES if prefix != "#")
_STRING_HEADER_BYTES_PREFIXES = tuple(prefix.encode("ascii") for prefix in _STRING_HEADER_PREFIXES)


def is_generated_source(source: str) -> bool:
    if not _may_have_generated_header(source):
        return False
    bodies = _leading_header_bodies(source)
    non_ai = [body for body in bodies if _AI_ATTRIBUTION_RE.search(body) is None]
    for body in non_ai:
        if _GENERATED_RE.search(body):
            return True
    return not any(_AI_ATTRIBUTION_RE.search(body) for body in bodies) and any(
        _DO_NOT_EDIT_RE.fullmatch(body) for body in bodies
    )


def _may_have_generated_header(source: str) -> bool:
    starts_with_string = False
    has_header = False
    for line_no, raw_line in enumerate(source.splitlines(), start=1):
        if line_no > _GENERATED_HEADER_LINES:
            break
        stripped = raw_line.lstrip()
        if not stripped:
            continue
        if stripped.startswith(_HEADER_PREFIXES):
            has_header = True
            starts_with_string = stripped.startswith(_STRING_HEADER_PREFIXES)
            break
        return False
    if not has_header:
        return False
    if not starts_with_string or "\\" not in source[:_HEADER_SCAN_BYTES]:
        lower = source.lower()
        if "generated" not in lower and "do not edit" not in lower:
            return False
    return True


def _may_have_generated_header_bytes(raw: bytes) -> bool:
    starts_with_string = False
    has_header = False
    for line_no, raw_line in enumerate(raw.splitlines(), start=1):
        if line_no > _GENERATED_HEADER_LINES:
            break
        stripped = raw_line.lstrip()
        if not stripped:
            continue
        if stripped.startswith(_HEADER_BYTES_PREFIXES):
            has_header = True
            starts_with_string = stripped.startswith(_STRING_HEADER_BYTES_PREFIXES)
            break
        return False
    if not has_header:
        return False
    if not starts_with_string or b"\\" not in raw[:_HEADER_SCAN_BYTES]:
        lower = raw.lower()
        if b"generated" not in lower and b"do not edit" not in lower:
            return False
    return True


def _leading_header_bodies(source: str) -> list[str]:
    bodies: list[str] = []
    tokens = tokenize.generate_tokens(StringIO(source).readline)
    while True:
        try:
            token = next(tokens)
        except StopIteration:
            break
        except IndentationError, tokenize.TokenError, UnicodeError:
            break
        if token.start[0] > _GENERATED_HEADER_LINES:
            break
        if token.type in {tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}:
            continue
        if token.type == tokenize.COMMENT:
            bodies.append(token.string.lstrip("#").strip())
            continue
        if token.type == tokenize.STRING and not bodies:
            bodies.extend(_header_docstring_lines(token.string))
            break
        break
    return bodies


def is_generated_path(path: Path) -> bool:
    return _generated_path_name(path) or _has_codegen_ancestor(path.parents, _is_repo_root, _is_codegen_root)


@final
class GeneratedPathFacts:
    def __init__(self) -> None:
        self._is_repo_root = cache(_is_repo_root)
        self._is_codegen_root = cache(_is_codegen_root)
        self._generated_parents: dict[Path, bool] = {}

    def is_generated(self, path: Path, source: str) -> bool:
        return is_generated_source(source) or _generated_path_name(path) or self._has_codegen_parent(path.parent)

    def is_generated_from_raw(self, path: Path, raw: bytes) -> bool | None:
        if _generated_path_name(path) or self._has_codegen_parent(path.parent):
            return True
        if not _may_have_generated_header_bytes(raw):
            return False
        return None

    def _has_codegen_parent(self, directory: Path) -> bool:
        if directory not in self._generated_parents:
            self._generated_parents[directory] = _has_codegen_ancestor(
                chain((directory,), directory.parents), self._is_repo_root, self._is_codegen_root
            )
        return self._generated_parents[directory]


def _generated_path_name(path: Path) -> bool:
    return any(part.lower() in _GENERATED_DIR_NAMES for part in path.parts)


def _has_codegen_ancestor(
    ancestors: Iterable[Path], is_repo_root: Callable[[Path], bool], is_codegen_root: Callable[[Path], bool]
) -> bool:
    for depth, ancestor in enumerate(ancestors):
        if depth >= _MAX_ANCESTOR_DEPTH:
            break
        if is_repo_root(ancestor):
            break
        if depth and is_codegen_root(ancestor):
            return True
    return False


def _is_codegen_root(directory: Path) -> bool:
    return any((directory / name).exists() for name in _CODEGEN_MARKER_NAMES)


def _is_repo_root(directory: Path) -> bool:
    return any((directory / name).exists() for name in _REPO_ROOT_MARKERS)


def clear_path_caches() -> None:
    """Compatibility no-op. Cached path facts belong to an analysis session."""


def is_generated(path: Path, source: str, *, facts: GeneratedPathFacts | None = None) -> bool:
    if facts is not None:
        return facts.is_generated(path, source)
    return is_generated_source(source) or is_generated_path(path)


def is_test_path(path: Path) -> bool:
    name = path.name
    if name == "conftest.py" or name.startswith("test_") or name.endswith("_test.py"):
        return True
    return any(part in _TEST_DIR_NAMES for part in path.parts)


def is_test_support_path(path: Path) -> bool:
    parts = {part.lower() for part in path.parts}
    stem = path.stem.lower()
    return bool(parts & _TEST_SUPPORT_DIR_NAMES or (not stem.endswith("_prod") and _TEST_SUPPORT_STEM_RE.search(stem)))


_TRIPLE_QUOTE_LEN = 3
_MIN_TRIPLE_QUOTED_LEN = 2 * _TRIPLE_QUOTE_LEN


def _header_docstring_lines(source: str) -> list[str]:
    if (
        len(source) >= _MIN_TRIPLE_QUOTED_LEN
        and source[:_TRIPLE_QUOTE_LEN] in {'"""', "'''"}
        and source[-_TRIPLE_QUOTE_LEN:] == source[:_TRIPLE_QUOTE_LEN]
        and "\\" not in source
    ):
        body = source[_TRIPLE_QUOTE_LEN:-_TRIPLE_QUOTE_LEN]
        return [line for raw_line in body.splitlines() if (line := raw_line.strip())]
    try:
        expression = ast.parse(source, mode="eval").body
    except SyntaxError, ValueError:
        return []
    if isinstance(expression, ast.Constant) and isinstance(expression.value, str):
        return [line for raw_line in expression.value.splitlines() if (line := raw_line.strip())]
    return []


def checkout_root(path: Path, *, max_ancestors: int) -> Path | None:
    for depth, ancestor in enumerate(path.parents):
        if depth >= max_ancestors:
            break
        if (ancestor / ".git").exists():
            return ancestor.resolve()
    return None
