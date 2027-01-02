from __future__ import annotations

import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, ClassVar, NamedTuple, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route
    from sarj_python_lint.rules._fastapi_access import FastapiAccessGraph, SecurityResolver


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_STATE_CHANGING_METHODS = frozenset({"delete", "patch", "post", "put"})
_HEALTH_CHECK = re.compile(r"(/api)?(/v\d+)?/(health|healthz|live|liveness|livez|ping|ready|readiness|readyz)(/.*)?")


class _Registration(NamedTuple):
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Call
    route: Route
    methods: tuple[str, ...]

    @property
    def call(self) -> ast.Call:
        return self.route.decorator

    @property
    def changes_state(self) -> bool:
        return not _STATE_CHANGING_METHODS.isdisjoint(self.methods)


def _example(
    *, title: str, source: str, outcome: ExampleOutcome, public: bool = False, scenario: str = "primary"
) -> RuleExample:
    return RuleExample(
        title=title,
        outcome=outcome,
        files={"app/routes.py": source},
        focus_path="app/routes.py",
        expected_count=int(outcome is ExampleOutcome.MATCH),
        public=public,
        scenario=scenario,
    )


@final
class FastapiRouteDeclaresSecurity(ProjectRule):
    id = "fastapi-route-declares-security"
    code = "SARJ563"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare an access decision on each FastAPI route that reads or changes data.",
        rationale=(
            "A POST, PUT, PATCH or DELETE route that no check reaches lets any caller write: a public seeding "
            "endpoint or an open URL proxy. A GET route that no check reaches lets any caller read, and is a warning. "
            "The route counts as checked when a Security dependency, a Depends on "
            "a function that declares one, uses a FastAPI security scheme or rejects with 401 or 403, its own "
            "handler rejects with 401 or 403, or its application has middleware that does, or is served on "
            "loopback only. This contract does not establish the strength of the check."
        ),
        remediation=(
            "Declare the dependency that authenticates or authorizes callers in the decorator's `dependencies=`, on "
            "the router, or as an `Annotated` parameter, wrapped in `Security(...)` or as a `Depends` on a function "
            "that checks the caller. For a route that is public on purpose, declare a no-op marker dependency such "
            "as `Security(public_route)`."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The rule proves that an access decision is declared, not that it is sufficient: a `Security()` "
                "around a sign-in check satisfies it. Each service decides which dependency is strong enough."
            ),
            (
                "A GET route is not reported when its path starts with a health check name such as `/health` or "
                "`/readyz`, or is not a string literal. HEAD and OPTIONS routes are not reported. "
                "A 401 or 403 rejection counts wherever it appears in the handler, dependency or middleware, "
                "including behind a path allowlist or a configuration switch; a 404 that hides a route does not count. "
                "Function calls are followed two levels deep; dependency factories such as "
                "`Depends(require_permission(P))` and callable instances do not resolve."
            ),
            (
                "A FastAPI security scheme built with a falsy `auto_error` (such as `auto_error=False`) does not "
                "count in a `dependencies` list, because nothing there reads its result, nor as a parameter that "
                "a non-stub function body never reads. When the parameter is read, the rule does not verify that "
                "the function rejects a missing credential."
            ),
            (
                "Follows statically resolved include_router edges to imported routers, routers returned by a "
                "function or a method, routers held in an instance attribute (`items.router`) or in a name that "
                "is assigned once, and routers that a `for` loop takes from a literal tuple or list. A router from "
                "any other loop, a base class or an injected object is not resolved. "
                "An include whose `dependencies` is a function parameter or a loop variable is not judged. "
                "An include on an application passed in as a function parameter is not followed, so its router "
                "counts as unprotected unless the include declares `Security`. In a prepared project, a router "
                "that no resolvable include_router call mounts is treated as unserved and not reported. "
                "An `add_api_route` call is judged when its endpoint resolves to a function or to a method of the "
                "same class; otherwise it is silent. "
                "ASGI sub-application mounts, websockets, and command-line or container server binds "
                "are not modeled. A route path without a leading slash on a router without a prefix is "
                "treated as unserved. "
                "Router ancestry is bounded to eight hops and 4096 visited receivers per route. "
                "Route-copy timing and arbitrary runtime mutation are not modeled. "
                "Ambiguous unpacking and mount cycles abstain; this warning is an explicit declaration contract, "
                "not proof that a route is unauthenticated."
            ),
            "Tests, test support modules such as mocks and stubs, and generated code are excluded.",
        ),
        examples={
            "depends-only": _example(
                title="A route whose only access dependency uses `Depends`",
                source=(
                    "from fastapi import Depends, FastAPI\n"
                    "app = FastAPI()\n"
                    "@app.post('/items', dependencies=[Depends(require_user)])\n"
                    "def create() -> Item: ...\n"
                ),
                outcome=ExampleOutcome.MATCH,
                public=True,
            ),
            "no-dependencies": _example(
                title="A route with no dependencies at all",
                source=(
                    "from fastapi import FastAPI\napp = FastAPI()\n@app.post('/items')\ndef create() -> Item: ...\n"
                ),
                outcome=ExampleOutcome.MATCH,
            ),
            "decorator-security": _example(
                title="The decorator declares a `Security` dependency",
                source=(
                    "from fastapi import APIRouter, Security\n"
                    "router = APIRouter()\n"
                    "@router.post('/items', dependencies=[Security(require_permission(Permission.ITEMS_WRITE))])\n"
                    "def create() -> Item: ...\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
                public=True,
            ),
            "optional-scheme": _example(
                title="A security scheme that lets callers without a credential through",
                source=(
                    "from fastapi import FastAPI, Security\n"
                    "from fastapi.security import HTTPBearer\n"
                    "app = FastAPI()\n"
                    "@app.post('/items', dependencies=[Security(HTTPBearer(auto_error=False))])\n"
                    "def create() -> Item: ...\n"
                ),
                outcome=ExampleOutcome.MATCH,
            ),
            "unused-optional-scheme-parameter": _example(
                title="A handler that never reads its `auto_error=False` security parameter",
                source=(
                    "from typing import Annotated\n"
                    "from fastapi import FastAPI, Security\n"
                    "from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer\n"
                    "app = FastAPI()\n"
                    "@app.post('/items')\n"
                    "def create(\n"
                    "    _token: Annotated[HTTPAuthorizationCredentials | None, Security(HTTPBearer(auto_error=False))],\n"
                    ") -> dict[str, bool]:\n"
                    "    return {'ok': True}\n"
                ),
                outcome=ExampleOutcome.MATCH,
            ),
            "unchecked-read": _example(
                title="A GET route that no check reaches",
                source="from fastapi import FastAPI\napp = FastAPI()\n@app.get('/runs')\ndef runs() -> list[Run]: ...\n",
                outcome=ExampleOutcome.MATCH,
            ),
            "health-check": _example(
                title="A health check needs no access decision",
                source="from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/health')\ndef health() -> Health: ...\n",
                outcome=ExampleOutcome.NO_MATCH,
            ),
            "handler-rejects-caller": _example(
                title="The handler rejects callers without the shared secret",
                source=(
                    "from fastapi import APIRouter, Header, HTTPException\n"
                    "router = APIRouter()\n"
                    "@router.post('/hooks')\n"
                    "def hook(secret: str = Header()) -> None:\n"
                    "    if not matches(secret):\n"
                    "        raise HTTPException(status_code=401)\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
            ),
            "depends-on-security-function": _example(
                title="A `Depends` target that declares a `Security` parameter",
                source=(
                    "from fastapi import APIRouter, Depends, Security\n"
                    "router = APIRouter()\n"
                    "def require_user(token: Token = Security(bearer)) -> User: ...\n"
                    "@router.post('/items', dependencies=[Depends(require_user)])\n"
                    "def create() -> Item: ...\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
            ),
            "parameter-security": _example(
                title="An `Annotated` parameter declares a `Security` dependency",
                source=(
                    "from typing import Annotated\n"
                    "from fastapi import APIRouter, Security\n"
                    "router = APIRouter()\n"
                    "@router.post('/items')\n"
                    "def create(scope: Annotated[Scope, Security(require_permission(Permission.ITEMS_WRITE))]) -> Item: ...\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
            ),
            "router-security": _example(
                title="The router declares a `Security` dependency for all of its routes",
                source=(
                    "from fastapi import APIRouter, Security\n"
                    "router = APIRouter(dependencies=[Security(require_admin)])\n"
                    "@router.delete('/items/{item_id}')\n"
                    "def delete(item_id: str) -> None: ...\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
            ),
            "inherited-application-security": _example(
                title="An included router inherits the application's Security declaration",
                source=(
                    "from fastapi import APIRouter, FastAPI, Security\n"
                    "router = APIRouter()\n@router.post('/items')\ndef create(): ...\n"
                    "app = FastAPI(dependencies=[Security(require_user)])\napp.include_router(router)\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
                public=True,
                scenario="inherited-router-access",
            ),
            "unguarded-application-mount": _example(
                title="An included router has no inherited Security declaration",
                source=(
                    "from fastapi import APIRouter, FastAPI\n"
                    "router = APIRouter()\n@router.post('/items')\ndef create(): ...\n"
                    "app = FastAPI()\napp.include_router(router)\n"
                ),
                outcome=ExampleOutcome.MATCH,
                public=True,
                scenario="inherited-router-access",
            ),
            "registered-method": _example(
                title="`add_api_route` registers a method that no check reaches",
                source=(
                    "from fastapi import APIRouter, FastAPI\n"
                    "class Items:\n"
                    "    def build(self) -> APIRouter:\n"
                    "        router = APIRouter()\n"
                    "        router.add_api_route('/items', self.create, methods=['POST'])\n"
                    "        return router\n"
                    "    def create(self) -> Item: ...\n"
                    "app = FastAPI()\napp.include_router(Items().build())\n"
                ),
                outcome=ExampleOutcome.MATCH,
                public=True,
                scenario="registered-route",
            ),
            "registered-method-security": _example(
                title="The `add_api_route` call declares a `Security` dependency",
                source=(
                    "from fastapi import APIRouter, FastAPI, Security\n"
                    "class Items:\n"
                    "    def build(self) -> APIRouter:\n"
                    "        router = APIRouter()\n"
                    "        router.add_api_route(\n"
                    "            '/items', self.create, methods=['POST'], dependencies=[Security(require_user)]\n"
                    "        )\n"
                    "        return router\n"
                    "    def create(self) -> Item: ...\n"
                    "app = FastAPI()\napp.include_router(Items().build())\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
                public=True,
                scenario="registered-route",
            ),
            "explicit-public-route": _example(
                title="A public route says so with an explicit marker",
                source=(
                    "from fastapi import APIRouter, Security\n"
                    "router = APIRouter()\n"
                    "@router.post('/login', dependencies=[Security(public_route)])\n"
                    "def login() -> Token: ...\n"
                ),
                outcome=ExampleOutcome.NO_MATCH,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            is_test_path(context.path)
            or is_test_support_path(context.path)
            or context.generated
            or context.tree is None
        ):
            return []
        registrations = [
            registration
            for node in context.nodes(*_FUNCTIONS, ast.Call)
            for registration in _judged_registrations(context, node)
        ]
        if not registrations:
            return []
        graph = context.session.fastapi_access.for_context(context, defer_topology=context.session.single_file_analysis)
        findings = [
            Diagnostic(
                context.path,
                registration.call.lineno,
                registration.call.col_offset + 1,
                self.code,
                _message(context, registration, graph),
                severity=Severity.ERROR if registration.changes_state else Severity.WARNING,
            )
            for registration in registrations
            if _unprotected(context, registration, graph)
        ]
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _judged_registrations(
    context: PythonFileContext, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Call
) -> list[_Registration]:
    by_call: dict[int, _Registration] = {}
    for route in context.fastapi.routes(node):
        known = by_call.get(id(route.decorator))
        methods = (route.method,) if known is None else (*known.methods, route.method)
        by_call[id(route.decorator)] = _Registration(node, route, methods)
    return [registration for registration in by_call.values() if _judged(registration)]


@dataclass(frozen=True, slots=True)
class _ResolvedHandler:
    resolver: SecurityResolver
    node: ast.FunctionDef | ast.AsyncFunctionDef


def _handler(
    context: PythonFileContext, registration: _Registration, graph: FastapiAccessGraph
) -> _ResolvedHandler | None:
    match registration.node:
        case ast.Call() as call:
            if (endpoint := graph.endpoint(context, call)) is None:
                return None
            return _ResolvedHandler(graph.resolver(endpoint.context), endpoint.node)
        case handler:
            return _ResolvedHandler(graph.resolver(context), handler)


def _unprotected(context: PythonFileContext, registration: _Registration, graph: FastapiAccessGraph) -> bool:
    route = registration.route
    if (
        graph.resolver(context).route_declares_security(route)
        or (route.receiver_kind != "FastAPI" and not graph.mounted(context.path, route.receiver))
        or graph.protected(context.path, route.receiver) is not False
        or (resolved := _handler(context, registration, graph)) is None
    ):
        return False
    return not resolved.resolver.parameters_declare_security(resolved.node) and not resolved.resolver.rejects(
        resolved.node
    )


def _message(context: PythonFileContext, registration: _Registration, graph: FastapiAccessGraph) -> str:
    label = _label(registration)
    if graph.resolver(context).route_only_documents_credential(registration.route):
        return (
            f"{label} only documents its credential: a security scheme with `auto_error=False` lets a caller without "
            "one through; add a dependency that refuses the caller, or remove `auto_error=False`"
        )
    if (resolved := _handler(context, registration, graph)) is not None and (
        unused := resolved.resolver.unused_optional_security_parameter(resolved.node)
    ) is not None:
        return (
            f"{label} never reads its `auto_error=False` security parameter `{unused}`: a security scheme with "
            "`auto_error=False` lets a caller without a credential through; check the credential or remove "
            "`auto_error=False`"
        )
    return (
        f"{label} declares no `Security()` dependency; wrap the dependency that admits callers "
        "in `Security(...)`, or declare the route public with an explicit `Security(...)` marker"
    )


def _judged(registration: _Registration) -> bool:
    route = registration.route
    return (
        not route.has_unpack
        and not route.inherited_has_unpack
        and _served(route)
        and (registration.changes_state or _reads_data(registration))
    )


def _reads_data(registration: _Registration) -> bool:
    route = registration.route
    if "get" not in registration.methods or route.path is None:
        return False
    match route.inherited_prefix:
        case ast.Constant(value=str() as prefix):
            path = prefix + route.path
        case _:
            path = route.path
    return _HEALTH_CHECK.fullmatch(path) is None


def _served(route: Route) -> bool:
    return route.path is None or route.path.startswith("/") or route.inherited_prefix is not None


def _label(registration: _Registration) -> str:
    methods = "/".join(method.upper() for method in registration.methods)
    path = registration.route.path
    return f"`{methods} {path}`" if path is not None else f"`{methods}` route"
