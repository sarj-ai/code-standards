import ast
from collections import defaultdict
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
from sarj_python_lint.rules._ast_names import parameters_with_defaults, unqualified_name
from sarj_python_lint.rules._fastapi import HTTP_METHODS, route_path
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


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


class _Route(NamedTuple):
    path: str
    guards: frozenset[str] | None


class _Router(NamedTuple):
    construction: ast.Call
    prefix: str
    guards: frozenset[str] | None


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
        summary="Add a route to the router that already serves its resource behind the same access check.",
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
                "local, read from self or hidden in an imported annotation cannot be compared, so nothing is reported. "
                "The same holds for Depends() without a function and for Security with scopes."
            ),
            (
                "The other router must have at least two routes. When all of them lie below one named part of the "
                "resource, such as /{invoice_id}/lines, the new route must lie there too."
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
            "different-access": RuleExample(
                title="The route is for customers and the existing router is for staff",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, _FOCUS: _SEPARATE.replace("staff_only", "customer")},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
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
        modules = _router_modules(project).get(unit.path.parent, ())
        module = next((module for module in modules if module.path == unit.path), None)
        if module is None or not _has_one_comparable_route(module) or _has_imported_dependency(context):
            return []
        served = [other for other in modules if other is not module and _serves(other, module)]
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
                f"`{existing.path.name}` already serves `{_resource(module, module.routes[0])}` behind the same access "
                "check; add this route there instead of a router for one route.",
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


def _has_one_comparable_route(module: _RouterModule) -> bool:
    return len(module.routes) == 1 and not module.registers_elsewhere and bool(module.routes[0].guards)


def _has_imported_dependency(context: PythonFileContext) -> bool:
    index = context.fastapi
    return any(index.is_imported_dependency_alias(node.annotation) for node in context.nodes(ast.arg))


def _serves(existing: _RouterModule, module: _RouterModule) -> bool:
    [route] = module.routes
    resource = _resource(module, route)
    paths = [_static_segments(other.path) for other in existing.routes]
    shared = [names[0] for names in takewhile(lambda names: len(set(names)) == 1, zip(*paths, strict=False))]
    return (
        resource is not None
        and len(existing.routes) > 1
        and existing.router.prefix == module.router.prefix
        and _static_segments(route.path)[: len(shared)] == shared
        and any(other.guards == route.guards and _resource(existing, other) == resource for other in existing.routes)
    )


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
            for name in _assigned_names(walk_ast(node))
        )
        self._rebound = (
            frozenset(_assigned_names(nodes))
            | {node.arg for node in nodes if isinstance(node, ast.arg)}
            | {node.name for node in nodes if isinstance(node, (*_FUNCTIONS, ast.ClassDef))}
        )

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
            routes.append(_Route(path, _union(router.guards, self._listed(decorator), self._parameters(function))))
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
            return None if built is None else _Router(call, "", frozenset({built}))
        prefix = next((_literal(keyword.value) for keyword in call.keywords if keyword.arg == "prefix"), "")
        return None if prefix is None else _Router(call, prefix, self._listed(call))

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

    def _listed(self, call: ast.Call) -> frozenset[str] | None:
        if any(keyword.arg is None for keyword in call.keywords):
            return None
        value = next((keyword.value for keyword in call.keywords if keyword.arg == "dependencies"), None)
        match value:
            case ast.List(elts=items) | ast.Tuple(elts=items):
                return self._all_named([self._dependency(item) or item for item in items])
            case None:
                return frozenset()
            case _:
                return None

    def _parameters(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str] | None:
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
        return self._all_named(dependencies)

    def _dependency(self, node: ast.expr) -> ast.expr | None:
        match node:
            case ast.Call(func=function, args=[dependency], keywords=[]) if unqualified_name(function) in _MARKERS:
                return dependency
            case ast.Call(func=function) if unqualified_name(function) in _MARKERS:
                return node
            case _:
                return None

    def _all_named(self, nodes: Sequence[ast.expr]) -> frozenset[str] | None:
        names = [self._named(node) for node in nodes]
        return None if None in names else frozenset(name for name in names if name is not None)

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
            case ast.Call(func=function) if unqualified_name(function) in _MARKERS:
                return None
            case ast.Call(func=function, args=arguments, keywords=keywords):
                parts = [self._named(part, parameters) for part in (function, *arguments)]
                named = [(keyword.arg, self._named(keyword.value, parameters)) for keyword in keywords]
                if None in parts or any(None in pair for pair in named):
                    return None
                options = sorted(f"{name}={value}" for name, value in named)
                return f"{parts[0]}({', '.join([*(str(part) for part in parts[1:]), *options])})"
            case _:
                return None


def _assigned_names(nodes: Iterable[ast.AST]) -> Iterator[str]:
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.id


def _literal(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _union(*sets: frozenset[str] | None) -> frozenset[str] | None:
    known = [names for names in sets if names is not None]
    return frozenset(name for names in known for name in names) if len(known) == len(sets) else None
