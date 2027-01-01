import ast
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._annotation_semantics import module_rebindings, scope_bound_names
from sarj_python_lint.rules._ast_index import nodes
from sarj_python_lint.rules._ast_names import parameters_with_defaults, root_name, terminal_name
from sarj_python_lint.rules._binding_inventory import BindingInventory
from sarj_python_lint.rules._fastapi import FastapiIndex, path_parameters, route_path
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._domain_boundaries import Function
    from sarj_python_lint.rules._first_party import FirstPartyFacts
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_FASTAPI_WORD: Final = "fastapi"
_SURFACE_WORDS: Final = ("Annotated", "dependencies")
_MARKER_WORDS: Final = ("Depends", "Security")
_ANNOTATED: Final = frozenset(f"{source}.Annotated" for source in TYPING_SOURCES)
_FINAL: Final = frozenset(f"{source}.final" for source in TYPING_SOURCES)
_DEPENDENCIES: Final = frozenset(
    f"{module}.{marker}"
    for module in ("fastapi", "fastapi.param_functions", "fastapi.params")
    for marker in _MARKER_WORDS
)
_MARKERS: Final = frozenset({"Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security"})
_MIN_HANDLERS: Final = 3
_MAX_ALIAS_HOPS: Final = 4
_MESSAGE: Final = "This dependency annotation repeats across routes. Define and import one shared annotation."
_DEPENDENCY_MESSAGE: Final = (
    "This route dependency repeats across routes. Define and import one shared dependency, or set it on the router."
)
_LOCAL_DEPENDENCY_MESSAGE: Final = (
    "This route dependency repeats across routes in this scope. Define it once, or set it on the router."
)
_BASE: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/params.py": "class ItemKey: ...\n\ndef item_key() -> ItemKey: ...\n",
}
_ROUTER: Final = """\
from typing import Annotated

from fastapi import APIRouter, Depends

from app.params import ItemKey, item_key

router = APIRouter()

@router.get("/first")
def first(key: {annotation}): ...

@router.get("/second")
def second(key: {annotation}): ...

@router.get("/third")
def third(key: {annotation}): ...
"""
_INLINE: Final = "Annotated[ItemKey, Depends(item_key)]"
_SHARED: Final = _ROUTER.replace("router = APIRouter()", f"ItemKeyParam = {_INLINE}\nrouter = APIRouter()").format(
    annotation="ItemKeyParam"
)
_DEP_ROUTER: Final = """\
from fastapi import APIRouter, Security

from app.params import item_key

router = APIRouter()

@router.get("/first", dependencies=[{dependency}])
def first(): ...

@router.get("/second", dependencies=[{dependency}])
def second(): ...

@router.get("/third", dependencies=[{dependency}])
def third(): ...
"""
_INLINE_DEP: Final = "Security(item_key)"
_SHARED_DEP: Final = _DEP_ROUTER.replace(
    "router = APIRouter()", f"ITEM_ACCESS = {_INLINE_DEP}\nrouter = APIRouter()"
).format(dependency="ITEM_ACCESS")


class _Argument(NamedTuple):
    keyword: str | None
    value: str
    attribute_owner: str | None


class _Provider(NamedTuple):
    name: str
    factory_arguments: tuple[_Argument, ...] | None


class _ScopeKey(NamedTuple):
    path: Path
    line: int
    column: int


class _Contract(NamedTuple):
    marker: str
    value_type: str | None
    provider: _Provider
    local_scope: _ScopeKey | None = None


@dataclass(frozen=True, slots=True)
class _Binding:
    scope: ast.AST
    node: ast.AST


@dataclass(frozen=True, slots=True)
class _SymbolDefinition:
    tree: ast.Module
    name: str


@dataclass(frozen=True, slots=True)
class _RouteAnnotation:
    contract: _Contract
    expression: ast.expr
    handler: ast.AST
    fallback: _Contract | None = None


class _Location(NamedTuple):
    path: Path
    line: int
    column: int
    message: str


_OCCURRENCES: WeakKeyDictionary[ProjectIndexSet, Mapping[Path, tuple[_Location, ...]]] = WeakKeyDictionary()


@final
class NoRepeatedRouteDependencyAnnotation(ProjectRule):
    id = "no-repeated-route-dependency-annotation"
    code = "SARJ859"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give an identical FastAPI route dependency or dependency annotation used by several routes one shared definition.",
        rationale="Copies can drift independently. Changing whether a dependency uses the request cache, for example, can cause one route to call the provider twice while the others reuse its result.",
        remediation="Define a named Annotated contract or shared dependency constant beside the provider, or in an API module the routes can use, import it by name, and reuse it across routes (or attach a shared dependency to the router). Keep the provider and metadata the same.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Compares three or more distinct handlers within a Python distribution. Recognizes FastAPI decorators on directly constructed routers and direct add_api_route registrations of methods on the same instance.",
            "For parameter annotations, requires static paths and router constructor prefixes with every placeholder declared as a direct handler parameter. Moving an annotation that supplies a path parameter itself can hide the parameter from source-based checks.",
            "Compares a called provider factory only when it is undecorated and its body only defines and returns one function without nonlocal variables or calls in its defaults, and with only FastAPI markers called in its annotations. Routes that share another factory result could start to share its state.",
            "Only compares inline parameter annotations and route dependencies=[...] items with one Depends or Security call whose sole positional argument is a module-level function defined in the source tree, a single-assigned local or module alias of one, or a call to one whose arguments are constants, module-level names, or attributes of a class defined in the source tree, such as an enum member. Within one function scope, route dependencies=[...] items whose sole argument is an unmutated single-assigned local variable or parameter, or an unrebound attribute of a plain router class set in __init__ or defined as an undecorated method, are also grouped within that scope. Parameter annotations also require the annotated type to be defined in the source tree. Named aliases, parameter defaults, other metadata and dependency options, such as security scopes, are left alone. Depends and Security declarations, and parameter annotations versus route dependencies=[...] items, are compared separately.",
        ),
        examples={
            "repeated-annotation": RuleExample(
                title="Three routes repeat the same dependency",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, "app/router.py": _ROUTER.format(annotation=_INLINE)},
                focus_path="app/router.py",
                expected_count=2,
                public=True,
            ),
            "shared-annotation": RuleExample(
                title="Routes use one named dependency annotation",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, "app/router.py": _SHARED},
                focus_path="app/router.py",
                expected_count=0,
                public=True,
            ),
            "repeated-route-dependency": RuleExample(
                title="Three routes repeat the same decorator dependency",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, "app/router.py": _DEP_ROUTER.format(dependency=_INLINE_DEP)},
                focus_path="app/router.py",
                expected_count=2,
                scenario="route-dependencies",
                public=True,
            ),
            "shared-route-dependency": RuleExample(
                title="Routes use one shared decorator dependency",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, "app/router.py": _SHARED_DEP},
                focus_path="app/router.py",
                expected_count=0,
                scenario="route-dependencies",
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = context.session.project
        if (
            project is None
            or context.tree is None
            or context.generated
            or not _has_candidate_words(context.source)
            or (unit := project.unit(context.path)) is None
        ):
            return []
        occurrences = _occurrences(project, context.session.first_party)
        return [
            Diagnostic(context.path, item.line, item.column, self.code, item.message, severity=Severity.WARNING)
            for item in occurrences.get(unit.path, ())
        ]


def _has_candidate_words(source: str) -> bool:
    return (
        _FASTAPI_WORD in source
        and any(word in source for word in _SURFACE_WORDS)
        and any(word in source for word in _MARKER_WORDS)
    )


def _occurrences(project: ProjectIndexSet, facts: FirstPartyFacts) -> Mapping[Path, tuple[_Location, ...]]:
    if (cached := _OCCURRENCES.get(project)) is not None:
        return cached
    groups = _grouped_occurrences(project, facts)
    by_path: dict[Path, list[_Location]] = defaultdict(list)
    for contracts in groups.values():
        for items in contracts.values():
            if len(items) >= _MIN_HANDLERS:
                for item in sorted(items)[1:]:
                    by_path[item.path].append(item)
    result = {path: tuple(sorted(items)) for path, items in by_path.items()}
    _OCCURRENCES[project] = result
    return result


def _grouped_occurrences(
    project: ProjectIndexSet, facts: FirstPartyFacts
) -> Mapping[Path, Mapping[_Contract, list[_Location]]]:
    groups: dict[Path, dict[_Contract, list[_Location]]] = defaultdict(lambda: defaultdict(list))
    for unit in project.source_units:
        if (
            _candidate_unit(project, unit)
            and (root := distribution_root(unit.path, facts=facts)) is not None
            and (tree := unit.tree_without_keeping_it()) is not None
        ):
            seen_per_handler: dict[ast.AST, set[_Contract]] = defaultdict(set)
            for annotation in _RouteAnnotations(tree, unit.module, unit.path).read():
                contract = _effective_contract(project, annotation)
                if contract is None or contract in seen_per_handler[annotation.handler]:
                    continue
                seen_per_handler[annotation.handler].add(contract)
                expression = annotation.expression
                message = _message_for_contract(contract)
                groups[root][contract].append(
                    _Location(unit.path, expression.lineno, expression.col_offset + 1, message)
                )
    return groups


def _effective_contract(project: ProjectIndexSet, annotation: _RouteAnnotation) -> _Contract | None:
    if annotation.contract.local_scope is not None or _declared_in_project(project, annotation.contract):
        return annotation.contract
    return annotation.fallback


def _message_for_contract(contract: _Contract) -> str:
    if contract.local_scope is not None:
        return _LOCAL_DEPENDENCY_MESSAGE
    return _DEPENDENCY_MESSAGE if contract.value_type is None else _MESSAGE


def _candidate_unit(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        unit.path.suffix == ".py"
        and not is_test_path(unit.path)
        and not is_test_support_path(unit.path)
        and project.unit_may_contain_all(unit, (_FASTAPI_WORD,))
        and project.unit_may_contain_any(unit, _SURFACE_WORDS)
        and project.unit_may_contain_any(unit, _MARKER_WORDS)
        and not project.is_generated_unit(unit)
    )


def _declared_in_project(project: ProjectIndexSet, contract: _Contract) -> bool:
    if not _provider_is_shareable(project, contract.provider):
        return False
    if contract.value_type is None:
        return True
    value_type = _definition_module(project, contract.value_type)
    return (
        value_type is not None
        and value_type.name in scope_bound_names(value_type.tree.body)
        and value_type.name not in module_rebindings(value_type.tree)
    )


def _provider_is_shareable(project: ProjectIndexSet, provider: _Provider) -> bool:
    definition = _definition_module(project, provider.name)
    if definition is None or definition.name in module_rebindings(definition.tree):
        return False
    function = _module_function(definition)
    return function is not None and (
        provider.factory_arguments is None
        or (
            _only_returns_a_function(function)
            and all(
                argument.attribute_owner is None or _is_class(project, argument.attribute_owner)
                for argument in provider.factory_arguments
            )
        )
    )


def _is_class(project: ProjectIndexSet, qualified: str) -> bool:
    definition = _definition_module(project, qualified)
    return definition is not None and any(
        isinstance(item, ast.ClassDef) and item.name == definition.name for item in definition.tree.body
    )


def _definition_module(project: ProjectIndexSet, qualified: str) -> _SymbolDefinition | None:
    module, _, name = qualified.rpartition(".")
    unit = project.source_unit(module)
    if unit is None or (tree := unit.tree) is None:
        return None
    return _SymbolDefinition(tree, name)


def _module_function(definition: _SymbolDefinition) -> Function | None:
    return next(
        (item for item in definition.tree.body if isinstance(item, _FUNCTIONS) and item.name == definition.name), None
    )


def _only_returns_a_function(factory: Function) -> bool:
    if isinstance(factory, ast.AsyncFunctionDef) or factory.decorator_list:
        return False
    body = factory.body[1:] if ast.get_docstring(factory, clean=False) is not None else factory.body
    match body:
        case [
            (ast.FunctionDef() | ast.AsyncFunctionDef()) as inner,
            ast.Return(value=ast.Name(id=returned)),
        ]:
            return (
                returned == inner.name
                and not inner.decorator_list
                and all(
                    (default is None or isinstance(default, (ast.Constant, ast.Name, ast.Attribute)))
                    and (parameter.annotation is None or _only_calls_markers(parameter.annotation))
                    for parameter, default in parameters_with_defaults(inner.args)
                )
                and not any(True for _ in nodes(inner, ast.Nonlocal))
            )
        case _:
            return False


def _only_calls_markers(annotation: ast.expr) -> bool:
    return all(terminal_name(call.func) in _MARKERS for call in nodes(annotation, ast.Call))


class _RouteAnnotations:
    def __init__(self, tree: ast.Module, module: str | None, path: Path) -> None:
        self.tree = tree
        self.module = module
        self.path = path
        self.fastapi = FastapiIndex(tree)
        self.bindings = BindingInventory.from_tree(tree)

    def read(self) -> Iterator[_RouteAnnotation]:
        if self.bindings.wildcard:
            return
        registered = self._registered_methods()
        for function in nodes(self.tree, *_FUNCTIONS):
            decorator_routes = [route.decorator for route in self.fastapi.routes(function)]
            explicit_routes = registered.get(function, [])
            routes = [*decorator_routes, *explicit_routes]
            if not routes:
                continue
            scope = self.bindings.scope(function)
            yield from self._route_dependencies(function, decorator_routes, explicit_routes, scope)
            yield from self._parameter_annotations(function, routes, scope)

    def _route_dependencies(
        self,
        handler: Function,
        decorator_routes: Sequence[ast.Call],
        explicit_routes: Sequence[ast.Call],
        scope: ast.AST | None,
    ) -> Iterator[_RouteAnnotation]:
        scoped_routes = [
            *((route, scope) for route in decorator_routes),
            *((route, self.bindings.scope(route)) for route in explicit_routes),
        ]
        for route, route_scope in scoped_routes:
            if not isinstance(route.func, ast.Attribute) or self._router_constructor(route.func.value) is None:
                continue
            for item in _route_dependency_items(route):
                if (annotation := self._dependency_annotation(handler, item, route_scope)) is not None:
                    yield annotation

    def _parameter_annotations(
        self, function: Function, routes: Sequence[ast.Call], scope: ast.AST | None
    ) -> Iterator[_RouteAnnotation]:
        if function.type_params:
            return
        parameters = parameters_with_defaults(function.args)
        direct_names = {parameter.arg for parameter, _ in parameters}
        if not all(self._exposes_route_path(route, direct_names) for route in routes):
            return
        for parameter, default in parameters:
            annotation = parameter.annotation
            if (
                default is None
                and annotation is not None
                and (contract := self._contract(annotation, scope)) is not None
            ):
                yield _RouteAnnotation(contract, annotation, function)

    def _binding(self, name: str, scope: ast.AST | None) -> _Binding | None:
        if name in self.bindings.mutated or name in self.bindings.external_bindings:
            return None
        defining_scope = scope
        while scope is not None:
            if isinstance(scope, (*_FUNCTIONS, ast.ClassDef)) and name in _type_parameter_names(scope):
                return None
            if scope is defining_scope or not isinstance(scope, ast.ClassDef):
                candidates = self.bindings.bindings.get(scope, {}).get(name, ())
                if candidates:
                    return _Binding(scope, candidates[0]) if len(candidates) == 1 else None
            scope = self.bindings.scope(scope)
        return None

    def _imported_name(self, expression: ast.expr, scope: ast.AST | None) -> str | None:
        name = root_name(expression)
        binding = self._binding(name, scope) if name is not None else None
        if binding is not None and binding.scope is self.tree and isinstance(binding.node, ast.alias):
            statement = self.bindings.parents.get(binding.node)
            if (
                isinstance(statement, (ast.Import, ast.ImportFrom))
                and self.bindings.parents.get(statement) is self.tree
            ):
                return self.fastapi.imports.resolved_qualified_name(expression)
        return None

    def _qualified_name(self, expression: ast.expr, scope: ast.AST | None) -> str | None:
        if (imported := self._imported_name(expression, scope)) is not None:
            return imported
        name = root_name(expression)
        binding = self._binding(name, scope) if name is not None else None
        if (
            self.module is None
            or binding is None
            or binding.scope is not self.tree
            or isinstance(binding.node, ast.alias)
        ):
            return None
        return f"{self.module}.{ast.unparse(expression)}"

    def _contract(self, annotation: ast.expr, scope: ast.AST | None) -> _Contract | None:
        if not isinstance(annotation, ast.Subscript) or self._imported_name(annotation.value, scope) not in _ANNOTATED:
            return None
        parts = self.fastapi.annotated_parts(annotation)
        if parts is None or len(parts.metadata) != 1:
            return None
        marker = self.fastapi.marker(parts.metadata[0])
        if (
            marker is None
            or (dependency := self._imported_name(marker.call.func, scope)) not in _DEPENDENCIES
            or marker.call.keywords
            or len(marker.call.args) != 1
        ):
            return None
        value_type = self._qualified_name(parts.value, scope)
        provider = self._provider(marker.call.args[0], scope)
        if dependency is None or value_type is None or provider is None:
            return None
        return _Contract(dependency.rpartition(".")[2], value_type, provider)

    def _dependency_annotation(
        self, handler: Function, item: ast.expr, scope: ast.AST | None
    ) -> _RouteAnnotation | None:
        marker = self.fastapi.marker(item)
        if (
            marker is None
            or (dependency := self._imported_name(marker.call.func, scope)) not in _DEPENDENCIES
            or marker.call.keywords
            or len(marker.call.args) != 1
        ):
            return None
        marker_name = dependency.rpartition(".")[2]
        argument = marker.call.args[0]
        local_contract = self._local_dependency_contract(marker_name, argument, scope)
        if (provider := self._provider(argument, scope)) is not None:
            return _RouteAnnotation(_Contract(marker_name, None, provider), item, handler, fallback=local_contract)
        return _RouteAnnotation(local_contract, item, handler) if local_contract is not None else None

    def _local_dependency_contract(
        self, marker_name: str, argument: ast.expr, scope: ast.AST | None
    ) -> _Contract | None:
        if not isinstance(scope, _FUNCTIONS):
            return None
        scope_key = _ScopeKey(self.path, scope.lineno, scope.col_offset)
        match argument:
            case ast.Name(id=name):
                binding = self._binding(name, scope)
                if binding is not None and binding.scope is scope and self._is_unconditional_local(binding, argument):
                    return _Contract(marker_name, None, _Provider(f"local:{name}", None), scope_key)
            case ast.Attribute(value=ast.Name(id=owner_name), attr=attr):
                if self._is_stable_instance_provider(scope, owner_name, attr):
                    return _Contract(marker_name, None, _Provider(f"self.{attr}", None), scope_key)
            case _:
                pass
        return None

    def _is_unconditional_local(self, binding: _Binding, use: ast.expr) -> bool:
        if isinstance(binding.node, ast.arg):
            return True
        if isinstance(binding.node, _FUNCTIONS):
            return self.bindings.parents.get(binding.node) is binding.scope and (
                binding.node.lineno,
                binding.node.col_offset,
            ) < (use.lineno, use.col_offset)
        return self._assigned_value_in_scope(binding, use) is not None

    def _assigned_value_in_scope(self, binding: _Binding, use: ast.expr) -> ast.expr | None:
        assignment = self.bindings.parents.get(binding.node)
        match assignment:
            case (
                ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=ast.expr() as value)
            ) if (
                target is binding.node
                and self.bindings.parents.get(assignment) is binding.scope
                and (assignment.lineno, assignment.col_offset) < (use.lineno, use.col_offset)
            ):
                return value
            case _:
                return None

    def _is_stable_instance_provider(self, method: Function, owner_name: str, attr: str) -> bool:
        owner = self.bindings.parents.get(method)
        if not isinstance(owner, ast.ClassDef) or method.name == "__init__" or method.decorator_list:
            return False
        owner_scope = self.bindings.scope(owner)
        if (
            owner.bases
            or owner.keywords
            or not all(self._imported_name(decorator, owner_scope) in _FINAL for decorator in owner.decorator_list)
        ):
            return False
        positional = (*method.args.posonlyargs, *method.args.args)
        if (
            not positional
            or positional[0].arg != owner_name
            or owner_name in self.bindings.external_bindings
            or len(self.bindings.bindings.get(method, {}).get(owner_name, ())) != 1
        ):
            return False
        return _stable_class_attribute(owner, attr, self.bindings)

    def _provider(
        self, expression: ast.expr, scope: ast.AST | None, seen: frozenset[ast.AST] = frozenset()
    ) -> _Provider | None:
        if isinstance(expression, ast.Name) and len(seen) < _MAX_ALIAS_HOPS:
            binding = self._binding(expression.id, scope)
            if (
                binding is not None
                and binding.node not in seen
                and isinstance(binding.scope, (ast.Module, *_FUNCTIONS))
                and (assigned := self._assigned_value_in_scope(binding, expression)) is not None
            ):
                return self._provider(assigned, binding.scope, seen | {binding.node})
        if not isinstance(expression, ast.Call):
            name = self._qualified_name(expression, scope)
            return _Provider(name, None) if name is not None else None
        if (factory := self._qualified_name(expression.func, scope)) is None:
            return None
        arguments: list[_Argument] = []
        for keyword in [*(ast.keyword(None, item) for item in expression.args), *expression.keywords]:
            if (argument := self._argument(keyword, scope)) is None:
                return None
            arguments.append(argument)
        return _Provider(factory, tuple(arguments))

    def _argument(self, keyword: ast.keyword, scope: ast.AST | None) -> _Argument | None:
        value = keyword.value
        if isinstance(value, ast.Constant):
            return _Argument(keyword.arg, repr(value.value), None)
        name = self._qualified_name(value, scope)
        if name is None and isinstance(value, ast.Attribute):
            owner = self._qualified_name(value.value, scope)
            name = f"{owner}.{value.attr}" if owner is not None else None
        if name is None:
            return None
        return _Argument(keyword.arg, name, name.rpartition(".")[0] if isinstance(value, ast.Attribute) else None)

    def _exposes_route_path(self, route: ast.Call, names: set[str]) -> bool:
        if (
            not isinstance(route.func, ast.Attribute)
            or (constructor := self._router_constructor(route.func.value)) is None
            or (path := route_path(route)) is None
            or any(item.arg is None for item in constructor.keywords)
        ):
            return False
        for keyword in constructor.keywords:
            if keyword.arg == "prefix":
                if not isinstance(keyword.value, ast.Constant) or not isinstance(keyword.value.value, str):
                    return False
                return path_parameters(keyword.value.value + path) <= names
        return path_parameters(path) <= names

    def _router_constructor(self, receiver: ast.expr) -> ast.Call | None:
        if (
            not isinstance(receiver, ast.Name)
            or (binding := self._binding(receiver.id, self.bindings.scope(receiver))) is None
        ):
            return None
        assignment = self.bindings.parents.get(binding.node)
        match assignment:
            case (
                ast.Assign(targets=[target], value=ast.Call() as constructor)
                | ast.AnnAssign(target=target, value=ast.Call() as constructor)
            ) if (
                target is binding.node
                and self.bindings.parents.get(assignment) is binding.scope
                and (assignment.lineno, assignment.col_offset) < (receiver.lineno, receiver.col_offset)
                and self._imported_name(constructor.func, self.bindings.scope(constructor)) is not None
                and self.fastapi.constructor_kind(constructor) is not None
            ):
                return constructor
            case _:
                return None

    def _registered_methods(self) -> dict[Function, list[ast.Call]]:
        registered: dict[Function, list[ast.Call]] = defaultdict(list)
        for owner in nodes(self.tree, ast.ClassDef):
            methods = [item for item in owner.body if isinstance(item, _FUNCTIONS) and not item.decorator_list]
            endpoints = {method.name: method for method in methods}
            for call in _registration_calls(methods):
                name = _endpoint_name(call)
                if (
                    name is not None
                    and (endpoint := endpoints.get(name)) is not None
                    and _stable_method(owner, endpoint)
                ):
                    registered[endpoint].append(call)
        return registered


def _route_dependency_items(route: ast.Call) -> Sequence[ast.expr]:
    dependencies = next((item.value for item in route.keywords if item.arg == "dependencies"), None)
    return dependencies.elts if isinstance(dependencies, (ast.List, ast.Tuple)) else ()


def _type_parameter_names(scope: Function | ast.ClassDef) -> frozenset[str]:
    return frozenset(
        item.name for item in scope.type_params if isinstance(item, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
    )


def _registration_calls(methods: Sequence[Function]) -> Iterator[ast.Call]:
    for method in methods:
        positional = (*method.args.posonlyargs, *method.args.args)
        if not positional or positional[0].arg != "self" or "self" in scope_bound_names(method.body):
            continue
        for statement in method.body:
            match statement:
                case ast.Expr(value=ast.Call(func=ast.Attribute(attr="add_api_route")) as call):
                    yield call
                case _:
                    continue


def _endpoint_name(call: ast.Call) -> str | None:
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(item.arg is None for item in call.keywords):
        return None
    match call.args:
        case [_, endpoint, *_]:
            pass
        case _:
            endpoint = next((item.value for item in call.keywords if item.arg == "endpoint"), None)
    match endpoint:
        case ast.Attribute(value=ast.Name(id="self"), attr=name):
            return name
        case _:
            return None


def _stable_method(owner: ast.ClassDef, endpoint: Function) -> bool:
    return not any(
        endpoint.name in scope_bound_names([statement]) for statement in owner.body if statement is not endpoint
    ) and not any(
        isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and node.attr == endpoint.name
        and isinstance(node.ctx, (ast.Store, ast.Del))
        for node in nodes(owner, ast.Attribute)
    )


def _attribute_writes(root: ast.AST, attr: str) -> list[ast.Attribute]:
    return [
        node for node in nodes(root, ast.Attribute) if node.attr == attr and isinstance(node.ctx, (ast.Store, ast.Del))
    ]


def _stable_class_attribute(owner: ast.ClassDef, attr: str, bindings: BindingInventory) -> bool:
    if _has_dynamic_attribute_access(owner, attr):
        return False
    class_defs = [stmt for stmt in owner.body if attr in scope_bound_names([stmt])]
    if class_defs:
        return (
            len(class_defs) == 1
            and isinstance(class_defs[0], _FUNCTIONS)
            and not class_defs[0].decorator_list
            and not _attribute_writes(owner, attr)
        )
    return _assigned_only_in_init(owner, attr, bindings)


def _has_dynamic_attribute_access(owner: ast.ClassDef, attr: str) -> bool:
    if {"__getattr__", "__getattribute__"} & scope_bound_names(owner.body) or any(
        terminal_name(call.func) in {"setattr", "delattr", "__setattr__", "__delattr__"}
        for call in nodes(owner, ast.Call)
    ):
        return True
    return any(node.attr == "__dict__" or _mutates_nested_attribute(node, attr) for node in nodes(owner, ast.Attribute))


def _assigned_only_in_init(owner: ast.ClassDef, attr: str, bindings: BindingInventory) -> bool:
    init = next((stmt for stmt in owner.body if isinstance(stmt, _FUNCTIONS) and stmt.name == "__init__"), None)
    if init is None or init.decorator_list:
        return False
    init_pos = (*init.args.posonlyargs, *init.args.args)
    if not init_pos:
        return False
    init_self = init_pos[0].arg
    init_writes = [node for node in _attribute_writes(init, attr) if bindings.scope(node) is init]
    if not init_writes or not all(
        isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name) and node.value.id == init_self
        for node in init_writes
    ):
        return False
    return len(_attribute_writes(owner, attr)) == len(init_writes)


def _mutates_nested_attribute(node: ast.Attribute, attr: str) -> bool:
    if not isinstance(node.ctx, (ast.Store, ast.Del)):
        return False
    current = node.value
    while isinstance(current, ast.Attribute):
        if current.attr == attr:
            return True
        current = current.value
    return False
