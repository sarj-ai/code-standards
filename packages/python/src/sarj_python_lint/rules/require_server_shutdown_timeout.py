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
    parameters_with_defaults,
    root_name,
)
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_RUN: Final = frozenset({"uvicorn.run", "uvicorn.main.run"})
_CONFIG: Final = frozenset({"uvicorn.Config", "uvicorn.config.Config"})
_OPTION: Final = "timeout_graceful_shutdown"
_LOOPBACK: Final = frozenset({"127.0.0.1", "::1", "localhost"})


@final
class RequireServerShutdownTimeout(Rule):
    id = "require-server-shutdown-timeout"
    code = "SARJ864"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A Uvicorn server without timeout_graceful_shutdown waits forever for open requests.",
        rationale=(
            "On SIGTERM, Uvicorn waits for open requests and only then runs the lifespan cleanup. The wait has no "
            "limit by default, so one streaming response or stuck request keeps the process up until the platform "
            "kills it. The cleanup then never runs: pools stay open, and buffered logs and events are lost."
        ),
        remediation=(
            "Pass timeout_graceful_shutdown in seconds. Choose less than the platform's time between SIGTERM and "
            "SIGKILL, and leave enough of it for the lifespan cleanup."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks uvicorn.run, uvicorn.Config, and calls through a parameter whose default is uvicorn.run.",
            "A server on a loopback address, which is the default host, and one with a literal reload=True are treated as local tools.",
            "Calls that unpack arguments, or use an import made inside a function, are not reported, and the chosen number is not compared with the platform's limit.",
            "Uvicorn started from a shell command or a Dockerfile, and other servers, are not checked. Neither are tests.",
        ),
        examples={
            "unbounded-shutdown": RuleExample(
                title="One open stream blocks the cleanup",
                outcome=ExampleOutcome.MATCH,
                files={"app/main.py": 'import uvicorn\n\nuvicorn.run("app.web:app", host="0.0.0.0", port=8080)\n'},
                focus_path="app/main.py",
                expected_count=1,
                public=True,
            ),
            "bounded-shutdown": RuleExample(
                title="Open requests get five seconds",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/main.py": (
                        "import uvicorn\n\n"
                        'uvicorn.run("app.web:app", host="0.0.0.0", port=8080, timeout_graceful_shutdown=5)\n'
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
        if (
            "uvicorn" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        shadowed = ambiguous_import_names(context)
        if "*" in shadowed:
            return []
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                message=(
                    "Uvicorn waits forever for open requests at shutdown, so the lifespan cleanup may never run; "
                    "pass timeout_graceful_shutdown."
                ),
                severity=Severity.WARNING,
            )
            for call in context.nodes(ast.Call)
            if _waits_without_limit(call)
            and _starts_uvicorn(call, context, shadowed)
            and not _is_local_tool(call, context.tree)
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _waits_without_limit(call: ast.Call) -> bool:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    if None in options or any(isinstance(argument, ast.Starred) for argument in call.args):
        return False
    return _OPTION not in options or is_none(options[_OPTION])


def _starts_uvicorn(call: ast.Call, context: PythonFileContext, shadowed: frozenset[str]) -> bool:
    if _names_one_of(call.func, _RUN | _CONFIG, context, shadowed):
        return True
    if not isinstance(call.func, ast.Name):
        return False
    name = call.func.id
    match enclosing_scope(context.parents, call, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        case ast.FunctionDef(args=arguments, body=body) | ast.AsyncFunctionDef(args=arguments, body=body):
            stored = assigned_names(node for statement in body for node in walk_ast(statement))
            return name not in set(stored) and any(
                parameter.arg == name and default is not None and _names_one_of(default, _RUN, context, shadowed)
                for parameter, default in parameters_with_defaults(arguments)
            )
        case _:
            return False


def _names_one_of(node: ast.expr, names: frozenset[str], context: PythonFileContext, shadowed: frozenset[str]) -> bool:
    return root_name(node) not in shadowed and context.imports.resolved_qualified_name(node) in names


def _is_local_tool(call: ast.Call, tree: ast.Module) -> bool:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    match options.get("reload"):
        case ast.Constant(value=True):
            return True
        case _:
            pass
    host = call.args[1] if len(call.args) > 1 else options.get("host")
    if host is None:
        return not options.keys() & {"uds", "fd"}
    return _is_loopback(host, tree)


def _is_loopback(host: ast.expr, tree: ast.Module) -> bool:
    match host:
        case ast.Constant(value=str(address)):
            return address in _LOOPBACK
        case ast.Name(id=name):
            values = [
                value
                for target, value in assigned_values(tree.body)
                if isinstance(target, ast.Name) and target.id == name
            ]
            return bool(values) and all(
                isinstance(value, ast.Constant) and value.value in _LOOPBACK for value in values
            )
        case _:
            return False
