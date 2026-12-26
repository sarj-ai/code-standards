import ast
from functools import cached_property
from typing import TYPE_CHECKING, final

from sarj_python_lint.rules._ast_index import nodes, parent_map
from sarj_python_lint.rules._class_uses import (
    mentions_name,
    parsed_sources,
    quotes_name,
    reads_a_namespace,
    sources_naming,
)


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


@final
class FunctionUses:
    def __init__(self, context: PythonFileContext, names: Sequence[str]) -> None:
        self._context = context
        self._names = names

    def only_calls(self, function: str) -> bool:
        tree = self._context.tree
        if tree is None or (sources := self._sources) is None:
            return False
        trees = parsed_sources([text for text in sources if function in text])
        return trees is not None and not any(_function_escapes(other, function) for other in (tree, *trees))

    @cached_property
    def _sources(self) -> Sequence[str] | None:
        return sources_naming(self._names, self._context)


def _function_escapes(tree: ast.Module, function: str) -> bool:
    mentions = [node for node in nodes(tree, ast.Name, ast.Attribute, ast.alias) if mentions_name(node, function)]
    parents = parent_map(tree)
    return (
        any(not _is_called_or_imported(node, parents) for node in mentions)
        or any(quotes_name(node, function, parents) for node in nodes(tree, ast.Constant))
        or any(map(reads_a_namespace, nodes(tree, ast.Name, ast.Attribute, ast.Call)))
    )


def _is_called_or_imported(node: ast.Name | ast.Attribute | ast.alias, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if isinstance(node, ast.alias):
        return node.asname in {None, node.name}
    return isinstance(call := parents.get(node), ast.Call) and call.func is node
