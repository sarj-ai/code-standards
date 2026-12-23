from __future__ import annotations

import ast
from sys import stdlib_module_names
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
from sarj_python_lint.rules._ast_index import has_own_yield, walk as walk_ast
from sarj_python_lint.rules._httpx_clients import AIOHTTP_CLIENTS, ASYNC_CLIENTS, SYNC_CLIENTS, stable_binding
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_HTTPX_CLIENTS = ASYNC_CLIENTS | SYNC_CLIENTS | AIOHTTP_CLIENTS
_NON_CLIENT_MODULES = stdlib_module_names | frozenset({"anyio", "trio"})
_PYDANTIC_AI_AGENTS = frozenset({"pydantic_ai.Agent", "pydantic_ai.agent.Agent"})
_PYDANTIC_AI_RUN_CONTEXTS = frozenset({"iter", "run_stream", "run_stream_events"})
_ENDPOINT_KEYWORDS = frozenset(
    {"base_url", "url", "endpoint", "host", "transport", "session", "http_client", "credentials", "api_key"}
)
_BAD = "from sdk import Client\n\nclass Service:\n    def send(self):\n        with Client() as client:\n            return client.send()\n"
_GOOD = "from sdk import Client\n\nclass Service:\n    def __init__(self, client: Client):\n        self._client = client\n\n    def send(self):\n        return self._client.send()\n"


@final
class NoPerCallClient(Rule):
    id = "no-per-call-client"
    code = "SARJ634"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Inject a client instead of constructing and closing one inside a single method call.",
        rationale="Entering and exiting a client inside one method call rebuilds its connection pool and configuration on every call and hides its settings and lifetime from the composition root.",
        remediation="Construct the client once in the application lifespan, worker main or a context-manager factory and pass it through the constructor.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Matches an imported callee whose final name starts with an uppercase letter after any leading underscores, entered directly or through a local assigned once to that construction and entered by name or method call in the same instance method.",
            "Abstains when a positional, unpacked, base_url, url, endpoint, host, transport, session, http_client, credentials or api_key argument reads a method parameter other than self, directly or through a local assigned from one, because a per-call endpoint or credential cannot be injected as one instance.",
            "Pydantic AI Agent run contexts manage an individual run and are outside the rule's scope.",
            "Generators, module-level functions and nested functions are treated as composition roots.",
            "Local class definitions, standard-library classes and anyio or trio concurrency primitives are outside the rule's scope, and SARJ620 owns HTTPX and aiohttp HTTP clients.",
        ),
        examples={
            "per-call-client": RuleExample(
                title="Construct and close a client in one method",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": _BAD},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "injected-client": RuleExample(
                title="Inject a client owned by the composition root",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/service.py": _GOOD},
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        items = context.nodes(ast.withitem)
        if not items or context.has_wildcard_import or context.dynamic_namespace:
            return []
        findings: dict[ast.Call, Diagnostic] = {}
        for item in items:
            method = context.binding_inventory.scope(item)
            if (
                not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
                or not isinstance(context.parents.get(method), ast.ClassDef)
                or not (method.args.posonlyargs or method.args.args)
                or any(
                    (isinstance(decorator, ast.Name) and decorator.id in {"classmethod", "staticmethod"})
                    or _imported_name(context, decorator) in {"builtins.classmethod", "builtins.staticmethod"}
                    for decorator in method.decorator_list
                )
            ):
                continue
            construction = _construction(context, item.context_expr, method)
            if (
                construction is None
                or construction in findings
                or not _is_injectable_client(context, construction, item.context_expr, method)
                or has_own_yield(method)
                or context.suppressions.is_suppressed(construction.lineno, self.code)
            ):
                continue
            findings[construction] = Diagnostic(
                path=context.path,
                line=construction.lineno,
                col=construction.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=f"`{ast.unparse(construction.func)}` is constructed and closed inside one method call; inject a client owned by the composition root.",
            )
        return list(findings.values())


def _construction(
    context: PythonFileContext, expression: ast.expr, method: ast.FunctionDef | ast.AsyncFunctionDef
) -> ast.Call | None:
    match expression:
        case ast.Name(id=name) | ast.Call(func=ast.Attribute(value=ast.Name(id=name))):
            bindings = context.binding_inventory.bindings.get(method, {}).get(name, ())
        case _:
            bindings = ()
    assignment = context.parents.get(bindings[0]) if len(bindings) == 1 else None
    match assignment, expression:
        case ast.Assign(value=ast.Call() as construction, lineno=line), _ if line < expression.lineno:
            return construction
        case _, ast.Call() as direct:
            return direct
        case _:
            return None


def _is_injectable_client(
    context: PythonFileContext,
    construction: ast.Call,
    expression: ast.expr,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    qualified = _imported_name(context, construction.func)
    return (
        qualified is not None
        and qualified not in _HTTPX_CLIENTS
        and qualified.partition(".")[0] not in _NON_CLIENT_MODULES
        and qualified.rpartition(".")[2].lstrip("_")[:1].isupper()
        and not (
            qualified in _PYDANTIC_AI_AGENTS
            and isinstance(expression, ast.Call)
            and isinstance(expression.func, ast.Attribute)
            and expression.func.attr in _PYDANTIC_AI_RUN_CONTEXTS
        )
        and not _reads_parameter(context, construction, method)
    )


def _reads_parameter(
    context: PythonFileContext, construction: ast.Call, method: ast.FunctionDef | ast.AsyncFunctionDef
) -> bool:
    receiver = (method.args.posonlyargs or method.args.args)[0]
    scope = context.binding_inventory.bindings.get(method, {})
    pending = _endpoint_arguments(construction)
    seen: set[str] = set()
    while pending:
        names = {read.id for read in walk_ast(pending.pop()) if isinstance(read, ast.Name)} - seen
        seen |= names
        bindings = [binding for name in names for binding in scope.get(name, ())]
        if any(isinstance(binding, ast.arg) and binding is not receiver for binding in bindings):
            return True
        pending.extend(filter(None, (_bound_value(context, binding) for binding in bindings)))
    return False


def _endpoint_arguments(construction: ast.Call) -> list[ast.expr]:
    keywords = [keyword.value for keyword in construction.keywords if keyword.arg in _ENDPOINT_KEYWORDS | {None}]
    return [*construction.args, *keywords]


def _bound_value(context: PythonFileContext, binding: ast.AST) -> ast.expr | None:
    parent = context.parents.get(binding)
    while isinstance(parent, ast.Tuple | ast.List | ast.Starred):
        parent = context.parents.get(parent)
    match parent:
        case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value) | ast.AugAssign(value=value):
            return value
        case (
            ast.NamedExpr(value=value)
            | ast.withitem(context_expr=value)
            | ast.For(iter=value)
            | ast.AsyncFor(iter=value)
        ):
            return value
        case _:
            return None


def _imported_name(context: PythonFileContext, expression: ast.expr) -> str | None:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or root.id in context.binding_inventory.mutated:
        return None
    match stable_binding(context, root.id, expression):
        case ast.alias() as binding:
            return import_name_for_binding(expression, binding, context.parents.get(binding))
        case _:
            return None
