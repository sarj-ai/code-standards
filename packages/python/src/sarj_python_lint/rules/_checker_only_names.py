import ast
import builtins
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._runtime_names import RuntimeNames


TYPE_CHECKING_NAMES: Final = frozenset({"typing.TYPE_CHECKING", "typing_extensions.TYPE_CHECKING"})
_ABC_MODULE: Final = "collections.abc"
_PACKAGES_FASTAPI_RESOLVES: Final = frozenset(
    {"dataclasses", "enum", "fastapi", "pydantic", "pydantic_core", "starlette", "typing", "typing_extensions"}
)
_BUILTIN_NAMES: Final = frozenset(dir(builtins))
_CONTAINERS: Final = frozenset({"dict", "frozenset", "list", "set", "tuple", "type"})
_PLAIN_PARTS: Final = (ast.Name, ast.Attribute, ast.Constant, ast.Tuple, ast.BinOp, ast.BitOr, ast.Load)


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
    known = {
        part
        for part in walk_ast(annotation)
        if isinstance(part, ast.Name) and _only_the_checker_knows(part.id, function, context, names)
    }
    if not known or _may_resolve_elsewhere(annotation, known, context):
        return False
    return all(
        isinstance(part, _PLAIN_PARTS) or (isinstance(part, ast.Subscript) and _is_plain_head(part.value, known, names))
        for part in walk_ast(annotation)
    )


def _may_resolve_elsewhere(annotation: ast.expr, known: AbstractSet[ast.Name], context: PythonFileContext) -> bool:
    sources = {
        alias.asname or alias.name: statement.module or ""
        for statement in context.nodes(ast.ImportFrom)
        for alias in statement.names
    }
    is_one_container = (
        isinstance(annotation, ast.Subscript)
        and isinstance(annotation.value, ast.Name)
        and sources.get(annotation.value.id) == _ABC_MODULE
        and not any(isinstance(part, ast.Name) and part.id == "Any" for part in walk_ast(annotation))
    )
    return all(
        (module := sources.get(name.id, "")).partition(".")[0] in _PACKAGES_FASTAPI_RESOLVES
        or (module == _ABC_MODULE and not is_one_container)
        for name in known
    )


def _is_plain_head(head: ast.expr, known: AbstractSet[ast.Name], names: RuntimeNames) -> bool:
    return isinstance(head, ast.Name) and (head in known or (head.id in _CONTAINERS and names.builtin(head)))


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
