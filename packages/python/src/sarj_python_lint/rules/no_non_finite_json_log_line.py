import ast
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_WRITERS: Final = frozenset({"json.dump", "json.dumps"})
_ENCODER: Final = "json.JSONEncoder"
_LOGURU_MESSAGE: Final = "loguru.Message"
_LOGURU_RECORD: Final = "loguru.Record"
_RECORDS: Final = frozenset({_LOGURU_MESSAGE, _LOGURU_RECORD, "logging.LogRecord"})
_ENCODING_METHODS: Final = frozenset({"__init__", "encode", "iterencode"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_MESSAGE: Final = (
    "This log line becomes invalid JSON when a field holds NaN or an infinity, because Python writes them as `NaN` and "
    "`Infinity`. The log reader then loses the severity and every field of the record. Turn those numbers into text "
    "first, for example with `json.loads(json.dumps(entry, default=str), parse_constant=str)`, and write the line with "
    "`allow_nan=False`. That option alone raises `ValueError` and loses the record."
)
_REJECTED = """\
import json
import logging


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({**vars(record), "severity": record.levelname}, default=str)
"""
_ACCEPTED = """\
import json
import logging


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {**vars(record), "severity": record.levelname}
        try:
            return json.dumps(entry, default=str, allow_nan=False)
        except ValueError:
            without_bare_nan = json.loads(json.dumps(entry, default=str), parse_constant=str)
            return json.dumps(without_bare_nan, allow_nan=False)
"""


@final
class NoNonFiniteJsonLogLine(Rule):
    id = "no-non-finite-json-log-line"
    code = "SARJ868"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not let a log sink write NaN or Infinity into a JSON line.",
        rationale=(
            "`json.dumps` writes a float NaN or infinity as `NaN` or `Infinity`, which JSON does not allow. A log "
            "collector that parses strictly keeps such a line as plain text, so an error loses its severity, its "
            "correlation ids and its place in every filter and alert. One ratio with an empty denominator or one "
            "`math.inf` default is enough, and the code that logged it sees nothing wrong."
        ),
        remediation=(
            "Write the line with `allow_nan=False`, after turning the numbers into text. "
            "`json.loads(json.dumps(entry, default=str), parse_constant=str)` does that at any depth; do it for every "
            "line, or only on `ValueError` where logging is hot. `allow_nan=False` alone trades a broken line for a "
            "lost one."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks `json.dump` and `json.dumps` inside a function that has a parameter annotated `logging.LogRecord` or `loguru.Message`, and a `json.JSONEncoder(default=...)` created at module or class level in a file that has a Loguru sink.",
            "A helper in the same file is checked when it writes one of its parameters with `default=` or `cls=` to a stream or `print`, and a function with such a parameter, or one annotated `loguru.Record`, calls it by name or through `self` or `cls`. Helpers in other files, and calls through a second helper, are not followed.",
            "A call counts only when its fields are open-ended: it passes `default=` or `cls=`, or it is in a Loguru sink and the payload is not a dict literal. A payload of known text fields is accepted, and so is a dump that goes straight into `json.loads`, because it is not the line.",
            "An encoder class is followed only when the same file defines it and it does not override `encode`, `iterencode` or `__init__`. Options passed through `**` are accepted.",
            "Loguru's own `serialize=True` and other JSON libraries are not checked. Tests and generated files are excluded.",
        ),
        examples={
            "formatter-writes-nan": RuleExample(
                title="A formatter writes whatever number a field holds",
                outcome=ExampleOutcome.MATCH,
                files={"app/logs.py": _REJECTED},
                focus_path="app/logs.py",
                expected_count=1,
                public=True,
            ),
            "formatter-replaces-nan": RuleExample(
                title="The record is still written, with the number as text",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/logs.py": _ACCEPTED},
                focus_path="app/logs.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "json" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        return [
            Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for call in context.nodes(ast.Call)
            if _writes_non_finite_numbers(call, context)
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _writes_non_finite_numbers(call: ast.Call, context: PythonFileContext) -> bool:
    options = {item.arg: item.value for item in call.keywords}
    match options.get("allow_nan"):
        case None | ast.Constant(value=True) if None not in options:
            name = context.imports.resolved_qualified_name(call.func)
        case _:
            return False
    functions = list(_enclosing_functions(call, context))
    if name == _ENCODER:
        return not functions and "default" in options and _has_loguru_sink(context)
    if name not in _WRITERS or _is_read_back(call, context):
        return False
    records = {record for function in functions for record in _record_types(function, context)} - {_LOGURU_RECORD}
    if not records and not (functions and _writes_entry_of_a_sink(call, functions[0], context)):
        return False
    if "cls" in options:
        return _keeps_number_encoding(options["cls"], context)
    return "default" in options or (_LOGURU_MESSAGE in records and not _is_dict_literal(call, context))


def _enclosing_functions(node: ast.AST, context: PythonFileContext) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    scope = context.binding_inventory.scope(node)
    while scope is not None:
        if isinstance(scope, _FUNCTIONS):
            yield scope
        scope = context.binding_inventory.scope(scope)


def _record_types(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> Iterator[str]:
    for parameter in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        match parameter.annotation:
            case ast.Constant(value=str() as text) if text.isidentifier():
                annotation: ast.expr | None = ast.Name(id=text)
            case annotation:
                pass
        if annotation is None:
            continue
        name = context.annotation_imports.resolved_qualified_name(annotation)
        if name in _RECORDS:
            yield name


def _writes_entry_of_a_sink(
    call: ast.Call, helper: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    parameters = {item.arg for item in (*helper.args.posonlyargs, *helper.args.args, *helper.args.kwonlyargs)}
    match call.args:
        case [ast.Name(id=name), *_] if name in parameters:
            pass
        case _:
            return False
    if not any(
        _is_write(node, context) and helper in _enclosing_functions(node, context) for node in context.nodes(ast.Call)
    ):
        return False
    return any(
        _calls_helper(node, helper, context)
        and any(any(_record_types(function, context)) for function in _enclosing_functions(node, context))
        for node in context.nodes(ast.Call)
    )


def _is_write(node: ast.AST, context: PythonFileContext) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(attr="write")) | ast.Call(func=ast.Name(id="print")):
            return True
        case ast.Call(func=function):
            return context.imports.resolved_qualified_name(function) == "json.dump"
        case _:
            return False


def _calls_helper(call: ast.Call, helper: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    owner = context.parents.get(helper)
    match call.func:
        case ast.Name(id=name) if name == helper.name and isinstance(owner, ast.Module):
            inventory = context.binding_inventory
            scope = inventory.scope(call)
            while scope is not None and scope is not owner:
                if name in inventory.bindings.get(scope, {}):
                    return False
                scope = inventory.scope(scope)
            return list(inventory.bindings.get(owner, {}).get(name, ())) == [helper]
        case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name) if name == helper.name:
            return isinstance(owner, ast.ClassDef) and any(
                context.parents.get(function) is owner for function in _enclosing_functions(call, context)
            )
        case _:
            return False


def _is_read_back(call: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(call):
        case ast.Call(func=reader, args=[text, *_]) if text is call:
            return context.imports.resolved_qualified_name(reader) == "json.loads"
        case _:
            return False


def _has_loguru_sink(context: PythonFileContext) -> bool:
    return any(_LOGURU_MESSAGE in _record_types(function, context) for function in context.nodes(*_FUNCTIONS))


def _keeps_number_encoding(encoder: ast.expr, context: PythonFileContext) -> bool:
    if context.imports.resolved_qualified_name(encoder) == _ENCODER:
        return True
    if not isinstance(encoder, ast.Name) or context.tree is None:
        return False
    match context.binding_inventory.bindings.get(context.tree, {}).get(encoder.id, ()):
        case [ast.ClassDef(bases=[base], body=body)]:
            return context.imports.resolved_qualified_name(base) == _ENCODER and not any(
                isinstance(item, _FUNCTIONS) and item.name in _ENCODING_METHODS for item in body
            )
        case _:
            return False


def _is_dict_literal(call: ast.Call, context: PythonFileContext) -> bool:
    match call.args:
        case [ast.Dict(), *_]:
            return True
        case [ast.Name(id=name) as payload, *_]:
            inventory = context.binding_inventory
            match inventory.bindings.get(inventory.scope(payload), {}).get(name, ()):
                case [ast.Name() as target]:
                    match context.parents.get(target):
                        case ast.Assign(value=ast.Dict()) | ast.AnnAssign(value=ast.Dict()):
                            return True
                        case _:
                            return False
                case _:
                    return False
        case _:
            return False
