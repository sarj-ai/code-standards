import ast
from functools import cached_property
import re
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import nodes, parent_map
from sarj_python_lint.rules._class_uses import sources_naming
from sarj_python_lint.rules._constant_reads import unread_names


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PACKAGE: Final = "__init__"
_MOST_PARSED_FILES: Final = 80


@final
class ConstantUses:
    def __init__(self, context: PythonFileContext, names: Sequence[str]) -> None:
        self._context = context
        self._names = sorted(set(names))
        self._trees: dict[str, ast.Module | None] = {}

    def only_read(self, name: str) -> bool:
        return self._written_in(name, self._sources) is False

    def written_by_an_importer(self, name: str) -> bool:
        path = self._context.path
        module = re.compile(rf"\b{re.escape(path.parent.name if path.stem == _PACKAGE else path.stem)}\b")
        sources = None if self._sources is None else [text for text in self._sources if module.search(text)]
        return self._written_in(name, sources) is True

    def _written_in(self, name: str, sources: Sequence[str] | None) -> bool | None:
        word = re.compile(rf"\b{re.escape(name)}\b")
        if sources is None or len(named := [text for text in sources if word.search(text)]) > _MOST_PARSED_FILES:
            return None
        trees = [self._parsed(text) for text in named]
        if any(tree is not None and _writes(tree, name) for tree in trees):
            return True
        return None if None in trees else False

    def _parsed(self, source: str) -> ast.Module | None:
        if source not in self._trees:
            try:
                self._trees[source] = ast.parse(source)
            except SyntaxError, ValueError, RecursionError:
                self._trees[source] = None
        return self._trees[source]

    @cached_property
    def _sources(self) -> Sequence[str] | None:
        return sources_naming(self._names, self._context)


def _writes(tree: ast.Module, name: str) -> bool:
    names = frozenset({name})
    imported = {alias.name for node in nodes(tree, ast.ImportFrom) for alias in node.names}
    is_visible = not name.startswith("_") or not imported.isdisjoint({name, "*"})
    bare = names if is_visible else frozenset[str]()
    parents = parent_map(tree)
    return any(
        unread_names(node, parents, bare, names)
        for node in nodes(tree, ast.Name, ast.Attribute, ast.Global, ast.Nonlocal, ast.ImportFrom)
    )
