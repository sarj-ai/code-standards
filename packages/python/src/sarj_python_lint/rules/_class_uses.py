import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint._repository_words import files_with_any_word
from sarj_python_lint._source import read_python_source
from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PYTHON_SUFFIXES: Final = frozenset({".py", ".pyi"})
_CLASS_CHECKS: Final = frozenset({"isinstance", "issubclass", "cast"})


def method_is_only_called(context: PythonFileContext, owner: ast.ClassDef, method: str) -> bool:
    if context.tree is None or _opens(context.tree, owner.name, method):
        return False
    files = files_with_any_word(context.path, (owner.name,))
    return files is not None and not any(
        _file_opens(path, owner.name, method) for path in files if path.suffix in _PYTHON_SUFFIXES
    )


def _file_opens(path: Path, owner: str, method: str) -> bool:
    try:
        tree = ast.parse(read_python_source(path))
    except OSError, SyntaxError, ValueError, RecursionError:
        return True
    return _opens(tree, owner, method)


def _opens(tree: ast.Module, owner: str, method: str) -> bool:
    return (
        any(_derives(node, owner) for node in nodes(tree, ast.ClassDef))
        or any(_renames(node, owner) for node in nodes(tree, ast.alias, ast.Assign, ast.AnnAssign, ast.NamedExpr))
        or any(_hands_over(node, owner) for node in nodes(tree, ast.TypeAlias))
        or _passes_the_method(tree, owner, method)
    )


def _derives(node: ast.ClassDef, owner: str) -> bool:
    return any(
        _names(part, owner)
        for base in node.bases
        for part in (walk_ast(base) if isinstance(base, ast.Call) else (_unsubscripted(base),))
    )


def _renames(node: ast.alias | ast.Assign | ast.AnnAssign | ast.NamedExpr, owner: str) -> bool:
    match node:
        case ast.alias(name=name, asname=str(asname)):
            return name == owner and asname != owner
        case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value) | ast.NamedExpr(value=value):
            return any(_names(part, owner) for part in _results(value))
        case _:
            return False


def _hands_over(node: ast.TypeAlias, owner: str) -> bool:
    return _names(_unsubscripted(node.value), owner)


def _results(value: ast.expr) -> list[ast.expr]:
    match value:
        case ast.IfExp(body=body, orelse=orelse):
            return [*_results(body), *_results(orelse)]
        case ast.BoolOp(values=values) | ast.Tuple(elts=values):
            return [result for item in values for result in _results(item)]
        case _:
            return [_unsubscripted(value)]


def _passes_the_method(tree: ast.Module, owner: str, method: str) -> bool:
    if method != "__init__":
        called = {id(call.func) for call in nodes(tree, ast.Call)}
        return any(
            node.attr == method and isinstance(node.ctx, ast.Load) and id(node) not in called
            for node in nodes(tree, ast.Attribute)
        )
    return any(
        _names(argument, owner)
        for call in nodes(tree, ast.Call)
        if not (isinstance(call.func, ast.Name) and call.func.id in _CLASS_CHECKS)
        for argument in (*call.args, *(keyword.value for keyword in call.keywords))
    )


def _unsubscripted(expression: ast.expr) -> ast.expr:
    return expression.value if isinstance(expression, ast.Subscript) else expression


def _names(node: ast.AST, name: str) -> bool:
    return (isinstance(node, ast.Name) and node.id == name) or (isinstance(node, ast.Attribute) and node.attr == name)
