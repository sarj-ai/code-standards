from __future__ import annotations

import ast
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._imports import ImportIndex, ambiguous_import_names


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity


_JSON = frozenset({"json"})
_ENCODERS = frozenset({"dump", "dumps"})
_ENCODER_OPTIONS = frozenset({"default", "cls", None})
_JSON_RESPONSES = frozenset(
    {
        "fastapi.responses.JSONResponse",
        "starlette.responses.JSONResponse",
    }
)
_REJECT = """import json

import pydantic


def _dump_tool_json(value: object, *, indent: int | None = None) -> str:
    unescaped = json.dumps(value, ensure_ascii=False, indent=indent, default=pydantic.BaseModel.model_dump)
    return unescaped.encode("utf-8", "backslashreplace").decode("utf-8")
"""
_ACCEPT = """import json

import pydantic


def _dump_tool_model(model: pydantic.BaseModel) -> object:
    dumped = pydantic.BaseModel.model_dump(model)
    try:
        json.dumps(dumped)
    except TypeError:
        return pydantic.BaseModel.model_dump(model, mode="json")
    return dumped


def _dump_tool_json(value: object, *, indent: int | None = None) -> str:
    unescaped = json.dumps(value, ensure_ascii=False, indent=indent, default=_dump_tool_model)
    return unescaped.encode("utf-8", "backslashreplace").decode("utf-8")
"""
_LAMBDA = """from json import dumps


def encode(value: object) -> str:
    return dumps(value, default=lambda model: model.model_dump())
"""
_JSON_MODE = """from json import dumps


def encode(value: object) -> str:
    return dumps(value, default=lambda model: model.model_dump(mode="json"))
"""
_REQUEST = """import httpx
from pydantic import BaseModel


class Order(BaseModel):
    order_id: str


async def send(client: httpx.AsyncClient, order: Order) -> httpx.Response:
    return await client.post("/orders", json=order.model_dump())
"""
_JSON_REQUEST = _REQUEST.replace("model_dump()", 'model_dump(mode="json")')


@final
class NoModelDumpJsonDefault(Rule):
    id = "no-model-dump-json-default"
    code = "SARJ762"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A JSON encoder receives a Pydantic model dumped in Python mode.",
        rationale=(
            "`model_dump()` defaults to Python mode, so a nested `datetime`, `UUID`, `Decimal` or enum comes back "
            "as that object and `json.dumps` raises `TypeError` on it. The encoder works only while no model "
            "carries such a field. Adding one passes the type checker and fails at run time. The same happens to a dump "
            "passed to `JSONResponse` or to an HTTP client's `json=` argument, which call `json.dumps` themselves."
        ),
        remediation=(
            'Write `model_dump(mode="json")` where the dump is passed to the encoder. It gives the same JSON for strings, '
            "finite numbers, booleans, string enums and containers of them. Check models with float fields first: JSON mode "
            "writes NaN and infinity as null, where httpx and `JSONResponse` raise an error. Set `allow_inf_nan=False` on a "
            "field that must never be empty. A None mapping key becomes the string None, and a serializer limited to JSON "
            "mode starts to run. "
            'For a `default` callback, use `mode="json"` in the model callback to keep the stdlib encoder and its options. If JSON mode changes '
            "existing output, retry only model dumps the stdlib encoder cannot serialize. Use `pydantic_core.to_json(value)` "
            "or `TypeAdapter(T).dump_json(value)` when Pydantic's output format and input handling fit the caller."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "A dump counts when it is the value given to stdlib `json.dump` or `json.dumps`, the content of a Starlette or FastAPI `JSONResponse`, or the `json=` argument of a method call, directly or inside a literal, a comprehension or a conditional. These are warnings. A dump stored in a variable first is not followed.",
            "A `json.dumps` call with its own `default`, `cls` or unpacked options is not checked for dumps in its value, and neither is a dump with unpacked options or a computed mode. A client with a custom JSON encoder may accept the values.",
            "A plain `json.dumps(model.model_dump())` is left to prefer-model-validate-json, which suggests `model_dump_json()`. That rule skips tests and generated files, so the call is not reported there.",
            "In stdlib `json.dump` and `json.dumps` calls, the `default` keyword must be an attribute named `model_dump`, or a one-parameter lambda that calls `model_dump()` on its parameter without `mode='json'`.",
            "Errors require an import-resolved `pydantic.BaseModel.model_dump` callback. A visibly JSON-safe literal payload, another receiver or a lambda remains advisory.",
            "Payload types and model field serializers are not inferred. There is no automatic fix because JSON mode may change the serialized representation of model fields.",
        ),
        examples={
            "unbound-model-dump-default": RuleExample(
                title="json.dumps encodes models with BaseModel.model_dump",
                outcome=ExampleOutcome.MATCH,
                files={"app/tools.py": _REJECT},
                focus_path="app/tools.py",
                expected_count=1,
                public=True,
            ),
            "json-mode-model-dump-default": RuleExample(
                title="The stdlib encoder retries unsupported model dumps in JSON mode",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tools.py": _ACCEPT},
                focus_path="app/tools.py",
                expected_count=0,
                public=True,
            ),
            "lambda-model-dump-default": RuleExample(
                title="A lambda default calls model_dump in Python mode",
                outcome=ExampleOutcome.MATCH,
                files={"app/encode.py": _LAMBDA},
                focus_path="app/encode.py",
                expected_count=1,
                public=False,
            ),
            "lambda-json-mode-default": RuleExample(
                title="A lambda default dumps in JSON mode",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/encode.py": _JSON_MODE},
                focus_path="app/encode.py",
                expected_count=0,
                public=False,
            ),
            "python-mode-request-body": RuleExample(
                title="A request body is dumped in Python mode",
                outcome=ExampleOutcome.MATCH,
                scenario="request-body",
                files={"app/orders.py": _REQUEST},
                focus_path="app/orders.py",
                expected_count=1,
                public=False,
            ),
            "json-mode-request-body": RuleExample(
                title="A request body is dumped in JSON mode",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="request-body",
                files={"app/orders.py": _JSON_REQUEST},
                focus_path="app/orders.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "model_dump" not in context.source:
            return []
        imports = ImportIndex.from_tree(context.tree)
        return [
            diagnostic
            for call in context.nodes(ast.Call)
            for diagnostic in (
                *self._encoded_dumps(call, context, imports),
                *self._encoder_default(call, context, imports),
            )
        ]

    def _encoded_dumps(self, call: ast.Call, context: PythonFileContext, imports: ImportIndex) -> Iterator[Diagnostic]:
        if (value := _encoded_value(call, imports)) is None:
            return
        for dump in _python_mode_dumps(value):
            if not context.suppressions.is_suppressed(dump.lineno, self.code):
                yield Diagnostic(
                    path=context.path,
                    line=dump.lineno,
                    col=dump.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        "`model_dump()` returns Python objects, so a datetime, UUID or Decimal field makes the JSON "
                        'encoder raise; write `model_dump(mode="json")`.'
                    ),
                )

    def _encoder_default(
        self, call: ast.Call, context: PythonFileContext, imports: ImportIndex
    ) -> Iterator[Diagnostic]:
        if imports.resolved_symbol(call.func, sources=_JSON) not in _ENCODERS:
            return
        default = next((keyword.value for keyword in call.keywords if keyword.arg == "default"), None)
        if (
            default is None
            or not _python_mode_default(default)
            or context.suppressions.is_suppressed(default.lineno, self.code)
        ):
            return
        yield Diagnostic(
            path=context.path,
            line=default.lineno,
            col=default.col_offset + 1,
            code=self.code,
            severity=_severity(call, default, imports, ambiguous_import_names(context)),
            message=(
                "`model_dump()` returns Python objects, so a nested datetime, UUID or Decimal makes this "
                "`json` call raise; serialise with `pydantic_core.to_json` or `TypeAdapter.dump_json`."
            ),
        )


def _encoded_value(call: ast.Call, imports: ImportIndex) -> ast.expr | None:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    if (encoder := imports.resolved_symbol(call.func, sources=_JSON)) in _ENCODERS:
        value = _payload(call)
        if not options.keys().isdisjoint(_ENCODER_OPTIONS) or (
            encoder == "dumps" and _fits_model_dump_json(call, value)
        ):
            return None
        return value
    if imports.resolved_qualified_name(call.func) in _JSON_RESPONSES:
        return call.args[0] if call.args else options.get("content")
    return options.get("json") if _is_method(call.func) else None


def _fits_model_dump_json(call: ast.Call, value: ast.expr | None) -> bool:
    match value:
        case ast.Call(func=ast.Attribute(attr="model_dump"), keywords=options):
            return len(call.args) + len(call.keywords) == 1 and all(option.arg != "mode" for option in options)
        case _:
            return False


def _is_method(function: ast.expr) -> bool:
    return isinstance(function, ast.Attribute) and not function.attr.lstrip("_")[:1].isupper()


def _python_mode_dumps(value: ast.expr) -> Iterator[ast.Call]:
    match value:
        case ast.Call(func=ast.Attribute(attr="model_dump"), keywords=keywords):
            if all(_keeps_python_mode(keyword) for keyword in keywords):
                yield value
        case ast.Dict(values=parts) | ast.List(elts=parts) | ast.Tuple(elts=parts):
            for part in parts:
                yield from _python_mode_dumps(part)
        case ast.ListComp(elt=part) | ast.DictComp(value=part) | ast.Starred(value=part):
            yield from _python_mode_dumps(part)
        case ast.IfExp(body=left, orelse=right) | ast.BinOp(left=left, op=ast.BitOr(), right=right):
            yield from _python_mode_dumps(left)
            yield from _python_mode_dumps(right)
        case _:
            return


def _keeps_python_mode(option: ast.keyword) -> bool:
    match option:
        case ast.keyword(arg=None):
            return False
        case ast.keyword(arg="mode", value=mode):
            return isinstance(mode, ast.Constant) and mode.value == "python"
        case _:
            return True


def _severity(call: ast.Call, default: ast.expr, imports: ImportIndex, ambiguous: frozenset[str]) -> DiagnosticSeverity:
    match default:
        case ast.Attribute(value=receiver) if (
            imports.resolved_qualified_name(receiver) == "pydantic.BaseModel"
            and ambiguous.isdisjoint(("*", root_name(call.func), root_name(receiver)))
            and not _json_literal(_payload(call))
        ):
            return Severity.ERROR
        case _:
            return Severity.WARNING


def _payload(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg == "obj"), None)


def _json_literal(node: ast.expr | None) -> bool:
    match node:
        case ast.Constant(value=None | bool() | int() | float() | str()):
            return True
        case ast.List(elts=elements) | ast.Tuple(elts=elements):
            return all(_json_literal(element) for element in elements)
        case ast.Dict(keys=keys, values=values):
            return all(isinstance(key, ast.Constant) and _json_literal(key) for key in keys) and all(
                _json_literal(value) for value in values
            )
        case _:
            return False


def _python_mode_default(default: ast.expr) -> bool:
    match default:
        case ast.Attribute(attr="model_dump"):
            return True
        case ast.Lambda(
            args=ast.arguments(posonlyargs=[], args=[ast.arg(arg=parameter)], vararg=None, kwonlyargs=[], kwarg=None),
            body=ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="model_dump"), keywords=keywords),
        ):
            return receiver == parameter and not any(keyword.arg == "mode" for keyword in keywords)
        case _:
            return False
