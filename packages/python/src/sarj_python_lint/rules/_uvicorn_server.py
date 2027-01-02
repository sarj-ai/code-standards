import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import (
    assigned_names,
    assigned_values,
    enclosing_scope,
    parameters_with_defaults,
    root_name,
)
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


RUN_TARGETS: Final = frozenset({"uvicorn.run", "uvicorn.main.run"})
CONFIG_TARGETS: Final = frozenset({"uvicorn.Config", "uvicorn.config.Config"})
LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "::1", "localhost"})


def public_uvicorn_calls(context: PythonFileContext) -> list[ast.Call]:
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
        call
        for call in context.nodes(ast.Call)
        if not has_unpacking(call) and starts_uvicorn(call, context, shadowed) and not is_local_tool(call, context.tree)
    ]


def has_unpacking(call: ast.Call) -> bool:
    return any(isinstance(argument, ast.Starred) for argument in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    )


def starts_uvicorn(call: ast.Call, context: PythonFileContext, shadowed: frozenset[str]) -> bool:
    if _names_one_of(call.func, RUN_TARGETS | CONFIG_TARGETS, context, shadowed):
        return True
    if not isinstance(call.func, ast.Name):
        return False
    name = call.func.id
    match enclosing_scope(context.parents, call, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        case ast.FunctionDef(args=arguments, body=body) | ast.AsyncFunctionDef(args=arguments, body=body):
            stored = assigned_names(node for statement in body for node in walk_ast(statement))
            return name not in set(stored) and any(
                parameter.arg == name and default is not None and _names_one_of(default, RUN_TARGETS, context, shadowed)
                for parameter, default in parameters_with_defaults(arguments)
            )
        case _:
            return False


def _names_one_of(node: ast.expr, names: frozenset[str], context: PythonFileContext, shadowed: frozenset[str]) -> bool:
    return root_name(node) not in shadowed and context.imports.resolved_qualified_name(node) in names


def is_local_tool(call: ast.Call, tree: ast.Module) -> bool:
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
            return address in LOOPBACK_HOSTS
        case ast.Name(id=name):
            values = [
                value
                for target, value in assigned_values(tree.body)
                if isinstance(target, ast.Name) and target.id == name
            ]
            return bool(values) and all(
                isinstance(value, ast.Constant) and value.value in LOOPBACK_HOSTS for value in values
            )
        case _:
            return False
