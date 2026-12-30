from __future__ import annotations

import ast
from itertools import starmap
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import split_identifier, stem


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex
    from sarj_python_lint.rules._imports import ImportIndex


_GETATTR_MIN_ARGS = 2
_RUNTIME_DOC_DECORATORS = (
    (frozenset({"agents"}), "function_tool"),
    (frozenset({"click"}), "command"),
    (frozenset({"typer"}), "command"),
)
_OVERLOAD_MODULES = frozenset({"typing", "typing_extensions"})

_BASE_STOPWORDS = frozenset(
    {
        "a",
        "all",
        "an",
        "and",
        "are",
        "as",
        "at",
        "based",
        "be",
        "been",
        "being",
        "by",
        "class",
        "current",
        "do",
        "does",
        "false",
        "for",
        "from",
        "function",
        "get",
        "gets",
        "given",
        "helper",
        "if",
        "in",
        "instance",
        "instances",
        "into",
        "is",
        "it",
        "its",
        "method",
        "new",
        "object",
        "objects",
        "of",
        "on",
        "or",
        "provided",
        "return",
        "returned",
        "returns",
        "s",
        "set",
        "sets",
        "should",
        "specified",
        "that",
        "the",
        "these",
        "this",
        "those",
        "to",
        "true",
        "using",
        "value",
        "values",
        "was",
        "when",
        "whether",
        "which",
        "will",
        "with",
    }
)

FILLER_QUALIFIERS = frozenset(
    {
        "actual",
        "already",
        "appropriate",
        "associated",
        "available",
        "basic",
        "correct",
        "correctly",
        "corresponding",
        "default",
        "desired",
        "entire",
        "existing",
        "full",
        "general",
        "necessary",
        "optional",
        "overall",
        "particular",
        "properly",
        "relevant",
        "required",
        "simple",
        "single",
        "specific",
        "standard",
        "successfully",
        "suitable",
        "supported",
        "various",
        "whole",
    }
)

STOPWORDS = _BASE_STOPWORDS | FILLER_QUALIFIERS

WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9']*")

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

VALUE_MARKER_RE = re.compile(
    r"https?://|\bRFC\s?\d|:raises|\bRaises:|>>>|\bExamples?:|^\s*\.\. |"
    r"\b(?:ms|msec|milliseconds?|seconds?|secs?|minutes?|hours?|days?|bytes?|kb|mb|gb|hz|khz|"
    r"utc|iso.?8601|e\.?164|base64|utf-?8|px|dbfs?|db)\b|%",
    re.IGNORECASE | re.MULTILINE,
)

_PROSE_WORD_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?|\d+")
_PLAIN_PROSE_RE = re.compile(r"(?:[^\W\d]|[\s.,:;'\"()!–—-])*")
_FILLER_WORDS = frozenset(
    {
        *("a", "an", "by", "for", "from", "in", "of", "the", "with"),
        *("fetch", "get", "retrieve", "return"),
        *("data", "detail", "information"),
    }
)
_PAGE_WORDS = frozenset({"list", "page", "paginated"})
_IMPLIED_WORDS = MappingProxyType(
    {
        "new": frozenset({"add", "create", "insert", "register"}),
        "existing": frozenset({"delete", "edit", "modify", "patch", "remove", "update"}),
        "querying": frozenset({"filter", "search"}),
        "listing": _PAGE_WORDS,
    }
)
_SHAPE_NOUNS = r"\b(?:(?:class|enum|enumeration|model|object|payload|request|response|schema)(?:\s+|(?=[.!]*$)))+"
_LEADING_SHAPE_RE = re.compile(rf"{_SHAPE_NOUNS}(?=(?:for|of|to)\b)", re.IGNORECASE)
_TRAILING_SHAPE_RE = re.compile(rf"{_SHAPE_NOUNS}[.!]*$", re.IGNORECASE)
_PREPOSITION_RE = re.compile(r"\b(?:by|for|from|in|of|to|with)\b", re.IGNORECASE)
_MODEL_SDK_PREFIXES = (
    "agents.",
    "anthropic.",
    "autogen.",
    "cohere.",
    "crewai.",
    "dspy.",
    "fastapi_mcp.",
    "fastmcp.",
    "google.adk.",
    "google.genai.",
    "google.generativeai.",
    "groq.",
    "haystack.",
    "instructor.",
    "langchain.",
    "langchain_",
    "langgraph.",
    "litellm.",
    "livekit.",
    "llama_index.",
    "mcp.",
    "mistralai.",
    "ollama.",
    "openai.",
    "pydantic_ai.",
    "smolagents.",
    "vertexai.",
)
_MODEL_SCHEMA_METHODS = frozenset({"model_json_schema", "with_structured_output"})

PROMPT_DECORATOR_MARKERS = frozenset(
    {
        "agent",
        "api_route",
        "app",
        "blueprint",
        "cli",
        "click",
        "command",
        "delete",
        "function_tool",
        "get",
        "group",
        "mcp",
        "option",
        "patch",
        "post",
        "put",
        "route",
        "router",
        "server",
        "tool",
        "tools",
        "typer",
        "websocket",
    }
)

SCHEMA_BASE_NAMES = frozenset(
    {
        "BaseModel",
        "BaseSettings",
        "RootModel",
        "TypedDict",
        "Enum",
        "EnumMeta",
        "Flag",
        "IntEnum",
        "IntFlag",
        "ReprEnum",
        "StrEnum",
    }
)

SCHEMA_DECORATOR_MARKERS = frozenset({"graphene", "msgspec", "pydantic", "strawberry"})

FRAMEWORK_DOCSTRING_DECORATOR_MARKERS = PROMPT_DECORATOR_MARKERS | frozenset(
    {"cached_property", "fixture", "property", "wraps"}
)

_SECTION_RE = re.compile(
    r"^[ \t]*(?P<name>Args|Arguments|Parameters|Params|Keyword Args|Keyword Arguments|"
    r"Returns|Return|Yields|Yield|Raises|Attributes|Example|Examples|Note|Notes|"
    r"Warning|Warnings|Warns|See Also|References|Todo|Other Parameters|Methods)\s*:[ \t]*$",
    re.MULTILINE,
)

_ARG_ENTRY_RE = re.compile(r"^[ \t]+(?P<name>\*{0,2}[A-Za-z_]\w*)[ \t]*(?:\((?P<type>[^)]*)\))?[ \t]*:(?P<desc>.*)$")

ARG_SECTIONS = ("Args", "Arguments", "Parameters", "Params", "Keyword Args", "Keyword Arguments")


class ArgEntry(NamedTuple):
    name: str
    type_name: str
    description: str


def sections(docstring: str) -> dict[str, str]:
    marks = [(match.start(), match.end(), match.group("name")) for match in _SECTION_RE.finditer(docstring)]
    if not marks:
        return {"summary": docstring}
    out: dict[str, str] = {"summary": docstring[: marks[0][0]]}
    for index, (_, header_end, name) in enumerate(marks):
        body_end = marks[index + 1][0] if index + 1 < len(marks) else len(docstring)
        out[name] = out.get(name, "") + docstring[header_end:body_end]
    return out


def section_ranges(docstring: str) -> list[tuple[str, int, int]]:
    marks = list(_SECTION_RE.finditer(docstring))
    return [
        (mark.group("name"), mark.start(), marks[index + 1].start() if index + 1 < len(marks) else len(docstring))
        for index, mark in enumerate(marks)
    ]


def arg_section(docstring: str) -> str | None:
    found = sections(docstring)
    for name in ARG_SECTIONS:
        if name in found:
            return found[name]
    return None


def arg_entries(block: str) -> list[ArgEntry]:
    entries: list[list[str]] = []
    for raw in block.splitlines():
        if match := _ARG_ENTRY_RE.match(raw):
            entries.append([match.group("name"), match.group("type") or "", match.group("desc").strip()])
        elif entries and raw.strip():
            entries[-1][2] += " " + raw.strip()
    return list(starmap(ArgEntry, entries))


def identifier_stems(text: str) -> set[str]:
    return {stem(part) for match in _IDENTIFIER_RE.finditer(text) for part in split_identifier(match.group(0))}


def decorator_markers(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> set[str]:
    markers: set[str] = set()
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        try:
            markers.update(part.lower() for part in re.split(r"\W+", ast.unparse(target)) if part)
        except AttributeError, ValueError:  # pragma: no cover — unparse is total for these nodes
            continue
    return markers


def is_runtime_consumed_or_overload(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    if decorator_markers(node) & PROMPT_DECORATOR_MARKERS:
        return True
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if imports.resolves(target, sources=_OVERLOAD_MODULES, symbol="overload"):
            return True
        if any(imports.resolves(target, sources=sources, symbol=symbol) for sources, symbol in _RUNTIME_DOC_DECORATORS):
            return True
    return False


def docstring_expression(
    node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
) -> ast.Expr | None:
    if not node.body:
        return None
    expression = node.body[0]
    if (
        isinstance(expression, ast.Expr)
        and isinstance(expression.value, ast.Constant)
        and isinstance(expression.value.value, str)
    ):
        return expression
    return None


def base_names(node: ast.ClassDef) -> set[str]:
    names: set[str] = set()
    for base in node.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        match target:
            case ast.Attribute():
                names.add(target.attr)
            case ast.Name():
                names.add(target.id)
            case _:
                pass
    return names


def is_framework_consumed_docstring(
    node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    if isinstance(node, ast.Module):
        return False
    markers = decorator_markers(node)
    if markers & FRAMEWORK_DOCSTRING_DECORATOR_MARKERS:
        return True
    return isinstance(node, ast.ClassDef) and bool(
        base_names(node) & SCHEMA_BASE_NAMES or markers & SCHEMA_DECORATOR_MARKERS
    )


def annotation_tokens(annotation: ast.expr | None) -> list[str]:
    if annotation is None:
        return []
    try:
        rendered = ast.unparse(annotation)
    except AttributeError, ValueError:  # pragma: no cover
        return []
    return [part for token in re.split(r"\W+", rendered) if token for part in split_identifier(token)]


def signature_stems(node: ast.FunctionDef | ast.AsyncFunctionDef, class_name: str | None) -> set[str]:
    tokens = list(split_identifier(node.name))
    if class_name is not None:
        tokens.extend(split_identifier(class_name))
    args = node.args
    for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
        if arg is None:
            continue
        if arg.arg not in {"self", "cls"}:
            tokens.extend(split_identifier(arg.arg))
        tokens.extend(annotation_tokens(arg.annotation))
    tokens.extend(annotation_tokens(node.returns))
    return {stem(token) for token in tokens}


def restates(text: str, known: Iterable[str]) -> bool:
    known_stems = set(known)
    words = [match.group(0).lower() for match in WORD_RE.finditer(text)]
    content = [word for word in words if word not in STOPWORDS]
    if not content:
        return False
    return all(stem(word) in known_stems for word in content)


def restates_names(text: str, names: Collection[str], *, filler: Collection[str]) -> bool:
    content = [word for match in _PROSE_WORD_RE.finditer(text) if (word := match.group(0).lower()) not in filler]
    return bool(content) and all(stem(word) in names for word in content)


def restates_words(text: str, names: Collection[str], *, filler: Collection[str]) -> bool:
    if _PLAIN_PROSE_RE.fullmatch(text) is None:
        return False
    content = _prose_words(text) - {*filler}
    return bool(content) and content <= {*names}


def name_words(name: str) -> set[str]:
    return {_singular(part) for part in split_identifier(name)}


def restates_function_name(docstring: str, name: str, *, owner_name: str, lookup_names: Collection[str]) -> bool:
    own = name_words(name)
    known = _with_implied(own | name_words(owner_name), name) | _FILLER_WORDS
    subject, _, lookup = docstring.partition(" by ")
    return (
        restates_words(subject, known, filler=())
        and (not lookup or restates_words(lookup, known | {*lookup_names}, filler=()))
        and not _prose_words(docstring) <= _FILLER_WORDS
        and not _prose_words(docstring).isdisjoint(own - _FILLER_WORDS or own)
    )


def restates_class_name(docstring: str, name: str) -> bool:
    text = _LEADING_SHAPE_RE.sub("", docstring)
    if (trailing := _TRAILING_SHAPE_RE.search(text)) and not _PREPOSITION_RE.search(text[: trailing.start()]):
        text = text[: trailing.start()]
    return restates_words(text, _with_implied(name_words(name), name), filler=_FILLER_WORDS)


def _with_implied(names: set[str], name: str) -> set[str]:
    implied = {word for word, verbs in _IMPLIED_WORDS.items() if not verbs.isdisjoint(names)}
    singular = name_words(name) == {*split_identifier(name)}
    return names | implied | ({"single"} if singular else set())


def _prose_words(text: str) -> set[str]:
    return {_singular(match.group(0).lower()) for match in _PROSE_WORD_RE.finditer(text)}


def _singular(word: str) -> str:
    if word.endswith("ies"):
        return f"{word.removesuffix('ies')}y"
    return word if word.endswith(("ss", "us", "is")) else word.removesuffix("s")


def may_publish_docstrings_to_model(context: PythonFileContext) -> bool:
    return (
        bool(context.consumed_docstring_names)
        or imports_any(context, _MODEL_SDK_PREFIXES)
        or any(node.attr in _MODEL_SCHEMA_METHODS for node in context.nodes(ast.Attribute))
    )


def imports_any(context: PythonFileContext, prefixes: tuple[str, ...]) -> bool:
    return any(
        f"{name}.".startswith(prefixes)
        for node in context.nodes(ast.Import, ast.ImportFrom)
        for name in _imported_names(node)
    )


def _imported_names(node: ast.Import | ast.ImportFrom) -> list[str]:
    prefix = "" if isinstance(node, ast.Import) else f"{'.' * node.level}{node.module or ''}."
    return [f"{prefix}{alias.name}" for alias in node.names]


def consumed_docstring_names(tree: ast.Module, *, node_index: NodeIndex | None = None) -> frozenset[str]:
    consumed: set[str] = set()
    aliases: dict[str, set[str]] = {}
    for node in walk_ast(tree, index=node_index):
        _record_docstring_use(node, consumed, aliases)
    changed = True
    while changed:
        changed = False
        for alias, originals in aliases.items():
            if alias not in consumed:
                continue
            before = len(consumed)
            consumed.update(originals)
            changed |= len(consumed) != before
    return frozenset(consumed)


def _terminal_name(node: ast.expr) -> str | None:
    match node:
        case ast.Name():
            return node.id
        case ast.Attribute():
            return node.attr
        case _:
            return None


def _record_docstring_use(node: ast.AST, consumed: set[str], aliases: dict[str, set[str]]) -> None:
    match node:
        case ast.Attribute() if node.attr == "__doc__":
            if name := _terminal_name(node.value):
                consumed.add(name)
        case ast.Call() if is_docstring_reader(node):
            if name := _terminal_name(node.args[0]):
                consumed.add(name)
        case ast.Subscript():
            if name := _subscripted_docstring_owner(node):
                consumed.add(name)
        case _:
            _record_docstring_alias(node, aliases)


def _subscripted_docstring_owner(node: ast.Subscript) -> str | None:
    if not isinstance(node.slice, ast.Constant) or node.slice.value != "__doc__":
        return None
    value = node.value
    match value:
        case ast.Attribute() if value.attr == "__dict__":
            return _terminal_name(value.value)
        case ast.Call() if isinstance(value.func, ast.Name) and value.func.id == "vars" and value.args:
            return _terminal_name(value.args[0])
        case _:
            pass
    return None


def is_docstring_reader(node: ast.Call) -> bool:
    if not node.args:
        return False
    function = node.func
    match function:
        case ast.Name() if function.id == "help":
            return True
        case ast.Attribute() if function.attr in {"getdoc", "render_doc"}:
            return True
        case _:
            pass
    return (
        isinstance(function, ast.Name)
        and function.id == "getattr"
        and len(node.args) >= _GETATTR_MIN_ARGS
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value == "__doc__"
    )


def _record_docstring_alias(node: ast.AST, aliases: dict[str, set[str]]) -> None:
    match node:
        case ast.Assign() if isinstance(node.value, (ast.Name, ast.Attribute)):
            original = _terminal_name(node.value)
            for target in node.targets:
                if isinstance(target, ast.Name) and original is not None:
                    aliases.setdefault(target.id, set()).add(original)
        case ast.AnnAssign() if isinstance(node.target, ast.Name) and isinstance(node.value, (ast.Name, ast.Attribute)):
            original = _terminal_name(node.value)
            if original is not None:
                aliases.setdefault(node.target.id, set()).add(original)
        case _:
            pass


def without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            return rest
        case _:
            return body
