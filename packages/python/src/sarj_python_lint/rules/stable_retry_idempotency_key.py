from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._file_context import PythonFileContext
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
from sarj_python_lint.rules._ast_index import has_own_yield
from sarj_python_lint.rules._httpx_clients import ASYNC_CLIENTS, SYNC_CLIENTS
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_HEADER = "idempotency-key"
_HTTPX_WRITES = frozenset({"httpx.post", "httpx.patch"})
_CLIENT_WRITES = frozenset({"post", "patch"})
_WRITE_METHODS = frozenset({"POST", "PATCH"})
_REQUEST_METHODS = frozenset({"request", "build_request", "stream"})
_GEN_CLIENT_CALLS = frozenset({"asyncio", "asyncio_detailed", "sync", "sync_detailed"})
_NON_HTTP_RECEIVERS = frozenset({"logger", "log", "self"})
_UUID_FACTORIES = frozenset({"uuid.uuid4", "uuid.uuid7"})
_RETRY_DECORATORS = frozenset({"tenacity.retry"})
_RETRYING_FACTORIES = frozenset({"tenacity.Retrying", "tenacity.AsyncRetrying", "tenacity.asyncio.AsyncRetrying"})
_STOP_ATTEMPT_FACTORIES = frozenset({"tenacity.stop_after_attempt", "tenacity.stop.stop_after_attempt"})
_RETRY_EXCEPTION_TYPE = frozenset({"tenacity.retry_if_exception_type", "tenacity.retry.retry_if_exception_type"})
_RETRY_EXCEPTION_PRED = frozenset({"tenacity.retry_if_exception", "tenacity.retry.retry_if_exception"})
_RETRY_COMBINATORS = frozenset(
    {"tenacity.retry_any", "tenacity.retry.retry_any", "tenacity.retry_all", "tenacity.retry.retry_all"}
)
_AMBIGUOUS_ERRORS = frozenset(
    {
        "httpx.HTTPError",
        "httpx.TransportError",
        "httpx.TimeoutException",
        "httpx.ReadTimeout",
        "httpx.ReadError",
        "httpx.WriteTimeout",
        "httpx.WriteError",
        "httpx.NetworkError",
        "httpx.ProtocolError",
        "httpx.RemoteProtocolError",
        "httpx.RequestError",
    }
)
_READ_PHASE_NAMES = frozenset(
    {
        "TransportError",
        "TimeoutException",
        "ReadTimeout",
        "WriteTimeout",
        "NetworkError",
        "ReadError",
        "WriteError",
        "RemoteProtocolError",
        "RequestError",
        "HTTPError",
        "Exception",
        "BaseException",
        "ClientError",
        "RequestException",
        "ServerError",
        "OSError",
        "ConnectionError",
    }
)
_QUERY_OPERATION_PATTERN = re.compile(r"(?:^|_)(?:list|get|search|query|count|read|find)_")
_SAFE_PREDICATE_PATTERN = re.compile(r"GET|repeatable|safe_to_repeat|idempot", re.IGNORECASE)
_SERVER_ERROR_PREDICATE_PATTERN = re.compile(
    r"RETRY_CODES|_RETRYABLE_STATUSES|GATEWAY_TIMEOUT|BAD_GATEWAY|INTERNAL_SERVER_ERROR|>=\s*500|\b50[024]\b"
)
_GENERATED_OP_METHOD_PATTERN = re.compile(r"['\"]method['\"]\s*:\s*['\"](\w+)['\"]")
_MAX_DEPTH = 8
_ISINSTANCE_ARITY = 2
_FRESH_KEY_MESSAGE = "Create the Idempotency-Key once per logical write and pass it into the retried function."
_UNKEYED_WRITE_MESSAGE = (
    "Do not retry a non-idempotent POST or PATCH after a possibly-delivered failure without a stable "
    "idempotency key or an unsent-only/read-only retry policy."
)
_EXAMPLE_START = (
    "from uuid import uuid7\n\n"
    "import httpx\n"
    "from tenacity import retry, retry_if_exception_type, stop_after_attempt\n\n\n"
    "@retry(retry=retry_if_exception_type(httpx.TransportError), stop=stop_after_attempt(2))\n"
)
_BAD = _EXAMPLE_START + (
    "async def submit(client: httpx.AsyncClient) -> httpx.Response:\n"
    '    return await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})\n'
)
_GOOD = _EXAMPLE_START + (
    "async def submit(client: httpx.AsyncClient, operation_key: str) -> httpx.Response:\n"
    '    return await client.post("/operations", headers={"Idempotency-Key": operation_key})\n'
    "\n\nasync def submit_once(client: httpx.AsyncClient) -> httpx.Response:\n"
    "    return await submit(client, uuid7().hex)\n"
)
_UNKEYED_BAD = (
    "import httpx\n"
    "from tenacity import retry, retry_if_exception_type, stop_after_attempt\n\n\n"
    "class TransferClient:\n"
    "    def __init__(self, http_client: httpx.AsyncClient) -> None:\n"
    "        self._http = http_client\n\n"
    "    @retry(stop=stop_after_attempt(3), retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)))\n"
    "    async def _request(self, *, method: str, endpoint: str, payload: dict[str, object]) -> httpx.Response:\n"
    "        return await self._http.request(method, endpoint, json=payload)\n\n"
    "    async def create_transfer(self, payload: dict[str, object]) -> httpx.Response:\n"
    '        return await self._request(method="POST", endpoint="/transfers", payload=payload)\n'
)
_UNKEYED_GOOD = (
    "import httpx\n"
    "from tenacity import RetryCallState, retry, stop_after_attempt\n\n\n"
    "def safe_to_resend(state: RetryCallState) -> bool:\n"
    "    error = state.outcome.exception() if state.outcome else None\n"
    '    if state.kwargs.get("method") == "GET":\n'
    "        return isinstance(error, (httpx.TimeoutException, httpx.NetworkError))\n"
    "    return isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))\n\n\n"
    "class TransferClient:\n"
    "    def __init__(self, http_client: httpx.AsyncClient) -> None:\n"
    "        self._http = http_client\n\n"
    "    @retry(stop=stop_after_attempt(3), retry=safe_to_resend)\n"
    "    async def _request(self, *, method: str, endpoint: str, payload: dict[str, object]) -> httpx.Response:\n"
    "        return await self._http.request(method, endpoint, json=payload)\n\n"
    "    async def create_transfer(self, payload: dict[str, object]) -> httpx.Response:\n"
    '        return await self._request(method="POST", endpoint="/transfers", payload=payload)\n'
)


@final
class StableRetryIdempotencyKey(ProjectRule):
    id = "stable-retry-idempotency-key"
    code = "SARJ625"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Retry only idempotent HTTP writes or unsent failures, and reuse any idempotency key across attempts.",
        rationale=(
            "A server can apply a POST or PATCH before the client loses the response. Resending after a read-phase "
            "or gateway failure without a stable Idempotency-Key (or with a freshly generated key on each attempt) "
            "can commit the same logical write twice."
        ),
        remediation=(
            "Restrict write retries to unsent connection failures (for example ConnectError, ConnectTimeout, "
            "PoolTimeout) or gate broad retries to GET requests. For an endpoint with a documented idempotency "
            "contract, allocate the Idempotency-Key once at the logical operation boundary and pass it into every "
            "attempt."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks Tenacity retry decorators, policy.wraps(fn)(...) / policy(fn)(...) wrappers, and "
                "for/async for retry loops whose policy admits post-send failures (omitted retry=, "
                "retry_if_exception_type with read-phase or transport errors, or retry_if_exception whose same-module "
                "predicate tests read-phase errors or 5xx codes without gating on GET/idempotency)."
            ),
            (
                "Detects both fresh UUID4/UUID7 Idempotency-Key headers regenerated inside a retried HTTPX write and "
                "retried POST/PATCH writes without idempotency evidence, including one-hop helper calls, "
                "generated-client operations whose _get_kwargs sets method POST/PATCH, and method parameters supplied "
                "with POST/PATCH by a same-module caller."
            ),
            (
                "Abstains on unresolvable policies or predicates, dynamic HTTP methods, generated-client query "
                "operations (list_/get_/search_/query_/count_/read_/find_), and OAuth refresh_token grant requests. "
                "Endpoint-specific deduplication via client-generated payload keys requires review."
            ),
        ),
        examples={
            "uuid-regenerated-inside-attempt": RuleExample(
                title="The write sends a different idempotency key on each attempt",
                outcome=ExampleOutcome.MATCH,
                files={"app/operations.py": _BAD},
                focus_path="app/operations.py",
                expected_count=1,
                public=True,
            ),
            "uuid-created-before-retry": RuleExample(
                title="The caller allocates a key shared by every attempt",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/operations.py": _GOOD},
                focus_path="app/operations.py",
                expected_count=0,
                public=True,
            ),
            "unkeyed-retried-post": RuleExample(
                scenario="unkeyed-write-retry",
                title="A broad retry policy wraps a POST without an idempotency key",
                outcome=ExampleOutcome.MATCH,
                files={"app/transfers.py": _UNKEYED_BAD},
                focus_path="app/transfers.py",
                expected_count=1,
                public=True,
            ),
            "read-only-retry-predicate": RuleExample(
                scenario="unkeyed-write-retry",
                title="The retry predicate limits post-send retries to GET and unsent failures",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/transfers.py": _UNKEYED_GOOD},
                focus_path="app/transfers.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or is_test_support_path(context.path) or context.generated:
            return []
        if context.tree is None or context.has_wildcard_import or context.dynamic_namespace:
            return []
        if _is_generated_client_path(context.path):
            return []
        findings: dict[tuple[int, int], Diagnostic] = {}
        project = self.project_indexes or ProjectIndexSet.single(context.path, context.source)
        self._collect_fresh_key_findings(context, project, findings)
        self._collect_unkeyed_write_findings(context, project, findings)
        return [findings[key] for key in sorted(findings)]

    def _collect_fresh_key_findings(
        self, context: PythonFileContext, project: ProjectIndexSet, findings: dict[tuple[int, int], Diagnostic]
    ) -> None:
        if not any(name in context.source for name in ("uuid4", "uuid7")):
            return
        retrying: dict[_Function, bool] = {}
        for call in context.nodes(ast.Call):
            function = _fresh_write_owner(call, context)
            if function is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            if function not in retrying:
                retrying[function] = not has_own_yield(function) and _can_retry(
                    function.decorator_list[0], context, project
                )
            if retrying[function]:
                findings[call.lineno, call.col_offset + 1] = Diagnostic(
                    context.path, call.lineno, call.col_offset + 1, self.code, _FRESH_KEY_MESSAGE, Severity.WARNING
                )

    def _collect_unkeyed_write_findings(
        self, context: PythonFileContext, project: ProjectIndexSet, findings: dict[tuple[int, int], Diagnostic]
    ) -> None:
        resolver = _PolicyResolver(context, project)
        scope_index = _ModuleScopeIndex.from_context(context)
        local_policies = resolver.collect_local_policies(scope_index.functions)
        self._check_decorated_functions(resolver, scope_index, findings)
        self._check_wrapper_calls(resolver, scope_index, local_policies, findings)
        self._check_retry_loops(resolver, scope_index, local_policies, findings)

    def _check_decorated_functions(
        self,
        resolver: _PolicyResolver,
        scope_index: _ModuleScopeIndex,
        findings: dict[tuple[int, int], Diagnostic],
    ) -> None:
        for fn in scope_index.functions:
            if not fn.decorator_list or has_own_yield(fn):
                continue
            unsafe_decorator = next(
                (decorator for decorator in fn.decorator_list if resolver.expression_allows_replay(decorator)),
                None,
            )
            if unsafe_decorator is None or _has_idempotency_evidence(fn) or _is_oauth_refresh_grant(fn):
                continue
            if resolver.context.suppressions.is_suppressed(
                fn.lineno, self.code
            ) or resolver.context.suppressions.is_suppressed(unsafe_decorator.lineno, self.code):
                continue
            if _function_sends_write(fn, scope_index, resolver.context, resolver.project) or _method_param_write_called(
                fn, resolver.context
            ):
                findings.setdefault(
                    (fn.lineno, fn.col_offset + 1),
                    Diagnostic(
                        resolver.context.path,
                        fn.lineno,
                        fn.col_offset + 1,
                        self.code,
                        _UNKEYED_WRITE_MESSAGE,
                        Severity.WARNING,
                    ),
                )

    def _check_wrapper_calls(
        self,
        resolver: _PolicyResolver,
        scope_index: _ModuleScopeIndex,
        local_policies: Mapping[_Function, frozenset[str]],
        findings: dict[tuple[int, int], Diagnostic],
    ) -> None:
        for call in resolver.context.nodes(ast.Call):
            if not isinstance(call.func, ast.Call) or not call.func.args:
                continue
            if resolver.context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            enclosing = _enclosing_function(call, resolver.context)
            scoped_policies = local_policies.get(enclosing) if enclosing is not None else None
            if not resolver.expression_allows_replay(call.func.func, scoped_policies):
                continue
            target = scope_index.resolve_target(call.func.args[0], enclosing)
            if (
                target is None
                or has_own_yield(target)
                or _has_idempotency_evidence(target)
                or _is_oauth_refresh_grant(target)
            ):
                continue
            if _wrapper_target_sends_write(target, enclosing, scope_index, resolver.context, resolver.project):
                findings.setdefault(
                    (call.lineno, call.col_offset + 1),
                    Diagnostic(
                        resolver.context.path,
                        call.lineno,
                        call.col_offset + 1,
                        self.code,
                        _UNKEYED_WRITE_MESSAGE,
                        Severity.WARNING,
                    ),
                )

    def _check_retry_loops(
        self,
        resolver: _PolicyResolver,
        scope_index: _ModuleScopeIndex,
        local_policies: Mapping[_Function, frozenset[str]],
        findings: dict[tuple[int, int], Diagnostic],
    ) -> None:
        for loop in resolver.context.nodes(ast.For, ast.AsyncFor):
            if resolver.context.suppressions.is_suppressed(loop.lineno, self.code):
                continue
            enclosing = _enclosing_function(loop, resolver.context)
            scoped_policies = local_policies.get(enclosing) if enclosing is not None else None
            if not resolver.expression_allows_replay(loop.iter, scoped_policies):
                continue
            if _nodes_have_idempotency_evidence(loop.body) or _nodes_are_oauth_refresh_grant(loop.body):
                continue
            if _stmts_send_write(loop.body, enclosing, scope_index, resolver.context, resolver.project, depth=0):
                findings.setdefault(
                    (loop.lineno, loop.col_offset + 1),
                    Diagnostic(
                        resolver.context.path,
                        loop.lineno,
                        loop.col_offset + 1,
                        self.code,
                        _UNKEYED_WRITE_MESSAGE,
                        Severity.WARNING,
                    ),
                )


def _is_generated_client_path(path: object) -> bool:
    posix = PurePosixPath(str(path)).as_posix()
    return any(part in posix for part in ("/internal_client/", "/_client/generated/"))


class _ModuleScopeIndex:
    def __init__(
        self,
        functions: tuple[_Function, ...],
        module_functions: dict[str, _Function],
        owner_class: dict[_Function, ast.ClassDef],
        class_methods: dict[ast.ClassDef, dict[str, _Function]],
    ) -> None:
        self.functions = functions
        self.module_functions = module_functions
        self.owner_class = owner_class
        self.class_methods = class_methods

    @classmethod
    def from_context(cls, context: PythonFileContext) -> _ModuleScopeIndex:
        tree = context.tree
        if tree is None:
            return cls((), {}, {}, {})
        functions = tuple(context.nodes(ast.FunctionDef, ast.AsyncFunctionDef))
        module_functions = {
            node.name: node for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        owner_class: dict[_Function, ast.ClassDef] = {}
        class_methods: dict[ast.ClassDef, dict[str, _Function]] = {}
        for class_def in context.nodes(ast.ClassDef):
            methods: dict[str, _Function] = {}
            for member in class_def.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    owner_class[member] = class_def
                    methods[member.name] = member
            class_methods[class_def] = methods
        return cls(functions, module_functions, owner_class, class_methods)

    def methods_for(self, fn: _Function | None) -> dict[str, _Function]:
        if fn is None:
            return {}
        owner = self.owner_class.get(fn)
        return self.class_methods.get(owner, {}) if owner is not None else {}

    def resolve_target(self, expr: ast.expr, enclosing: _Function | None) -> _Function | None:
        match expr:
            case ast.Attribute(value=ast.Name(id="self"), attr=name):
                return self.methods_for(enclosing).get(name)
            case ast.Name(id=name):
                return self.module_functions.get(name)
            case _:
                return None


class _PolicyResolver:
    def __init__(self, context: PythonFileContext, project: ProjectIndexSet) -> None:
        self.context = context
        self.project = project
        self._providers: dict[str, PythonFileContext | None] = {}

    def collect_local_policies(self, functions: Sequence[_Function]) -> dict[_Function, frozenset[str]]:
        result: dict[_Function, frozenset[str]] = {}
        for fn in functions:
            bound: set[str] = set()
            for node in ast.walk(fn):
                match node:
                    case (
                        ast.Assign(targets=[ast.Name(id=name)], value=value)
                        | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                    ):
                        if self.expression_allows_replay(value, frozenset(bound)):
                            bound.add(name)
                    case _:
                        pass
            if bound:
                result[fn] = frozenset(bound)
        return result

    def expression_allows_replay(
        self,
        expr: ast.expr,
        local_policies: frozenset[str] | None = None,
        *,
        depth: int = 0,
    ) -> bool:
        return self._resolve_in(expr, self.context, local_policies=local_policies, depth=depth)

    def _resolve_in(
        self,
        expr: ast.expr,
        context: PythonFileContext,
        *,
        local_policies: frozenset[str] | None = None,
        depth: int = 0,
    ) -> bool:
        if depth >= _MAX_DEPTH:
            return False
        match expr:
            case ast.Attribute(value=inner, attr="wraps"):
                return self._resolve_in(inner, context, local_policies=local_policies, depth=depth + 1)
            case ast.Call():
                return self._resolve_call(expr, context, local_policies=local_policies, depth=depth)
            case ast.Name(id=name):
                if local_policies is not None and name in local_policies:
                    return True
                return self._resolve_name(expr, context, depth=depth)
            case ast.Attribute(value=ast.Name(id=module_alias), attr=member_name):
                return self._resolve_qualified_attr(module_alias, member_name, context, depth=depth)
            case _:
                return False

    def _resolve_call(
        self,
        call: ast.Call,
        context: PythonFileContext,
        *,
        local_policies: frozenset[str] | None,
        depth: int,
    ) -> bool:
        qualified = context.static_resource_provenance.runtime_import_name(call.func)
        if qualified in (_RETRY_DECORATORS | _RETRYING_FACTORIES):
            return _call_is_unsafe_policy(call, context)
        match call.func:
            case ast.Name(id=name):
                if local_policies is not None and name in local_policies:
                    return True
                return self._resolve_factory_name(call.func, context, depth=depth)
            case ast.Attribute(value=ast.Name(id=module_alias), attr=member_name):
                return self._resolve_qualified_attr(module_alias, member_name, context, depth=depth)
            case _:
                return False

    def _resolve_name(self, node: ast.Name, context: PythonFileContext, *, depth: int) -> bool:
        if node.id in context.binding_inventory.mutated:
            return False
        provenance = context.static_resource_provenance
        match provenance.runtime_binding(node.id, node):
            case ast.Name() as binding:
                value = provenance.assignment_value(binding, node)
                return value is not None and self._resolve_in(value, context, depth=depth + 1)
            case ast.alias() as binding:
                return self._resolve_import_alias(binding, context, depth=depth)
            case _:
                return False

    def _resolve_factory_name(self, node: ast.Name, context: PythonFileContext, *, depth: int) -> bool:
        if node.id in context.binding_inventory.mutated:
            return False
        provenance = context.static_resource_provenance
        match provenance.runtime_binding(node.id, node):
            case ast.FunctionDef() as fn:
                return self._function_returns_unsafe_policy(fn, context, depth=depth)
            case ast.Name() as binding:
                value = provenance.assignment_value(binding, node)
                return value is not None and self._resolve_in(value, context, depth=depth + 1)
            case ast.alias() as binding:
                return self._resolve_import_alias(binding, context, depth=depth)
            case _:
                return False

    def _resolve_qualified_attr(
        self, module_alias: str, member_name: str, context: PythonFileContext, *, depth: int
    ) -> bool:
        if context.tree is None or (unit := self.project.unit(context.path)) is None:
            return False
        imported = unit.imports.get(module_alias)
        if imported is None or imported.name:
            return False
        if (provider := self._provider_context(imported.module)) is None:
            return False
        return self._resolve_module_symbol(provider, member_name, depth=depth + 1)

    def _resolve_import_alias(self, binding: ast.alias, context: PythonFileContext, *, depth: int) -> bool:
        match context.parents.get(binding):
            case ast.ImportFrom(module=str() as module, level=0) as statement if (
                context.parents.get(statement) is context.tree
            ):
                pass
            case _:
                return False
        if module == "tenacity" and binding.name == "retry":
            return True
        if (provider := self._provider_context(module)) is None:
            return False
        return self._resolve_module_symbol(provider, binding.name, depth=depth + 1)

    def _resolve_module_symbol(self, provider: PythonFileContext, symbol_name: str, *, depth: int) -> bool:
        if provider.tree is None or depth >= _MAX_DEPTH:
            return False
        for stmt in provider.tree.body:
            match stmt:
                case (
                    ast.Assign(targets=[ast.Name(id=name)], value=value)
                    | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                ) if name == symbol_name:
                    return self._resolve_in(value, provider, depth=depth + 1)
                case ast.FunctionDef(name=name) if name == symbol_name:
                    return self._function_returns_unsafe_policy(stmt, provider, depth=depth + 1)
                case _:
                    pass
        return False

    def _function_returns_unsafe_policy(self, fn: ast.FunctionDef, context: PythonFileContext, *, depth: int) -> bool:
        if depth >= _MAX_DEPTH:
            return False
        for node in ast.walk(fn):
            if (
                isinstance(node, ast.Return)
                and node.value is not None
                and self._resolve_in(node.value, context, depth=depth + 1)
            ):
                return True
        return False

    def _provider_context(self, module: str) -> PythonFileContext | None:
        if module in self._providers:
            return self._providers[module]
        provider = self.project.source_unit(module)
        if provider is None or provider.tree is None:
            self._providers[module] = None
            return None
        owner = PythonFileContext(provider.path, provider.source, self.context.session)
        if owner.generated or owner.has_wildcard_import or owner.dynamic_namespace:
            self._providers[module] = None
            return None
        self._providers[module] = owner
        return owner


def _enclosing_function(node: ast.AST, context: PythonFileContext) -> _Function | None:
    current = context.parents.get(node)
    while current is not None:
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            return current
        current = context.parents.get(current)
    return None


def _has_idempotency_evidence(node: ast.AST) -> bool:
    for child in ast.walk(node):
        match child:
            case ast.Name(id=text) | ast.Attribute(attr=text) | ast.arg(arg=text):
                if "idempot" in text.lower():
                    return True
            case ast.keyword(arg=str() as text):
                if "idempot" in text.lower():
                    return True
            case ast.Constant(value=str() as text):
                if "idempot" in text.lower():
                    return True
            case _:
                pass
    return False


def _nodes_have_idempotency_evidence(stmts: Iterable[ast.stmt]) -> bool:
    return any(_has_idempotency_evidence(stmt) for stmt in stmts)


def _is_oauth_refresh_grant(node: ast.AST) -> bool:
    for child in ast.walk(node):
        match child:
            case ast.Dict(keys=keys, values=values):
                for key, value in zip(keys, values, strict=True):
                    if isinstance(key, ast.Constant) and key.value == "refresh_token":
                        return True
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "grant_type"
                        and isinstance(value, ast.Constant)
                        and value.value == "refresh_token"
                    ):
                        return True
            case ast.keyword(arg="grant_type", value=ast.Constant(value="refresh_token")):
                return True
            case _:
                pass
    return False


def _nodes_are_oauth_refresh_grant(stmts: Iterable[ast.stmt]) -> bool:
    return any(_is_oauth_refresh_grant(stmt) for stmt in stmts)


def _wrapper_target_sends_write(
    target: _Function,
    enclosing: _Function | None,
    scope_index: _ModuleScopeIndex,
    context: PythonFileContext,
    project: ProjectIndexSet,
) -> bool:
    if _function_sends_write(target, scope_index, context, project):
        return True
    return (
        enclosing is not None
        and _has_method_param(target)
        and not _has_idempotency_evidence(enclosing)
        and not _is_oauth_refresh_grant(enclosing)
        and _method_param_write_called(enclosing, context)
    )


def _function_sends_write(
    fn: _Function,
    scope_index: _ModuleScopeIndex,
    context: PythonFileContext,
    project: ProjectIndexSet,
    *,
    depth: int = 0,
) -> bool:
    return _stmts_send_write(fn.body, fn, scope_index, context, project, depth=depth)


def _stmts_send_write(
    stmts: Sequence[ast.stmt],
    owner_fn: _Function | None,
    scope_index: _ModuleScopeIndex,
    context: PythonFileContext,
    project: ProjectIndexSet,
    *,
    depth: int,
) -> bool:
    class_methods = scope_index.methods_for(owner_fn)
    for stmt in stmts:
        for node in ast.walk(stmt):
            if not isinstance(node, ast.Call):
                continue
            if _call_sends_write_directly(node, context, project):
                return True
            if depth == 0:
                callee = _resolve_same_file_callee(node.func, class_methods, scope_index.module_functions)
                if (
                    callee is not None
                    and callee is not owner_fn
                    and _function_sends_write(callee, scope_index, context, project, depth=1)
                ):
                    return True
    return False


def _call_sends_write_directly(call: ast.Call, context: PythonFileContext, project: ProjectIndexSet) -> bool:
    func = call.func
    if context.static_resource_provenance.runtime_import_name(func) in _HTTPX_WRITES:
        return True
    if isinstance(func, ast.Attribute):
        if func.attr in _CLIENT_WRITES and not (
            isinstance(func.value, ast.Name) and func.value.id in _NON_HTTP_RECEIVERS
        ):
            return True
        if func.attr in _REQUEST_METHODS and call.args and _is_write_method_expr(call.args[0]):
            return True
        if (
            func.attr in _GEN_CLIENT_CALLS
            and isinstance(func.value, ast.Name)
            and not _QUERY_OPERATION_PATTERN.search(f"{func.value.id}_")
            and _generated_operation_is_write(func.value, context, project)
        ):
            return True
    return any(keyword.arg == "method" and _is_write_method_expr(keyword.value) for keyword in call.keywords)


def _is_write_method_expr(expr: ast.expr) -> bool:
    match expr:
        case ast.Constant(value=str() as text):
            return text.upper() in _WRITE_METHODS
        case ast.Attribute(attr=name):
            return name.upper() in _WRITE_METHODS
        case _:
            return False


def _generated_operation_is_write(module_name: ast.Name, context: PythonFileContext, project: ProjectIndexSet) -> bool:
    if (unit := project.unit(context.path)) is None:
        return False
    if (symbol := unit.imports.get(module_name.id)) is None:
        return False
    target_module = f"{symbol.module}.{symbol.name}" if symbol.name else symbol.module
    if (op_unit := project.source_unit(target_module)) is None:
        return False
    match = _GENERATED_OP_METHOD_PATTERN.search(op_unit.source)
    return match is not None and match.group(1).upper() in _WRITE_METHODS


def _resolve_same_file_callee(
    func: ast.expr,
    class_methods: Mapping[str, _Function],
    module_functions: Mapping[str, _Function],
) -> _Function | None:
    match func:
        case ast.Attribute(value=ast.Name(id="self"), attr=name):
            return class_methods.get(name)
        case ast.Name(id=name):
            return module_functions.get(name)
        case _:
            return None


def _has_method_param(fn: _Function) -> bool:
    return any(arg.arg == "method" for arg in (*fn.args.args, *fn.args.kwonlyargs))


def _method_param_write_called(fn: _Function, context: PythonFileContext) -> bool:
    if not _has_method_param(fn):
        return False
    positional_index = _method_positional_index(fn)
    return any(
        _callee_name(call.func) == fn.name and _call_passes_write_method(call, positional_index)
        for call in context.nodes(ast.Call)
    )


def _method_positional_index(fn: _Function) -> int | None:
    params = [arg.arg for arg in fn.args.args]
    if "method" not in params:
        return None
    offset = 1 if params and params[0] in {"self", "cls"} else 0
    idx = params.index("method") - offset
    return idx if idx >= 0 else None


def _callee_name(func: ast.expr) -> str | None:
    match func:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name
        case _:
            return None


def _call_passes_write_method(call: ast.Call, positional_index: int | None) -> bool:
    if any(keyword.arg == "method" and _is_write_method_expr(keyword.value) for keyword in call.keywords):
        return True
    return (
        positional_index is not None
        and len(call.args) > positional_index
        and _is_write_method_expr(call.args[positional_index])
    )


def _call_is_unsafe_policy(call: ast.Call, context: PythonFileContext) -> bool:
    qualified = context.static_resource_provenance.runtime_import_name(call.func)
    if qualified not in (_RETRY_DECORATORS | _RETRYING_FACTORIES):
        return False
    if call.args and qualified in _RETRY_DECORATORS and not call.keywords:
        return False
    keywords = {item.arg: item.value for item in call.keywords}
    if None in keywords:
        return False
    stop = keywords.get("stop")
    if stop is not None and _is_single_attempt_stop(stop, context):
        return False
    predicate = keywords.get("retry")
    return predicate is None or _predicate_admits_lost_response(predicate, context)


def _is_single_attempt_stop(stop: ast.expr, context: PythonFileContext) -> bool:
    match stop:
        case ast.Call(func=func, args=[ast.Constant(value=int() as attempts)], keywords=[]) if (
            context.static_resource_provenance.runtime_import_name(func) in _STOP_ATTEMPT_FACTORIES
        ):
            return attempts <= 1
        case _:
            return False


def _predicate_admits_lost_response(predicate: ast.expr, context: PythonFileContext) -> bool:
    pending = [predicate]
    while pending:
        match pending.pop():
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                pending.extend((right, left))
            case ast.Call() as call:
                if _predicate_call_admits_lost_response(call, context, pending):
                    return True
            case _:
                pass
    return False


def _predicate_call_admits_lost_response(call: ast.Call, context: PythonFileContext, pending: list[ast.expr]) -> bool:
    qualified = context.static_resource_provenance.runtime_import_name(call.func)
    if qualified in _RETRY_EXCEPTION_TYPE:
        return _exception_type_predicate_is_unsafe(call, context)
    if qualified in _RETRY_EXCEPTION_PRED:
        return _exception_func_predicate_is_unsafe(call, context)
    if qualified in _RETRY_COMBINATORS:
        if qualified.endswith("retry_any"):
            pending.extend(reversed(call.args))
            return False
        return bool(call.args) and all(_predicate_admits_lost_response(arg, context) for arg in call.args)
    return False


def _exception_type_predicate_is_unsafe(call: ast.Call, context: PythonFileContext) -> bool:
    if not call.args:
        return True
    names = _resolve_exception_names(call.args[0], context, depth=0)
    return names is not None and bool(names & _READ_PHASE_NAMES)


def _resolve_exception_names(expr: ast.expr, context: PythonFileContext, *, depth: int) -> frozenset[str] | None:
    if depth >= _MAX_DEPTH:
        return None
    match expr:
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            collected: set[str] = set()
            for element in elts:
                resolved = _resolve_exception_names(element, context, depth=depth + 1)
                if resolved is None:
                    return None
                collected.update(resolved)
            return frozenset(collected)
        case ast.Attribute(attr=attr):
            return frozenset({attr})
        case ast.Name(id=name):
            binding = context.static_resource_provenance.runtime_binding(name, expr)
            if isinstance(binding, ast.Name):
                value = context.static_resource_provenance.assignment_value(binding, expr)
                if value is not None:
                    return _resolve_exception_names(value, context, depth=depth + 1)
            return frozenset({name})
        case _:
            return None


def _exception_func_predicate_is_unsafe(
    call: ast.Call, context: PythonFileContext, *, visited: frozenset[str] = frozenset()
) -> bool:
    if not call.args:
        return False
    target = call.args[0]
    name = target.attr if isinstance(target, ast.Attribute) else target.id if isinstance(target, ast.Name) else None
    if name is None or name in visited or context.tree is None:
        return False
    if (fn := _find_same_module_function(context.tree, name)) is None:
        return False
    return _predicate_function_is_unsafe(fn, context, visited=visited | {name})


def _find_same_module_function(tree: ast.Module, name: str) -> _Function | None:
    for node in tree.body:
        match node:
            case ast.FunctionDef(name=fn_name) | ast.AsyncFunctionDef(name=fn_name) if fn_name == name:
                return node
            case ast.ClassDef(body=body):
                for member in body:
                    if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name == name:
                        return member
            case _:
                pass
    return None


def _predicate_function_is_unsafe(fn: _Function, context: PythonFileContext, *, visited: frozenset[str]) -> bool:
    if len(visited) >= _MAX_DEPTH or context.tree is None:
        return False
    source_text = ast.unparse(fn)
    if _SAFE_PREDICATE_PATTERN.search(source_text):
        return False
    tested_names: set[str] = set()
    for node in ast.walk(fn):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "isinstance"
            and len(node.args) == _ISINSTANCE_ARITY
        ):
            tested_names.update(_names_in_expr(node.args[1]))
        elif isinstance(node, ast.ExceptHandler) and node.type is not None:
            tested_names.update(_names_in_expr(node.type))
    if tested_names & _READ_PHASE_NAMES:
        return True
    if _SERVER_ERROR_PREDICATE_PATTERN.search(source_text):
        return True
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id not in visited:
            helper = _find_same_module_function(context.tree, node.func.id)
            if helper is not None and _predicate_function_is_unsafe(helper, context, visited=visited | {node.func.id}):
                return True
    return False


def _names_in_expr(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        match child:
            case ast.Name(id=text) | ast.Attribute(attr=text):
                names.add(text)
            case _:
                pass
    return names


def _fresh_write_owner(call: ast.Call, context: PythonFileContext) -> _Function | None:
    key = _header_value(call)
    if key is None:
        return None
    function = _immediate_function(call, context)
    if function is None or len(function.decorator_list) != 1:
        return None
    return function if _fresh_key(key, function, context) and _httpx_write(call, function, context) else None


def _header_value(call: ast.Call) -> ast.expr | None:
    headers = next((item.value for item in call.keywords if item.arg == "headers"), None)
    if not isinstance(headers, ast.Dict) or any(item.arg is None for item in call.keywords):
        return None
    matches: list[ast.expr] = []
    for key, value in zip(headers.keys, headers.values, strict=True):
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            return None
        if key.value.lower() == _HEADER:
            matches.append(value)
    return matches[0] if len(matches) == 1 else None


def _immediate_function(call: ast.Call, context: PythonFileContext) -> _Function | None:
    match context.parents.get(call):
        case ast.Await() as awaited:
            expression: ast.expr = awaited
            statement = context.parents.get(awaited)
        case statement:
            expression = call
    match statement:
        case ast.Return(value=value) | ast.Expr(value=value) | ast.Assign(value=value) | ast.AnnAssign(value=value):
            if value is expression:
                match context.parents.get(statement):
                    case ast.FunctionDef() | ast.AsyncFunctionDef() as owner:
                        return owner
                    case _:
                        pass
        case _:
            pass
    return None


def _fresh_key(key: ast.expr, function: _Function, context: PythonFileContext) -> bool:
    provenance = context.static_resource_provenance
    match key:
        case ast.Name(id=name):
            target = provenance.runtime_binding(name, key)
            if not isinstance(target, ast.Name) or provenance.scope(target) is not function:
                return False
            value = provenance.assignment_value(target, key)
        case _:
            value = key
    match value:
        case ast.Attribute(value=ast.Call() as generator, attr="hex"):
            pass
        case ast.Call(func=ast.Name(id="str"), args=[ast.Call() as generator], keywords=[]) if (
            context.imports.builtin_is_unshadowed("str")
        ):
            pass
        case _:
            return False
    return (
        not generator.args
        and not generator.keywords
        and provenance.runtime_import_name(generator.func) in _UUID_FACTORIES
    )


def _httpx_write(call: ast.Call, function: _Function, context: PythonFileContext) -> bool:
    if context.static_resource_provenance.runtime_import_name(call.func) in _HTTPX_WRITES:
        return True
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _CLIENT_WRITES:
        return False
    receiver = call.func.value
    if not isinstance(receiver, ast.Name) or receiver.id in context.binding_inventory.mutated:
        return False
    parameter = context.static_resource_provenance.runtime_binding(receiver.id, receiver)
    if not isinstance(parameter, ast.arg) or context.static_resource_provenance.scope(parameter) is not function:
        return False
    annotation = parameter.annotation
    if (
        annotation is None
        or context.module_imports.resolved_qualified_name(annotation) not in ASYNC_CLIENTS | SYNC_CLIENTS
    ):
        return False
    root = annotation.value if isinstance(annotation, ast.Attribute) else annotation
    if not isinstance(root, ast.Name) or root.id in context.binding_inventory.mutated:
        return False
    target = context.static_resource_provenance.binding(root.id, function)
    return isinstance(target, ast.alias) and context.static_resource_provenance.scope(target) is context.tree


def _can_retry(decorator: ast.expr, context: PythonFileContext, project: ProjectIndexSet) -> bool:
    match decorator:
        case ast.Call():
            return _allows_replay(decorator, context, _RETRY_DECORATORS)
        case ast.Name(id=name) if name not in context.binding_inventory.mutated:
            provenance = context.static_resource_provenance
            match provenance.runtime_binding(name, decorator):
                case ast.Name() as binding:
                    return _wrapper_can_retry(provenance.assignment_value(binding, decorator), context)
                case ast.alias() as binding:
                    return _imported_wrapper_can_retry(binding, context, project)
                case _:
                    return False
        case _:
            return False


def _imported_wrapper_can_retry(binding: ast.alias, context: PythonFileContext, project: ProjectIndexSet) -> bool:
    match context.parents.get(binding):
        case ast.ImportFrom(module=str() as module, level=0) as statement if (
            context.parents.get(statement) is context.tree
        ):
            pass
        case _:
            return False
    if module == "tenacity" and binding.name == "retry":
        return True
    provider = project.source_unit(module)
    if provider is None or provider.tree is None:
        return False
    owner = PythonFileContext(provider.path, provider.source, context.session)
    if owner.generated or owner.has_wildcard_import or owner.dynamic_namespace:
        return False
    bindings = owner.binding_inventory.bindings.get(provider.tree, {}).get(binding.name, ())
    if len(bindings) != 1 or not isinstance(target := bindings[0], ast.Name):
        return False
    match owner.parents.get(target):
        case ast.Assign(targets=[_], value=value) | ast.AnnAssign(value=value) as assignment if (
            owner.parents.get(assignment) is provider.tree
        ):
            return _wrapper_can_retry(value, owner)
        case _:
            return False


def _wrapper_can_retry(value: ast.expr | None, context: PythonFileContext) -> bool:
    match value:
        case ast.Call():
            return _allows_replay(value, context, _RETRY_DECORATORS)
        case ast.Attribute(value=ast.Call() as constructor, attr="wraps"):
            return _allows_replay(_factory_result(constructor, context), context, _RETRYING_FACTORIES)
        case _:
            return False


def _factory_result(call: ast.Call, context: PythonFileContext) -> ast.Call:
    if not isinstance(call.func, ast.Name) or call.args or call.keywords:
        return call
    target = context.static_resource_provenance.runtime_binding(call.func.id, call.func)
    match target:
        case ast.FunctionDef(body=[ast.Return(value=ast.Call() as result)], decorator_list=[]) if (
            target.lineno < call.lineno
        ):
            return result
        case _:
            return call


def _allows_replay(call: ast.Call, context: PythonFileContext, factories: frozenset[str]) -> bool:
    provenance = context.static_resource_provenance
    if call.args or provenance.runtime_import_name(call.func) not in factories:
        return False
    keywords = {item.arg: item.value for item in call.keywords}
    if None in keywords:
        return False
    stop = keywords.get("stop")
    if stop is not None and not _multiple_attempts(stop, context):
        return False
    predicate = keywords.get("retry")
    return predicate is None or _catches_lost_response(predicate, context)


def _multiple_attempts(stop: ast.expr, context: PythonFileContext) -> bool:
    match stop:
        case ast.Call(func=func, args=[ast.Constant(value=int() as attempts)], keywords=[]):
            return attempts > 1 and context.static_resource_provenance.runtime_import_name(func) in (
                _STOP_ATTEMPT_FACTORIES
            )
        case _:
            return False


def _catches_lost_response(predicate: ast.expr, context: PythonFileContext) -> bool:
    pending = [predicate]
    while pending:
        match pending.pop():
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                pending.extend((right, left))
            case expression if _catches_exception_type(expression, context):
                return True
            case _:
                pass
    return False


def _catches_exception_type(predicate: ast.expr, context: PythonFileContext) -> bool:
    match predicate:
        case ast.Call(func=func, args=[exceptions], keywords=[]) if (
            context.static_resource_provenance.runtime_import_name(func) == "tenacity.retry_if_exception_type"
        ):
            match exceptions:
                case ast.Tuple(elts=errors):
                    return any(_ambiguous_error(error, context) for error in errors)
                case _:
                    return _ambiguous_error(exceptions, context)
        case _:
            return False


def _ambiguous_error(node: ast.expr, context: PythonFileContext) -> bool:
    match node:
        case ast.Attribute(value=ast.Name() as root) | (ast.Name() as root):
            pass
        case _:
            return False
    if root.id in context.binding_inventory.mutated:
        return False
    match context.static_resource_provenance.runtime_binding(root.id, root):
        case ast.alias() as binding:
            return import_name_for_binding(node, binding, context.parents.get(binding)) in _AMBIGUOUS_ERRORS
        case _:
            return node is root and root.id == "Exception" and context.imports.builtin_is_unshadowed("Exception")
