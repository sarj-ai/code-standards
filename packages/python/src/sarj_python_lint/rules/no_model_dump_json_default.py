from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._ast_names import argument_names, assignment_names, root_name, terminal_name
from sarj_python_lint.rules._imports import ImportIndex, ambiguous_import_names


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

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
_JSON_HTTP_OBJECTS = frozenset(
    {
        "httpx.Request",
        "httpx.Response",
        "requests.Request",
    }
)
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_TYPE_ERROR_NAMES = frozenset({"TypeError"})
_RAISES_HELPERS = frozenset({"raises", "assertRaises"})
_LEAF_NODES = (ast.Load, ast.Store, ast.Del, ast.Constant, ast.Name, ast.arg, ast.alias)
_GUARD_CONTAINERS = (ast.Try, ast.TryStar, ast.With, ast.AsyncWith)


@dataclass(frozen=True, slots=True)
class _Location:
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class _ChildVisit:
    node: ast.AST
    guarded: bool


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
_LOCAL_VAR = """import json
from pydantic import BaseModel


class Order(BaseModel):
    order_id: str


def encode_orders(orders: list[Order]) -> str:
    payload = [order.model_dump() for order in orders]
    return json.dumps(payload)
"""
_JSON_LOCAL_VAR = _LOCAL_VAR.replace("model_dump()", 'model_dump(mode="json")')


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
            "A dump counts when it is the value given to stdlib `json.dump` or `json.dumps`, the content of a Starlette or FastAPI `JSONResponse`, or the `json=` argument of a method call or `httpx.Request`/`httpx.Response`/`requests.Request`, directly, inside a literal, comprehension or conditional, or through a single-assigned local variable (including dict subscript writes to that variable) in the same function. These are warnings. Reassigned locals, cross-function helpers and closure captures are not followed.",
            "An encoder call inside a `try` block that catches `TypeError`, or a `raises(TypeError)` / `assertRaises(TypeError)` block, is skipped so explicit Python-mode fallback probes and failure tests are not reported.",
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
            "local-variable-dump": RuleExample(
                title="A local variable holds a Python-mode dump passed to json.dumps",
                outcome=ExampleOutcome.MATCH,
                scenario="local-variable",
                files={"app/orders.py": _LOCAL_VAR},
                focus_path="app/orders.py",
                expected_count=1,
                public=False,
            ),
            "local-variable-json-dump": RuleExample(
                title="A local variable holds a JSON-mode dump passed to json.dumps",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="local-variable",
                files={"app/orders.py": _JSON_LOCAL_VAR},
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
        diagnostics: list[Diagnostic] = []
        encoder_values: dict[int, ast.expr] = {}
        for call in context.nodes(ast.Call):
            diagnostics.extend(self._encoder_default(call, context, imports))
            if (value := _encoded_value(call, imports)) is not None:
                encoder_values[id(call)] = value
        if not encoder_values:
            return diagnostics
        reported: set[_Location] = set()
        for scope_info in _collect_scopes(context.tree, encoder_values):
            for call in scope_info.calls:
                diagnostics.extend(
                    self._encoded_dumps(call, encoder_values[id(call)], context, scope_info, reported),
                )
        return diagnostics

    def _encoded_dumps(
        self,
        call: ast.Call,
        value: ast.expr,
        context: PythonFileContext,
        scope_info: _ScopeInfo,
        reported: set[_Location],
    ) -> Iterator[Diagnostic]:
        if id(call) in scope_info.type_error_guarded:
            return
        for dump in _python_mode_dumps(value, scope_info, call.lineno, set()):
            location = _Location(dump.lineno, dump.col_offset)
            if (
                location in reported
                or context.suppressions.is_suppressed(dump.lineno, self.code)
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            reported.add(location)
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


@dataclass(frozen=True, slots=True)
class _ScopeInfo:
    calls: tuple[ast.Call, ...]
    locals_by_name: Mapping[str, ast.expr]
    subscript_writes: Mapping[str, tuple[ast.expr, ...]]
    type_error_guarded: frozenset[int]


type _ScopeNode = ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda


def _collect_scopes(tree: ast.Module, encoder_values: Mapping[int, ast.expr]) -> Iterator[_ScopeInfo]:
    pending: list[_ScopeNode] = [tree]
    while pending:
        yield _analyze_scope(pending.pop(), pending, encoder_values)


def _analyze_scope(
    scope: _ScopeNode,
    nested_scopes: list[_ScopeNode],
    encoder_values: Mapping[int, ast.expr],
) -> _ScopeInfo:
    track_locals = isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef))
    parameters = argument_names(scope.args) if track_locals else frozenset[str]()
    calls: list[ast.Call] = []
    assign_counts: Counter[str] = Counter()
    assigned_values: dict[str, ast.expr] = {}
    subscript_writes: dict[str, list[ast.expr]] = {}
    guarded: set[int] = set()

    def visit(node: ast.AST, *, in_type_error_try: bool) -> None:
        if isinstance(node, _LEAF_NODES):
            return
        if node is not scope and isinstance(node, _SCOPES):
            _queue_nested_scope(node, nested_scopes, track_locals=track_locals, assign_counts=assign_counts)
            for outer_expr in _outer_scope_expressions(node):
                visit(outer_expr, in_type_error_try=in_type_error_try)
            return

        if isinstance(node, ast.Call) and id(node) in encoder_values:
            calls.append(node)
            if in_type_error_try:
                guarded.add(id(node))

        if track_locals:
            _record_binding(node, assign_counts, assigned_values, subscript_writes)

        if isinstance(node, _GUARD_CONTAINERS):
            for child in _guarded_children(node, in_type_error_try=in_type_error_try):
                visit(child.node, in_type_error_try=child.guarded)
            return

        for child in child_nodes(node):
            visit(child, in_type_error_try=in_type_error_try)

    roots: tuple[ast.AST, ...] = (scope.body,) if isinstance(scope, ast.Lambda) else tuple(scope.body)
    for root in roots:
        visit(root, in_type_error_try=False)

    locals_by_name = {
        name: value for name, value in assigned_values.items() if assign_counts[name] == 1 and name not in parameters
    }
    tracked_writes = {name: tuple(writes) for name, writes in subscript_writes.items() if name in locals_by_name}
    return _ScopeInfo(
        calls=tuple(calls),
        locals_by_name=locals_by_name,
        subscript_writes=tracked_writes,
        type_error_guarded=frozenset(guarded),
    )


def _queue_nested_scope(
    node: _ScopeNode,
    nested_scopes: list[_ScopeNode],
    *,
    track_locals: bool,
    assign_counts: Counter[str],
) -> None:
    nested_scopes.append(node)
    if track_locals and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        assign_counts[node.name] += 2


def _outer_scope_expressions(node: _ScopeNode) -> Iterator[ast.expr]:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            yield from node.decorator_list
            yield from node.args.defaults
            yield from (default for default in node.args.kw_defaults if default is not None)
        case ast.ClassDef():
            yield from node.decorator_list
            yield from node.bases
            yield from (keyword.value for keyword in node.keywords)
        case _:
            return


def _record_binding(
    node: ast.AST,
    assign_counts: Counter[str],
    assigned_values: dict[str, ast.expr],
    subscript_writes: dict[str, list[ast.expr]],
) -> None:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            assign_counts[name] += 1
            assigned_values[name] = value
        case ast.Assign(targets=[ast.Subscript(value=ast.Name(id=name))], value=value):
            subscript_writes.setdefault(name, []).append(value)
        case ast.Assign(targets=targets):
            for target in targets:
                _count_target_names(target, assign_counts)
        case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
            assign_counts[name] += 1
            assigned_values[name] = value
        case ast.AnnAssign(target=target):
            _count_target_names(target, assign_counts)
        case ast.AugAssign(target=target) | ast.For(target=target) | ast.AsyncFor(target=target):
            _count_target_names(target, assign_counts, weight=2)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    _count_target_names(item.optional_vars, assign_counts, weight=2)
        case ast.Delete(targets=targets):
            for target in targets:
                _count_target_names(target, assign_counts, weight=2)
        case (
            ast.NamedExpr(target=ast.Name(id=name))
            | ast.ExceptHandler(name=str() as name)
            | ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
        ):
            assign_counts[name] += 2
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            for name in names:
                assign_counts[name] += 2
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            for alias in aliases:
                assign_counts[alias.asname or alias.name.split(".", 1)[0]] += 2
        case _:
            return


def _count_target_names(target: ast.AST, assign_counts: Counter[str], *, weight: int = 1) -> None:
    for name in assignment_names(target):
        assign_counts[name] += weight


def _guarded_children(node: ast.AST, *, in_type_error_try: bool) -> Iterator[_ChildVisit]:
    match node:
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            catches_type_error = in_type_error_try or any(_catches_type_error(handler) for handler in handlers)
            for stmt in body:
                yield _ChildVisit(stmt, guarded=catches_type_error)
            for child in (*handlers, *orelse, *finalbody):
                yield _ChildVisit(child, guarded=in_type_error_try)
        case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body) if _raises_type_error(items):
            for item in items:
                yield _ChildVisit(item, guarded=in_type_error_try)
            for stmt in body:
                yield _ChildVisit(stmt, guarded=True)
        case _:
            for child in child_nodes(node):
                yield _ChildVisit(child, guarded=in_type_error_try)


def _catches_type_error(handler: ast.ExceptHandler) -> bool:
    return _is_type_error_expr(handler.type)


def _raises_type_error(items: Sequence[ast.withitem]) -> bool:
    for item in items:
        match item.context_expr:
            case ast.Call(func=func, args=[first, *_]) if terminal_name(func) in _RAISES_HELPERS:
                if _is_type_error_expr(first):
                    return True
            case _:
                pass
    return False


def _is_type_error_expr(expr: ast.expr | None) -> bool:
    match expr:
        case ast.Tuple(elts=elements):
            return any(terminal_name(element) in _TYPE_ERROR_NAMES for element in elements)
        case ast.expr():
            return terminal_name(expr) in _TYPE_ERROR_NAMES
        case None:
            return False


def _encoded_value(call: ast.Call, imports: ImportIndex) -> ast.expr | None:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    if (encoder := imports.resolved_symbol(call.func, sources=_JSON)) in _ENCODERS:
        value = _payload(call)
        if not options.keys().isdisjoint(_ENCODER_OPTIONS) or (
            encoder == "dumps" and _fits_model_dump_json(call, value)
        ):
            return None
        return value
    qualified = imports.resolved_qualified_name(call.func)
    if qualified in _JSON_RESPONSES:
        return call.args[0] if call.args else options.get("content")
    if qualified in _JSON_HTTP_OBJECTS:
        return options.get("json")
    return options.get("json") if _is_method(call.func) else None


def _fits_model_dump_json(call: ast.Call, value: ast.expr | None) -> bool:
    match value:
        case ast.Call(func=ast.Attribute(attr="model_dump"), keywords=options):
            return len(call.args) + len(call.keywords) == 1 and all(option.arg != "mode" for option in options)
        case _:
            return False


def _is_method(function: ast.expr) -> bool:
    return isinstance(function, ast.Attribute) and not function.attr.lstrip("_")[:1].isupper()


def _python_mode_dumps(
    value: ast.expr,
    scope_info: _ScopeInfo,
    before_line: int,
    seen: set[str],
) -> Iterator[ast.Call]:
    match value:
        case ast.Call(func=ast.Attribute(attr="model_dump"), keywords=keywords):
            if all(_keeps_python_mode(keyword) for keyword in keywords):
                yield value
        case ast.Name(id=name):
            yield from _local_variable_dumps(name, scope_info, before_line, seen)
        case ast.Dict(values=parts) | ast.List(elts=parts) | ast.Tuple(elts=parts):
            yield from _iter_part_dumps(parts, scope_info, before_line, seen)
        case ast.ListComp(elt=part) | ast.DictComp(value=part) | ast.Starred(value=part):
            yield from _python_mode_dumps(part, scope_info, before_line, seen)
        case ast.IfExp(body=left, orelse=right) | ast.BinOp(left=left, op=ast.BitOr(), right=right):
            yield from _python_mode_dumps(left, scope_info, before_line, seen)
            yield from _python_mode_dumps(right, scope_info, before_line, seen)
        case _:
            return


def _local_variable_dumps(
    name: str,
    scope_info: _ScopeInfo,
    before_line: int,
    seen: set[str],
) -> Iterator[ast.Call]:
    assigned = scope_info.locals_by_name.get(name)
    if assigned is None or name in seen or assigned.lineno > before_line:
        return
    seen.add(name)
    try:
        yield from _python_mode_dumps(assigned, scope_info, assigned.lineno, seen)
        for write in scope_info.subscript_writes.get(name, ()):
            if write.lineno <= before_line:
                yield from _python_mode_dumps(write, scope_info, write.lineno, seen)
    finally:
        seen.remove(name)


def _iter_part_dumps(
    parts: Sequence[ast.expr | None],
    scope_info: _ScopeInfo,
    before_line: int,
    seen: set[str],
) -> Iterator[ast.Call]:
    for part in parts:
        if part is not None:
            yield from _python_mode_dumps(part, scope_info, before_line, seen)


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
