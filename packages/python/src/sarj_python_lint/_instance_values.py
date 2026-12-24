import ast
from collections import ChainMap
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

RECEIVERS: Final = frozenset({"self", "cls"})
_SCALARS: Final = frozenset({"bool", "bytes", "float", "int", "str"})
_ANYTHING: Final = frozenset({"Any", "object", "T", "DataclassInstance"})


class Definitions:
    def __init__(self) -> None:
        self._by_path: dict[Path, frozenset[str]] = {}
        self.names: frozenset[str] = frozenset()

    def add(self, path: Path, names: Iterable[str]) -> None:
        if found := frozenset(names):
            self._by_path[path] = found
            self.names |= found

    def may_be_used(self, raw: bytes) -> bool:
        return any(name in raw for name in encoded(self.names))

    def reachable(self, path: Path, words: AbstractSet[bytes]) -> frozenset[str]:
        return frozenset(
            name
            for defining, names in self._by_path.items()
            if defining == path or defining.stem == "conftest" or _module_words(defining) & words
            for name in names
        )


class InstanceValues:
    def __init__(self, tree: ast.Module, names: frozenset[str], *, attributes: frozenset[str]) -> None:
        self._names = names
        self._attributes = attributes
        self._tree = tree

    def any_derived(self, values: Iterable[ast.expr]) -> bool:
        return any(self.is_derived(value) for value in values)

    def is_derived(self, value: ast.expr) -> bool:
        if isinstance(value, ast.Attribute) and value.attr in self._attributes:
            return True
        pending: list[ast.expr | None] = [value]
        seen: set[ast.expr] = set()
        while pending:
            if (item := pending.pop()) is None:
                return True
            nodes = [node for node in _references(item) if node not in seen]
            if any(terminal_name(node) in self._names for node in nodes):
                return True
            seen.update(nodes)
            for node in nodes:
                pending.extend(self._bound(node))
        return False

    def is_instance(self, value: ast.expr) -> bool:
        pending: list[ast.expr] = [value]
        seen: set[ast.expr] = set()
        while pending:
            item = _producer(pending.pop())
            if item in seen:
                continue
            seen.add(item)
            if _name_or_text(item) in self._names:
                return True
            if isinstance(item, ast.Name):
                pending.extend(bound for bound in self._bound(item) if bound is not None)
        return False

    def _bound(self, node: ast.Name | ast.Attribute) -> Sequence[ast.expr | None]:
        if not isinstance(node, ast.Name) or node.id in RECEIVERS or (scope := self._scopes.get(node)) is None:
            return ()
        return scope.lookup(node.id)

    @cached_property
    def _scopes(self) -> Mapping[ast.AST, _Scope]:
        scopes: dict[ast.AST, _Scope] = {}
        pending: list[_Visit] = [_Visit(self._tree, _Scope(ChainMap()))]
        while pending:
            visit = pending.pop()
            if isinstance(visit.node, ast.Name):
                scopes[visit.node] = visit.scope
                continue
            _record(visit.node, visit.scope, self._names)
            inner = visit.scope
            if isinstance(visit.node, ast.FunctionDef | ast.AsyncFunctionDef):
                inner = visit.scope.inner()
                _record_parameters(visit.node.args, inner, self._names, injected=_receives_fixtures(visit.node))
            pending.extend(_Visit(child, inner) for child in ast.iter_child_nodes(visit.node))
        return scopes


class _Scope:
    def __init__(self, bindings: ChainMap[str, list[ast.expr | None]]) -> None:
        self._bindings = bindings

    def inner(self) -> _Scope:
        return _Scope(self._bindings.new_child())

    def bind(self, target: ast.expr, value: ast.expr) -> None:
        for node in walk_ast(target):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                self.bind_name(node.id, value)

    def bind_name(self, name: str, *values: ast.expr | None) -> None:
        self._bindings.maps[0].setdefault(name, []).extend(values)

    def lookup(self, name: str) -> Sequence[ast.expr | None]:
        return self._bindings.get(name, ())


@dataclass(frozen=True, slots=True)
class _Visit:
    node: ast.AST
    scope: _Scope


def refers_to(node: ast.AST | None, names: AbstractSet[str]) -> bool:
    return node is not None and any(_names_one_of(child, names) for child in walk_ast(node))


def target_names(targets: Iterable[ast.expr]) -> Iterator[str]:
    for target in targets:
        if (name := terminal_name(target)) is not None:
            yield name


def encoded(names: Iterable[str]) -> frozenset[bytes]:
    return frozenset(name.encode("utf-8") for name in names)


def parameters(arguments: ast.arguments) -> Iterator[ast.arg]:
    yield from (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
    yield from (argument for argument in (arguments.vararg, arguments.kwarg) if argument is not None)


def _names_one_of(node: ast.AST, names: AbstractSet[str]) -> bool:
    match node:
        case ast.Name(id=found) | ast.Attribute(attr=found):
            return found in names
        case ast.Constant(value=str() as text):
            return any(name in text for name in names)
        case _:
            return False


def _references(value: ast.expr) -> Iterator[ast.Name | ast.Attribute]:
    for node in walk_ast(value):
        if isinstance(node, ast.Name | ast.Attribute):
            yield node


def _producer(value: ast.expr) -> ast.expr:
    while isinstance(value, ast.Await | ast.Call):
        value = value.value if isinstance(value, ast.Await) else value.func
    return value


def _name_or_text(node: ast.expr) -> str | None:
    match node:
        case ast.Constant(value=str() as text):
            return text
        case _:
            return terminal_name(node)


def _module_words(path: Path) -> frozenset[bytes]:
    return encoded({path.parent.name} if path.stem == "__init__" else {path.stem, path.parent.name})


def _record(node: ast.AST, scope: _Scope, names: AbstractSet[str]) -> None:
    match node:
        case ast.Lambda(args=arguments):
            _record_parameters(arguments, scope, names, injected=False)
        case ast.Assign(targets=targets, value=value):
            for target in targets:
                scope.bind(target, value)
        case ast.AnnAssign(target=target, annotation=annotation, value=value):
            scope.bind(target, annotation if value is None or refers_to(annotation, names) else value)
        case (
            ast.NamedExpr(target=target, value=value)
            | ast.For(target=target, iter=value)
            | ast.AsyncFor(target=target, iter=value)
            | ast.comprehension(target=target, iter=value)
            | ast.withitem(context_expr=value, optional_vars=ast.expr() as target)
        ):
            scope.bind(target, value)
        case ast.MatchAs(name=str() as name, pattern=ast.MatchClass(cls=owner)) if terminal_name(owner) in _SCALARS:
            scope.bind_name(name)
        case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name) | ast.MatchMapping(rest=str() as name):
            scope.bind_name(name, None)
        case _:
            pass


def _record_parameters(arguments: ast.arguments, scope: _Scope, names: AbstractSet[str], *, injected: bool) -> None:
    for argument in parameters(arguments):
        annotation = argument.annotation
        if refers_to(annotation, names):
            scope.bind_name(argument.arg, annotation)
        elif refers_to(annotation, _ANYTHING) or (annotation is None and not injected):
            scope.bind_name(argument.arg, None)
        else:
            scope.bind_name(argument.arg)


def _receives_fixtures(function: _Function) -> bool:
    return function.name.startswith("test") or any(
        "fixture" in ast.unparse(decorator) for decorator in function.decorator_list
    )
