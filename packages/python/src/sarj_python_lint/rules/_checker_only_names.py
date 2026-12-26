import ast
import builtins
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk as walk_ast


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._runtime_names import RuntimeNames


TYPE_CHECKING_NAMES: Final = frozenset({"typing.TYPE_CHECKING", "typing_extensions.TYPE_CHECKING"})
_BUILTIN_NAMES: Final = frozenset(dir(builtins))


def cannot_be_evaluated(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, names: RuntimeNames
) -> bool:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    required = (
        *positional[: len(positional) - len(arguments.defaults)],
        *(item for item, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True) if default is None),
    )
    return any(
        parameter.annotation is not None
        and _names_only_the_checker_knows(parameter.annotation, function, context, names)
        for parameter in required
    )


def _names_only_the_checker_knows(
    annotation: ast.expr,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    names: RuntimeNames,
) -> bool:
    parts = list(walk_ast(annotation))
    return not any(isinstance(part, ast.Call | ast.IfExp | ast.Lambda | ast.BoolOp) for part in parts) and any(
        isinstance(part, ast.Name) and _only_the_checker_knows(part.id, function, context, names) for part in parts
    )


def _only_the_checker_knows(
    name: str, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, names: RuntimeNames
) -> bool:
    tree = context.tree
    if tree is None or name in _BUILTIN_NAMES or not is_unshadowed(name, function, context, tree):
        return False
    bindings = context.binding_inventory.bindings.get(tree, {}).get(name, ())
    return bool(bindings) and all(_is_a_checker_import(binding, context, names, tree) for binding in bindings)


def _is_a_checker_import(binding: ast.AST, context: PythonFileContext, names: RuntimeNames, tree: ast.Module) -> bool:
    statement = context.parents.get(binding)
    if not isinstance(binding, ast.alias) or not isinstance(statement, ast.Import | ast.ImportFrom):
        return False
    owner = context.parents.get(statement)
    return (
        isinstance(owner, ast.If)
        and context.parents.get(owner) is tree
        and statement in owner.body
        and names.qualified(owner.test) in TYPE_CHECKING_NAMES
    )


def is_unshadowed(
    name: str,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    tree: ast.Module,
) -> bool:
    scope: ast.AST | None = function
    while scope is not None and scope is not tree:
        if name in context.binding_inventory.bindings.get(scope, {}) or (
            isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.TypeAlias)
            and any(
                isinstance(parameter, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple) and parameter.name == name
                for parameter in scope.type_params
            )
        ):
            return False
        scope = context.parents.get(scope)
    return True
