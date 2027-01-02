import ast
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._binding_inventory import BindingInventory
from sarj_python_lint.rules._uvicorn_server import public_uvicorn_calls


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


_OPTION: Final = "timeout_keep_alive"
_UVICORN_DEFAULT_SECONDS: Final = 5


@final
class RequireServerKeepAliveTimeout(Rule):
    id = "require-server-keep-alive-timeout"
    code = "SARJ897"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A Uvicorn server without timeout_keep_alive closes idle connections after 5 seconds.",
        rationale=(
            "Uvicorn's default timeout_keep_alive is 5 seconds, shorter than the idle connection pools of "
            "reverse proxies and load balancers (typically 60 seconds or more). When Uvicorn closes an idle "
            "TCP socket right as the proxy reuses it for a new request, the client receives a 502 Bad Gateway "
            "with no application log."
        ),
        remediation=(
            "Pass timeout_keep_alive in seconds above the upstream proxy or load balancer idle keep-alive "
            "timeout (for example 65 or 75 seconds behind a 60-second proxy) so the proxy closes idle "
            "connections first."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks uvicorn.run, uvicorn.Config, and calls through a parameter whose default is uvicorn.run.",
            "Reports when timeout_keep_alive is omitted, None, or statically resolves to 5 seconds or less.",
            "A server on a loopback address, which is the default host, and one with a literal reload=True are treated as local tools.",
            "Calls that unpack arguments, or use an import made inside a function, are not reported, and dynamic values are not compared with the proxy's limit.",
            "Uvicorn started from a shell command or a Dockerfile, and other servers, are not checked. Neither are tests.",
        ),
        examples={
            "default-keep-alive": RuleExample(
                title="Default five-second keep-alive races upstream proxy pools",
                outcome=ExampleOutcome.MATCH,
                files={"app/main.py": 'import uvicorn\n\nuvicorn.run("app.web:app", host="0.0.0.0", port=8080)\n'},
                focus_path="app/main.py",
                expected_count=1,
                public=True,
            ),
            "configured-keep-alive": RuleExample(
                title="Keep-alive outlives upstream proxy idle reuse",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/main.py": (
                        "import uvicorn\n\n"
                        'uvicorn.run("app.web:app", host="0.0.0.0", port=8080, timeout_keep_alive=65)\n'
                    )
                },
                focus_path="app/main.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None:
            return []
        calls = public_uvicorn_calls(context)
        if not calls:
            return []
        inventory: BindingInventory | None = None
        diagnostics: list[Diagnostic] = []
        for call in calls:
            if context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            value = _keep_alive_value(call)
            if value is None or _is_literal_short_or_none(value):
                is_short = True
            elif isinstance(value, ast.Name):
                if inventory is None:
                    inventory = BindingInventory.from_context(context)
                is_short = _name_resolves_short_or_none(value.id, call, inventory, tree)
            else:
                is_short = False
            if is_short:
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=call.lineno,
                        col=call.col_offset + 1,
                        code=self.code,
                        message=(
                            "Uvicorn closes idle connections too early when timeout_keep_alive is omitted or 5 "
                            "seconds or less, racing upstream reverse proxies into 502 errors; pass "
                            "timeout_keep_alive > 5."
                        ),
                        severity=Severity.WARNING,
                    )
                )
        return diagnostics


def _keep_alive_value(call: ast.Call) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == _OPTION), None)


def _is_literal_short_or_none(value: ast.expr) -> bool:
    if is_none(value):
        return True
    if (numeric := _static_number(value)) is not None:
        return numeric <= _UVICORN_DEFAULT_SECONDS
    return False


def _name_resolves_short_or_none(
    name: str,
    call: ast.Call,
    inventory: BindingInventory,
    tree: ast.Module,
) -> bool:
    if name in inventory.external_bindings:
        return False
    immediate_scope = inventory.scope(call)
    scope = immediate_scope
    while scope is not None and scope is not tree:
        if (not isinstance(scope, ast.ClassDef) or scope is immediate_scope) and name in inventory.bindings.get(
            scope, {}
        ):
            return False
        scope = inventory.scope(scope)
    module_bindings = inventory.bindings.get(tree, {}).get(name, ())
    if not module_bindings:
        return False
    return all(_binding_is_short_or_none(binding, inventory.parents) for binding in module_bindings)


def _binding_is_short_or_none(binding: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if not isinstance(binding, ast.Name):
        return False
    match parents.get(binding):
        case ast.Assign(targets=[target], value=rhs) if target is binding:
            return _is_literal_short_or_none(rhs)
        case ast.AnnAssign(target=target, value=rhs) if target is binding and rhs is not None:
            return _is_literal_short_or_none(rhs)
        case _:
            return False


def _static_number(expr: ast.expr) -> int | float | None:
    match expr:
        case ast.Constant(value=int() | float() as number) if not isinstance(number, bool):
            return number
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as number)) if not isinstance(
            number, bool
        ):
            return -number
        case ast.UnaryOp(op=ast.UAdd(), operand=ast.Constant(value=int() | float() as number)) if not isinstance(
            number, bool
        ):
            return number
        case _:
            return None
