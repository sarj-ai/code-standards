from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _ValidateMethod = Literal["model_validate", "validate_python"]


@dataclass(frozen=True, slots=True)
class _KeywordPair:
    expected: str
    replacement: str


_METHOD_REPLACEMENTS: Final[Mapping[_ValidateMethod, str]] = {
    "model_validate": "model_validate_json",
    "validate_python": "validate_json",
}
_OUTER_KEYWORD_REPLACEMENTS: Final[Mapping[_ValidateMethod, _KeywordPair]] = {
    "model_validate": _KeywordPair("obj", "json_data"),
    "validate_python": _KeywordPair("object", "data"),
}
_JSON_LOADS_QUALIFIED: Final = frozenset({"json.loads", "orjson.loads", "simplejson.loads", "ujson.loads"})
_JSON_S_KEYWORD_QUALIFIED: Final = frozenset({"json.loads", "simplejson.loads"})
_JSON_DUMPS_QUALIFIED: Final = frozenset({"json.dumps", "simplejson.dumps"})
_COMPATIBLE_OUTER_KWARGS: Final = frozenset({"by_alias", "by_name", "context", "extra", "strict"})
_COMPATIBLE_DUMP_KWARGS: Final = frozenset(
    {
        "include",
        "exclude",
        "context",
        "by_alias",
        "exclude_unset",
        "exclude_defaults",
        "exclude_none",
        "exclude_computed_fields",
        "round_trip",
        "warnings",
        "fallback",
        "serialize_as_any",
    }
)
_JSON_DECODE_ERROR_NAMES: Final = frozenset({"JSONDecodeError"})
_JSON_DECODE_ERROR_BASES: Final = frozenset({"ValueError", "Exception", "BaseException"}) | _JSON_DECODE_ERROR_NAMES
_REQUESTS: Final = frozenset({"fastapi.Request", "fastapi.requests.Request", "starlette.requests.Request"})
_VALIDATION_ERRORS: Final = frozenset({"pydantic.ValidationError", "pydantic_core.ValidationError"})

_BAD_DUMP_EXAMPLE = """\
import json
from pydantic import BaseModel


class EventPayload(BaseModel):
    event_id: str


def encode_event(event: EventPayload) -> str:
    return json.dumps(event.model_dump(mode="json"))
"""

_GOOD_DUMP_EXAMPLE = """\
import json
from pydantic import BaseModel


class EventPayload(BaseModel):
    event_id: str


def encode_event(event: EventPayload) -> str:
    return event.model_dump_json()
"""

_BAD_EXAMPLE = """\
import json
from pydantic import BaseModel


class EventPayload(BaseModel):
    event_id: str


def parse_event(raw: str) -> EventPayload:
    return EventPayload.model_validate(json.loads(raw))
"""

_GOOD_EXAMPLE = """\
import json
from pydantic import BaseModel


class EventPayload(BaseModel):
    event_id: str


def parse_event(raw: str) -> EventPayload:
    return EventPayload.model_validate_json(raw)
"""

_BAD_REQUEST_EXAMPLE = """\
from fastapi import HTTPException, Request
from pydantic import BaseModel, ValidationError


class EventPayload(BaseModel):
    event_id: str


async def read_event(request: Request) -> EventPayload:
    try:
        return EventPayload.model_validate(await request.json())
    except ValidationError as error:
        raise HTTPException(status_code=422, detail="Invalid event") from error
"""

_GOOD_REQUEST_EXAMPLE = _BAD_REQUEST_EXAMPLE.replace(
    "model_validate(await request.json())", "model_validate_json(await request.body())"
)


@dataclass(frozen=True, slots=True)
class _OuterPayload:
    replace_node: ast.expr | ast.keyword
    payload_expr: ast.expr
    replacement_keyword: str | None
    other_keywords: Sequence[ast.keyword]


@dataclass(frozen=True, slots=True)
class _MatchTarget:
    outer_call: ast.Call
    outer_attr: ast.Attribute
    replace_node: ast.expr | ast.keyword
    raw_arg: ast.expr
    replacement_method: str
    replacement_keyword: str | None


@dataclass(frozen=True, slots=True)
class _DumpMatchTarget:
    outer_call: ast.Call
    receiver: ast.expr
    kept_keywords: Sequence[ast.keyword]


@final
class PreferModelValidateJson(Rule):
    id = "prefer-model-validate-json"
    code = "SARJ713"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use Pydantic's direct JSON validation and serialization methods instead of wrapping json.loads or json.dumps.",
        rationale=(
            "Calling `Model.model_validate(json.loads(raw))`, `adapter.validate_python(json.loads(raw))`, or "
            "`json.dumps(model.model_dump(...))` allocates an intermediate Python object tree and bypasses "
            "Pydantic's single-pass Rust JSON parser and serializer."
        ),
        remediation=(
            "Replace `model_validate(json.loads(raw))` with `model_validate_json(raw)`, "
            "`validate_python(json.loads(raw))` with `validate_json(raw)`, and "
            "`json.dumps(model.model_dump(...))` with `model.model_dump_json(...)`. In a handler that reads the request "
            "itself, replace `model_validate(await request.json())` with `model_validate_json(await request.body())`, or also "
            "catch `ValueError` where a sender you don't control needs the lenient parser."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Reports direct `*.model_validate(json.loads(raw))` and `*.validate_python(json.loads(raw))` calls "
                "(and `orjson.loads`) when the inner `loads` call takes one non-starred positional argument with no "
                "custom keyword hooks and the outer call only uses kwargs supported by `*_json`."
            ),
            (
                "Also reports direct `json.dumps(model.model_dump(...))` and `simplejson.dumps(model.model_dump(...))` "
                "calls with no custom `dumps` formatting kwargs (`sort_keys`, `indent`, `ensure_ascii`, `default`, etc.) "
                "when `model_dump` only passes kwargs supported by `model_dump_json` (plus optional `mode='json'`)."
            ),
            (
                "Skips non-JSON `loads` functions (such as `tomllib.loads` or `hcl2.loads`), `loads` calls with "
                "custom hooks (`object_hook`, `object_pairs_hook`, `parse_float`, etc.), outer calls passing "
                "`from_attributes`, `orjson.dumps` (returns bytes), and `loads` calls inside a `try` block whose "
                "handler explicitly catches `JSONDecodeError`."
            ),
            (
                "The suggested edit is not applied automatically, because it changes what the program does. "
                "`model_dump_json` writes compact text, keeps non-ASCII characters where `json.dumps` escapes them, and "
                "writes NaN and infinity as null. `model_validate_json` raises `ValidationError` for broken JSON, with "
                "part of the input in its text, and a strict model accepts strings for dates, enums and UUIDs. It also "
                "refuses a byte order mark, half of a surrogate pair such as a cut-off emoji, and nesting deeper than "
                "about 200 levels, which `json.loads` accepts."
            ),
            (
                "Warns on `model_validate(await request.json())` and the same `validate_python` call when `request` is a "
                "parameter annotated as a FastAPI or Starlette `Request`, and the enclosing `try` statements catch "
                "Pydantic's `ValidationError` but not the `JSONDecodeError` that broken JSON raises. A handler for "
                "`ValueError`, `Exception` or a name this rule cannot resolve counts as catching it, and so does "
                "`suppress(...)`. An application-wide handler for `JSONDecodeError` is not seen. When the route also declares a "
                "body parameter, FastAPI itself rejects broken JSON sent as `application/json`, so only requests with another "
                "or no content type reach the unhandled error."
            ),
            "Tests, test-support modules, and generated files are excluded.",
        ),
        examples={
            "model-validate-json-loads": RuleExample(
                title="model_validate wraps json.loads directly",
                outcome=ExampleOutcome.MATCH,
                files={"app/events.py": _BAD_EXAMPLE},
                focus_path="app/events.py",
                expected_count=1,
                public=True,
            ),
            "model-validate-json-direct": RuleExample(
                title="model_validate_json parses and validates in one pass",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/events.py": _GOOD_EXAMPLE},
                focus_path="app/events.py",
                expected_count=0,
                public=True,
            ),
            "json-dumps-model-dump": RuleExample(
                scenario="model-dump-json",
                title="json.dumps wraps model_dump directly",
                outcome=ExampleOutcome.MATCH,
                files={"app/events.py": _BAD_DUMP_EXAMPLE},
                focus_path="app/events.py",
                expected_count=1,
                public=True,
            ),
            "model-dump-json-direct": RuleExample(
                scenario="model-dump-json",
                title="model_dump_json serializes directly in one pass",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/events.py": _GOOD_DUMP_EXAMPLE},
                focus_path="app/events.py",
                expected_count=0,
                public=True,
            ),
            "request-json-uncaught-decode-error": RuleExample(
                scenario="request-json",
                title="Broken JSON escapes the handler for invalid bodies",
                outcome=ExampleOutcome.MATCH,
                files={"app/events.py": _BAD_REQUEST_EXAMPLE},
                focus_path="app/events.py",
                expected_count=1,
                public=True,
            ),
            "request-body-validate-json": RuleExample(
                scenario="request-json",
                title="One handler covers broken JSON and invalid fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/events.py": _GOOD_REQUEST_EXAMPLE},
                focus_path="app/events.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if _should_skip_context(context):
            return []
        tree = context.tree
        if tree is None:
            return []
        findings: list[Diagnostic] = []
        origins = AnnotationOrigins(context)
        json_error_guarded = _nodes_in_json_decode_error_try(tree)
        for node in walk_ast(tree):
            if not isinstance(node, ast.Call):
                continue
            if (diagnostic := _diagnostic_for_call(node, context, origins, json_error_guarded, self.code)) is not None:
                findings.append(diagnostic)
        return findings


def _diagnostic_for_call(
    call: ast.Call,
    context: PythonFileContext,
    origins: AnnotationOrigins,
    json_error_guarded: frozenset[int],
    code: str,
) -> Diagnostic | None:
    if context.suppressions.is_suppressed(call.lineno, code):
        return None
    if (target := _match_target(call, origins, _extract_json_loads_arg)) is not None and id(
        target.outer_call
    ) not in json_error_guarded:
        return Diagnostic(
            context.path,
            target.outer_call.lineno,
            target.outer_call.col_offset + 1,
            code,
            (
                f"Use `.{target.replacement_method}(...)` directly instead of "
                f"`.{target.outer_attr.attr}(json.loads(...))`. "
                "Check callers first: broken JSON then raises ValidationError, whose text quotes the input."
            ),
            severity=Severity.ERROR,
            fixes=_build_fix(target, context),
        )
    if (target := _match_target(call, origins, _extract_request)) is not None and _misses_decode_error(
        call, context, origins
    ):
        request = ast.unparse(target.raw_arg)
        return Diagnostic(
            context.path,
            call.lineno,
            call.col_offset + 1,
            code,
            (
                f"This `try` catches ValidationError, but `{request}.json()` raises JSONDecodeError for broken JSON, so "
                f"the caller gets a 500. Use `.{target.replacement_method}(await {request}.body())`, or also catch "
                "ValueError where senders need Python's more lenient parser."
            ),
            severity=Severity.WARNING,
        )
    if (dump_target := _match_dump_target(call, origins)) is not None:
        return Diagnostic(
            context.path,
            dump_target.outer_call.lineno,
            dump_target.outer_call.col_offset + 1,
            code,
            (
                "Use `.model_dump_json(...)` directly instead of `json.dumps(...model_dump(...))`. "
                "Check readers first: the text becomes compact, keeps non-ASCII characters and writes NaN as null."
            ),
            severity=Severity.ERROR,
            fixes=_build_dump_fix(dump_target, context),
        )
    return None


def _should_skip_context(context: PythonFileContext) -> bool:
    if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
        return True
    symbols = context.symbol_source
    has_validate = ("loads" in symbols or "Request" in symbols) and (
        "model_validate" in symbols or "validate_python" in symbols
    )
    has_dump = "dumps" in symbols and "model_dump" in symbols
    return not (has_validate or has_dump)


def _match_target(
    call: ast.Call,
    origins: AnnotationOrigins,
    extract: Callable[[ast.expr, AnnotationOrigins], ast.expr | None],
) -> _MatchTarget | None:
    match call.func:
        case ast.Attribute(attr="model_validate" | "validate_python" as method_name) as outer_attr:
            replacement = _METHOD_REPLACEMENTS[method_name]
        case _:
            return None
    if (
        (extracted := _extract_outer_payload(call, method_name)) is None
        or not _outer_kwargs_compatible(extracted.other_keywords)
        or (raw_arg := extract(extracted.payload_expr, origins)) is None
    ):
        return None
    return _MatchTarget(
        outer_call=call,
        outer_attr=outer_attr,
        replace_node=extracted.replace_node,
        raw_arg=raw_arg,
        replacement_method=replacement,
        replacement_keyword=extracted.replacement_keyword,
    )


def _extract_outer_payload(call: ast.Call, method_name: _ValidateMethod) -> _OuterPayload | None:
    if len(call.args) == 1:
        return _OuterPayload(call.args[0], call.args[0], None, call.keywords)
    if call.args:
        return None
    pair = _OUTER_KEYWORD_REPLACEMENTS[method_name]
    matched_kw: ast.keyword | None = None
    others: list[ast.keyword] = []
    for kw in call.keywords:
        if kw.arg == pair.expected and matched_kw is None:
            matched_kw = kw
        else:
            others.append(kw)
    if matched_kw is None:
        return None
    return _OuterPayload(matched_kw, matched_kw.value, pair.replacement, tuple(others))


def _extract_json_loads_arg(expr: ast.expr, origins: AnnotationOrigins) -> ast.expr | None:
    match expr:
        case ast.Call(args=[raw_arg], keywords=[]) as inner_call if not isinstance(raw_arg, ast.Starred):
            qualified = origins.qualified(inner_call.func, inner_call)
            return raw_arg if qualified in _JSON_LOADS_QUALIFIED else None
        case ast.Call(args=[], keywords=[ast.keyword(arg="s", value=raw_arg)]) as inner_call:
            qualified = origins.qualified(inner_call.func, inner_call)
            return raw_arg if qualified in _JSON_S_KEYWORD_QUALIFIED else None
        case _:
            return None


def _extract_request(expr: ast.expr, origins: AnnotationOrigins) -> ast.expr | None:
    match expr:
        case ast.Await(
            value=ast.Call(func=ast.Attribute(value=ast.Name(id=name) as request, attr="json"), args=[], keywords=[])
        ):
            pass
        case _:
            return None
    match origins.binding(name, request):
        case ast.arg(annotation=ast.expr() as annotation) if origins.qualified(annotation, annotation) in _REQUESTS:
            return request
        case _:
            return None


def _misses_decode_error(call: ast.Call, context: PythonFileContext, origins: AnnotationOrigins) -> bool:
    handlers = tuple(_enclosing_handlers(call, context))
    return any(
        origins.qualified(caught, caught) in _VALIDATION_ERRORS for caught in handlers if caught is not None
    ) and not any(_may_catch_decode_error(caught, origins) for caught in handlers)


def _enclosing_handlers(call: ast.Call, context: PythonFileContext) -> Iterator[ast.expr | None]:
    child: ast.AST = call
    while (parent := context.parents.get(child)) is not None and not isinstance(
        parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda
    ):
        yield from _caught_around(child, parent)
        child = parent


def _caught_around(child: ast.AST, parent: ast.AST) -> Iterator[ast.expr | None]:
    match parent:
        case ast.Try(body=body, handlers=handlers) | ast.TryStar(body=body, handlers=handlers) if child in body:
            for handler in handlers:
                yield from handler.type.elts if isinstance(handler.type, ast.Tuple) else (handler.type,)
        case ast.With(items=items):
            for item in items:
                if isinstance(item.context_expr, ast.Call) and terminal_name(item.context_expr.func) == "suppress":
                    yield from item.context_expr.args
        case _:
            pass


def _may_catch_decode_error(caught: ast.expr | None, origins: AnnotationOrigins) -> bool:
    if not isinstance(caught, ast.Name | ast.Attribute):
        return True
    return terminal_name(caught) in _JSON_DECODE_ERROR_BASES or (
        isinstance(caught, ast.Name) and isinstance(origins.binding(caught.id, caught), ast.Name)
    )


def _outer_kwargs_compatible(keywords: Sequence[ast.keyword]) -> bool:
    return all(kw.arg is not None and kw.arg in _COMPATIBLE_OUTER_KWARGS for kw in keywords)


def _nodes_in_json_decode_error_try(tree: ast.Module) -> frozenset[int]:
    guarded: set[int] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Try(body=body, handlers=handlers) | ast.TryStar(body=body, handlers=handlers):
                if any(_handler_catches_json_decode_error(handler) for handler in handlers):
                    _collect_same_scope_ids(body, guarded)
            case _:
                pass
    return frozenset(guarded)


def _collect_same_scope_ids(body: Sequence[ast.stmt], guarded: set[int]) -> None:
    pending: list[ast.AST] = list(body)
    while pending:
        current = pending.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        guarded.add(id(current))
        pending.extend(child_nodes(current))


def _handler_catches_json_decode_error(handler: ast.ExceptHandler) -> bool:
    match handler.type:
        case ast.Tuple(elts=elements):
            return any(terminal_name(elt) in _JSON_DECODE_ERROR_NAMES for elt in elements)
        case ast.expr() as expr:
            return terminal_name(expr) in _JSON_DECODE_ERROR_NAMES
        case None:
            return False


def _build_fix(target: _MatchTarget, context: PythonFileContext) -> tuple[Fix, ...]:
    attr = target.outer_attr
    replace_node = target.replace_node
    match (attr.end_lineno, attr.end_col_offset, replace_node.end_lineno, replace_node.end_col_offset):
        case (int() as attr_end_line, int() as attr_end_col, int() as rep_end_line, int() as rep_end_col):
            pass
        case _:
            return ()
    if (raw_arg_text := ast.get_source_segment(context.source, target.raw_arg)) is None or (
        attr_start_col := attr_end_col - len(attr.attr) + 1
    ) < 1:
        return ()
    replacement_text = (
        f"{target.replacement_keyword}={raw_arg_text}" if target.replacement_keyword is not None else raw_arg_text
    )
    method_edit = TextEdit(
        attr_end_line,
        attr_start_col,
        attr_end_line,
        attr_end_col + 1,
        target.replacement_method,
    )
    inner_edit = TextEdit(
        replace_node.lineno,
        replace_node.col_offset + 1,
        rep_end_line,
        rep_end_col + 1,
        replacement_text,
    )
    return (
        Fix(
            f"Use .{target.replacement_method}() directly",
            AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            (method_edit, inner_edit),
        ),
    )


def _match_dump_target(call: ast.Call, origins: AnnotationOrigins) -> _DumpMatchTarget | None:
    if origins.qualified(call.func, call) not in _JSON_DUMPS_QUALIFIED:
        return None
    match call:
        case ast.Call(args=[inner], keywords=[]) if not isinstance(inner, ast.Starred):
            pass
        case ast.Call(args=[], keywords=[ast.keyword(arg="obj", value=inner)]):
            pass
        case _:
            return None
    match inner:
        case ast.Call(func=ast.Attribute(value=receiver, attr="model_dump"), args=[], keywords=keywords):
            pass
        case _:
            return None
    kept: list[ast.keyword] = []
    for kw in keywords:
        if kw.arg is None:
            return None
        if kw.arg == "mode":
            if not (isinstance(kw.value, ast.Constant) and kw.value.value == "json"):
                return None
            continue
        if kw.arg not in _COMPATIBLE_DUMP_KWARGS:
            return None
        kept.append(kw)
    return _DumpMatchTarget(outer_call=call, receiver=receiver, kept_keywords=tuple(kept))


def _build_dump_fix(target: _DumpMatchTarget, context: PythonFileContext) -> tuple[Fix, ...]:
    call = target.outer_call
    match (call.end_lineno, call.end_col_offset):
        case (int() as end_line, int() as end_col):
            pass
        case _:
            return ()
    if (receiver_text := ast.get_source_segment(context.source, target.receiver)) is None:
        return ()
    if not isinstance(target.receiver, (ast.Name, ast.Attribute, ast.Call, ast.Subscript)):
        receiver_text = f"({receiver_text})"
    kw_texts: list[str] = []
    for kw in target.kept_keywords:
        if (segment := ast.get_source_segment(context.source, kw)) is None:
            return ()
        kw_texts.append(segment)
    replacement = f"{receiver_text}.model_dump_json({', '.join(kw_texts)})"
    return (
        Fix(
            "Use .model_dump_json() directly",
            AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            (TextEdit(call.lineno, call.col_offset + 1, end_line, end_col + 1, replacement),),
        ),
    )
