from __future__ import annotations

import ast
from collections import defaultdict
from typing import TYPE_CHECKING, ClassVar, final, override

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
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route
    from sarj_python_lint.rules._fastapi_access import FastapiAccessGraph


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_STATE_CHANGING_METHODS = frozenset({"delete", "patch", "post", "put"})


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
        summary="Declare an access decision on each state-changing FastAPI route.",
        rationale=(
            "A POST, PUT, PATCH or DELETE route that no check reaches lets any caller write: a public seeding "
            "endpoint or an open URL proxy. The route counts as checked when a Security dependency, a Depends on "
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
                "GET, HEAD and OPTIONS routes are not reported, so a public read of private data is missed. "
                "A 401 or 403 rejection counts wherever it appears in the handler, dependency or middleware, "
                "including behind a path allowlist or a configuration switch; a 404 that hides a route does not count. "
                "Function calls are followed two levels deep; dependency factories such as "
                "`Depends(require_permission(P))` and callable instances do not resolve."
            ),
            (
                "Follows statically resolved include_router edges, module-level imported routers and routers "
                "returned by a resolvable function or `Class(...).method()` call in the prepared project. "
                "An include on an application passed in as a function parameter is not followed, so its router "
                "counts as unprotected unless the include declares `Security`. In a prepared project, a router "
                "that no resolvable include_router call mounts is treated as unserved and not reported. "
                "ASGI sub-application mounts, add_api_route, websockets, and command-line or container server "
                "binds are not modeled. A route path without a leading slash on a router without a prefix is "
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
            "read-only-route": _example(
                title="A read-only route is not judged",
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
        functions = context.nodes(*_FUNCTIONS)
        if not any(
            not route.has_unpack
            and not route.inherited_has_unpack
            and _served(route)
            and route.method in _STATE_CHANGING_METHODS
            for function in functions
            for route in context.fastapi.routes(function)
        ):
            return []
        graph = context.session.fastapi_access.for_context(context, defer_topology=context.session.single_file_analysis)
        findings: list[Diagnostic] = []
        for function in functions:
            for routes in _routes_without_security(context, function, graph):
                decorator = routes[0].decorator
                findings.append(
                    Diagnostic(
                        context.path,
                        decorator.lineno,
                        decorator.col_offset + 1,
                        self.code,
                        f"{_label(routes)} declares no `Security()` dependency; wrap the dependency that admits callers "
                        "in `Security(...)`, or declare the route public with an explicit `Security(...)` marker",
                        severity=Severity.ERROR,
                    )
                )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _routes_without_security(
    context: PythonFileContext, function: ast.FunctionDef | ast.AsyncFunctionDef, graph: FastapiAccessGraph
) -> list[list[Route]]:
    index = context.fastapi
    by_decorator: dict[int, list[Route]] = defaultdict(list)
    for route in index.routes(function):
        if not route.has_unpack and not route.inherited_has_unpack and _served(route):
            by_decorator[id(route.decorator)].append(route)
    if not any(route.method in _STATE_CHANGING_METHODS for routes in by_decorator.values() for route in routes):
        return []
    resolver = graph.resolver(context)
    if resolver.parameters_declare_security(function) or resolver.rejects(function):
        return []
    return [
        routes
        for routes in by_decorator.values()
        if any(route.method in _STATE_CHANGING_METHODS for route in routes)
        and not any(resolver.route_declares_security(route) for route in routes)
        and (routes[0].receiver_kind == "FastAPI" or graph.mounted(context.path, routes[0].receiver))
        and graph.protected(context.path, routes[0].receiver) is False
    ]


def _served(route: Route) -> bool:
    return route.path is None or route.path.startswith("/") or route.inherited_prefix is not None


def _label(routes: Sequence[Route]) -> str:
    methods = "/".join(route.method.upper() for route in routes)
    path = routes[0].path
    return f"`{methods} {path}`" if path is not None else f"`{methods}` route"
