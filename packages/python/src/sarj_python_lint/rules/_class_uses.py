import ast
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint._repository_words import files_with_any_word
from sarj_python_lint._source import read_python_source
from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PYTHON_SUFFIXES: Final = frozenset({".py", ".pyi"})
_CLASS_CHECKS: Final = frozenset({"isinstance", "issubclass", "cast"})


@final
class ClassUses:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._trees: dict[str, Sequence[ast.Module] | None] = {}

    def only_calls(self, owner: ast.ClassDef, method: str) -> bool:
        tree = self._context.tree
        if tree is None or _opens(tree, owner.name, method):
            return False
        if owner.name not in self._trees:
            self._trees[owner.name] = _trees_naming(owner.name, self._context.path)
        trees = self._trees[owner.name]
        return trees is not None and not any(_opens(other, owner.name, method) for other in trees)


def _trees_naming(owner: str, path: Path) -> Sequence[ast.Module] | None:
    if (files := files_with_any_word(path, (owner,))) is None:
        return None
    try:
        return [ast.parse(read_python_source(file)) for file in files if file.suffix in _PYTHON_SUFFIXES]
    except OSError, SyntaxError, ValueError, RecursionError:
        return None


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
