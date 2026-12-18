from __future__ import annotations

import ast
from dataclasses import dataclass
from io import BytesIO
import tokenize
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_CALLS: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_EXAMPLE_KEYS: Final = frozenset({"example", "examples"})
_REFLECTIVE_ATTRS: Final = frozenset({"json_schema_extra", "model_fields"})
_IGNORED_TOKEN_TYPES: Final = frozenset(
    {
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
    }
)
_MESSAGE = (
    "`json_schema_extra` of this field carries `{key}`. Field examples have one home, `Field(examples=[...])`, which "
    "OpenAPI tooling and readers look at; a second copy in `json_schema_extra` can disagree with it."
)
_BAD = (
    "from pydantic import BaseModel, Field\n"
    "class Greeting(BaseModel):\n"
    "    text: str = Field(json_schema_extra={'examples': ['hello']})\n"
)
_GOOD = "from pydantic import BaseModel, Field\nclass Greeting(BaseModel):\n    text: str = Field(examples=['hello'])\n"


@dataclass(frozen=True, slots=True)
class _ExampleExtra:
    call: ast.Call
    keyword: ast.keyword
    key: str


@dataclass(frozen=True, slots=True)
class _ExamplesTarget:
    examples_value: ast.List
    before_values: tuple[ast.expr, ...]
    after_values: tuple[ast.expr, ...]
    is_dict_call: bool


@dataclass(frozen=True, slots=True)
class _SourcePos:
    line: int
    byte_col: int
    offset: int


@dataclass(frozen=True, slots=True)
class _TokenSpan:
    token_type: int
    string: str
    start: _SourcePos
    end: _SourcePos


@dataclass(frozen=True, slots=True)
class _EntryTokens:
    first: _TokenSpan
    last: _TokenSpan


@dataclass(frozen=True, slots=True)
class _ContainerEntries:
    entries: tuple[_EntryTokens, ...]
    commas: tuple[_TokenSpan, ...]


@dataclass(frozen=True, slots=True)
class _SourceIndex:
    raw: bytes
    line_starts: tuple[int, ...]
    tokens: tuple[_TokenSpan, ...]
    comment_offsets: tuple[int, ...]


@final
class NoJsonSchemaExampleValues(Rule):
    id = "no-json-schema-example-values"
    code = "SARJ685"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not carry field example values in Pydantic json_schema_extra; use Field(examples=).",
        rationale=(
            "Pydantic copies `examples` given to `Field` and `examples` hidden in `json_schema_extra` into the schema "
            "the same way and validates neither, so the second spelling adds no checking. It does give one field two "
            "places that can hold examples, and when both are present the `json_schema_extra` copy silently replaces "
            "the other in the generated schema."
        ),
        remediation=(
            "Move the values to `Field(examples=[...])` and keep the field's `json_schema_extra` free of `example` and "
            "`examples` keys."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reported are `json_schema_extra` arguments of source-proven Pydantic `Field` calls whose value is a "
                "dict literal or `dict(...)` call with an `example` or `examples` key. Model-level examples (a "
                "`ConfigDict` or `SettingsConfigDict` `json_schema_extra`, class keywords, `model_config` dicts or an "
                "inner `Config` class) are not reported: they describe a whole model and have no `Field` equivalent."
            ),
            (
                "Callable `json_schema_extra` values and dicts built elsewhere are not inspected. Neither spelling is "
                "validated against the field type, so this rule does not check the values."
            ),
            (
                "Safe autofix moves an `'examples'` entry whose value is a list literal from `json_schema_extra` to "
                "`Field(examples=...)` when no `examples` or `**kwargs` argument is already passed, no `**` unpacking, "
                "duplicate `'examples'` key, positional `dict(...)` argument, shadowed `dict` builtin, or interior "
                "comment is present, and the module does not access `.json_schema_extra` or `.model_fields` "
                "attributes. Singular `'example'` keys are never autofixed because their JSON Schema key and shape "
                "differ from `examples`."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "examples-in-schema-extra": RuleExample(
                title="Examples are placed in json_schema_extra",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _BAD},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
                fixed_files={"app/models.py": _GOOD},
            ),
            "field-examples": RuleExample(
                title="Examples use the Field examples argument",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _GOOD},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or "json_schema_extra" not in context.symbol_source
        ):
            return []
        matches = [
            match
            for match in _example_extras(context)
            if not context.suppressions.is_suppressed(match.keyword.value.lineno, self.code)
        ]
        if not matches:
            return []
        source_index = _build_source_index(context.source) if not _module_has_reflective_attrs(context) else None
        source_hash = python_source_hash(context.source) if source_index is not None else ""
        findings: list[Diagnostic] = []
        for match in matches:
            node = match.keyword.value
            fixes = _build_fix(match, context, source_index, source_hash) if source_index is not None else ()
            findings.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    _MESSAGE.format(key=match.key),
                    severity=Severity.ERROR,
                    fixes=fixes,
                )
            )
        return sorted(findings, key=lambda item: item.line)


def _example_extras(context: PythonFileContext) -> Iterator[_ExampleExtra]:
    for call in context.nodes(ast.Call):
        if context.module_imports.resolved_qualified_name(call.func) in _CALLS:
            for keyword in call.keywords:
                if keyword.arg == "json_schema_extra" and (key := _example_key(keyword.value)) is not None:
                    yield _ExampleExtra(call=call, keyword=keyword, key=key)


def _example_key(value: ast.expr) -> str | None:
    match value:
        case ast.Dict(keys=keys):
            names = [key.value for key in keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
        case ast.Call(func=ast.Name(id="dict"), keywords=keywords):
            names = [keyword.arg for keyword in keywords if keyword.arg is not None]
        case _:
            return None
    return next((name for name in names if name in _EXAMPLE_KEYS), None)


def _module_has_reflective_attrs(context: PythonFileContext) -> bool:
    return any(node.attr in _REFLECTIVE_ATTRS for node in context.nodes(ast.Attribute))


def _build_fix(
    match: _ExampleExtra,
    context: PythonFileContext,
    source_index: _SourceIndex,
    source_hash: str,
) -> tuple[Fix, ...]:
    if match.key != "examples" or _call_blocks_autofix(match.call):
        return ()
    keyword = match.keyword
    if keyword.end_lineno is None or keyword.end_col_offset is None:
        return ()
    kw_start = _byte_position(source_index, keyword.lineno, keyword.col_offset)
    kw_end = _byte_position(source_index, keyword.end_lineno, keyword.end_col_offset)
    if kw_start is None or kw_end is None or _has_comment_in_span(source_index, kw_start, kw_end):
        return ()
    target = _extract_examples_target(keyword.value, context)
    if target is None or (list_source := _slice_node(source_index, target.examples_value)) is None:
        return ()
    if not target.before_values and not target.after_values:
        edit = TextEdit(
            keyword.lineno,
            keyword.col_offset + 1,
            keyword.end_lineno,
            keyword.end_col_offset + 1,
            f"examples={list_source}",
        )
        return (Fix("Move examples to Field(examples=...)", AutofixPolicy.SAFE, source_hash, (edit,)),)
    edits = _multi_entry_edits(keyword, target, list_source, source_index)
    if not edits:
        return ()
    return (Fix("Move examples to Field(examples=...)", AutofixPolicy.SAFE, source_hash, edits),)


def _call_blocks_autofix(call: ast.Call) -> bool:
    return any(kw.arg is None or kw.arg == "examples" for kw in call.keywords)


def _extract_examples_target(value: ast.expr, context: PythonFileContext) -> _ExamplesTarget | None:
    match value:
        case ast.Dict(keys=keys, values=values):
            return _extract_dict_literal_target(keys, values)
        case ast.Call(func=ast.Name(id="dict"), args=args, keywords=keywords):
            return _extract_dict_call_target(args, keywords, context)
        case _:
            return None


def _extract_dict_literal_target(
    keys: Sequence[ast.expr | None],
    values: Sequence[ast.expr],
) -> _ExamplesTarget | None:
    key_names: list[str] = []
    for key in keys:
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            return None
        key_names.append(key.value)
    if "example" in key_names:
        return None
    matches = [index for index, name in enumerate(key_names) if name == "examples"]
    if len(matches) != 1:
        return None
    examples_index = matches[0]
    examples_value = values[examples_index]
    if not isinstance(examples_value, ast.List):
        return None
    return _ExamplesTarget(
        examples_value=examples_value,
        before_values=tuple(values[:examples_index]),
        after_values=tuple(values[examples_index + 1 :]),
        is_dict_call=False,
    )


def _extract_dict_call_target(
    args: Sequence[ast.expr],
    keywords: Sequence[ast.keyword],
    context: PythonFileContext,
) -> _ExamplesTarget | None:
    if args or any(kw.arg is None for kw in keywords) or not _dict_builtin_unshadowed(context):
        return None
    key_names = [kw.arg for kw in keywords if kw.arg is not None]
    if "example" in key_names:
        return None
    matches = [index for index, name in enumerate(key_names) if name == "examples"]
    if len(matches) != 1:
        return None
    examples_index = matches[0]
    examples_value = keywords[examples_index].value
    if not isinstance(examples_value, ast.List):
        return None
    return _ExamplesTarget(
        examples_value=examples_value,
        before_values=tuple(kw.value for kw in keywords[:examples_index]),
        after_values=tuple(kw.value for kw in keywords[examples_index + 1 :]),
        is_dict_call=True,
    )


def _dict_builtin_unshadowed(context: PythonFileContext) -> bool:
    return (
        context.imports.builtin_is_unshadowed("dict")
        and not context.has_wildcard_import
        and "dict" not in ambiguous_import_names(context)
        and "dict" not in context.type_parameter_names
    )


def _multi_entry_edits(
    keyword: ast.keyword,
    target: _ExamplesTarget,
    list_source: str,
    source_index: _SourceIndex,
) -> tuple[TextEdit, ...]:
    if (
        keyword.end_lineno is None
        or keyword.end_col_offset is None
        or (place_before := _should_place_before(target)) is None
    ):
        return ()
    container = _split_container_entries(source_index, keyword.value, is_dict_call=target.is_dict_call)
    entry_count = len(target.before_values) + len(target.after_values) + 1
    if (
        container is None
        or len(container.entries) != entry_count
        or (removal := _entry_removal_edit(container, len(target.before_values))) is None
    ):
        return ()
    if place_before:
        insertion = TextEdit(
            keyword.lineno,
            keyword.col_offset + 1,
            keyword.lineno,
            keyword.col_offset + 1,
            f"examples={list_source}, ",
        )
        return (insertion, removal)
    insertion = TextEdit(
        keyword.end_lineno,
        keyword.end_col_offset + 1,
        keyword.end_lineno,
        keyword.end_col_offset + 1,
        f", examples={list_source}",
    )
    return (removal, insertion)


def _should_place_before(target: _ExamplesTarget) -> bool | None:
    if not target.after_values:
        return False
    if not target.before_values:
        return True
    if _is_pure_literal(target.examples_value) or all(_is_pure_literal(val) for val in target.after_values):
        return False
    if all(_is_pure_literal(val) for val in target.before_values):
        return True
    return None


def _is_pure_literal(node: ast.expr) -> bool:
    match node:
        case (
            ast.Constant()
            | ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int() | float() | complex()))
        ):
            return True
        case ast.List(elts=elts) | ast.Tuple(elts=elts) | ast.Set(elts=elts):
            return all(_is_pure_literal(elt) for elt in elts)
        case ast.Dict(keys=keys, values=values):
            return all(key is not None and _is_pure_literal(key) for key in keys) and all(
                _is_pure_literal(val) for val in values
            )
        case _:
            return False


def _entry_removal_edit(container: _ContainerEntries, examples_index: int) -> TextEdit | None:
    entry_count = len(container.entries)
    if len(container.commas) not in {entry_count - 1, entry_count}:
        return None
    if examples_index < entry_count - 1:
        start = container.entries[examples_index].first.start
        end = container.entries[examples_index + 1].first.start
        return TextEdit(start.line, start.byte_col + 1, end.line, end.byte_col + 1, "")
    prev_comma = container.commas[examples_index - 1]
    if len(container.commas) == entry_count:
        trailing_comma = container.commas[examples_index]
        start = prev_comma.end
        end = trailing_comma.end
    else:
        start = prev_comma.start
        end = container.entries[examples_index].last.end
    return TextEdit(start.line, start.byte_col + 1, end.line, end.byte_col + 1, "")


def _build_source_index(source: str) -> _SourceIndex | None:
    raw = source.removeprefix("\ufeff").encode("utf-8")
    raw_lines = raw.splitlines(keepends=True)
    starts = [0]
    for line in raw_lines:
        starts.append(starts[-1] + len(line))
    decoded_lines = tuple(line.decode("utf-8") for line in raw_lines)
    tokens: list[_TokenSpan] = []
    comments: list[int] = []
    try:
        raw_tokens = list(tokenize.tokenize(BytesIO(raw).readline))
    except tokenize.TokenError:
        return None
    for tok in raw_tokens:
        if tok.type in _IGNORED_TOKEN_TYPES:
            continue
        start = _to_source_pos(tok.start[0], tok.start[1], decoded_lines, starts)
        end = _to_source_pos(tok.end[0], tok.end[1], decoded_lines, starts)
        if start is None or end is None:
            return None
        if tok.type == tokenize.COMMENT:
            comments.append(start.offset)
        else:
            tokens.append(_TokenSpan(tok.type, tok.string, start, end))
    return _SourceIndex(
        raw=raw,
        line_starts=tuple(starts),
        tokens=tuple(tokens),
        comment_offsets=tuple(comments),
    )


def _to_source_pos(
    line: int,
    char_col: int,
    decoded_lines: Sequence[str],
    line_starts: Sequence[int],
) -> _SourcePos | None:
    if line < 1 or line > len(decoded_lines):
        return None
    byte_col = len(decoded_lines[line - 1][:char_col].encode("utf-8"))
    return _SourcePos(line=line, byte_col=byte_col, offset=line_starts[line - 1] + byte_col)


def _byte_position(index: _SourceIndex, line: int, byte_col: int) -> int | None:
    if line < 1 or line >= len(index.line_starts):
        return None
    return index.line_starts[line - 1] + byte_col


def _slice_node(index: _SourceIndex, node: ast.expr) -> str | None:
    if node.end_lineno is None or node.end_col_offset is None:
        return None
    start = _byte_position(index, node.lineno, node.col_offset)
    end = _byte_position(index, node.end_lineno, node.end_col_offset)
    if start is None or end is None or end < start:
        return None
    return index.raw[start:end].decode("utf-8")


def _has_comment_in_span(index: _SourceIndex, start: int, end: int) -> bool:
    return any(start <= pos <= end for pos in index.comment_offsets)


def _split_container_entries(
    index: _SourceIndex,
    value: ast.expr,
    *,
    is_dict_call: bool,
) -> _ContainerEntries | None:
    if value.end_lineno is None or value.end_col_offset is None:
        return None
    val_start = _byte_position(index, value.lineno, value.col_offset)
    val_end = _byte_position(index, value.end_lineno, value.end_col_offset)
    if val_start is None or val_end is None:
        return None
    span_tokens = [tok for tok in index.tokens if tok.start.offset >= val_start and tok.end.offset <= val_end]
    if (interior := _container_interior_tokens(span_tokens, is_dict_call=is_dict_call)) is None:
        return None
    return _collect_entries_and_commas(interior)


def _container_interior_tokens(
    span_tokens: Sequence[_TokenSpan],
    *,
    is_dict_call: bool,
) -> Sequence[_TokenSpan] | None:
    match span_tokens:
        case [first, second, *middle, last] if (
            is_dict_call and first.string == "dict" and second.string == "(" and last.string == ")"
        ):
            return middle
        case [first, *middle, last] if not is_dict_call and first.string == "{" and last.string == "}":
            return middle
        case _:
            return None


def _collect_entries_and_commas(interior: Sequence[_TokenSpan]) -> _ContainerEntries | None:
    entries: list[_EntryTokens] = []
    commas: list[_TokenSpan] = []
    current_first: _TokenSpan | None = None
    current_last: _TokenSpan | None = None
    depth = 0
    for tok in interior:
        if tok.token_type == tokenize.OP and tok.string in {"(", "[", "{"}:
            depth += 1
        elif tok.token_type == tokenize.OP and tok.string in {")", "]", "}"}:
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and tok.token_type == tokenize.OP and tok.string == ",":
            if current_first is None or current_last is None:
                return None
            entries.append(_EntryTokens(first=current_first, last=current_last))
            commas.append(tok)
            current_first = None
            current_last = None
            continue
        if current_first is None:
            current_first = tok
        current_last = tok
    if depth != 0:
        return None
    if current_first is not None and current_last is not None:
        entries.append(_EntryTokens(first=current_first, last=current_last))
    return _ContainerEntries(entries=tuple(entries), commas=tuple(commas))
