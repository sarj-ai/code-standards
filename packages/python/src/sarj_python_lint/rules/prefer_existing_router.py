import ast
from collections import Counter, defaultdict
from itertools import takewhile
import re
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import (
    assigned_names,
    assigned_values,
    parameters_with_defaults,
    unqualified_name,
)
from sarj_python_lint.rules._fastapi import HTTP_METHODS, FastapiIndex, route_path
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._router_registrations import literal_tags, router_registrations


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit
    from sarj_python_lint.rules._router_registrations import RouterRegistration


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_MARKERS: Final = frozenset({"Depends", "Security"})
_OTHER_REGISTRATIONS: Final = frozenset(
    {"add_api_route", "add_api_websocket_route", "add_route", "include_router", "mount", "websocket"}
)
_VERSION_SEGMENT: Final = re.compile(r"api|v\d+|alpha|beta")
_ROUTE: Final = re.compile(r"@\s*[\w.]+\.(?:get|post|put|patch|delete|options|head|trace|api_route)\s*\(")
_ROUTE_BYTES: Final = re.compile(rb"@\s*[\w.]+\.(?:get|post|put|patch|delete|options|head|trace|api_route)\s*\(")
_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/access.py": "def staff_only() -> None:\n    pass\n\n\ndef customer() -> None:\n    pass\n",
    "app/routers/__init__.py": '"""Routers."""\n',
    "app/routers/invoices.py": (
        "from fastapi import APIRouter, Security\n\nfrom app.access import staff_only\n\n\n"
        "class InvoiceRouter:\n    def __init__(self, store) -> None:\n        self.store = store\n\n"
        "    def build(self) -> APIRouter:\n        router = APIRouter(prefix='/v1/invoices')\n\n"
        "        @router.get('', dependencies=[Security(staff_only)])\n"
        "        async def list_invoices() -> InvoiceList:\n            return await self.store.list()\n\n"
        "        @router.get('/{invoice_id}', dependencies=[Security(staff_only)])\n"
        "        async def get_invoice(invoice_id: str) -> Invoice:\n"
        "            return await self.store.get(invoice_id)\n\n        return router\n"
    ),
}
_FOCUS: Final = "app/routers/invoice_totals.py"
_SEPARATE: Final = (
    "from fastapi import APIRouter, Security\n\nfrom app.access import staff_only\n\n\n"
    "class InvoiceTotalsRouter:\n    def __init__(self, store) -> None:\n        self.store = store\n\n"
    "    def build(self) -> APIRouter:\n        router = APIRouter(prefix='/v1/invoices')\n\n"
    "        @router.get('/totals', dependencies=[Security(staff_only)])\n"
    "        async def get_totals() -> InvoiceTotals:\n            return await self.store.totals()\n\n"
    "        return router\n"
)
_SWITCHED: Final = _SEPARATE.replace("(staff_only)", "(self.staff_when_enabled)")
_FOR_CUSTOMERS: Final = _SEPARATE.replace("staff_only\n", "customer\n\n_account_holder = customer\n").replace(
    "(staff_only)", "(_account_holder)"
)
_MAIN: Final = (
    "from fastapi import FastAPI\n\nfrom app.routers.invoice_totals import InvoiceTotalsRouter\n"
    "from app.routers.invoices import InvoiceRouter\n\n\n"
    "def create_app(store) -> FastAPI:\n    app = FastAPI()\n"
    "    app.include_router(InvoiceRouter(store).build(), tags=['invoices'])\n"
    "    app.include_router(InvoiceTotalsRouter(store).build(), tags=['invoices'])\n    return app\n"
)
_MAIN_WITH_TWO_TAGS: Final = _MAIN.replace(
    "InvoiceTotalsRouter(store).build(), tags=['invoices']", "InvoiceTotalsRouter(store).build(), tags=['totals']"
)


class _Route(NamedTuple):
    path: str
    guards: frozenset[str] | None
    listed: frozenset[str]
    functions: frozenset[str] | None


class _Router(NamedTuple):
    construction: ast.Call
    prefix: str
    guards: frozenset[str] | None
    functions: frozenset[str] | None
    listed: frozenset[str] = frozenset()
    tags: frozenset[str] | None = None
    in_schema: str = "True"


class _Decorated(NamedTuple):
    function: ast.FunctionDef | ast.AsyncFunctionDef
    decorator: ast.Call
    receiver: str


class _RouterModule(NamedTuple):
    path: Path
    router: _Router
    routes: tuple[_Route, ...]
    registers_elsewhere: bool


_MODULES: WeakKeyDictionary[ProjectIndexSet, Mapping[Path, Sequence[_RouterModule]]] = WeakKeyDictionary()


@final
class PreferExistingRouter(ProjectRule):
    id = "prefer-existing-router"
    code = "SARJ834"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Add a route to the router that already serves its resource behind the same access check or tag.",
        rationale=(
            "A new router module for one route repeats the prefix, the access check, the constructor and the "
            "registration of a router that exists. Readers then have to look in several files to see what a resource "
            "offers, and a later change to its access check has to reach each of them."
        ),
        remediation=(
            "Move the route into the named router and delete the module. When the route is meant to stay apart, "
            "suppress the finding and say why."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only a module whose single router has exactly one decorated route is reported, and only against a "
                "router module in the same directory. Modules that also use add_api_route, include_router or a "
                "similar call are not reported."
            ),
            (
                "The resource is the router's literal prefix without version segments such as /api/v1. Without such "
                "a prefix it is the first segment of the route's path, and both routers must then carry the same "
                "access check themselves, in dependencies= or in the function that builds them."
            ),
            (
                "Access checks are the dependencies passed to Depends and Security. All of them must be imported "
                "names, and the route's set must equal that of a route in the other router. A dependency that is "
                "local, read from self or hidden in an imported annotation cannot be compared. "
                "The same holds for Depends() without a function and for Security with scopes."
            ),
            (
                "When the access checks cannot be compared, the module is reported only if the application lists both "
                "routers together: the same literal prefix and tags, one include_router call each on the same application "
                "in the same function, equal other options there and the same include_in_schema. The existing router must not carry a "
                "dependency of its own that the new route does not name. Nothing is reported when both modules show which "
                "imported functions make their checks and the new route uses one that no route of the existing router "
                "uses. A check built from a parameter, such as require_flag(self.enabled), counts as unknown there. The access checks may still differ, so keep them on the route when it moves."
            ),
            (
                "The other router must have at least two routes. When the access checks are compared and all of those "
                "routes lie below one named part of the resource, such as /{invoice_id}/lines, the new route must lie "
                "there too."
            ),
            "Whether the existing router has grown too large to take the route is not judged.",
        ),
        examples={
            "one-route-router": RuleExample(
                title="One more invoice route gets its own router",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, _FOCUS: _SEPARATE},
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
            ),
            "same-tag": RuleExample(
                title="A switch hides the access check, but both routers are listed under one tag",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, "app/main.py": _MAIN, _FOCUS: _SWITCHED},
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
                scenario="one-tag",
            ),
            "other-tag": RuleExample(
                title="The application lists the route under a tag of its own",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, "app/main.py": _MAIN_WITH_TWO_TAGS, _FOCUS: _SWITCHED},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
                scenario="one-tag",
            ),
            "different-access": RuleExample(
                title="The route is for customers and the existing router is for staff",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, _FOCUS: _SEPARATE.replace("staff_only", "customer")},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
            ),
            "different-named-access": RuleExample(
                title="The access check has a local name, and no route of the existing router uses it",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, "app/main.py": _MAIN, _FOCUS: _FOR_CUSTOMERS},
                focus_path=_FOCUS,
                expected_count=0,
                public=False,
            ),
            "different-resource": RuleExample(
                title="The route belongs to another resource",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, _FOCUS: _SEPARATE.replace("/v1/invoices", "/v1/payments")},
                focus_path=_FOCUS,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.generated
            or _for_tests(context.path)
            or _ROUTE.search(context.source) is None
            or (unit := project.unit(context.path)) is None
        ):
            return []
        modules = {module.path: module for module in _router_modules(project).get(unit.path.parent, ())}
        module = modules.pop(unit.path, None)
        if module is None or len(module.routes) != 1 or module.registers_elsewhere:
            return []
        others = [
            other for other in modules.values() if len(other.routes) > 1 and other.router.prefix == module.router.prefix
        ]
        if module.routes[0].guards is None or _has_imported_dependency(context.fastapi, context.nodes(ast.arg)):
            message = "under the same tag; add this route there, with its own access check,"
            served = _listed_together(others, module, project)
        else:
            message = "behind the same access check; add this route there"
            served = [other for other in others if _has_same_access(other, module)]
        if not served:
            return []
        existing = max(served, key=lambda other: (len(other.routes), other.path.name))
        line = module.router.construction.lineno
        if context.suppressions.is_suppressed(line, self.code):
            return []
        return [
            Diagnostic(
                context.path,
                line,
                module.router.construction.col_offset + 1,
                self.code,
                f"`{existing.path.name}` already serves `{_resource(module, module.routes[0])}` {message} "
                "instead of a router for one route.",
                severity=Severity.WARNING,
            )
        ]


def _for_tests(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


def _router_modules(project: ProjectIndexSet) -> Mapping[Path, Sequence[_RouterModule]]:
    if (cached := _MODULES.get(project)) is not None:
        return cached
    found: dict[Path, list[_RouterModule]] = defaultdict(list)
    for unit in project.source_units:
        if (
            _for_tests(unit.path)
            or not project.unit_may_match_regex(unit, _ROUTE_BYTES, _ROUTE)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
            or (module := _ModuleReader(project, unit, tree).read()) is None
        ):
            continue
        found[unit.path.parent].append(module)
    _MODULES[project] = found
    return found


def _has_imported_dependency(index: FastapiIndex, nodes: Iterable[ast.AST]) -> bool:
    return any(index.is_imported_dependency_alias(node.annotation) for node in nodes if isinstance(node, ast.arg))


def _has_same_access(existing: _RouterModule, module: _RouterModule) -> bool:
    [route] = module.routes
    resource = _resource(module, route)
    paths = [_static_segments(other.path) for other in existing.routes]
    shared = [names[0] for names in takewhile(lambda names: len(set(names)) == 1, zip(*paths, strict=False))]
    return (
        resource is not None
        and bool(route.guards)
        and _static_segments(route.path)[: len(shared)] == shared
        and any(other.guards == route.guards and _resource(existing, other) == resource for other in existing.routes)
    )


def _listed_together(
    others: Sequence[_RouterModule], module: _RouterModule, project: ProjectIndexSet
) -> list[_RouterModule]:
    if not others or not _named_segments(module.router.prefix):
        return []
    registrations = router_registrations(project)
    if (own := _listing(module, registrations.get(module.path))) is None:
        return []
    return [
        other
        for other in others
        if _listing(other, registrations.get(other.path)) == own
        and other.router.listed <= module.router.listed | module.routes[0].listed
        and not _uses_another_check(module, other, project)
    ]


def _uses_another_check(module: _RouterModule, existing: _RouterModule, project: ProjectIndexSet) -> bool:
    known = _union(*(route.functions for route in existing.routes))
    used = module.routes[0].functions
    if used is None or known is None or used <= known:
        return False
    unit = project.unit(existing.path)
    tree = None if unit is None else unit.tree_without_keeping_it()
    return tree is not None and not _has_imported_dependency(FastapiIndex(tree, path=existing.path), walk_ast(tree))


def _listing(module: _RouterModule, registration: RouterRegistration | None) -> RouterRegistration | None:
    if registration is None or module.router.tags is None:
        return None
    tags = registration.tags | module.router.tags
    options = registration.options | {f"router include_in_schema={module.router.in_schema}"}
    return registration._replace(tags=tags, options=options) if tags else None


def _resource(module: _RouterModule, route: _Route) -> str | None:
    if _named_segments(module.router.prefix):
        return module.router.prefix
    first = next(iter(_named_segments(route.path)), "{")
    return f"/{first}" if module.router.guards and not first.startswith("{") else None


def _named_segments(path: str) -> list[str]:
    return [segment for segment in path.split("/") if segment and _VERSION_SEGMENT.fullmatch(segment) is None]


def _static_segments(path: str) -> list[str]:
    return [segment for segment in _named_segments(path) if not segment.startswith("{")]


class _ModuleReader:
    def __init__(self, project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module) -> None:
        self._project = project
        self._unit = unit
        self._tree = tree
        nodes = tuple(walk_ast(tree))
        self._functions = tuple(node for node in nodes if isinstance(node, _FUNCTIONS))
        self._registers_elsewhere = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _OTHER_REGISTRATIONS
            for node in nodes
        )
        self._aliases = frozenset(
            name
            for node in tree.body
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.TypeAlias))
            for name in assigned_names(walk_ast(node))
        )
        assigned = Counter(assigned_names(nodes))
        self._parameter_names = frozenset(node.arg for node in nodes if isinstance(node, ast.arg))
        defined = self._parameter_names | {node.name for node in nodes if isinstance(node, (*_FUNCTIONS, ast.ClassDef))}
        self._rebound = frozenset(assigned) | defined
        once = {name for name, count in assigned.items() if count == 1} - defined
        self._assigned_once: Mapping[str, ast.expr] = _values_of(once, tree)

    def read(self) -> _RouterModule | None:
        decorated = [
            _Decorated(function, decorator, ast.unparse(decorator.func.value))
            for function in self._functions
            for decorator in function.decorator_list
            if isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr in HTTP_METHODS
        ]
        receivers = {item.receiver for item in decorated}
        if len(receivers) != 1 or (router := self._router(receivers.pop())) is None:
            return None
        routes: list[_Route] = []
        for function, decorator, _ in decorated:
            if (path := route_path(decorator)) is None:
                return None
            dependencies = (self._listed(decorator), self._parameters(function))
            guards = _union(router.guards, *map(self._all_named, dependencies))
            functions = _union(router.functions, *map(self._all_functions, dependencies))
            routes.append(_Route(path, guards, _written_dependencies(decorator), functions))
        return _RouterModule(self._unit.path, router, tuple(routes), self._registers_elsewhere)

    def _router(self, receiver: str) -> _Router | None:
        constructions = [
            node.value
            for node in walk_ast(self._tree)
            if isinstance(node, (ast.Assign, ast.AnnAssign))
            and isinstance(node.value, ast.Call)
            and receiver in map(ast.unparse, node.targets if isinstance(node, ast.Assign) else [node.target])
        ]
        if len(constructions) != 1:
            return None
        [call] = constructions
        if self._imported(call.func) not in {"fastapi.APIRouter", "fastapi.routing.APIRouter"}:
            built = self._built_by_factory(call)
            return None if built is None else _Router(call, "", frozenset({built}), None)
        prefix = next((_literal(keyword.value) for keyword in call.keywords if keyword.arg == "prefix"), "")
        if prefix is None:
            return None
        in_schema = next(
            (ast.unparse(keyword.value) for keyword in call.keywords if keyword.arg == "include_in_schema"), "True"
        )
        dependencies = self._listed(call)
        return _Router(
            call,
            prefix,
            self._all_named(dependencies),
            self._all_functions(dependencies),
            _written_dependencies(call),
            literal_tags(call),
            in_schema,
        )

    def _built_by_factory(self, call: ast.Call) -> str | None:
        if (name := self._imported(call.func)) is None:
            return None
        module, _, function = name.rpartition(".")
        unit = self._project.source_unit(module)
        tree = None if unit is None else unit.tree_without_keeping_it()
        if tree is None or not any(
            isinstance(node, ast.FunctionDef)
            and node.name == function
            and node.returns is not None
            and unqualified_name(node.returns) == "APIRouter"
            for node in tree.body
        ):
            return None
        owner = next(
            (function for function in self._functions if any(node is call for node in walk_ast(function))), None
        )
        annotations = {
            parameter.arg: f"<{parameter.arg}: {kind}>"
            for parameter, _ in ([] if owner is None else parameters_with_defaults(owner.args))
            if parameter.annotation is not None and (kind := self._named(parameter.annotation)) is not None
        }
        return self._named(call, annotations)

    def _listed(self, call: ast.Call) -> list[ast.expr] | None:
        if any(keyword.arg is None for keyword in call.keywords):
            return None
        value = next((keyword.value for keyword in call.keywords if keyword.arg == "dependencies"), None)
        match value:
            case ast.List(elts=items) | ast.Tuple(elts=items):
                return [self._dependency(item) or item for item in items]
            case None:
                return []
            case _:
                return None

    def _parameters(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.expr] | None:
        dependencies: list[ast.expr] = []
        for parameter, default in parameters_with_defaults(function.args):
            annotation = parameter.annotation
            if isinstance(annotation, ast.Name) and annotation.id in self._aliases:
                return None
            metadata: list[ast.expr] = []
            match annotation:
                case ast.Subscript(slice=ast.Tuple(elts=[_, *metadata])):
                    pass
                case _:
                    pass
            dependencies.extend(
                dependency
                for value in (*metadata, *([] if default is None else [default]))
                if (dependency := self._dependency(value)) is not None
            )
        return dependencies

    def _dependency(self, node: ast.expr) -> ast.expr | None:
        match node:
            case ast.Call(args=[dependency], keywords=[]) if _is_marker(node):
                return dependency
            case _:
                return node if _is_marker(node) else None

    def _all_named(self, nodes: Sequence[ast.expr] | None) -> frozenset[str] | None:
        return None if nodes is None else _all_known(None if _is_marker(node) else self._named(node) for node in nodes)

    def _all_functions(self, nodes: Sequence[ast.expr] | None) -> frozenset[str] | None:
        return None if nodes is None else _all_known(map(self._function, nodes))

    def _function(self, node: ast.expr, followed: frozenset[str] = frozenset()) -> str | None:
        match node:
            case ast.Call(func=function) if not _is_marker(node):
                built_from = {part.id for part in walk_ast(node) if isinstance(part, ast.Name)}
                return self._function(function, followed) if built_from.isdisjoint(self._parameter_names) else None
            case ast.Name(id=name) if name in self._assigned_once.keys() - followed:
                return self._function(self._assigned_once[name], followed | {name})
            case _:
                return self._imported(node)

    def _imported(self, node: ast.expr) -> str | None:
        match node:
            case ast.Name(id=name) if (
                name not in self._rebound and (symbol := self._unit.imports.get(name)) is not None
            ):
                return f"{symbol.module}.{symbol.name}".rstrip(".")
            case ast.Attribute(value=value, attr=attribute) if (owner := self._imported(value)) is not None:
                return f"{owner}.{attribute}"
            case _:
                return None

    def _named(self, node: ast.expr, parameters: Mapping[str, str] | None = None) -> str | None:
        match node:
            case ast.Constant(value=value):
                return repr(value)
            case ast.Name(id=name) if parameters is not None and name in parameters:
                return parameters[name]
            case ast.Attribute(value=value, attr=attribute) if (owner := self._named(value, parameters)) is not None:
                return f"{owner}.{attribute}"
            case ast.Name():
                return self._imported(node)
            case ast.Call(func=function, args=arguments, keywords=keywords):
                parts = [self._named(part, parameters) for part in (function, *arguments)]
                named = [(keyword.arg, self._named(keyword.value, parameters)) for keyword in keywords]
                if None in parts or any(None in pair for pair in named):
                    return None
                options = sorted(f"{name}={value}" for name, value in named)
                return f"{parts[0]}({', '.join([*(str(part) for part in parts[1:]), *options])})"
            case _:
                return None


def _values_of(names: Collection[str], tree: ast.Module) -> Mapping[str, ast.expr]:
    return {
        target.id: value
        for target, value in assigned_values(tree.body)
        if isinstance(target, ast.Name) and target.id in names
    }


def _written_dependencies(call: ast.Call) -> frozenset[str]:
    value = next((keyword.value for keyword in call.keywords if keyword.arg == "dependencies"), None)
    match value:
        case ast.List(elts=items) | ast.Tuple(elts=items):
            return frozenset(map(ast.unparse, items))
        case ast.expr():
            return frozenset({ast.unparse(value)})
        case None:
            return frozenset()


def _is_marker(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and unqualified_name(node.func) in _MARKERS


def _literal(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _all_known(names: Iterable[str | None]) -> frozenset[str] | None:
    found = list(names)
    return None if None in found else frozenset(name for name in found if name is not None)


def _union(*sets: frozenset[str] | None) -> frozenset[str] | None:
    known = [names for names in sets if names is not None]
    return frozenset(name for names in known for name in names) if len(known) == len(sets) else None
