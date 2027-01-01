import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final

from sarj_python_lint.rules._ast_index import walk


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint.rules._runtime_names import RuntimeNames


_SEQUENCES: Final = frozenset({"builtins.list", "typing.List", "typing.Sequence", "collections.abc.Sequence"})
_TUPLES: Final = frozenset({"builtins.tuple", "typing.Tuple"})
_KEYED: Final = frozenset(
    {
        "builtins.dict",
        "builtins.frozenset",
        "builtins.set",
        "collections.abc.Mapping",
        "collections.abc.Set",
        "typing.AbstractSet",
        "typing.Dict",
        "typing.Mapping",
    }
)
_COPIES: Final = frozenset({"builtins.list", "builtins.sorted", "builtins.tuple"})
_PASS_THROUGH: Final = _COPIES | {"builtins.enumerate", "builtins.frozenset", "builtins.reversed", "builtins.set"}
_COLLECTORS: Final = _COPIES | {"builtins.frozenset", "builtins.set"}
_MAX_LINKS: Final = 8
_VIEWS: Final = frozenset({"items", "keys", "values"})
_EXITS: Final = (ast.Break, ast.Raise, ast.Return)


class RepeatedFilter(NamedTuple):
    collected: ast.expr
    rows: str


@final
class LoopGroupingScan:
    def __init__(self, names: RuntimeNames) -> None:
        self._names = names

    def findings(self) -> Iterator[RepeatedFilter]:
        for loop in self._names.context.nodes(ast.For):
            if _always_leaves(loop.body[-1]) or not self._size_follows_data(loop.iter):
                continue
            targets = _stored(loop.target)
            for statement in loop.body:
                match statement:
                    case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value):
                        pass
                    case _:
                        continue
                if (source := self._filtered_rows(value, targets, loop)) is not None:
                    yield RepeatedFilter(value, source)

    def _filtered_rows(self, value: ast.expr, targets: frozenset[ast.AST], loop: ast.For) -> str | None:
        match self._collected(value):
            case [
                ast.comprehension(
                    target=target,
                    iter=ast.Name() as rows,
                    ifs=[ast.Compare(left=left, ops=[ast.Eq()], comparators=[right])],
                    is_async=0,
                )
            ]:
                pass
            case _:
                return None
        items = _stored(target)
        if self._keyed_on(left, items) and self._keyed_on(right, targets):
            key = left
        elif self._keyed_on(right, items) and self._keyed_on(left, targets):
            key = right
        else:
            return None
        return rows.id if self._can_be_read_again(rows) and not self._index_would_be_stale(loop, rows, key) else None

    def _collected(self, value: ast.expr) -> list[ast.comprehension]:
        match value:
            case ast.ListComp(generators=generators) | ast.SetComp(generators=generators):
                return generators
            case ast.Call(func=builder, args=[ast.GeneratorExp(generators=generators)], keywords=[]) if (
                self._qualified(builder) in _COLLECTORS
            ):
                return generators
            case _:
                return []

    def _keyed_on(self, part: ast.expr, bindings: frozenset[ast.AST]) -> bool:
        match part:
            case (
                (ast.Name() as root)
                | ast.Attribute(value=ast.Name() as root)
                | ast.Subscript(value=ast.Name() as root, slice=ast.Constant())
            ):
                declarations = self._names.declarations(root)
                return len(declarations) == 1 and declarations[0] in bindings
            case _:
                return False

    def _can_be_read_again(self, rows: ast.Name) -> bool:
        declarations = self._names.declarations(rows)
        if len(declarations) != 1 or self._fixed_size(rows):
            return False
        if (annotation := self._annotation(declarations[0])) is not None:
            return self._annotated(annotation, _SEQUENCES)
        match self._names.assigned_value(rows):
            case ast.ListComp() | ast.Await(value=ast.Call(func=ast.Attribute(attr="fetchall"), args=[], keywords=[])):
                return True
            case ast.Call(func=builder, args=[_, *_]):
                return self._qualified(builder) in _COPIES
            case _:
                return False

    def _size_follows_data(self, iterable: ast.expr, seen: frozenset[ast.AST] = frozenset()) -> bool:
        if self._fixed_size(iterable):
            return False
        match iterable:
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                return True
            case ast.Call(func=ast.Attribute(value=ast.Name(id="dict") as mapping, attr="fromkeys"), args=[inner]) if (
                self._names.builtin(mapping)
            ):
                return self._size_follows_data(inner, seen)
            case ast.Call(func=ast.Attribute(value=mapping, attr=view), args=[], keywords=[]) if view in _VIEWS:
                return self._size_follows_data(mapping, seen)
            case ast.Call(func=builder, args=[inner, *_]):
                return self._qualified(builder) in _PASS_THROUGH and self._size_follows_data(inner, seen)
            case ast.Name():
                declarations = self._names.declarations(iterable)
                if len(declarations) != 1 or declarations[0] in seen or len(seen) == _MAX_LINKS:
                    return False
                if (annotation := self._annotation(declarations[0])) is not None:
                    return self._annotated(annotation, _SEQUENCES | _KEYED)
                value = self._names.assigned_value(iterable)
                return value is not None and self._size_follows_data(value, seen | {declarations[0]})
            case _:
                return False

    def _fixed_size(self, iterable: ast.expr, links: int = 0) -> bool:
        match iterable:
            case ast.Dict(keys=[_, *_]) | ast.List(elts=[_, *_]) | ast.Set() | ast.Tuple(elts=[_, *_]):
                return not any(isinstance(part, ast.Starred) for part in ast.iter_child_nodes(iterable))
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                return all(self._fixed_size(part.iter, links) for part in iterable.generators)
            case ast.Call(func=ast.Name(id="range") as builder, args=bounds):
                return self._names.builtin(builder) and all(isinstance(bound, ast.Constant) for bound in bounds)
            case ast.Call(func=builder, args=[inner, *_]):
                return self._qualified(builder) in _PASS_THROUGH and self._fixed_size(inner, links)
            case ast.Name() if links < _MAX_LINKS:
                match self._names.declarations(iterable):
                    case [ast.ClassDef() | ast.alias()]:
                        return True
                    case _:
                        value = self._names.assigned_value(iterable)
                        return value is not None and self._fixed_size(value, links + 1)
            case _:
                return False

    def _qualified(self, expression: ast.expr) -> str | None:
        if isinstance(expression, ast.Name) and self._names.builtin(expression):
            return f"builtins.{expression.id}"
        return self._names.imported_qualified(expression)

    def _annotation(self, binding: ast.AST) -> ast.expr | None:
        if isinstance(binding, ast.arg):
            return binding.annotation
        parent = self._names.context.parents.get(binding)
        return parent.annotation if isinstance(parent, ast.AnnAssign) else None

    def _annotated(self, annotation: ast.expr, kinds: frozenset[str]) -> bool:
        base = annotation.value if isinstance(annotation, ast.Subscript) else annotation
        kind = self._qualified(base)
        match annotation:
            case ast.Subscript(slice=ast.Tuple(elts=[_, ast.Constant(value=value)])) if value is Ellipsis:
                return kind in _TUPLES
            case _:
                return kind in kinds

    def _index_would_be_stale(self, loop: ast.For, rows: ast.Name, key: ast.expr) -> bool:
        for statement in loop.body:
            for node in walk(statement):
                match node:
                    case ast.Name() if node is not rows and self._same_rows(node, rows):
                        return True
                    case ast.Attribute(attr=attr, ctx=ast.Store() | ast.Del()) if (
                        isinstance(key, ast.Attribute) and attr == key.attr
                    ):
                        return True
                    case ast.Subscript(ctx=ast.Store() | ast.Del()) if isinstance(key, ast.Subscript):
                        return True
                    case _:
                        pass
        return False

    def _same_rows(self, used: ast.Name, rows: ast.Name) -> bool:
        if used.id == rows.id:
            return True
        match (self._names.assigned_value(used), self._names.assigned_value(rows)):
            case (ast.Name(id=source), _) if source == rows.id:
                return True
            case (_, ast.Name(id=source)):
                return source == used.id
            case _:
                return False


def _always_leaves(statement: ast.stmt) -> bool:
    match statement:
        case ast.If(body=body, orelse=[*_, last]):
            return _always_leaves(body[-1]) and _always_leaves(last)
        case ast.With(body=body) | ast.Try(body=body, handlers=[]):
            return _always_leaves(body[-1])
        case _:
            return isinstance(statement, _EXITS)


def _stored(target: ast.expr) -> frozenset[ast.AST]:
    return frozenset(node for node in walk(target) if isinstance(node, ast.Name))
