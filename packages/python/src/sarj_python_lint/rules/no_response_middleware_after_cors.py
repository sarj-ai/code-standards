import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as ast_children, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_name, root_name, unqualified_name
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef


_CORS_MIDDLEWARES: Final = frozenset(
    {
        "fastapi.middleware.cors.CORSMiddleware",
        "starlette.middleware.cors.CORSMiddleware",
    }
)
_BUILTIN_SHORT_CIRCUIT_MIDDLEWARES: Final = frozenset(
    {
        "fastapi.middleware.httpsredirect.HTTPSRedirectMiddleware",
        "fastapi.middleware.trustedhost.TrustedHostMiddleware",
        "starlette.middleware.httpsredirect.HTTPSRedirectMiddleware",
        "starlette.middleware.trustedhost.TrustedHostMiddleware",
    }
)
_APP_CONSTRUCTORS: Final = frozenset(
    {
        "fastapi.FastAPI",
        "fastapi.applications.FastAPI",
        "starlette.applications.Starlette",
    }
)
_MIDDLEWARE_WRAPPERS: Final = frozenset(
    {
        "fastapi.middleware.Middleware",
        "starlette.middleware.Middleware",
    }
)
_DEFAULT_APP_ATTRS: Final = frozenset({"app", "_app"})
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_MAX_RESOLVE_HOPS: Final = 4
_INIT_MIN_PARAMS: Final = 2
_ASGI_CALL_MIN_PARAMS: Final = 4
_ASGI_CALL_ARG_COUNT: Final = 3
_MESSAGE: Final = (
    "Response-returning middleware {name} runs outside CORSMiddleware; register it before CORSMiddleware "
    "(or after it in middleware=[...]) so rejected cross-origin requests keep CORS headers."
)


@dataclass(frozen=True, slots=True)
class _MiddlewareEntry:
    call: ast.Call
    target: ast.expr


@dataclass(frozen=True, slots=True)
class _ResolvedClass:
    unit: SourceUnit
    class_def: ast.ClassDef
    symbol: SymbolRef


@dataclass(frozen=True, slots=True)
class _Assignment:
    names: tuple[str, ...]
    value: ast.expr


@dataclass(frozen=True, slots=True)
class _HandlerFlow:
    assignments: tuple[_Assignment, ...]
    returns: tuple[ast.Return, ...]


@dataclass(slots=True)
class _AsgiState:
    self_name: str
    app_attrs: frozenset[str]
    app_aliases: set[str]
    start_msg_vars: set[str]


@final
class NoResponseMiddlewareAfterCors(ProjectRule):
    id = "no-response-middleware-after-cors"
    code = "SARJ888"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Register response-returning middleware before CORSMiddleware so rejected cross-origin requests keep CORS headers.",
        rationale=(
            "Starlette and FastAPI wrap middleware in last-added-first-run order for add_middleware and "
            "@app.middleware('http'), and first-listed-first-run order for middleware=[...]. A middleware that "
            "short-circuits with an HTTP response outside CORSMiddleware answers before CORSMiddleware can add "
            "Access-Control-Allow-Origin headers, turning 401, 403, or 503 rejections into opaque CORS errors in "
            "browsers and risking blocked preflight requests."
        ),
        remediation=(
            "Register gate, auth, rate-limit, body-limit, and availability middlewares before add_middleware(CORSMiddleware, ...) "
            "so CORSMiddleware wraps their responses. Keep only pass-through observability, logging, compression, or "
            "header-decorating middlewares outside CORSMiddleware."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Inspects add_middleware(...), @app.middleware('http'), and FastAPI/Starlette(middleware=[...]) in the same scope.",
            "Resolves middleware classes defined in the same file or imported from project modules, plus Starlette's TrustedHostMiddleware and HTTPSRedirectMiddleware; third-party middleware classes are not inspected.",
            "Does not trace middleware added inside helper functions called after CORSMiddleware.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "auth-after-cors": RuleExample(
                title="Auth gate added after CORSMiddleware",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/main.py": (
                        "from fastapi import FastAPI, Request\n"
                        "from fastapi.middleware.cors import CORSMiddleware\n"
                        "from fastapi.responses import JSONResponse\n\n"
                        "app = FastAPI()\n"
                        'app.add_middleware(CORSMiddleware, allow_origins=["https://app.example"])\n\n'
                        '@app.middleware("http")\n'
                        "async def gate(request: Request, call_next):\n"
                        '    if not request.headers.get("x-api-key"):\n'
                        '        return JSONResponse(status_code=403, content={"detail": "Forbidden"})\n'
                        "    return await call_next(request)\n"
                    )
                },
                focus_path="app/main.py",
                expected_count=1,
                public=True,
            ),
            "auth-before-cors": RuleExample(
                title="Auth gate wrapped by CORSMiddleware",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/main.py": (
                        "from fastapi import FastAPI, Request\n"
                        "from fastapi.middleware.cors import CORSMiddleware\n"
                        "from fastapi.responses import JSONResponse\n\n"
                        "app = FastAPI()\n\n"
                        '@app.middleware("http")\n'
                        "async def gate(request: Request, call_next):\n"
                        '    if not request.headers.get("x-api-key"):\n'
                        '        return JSONResponse(status_code=403, content={"detail": "Forbidden"})\n'
                        "    return await call_next(request)\n\n"
                        'app.add_middleware(CORSMiddleware, allow_origins=["https://app.example"])\n'
                    )
                },
                focus_path="app/main.py",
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
            or is_test_support_path(context.path)
            or "cors" not in context.symbol_source.lower()
        ):
            return []
        shadowed = ambiguous_import_names(context)
        if "*" in shadowed:
            return []

        diagnostics: list[Diagnostic] = []
        _CorsOrderChecker(context, shadowed, diagnostics).check_module(context.tree)
        return diagnostics


class _CorsOrderChecker:
    def __init__(
        self,
        context: PythonFileContext,
        shadowed: frozenset[str],
        diagnostics: list[Diagnostic],
    ) -> None:
        self._context = context
        self._shadowed = shadowed
        self._diagnostics = diagnostics
        self._local_classes = _top_level_classes(context.tree)
        self._class_cache: dict[str, bool] = {}

    def check_module(self, tree: ast.Module) -> None:
        self._walk_block(tree.body, frozenset())
        self._check_declarative_middleware(tree)

    def _check_declarative_middleware(self, tree: ast.Module) -> None:
        for call in walk_ast(tree):
            if not isinstance(call, ast.Call) or not self._names_one_of(call.func, _APP_CONSTRUCTORS):
                continue
            self._check_declarative_call(call)

    def _check_declarative_call(self, call: ast.Call) -> None:
        mw_arg = next((kw.value for kw in call.keywords if kw.arg == "middleware"), None)
        if not isinstance(mw_arg, (ast.List, ast.Tuple)):
            return
        entries = self._middleware_entries(mw_arg.elts)
        cors_indices = [i for i, entry in enumerate(entries) if self._is_cors(entry.target)]
        if not cors_indices:
            return
        for entry in entries[: cors_indices[-1]]:
            if not self._is_cors(entry.target) and self._class_expr_short_circuits(entry.target):
                self._report(entry.call, unqualified_name(entry.target) or "middleware")

    def _middleware_entries(self, elements: Sequence[ast.expr]) -> list[_MiddlewareEntry]:
        entries: list[_MiddlewareEntry] = []
        for elt in elements:
            if not isinstance(elt, ast.Call) or not self._names_one_of(elt.func, _MIDDLEWARE_WRAPPERS):
                continue
            if (target := _middleware_class_arg(elt)) is not None:
                entries.append(_MiddlewareEntry(call=elt, target=target))
        return entries

    def _walk_block(self, statements: Sequence[ast.stmt], cors_seen: Collection[str]) -> set[str]:
        active = set(cors_seen)
        for stmt in statements:
            active = self._visit_statement(stmt, active)
        return active

    def _visit_statement(self, stmt: ast.stmt, active: set[str]) -> set[str]:
        match stmt:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                self._check_function_decorators(stmt, active)
                self._walk_block(stmt.body, frozenset())
                return active
            case ast.ClassDef():
                for member in stmt.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self._walk_block(member.body, frozenset())
                return active
            case ast.Assign():
                self._clear_reassigned_targets(stmt.targets, active)
                return active
            case ast.AnnAssign():
                if stmt.value is not None:
                    self._clear_reassigned_targets((stmt.target,), active)
                return active
            case ast.Expr(value=ast.Call() as call):
                self._check_call_statement(call, active)
                return active
            case ast.If(body=body, orelse=orelse):
                return active | self._walk_block(body, active) | self._walk_block(orelse, active)
            case ast.With(body=body) | ast.AsyncWith(body=body):
                return self._walk_block(body, active)
            case (
                ast.For(body=body, orelse=orelse)
                | ast.AsyncFor(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                return active | self._walk_block(body, active) | self._walk_block(orelse, active)
            case (
                ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            ):
                body_seen = self._walk_block(body, active)
                merged = body_seen | self._walk_block(orelse, body_seen)
                for handler in handlers:
                    merged |= self._walk_block(handler.body, active)
                return self._walk_block(finalbody, merged)
            case ast.Match(cases=cases):
                merged = set(active)
                for case in cases:
                    merged |= self._walk_block(case.body, active)
                return merged
            case _:
                return active

    def _clear_reassigned_targets(self, targets: Sequence[ast.expr], active: set[str]) -> None:
        for target in targets:
            if (key := dotted_name(target)) is not None:
                active.discard(key)

    def _check_function_decorators(
        self,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        active: Collection[str],
    ) -> None:
        for decorator in fn.decorator_list:
            receiver = _http_middleware_decorator_receiver(decorator)
            if receiver is not None and receiver in active and _http_handler_short_circuits(fn, call_next_index=1):
                self._report(decorator, fn.name)

    def _check_call_statement(self, call: ast.Call, active: set[str]) -> None:
        if (
            not isinstance(call.func, ast.Attribute)
            or call.func.attr != "add_middleware"
            or (receiver := dotted_name(call.func.value)) is None
            or (target := _middleware_class_arg(call)) is None
        ):
            return
        if self._is_cors(target):
            active.add(receiver)
            return
        if receiver in active and self._class_expr_short_circuits(target):
            self._report(call, unqualified_name(target) or "middleware")

    def _report(self, node: ast.expr, name: str) -> None:
        line = node.lineno
        if self._context.suppressions.is_suppressed(line, NoResponseMiddlewareAfterCors.code):
            return
        self._diagnostics.append(
            Diagnostic(
                path=self._context.path,
                line=line,
                col=node.col_offset + 1,
                code=NoResponseMiddlewareAfterCors.code,
                message=_MESSAGE.format(name=name),
                severity=Severity.WARNING,
            )
        )

    def _is_cors(self, expr: ast.expr) -> bool:
        return self._names_one_of(expr, _CORS_MIDDLEWARES)

    def _names_one_of(self, expr: ast.expr, names: frozenset[str]) -> bool:
        return root_name(expr) not in self._shadowed and self._context.imports.resolved_qualified_name(expr) in names

    def _class_expr_short_circuits(self, expr: ast.expr) -> bool:
        key = ast.dump(expr)
        if (cached := self._class_cache.get(key)) is not None:
            return cached
        result = self._evaluate_class_expr(expr)
        self._class_cache[key] = result
        return result

    def _evaluate_class_expr(self, expr: ast.expr) -> bool:
        if self._names_one_of(expr, _BUILTIN_SHORT_CIRCUIT_MIDDLEWARES):
            return True
        if isinstance(expr, ast.Name) and (local := self._local_classes.get(expr.id)) is not None:
            return self._local_class_short_circuits(local, depth=0)
        return self._project_expr_short_circuits(expr)

    def _local_class_short_circuits(self, class_def: ast.ClassDef, *, depth: int) -> bool:
        if (direct := _direct_class_short_circuits(class_def)) is not None:
            return direct
        if depth >= _MAX_RESOLVE_HOPS:
            return False
        for base in class_def.bases:
            if (
                isinstance(base, ast.Name)
                and (parent := self._local_classes.get(base.id)) is not None
                and parent is not class_def
                and self._local_class_short_circuits(parent, depth=depth + 1)
            ) or self._project_expr_short_circuits(base):
                return True
        return False

    def _project_expr_short_circuits(self, expr: ast.expr) -> bool:
        project = self._context.session.project
        if (
            project is None
            or self._context.tree is None
            or (unit := project.unit_or_source(self._context.path, self._context.source, self._context.tree)) is None
            or (symbol := project.resolve(unit, expr)) is None
            or (resolved := _resolve_class_def(project, symbol)) is None
        ):
            return False
        return _project_class_short_circuits(project, resolved, seen=frozenset({resolved.symbol}), depth=0)


def _direct_class_short_circuits(class_def: ast.ClassDef) -> bool | None:
    methods = {
        member.name: member for member in class_def.body if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    if (dispatch := methods.get("dispatch")) is not None:
        return _http_handler_short_circuits(dispatch, call_next_index=2)
    if (call_method := methods.get("__call__")) is not None:
        return _asgi_call_short_circuits(class_def, call_method)
    return None


def _project_class_short_circuits(
    project: ProjectIndexSet,
    resolved: _ResolvedClass,
    *,
    seen: frozenset[SymbolRef],
    depth: int,
) -> bool:
    if (direct := _direct_class_short_circuits(resolved.class_def)) is not None:
        return direct
    if depth >= _MAX_RESOLVE_HOPS:
        return False
    sibling_classes = _top_level_classes(resolved.unit.tree)
    return any(
        _project_base_short_circuits(project, resolved, sibling_classes, base, seen=seen, depth=depth)
        for base in resolved.class_def.bases
    )


def _project_base_short_circuits(
    project: ProjectIndexSet,
    owner: _ResolvedClass,
    sibling_classes: Mapping[str, ast.ClassDef],
    base: ast.expr,
    *,
    seen: frozenset[SymbolRef],
    depth: int,
) -> bool:
    if (
        isinstance(base, ast.Name)
        and (parent := sibling_classes.get(base.id)) is not None
        and parent is not owner.class_def
        and _project_class_short_circuits(
            project,
            _ResolvedClass(unit=owner.unit, class_def=parent, symbol=owner.symbol),
            seen=seen,
            depth=depth + 1,
        )
    ):
        return True
    if (
        (base_symbol := project.resolve(owner.unit, base)) is None
        or base_symbol in seen
        or (base_resolved := _resolve_class_def(project, base_symbol)) is None
        or base_resolved.symbol in seen
    ):
        return False
    return _project_class_short_circuits(
        project,
        base_resolved,
        seen=seen | {base_resolved.symbol},
        depth=depth + 1,
    )


def _top_level_classes(tree: ast.Module | None) -> dict[str, ast.ClassDef]:
    if tree is None:
        return {}
    return {stmt.name: stmt for stmt in tree.body if isinstance(stmt, ast.ClassDef)}


def _resolve_class_def(project: ProjectIndexSet, symbol: SymbolRef) -> _ResolvedClass | None:
    seen: set[SymbolRef] = set()
    current = symbol
    for _ in range(_MAX_RESOLVE_HOPS):
        if current in seen:
            return None
        seen.add(current)
        if (target_unit := project.source_unit(current.module)) is None or target_unit.tree is None:
            return None
        for stmt in target_unit.tree.body:
            if isinstance(stmt, ast.ClassDef) and stmt.name == current.name:
                return _ResolvedClass(unit=target_unit, class_def=stmt, symbol=current)
        reexport = target_unit.imports.get(current.name)
        if reexport is None or not reexport.name:
            return None
        current = reexport
    return None


def _middleware_class_arg(call: ast.Call) -> ast.expr | None:
    if call.args and not isinstance(call.args[0], ast.Starred):
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == "middleware_class"), None)


def _http_middleware_decorator_receiver(decorator: ast.expr) -> str | None:
    if (
        not isinstance(decorator, ast.Call)
        or not isinstance(decorator.func, ast.Attribute)
        or decorator.func.attr != "middleware"
    ):
        return None
    arg = (
        decorator.args[0]
        if decorator.args
        else next((kw.value for kw in decorator.keywords if kw.arg == "middleware_type"), None)
    )
    if not isinstance(arg, ast.Constant) or arg.value != "http":
        return None
    return dotted_name(decorator.func.value)


def _iter_own_nodes(statements: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(reversed(statements))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, _NESTED_SCOPES):
            stack.extend(reversed(ast_children(node)))


def _expr_references_any(expr: ast.expr, names: Collection[str]) -> bool:
    return any(isinstance(node, ast.Name) and node.id in names for node in _iter_own_expr_nodes(expr))


def _iter_own_expr_nodes(expr: ast.expr) -> Iterator[ast.AST]:
    stack: list[ast.AST] = [expr]
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, ast.Lambda):
            stack.extend(reversed(ast_children(node)))


def _positional_params(args: ast.arguments) -> list[ast.arg]:
    return [*args.posonlyargs, *args.args]


def _http_handler_short_circuits(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    call_next_index: int,
) -> bool:
    params = _positional_params(fn.args)
    if len(params) <= call_next_index:
        return False
    flow = _collect_handler_flow(fn.body)
    derived = _propagate_derived_names(params[call_next_index].arg, flow.assignments)
    return any(ret.value is not None and _return_value_short_circuits(ret.value, derived) for ret in flow.returns)


def _collect_handler_flow(statements: Sequence[ast.stmt]) -> _HandlerFlow:
    assignments: list[_Assignment] = []
    returns: list[ast.Return] = []
    for node in _iter_own_nodes(statements):
        match node:
            case ast.Assign(targets=targets, value=value):
                names = tuple(target.id for target in targets if isinstance(target, ast.Name))
                if names:
                    assignments.append(_Assignment(names=names, value=value))
            case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
                assignments.append(_Assignment(names=(name,), value=value))
            case ast.NamedExpr(target=ast.Name(id=name), value=value):
                assignments.append(_Assignment(names=(name,), value=value))
            case ast.Return() as ret:
                returns.append(ret)
            case _:
                pass
    return _HandlerFlow(assignments=tuple(assignments), returns=tuple(returns))


def _propagate_derived_names(seed: str, assignments: Sequence[_Assignment]) -> set[str]:
    derived: set[str] = {seed}
    changed = True
    while changed:
        changed = False
        for item in assignments:
            if not _expr_references_any(item.value, derived):
                continue
            before = len(derived)
            derived.update(item.names)
            changed = changed or len(derived) > before
    return derived


def _return_value_short_circuits(value: ast.expr, derived: Collection[str]) -> bool:
    if isinstance(value, ast.IfExp):
        return _return_value_short_circuits(value.body, derived) or _return_value_short_circuits(value.orelse, derived)
    return not _expr_references_any(value, derived)


def _asgi_call_short_circuits(
    class_def: ast.ClassDef,
    call_method: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    params = _positional_params(call_method.args)
    if len(params) < _ASGI_CALL_MIN_PARAMS:
        return False
    self_name, scope_name, _, send_name = params[0].arg, params[1].arg, params[2].arg, params[3].arg
    state = _AsgiState(
        self_name=self_name,
        app_attrs=_init_app_attrs(class_def),
        app_aliases=set(),
        start_msg_vars=set(),
    )
    calls: list[ast.Call] = []

    for node in _iter_own_nodes(call_method.body):
        match node:
            case ast.Assign(targets=targets, value=value):
                _record_asgi_binding(targets, value, state)
            case ast.AnnAssign(target=target, value=value) if value is not None:
                _record_asgi_binding((target,), value, state)
            case ast.Call() as call:
                calls.append(call)
            case _:
                pass

    return any(
        _is_direct_asgi_response_call(call, scope_name, state)
        or _is_direct_http_start_send(call, send_name, state.start_msg_vars)
        for call in calls
    )


def _init_app_attrs(class_def: ast.ClassDef) -> frozenset[str]:
    init_fn = next(
        (m for m in class_def.body if isinstance(m, ast.FunctionDef) and m.name == "__init__"),
        None,
    )
    if init_fn is None or len(params := _positional_params(init_fn.args)) < _INIT_MIN_PARAMS:
        return _DEFAULT_APP_ATTRS
    attrs = _collect_assigned_self_attrs(init_fn.body, params[0].arg, params[1].arg)
    return frozenset(attrs) if attrs else _DEFAULT_APP_ATTRS


def _collect_assigned_self_attrs(
    statements: Sequence[ast.stmt],
    self_name: str,
    app_param: str,
) -> set[str]:
    attrs: set[str] = set()
    for node in _iter_own_nodes(statements):
        match node:
            case ast.Assign(targets=targets, value=ast.Name(id=rhs)) if rhs == app_param:
                for target in targets:
                    if attr := _self_attr_name(target, self_name):
                        attrs.add(attr)
            case ast.AnnAssign(target=target, value=ast.Name(id=rhs)) if rhs == app_param:
                if attr := _self_attr_name(target, self_name):
                    attrs.add(attr)
            case _:
                pass
    return attrs


def _self_attr_name(target: ast.AST, self_name: str) -> str:
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == self_name:
        return target.attr
    return ""


def _record_asgi_binding(
    targets: Sequence[ast.expr],
    value: ast.expr,
    state: _AsgiState,
) -> None:
    names = [target.id for target in targets if isinstance(target, ast.Name)]
    if not names:
        return
    if _expr_references_app(value, state):
        state.app_aliases.update(names)
    elif _is_http_response_start_dict(value):
        state.start_msg_vars.update(names)


def _is_direct_asgi_response_call(
    call: ast.Call,
    scope_name: str,
    state: _AsgiState,
) -> bool:
    if (
        len(call.args) != _ASGI_CALL_ARG_COUNT
        or call.keywords
        or not _expr_references_any(call.args[0], {scope_name})
        or _is_super_call_attr(call.func)
        or _expr_references_app(call.func, state)
    ):
        return False
    return not (
        isinstance(call.func, ast.Attribute)
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == state.self_name
    )


def _expr_references_app(expr: ast.expr, state: _AsgiState) -> bool:
    return any(
        _self_attr_name(node, state.self_name) in state.app_attrs
        or (isinstance(node, ast.Name) and node.id in state.app_aliases)
        for node in _iter_own_expr_nodes(expr)
    )


def _is_super_call_attr(expr: ast.expr) -> bool:
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr == "__call__"
        and isinstance(expr.value, ast.Call)
        and isinstance(expr.value.func, ast.Name)
        and expr.value.func.id == "super"
    )


def _is_direct_http_start_send(call: ast.Call, send_name: str, start_msg_vars: Collection[str]) -> bool:
    if not isinstance(call.func, ast.Name) or call.func.id != send_name or len(call.args) != 1:
        return False
    arg = call.args[0]
    return _is_http_response_start_dict(arg) or (isinstance(arg, ast.Name) and arg.id in start_msg_vars)


def _is_http_response_start_dict(expr: ast.expr) -> bool:
    if not isinstance(expr, ast.Dict):
        return False
    return any(
        isinstance(key, ast.Constant)
        and key.value == "type"
        and isinstance(val, ast.Constant)
        and val.value == "http.response.start"
        for key, val in zip(expr.keys, expr.values, strict=True)
    )
