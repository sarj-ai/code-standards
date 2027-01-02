from __future__ import annotations

import ast
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import children, walk as walk_ast
from sarj_python_lint.rules._ast_names import argument_names
from sarj_python_lint.rules._fastapi import HTTP_METHODS
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._store_writes import own_nodes


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit

_MAX_ALIAS_DEPTH = 8
_MAX_MOUNT_NODES = 4096
_ROUTER_METHODS = HTTP_METHODS | {"include_router", "add_api_route"}
_DEPENDENCY_HOPS = 2
_DENIED_STATUSES = frozenset({401, 403})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_MIDDLEWARE_METHODS = frozenset({"__call__", "dispatch"})
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SECURITY_SCHEMES = frozenset(
    {
        "APIKeyCookie",
        "APIKeyHeader",
        "APIKeyQuery",
        "HTTPBasic",
        "HTTPBearer",
        "HTTPDigest",
        "OAuth2",
        "OAuth2AuthorizationCodeBearer",
        "OAuth2PasswordBearer",
        "OpenIdConnect",
    }
)


class FastapiAccessFacts:
    def __init__(self) -> None:
        self.project: ProjectIndexSet | None = None
        self._graph: FastapiAccessGraph | None = None

    @property
    def graph(self) -> FastapiAccessGraph | None:
        if self._graph is not None:
            self._graph.ensure_topology()
        return self._graph

    @graph.setter
    def graph(
        self,
        graph: FastapiAccessGraph | None,  # sarj-noqa: SARJ751 -- Preserve the existing optional cache assignment API.
    ) -> None:
        self._graph = graph

    def for_context(self, context: PythonFileContext, *, defer_topology: bool = False) -> FastapiAccessGraph:
        project = context.session.project
        if project is None:
            return FastapiAccessGraph((context,), None)
        if self.project is not project or self._graph is None:
            from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- file contexts own this session's lazy facts.

            contexts = tuple(
                PythonFileContext(unit.path, unit.source, context.session)
                for unit in project.source_units
                if not is_test_path(unit.path)
                and project.unit_may_contain_any(unit, ("fastapi", "include_router", "uvicorn"))
                and unit.tree is not None
            )
            self._graph = FastapiAccessGraph(contexts, project, defer_topology=defer_topology)
            self.project = project
        if defer_topology:
            self._graph.prepare_context(context)
        else:
            self._graph.ensure_topology()
        return self._graph


@dataclass(frozen=True)
class _Mount:
    parent: tuple[Path, str] | None
    declared: bool
    unpacked: bool


@dataclass
class _MountEvaluation:
    remaining: int = _MAX_MOUNT_NODES
    known: dict[tuple[Path, str], bool] = field(default_factory=dict)


@dataclass(frozen=True)
class _Definition:
    context: PythonFileContext
    binding: ast.AST


@dataclass(frozen=True)
class _Function:
    context: PythonFileContext
    node: ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class _Class:
    context: PythonFileContext
    node: ast.ClassDef


@dataclass(frozen=True, slots=True)
class _AttributeAssignment:
    target: ast.Attribute
    value: ast.expr


@dataclass(frozen=True)
class _ImportTarget:
    context: PythonFileContext
    name: ast.Name
    at: ast.stmt


@dataclass(frozen=True, slots=True)
class _ResolvedMarker:
    owner: SecurityResolver
    call: ast.Call


class FastapiAccessGraph:
    def __init__(
        self,
        contexts: tuple[PythonFileContext, ...],
        project: ProjectIndexSet | None,  # sarj-noqa: SARJ751 -- Standalone source checks have no prepared project.
        *,
        defer_topology: bool = False,  # sarj-noqa: SARJ468 -- Preserve eager initialization for existing callers.
    ) -> None:
        contexts = tuple(sorted(contexts, key=lambda context: context.path))
        self.contexts = {context.path.resolve(): context for context in contexts}
        self.project = project
        self.defaults: dict[tuple[Path, str], bool] = {}
        self.mounts: dict[tuple[Path, str], list[_Mount]] = {}
        self.uncertain: set[tuple[Path, str]] = set()
        self.included: set[tuple[Path, str]] = set()
        self._mutations: dict[Path, frozenset[ast.AST]] = {}
        self._topology_contexts: tuple[PythonFileContext, ...] | None = contexts
        if not defer_topology:
            self.ensure_topology()

    def prepare_context(self, context: PythonFileContext) -> None:
        if self._topology_contexts is None:
            return
        prepared = self.contexts.get(context.path.resolve())
        if prepared is None or prepared.tree is not context.tree:
            self.ensure_topology()

    def ensure_topology(self) -> None:
        contexts = self._topology_contexts
        if contexts is None:
            return
        resolved_contexts = self.contexts
        resolved_mutations = self._mutations
        self.contexts = {context.path.resolve(): context for context in contexts}
        self._mutations = {}
        self.defaults.clear()
        self.mounts.clear()
        self.uncertain.clear()
        self.included.clear()
        try:
            for context in contexts:
                self.uncertain.update(
                    (context.path.resolve(), f"{key.scope}:{key.name}") for key in context.fastapi.unpacked_receivers
                )
                for receiver, dependency in context.fastapi.access_dependencies.items():
                    self.defaults[context.path.resolve(), receiver] = dependency is not None and self.resolver(
                        context
                    ).declares(dependency)
            for context in contexts:
                self._read_gates(context)
                self._read_mounts(context)
            self._topology_contexts = None
        finally:
            for path, context in resolved_contexts.items():
                self.contexts.setdefault(path, context)
            for path, facts in resolved_mutations.items():
                self._mutations.setdefault(path, facts)

    def _receiver(
        self,
        context: PythonFileContext,
        expression: ast.expr,
        seen: frozenset[tuple[Path, str]] = frozenset(),
        *,
        at: ast.AST | None = None,
    ) -> tuple[Path, str] | None:
        if (identity := context.fastapi.receiver_identity(expression)) is not None:
            return context.path.resolve(), identity
        if len(seen) >= _MAX_ALIAS_DEPTH:
            return None
        match expression:
            case ast.Call(func=function):
                factory = own_method(context, function) or self.callee(context, function, at=at)
                return None if factory is None else self._returned_receiver(factory, seen)
            case ast.Attribute(value=owner, attr=name) if (found := self._owner_class(context, owner)) is not None:
                return self._attribute_receiver(found, name, seen)
            case ast.Name(id=name):
                value = _assigned_value(context, name, expression if at is None else at)
                if value is not None and (key := (context.path, f"{value.lineno}:{name}")) not in seen:
                    return self._receiver(context, value, seen | {key})
            case _:
                pass
        target = self._import_target(context, expression, expression if at is None else at, annotation=False)
        if target is None or (key := (target.context.path, target.name.id)) in seen:
            return None
        return self._receiver(target.context, target.name, seen | {key}, at=target.at)

    def _returned_receiver(self, factory: _Function, seen: frozenset[tuple[Path, str]]) -> tuple[Path, str] | None:
        if (key := (factory.context.path, f"returns:{factory.node.lineno}")) in seen:
            return None
        returned = {
            self._receiver(factory.context, node.value, seen | {key})
            for node in _own_nodes(factory.node)
            if isinstance(node, ast.Return) and node.value is not None
        }
        return returned.pop() if len(returned) == 1 else None

    def _attribute_receiver(
        self, owner: _Class, name: str, seen: frozenset[tuple[Path, str]]
    ) -> tuple[Path, str] | None:
        assignment = _attribute_assignment(owner.node, name)
        if assignment is None or (key := (owner.context.path, f"{owner.node.lineno}:self.{name}")) in seen:
            return None
        if (identity := owner.context.fastapi.receiver_identity(assignment.target)) is not None:
            return owner.context.path.resolve(), identity
        return self._receiver(owner.context, assignment.value, seen | {key})

    def callee(self, context: PythonFileContext, function: ast.expr, *, at: ast.AST | None = None) -> _Function | None:
        found = self.definition(context, function, function if at is None else at, annotation=False)
        if found is not None and isinstance(found.binding, _FUNCTIONS):
            return _Function(found.context, found.binding)
        match function:
            case ast.Attribute(value=value, attr=name):
                owner = self._owner_class(context, value)
            case _:
                return None
        return None if owner is None else _method(owner.context, owner.node, name)

    def _owner_class(self, context: PythonFileContext, expression: ast.expr) -> _Class | None:
        constructor = expression.func if isinstance(expression, ast.Call) else expression
        found = self.definition(context, constructor, constructor, annotation=False)
        match found:
            case _Definition(context=owner, binding=ast.Name(id=name) as binding) if constructor is expression:
                match _assigned_value(owner, name, binding):
                    case ast.Call(func=constructed):
                        found = self.definition(owner, constructed, constructed, annotation=False)
                    case _:
                        return None
            case _:
                pass
        match found:
            case _Definition(context=owner, binding=ast.ClassDef() as node):
                return _Class(owner, node)
            case _:
                return None

    def endpoint(self, context: PythonFileContext, registration: ast.Call) -> _Function | None:
        match registration:
            case ast.Call(args=[_, handler, *_]):
                pass
            case _:
                handler = _keyword(registration, "endpoint")
        if handler is None:
            return None
        return own_method(context, handler) or self.callee(context, handler)

    def resolver(self, context: PythonFileContext) -> SecurityResolver:
        return SecurityResolver(context, self, hops=_DEPENDENCY_HOPS)

    def definition(
        self, context: PythonFileContext, expression: ast.expr, at: ast.AST, *, annotation: bool, depth: int = 0
    ) -> _Definition | None:
        match expression:
            case ast.Name(id=name):
                provenance = context.static_resource_provenance
                binding = provenance.binding(name, at) if annotation else provenance.runtime_binding(name, at)
            case _:
                binding = None
        match binding:
            case None | ast.alias():
                pass
            case _:
                return _Definition(context, binding)
        target = (
            None if depth >= _MAX_ALIAS_DEPTH else self._import_target(context, expression, at, annotation=annotation)
        )
        if target is None:
            return None
        return self.definition(target.context, target.name, target.at, annotation=False, depth=depth + 1)

    def _import_target(
        self, context: PythonFileContext, expression: ast.expr, at: ast.AST, *, annotation: bool
    ) -> _ImportTarget | None:
        if self.project is None:
            return None
        root = expression
        while isinstance(root, ast.Attribute):
            root = root.value
        provenance = context.static_resource_provenance
        if (
            not isinstance(root, ast.Name)
            or provenance.dynamic_namespace
            or provenance.wildcard
            or root.id in provenance.mutated
        ):
            return None
        binding = provenance.binding(root.id, at) if annotation else provenance.runtime_binding(root.id, at)
        if not isinstance(binding, ast.alias):
            return None
        unit = self.project.unit(context.path)
        statement = context.parents.get(binding)
        if statement is not None and not isinstance(context.parents.get(statement), ast.Module):
            symbol = _local_import(context, expression, binding)
        else:
            symbol = (
                None
                if unit is None
                else self.project.resolve(unit, expression) or self._submodule(context, unit, expression)
            )
        target = (
            None if symbol is None else self.project.source_unit(symbol.module) or self._nearby_unit(context, symbol)
        )
        if symbol is None or target is None:
            return None
        target_context = self.contexts.get(target.path)
        if target_context is None:
            from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- borrow an imported re-export from the existing prepared graph.

            target_context = PythonFileContext(target.path, target.source, context.session)
            self.contexts[target.path] = target_context
        if target.tree is None or not target.tree.body:
            return None
        return _ImportTarget(target_context, ast.Name(id=symbol.name, ctx=ast.Load()), target.tree.body[0])

    def _nearby_unit(self, context: PythonFileContext, symbol: SymbolRef) -> SourceUnit | None:
        relative = Path(*symbol.module.split("."))
        for ancestor in context.path.resolve().parents:
            for candidate in (ancestor / relative.with_suffix(".py"), ancestor / relative / "__init__.py"):
                if (
                    self.project is not None
                    and candidate.is_file()
                    and (unit := self.project.unit(candidate)) is not None
                ):
                    return unit
        return None

    def _submodule(self, context: PythonFileContext, unit: SourceUnit, expression: ast.expr) -> SymbolRef | None:
        if (
            self.project is None
            or not isinstance(expression, ast.Attribute)
            or (package := self.project.resolve(unit, expression.value)) is None
        ):
            return None
        submodule = SymbolRef(f"{package.module}.{package.name}", expression.attr)
        known = self.project.source_unit(submodule.module) or self._nearby_unit(context, submodule)
        return None if known is None else submodule

    def _read_gates(self, context: PythonFileContext) -> None:
        resolver = self.resolver(context)
        for call in context.nodes(ast.Call):
            match call:
                case ast.Call(func=ast.Attribute(attr="add_middleware", value=receiver), args=[middleware, *_]):
                    gated = self._middleware_rejects(context, middleware)
                case ast.Call(func=ast.Attribute(attr="middleware", value=receiver)):
                    decorated = context.parents.get(call)
                    gated = isinstance(decorated, _FUNCTIONS) and resolver.rejects(decorated)
                case ast.Call(args=[receiver, *_]) if (
                    resolver.import_name(call.func, call, annotation=False) == "uvicorn.run"
                ):
                    gated = _loopback(_keyword(call, "host"))
                case _:
                    continue
            key = self._receiver(context, receiver) if gated else None
            if key is not None:
                self.defaults[key] = True

    def _middleware_rejects(self, context: PythonFileContext, middleware: ast.expr) -> bool:
        found = self.definition(context, middleware, middleware, annotation=False)
        if found is None or not isinstance(found.binding, ast.ClassDef):
            return False
        resolver = SecurityResolver(found.context, self, hops=_DEPENDENCY_HOPS)
        return any(
            isinstance(item, _FUNCTIONS) and item.name in _MIDDLEWARE_METHODS and resolver.rejects(item)
            for item in found.binding.body
        )

    def _read_mounts(self, context: PythonFileContext) -> None:
        for call in context.nodes(ast.Call):
            if not isinstance(call.func, ast.Attribute) or call.func.attr != "include_router":
                continue
            parent = self._receiver(context, call.func.value)
            argument = call.args[0] if call.args else _keyword(call, "router")
            dependency = _keyword(call, "dependencies")
            declared = dependency is not None and self.resolver(context).declares(dependency)
            undecided = any(keyword.arg is None for keyword in call.keywords) or (
                dependency is not None and _varies_per_call(context, dependency)
            )
            for child in () if argument is None else self._included_receivers(context, argument):
                self.included.add(child)
                if parent is not None or declared or undecided:
                    self.mounts.setdefault(child, []).append(_Mount(parent, declared, undecided))

    def _included_receivers(self, context: PythonFileContext, argument: ast.expr) -> Iterator[tuple[Path, str]]:
        items = _loop_items(context, argument)
        receivers = (
            (self._receiver(context, argument),)
            if items is None
            else (self._receiver(context, _with_root(argument, item), at=item) for item in items)
        )
        yield from (receiver for receiver in receivers if receiver is not None)

    def mutations(self, context: PythonFileContext) -> frozenset[ast.AST]:
        key = context.path.resolve()
        if key not in self._mutations:
            self._mutations[key] = self._mutation_bindings(context)
        return self._mutations[key]

    def _mutation_bindings(self, context: PythonFileContext) -> frozenset[ast.AST]:
        provenance = context.static_resource_provenance
        aliases = _alias_graph(context)
        mutated = {
            binding
            for node in context.nodes(ast.Name)
            if isinstance(node.ctx, ast.Load)
            and (binding := provenance.runtime_binding(node.id, node)) is not None
            and self._reference_mutates(context, node)
        }
        pending = list(mutated)
        while pending:
            for alias in aliases.get(pending.pop(), ()):
                if alias not in mutated:
                    mutated.add(alias)
                    pending.append(alias)
        return frozenset(mutated)

    def _reference_mutates(self, context: PythonFileContext, node: ast.Name) -> bool:
        parent = context.parents.get(node)
        while isinstance(parent, ast.List | ast.Tuple | ast.Set | ast.Dict | ast.Starred | ast.BinOp):
            parent = context.parents.get(parent)
        if self._dependency_keyword(context, parent):
            return False
        if isinstance(parent, ast.Assign | ast.AnnAssign) and parent.value is node:
            targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
            return any(not isinstance(target, ast.Name) for target in targets)
        return isinstance(parent, ast.Attribute | ast.Subscript | ast.Call | ast.keyword)

    def _dependency_keyword(self, context: PythonFileContext, node: ast.AST | None) -> bool:
        if not isinstance(node, ast.keyword) or node.arg != "dependencies":
            return False
        call = context.parents.get(node)
        if not isinstance(call, ast.Call):
            return False
        if context.fastapi.constructor_kind(call) is not None:
            return True
        return (
            isinstance(call.func, ast.Attribute)
            and call.func.attr in _ROUTER_METHODS
            and self._receiver(context, call.func.value) is not None
        )

    def mounted(self, path: Path, receiver: str) -> bool:
        if self.project is None:
            return True
        self.ensure_topology()
        return (path.resolve(), receiver) in self.included

    def protected(self, path: Path, receiver: str) -> bool | None:
        self.ensure_topology()
        return self._protected((path.resolve(), receiver), frozenset(), _MountEvaluation())

    def _protected(
        self, key: tuple[Path, str], seen: frozenset[tuple[Path, str]], proof: _MountEvaluation
    ) -> bool | None:
        if (known := proof.known.get(key)) is not None:
            return known
        if self.defaults.get(key, False):
            return True
        if key in self.uncertain:
            return None
        if key in seen or len(seen) >= _MAX_ALIAS_DEPTH or proof.remaining <= 0:
            return None
        proof.remaining -= 1
        parents = self.mounts.get(key, ())
        if not parents:
            proof.known[key] = False
            return False
        unknown = False
        for mount in parents:
            if proof.remaining <= 0:
                return None
            result = self._mount_protected(mount, seen | {key}, proof)
            if result is True:
                proof.known[key] = True
                return True
            if result is None:
                unknown = True
        if unknown:
            return None
        proof.known[key] = False
        return False

    def _mount_protected(
        self, mount: _Mount, seen: frozenset[tuple[Path, str]], proof: _MountEvaluation
    ) -> bool | None:
        if mount.declared:
            return True
        if mount.unpacked or mount.parent is None:
            return None
        return self._protected(mount.parent, seen, proof)


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _local_import(context: PythonFileContext, expression: ast.expr, binding: ast.alias) -> SymbolRef | None:
    statement = context.parents.get(binding)
    match expression, statement:
        case ast.Name(), ast.ImportFrom(module=str(module), level=0) if not isinstance(
            context.parents.get(statement), ast.Module
        ):
            return SymbolRef(module, binding.name)
        case _:
            return None


def own_method(context: PythonFileContext, expression: ast.expr) -> _Function | None:
    match expression:
        case ast.Attribute(value=ast.Name(id="self"), attr=name):
            owner = context.parents.get(expression)
        case _:
            return None
    while owner is not None and not isinstance(owner, ast.ClassDef):
        owner = context.parents.get(owner)
    return None if owner is None else _method(context, owner, name)


def _method(context: PythonFileContext, owner: ast.ClassDef, name: str) -> _Function | None:
    method = next((item for item in owner.body if isinstance(item, _FUNCTIONS) and item.name == name), None)
    return None if method is None else _Function(context, method)


def _assigned_value(context: PythonFileContext, name: str, at: ast.AST) -> ast.expr | None:
    binding = context.static_resource_provenance.runtime_binding(name, at)
    match None if binding is None else context.parents.get(binding):
        case (
            ast.Assign(targets=[ast.Name()], value=value) | ast.AnnAssign(target=ast.Name(), value=ast.expr() as value)
        ):
            return value
        case _:
            return None


def _loop_items(context: PythonFileContext, argument: ast.expr) -> list[ast.expr] | None:
    root = _root(argument)
    if not isinstance(root, ast.Name) or (loop := _enclosing_loop(context, argument, root.id)) is None:
        return None
    name, values = root.id, loop.iter
    if isinstance(values, ast.Name):
        values = _assigned_value(context, values.id, values)
    match loop.target, values:
        case ast.Name(), ast.Tuple(elts=items) | ast.List(elts=items) if not _rebinds(loop, name):
            return items
        case _:
            return []


def _enclosing_loop(context: PythonFileContext, node: ast.AST, name: str) -> ast.For | None:
    inner, outer = node, context.parents.get(node)
    while outer is not None and not isinstance(outer, (*_FUNCTIONS, ast.ClassDef, ast.Lambda)):
        if isinstance(outer, ast.For) and inner in outer.body and _stores(outer.target, name):
            return outer
        inner, outer = outer, context.parents.get(outer)
    return None


def _rebinds(loop: ast.For, name: str) -> bool:
    return any(_stores(statement, name) for statement in loop.body)


def _stores(node: ast.AST, name: str) -> bool:
    return any(
        isinstance(item, ast.Name) and item.id == name and isinstance(item.ctx, ast.Store) for item in walk_ast(node)
    )


def _root(expression: ast.expr) -> ast.expr:
    match expression:
        case ast.Attribute(value=inner) | ast.Call(func=inner):
            return _root(inner)
        case _:
            return expression


def _with_root(expression: ast.expr, root: ast.expr) -> ast.expr:
    match expression:
        case ast.Attribute(value=inner, attr=name):
            return ast.Attribute(value=_with_root(inner, root), attr=name, ctx=ast.Load())
        case ast.Call(func=inner):
            return ast.Call(func=_with_root(inner, root), args=expression.args, keywords=expression.keywords)
        case _:
            return root


def _varies_per_call(context: PythonFileContext, dependency: ast.expr) -> bool:
    match dependency:
        case ast.Name(id=name):
            binding = context.static_resource_provenance.runtime_binding(name, dependency)
            return isinstance(binding, ast.arg) or _enclosing_loop(context, dependency, name) is not None
        case _:
            return False


def _attribute_assignment(owner: ast.ClassDef, name: str) -> _AttributeAssignment | None:
    assignments = [
        _AttributeAssignment(target, node.value)
        for node in walk_ast(owner)
        if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == "self"
        and target.attr == name
    ]
    return assignments[0] if len(assignments) == 1 else None


def _loopback(host: ast.expr | None) -> bool:
    match host:
        case ast.Constant(value=str() as value):
            return value in _LOOPBACK_HOSTS
        case _:
            return False


def _own_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    for statement in function.body:
        if not isinstance(statement, (*_FUNCTIONS, ast.ClassDef)):
            yield from own_nodes(statement)


def _attribute_annotation(owner: ast.ClassDef, name: str) -> ast.expr | None:
    return next(
        (
            node.annotation
            for node in walk_ast(owner)
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Attribute)
            and isinstance(node.target.value, ast.Name)
            and node.target.value.id == "self"
            and node.target.attr == name
        ),
        None,
    )


def _alias_graph(context: PythonFileContext) -> dict[ast.AST, set[ast.AST]]:
    provenance = context.static_resource_provenance
    aliases: dict[ast.AST, set[ast.AST]] = {}
    for statement in context.nodes(ast.Assign, ast.AnnAssign):
        if not isinstance(statement.value, ast.Name):
            continue
        binding = provenance.runtime_binding(statement.value.id, statement.value)
        if binding is None:
            continue
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            other = provenance.runtime_binding(target.id, target)
            if other is not None:
                aliases.setdefault(binding, set()).add(other)
                aliases.setdefault(other, set()).add(binding)
    return aliases


class _SecurityKind(Enum):
    NONE = "none"
    OPTIONAL = "optional"
    ENFORCING = "enforcing"


def _strongest_security(kinds: Iterable[_SecurityKind]) -> _SecurityKind:
    best = _SecurityKind.NONE
    for kind in kinds:
        if kind is _SecurityKind.ENFORCING:
            return _SecurityKind.ENFORCING
        if kind is _SecurityKind.OPTIONAL:
            best = _SecurityKind.OPTIONAL
    return best


@dataclass(frozen=True, slots=True)
class _Parameter:
    arg: ast.arg
    default: ast.expr | None


def _paired_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[_Parameter]:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    positional_defaults: list[ast.expr | None] = [None] * (len(positional) - len(arguments.defaults)) + list(
        arguments.defaults
    )
    return [
        *(_Parameter(arg, default) for arg, default in zip(positional, positional_defaults, strict=True)),
        *(_Parameter(arg, default) for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)),
    ]


def _is_stub_body(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    statements = list(function.body)
    if (
        statements
        and isinstance(statements[0], ast.Expr)
        and isinstance(statements[0].value, ast.Constant)
        and isinstance(statements[0].value.value, str)
    ):
        statements = statements[1:]
    if not statements:
        return True
    if len(statements) != 1:
        return False
    only = statements[0]
    return isinstance(only, ast.Pass) or (
        isinstance(only, ast.Expr) and isinstance(only.value, ast.Constant) and only.value.value is Ellipsis
    )


_SCOPED_NODES = (*_FUNCTIONS, ast.Lambda, ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp, ast.ClassDef)


def _parameter_is_read(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    return _reads_name_in_nodes(function.body, name, allow_dynamic_locals=True)


def _reads_name_in_nodes(nodes: Iterable[ast.AST], name: str, *, allow_dynamic_locals: bool) -> bool:
    stack: list[ast.AST] = list(nodes)
    while stack:
        node = stack.pop()
        if _is_direct_read(node, name, allow_dynamic_locals=allow_dynamic_locals) or _reads_in_nested_scope(
            node, name, allow_dynamic_locals=allow_dynamic_locals
        ):
            return True
        if not isinstance(node, _SCOPED_NODES):
            stack.extend(children(node))
    return False


def _is_direct_read(node: ast.AST, name: str, *, allow_dynamic_locals: bool) -> bool:
    return (isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)) or (
        allow_dynamic_locals
        and isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"locals", "vars"}
        and not node.args
        and not node.keywords
    )


def _reads_in_nested_scope(node: ast.AST, name: str, *, allow_dynamic_locals: bool) -> bool:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            enclosing = _function_enclosing_nodes(node)
            return _reads_name_in_nodes(enclosing, name, allow_dynamic_locals=allow_dynamic_locals) or (
                not _binds_locally(node, name) and _reads_name_in_nodes(node.body, name, allow_dynamic_locals=False)
            )
        case ast.Lambda():
            enclosing = _default_nodes(node.args)
            return _reads_name_in_nodes(enclosing, name, allow_dynamic_locals=allow_dynamic_locals) or (
                name not in argument_names(node.args)
                and _reads_name_in_nodes((node.body,), name, allow_dynamic_locals=False)
            )
        case ast.ListComp() | ast.SetComp() | ast.GeneratorExp():
            return _reads_in_comprehension(
                node.generators, (node.elt,), name, allow_dynamic_locals=allow_dynamic_locals
            )
        case ast.DictComp():
            return _reads_in_comprehension(
                node.generators, (node.key, node.value), name, allow_dynamic_locals=allow_dynamic_locals
            )
        case ast.ClassDef():
            enclosing = [*node.decorator_list, *node.bases, *node.keywords]
            return _reads_name_in_nodes(enclosing, name, allow_dynamic_locals=allow_dynamic_locals) or (
                _reads_name_in_nodes(node.body, name, allow_dynamic_locals=False)
            )
        case _:
            return False


def _function_enclosing_nodes(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    return [*node.decorator_list, *_default_nodes(node.args)]


def _default_nodes(arguments: ast.arguments) -> list[ast.AST]:
    return [*arguments.defaults, *(default for default in arguments.kw_defaults if default is not None)]


def _reads_in_comprehension(
    generators: Sequence[ast.comprehension],
    outputs: Sequence[ast.AST],
    name: str,
    *,
    allow_dynamic_locals: bool,
) -> bool:
    if not generators:
        return False
    first, *rest = generators
    if _reads_name_in_nodes((first.iter,), name, allow_dynamic_locals=allow_dynamic_locals):
        return True
    if _comprehension_binds(generators, name):
        return False
    inner: list[ast.AST] = [*outputs, *first.ifs]
    for generator in rest:
        inner.append(generator.iter)
        inner.extend(generator.ifs)
    return _reads_name_in_nodes(inner, name, allow_dynamic_locals=False)


def _binds_locally(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    if name in argument_names(function.args):
        return True
    bound = False
    for node in _function_scope_nodes(function):
        match node:
            case ast.Nonlocal(names=names) if name in names:
                return False
            case ast.Global(names=names) if name in names:
                return True
            case _:
                if _node_binds_name(node, name):
                    bound = True
    return bound


def _function_scope_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(function.body)
    while stack:
        node = stack.pop()
        yield node
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                continue
            case ast.comprehension():
                stack.append(node.iter)
                stack.extend(node.ifs)
            case _:
                stack.extend(children(node))


def _node_binds_name(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Name(id=identifier, ctx=ast.Store() | ast.Del()):
            return identifier == name
        case (
            ast.FunctionDef(name=identifier)
            | ast.AsyncFunctionDef(name=identifier)
            | ast.ClassDef(name=identifier)
            | ast.ExceptHandler(name=identifier)
            | ast.MatchAs(name=identifier)
            | ast.MatchStar(name=identifier)
            | ast.MatchMapping(rest=identifier)
        ):
            return identifier == name
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            return any((alias.asname or alias.name.partition(".")[0]) == name for alias in aliases)
        case _:
            return False


def _comprehension_binds(generators: Sequence[ast.comprehension], name: str) -> bool:
    return any(
        isinstance(item, ast.Name) and item.id == name and isinstance(item.ctx, ast.Store)
        for generator in generators
        for item in walk_ast(generator.target)
    )


class SecurityResolver:
    def __init__(self, context: PythonFileContext, graph: FastapiAccessGraph, *, hops: int) -> None:
        self._context = context
        self._index = context.fastapi
        self._graph = graph
        self._mutated = graph.mutations(context)
        self._hops = hops

    def route_declares_security(self, route: Route) -> bool:
        return any(
            node is not None and self._declares(node, 0)
            for node in (route.keywords.get("dependencies"), route.inherited_dependencies)
        )

    def route_only_documents_credential(self, route: Route) -> bool:
        return any(
            resolved.owner.marker_only_documents_credential(resolved.call)
            for node in (route.keywords.get("dependencies"), route.inherited_dependencies)
            if node is not None
            for resolved in self.resolved_markers(node, 0)
        )

    def marker_declares_security(self, marker: ast.Call) -> bool:
        return self._is_security(marker, marker, annotation=False) and not self._admits_anyone(marker)

    def marker_only_documents_credential(self, marker: ast.Call) -> bool:
        return self._is_security(marker, marker, annotation=False) and self._admits_anyone(marker)

    def imported_markers(self, binding: ast.Name, depth: int) -> Iterator[_ResolvedMarker]:
        if binding not in self._mutated and (value := self._bound_value(binding)) is not None:
            yield from self.resolved_markers(value, depth + 1, allow_mutable=False)

    def declares(self, node: ast.expr) -> bool:
        return self._declares(node, 0)

    def parameters_declare_security(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        stub = _is_stub_body(function)
        for parameter in _paired_parameters(function):
            kind = self._parameter_security_kind(parameter)
            if kind is _SecurityKind.ENFORCING or (
                kind is _SecurityKind.OPTIONAL and (stub or _parameter_is_read(function, parameter.arg.arg))
            ):
                return True
        return False

    def unused_optional_security_parameter(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
        if _is_stub_body(function):
            return None
        for parameter in _paired_parameters(function):
            if self._parameter_security_kind(parameter) is _SecurityKind.OPTIONAL and not _parameter_is_read(
                function, parameter.arg.arg
            ):
                return parameter.arg.arg
        return None

    def _parameter_security_kind(self, parameter: _Parameter) -> _SecurityKind:
        annotation_kind = self._annotation_security_kind(parameter.arg.annotation, parameter.arg.annotation, 0)
        default_kind = (
            _SecurityKind.NONE
            if parameter.default is None
            else self._marker_security_kind(parameter.default, parameter.default, annotation=False)
        )
        return _strongest_security((annotation_kind, default_kind))

    def _marker_security_kind(self, node: ast.expr, at: ast.AST | None, *, annotation: bool) -> _SecurityKind:
        if not isinstance(node, ast.Call) or not self._is_security(node, at, annotation=annotation):
            return _SecurityKind.NONE
        return (
            _SecurityKind.OPTIONAL if self._admits_anyone(node, at, annotation=annotation) else _SecurityKind.ENFORCING
        )

    def _annotation_security_kind(self, annotation: ast.expr | None, at: ast.AST | None, depth: int) -> _SecurityKind:
        if annotation is None or depth > _MAX_ALIAS_DEPTH:
            return _SecurityKind.NONE
        match annotation:
            case ast.Constant() if isinstance(annotation.value, str):
                try:
                    parsed = ast.parse(annotation.value, mode="eval").body
                except SyntaxError:
                    return _SecurityKind.NONE
                return self._annotation_security_kind(parsed, at, depth + 1)
            case ast.Name() if at is not None:
                return self._alias_security_kind(annotation, at, depth)
            case ast.Subscript() if self.import_name(annotation.value, at, annotation=True) in {
                "typing.Annotated",
                "typing_extensions.Annotated",
            }:
                parts = annotation.slice.elts if isinstance(annotation.slice, ast.Tuple) else [annotation.slice]
                return _strongest_security(self._marker_security_kind(item, at, annotation=True) for item in parts[1:])
            case ast.Attribute() if at is not None:
                return self._imported_security_kind(annotation, at, depth)
            case _:
                return _SecurityKind.NONE

    def _alias_security_kind(self, annotation: ast.Name, at: ast.AST, depth: int) -> _SecurityKind:
        binding = self._context.static_resource_provenance.binding(annotation.id, at)
        value = None if binding is None else self._bound_value(binding)
        if value is not None:
            return self._annotation_security_kind(value, value, depth + 1)
        if isinstance(binding, ast.alias):
            imported = self._imported_security_kind(annotation, at, depth)
            if imported is not _SecurityKind.NONE:
                return imported
            return _SecurityKind.ENFORCING if self._index.is_imported_security_alias(annotation) else _SecurityKind.NONE
        return _SecurityKind.NONE

    def _imported_security_kind(self, annotation: ast.Name | ast.Attribute, at: ast.AST, depth: int) -> _SecurityKind:
        match self._graph.definition(self._context, annotation, at, annotation=True):
            case _Definition(context=context, binding=ast.Name() as binding):
                return SecurityResolver(context, self._graph, hops=self._hops).binding_security_kind(binding, depth + 1)
            case _:
                return _SecurityKind.NONE

    def _is_security(self, node: ast.expr, at: ast.AST | None, *, annotation: bool) -> bool:
        if not isinstance(node, ast.Call):
            return False
        match self.import_name(node.func, at, annotation=annotation):
            case "fastapi.Security" | "fastapi.param_functions.Security" | "fastapi.params.Security":
                return True
            case "fastapi.Depends" | "fastapi.param_functions.Depends" | "fastapi.params.Depends" if at is not None:
                dependency = node.args[0] if node.args else _keyword(node, "dependency")
                return dependency is not None and self._guards(dependency, at, annotation=annotation)
            case _:
                return False

    def _guards(self, dependency: ast.expr, at: ast.AST, *, annotation: bool) -> bool:
        if self._is_scheme(dependency, at, annotation=annotation):
            return True
        if (method := own_method(self._context, dependency)) is not None:
            return SecurityResolver(method.context, self._graph, hops=self._hops - 1).binding_declares(method.node, 0)
        found = self._graph.definition(self._context, dependency, at, annotation=annotation) or self._instance_call(
            dependency
        )
        return found is not None and SecurityResolver(found.context, self._graph, hops=self._hops - 1).binding_declares(
            found.binding, 0
        )

    def _instance_call(self, dependency: ast.expr) -> _Definition | None:
        match dependency:
            case ast.Attribute(value=ast.Name(id="self"), attr=name):
                owner = self._context.parents.get(dependency)
            case _:
                return None
        while owner is not None and not isinstance(owner, ast.ClassDef):
            owner = self._context.parents.get(owner)
        declared = None if owner is None else _attribute_annotation(owner, name)
        found = None if declared is None else self._graph.definition(self._context, declared, declared, annotation=True)
        if found is None or not isinstance(found.binding, ast.ClassDef):
            return None
        method = next(
            (item for item in found.binding.body if isinstance(item, _FUNCTIONS) and item.name == "__call__"), None
        )
        return None if method is None else _Definition(found.context, method)

    def binding_declares(self, binding: ast.AST, depth: int) -> bool:
        return self.binding_security_kind(binding, depth) is not _SecurityKind.NONE

    def binding_security_kind(self, binding: ast.AST, depth: int) -> _SecurityKind:
        match binding:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return (
                    _SecurityKind.ENFORCING
                    if self._hops >= 0 and (self.parameters_declare_security(binding) or self.rejects(binding))
                    else _SecurityKind.NONE
                )
            case ast.Name():
                if (value := self._bound_value(binding)) is None:
                    return _SecurityKind.NONE
                if self._is_scheme(value, value, annotation=False):
                    return (
                        _SecurityKind.OPTIONAL
                        if self._is_optional_scheme(value, value, annotation=False)
                        else _SecurityKind.ENFORCING
                    )
                return self._annotation_security_kind(value, value, depth)
            case _:
                return _SecurityKind.NONE

    def rejects(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        return self._hops >= 0 and any(self._denies(node) for node in _own_nodes(function))

    def _denies(self, node: ast.AST) -> bool:
        match node:
            case ast.Raise(exc=ast.expr() as value) | ast.Return(value=ast.expr() as value):
                return any(
                    self._index.status_code(part) in _DENIED_STATUSES
                    for part in walk_ast(value)
                    if isinstance(part, ast.expr)
                )
            case ast.Call(func=function):
                found = own_method(self._context, function) or self._graph.callee(self._context, function)
                return found is not None and SecurityResolver(found.context, self._graph, hops=self._hops - 1).rejects(
                    found.node
                )
            case _:
                return False

    def _is_scheme(self, node: ast.expr, at: ast.AST | None, *, annotation: bool) -> bool:
        if not isinstance(node, ast.Call):
            return False
        name = self.import_name(node.func, at, annotation=annotation) or ""
        return name.startswith("fastapi.security.") and name.rpartition(".")[2] in _SECURITY_SCHEMES

    def import_name(self, expression: ast.expr, at: ast.AST | None, *, annotation: bool) -> str | None:
        root = expression
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name) or at is None:
            return None
        provenance = self._context.static_resource_provenance
        binding = provenance.binding(root.id, at) if annotation else provenance.runtime_binding(root.id, at)
        if not isinstance(binding, ast.alias):
            return None
        return import_name_for_binding(expression, binding, self._context.parents.get(binding))

    def _declares(self, node: ast.expr, depth: int) -> bool:
        return any(
            resolved.owner.marker_declares_security(resolved.call) for resolved in self.resolved_markers(node, depth)
        )

    def _admits_anyone(self, marker: ast.Call, at: ast.AST | None = None, *, annotation: bool = False) -> bool:
        anchor = marker if at is None else at
        dependency = marker.args[0] if marker.args else _keyword(marker, "dependency")
        return dependency is not None and self._resolves_to_optional_scheme(
            dependency, anchor, annotation=annotation, depth=0
        )

    def _resolves_to_optional_scheme(
        self, expression: ast.expr, at: ast.AST | None, *, annotation: bool, depth: int
    ) -> bool:
        if depth > _MAX_ALIAS_DEPTH:
            return False
        if self._is_optional_scheme(expression, at, annotation=annotation):
            return True
        if (
            at is None
            or (found := self._graph.definition(self._context, expression, at, annotation=annotation)) is None
        ):
            return False
        owner = SecurityResolver(found.context, self._graph, hops=self._hops)
        value = owner._bound_value(found.binding)
        return value is not None and owner._resolves_to_optional_scheme(value, value, annotation=False, depth=depth + 1)

    def _is_optional_scheme(self, node: ast.expr, at: ast.AST | None, *, annotation: bool) -> bool:
        if not isinstance(node, ast.Call) or not self._is_scheme(node, at, annotation=annotation):
            return False
        auto_error = _keyword(node, "auto_error")
        return auto_error is not None and self._is_falsy_constant(auto_error, at, annotation=annotation, depth=0)

    def _is_falsy_constant(self, expression: ast.expr, at: ast.AST | None, *, annotation: bool, depth: int) -> bool:
        if depth > _MAX_ALIAS_DEPTH:
            return False
        match expression:
            case ast.Constant(value=value):
                return not value
            case ast.Name() | ast.Attribute() if at is not None:
                found = self._graph.definition(self._context, expression, at, annotation=annotation)
                if found is None:
                    return False
                owner = SecurityResolver(found.context, self._graph, hops=self._hops)
                value = owner._bound_value(found.binding)
                return value is not None and owner._is_falsy_constant(value, value, annotation=False, depth=depth + 1)
            case _:
                return False

    def resolved_markers(self, node: ast.expr, depth: int, *, allow_mutable: bool = True) -> Iterator[_ResolvedMarker]:
        if depth > _MAX_ALIAS_DEPTH:
            return
        match node:
            case ast.Call():
                yield _ResolvedMarker(self, node)
            case ast.Tuple(elts=items):
                for item in items:
                    yield from self.resolved_markers(item, depth + 1, allow_mutable=allow_mutable)
            case ast.List(elts=items) | ast.Set(elts=items) if allow_mutable:
                for item in items:
                    yield from self.resolved_markers(item, depth + 1, allow_mutable=allow_mutable)
            case ast.Starred(value=value):
                yield from self.resolved_markers(value, depth + 1, allow_mutable=allow_mutable)
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                yield from self.resolved_markers(left, depth + 1, allow_mutable=allow_mutable)
                yield from self.resolved_markers(right, depth + 1, allow_mutable=allow_mutable)
            case ast.Name(id=name):
                binding = self._context.static_resource_provenance.runtime_binding(name, node)
                if binding is None or binding in self._mutated:
                    return
                if isinstance(binding, ast.alias):
                    yield from self._imported_markers(node, depth)
                elif (value := self._bound_value(binding)) is not None:
                    yield from self.resolved_markers(value, depth + 1, allow_mutable=allow_mutable)
            case ast.Attribute():
                yield from self._imported_markers(node, depth)
            case _:
                pass

    def _imported_markers(self, node: ast.Name | ast.Attribute, depth: int) -> Iterator[_ResolvedMarker]:
        match self._graph.definition(self._context, node, node, annotation=False):
            case _Definition(context=context, binding=ast.Name() as binding):
                yield from SecurityResolver(context, self._graph, hops=self._hops).imported_markers(binding, depth)
            case _:
                pass

    def _bound_value(self, binding: ast.AST) -> ast.expr | None:
        statement = self._context.parents.get(binding)
        if not isinstance(binding, ast.Name) or not isinstance(statement, ast.Assign | ast.AnnAssign | ast.TypeAlias):
            return None
        if isinstance(statement, ast.Assign) and len(statement.targets) != 1:
            return None
        return statement.value
