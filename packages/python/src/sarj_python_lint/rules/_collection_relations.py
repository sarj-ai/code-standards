import ast
from collections import Counter
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import children, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts, root_name
from sarj_python_lint.rules._validator_hook_shapes import rewrites


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from sarj_python_lint.rules._validator_hook_shapes import Hook


type _Origins = frozenset[str]
type _Members = Mapping[str, _Origins]
type _Comprehension = ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp

_NOWHERE: Final[_Origins] = frozenset()
_VIEWS = frozenset({"items", "keys", "values"})
_COPIES = frozenset({"dict", "enumerate", "frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"})
_COUNTS = frozenset({"all", "any", "bool", "len", "max", "min", "range", "sum"})
_GENERIC = _COPIES | _COUNTS | {"chain", "getattr", "isinstance", "map", "zip"}
_LOOKUPS = frozenset(
    {
        "__contains__",
        "difference",
        "get",
        "intersection",
        "isdisjoint",
        "issubset",
        "issuperset",
        "symmetric_difference",
        "union",
    }
)


def only_judges_members_together(function: Hook) -> bool:
    nodes = tuple(walk_ast(function))
    guards = [node for node in nodes if isinstance(node, ast.If) and any(map(_raises, node.body))]
    if not guards or len(guards) != sum(map(_raises, nodes)) or rewrites(function) or any(map(_delegates, nodes)):
        return False
    relations = _Relations(function, nodes)
    return all(relations.holds(guard.test, relations.members, frozenset()) for guard in guards)


def _raises(node: ast.AST) -> bool:
    return isinstance(node, ast.Raise)


def _delegates(node: ast.AST) -> bool:
    return isinstance(node, ast.Assert) or (isinstance(node, ast.Expr) and not isinstance(node.value, ast.Constant))


class _Relations:
    def __init__(self, function: Hook, nodes: Sequence[ast.AST]) -> None:
        stores = Counter(node.id for node in _outside_comprehensions(function) if isinstance(node.ctx, ast.Store))
        self.values = _single_assignments(nodes, stores)
        loops = [node for node in nodes if isinstance(node, ast.For)]
        self.members: dict[str, _Origins] = {}
        for _ in range(len(loops) + len(self.values)):
            before = dict(self.members)
            for loop in loops:
                iterated = self._iterated(loop.iter, self.members)
                self.members |= {name: iterated for name in _targets(loop.target) if stores[name] == 1}
            self.members |= {name: self._origins(value, self.members) for name, value in self.values.items()}
            if before == self.members:
                break

    def holds(self, test: ast.expr, members: _Members, seen: frozenset[str]) -> bool:
        match test:
            case ast.BoolOp(op=ast.Or(), values=values):
                return all(self.holds(value, members, seen) for value in values)
            case ast.BoolOp(values=values):
                return any(self.holds(value, members, seen) for value in values)
            case ast.UnaryOp(op=ast.Not(), operand=value) | ast.NamedExpr(value=value):
                return self.holds(value, members, seen)
            case ast.Name(id=name) if name in self.values and name not in seen:
                return self.holds(self.values[name], members, seen | {name})
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
                return self._selects(test, members, seen)
            case ast.Call(func=ast.Name(id="any"), args=[ast.GeneratorExp(elt=element) as generated], keywords=[]):
                inner = self._bound(generated, members)
                return self.holds(element, inner, seen) or self._selects(generated, members, seen)
            case ast.Compare(left=left, ops=[ast.Eq() | ast.NotEq()], comparators=[ast.Constant(value=value)]):
                return bool(value) and isinstance(left, ast.Call) and self._calls(left, members)
            case ast.Call():
                return self._calls(test, members)
            case _:
                return False

    def _selects(self, comprehension: _Comprehension, members: _Members, seen: frozenset[str]) -> bool:
        inner = self._bound(comprehension, members)
        return any(
            self.holds(condition, inner, seen) for clause in comprehension.generators for condition in clause.ifs
        )

    def _calls(self, call: ast.Call, members: _Members) -> bool:
        operands = [*call.args, *(keyword.value for keyword in call.keywords)]
        match call.func:
            case ast.Name(id=name) if name not in _GENERIC:
                pass
            case ast.Attribute(value=receiver, attr=name) if name not in _LOOKUPS and self._is_member(
                receiver, members
            ):
                operands.append(receiver)
            case _:
                return False
        if any(map(self._gathered, operands)):
            return False
        return len({origins for operand in operands if (origins := self._origins(operand, members))}) > 1

    def _gathered(self, node: ast.expr) -> bool:
        match self.values.get(node.id) if isinstance(node, ast.Name) else node:
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
                return True
            case ast.Call(func=ast.Name(id=name)):
                return name in _COPIES
            case _:
                return False

    def _is_member(self, node: ast.expr, members: _Members) -> bool:
        name = root_name(node)
        return name in members and name not in self.values

    def _bound(self, comprehension: _Comprehension, members: _Members) -> _Members:
        inner = dict(members)
        for clause in comprehension.generators:
            iterated = self._iterated(clause.iter, inner)
            inner |= dict.fromkeys(_targets(clause.target), iterated)
        return inner

    def _iterated(self, node: ast.expr, members: _Members) -> _Origins:
        match node:
            case ast.Attribute() if path := _field_path(node):
                return frozenset({path})
            case ast.Name(id=name) if _field_path(value := self.values.get(name)):
                return self._iterated(value, members) if value is not None else _NOWHERE
            case ast.Starred(value=value):
                return self._iterated(value, members)
            case ast.BinOp(left=left, right=right):
                return self._iterated(left, members) | self._iterated(right, members)
            case _:
                return self._origins(node, members)

    def _origins(self, node: ast.expr, members: _Members) -> _Origins:
        match node:
            case ast.Name(id=name):
                return members.get(name, _NOWHERE)
            case ast.Call(func=ast.Attribute(value=ast.Attribute() as field, attr=view), args=[], keywords=[]) if (
                view in _VIEWS and _field_path(field)
            ):
                return self._iterated(field, members)
            case ast.Call(func=ast.Name(id=name), args=args):
                if name in _COUNTS:
                    return _NOWHERE
                read = self._iterated if name in _COPIES else self._origins
                return _union(read(argument, members) for argument in args)
            case ast.ListComp(elt=element) | ast.SetComp(elt=element) | ast.GeneratorExp(elt=element):
                return self._origins(element, self._bound(node, members))
            case ast.DictComp(key=key):
                return self._origins(key, self._bound(node, members))
            case ast.Starred(value=value):
                return self._iterated(value, members)
            case _:
                return _union(self._origins(child, members) for child in children(node) if isinstance(child, ast.expr))


def _single_assignments(nodes: Iterable[ast.AST], stores: Mapping[str, int]) -> dict[str, ast.expr]:
    values: dict[str, ast.expr] = {}
    for node in nodes:
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.NamedExpr(target=ast.Name(id=name), value=value)
            ) if stores[name] == 1:
                values[name] = value
            case _:
                pass
    return values


def _union(origins: Iterable[_Origins]) -> _Origins:
    return _NOWHERE.union(*origins)


def _field_path(node: ast.expr | None) -> str | None:
    parts = dotted_parts(node) if isinstance(node, ast.Attribute) else None
    return ".".join(parts[1:]) if parts and parts[0] == "self" else None


def _targets(target: ast.expr) -> list[str]:
    return [node.id for node in walk_ast(target) if isinstance(node, ast.Name)]


def _outside_comprehensions(function: Hook) -> list[ast.Name]:
    found: list[ast.Name] = []
    pending: list[ast.AST] = [function]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Name):
            found.append(node)
        if isinstance(node, ast.comprehension):
            pending.extend((node.iter, *node.ifs))
        else:
            pending.extend(children(node))
    return found
