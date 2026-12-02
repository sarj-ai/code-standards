from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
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
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from sarj_python_lint.rules._project_index import ProjectIndexSet


_HEADER = "idempotency-key"
_HEADER_PATTERN = re.compile(_HEADER, re.IGNORECASE)
_HTTPX_WRITES = frozenset({"httpx.post", "httpx.patch"})
_CLIENT_WRITES = frozenset({"post", "patch"})
_UUID_FACTORIES = frozenset({"uuid.uuid4", "uuid.uuid7"})
_RETRY_DECORATORS = frozenset({"tenacity.retry"})
_RETRYING_FACTORIES = frozenset({"tenacity.Retrying", "tenacity.AsyncRetrying", "tenacity.asyncio.AsyncRetrying"})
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
    }
)
_MESSAGE = "Create the Idempotency-Key once per logical write and pass it into the retried function."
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


@final
class StableRetryIdempotencyKey(ProjectRule):
    id = "stable-retry-idempotency-key"
    code = "SARJ625"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Reuse the same idempotency key when retrying an HTTPX write.",
        rationale=(
            "A server can apply a write before the client loses the response. A retry that sends a fresh "
            "Idempotency-Key can commit the same logical operation again even when the server deduplicates by key."
        ),
        remediation=(
            "For an endpoint with a documented idempotency contract, allocate the key at the logical operation "
            "boundary and pass it to every attempt. Otherwise reconcile ambiguous outcomes before resubmitting."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks direct HTTPX POST and PATCH calls in a singly decorated function's immediate body, using a "
                "literal Idempotency-Key header and a fresh UUID4 or UUID7 formatted with str or .hex, inline or in a "
                "directly assigned local. HTTPX client parameters need a directly imported Client or AsyncClient annotation."
            ),
            (
                "Recognizes Tenacity retry decorators and directly assigned wrappers in indexed source, including "
                "Retrying.wraps and AsyncRetrying.wraps from a zero-argument local factory with a single return. "
                "Recognizes default retries or explicit exception types that can include a lost response, and the "
                "default stop policy or a literal attempt count above one."
            ),
            "Indirect requests, dynamic policies and endpoint-specific deduplication guarantees require review.",
        ),
        examples=(
            RuleExample(
                example_id="uuid-regenerated-inside-attempt",
                title="The write sends a different idempotency key on each attempt",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/operations.py", _BAD),),
                focus_path=PurePosixPath("app/operations.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="uuid-created-before-retry",
                title="The caller allocates a key shared by every attempt",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/operations.py", _GOOD),),
                focus_path=PurePosixPath("app/operations.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if not _HEADER_PATTERN.search(context.source) or not any(name in context.source for name in ("uuid4", "uuid7")):
            return []
        if is_test_path(context.path) or is_test_support_path(context.path) or context.generated:
            return []
        if context.tree is None or context.has_wildcard_import or context.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        retrying: dict[ast.FunctionDef | ast.AsyncFunctionDef, bool] = {}
        for call in context.nodes(ast.Call):
            function = _fresh_write_owner(call, context)
            if function is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            if function not in retrying:
                retrying[function] = not has_own_yield(function) and _can_retry(
                    function.decorator_list[0], context, self.project_indexes
                )
            if retrying[function]:
                findings.append(
                    Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, _MESSAGE, Severity.WARNING)
                )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _fresh_write_owner(call: ast.Call, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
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


def _immediate_function(call: ast.Call, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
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


def _fresh_key(key: ast.expr, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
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


def _httpx_write(call: ast.Call, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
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


def _can_retry(decorator: ast.expr, context: PythonFileContext, project: ProjectIndexSet | None) -> bool:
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


def _imported_wrapper_can_retry(
    binding: ast.alias, context: PythonFileContext, project: ProjectIndexSet | None
) -> bool:
    match context.parents.get(binding):
        case ast.ImportFrom(module=str() as module, level=0) as statement if (
            context.parents.get(statement) is context.tree
        ):
            pass
        case _:
            return False
    if module == "tenacity" and binding.name == "retry":
        return True
    provider = project.source_unit(module) if project is not None else None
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
            return attempts > 1 and context.static_resource_provenance.runtime_import_name(func) in {
                "tenacity.stop_after_attempt",
                "tenacity.stop.stop_after_attempt",
            }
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
