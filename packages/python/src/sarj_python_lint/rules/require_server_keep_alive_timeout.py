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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import (
    assigned_names,
    assigned_values,
    enclosing_scope,
    is_none,
)
from sarj_python_lint.rules._uvicorn_server import public_uvicorn_calls


if TYPE_CHECKING:
    from collections.abc import Sequence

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
            "timeout (for example 60 or 65 seconds behind a 60-second proxy) so the proxy closes idle "
            "connections first."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks uvicorn.run, uvicorn.Config, and calls through a parameter whose default is uvicorn.run.",
            "Reports when timeout_keep_alive is omitted or statically resolves to 5 seconds or less.",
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
                        'uvicorn.run("app.web:app", host="0.0.0.0", port=8080, timeout_keep_alive=60)\n'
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
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                message=(
                    "Uvicorn's default 5-second timeout_keep_alive closes idle connections ahead of reverse proxies, "
                    "causing 502 errors on reused sockets; pass timeout_keep_alive > 5."
                ),
                severity=Severity.WARNING,
            )
            for call in public_uvicorn_calls(context)
            if _has_short_or_default_keep_alive(call, context, tree)
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _has_short_or_default_keep_alive(call: ast.Call, context: PythonFileContext, tree: ast.Module) -> bool:
    return next(
        (_is_short_or_none(keyword.value, call, context, tree) for keyword in call.keywords if keyword.arg == _OPTION),
        True,
    )


def _is_short_or_none(value: ast.expr, call: ast.Call, context: PythonFileContext, tree: ast.Module) -> bool:
    if is_none(value):
        return True
    if (numeric := _static_number(value)) is not None:
        return numeric <= _UVICORN_DEFAULT_SECONDS
    if isinstance(value, ast.Name):
        if _is_locally_bound(value.id, call, context):
            return False
        values = [
            assigned
            for target, assigned in assigned_values(tree.body)
            if isinstance(target, ast.Name) and target.id == value.id
        ]
        if not values:
            return False
        resolved = [_static_number(assigned) for assigned in values]
        return all(number is not None and number <= _UVICORN_DEFAULT_SECONDS for number in resolved)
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


def _is_locally_bound(name: str, call: ast.Call, context: PythonFileContext) -> bool:
    node: ast.AST = call
    while isinstance(
        scope := enclosing_scope(context.parents, node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)),
        (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda),
    ):
        body = None if isinstance(scope, ast.Lambda) else scope.body
        if _scope_binds(scope.args, body, name):
            return True
        node = scope
    return False


def _scope_binds(arguments: ast.arguments, body: Sequence[ast.stmt] | None, name: str) -> bool:
    param_names = {arg.arg for arg in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)}
    if arguments.vararg is not None:
        param_names.add(arguments.vararg.arg)
    if arguments.kwarg is not None:
        param_names.add(arguments.kwarg.arg)
    if name in param_names:
        return True
    if body is None:
        return False
    return name in set(assigned_names(node for statement in body for node in walk_ast(statement)))
