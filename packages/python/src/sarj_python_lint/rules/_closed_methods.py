import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._closed_helpers import dynamic_namespace
from sarj_python_lint.rules._helper_calls import HelperCall, helper_call


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._private_default_edits import Function


def is_method(function: Function, context: PythonFileContext) -> bool:
    return isinstance(context.parents.get(function), ast.ClassDef)


def takes_receiver(method: Function) -> bool:
    return _decorator_names(method) != ["staticmethod"]


def closed_method_calls(method: Function, context: PythonFileContext) -> list[HelperCall]:
    if not _is_plain_method(method) or dynamic_namespace(context) or _is_bound_again(method, context):
        return []
    owner = context.parents.get(method)
    calls: list[HelperCall] = []
    for reference in context.nodes(ast.Attribute):
        if reference.attr != method.name:
            continue
        call = helper_call(reference, method, context, receivers=int(takes_receiver(method)))
        if (
            call is None
            or not (isinstance(reference.value, ast.Name) and reference.value.id == "self")
            or _enclosing_class(reference, context) is not owner
        ):
            return []
        calls.append(call)
    return calls


def _is_plain_method(method: Function) -> bool:
    has_rest = method.args.vararg is not None or method.args.kwarg is not None
    positional = len(method.args.posonlyargs) + len(method.args.args)
    return (
        not (method.name.startswith("__") or method.type_params or has_rest)
        and _decorator_names(method) in [[], ["staticmethod"], ["classmethod"]]
        and positional >= takes_receiver(method) + len(method.args.defaults)
    )


def _decorator_names(method: Function) -> list[str]:
    return [decorator.id if isinstance(decorator, ast.Name) else "" for decorator in method.decorator_list]


def _is_bound_again(method: Function, context: PythonFileContext) -> bool:
    return any(node.id == method.name for node in context.nodes(ast.Name)) or any(
        node.name == method.name and node is not method for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
    )


def _enclosing_class(node: ast.AST, context: PythonFileContext) -> ast.AST | None:
    parent = context.parents.get(node)
    while parent is not None and not isinstance(parent, ast.ClassDef):
        parent = context.parents.get(parent)
    return parent
