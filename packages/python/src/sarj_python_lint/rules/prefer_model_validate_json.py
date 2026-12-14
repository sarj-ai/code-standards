from __future__ import annotations

import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_METHOD_REPLACEMENTS: Final[Mapping[str, str]] = {
    "model_validate": "model_validate_json",
    "validate_python": "validate_json",
}
_JSON_LOADS_QUALIFIED: Final = frozenset({"json.loads", "orjson.loads"})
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
class _MatchTarget:
    outer_call: ast.Call
    outer_attr: ast.Attribute
    inner_call: ast.Call
    raw_arg: ast.expr
    replacement_method: str


@final
class PreferModelValidateJson(Rule):
    id = "prefer-model-validate-json"
    code = "SARJ713"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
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
                    severity=Severity.WARNING,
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
        case ast.Attribute(attr=method_name) as outer_attr if method_name in _METHOD_REPLACEMENTS:
            replacement = _METHOD_REPLACEMENTS[method_name]
        case _:
            return None
    if len(call.args) != 1 or not _outer_kwargs_compatible(call.keywords):
        return None
    match call.args[0]:
        case ast.Call(args=[raw_arg], keywords=[]) as inner_call if not isinstance(raw_arg, ast.Starred):
            pass
        case _:
            return None
    if context.module_imports.resolved_qualified_name(inner_call.func) not in _JSON_LOADS_QUALIFIED:
        return None
    return _MatchTarget(
        outer_call=call,
        outer_attr=outer_attr,
        inner_call=inner_call,
        raw_arg=raw_arg,
        replacement_method=replacement,
    )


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
    inner = target.inner_call
    arg = target.raw_arg
    if (
        attr.end_lineno is None
        or attr.end_col_offset is None
        or inner.end_lineno is None
        or inner.end_col_offset is None
    ):
        return ()
    if (raw_arg_text := ast.get_source_segment(context.source, arg)) is None or (
        attr_start_col := attr.end_col_offset - len(attr.attr) + 1
    ) < 1:
        return ()
    method_edit = TextEdit(
        attr.end_lineno,
        attr_start_col,
        attr.end_lineno,
        attr.end_col_offset + 1,
        target.replacement_method,
    )
    inner_edit = TextEdit(
        inner.lineno,
        inner.col_offset + 1,
        inner.end_lineno,
        inner.end_col_offset + 1,
        raw_arg_text,
    )
    return (
        Fix(
            f"Use .{target.replacement_method}() directly",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (method_edit, inner_edit),
        ),
    )
