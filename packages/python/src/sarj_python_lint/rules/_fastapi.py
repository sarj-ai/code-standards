from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from functools import cached_property
from http import HTTPStatus
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, NamedTuple

from sarj_python_lint._source import read_python_source
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import unqualified_name as flat_name
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import checkout_root


if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path


HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "trace", "api_route"})
PARAM_MARKERS = frozenset({"Path", "Query", "Header", "Cookie", "Body", "Form", "File", "Depends", "Security"})
SCHEMA_MARKERS = PARAM_MARKERS - {"Depends", "Security"}
INJECTION_TYPES = frozenset({"Request", "Response", "WebSocket", "HTTPConnection", "BackgroundTasks", "SecurityScopes"})
_RESPONSE_DEFAULT_STATUSES = MappingProxyType(
    {
        "Response": HTTPStatus.OK,
        "JSONResponse": HTTPStatus.OK,
        "HTMLResponse": HTTPStatus.OK,
        "PlainTextResponse": HTTPStatus.OK,
        "RedirectResponse": HTTPStatus.TEMPORARY_REDIRECT,
        "StreamingResponse": HTTPStatus.OK,
        "FileResponse": HTTPStatus.OK,
        "ORJSONResponse": HTTPStatus.OK,
        "UJSONResponse": HTTPStatus.OK,
    }
)
RESPONSE_TYPES = frozenset(_RESPONSE_DEFAULT_STATUSES)
_STARLETTE_RESPONSE_TYPES = RESPONSE_TYPES - {"ORJSONResponse", "UJSONResponse"}
_JSON_RESPONSE_TYPES = frozenset({"JSONResponse", "ORJSONResponse", "UJSONResponse"})
NO_BODY_STATUSES = frozenset({204, 205, 304})
_STATUS_MEMBER = re.compile(r"HTTP_(\d{3})_[A-Z0-9_]+")
_DEPENDENCY_MARKERS = frozenset({"Depends", "Security"})
_CONSTRUCTOR_SOURCES = frozenset({"fastapi", "fastapi.applications", "fastapi.routing"})
_MAX_IMPORTED_MODULE_BYTES = 500_000
_PATH_PARAMETER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)(?::[^}]+)?\}")
_MAX_IMPORT_HOPS = 8
_MAX_MODEL_ANCESTRY = 32
_BASE_MODEL = frozenset({"BaseModel"})
_PYDANTIC_MODELS = _BASE_MODEL | {"RootModel"}
_MAX_PATH_ANCESTORS = 32


@dataclass(frozen=True, slots=True)
class ScopedType:
    path: Path
    tree: ast.Module
    node: ast.expr


class ScopedClass(NamedTuple):
    path: Path
    tree: ast.Module
    node: ast.ClassDef


@dataclass(frozen=True, slots=True)
class Route:
    decorator: ast.Call
    receiver: str
    method: str
    path: str | None
    receiver_kind: Literal["FastAPI", "APIRouter"]
    inherited_hidden: bool = False
    inherited_responses: ast.expr | None = None
    inherited_response_class: ast.expr | None = None
    inherited_prefix: ast.expr | None = None
    inherited_dependencies: ast.expr | None = None
    inherited_has_unpack: bool = False

    @property
    def keywords(self) -> dict[str, ast.expr]:
        return {keyword.arg: keyword.value for keyword in self.decorator.keywords if keyword.arg is not None}

    @property
    def has_unpack(self) -> bool:
        return any(keyword.arg is None for keyword in self.decorator.keywords)

    @property
    def is_hidden(self) -> bool:
        if self.inherited_hidden:
            return True
        value = self.keywords.get("include_in_schema")
        return isinstance(value, ast.Constant) and value.value is False


class AnnotatedParts(NamedTuple):
    value: ast.expr
    metadata: tuple[ast.expr, ...]


class ParameterMarker(NamedTuple):
    name: str
    call: ast.Call


class _ReceiverKey(NamedTuple):
    scope: int
    name: str


class _ScopeFrame(NamedTuple):
    node: ast.AST
    scope: int
    class_owner: int | None


class _DecoratorBinding(NamedTuple):
    receiver: str
    method: str


@dataclass(frozen=True, slots=True)
class _ImportedReference:
    module: str
    level: int
    symbol: str


def _binding_name(node: ast.expr) -> str:
    match node:
        case ast.Name():
            return node.id
        case ast.Attribute() if isinstance(node.value, ast.Name) and node.value.id == "self":
            return f"self.{node.attr}"
        case _:
            pass
    return ""


def _binding_targets(node: ast.AST) -> Sequence[ast.expr]:
    match node:
        case ast.Assign(targets=targets) | ast.Delete(targets=targets):
            return targets
        case (
            ast.AnnAssign(target=target)
            | ast.AugAssign(target=target)
            | ast.For(target=target)
            | ast.AsyncFor(target=target)
            | ast.NamedExpr(target=target)
        ):
            return (target,)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            return tuple(item.optional_vars for item in items if item.optional_vars is not None)
        case _:
            return ()


class FastapiIndex:
    def __init__(self, tree: ast.Module, *, path: Path | None = None) -> None:
        self.tree: ast.Module = tree
        self.path: Path | None = path
        self.imports: ImportIndex = ImportIndex.from_tree(tree, module_scope_only=True)
        self._imported_alias_cache: dict[tuple[_ImportedReference, Callable[[tuple[str, ...]], bool]], bool] = {}
        self._imported_module_cache: dict[Path, ast.Module | None] = {}
        self.modules: set[str] = set()
        self.module_symbols: dict[str, str] = {}
        self.http_modules: set[str] = set()
        self.annotation_modules: set[str] = set()
        self.constructors: set[str] = set()
        self.annotated: set[str] = set()
        self.symbols: dict[str, str] = {}
        self.type_aliases: dict[str, ast.expr] = {}
        self.receivers: set[_ReceiverKey] = set()
        self.receiver_origins: dict[_ReceiverKey, _ReceiverKey] = {}
        self.receiver_kinds: dict[_ReceiverKey, Literal["FastAPI", "APIRouter"]] = {}
        self.hidden_receivers: set[_ReceiverKey] = set()
        self.receiver_defaults: dict[_ReceiverKey, dict[str, ast.expr]] = {}
        self.unpacked_receivers: set[_ReceiverKey] = set()
        self.decorators: dict[_ReceiverKey, _DecoratorBinding] = {}
        self.bound_names: set[_ReceiverKey] = set()
        self._node_scopes: dict[int, int] = {}
        self._node_classes: dict[int, int | None] = {}
        self._route_scopes: dict[int, int] = {}
        self._scope_parents: dict[int, int | None] = {0: None}
        self._class_scopes: set[int] = set()
        self._comprehension_scopes: set[int] = set()
        self._index_scopes(tree)
        self._read_imports(tree)
        self._read_aliases(tree)
        self.access_dependencies: dict[str, ast.expr | None] = {
            f"{key.scope}:{key.name}": self.receiver_defaults.get(key, {}).get("dependencies")
            for key in set(self.receiver_origins.values())
        }

    def _index_scopes(self, tree: ast.Module) -> None:
        pending = [_ScopeFrame(tree, 0, None)]
        while pending:
            node, scope, class_owner = pending.pop()
            self._node_scopes[id(node)] = scope
            self._node_classes[id(node)] = class_owner
            match node:
                case ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef():
                    self._index_definition(node, scope, class_owner, pending)
                case ast.Lambda():
                    self._index_lambda(node, scope, class_owner, pending)
                case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                    self._index_comprehension(node, scope, class_owner, pending)
                case _:
                    pending.extend(
                        _ScopeFrame(child, scope, class_owner) for child in reversed(tuple(child_nodes(node)))
                    )

    def _index_definition(
        self,
        node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
        scope: int,
        class_owner: int | None,
        pending: list[_ScopeFrame],
    ) -> None:
        body = set(node.body)
        owner = class_owner
        self._scope_parents[node.lineno] = scope
        if isinstance(node, ast.ClassDef):
            owner = node.lineno
            self._class_scopes.add(node.lineno)
            self._node_classes[id(node)] = owner
        else:
            self._route_scopes[id(node)] = scope
        pending.extend(
            _ScopeFrame(child, node.lineno, owner) if child in body else _ScopeFrame(child, scope, class_owner)
            for child in reversed(tuple(child_nodes(node)))
        )

    def _index_lambda(self, node: ast.Lambda, scope: int, class_owner: int | None, pending: list[_ScopeFrame]) -> None:
        implicit_scope = -id(node)
        self._scope_parents[implicit_scope] = scope
        self._bind_arguments(node.args, implicit_scope)
        pending.extend(
            (_ScopeFrame(node.args, scope, class_owner), _ScopeFrame(node.body, implicit_scope, class_owner))
        )

    def _index_comprehension(
        self,
        node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
        outer_scope: int,
        class_owner: int | None,
        pending: list[_ScopeFrame],
    ) -> None:
        scope = -id(node)
        self._scope_parents[scope] = outer_scope
        self._comprehension_scopes.add(scope)
        for index, generator in enumerate(node.generators):
            self._node_scopes[id(generator)] = scope
            self._node_classes[id(generator)] = class_owner
            self.bound_names.update(_ReceiverKey(scope, name) for name in self._target_names(generator.target))
            pending.extend(
                _ScopeFrame(child, outer_scope if index == 0 and child is generator.iter else scope, class_owner)
                for child in child_nodes(generator)
            )
        pending.extend(
            _ScopeFrame(child, scope, class_owner)
            for child in child_nodes(node)
            if not isinstance(child, ast.comprehension)
        )

    def _read_imports(self, tree: ast.Module) -> None:
        for node in walk_ast(tree):
            if self._node_scopes[id(node)] != 0:
                continue
            match node:
                case ast.Import():
                    self._read_import(node)
                case ast.ImportFrom():
                    self._read_import_from(node)
                case _:
                    pass

    def _read_import(self, node: ast.Import) -> None:
        for alias in node.names:
            local = alias.asname or alias.name.split(".")[0]
            if alias.name == "fastapi" or alias.name.startswith(("fastapi.", "starlette.")):
                self.modules.add(local)
                self.module_symbols[local] = alias.name.rsplit(".", 1)[-1]
            if alias.name in {"typing", "typing_extensions"}:
                self.annotation_modules.add(local)
            if alias.name == "http":
                self.http_modules.add(local)

    def _read_import_from(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        if module in {"typing", "typing_extensions"}:
            self._read_annotated_import(node)
            return
        if module == "http":
            for alias in node.names:
                if alias.name == "HTTPStatus":
                    self.symbols[alias.asname or alias.name] = "HTTPStatus"
            return
        if module != "fastapi" and not module.startswith(("fastapi.", "starlette.")):
            return
        for alias in node.names:
            local = alias.asname or alias.name
            self.symbols[local] = alias.name
            if alias.name in {"FastAPI", "APIRouter"}:
                self.constructors.add(local)

    def _read_annotated_import(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == "Annotated":
                self.annotated.add(alias.asname or alias.name)

    def _read_aliases(self, tree: ast.Module) -> None:
        assignments: list[tuple[int, str, ast.expr]] = []
        for node in walk_ast(tree):
            self._read_bound_names(node)
            assignment = self._alias_assignment(node)
            if assignment is not None:
                assignments.append(assignment)
        changed = True
        counts = Counter(_ReceiverKey(scope, name) for scope, name, _value in assignments)
        self.bound_names.update(counts)
        while changed:
            changed = False
            for scope, name, value in assignments:
                key = _ReceiverKey(scope, name)
                if counts[key] != 1:
                    continue
                if key in self.receivers or key in self.decorators:
                    continue
                if self._resolve_alias(key, value):
                    changed = True

    def _read_bound_names(self, node: ast.AST) -> None:
        if targets := _binding_targets(node):
            self.bound_names.update(
                _ReceiverKey(self._binding_scope(node), name)
                for target in targets
                for name in self._target_names(target)
            )
            return
        match node:
            case ast.MatchAs() | ast.MatchStar() if node.name is not None:
                self.bound_names.add(_ReceiverKey(self._node_scopes[id(node)], node.name))
            case ast.MatchMapping() if node.rest is not None:
                self.bound_names.add(_ReceiverKey(self._node_scopes[id(node)], node.rest))
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                self._bind_function_names(node)
            case ast.ClassDef():
                self.bound_names.add(_ReceiverKey(self._node_scopes[id(node)], node.name))
            case ast.Import() | ast.ImportFrom():
                self.bound_names.update(
                    _ReceiverKey(self._node_scopes[id(node)], alias.asname or alias.name.split(".")[0])
                    for alias in node.names
                )
            case ast.ExceptHandler() if node.name is not None:
                self.bound_names.add(_ReceiverKey(self._node_scopes[id(node)], node.name))
            case _:
                pass

    def _binding_scope(self, node: ast.AST) -> int:
        scope = self._node_scopes[id(node)]
        if isinstance(node, ast.NamedExpr):
            while scope in self._comprehension_scopes:
                parent = self._scope_parents[scope]
                if parent is None:
                    break
                scope = parent
        return scope

    def _bind_function_names(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.bound_names.add(_ReceiverKey(self._node_scopes[id(node)], node.name))
        self._bind_arguments(node.args, node.lineno)

    def _bind_arguments(self, arguments: ast.arguments, scope: int) -> None:
        names = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        if arguments.vararg is not None:
            names.append(arguments.vararg)
        if arguments.kwarg is not None:
            names.append(arguments.kwarg)
        self.bound_names.update(_ReceiverKey(scope, argument.arg) for argument in names)

    def _alias_assignment(self, node: ast.AST) -> tuple[int, str, ast.expr] | None:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = _binding_name(node.targets[0])
            if name:
                return self._assignment_scope(node, name), name, node.value
        else:
            match node:
                case ast.AnnAssign() if node.value is not None:
                    name = _binding_name(node.target)
                    if name:
                        return self._assignment_scope(node, name), name, node.value
                case ast.TypeAlias():
                    return self._node_scopes[id(node)], node.name.id, node.value
                case _:
                    pass
        return None

    def _resolve_alias(self, key: _ReceiverKey, value: ast.expr) -> bool:
        source = self._receiver_key(key.scope, _binding_name(value))
        constructor_kind = self.constructor_kind(value)
        if constructor_kind is not None:
            self._register_constructor(key, value, constructor_kind)
            return True
        if source is not None:
            self.receivers.add(key)
            self.receiver_origins[key] = self.receiver_origins[source]
            self.receiver_kinds[key] = self.receiver_kinds[source]
            if source in self.hidden_receivers:
                self.hidden_receivers.add(key)
            return True
        if isinstance(value, ast.Attribute) and value.attr in HTTP_METHODS:
            receiver = _binding_name(value.value)
            if self._receiver_key(key.scope, receiver) is not None:
                self.decorators[key] = _DecoratorBinding(receiver, value.attr)
                return True
        if self._is_annotated(value) or (isinstance(value, ast.Name) and value.id in self.type_aliases):
            self.type_aliases[key.name] = value
        return False

    def _register_constructor(self, key: _ReceiverKey, value: ast.expr, kind: Literal["FastAPI", "APIRouter"]) -> None:
        self.receivers.add(key)
        self.receiver_origins[key] = key
        self.receiver_kinds[key] = kind
        if isinstance(value, ast.Call):
            self.receiver_defaults[key] = {
                keyword.arg: keyword.value
                for keyword in value.keywords
                if keyword.arg in {"responses", "default_response_class", "prefix", "dependencies"}
            }
            if any(keyword.arg is None for keyword in value.keywords):
                self.unpacked_receivers.add(key)
        if self._constructor_is_hidden(value):
            self.hidden_receivers.add(key)

    def _target_names(self, node: ast.expr) -> tuple[str, ...]:
        match node:
            case ast.Name(id=name):
                return (name,)
            case ast.Starred(value=value):
                return self._target_names(value)
            case ast.Tuple(elts=items) | ast.List(elts=items):
                return tuple(name for item in items for name in self._target_names(item))
            case _:
                return ()

    def _assignment_scope(self, node: ast.Assign | ast.AnnAssign, name: str) -> int:
        if name.startswith("self."):
            return self._node_classes[id(node)] or self._node_scopes[id(node)]
        return self._node_scopes[id(node)]

    def _receiver_key(self, scope: int, name: str) -> _ReceiverKey | None:
        if not name:
            return None
        current: int | None = scope
        while current is not None:
            binding = _ReceiverKey(current, name)
            if binding in self.receivers:
                return binding
            if binding in self.bound_names:
                return None
            current = self._scope_parents[current]
        return None

    def _constructor_is_hidden(self, node: ast.expr) -> bool:
        if not self._is_constructor_call(node) or not isinstance(node, ast.Call):
            return False
        value = next((keyword.value for keyword in node.keywords if keyword.arg == "include_in_schema"), None)
        return isinstance(value, ast.Constant) and value.value is False

    def _is_constructor_call(self, node: ast.expr) -> bool:
        return self.constructor_kind(node) is not None

    def constructor_kind(self, node: ast.expr) -> Literal["FastAPI", "APIRouter"] | None:
        if not isinstance(node, ast.Call):
            return None
        root = self._root_name(node.func) if isinstance(node.func, ast.Attribute) else flat_name(node.func)
        local_scope = self._node_scopes.get(id(node), 0)
        scope: int | None = local_scope
        while scope is not None and scope != 0:
            if (scope == local_scope or scope not in self._class_scopes) and _ReceiverKey(
                scope, root
            ) in self.bound_names:
                return None
            scope = self._scope_parents[scope]
        canonical = self.imports.resolved_symbol(node.func, sources=_CONSTRUCTOR_SOURCES)
        if canonical == "FastAPI":
            return "FastAPI"
        if canonical == "APIRouter":
            return "APIRouter"
        return None

    def routes(self, function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Call) -> tuple[Route, ...]:
        if isinstance(function, ast.Call):
            return self._registered_routes(function)
        routes: list[Route] = []
        scope = self._route_scopes.get(id(function), 0)
        for decorator in function.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            routes.extend(self._decorator_routes(function, scope, decorator))
        return tuple(routes)

    def receiver_identity(self, expression: ast.expr) -> str | None:
        key = self._receiver_key(self._node_scopes.get(id(expression), 0), _binding_name(expression))
        if key is None:
            return None
        origin = self.receiver_origins[key]
        return f"{origin.scope}:{origin.name}"

    def _decorator_routes(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef, scope: int, decorator: ast.Call
    ) -> tuple[Route, ...]:
        method = ""
        receiver = ""
        receiver_key = None
        if isinstance(decorator.func, ast.Attribute):
            receiver = _binding_name(decorator.func.value)
            lookup_scope = self._node_classes[id(function)] if receiver.startswith("self.") else scope
            receiver_key = self._receiver_key(lookup_scope or scope, receiver)
            if receiver_key is not None:
                method = decorator.func.attr
        elif isinstance(decorator.func, ast.Name) and (resolved := self._decorator(scope, decorator.func.id)):
            receiver = resolved.receiver
            method = resolved.method
            receiver_key = self._receiver_key(scope, receiver)
        if method not in HTTP_METHODS or receiver_key is None:
            return ()
        return self._receiver_routes(
            receiver_key, decorator, self._route_methods(decorator) if method == "api_route" else (method,)
        )

    def _registered_routes(self, call: ast.Call) -> tuple[Route, ...]:
        if not isinstance(call.func, ast.Attribute) or call.func.attr != "add_api_route":
            return ()
        receiver = _binding_name(call.func.value)
        scope = self._node_scopes.get(id(call), 0)
        if receiver.startswith("self."):
            scope = self._node_classes.get(id(call)) or scope
        receiver_key = self._receiver_key(scope, receiver)
        return () if receiver_key is None else self._receiver_routes(receiver_key, call, self._route_methods(call))

    def _receiver_routes(
        self, receiver_key: _ReceiverKey, registration: ast.Call, route_methods: tuple[str, ...]
    ) -> tuple[Route, ...]:
        path = route_path(registration)
        origin = self.receiver_origins[receiver_key]
        defaults = self.receiver_defaults.get(origin, {})
        return tuple(
            Route(
                decorator=registration,
                receiver=f"{origin.scope}:{origin.name}",
                method=route_method,
                path=path,
                receiver_kind=self.receiver_kinds[receiver_key],
                inherited_hidden=receiver_key in self.hidden_receivers,
                inherited_responses=defaults.get("responses"),
                inherited_response_class=defaults.get("default_response_class"),
                inherited_prefix=defaults.get("prefix"),
                inherited_dependencies=defaults.get("dependencies"),
                inherited_has_unpack=origin in self.unpacked_receivers,
            )
            for route_method in route_methods
        )

    def _decorator(self, scope: int, name: str) -> _DecoratorBinding | None:
        current: int | None = scope
        while current is not None:
            binding = _ReceiverKey(current, name)
            if binding in self.decorators:
                return self.decorators[binding]
            if binding in self.bound_names:
                return None
            current = self._scope_parents[current]
        return None

    @staticmethod
    def _route_methods(decorator: ast.Call) -> tuple[str, ...]:
        value = next((keyword.value for keyword in decorator.keywords if keyword.arg == "methods"), None)
        if value is None:
            return ("get",)
        if not isinstance(value, (ast.List, ast.Tuple, ast.Set)):
            return ("*",)
        methods = {
            method
            for item in value.elts
            if isinstance(item, ast.Constant)
            and isinstance(item.value, str)
            and (method := item.value.lower()) in HTTP_METHODS - {"api_route"}
        }
        return tuple(sorted(methods)) or ("*",)

    def canonical(self, node: ast.expr) -> str:
        match node:
            case ast.Name(id=name) if name in self.modules:
                return self.module_symbols[name]
            case ast.Name(id=name):
                return self.symbols.get(name, "")
            case ast.Attribute(attr=attribute) if (
                self._root_name(node) in self.modules or self._root_name(node) in self.http_modules
            ):
                return attribute
            case _:
                return ""

    def status_code(self, node: ast.expr | None) -> int | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return node.value
        if not isinstance(node, (ast.Name, ast.Attribute)) or self._is_shadowed_in_enclosing_scope(node):
            return None
        qualified = self.imports.resolved_qualified_name(node) or ""
        module, _, member = qualified.rpartition(".")
        if (
            module == "starlette.status"
            and module not in self._unstable_native_providers
            and (match := _STATUS_MEMBER.fullmatch(member))
        ):
            return int(match.group(1))
        if not isinstance(node, ast.Attribute):
            return None
        owner = self._status_provider(node.value)
        if owner in self._unstable_native_providers:
            return None
        if owner == "starlette.status" and (match := _STATUS_MEMBER.fullmatch(node.attr)):
            return int(match.group(1))
        if owner == "http.HTTPStatus":
            status = HTTPStatus.__members__.get(node.attr)
            return status.value if status is not None else None
        return None

    def operation_status_code(self, route: Route) -> int | None:
        node = route.keywords.get("status_code")
        if node is None and route.has_unpack:
            return None
        if node is None or (isinstance(node, ast.Constant) and node.value is None):
            if not self.response_classes_are_stable:
                return None
            if route.has_unpack and "response_class" not in route.keywords:
                return None
            response_class = route.keywords.get("response_class") or route.inherited_response_class
            if response_class is None:
                return None if route.inherited_has_unpack else HTTPStatus.OK
            response_name = self.response_class_name(response_class)
            return _RESPONSE_DEFAULT_STATUSES.get(response_name) if response_name is not None else None
        return self.status_code(node)

    def response_class_name(self, node: ast.expr) -> str | None:
        if not self.response_classes_are_stable:
            return None
        return self._native_response_name(self._response_import(node))

    def can_infer_json_response(self, route: Route) -> bool:
        if route.has_unpack:
            return False
        status = self.operation_status_code(route)
        if status is None or status in NO_BODY_STATUSES:
            return False
        response_class = route.keywords.get("response_class") or route.inherited_response_class
        if response_class is None:
            return not route.inherited_has_unpack and self.response_classes_are_stable
        return self.response_class_name(response_class) in _JSON_RESPONSE_TYPES

    @property
    def response_classes_are_stable(self) -> bool:
        return "responses" not in self._unstable_native_providers

    @staticmethod
    def _native_response_name(qualified: str | None) -> str | None:
        if qualified is None:
            return None
        module, _, name = qualified.rpartition(".")
        if module == "fastapi" and name == "Response":
            return name
        if module == "fastapi.responses" and name in RESPONSE_TYPES:
            return name
        if module == "starlette.responses" and name in _STARLETTE_RESPONSE_TYPES:
            return name
        return None

    def _response_import(self, node: ast.expr) -> str | None:
        if not isinstance(node, (ast.Name, ast.Attribute)) or self._is_shadowed_in_enclosing_scope(node):
            return None
        qualified = self.imports.resolved_qualified_name(node)
        match node:
            case ast.Name() if qualified is None:
                binding = self.imports.bindings.get(node.id)
                return binding.module if binding is not None and binding.symbol is None else None
            case ast.Attribute() if qualified is None:
                module = self.imports.resolved_qualified_name(node.value)
                return f"{module}.{node.attr}" if module is not None else None
            case _:
                pass
        return qualified

    def _status_provider(self, node: ast.expr) -> str | None:
        if not isinstance(node, (ast.Name, ast.Attribute)) or self._is_shadowed_in_enclosing_scope(node):
            return None
        qualified = self.imports.resolved_qualified_name(node)
        if isinstance(node, ast.Name) and qualified is None:
            binding = self.imports.bindings.get(node.id)
            qualified = (
                binding.module
                if binding is not None and binding.symbol is None and binding.module != "fastapi.status"
                else None
            )
        if qualified == "fastapi.status":
            return "starlette.status"
        return qualified if qualified in {"starlette.status", "http.HTTPStatus"} else None

    @cached_property
    def _unstable_native_providers(self) -> frozenset[str]:
        providers: set[str] = set()
        route_calls: set[int] = set()
        for node in walk_ast(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                route_calls.update(id(route.decorator) for route in self.routes(node))
                continue
            values = self._provider_values(node)
            if not values:
                continue
            for value in values:
                if (provider := self._status_provider(value)) is not None:
                    providers.add(provider)
            for value in self._response_provider_values(node, values, route_calls):
                qualified = self._response_import(value)
                if qualified in {"fastapi.responses", "starlette.responses"} or self._native_response_name(qualified):
                    providers.add("responses")
        return frozenset(providers)

    @staticmethod
    def _provider_values(node: ast.AST) -> tuple[ast.expr, ...]:
        match node:
            case ast.Attribute(value=value, ctx=ast.Store() | ast.Del()):
                return node, value
            case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value) | ast.NamedExpr(value=value):
                return (value,)
            case ast.Return(value=ast.expr() as value):
                return (value,)
            case ast.Call(args=args, keywords=keywords):
                return (*args, *(keyword.value for keyword in keywords))
            case _:
                return ()

    def _response_provider_values(
        self, node: ast.AST, values: tuple[ast.expr, ...], route_calls: Collection[int]
    ) -> tuple[ast.expr, ...]:
        if not isinstance(node, ast.Call):
            return values
        trusted_keyword = self._trusted_response_keyword(node, route_calls)
        return (*node.args, *(keyword.value for keyword in node.keywords if keyword.arg != trusted_keyword))

    def _trusted_response_keyword(self, node: ast.Call, route_calls: Collection[int]) -> str | None:
        trusted_keyword = "response_class" if id(node) in route_calls else None
        if (
            any(keyword.arg == "default_response_class" for keyword in node.keywords)
            and self.constructor_kind(node) is not None
        ):
            return "default_response_class"
        if not isinstance(node.func, ast.Attribute) or node.func.attr not in {"include_router", "add_api_route"}:
            return trusted_keyword
        scope = self._node_scopes.get(id(node), 0)
        receiver = _binding_name(node.func.value)
        if receiver.startswith("self."):
            scope = self._node_classes.get(id(node)) or scope
        if self._receiver_key(scope, receiver) is None:
            return trusted_keyword
        return "default_response_class" if node.func.attr == "include_router" else "response_class"

    @staticmethod
    def _root_name(node: ast.Attribute) -> str:
        value: ast.expr = node
        while isinstance(value, ast.Attribute):
            value = value.value
        return value.id if isinstance(value, ast.Name) else ""

    def resolve_annotation(self, node: ast.expr | None) -> ast.expr | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                node = ast.parse(node.value.strip(), mode="eval").body
            except SyntaxError:
                return None
        seen: set[str] = set()
        while isinstance(node, ast.Name) and node.id in self.type_aliases and node.id not in seen:
            seen.add(node.id)
            node = self.type_aliases[node.id]
        return node

    def annotated_parts(self, node: ast.expr | None) -> AnnotatedParts | None:
        resolved = self.resolve_annotation(node)
        if not self._is_annotated(resolved) or not isinstance(resolved, ast.Subscript):
            return None
        elements = resolved.slice.elts if isinstance(resolved.slice, ast.Tuple) else [resolved.slice]
        if not elements:
            return None
        return AnnotatedParts(elements[0], tuple(elements[1:]))

    def _is_annotated(self, node: ast.expr | None) -> bool:
        if not isinstance(node, ast.Subscript):
            return False
        value = node.value
        if isinstance(value, ast.Name):
            return value.id in self.annotated
        return (
            isinstance(value, ast.Attribute)
            and value.attr == "Annotated"
            and self._root_name(value) in self.annotation_modules
        )

    def marker(self, node: ast.expr) -> ParameterMarker | None:
        if not isinstance(node, ast.Call):
            return None
        canonical = self.canonical(node.func)
        if canonical not in PARAM_MARKERS:
            return None
        return ParameterMarker(canonical, node)

    def is_security_marker(self, node: ast.expr) -> bool:
        return (
            isinstance(node, ast.Call)
            and not self._is_shadowed_in_enclosing_scope(node.func)
            and self.imports.resolved_qualified_name(node.func)
            in {"fastapi.Security", "fastapi.param_functions.Security", "fastapi.params.Security"}
        )

    def is_injection(self, node: ast.expr | None) -> bool:
        resolved = self.resolve_annotation(node)
        return isinstance(resolved, (ast.Name, ast.Attribute)) and self.canonical(resolved) in INJECTION_TYPES

    def is_imported_dependency_alias(self, node: ast.expr | None) -> bool:
        return self._imported_alias_matches(node, _is_single_dependency)

    def is_imported_security_alias(self, node: ast.expr | None) -> bool:
        return self._imported_alias_matches(node, _declares_security)

    def _imported_alias_matches(self, node: ast.expr | None, accepts: Callable[[tuple[str, ...]], bool]) -> bool:
        if self.path is None or node is None or isinstance(node, ast.Constant):
            return False
        reference = _imported_reference(self.tree, node)
        if reference is None or self._is_shadowed_in_enclosing_scope(node):
            return False
        key = (reference, accepts)
        if key in self._imported_alias_cache:
            return self._imported_alias_cache[key]
        target = _resolve_module_path(self.path, reference)
        if target is None:
            return False
        resolved = _module_symbol_is_dependency_alias(
            target,
            reference.symbol,
            set(),
            self._imported_module_cache,
            0,
            accepts=accepts,
        )
        self._imported_alias_cache[key] = resolved
        return resolved

    def _is_shadowed_in_enclosing_scope(self, node: ast.expr) -> bool:
        root = flat_name(node)
        if isinstance(node, ast.Attribute):
            root = self._root_name(node)
        node_scope = self._node_scopes.get(id(node), 0)
        scope: int | None = node_scope
        while scope is not None and scope != 0:
            if (scope == node_scope or scope not in self._class_scopes) and _ReceiverKey(
                scope, root
            ) in self.bound_names:
                return True
            scope = self._scope_parents.get(scope)
        return False

    def is_response(self, node: ast.expr | None) -> bool:
        resolved = self.resolve_annotation(node)
        return isinstance(resolved, (ast.Name, ast.Attribute)) and self.canonical(resolved) in RESPONSE_TYPES

    def response_name(self, node: ast.expr | None) -> str:
        resolved = self.resolve_annotation(node)
        if not isinstance(resolved, (ast.Name, ast.Attribute)):
            return ""
        name = self.canonical(resolved)
        return name if name in RESPONSE_TYPES else ""

    def is_http_exception(self, node: ast.expr) -> bool:
        return self.canonical(node) == "HTTPException"


def path_parameters(path: str) -> set[str]:
    return set(_PATH_PARAMETER.findall(path))


def route_path_expression(decorator: ast.Call) -> ast.expr | None:
    if decorator.args:
        return decorator.args[0]
    return next((keyword.value for keyword in decorator.keywords if keyword.arg == "path"), None)


def route_path(decorator: ast.Call) -> str | None:
    path_node = route_path_expression(decorator)
    return path_node.value if isinstance(path_node, ast.Constant) and isinstance(path_node.value, str) else None


def module_alias(tree: ast.Module, name: str) -> ast.expr | None:
    return _binding_expression(_unique_module_binding(tree, name), name)


def names_pydantic_model(name: ScopedType) -> bool:
    modules: dict[Path, ast.Module | None] = {}
    pending = [name]
    seen: set[str] = set()
    while pending and len(seen) < _MAX_MODEL_ANCESTRY:
        current = pending.pop()
        key = f"{current.path}:{ast.dump(current.node)}"
        if key in seen:
            continue
        seen.add(key)
        if _is_pydantic_base(current.tree, current.node):
            return True
        pending.extend(_declared_as(current, modules))
    return False


def base_model_ancestry(name: ScopedType, modules: dict[Path, ast.Module | None]) -> tuple[ScopedClass, ...]:
    ancestry: dict[ScopedClass, None] = {}
    pending = [name]
    reaches_base_model = False
    while pending:
        current = pending.pop()
        if _is_pydantic_base(current.tree, current.node, _BASE_MODEL):
            reaches_base_model = True
            continue
        if flat_name(current.node) == "Generic":
            continue
        declared = _declaring_class(current, modules)
        if declared is None or len(ancestry) >= _MAX_MODEL_ANCESTRY:
            return ()
        if declared in ancestry:
            continue
        ancestry[declared] = None
        pending.extend(
            ScopedType(declared.path, declared.tree, base.value if isinstance(base, ast.Subscript) else base)
            for base in reversed(declared.node.bases)
        )
    return tuple(ancestry) if reaches_base_model else ()


def _declaring_class(name: ScopedType, modules: dict[Path, ast.Module | None]) -> ScopedClass | None:
    for _ in range(_MAX_IMPORT_HOPS):
        if (reference := _imported_reference(name.tree, name.node)) is None:
            binding = _unique_module_binding(name.tree, name.node.id) if isinstance(name.node, ast.Name) else None
            return ScopedClass(name.path, name.tree, binding) if isinstance(binding, ast.ClassDef) else None
        target = _resolve_module_path(name.path, reference)
        if target is None or (tree := _read_module(target, modules)) is None:
            return None
        name = ScopedType(target, tree, ast.Name(reference.symbol, ast.Load()))
    return None


def _declared_as(name: ScopedType, modules: dict[Path, ast.Module | None]) -> list[ScopedType]:
    if (reference := _imported_reference(name.tree, name.node)) is not None:
        target = _resolve_module_path(name.path, reference)
        if target is None or (tree := _read_module(target, modules)) is None:
            return []
        return [ScopedType(target, tree, ast.Name(reference.symbol, ast.Load()))]
    binding = _unique_module_binding(name.tree, name.node.id) if isinstance(name.node, ast.Name) else None
    if not isinstance(binding, ast.ClassDef):
        return []
    return [
        ScopedType(name.path, name.tree, base.value if isinstance(base, ast.Subscript) else base)
        for base in binding.bases
    ]


def _is_pydantic_base(tree: ast.Module, node: ast.expr, models: frozenset[str] = _PYDANTIC_MODELS) -> bool:
    match node:
        case ast.Attribute(value=ast.Name(id=owner), attr=name):
            binding = _unique_module_binding(tree, owner)
            return (
                name in models
                and isinstance(binding, ast.Import)
                and any(alias.name == "pydantic" and (alias.asname or alias.name) == owner for alias in binding.names)
            )
        case ast.Name():
            reference = _imported_name_reference(tree, node)
            return (
                reference is not None
                and reference.level == 0
                and reference.module == "pydantic"
                and reference.symbol in models
            )
        case _:
            return False


def _imported_reference(tree: ast.Module, node: ast.expr) -> _ImportedReference | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            node = ast.parse(node.value.strip(), mode="eval").body
        except SyntaxError:
            return None
    if isinstance(node, ast.Name):
        return _imported_name_reference(tree, node)
    if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
        return None
    return _imported_attribute_reference(tree, node, node.value.id)


def _imported_name_reference(tree: ast.Module, node: ast.Name) -> _ImportedReference | None:
    binding = _unique_module_binding(tree, node.id)
    if not isinstance(binding, ast.ImportFrom):
        return None
    imported = next(
        (alias for alias in binding.names if alias.name != "*" and (alias.asname or alias.name) == node.id),
        None,
    )
    if imported is None:
        return None
    return _ImportedReference(binding.module or "", binding.level, imported.name)


def _imported_attribute_reference(tree: ast.Module, node: ast.Attribute, owner: str) -> _ImportedReference | None:
    binding = _unique_module_binding(tree, owner)
    if isinstance(binding, ast.Import):
        imported = next(
            (alias for alias in binding.names if alias.asname == owner),
            None,
        )
        if imported is not None:
            return _ImportedReference(imported.name, 0, node.attr)
    if isinstance(binding, ast.ImportFrom):
        return _imported_attribute_from(binding, node, owner)
    return None


def _imported_attribute_from(binding: ast.ImportFrom, node: ast.Attribute, owner: str) -> _ImportedReference | None:
    imported = next(
        (alias for alias in binding.names if alias.name != "*" and (alias.asname or alias.name) == owner),
        None,
    )
    if imported is not None:
        module = ".".join(part for part in (binding.module or "", imported.name) if part)
        return _ImportedReference(module, binding.level, node.attr)
    return None


def _unique_module_binding(tree: ast.Module, name: str) -> ast.stmt | None:
    bindings = [statement for statement in tree.body if _statement_binds(statement, name)]
    return bindings[0] if len(bindings) == 1 else None


def _statement_binds(statement: ast.stmt, name: str) -> bool:
    match statement:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return statement.name == name
        case ast.Import() | ast.ImportFrom():
            return any((alias.asname or alias.name.split(".")[0]) == name for alias in statement.names)
        case ast.Assign():
            return any(name in _stored_names(target) for target in statement.targets)
        case ast.AnnAssign() | ast.AugAssign():
            return name in _stored_names(statement.target)
        case ast.TypeAlias():
            return statement.name.id == name
        case (
            ast.If()
            | ast.For()
            | ast.AsyncFor()
            | ast.While()
            | ast.With()
            | ast.AsyncWith()
            | ast.Try()
            | ast.TryStar()
            | ast.Match()
        ):
            return any(_statement_binds(child, name) for block in _owned_statement_blocks(statement) for child in block)
        case _:
            return False


def _stored_names(node: ast.expr) -> frozenset[str]:
    return frozenset(
        child.id for child in walk_ast(node) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store)
    )


def _owned_statement_blocks(statement: ast.stmt) -> tuple[list[ast.stmt], ...]:
    match statement:
        case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
            return statement.body, statement.orelse
        case ast.With() | ast.AsyncWith():
            return (statement.body,)
        case ast.Try() | ast.TryStar():
            return (
                statement.body,
                statement.orelse,
                statement.finalbody,
                *(handler.body for handler in statement.handlers),
            )
        case ast.Match(cases=cases):
            return tuple(case.body for case in cases)
        case _:
            return ()


def _resolve_module_path(current: Path, reference: _ImportedReference) -> Path | None:
    current = current.resolve()
    if (checkout := checkout_root(current, max_ancestors=_MAX_PATH_ANCESTORS)) is None:
        return _resolve_module_path_without_checkout(current, reference)
    module_parts = tuple(part for part in reference.module.split(".") if part)
    candidates: set[Path] = set()
    if 0 < reference.level <= _MAX_PATH_ANCESTORS:
        base = current.parent
        for _ in range(reference.level - 1):
            base = base.parent
        module_base = base.joinpath(*module_parts)
        candidates.update(_existing_module_files(module_base, checkout))
    elif module_parts:
        first = module_parts[0]
        try:
            parent_parts = current.parent.relative_to(checkout).parts
        except ValueError:
            return None
        for index, part in enumerate(parent_parts[:_MAX_PATH_ANCESTORS]):
            if part != first:
                continue
            anchor = checkout.joinpath(*parent_parts[:index])
            own = _existing_module_files(anchor.joinpath(*module_parts), checkout)
            candidates.update(own or _sibling_project_module_files(anchor, module_parts, checkout))
    return next(iter(candidates)) if len(candidates) == 1 else None


def _sibling_project_module_files(project: Path, module_parts: tuple[str, ...], checkout: Path) -> frozenset[Path]:
    if (
        project == checkout
        or not (project / "pyproject.toml").is_file()
        or (project / module_parts[0] / "__init__.py").exists()
    ):
        return frozenset()
    return frozenset(
        found
        for manifest in project.parent.glob("*/pyproject.toml")
        for found in _existing_module_files(manifest.parent.joinpath(*module_parts), checkout)
    )


def _resolve_module_path_without_checkout(current: Path, reference: _ImportedReference) -> Path | None:
    module_parts = tuple(part for part in reference.module.split(".") if part)
    candidates: set[Path] = set()
    if 0 < reference.level <= _MAX_PATH_ANCESTORS:
        package = _relative_package(current, reference.level)
        if package is None:
            return None
        candidates.update(_existing_module_files(package.joinpath(*module_parts), package))
    elif module_parts:
        first = module_parts[0]
        for depth, ancestor in enumerate(current.parent.parents):
            if depth >= _MAX_PATH_ANCESTORS:
                break
            package = ancestor / first
            if package != current.parent and not current.is_relative_to(package):
                continue
            candidates.update(_existing_module_files(ancestor.joinpath(*module_parts), ancestor))
        candidates.update(_existing_module_files(current.parent.joinpath(*module_parts), current.parent))
    return next(iter(candidates)) if len(candidates) == 1 else None


def _relative_package(current: Path, level: int) -> Path | None:
    package = current.parent
    if not (package / "__init__.py").is_file():
        return None
    for _ in range(level - 1):
        parent = package.parent
        if not (parent / "__init__.py").is_file():
            return None
        package = parent
    return package


def _existing_module_files(base: Path, checkout: Path) -> frozenset[Path]:
    candidates = (base.with_suffix(".py"), base / "__init__.py")
    resolved: set[Path] = set()
    for candidate in candidates:
        if not candidate.is_file() or _has_symlink_component(candidate, checkout):
            continue
        target = candidate.resolve()
        if target.is_relative_to(checkout):
            resolved.add(target)
    return frozenset(resolved)


def _has_symlink_component(path: Path, checkout: Path) -> bool:
    try:
        relative = path.relative_to(checkout)
    except ValueError:
        return True
    current = checkout
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            return True
    return False


def _module_symbol_is_dependency_alias(
    path: Path,
    symbol: str,
    seen: set[tuple[Path, str]],
    module_cache: dict[Path, ast.Module | None],
    depth: int,
    *,
    accepts: Callable[[tuple[str, ...]], bool],
) -> bool:
    if depth >= _MAX_IMPORT_HOPS:
        return False
    key = (path, symbol)
    if key in seen:
        return False
    seen.add(key)
    tree = _read_module(path, module_cache)
    if tree is None:
        return False
    binding = _unique_module_binding(tree, symbol)
    expression = _binding_expression(binding, symbol)
    if expression is not None:
        if isinstance(expression, ast.Name):
            return _module_symbol_is_dependency_alias(
                path,
                expression.id,
                seen,
                module_cache,
                depth + 1,
                accepts=accepts,
            )
        imported = _imported_reference(tree, expression)
        if imported is not None:
            target = _resolve_module_path(path, imported)
            return target is not None and _module_symbol_is_dependency_alias(
                target,
                imported.symbol,
                seen,
                module_cache,
                depth + 1,
                accepts=accepts,
            )
        return accepts(_annotated_marker_names(tree, expression))
    if isinstance(binding, ast.ImportFrom):
        imported = _imported_reference(tree, ast.Name(id=symbol))
        if imported is None:
            return False
        target = _resolve_module_path(path, imported)
        return target is not None and _module_symbol_is_dependency_alias(
            target,
            imported.symbol,
            seen,
            module_cache,
            depth + 1,
            accepts=accepts,
        )
    return False


def _annotated_marker_names(tree: ast.Module, expression: ast.expr) -> tuple[str, ...]:
    index = FastapiIndex(tree)
    parts = index.annotated_parts(expression)
    if parts is None:
        return ()
    return tuple(
        marker.name
        for item in parts.metadata
        if (marker := index.marker(item)) is not None and (marker.name != "Security" or index.is_security_marker(item))
    )


def _is_single_dependency(markers: tuple[str, ...]) -> bool:
    return len(markers) == 1 and markers[0] in _DEPENDENCY_MARKERS


def _declares_security(markers: tuple[str, ...]) -> bool:
    return "Security" in markers


def _binding_expression(binding: ast.stmt | None, symbol: str) -> ast.expr | None:
    if isinstance(binding, ast.Assign) and len(binding.targets) == 1:
        target = binding.targets[0]
        if isinstance(target, ast.Name) and target.id == symbol:
            return binding.value
    match binding:
        case ast.AnnAssign() if isinstance(binding.target, ast.Name) and binding.target.id == symbol:
            return binding.value
        case ast.TypeAlias() if binding.name.id == symbol:
            return binding.value
        case _:
            pass
    return None


def _read_module(path: Path, cache: dict[Path, ast.Module | None]) -> ast.Module | None:
    if path in cache:
        return cache[path]
    try:
        if path.stat().st_size > _MAX_IMPORTED_MODULE_BYTES:
            tree = None
        else:
            tree = ast.parse(read_python_source(path), filename=str(path))
    except OSError, SyntaxError, UnicodeError:
        tree = None
    cache[path] = tree
    return tree
