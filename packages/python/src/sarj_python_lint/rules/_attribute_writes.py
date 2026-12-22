import ast
from itertools import chain
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import NodeIndex, walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Iterable


_MUTATION_BUILTINS = frozenset({"delattr", "setattr", "vars"})
_MUTATION_ATTRIBUTES = _MUTATION_BUILTINS | {"__delattr__", "__dict__", "__setattr__"}


def attribute_writes(tree: ast.AST) -> set[str] | None:
    writes: set[str] = set()
    for node in _mutation_nodes(tree):
        match node:
            case ast.Attribute(attr=name) if name in _MUTATION_ATTRIBUTES:
                return None
            case ast.Attribute(attr=name, ctx=(ast.Store() | ast.Del())):
                writes.add(name)
            case ast.Name(id=name, ctx=ast.Load()) if name in _MUTATION_BUILTINS:
                return None
            case ast.ImportFrom(module="builtins", level=0, names=aliases) if any(
                alias.name in _MUTATION_BUILTINS or alias.name == "*" for alias in aliases
            ):
                return None
            case ast.Constant(value=str() as name) if name in {"__dict__", "__setattr__", "__delattr__"}:
                return None
            case _:
                pass
    return writes


def _mutation_nodes(tree: ast.AST) -> Iterable[ast.AST]:
    index = NodeIndex.shared(tree)
    if index is None:
        return walk_ast(tree)
    return chain.from_iterable(index.query((kind,)) for kind in (ast.Attribute, ast.Name, ast.ImportFrom, ast.Constant))
