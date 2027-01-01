from __future__ import annotations

import ast
from bisect import bisect_right
from collections import deque
from types import MappingProxyType
from typing import TYPE_CHECKING, TypeIs, final
from weakref import WeakValueDictionary


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from sarj_python_lint.rules._binding_inventory import BindingInventory


_AST = ast.AST


type ChildNodes = Callable[[ast.AST], Sequence[ast.AST]]


def statement_blocks(statements: list[ast.stmt]) -> Iterator[list[ast.stmt]]:
    pending = [statements]
    while pending:
        block = pending.pop()
        yield block
        for statement in reversed(block):
            match statement:
                case ast.For() | ast.AsyncFor() | ast.While() | ast.If():
                    nested = [statement.body, statement.orelse]
                case ast.With() | ast.AsyncWith():
                    nested = [statement.body]
                case ast.Try() | ast.TryStar():
                    nested = [
                        statement.body,
                        *(handler.body for handler in statement.handlers),
                        statement.orelse,
                        statement.finalbody,
                    ]
                case ast.Match():
                    nested = [case.body for case in statement.cases]
                case _:
                    continue
            pending.extend(reversed(nested))


def import_statements(tree: ast.Module) -> Iterator[ast.Import | ast.ImportFrom]:
    queue: list[ast.AST] = [tree]
    offset = 0
    while offset < len(queue):
        current = queue[offset]
        offset += 1
        match current:
            case ast.Import() | ast.ImportFrom():
                yield current
            case ast.Try() | ast.TryStar():
                queue.extend(current.body)
                queue.extend(current.handlers)
                queue.extend(current.orelse)
                queue.extend(current.finalbody)
            case ast.For() | ast.AsyncFor() | ast.While() | ast.If():
                queue.extend(current.body)
                queue.extend(current.orelse)
            case ast.Match():
                queue.extend(current.cases)
            case (
                ast.Module()
                | ast.FunctionDef()
                | ast.AsyncFunctionDef()
                | ast.ClassDef()
                | ast.With()
                | ast.AsyncWith()
                | ast.ExceptHandler()
                | ast.match_case()
            ):
                queue.extend(current.body)
            case _:
                pass


def object_list(value: object) -> TypeIs[list[object]]:  # sarj-noqa: SARJ528 -- narrows opaque AST fields.
    return isinstance(value, list)


def children(node: ast.AST) -> list[ast.AST]:
    out: list[ast.AST] = []
    for name in node._fields:
        value: object = (
            getattr(  # sarj-noqa: SARJ557 -- Preserve the profiled AST child traversal and missing-field behavior.
                node, name, None
            )
        )
        if isinstance(value, _AST):
            out.append(value)
        elif object_list(value):
            out += [item for item in value if isinstance(item, _AST)]
    return out


def comprehension_results(node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp) -> list[ast.expr]:
    return [child for child in children(node) if isinstance(child, ast.expr)]


def own_scope(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            pending.extend(children(node))


def has_own_yield(function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> bool:
    pending: list[ast.AST] = [function.body] if isinstance(function, ast.Lambda) else list(function.body)
    while pending:
        match pending.pop():
            case ast.Yield() | ast.YieldFrom():
                return True
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() as definition:
                pending.extend(definition.args.defaults)
                pending.extend(default for default in definition.args.kw_defaults if default is not None)
                if not isinstance(definition, ast.Lambda):
                    pending.extend(definition.decorator_list)
            case ast.ClassDef() as definition:
                pending.extend(definition.bases)
                pending.extend(keyword.value for keyword in definition.keywords)
                pending.extend(definition.decorator_list)
            case node:
                pending.extend(children(node))
    return False


def walk(node: ast.AST, *, index: NodeIndex | None = None) -> Iterator[ast.AST]:
    if index is None or index.tree is not node:
        index = NodeIndex.shared(node)
    if index is not None:
        yield from index.query((ast.AST,))
        return
    queue = children(node)
    yield node
    if not queue:
        return
    queue = deque(queue)
    while queue:
        current = queue.popleft()
        queue.extend(children(current))
        yield current


@final
class SharedModule:
    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self._index: NodeIndex | None = None
        self.binding_inventory: BindingInventory | None = None
        self.dynamic_namespace: bool | None = None

    @property
    def index(self) -> NodeIndex:
        if self._index is None:
            self._index = NodeIndex(self.tree)
        return self._index


_SHARED: WeakValueDictionary[int, SharedModule] = WeakValueDictionary()


def share_module(tree: ast.Module) -> SharedModule:
    shared = _SHARED.get(id(tree))
    if shared is None or shared.tree is not tree:
        shared = _SHARED[id(tree)] = SharedModule(tree)
    return shared


@final
class NodeIndex:
    __slots__ = ("_buckets", "_children", "_ends", "_flat", "_parents", "_queries", "tree")

    @staticmethod
    def shared(tree: ast.AST) -> NodeIndex | None:
        owner = _SHARED.get(id(tree)) if isinstance(tree, ast.Module) else None
        return owner.index if owner is not None and owner.tree is tree else None

    def __init__(self, tree: ast.AST) -> None:
        self.tree = tree
        buckets: dict[type[ast.AST], list[ast.AST]] = {}
        flat: list[ast.AST] = [tree]
        ends: list[int] = []
        i = 0
        while i < len(flat):
            current = flat[i]
            i += 1
            cls = current.__class__
            bucket = buckets.get(cls)
            if bucket is None:
                buckets[cls] = [current]
            else:
                bucket.append(current)
            flat += children(current)
            ends.append(len(flat))
        self._buckets: Mapping[type[ast.AST], list[ast.AST]] = buckets
        self._flat: list[ast.AST] = flat
        self._ends = ends
        self._parents: Mapping[ast.AST, ast.AST] | None = None
        self._children: dict[ast.AST, Sequence[ast.AST]] | None = None
        self._queries: dict[tuple[type[ast.AST], ...], list[ast.AST]] = {}

    @property
    def parents(self) -> Mapping[ast.AST, ast.AST]:
        if self._parents is None:
            flat = self._flat
            parents: dict[ast.AST, ast.AST] = {}
            start = 1
            for parent, end in zip(flat, self._ends, strict=True):
                for child in flat[start:end]:
                    parents[child] = parent
                start = end
            self._parents = MappingProxyType(parents)
        return self._parents

    def children(self, node: ast.AST) -> Sequence[ast.AST]:
        lists = self._children
        if lists is None:
            flat = self._flat
            lists = {}
            start = 1
            for parent, end in zip(flat, self._ends, strict=True):
                lists[parent] = flat[start:end] if end > start else ()
                start = end
            self._children = lists
        found = lists.get(node)
        return found if found is not None else children(node)

    def positioned(self, types: tuple[type[ast.AST], ...]) -> Iterator[tuple[int, ast.AST]]:
        matched = frozenset(cls for cls in self._buckets if issubclass(cls, types))
        return ((position, node) for position, node in enumerate(self._flat) if node.__class__ in matched)

    def node_at(self, position: int) -> ast.AST:
        return self._flat[position]

    def parent_position(self, position: int) -> int:
        return bisect_right(self._ends, position)

    def query(self, types: tuple[type[ast.AST], ...]) -> Sequence[ast.AST]:
        if (hit := self._queries.get(types)) is not None:
            return hit
        matched = frozenset(cls for cls in self._buckets if issubclass(cls, types))
        if len(matched) == 1:
            result = self._buckets[next(iter(matched))]
        elif len(matched) == len(self._buckets):
            result = self._flat
        elif matched:
            result = [node for node in self._flat if node.__class__ in matched]
        else:
            result = []
        self._queries[types] = result
        return result


def index_for(tree: ast.AST, index: NodeIndex | None = None) -> NodeIndex:
    if index is not None and index.tree is tree:
        return index
    shared = NodeIndex.shared(tree)
    return shared if shared is not None else NodeIndex(tree)


def nodes[NodeT: ast.AST](tree: ast.AST, *types: type[NodeT], index: NodeIndex | None = None) -> list[NodeT]:
    return [node for node in index_for(tree, index).query(types) if isinstance(node, types)]


def parent_map(tree: ast.AST, *, index: NodeIndex | None = None) -> Mapping[ast.AST, ast.AST]:
    return index_for(tree, index).parents
