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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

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
_COMPATIBLE_OUTER_KWARGS: Final = frozenset({"by_alias", "by_name", "context", "extra", "strict"})
_JSON_DECODE_ERROR_NAMES: Final = frozenset({"JSONDecodeError"})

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
    replacement_keyword: str | None = None


@final
class PreferModelValidateJson(Rule):
    id = "prefer-model-validate-json"
    code = "SARJ713"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use model_validate_json or validate_json directly instead of wrapping json.loads.",
        rationale=(
            "Calling `Model.model_validate(json.loads(raw))` or `adapter.validate_python(json.loads(raw))` "
            "allocates an intermediate Python object tree before Pydantic validates it and bypasses Pydantic's "
            "single-pass Rust JSON parser and JSON-mode coercion semantics."
        ),
        remediation=(
            "Replace `model_validate(json.loads(raw))` with `model_validate_json(raw)` and "
            "`validate_python(json.loads(raw))` with `validate_json(raw)`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports direct `*.model_validate(json.loads(raw))` and `*.validate_python(json.loads(raw))` calls "
                "(and `orjson.loads`) when the inner `loads` call takes one non-starred positional argument with no "
                "custom keyword hooks and the outer call only uses kwargs supported by `*_json`."
            ),
            (
                "Skips non-JSON `loads` functions (such as `tomllib.loads` or `hcl2.loads`), `loads` calls with "
                "custom hooks (`object_hook`, `object_pairs_hook`, `parse_float`, etc.), outer calls passing "
                "`from_attributes`, and calls inside a `try` block whose handler explicitly catches `JSONDecodeError`."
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
                fixed_files={"app/events.py": _GOOD_EXAMPLE},
            ),
            "model-validate-json-direct": RuleExample(
                title="model_validate_json parses and validates in one pass",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/events.py": _GOOD_EXAMPLE},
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
        json_error_guarded = _nodes_in_json_decode_error_try(tree)
        for node in walk_ast(tree):
            match node:
                case ast.Call() as call:
                    target = _match_target(call, context)
                case _:
                    target = None
            if (
                target is None
                or id(target.outer_call) in json_error_guarded
                or context.suppressions.is_suppressed(target.outer_call.lineno, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    target.outer_call.lineno,
                    target.outer_call.col_offset + 1,
                    self.code,
                    (
                        f"Use `.{target.replacement_method}(...)` directly instead of "
                        f"`.{target.outer_attr.attr}(json.loads(...))`."
                    ),
                    severity=Severity.ERROR,
                    fixes=_build_fix(target, context),
                )
            )
        return findings


def _should_skip_context(context: PythonFileContext) -> bool:
    if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
        return True
    has_validate = "model_validate" in context.symbol_source or "validate_python" in context.symbol_source
    return not has_validate or "loads" not in context.symbol_source


def _match_target(call: ast.Call, context: PythonFileContext) -> _MatchTarget | None:
    match call.func:
        case ast.Attribute(attr="model_validate" | "validate_python" as method_name) as outer_attr:
            replacement = _METHOD_REPLACEMENTS[method_name]
        case _:
            return None
    if (
        (extracted := _extract_outer_payload(call, method_name)) is None
        or not _outer_kwargs_compatible(extracted.other_keywords)
        or (raw_arg := _extract_json_loads_arg(extracted.payload_expr, context)) is None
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


def _extract_json_loads_arg(expr: ast.expr, context: PythonFileContext) -> ast.expr | None:
    match expr:
        case ast.Call(args=[raw_arg], keywords=[]) as inner_call if not isinstance(raw_arg, ast.Starred):
            qualified = context.module_imports.resolved_qualified_name(inner_call.func)
            return raw_arg if qualified in _JSON_LOADS_QUALIFIED else None
        case ast.Call(args=[], keywords=[ast.keyword(arg="s", value=raw_arg)]) as inner_call:
            qualified = context.module_imports.resolved_qualified_name(inner_call.func)
            return raw_arg if qualified in _JSON_S_KEYWORD_QUALIFIED else None
        case _:
            return None


def _outer_kwargs_compatible(keywords: Sequence[ast.keyword]) -> bool:
    return all(kw.arg is not None and kw.arg in _COMPATIBLE_OUTER_KWARGS for kw in keywords)


def _nodes_in_json_decode_error_try(tree: ast.Module) -> frozenset[int]:
    guarded: set[int] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Try(body=body, handlers=handlers) | ast.TryStar(body=body, handlers=handlers):
                if any(_handler_catches_json_decode_error(handler) for handler in handlers):
                    for stmt in body:
                        guarded.update(id(child) for child in walk_ast(stmt))
            case _:
                pass
    return frozenset(guarded)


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
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (method_edit, inner_edit),
        ),
    )
