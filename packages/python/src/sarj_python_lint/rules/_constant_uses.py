import ast
from functools import cached_property
import re
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint._repository_words import is_in_a_repository
from sarj_python_lint.rules._ast_index import nodes, parent_map
from sarj_python_lint.rules._class_uses import sources_naming
from sarj_python_lint.rules._constant_reads import READING_CALLS, unread_names


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PROXY: Final = "MappingProxyType"
_MOST_PARSED_FILES: Final = 80


@final
class ConstantUses:
    def __init__(self, context: PythonFileContext, names: Sequence[str]) -> None:
        self._context = context
        self._names = sorted(set(names))
        self._trees: dict[str, ast.Module | None] = {}

    def only_read(self, name: str) -> bool:
        return self._sources is not None and self._is_only_read(name, self._sources)

    def may_be_written(self, name: str) -> bool:
        return self._sources is not None and not self._is_only_read(name, self._sources)

    def stays_in_its_file(self, name: str) -> bool:
        return self._sources is not None and all(
            (tree := self._parsed(text)) is not None and not _refers_to(tree, name) for text in self._sources
        )

    def _is_only_read(self, name: str, sources: Sequence[str]) -> bool:
        word = re.compile(rf"\b{re.escape(name)}\b")
        named = [text for text in sources if word.search(text)]
        if name not in self._names or len(named) > _MOST_PARSED_FILES:
            return False
        trees = [self._parsed(text) for text in named]
        return all(tree is not None and not _needs_a_dict(tree, name) for tree in trees)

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


def is_used_elsewhere(name: str, context: PythonFileContext) -> bool:
    if not is_in_a_repository(context.path):
        return False
    if (sources := sources_naming((name,), context)) is None:
        return True
    module = context.path.parent.name if context.path.stem == "__init__" else context.path.stem
    try:
        return any(_takes(ast.parse(source), name, module, reaches_module=module in source) for source in sources)
    except SyntaxError, ValueError, RecursionError:
        return True


def _takes(tree: ast.Module, name: str, module: str, *, reaches_module: bool) -> bool:
    word = re.compile(rf"\b{re.escape(name)}\b")
    return any(
        alias.name == name or (alias.name == "*" and (node.module or "").endswith(module))
        for node in nodes(tree, ast.ImportFrom)
        for alias in node.names
    ) or any(
        (isinstance(node, ast.Attribute) and node.attr == name)
        or (
            reaches_module
            and isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and word.search(node.value) is not None
        )
        for node in nodes(tree, ast.Attribute, ast.Constant)
    )


def _refers_to(tree: ast.Module, name: str) -> bool:
    return any(node.attr == name for node in nodes(tree, ast.Attribute)) or any(
        alias.name == name for node in nodes(tree, ast.ImportFrom) for alias in node.names
    )


def _needs_a_dict(tree: ast.Module, name: str) -> bool:
    names = frozenset({name})
    imported = {alias.name for node in nodes(tree, ast.ImportFrom) for alias in node.names}
    is_visible = not name.startswith("_") or not imported.isdisjoint({name, "*"})
    bare = names if is_visible else frozenset[str]()
    parents = parent_map(tree)
    renamed = {alias.asname for node in nodes(tree, ast.Import, ast.ImportFrom) for alias in node.names}
    defined = {node.name for node in nodes(tree, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)}
    return (
        not (imported | renamed | defined).isdisjoint(READING_CALLS - {_PROXY})
        or any(
            unread_names(node, parents, bare, names)
            for node in nodes(tree, ast.Name, ast.Attribute, ast.Global, ast.Nonlocal, ast.ImportFrom)
        )
        or any(
            _is_a_use(node, name, bare) and not _is_plain_read(node, parents)
            for node in nodes(tree, ast.Name, ast.Attribute)
        )
        or any(
            _declares(node, name) and (name in imported or isinstance(parents.get(node), ast.ClassDef))
            for node in nodes(tree, ast.AnnAssign, ast.FunctionDef)
        )
    )


def _is_a_use(node: ast.Name | ast.Attribute, name: str, bare: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=used, ctx=ast.Load()):
            return used in bare
        case ast.Attribute(attr=used, ctx=ast.Load()):
            return used == name
        case _:
            return False


def _declares(node: ast.AnnAssign | ast.FunctionDef, name: str) -> bool:
    match node:
        case ast.FunctionDef(name=declared) | ast.AnnAssign(target=ast.Name(id=declared)):
            return declared == name
        case _:
            return False


def _is_plain_read(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parent := parents.get(node):
        case ast.IfExp():
            return _is_plain_read(parent, parents)
        case ast.Assign():
            return False
        case ast.Call(func=ast.Name(id="max" | "min"), args=args):
            return len(args) == 1
        case ast.Attribute(attr="items" | "keys" | "values"):
            return (view := parents.get(parent)) is not None and _only_iterates(view, parents)
        case _:
            return True


def _only_iterates(view: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(view):
        case ast.For(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is view
        case ast.Call(func=ast.Name(id=function), args=args):
            return function in READING_CALLS and view in args and (function not in {"max", "min"} or len(args) == 1)
        case ast.Compare(ops=ops, comparators=comparators):
            return view in comparators and all(isinstance(operator, ast.In | ast.NotIn) for operator in ops)
        case ast.Starred() | ast.Call(func=ast.Attribute(value=ast.Constant(value=str()), attr="join")):
            return True
        case _:
            return False
