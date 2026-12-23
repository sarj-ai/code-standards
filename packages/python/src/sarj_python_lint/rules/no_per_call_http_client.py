from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import has_own_yield
from sarj_python_lint.rules._httpx_clients import (
    AIOHTTP_CLIENTS,
    ASYNC_CLIENTS,
    SYNC_CLIENTS,
    allocates,
    imports_untouched,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_CACHES = frozenset({"functools.cache", "functools.lru_cache", "async_lru.alru_cache"})
_BAD = "import httpx\nclass Refresher:\n    async def refresh(self, url):\n        async with httpx.AsyncClient() as client:\n            response = await client.post(url)\n        return response.json()\n"
_GOOD = "import httpx\nclass Refresher:\n    def __init__(self, client: httpx.AsyncClient):\n        self.client = client\n    async def refresh(self, url):\n        response = await self.client.post(url)\n        return response.json()\n"
_AIOHTTP_BAD = "import aiohttp\nasync def fetch(url):\n    async with aiohttp.ClientSession() as session:\n        async with session.get(url) as response:\n            return await response.text()\n"
_AIOHTTP_GOOD = "import aiohttp\nasync def fetch(session: aiohttp.ClientSession, url):\n    async with session.get(url) as response:\n        return await response.text()\n"


@final
class NoPerCallHttpClient(Rule):
    id = "no-per-call-http-client"
    code = "SARJ620"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Inject an HTTP client instead of opening and closing one inside a single call.",
        rationale="A client opened and closed inside one call builds a new connection pool, TLS handshake and transport configuration on every call, and hides the client from the composition root that should own its settings and lifetime.",
        remediation="Open the client once at the composition root (application lifespan, worker main or a context-manager factory) and inject it through the constructor or a parameter.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports an import-proven httpx AsyncClient/Client or aiohttp ClientSession opened as a with or async with item bound to a name in a non-generator function, when every read of that name in the function is an attribute access or, in a method, an argument to any call.",
            "Outside methods, passing the client to another call exempts it. Clients that are returned, stored or read by a nested scope are also skipped. Generator functions such as lifespans, context-manager factories and fixtures are skipped, as are test and test-support paths.",
            "Functions decorated with functools.cache, functools.lru_cache or async_lru.alru_cache run once per key, so their clients are not per call and are skipped.",
            "SARJ549 owns clients built in __init__, __post_init__ and model_post_init and SARJ577 owns clients hidden in returned objects.",
        ),
        examples={
            "per-call-client": RuleExample(
                title="Do not open a client for one request",
                outcome=ExampleOutcome.MATCH,
                files={"app/refresher.py": _BAD},
                focus_path="app/refresher.py",
                expected_count=1,
                public=True,
            ),
            "injected-client": RuleExample(
                title="Inject a client owned by the composition root",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/refresher.py": _GOOD},
                focus_path="app/refresher.py",
                expected_count=0,
                public=True,
            ),
            "per-call-aiohttp-session": RuleExample(
                title="Do not open an aiohttp ClientSession for one request",
                outcome=ExampleOutcome.MATCH,
                files={"app/fetcher.py": _AIOHTTP_BAD},
                focus_path="app/fetcher.py",
                expected_count=1,
                scenario="aiohttp",
            ),
            "injected-aiohttp-session": RuleExample(
                title="Inject an aiohttp ClientSession owned by the composition root",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/fetcher.py": _AIOHTTP_GOOD},
                focus_path="app/fetcher.py",
                expected_count=0,
                scenario="aiohttp",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not any(module in context.symbol_source for module in ("httpx", "aiohttp"))
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        candidates = [
            item
            for item in context.nodes(ast.withitem)
            if isinstance(item.context_expr, ast.Call)
            and isinstance(item.optional_vars, ast.Name)
            and _used_only_locally(context, item.optional_vars)
            and not context.suppressions.is_suppressed(item.context_expr.lineno, self.code)
        ]
        if not candidates or context.has_wildcard_import or context.dynamic_namespace:
            return []
        diagnostics: list[Diagnostic] = []
        httpx_clients = frozenset[str]().union(
            *(kind for kind in (ASYNC_CLIENTS, SYNC_CLIENTS) if imports_untouched(context, kind))
        )
        if httpx_clients:
            diagnostics.extend(
                _diagnostics_for_clients(
                    context, candidates, clients=httpx_clients, message=_HTTPX_MESSAGE, code=self.code
                )
            )
        if imports_untouched(context, AIOHTTP_CLIENTS):
            diagnostics.extend(
                _diagnostics_for_clients(
                    context, candidates, clients=AIOHTTP_CLIENTS, message=_AIOHTTP_MESSAGE, code=self.code
                )
            )
        diagnostics.sort(key=lambda diagnostic: (diagnostic.line, diagnostic.col))
        return diagnostics


_HTTPX_MESSAGE = "httpx client opened and closed inside one call; inject a client owned by the composition root"
_AIOHTTP_MESSAGE = (
    "aiohttp ClientSession opened and closed inside one call; inject a session owned by the composition root"
)


def _diagnostics_for_clients(
    context: PythonFileContext,
    candidates: Sequence[ast.withitem],
    *,
    clients: frozenset[str],
    message: str,
    code: str,
) -> list[Diagnostic]:
    factories: dict[ast.FunctionDef | ast.Lambda, bool] = {}
    return [
        Diagnostic(
            path=context.path,
            line=item.context_expr.lineno,
            col=item.context_expr.col_offset + 1,
            code=code,
            severity=Severity.ERROR,
            message=message,
        )
        for item in candidates
        if isinstance(item.context_expr, ast.Call)
        and allocates(context, item.context_expr, clients=clients, follow_factory=True, factories=factories)
    ]


def _used_only_locally(context: PythonFileContext, target: ast.Name) -> bool:
    inventory = context.binding_inventory
    function = inventory.scope(target)
    if (
        not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        or has_own_yield(function)
        or any(_is_cache(context, decorator) for decorator in function.decorator_list)
        or target.id in inventory.external_bindings
        or inventory.bindings.get(function, {}).get(target.id) != (target,)
    ):
        return False
    method = function.args.args and isinstance(context.parents.get(function), ast.ClassDef)
    receiver = function.args.args[0].arg if method else None
    reads = (
        read for read in inventory.reads.get(target.id, ()) if context.resource_provenance.contains(function, read)
    )
    return all(inventory.scope(read) is function and _local_use(context, read, receiver) for read in reads)


def _is_cache(context: PythonFileContext, decorator: ast.expr) -> bool:
    match decorator:
        case ast.Call(func=target) | target:
            return context.imports.resolved_qualified_name(target) in _CACHES


def _local_use(context: PythonFileContext, read: ast.Name, receiver: str | None) -> bool:
    parent = context.parents.get(read)
    match context.parents.get(parent) if isinstance(parent, ast.keyword | ast.Starred) else parent:
        case ast.Attribute():
            return True
        case ast.Call() as call:
            return receiver is not None and read is not call.func
        case _:
            return False
