from __future__ import annotations

import ast
from enum import Enum, auto
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics


class _Nullness(Enum):
    NONE = auto()
    VALUE = auto()
    UNKNOWN = auto()


_VALUE_NODES: Final = (
    ast.BinOp,
    ast.Compare,
    ast.Dict,
    ast.DictComp,
    ast.JoinedStr,
    ast.List,
    ast.ListComp,
    ast.Set,
    ast.SetComp,
    ast.Tuple,
    ast.UnaryOp,
)
_VALUE_BUILTINS: Final = frozenset({"bool", "dict", "float", "int", "len", "list", "set", "sorted", "str", "tuple"})
_EXITS: Final = (ast.Break, ast.Continue, ast.Raise, ast.Return)
_MAX_NAME_DEPTH: Final = 3
_PAIR: Final = 2


def correlated_slots(
    function: ast.FunctionDef | ast.AsyncFunctionDef, record: ast.Subscript, semantics: AnnotationSemantics
) -> bool:
    if not isinstance(record.slice, ast.Tuple):
        return False
    optional = [_nullable(slot, semantics) for slot in record.slice.elts]
    returns = [statement.value for statement in _own_returns(function)]
    rows = [value.elts for value in returns if isinstance(value, ast.Tuple) and len(value.elts) == len(optional)]
    if not any(optional) or len(rows) < _PAIR or len(rows) != len(returns):
        return False
    nullness = _FunctionNullness(function)
    states = [[nullness.of(value) for value in row] for row in rows]
    return _tag_decides_payload(rows, states, optional) or _none_together(states, optional)


def _nullable(slot: ast.expr, semantics: AnnotationSemantics) -> bool:
    return any(
        isinstance(member, ast.Constant) and member.value is None for member in semantics.transparent_members(slot)
    )


def _tag_decides_payload(
    rows: Sequence[Sequence[ast.expr]], states: Sequence[Sequence[_Nullness]], optional: Sequence[bool]
) -> bool:
    payloads = [index for index, nullable in enumerate(optional) if nullable]
    for tag_slot in (index for index, nullable in enumerate(optional) if not nullable):
        tags = [_tag(row[tag_slot]) for row in rows]
        if None not in tags and len(set(tags)) >= _PAIR and any(_decided(tags, states, slot) for slot in payloads):
            return True
    return False


def _decided(tags: Sequence[str | None], states: Sequence[Sequence[_Nullness]], slot: int) -> bool:
    decided: dict[str | None, _Nullness] = {}
    for tag, row in zip(tags, states, strict=True):
        if row[slot] is _Nullness.UNKNOWN or decided.setdefault(tag, row[slot]) is not row[slot]:
            return False
    return set(decided.values()) == {_Nullness.NONE, _Nullness.VALUE}


def _none_together(states: Sequence[Sequence[_Nullness]], optional: Sequence[bool]) -> bool:
    slots = [index for index, nullable in enumerate(optional) if nullable]
    kinds = [{row[index] for index in slots} for row in states]
    return (
        len(slots) >= _PAIR
        and all(kind in ({_Nullness.NONE}, {_Nullness.VALUE}) for kind in kinds)
        and {_Nullness.NONE} in kinds
        and {_Nullness.VALUE} in kinds
    )


def _tag(node: ast.expr) -> str | None:
    match node:
        case ast.Constant(value=value) if value is not None:
            return repr(value)
        case ast.Attribute(value=ast.Name(), attr=attr) if attr.isupper():
            return ast.unparse(node)
        case _:
            return None


def _own_returns(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.Return]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Return):
            yield node
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            pending.extend(child_nodes(node))


class _FunctionNullness:
    def __init__(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._function = function
        self._parents: Mapping[ast.AST, ast.AST] = {
            child: parent for parent in walk_ast(function) for child in child_nodes(parent)
        }
        self._parameters = frozenset(
            argument.arg for argument in walk_ast(function.args) if isinstance(argument, ast.arg)
        )
        self._values: dict[str, list[ast.expr]] = {}
        self._rebound: set[str] = set()
        for node in walk_ast(function):
            self._record(node)

    def _record(self, node: ast.AST) -> None:
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                self._values.setdefault(name, []).append(value)
            case ast.Assign(targets=targets):
                self._rebound.update(_stored(targets))
            case ast.For(target=target) | ast.comprehension(target=target) | ast.NamedExpr(target=target):
                self._rebound.update(_stored([target]))
            case ast.AugAssign(target=target) | ast.withitem(optional_vars=ast.expr() as target):
                self._rebound.update(_stored([target]))
            case _:
                return

    def of(self, node: ast.expr, depth: int = 0) -> _Nullness:
        if isinstance(node, ast.Constant):
            return _Nullness.NONE if node.value is None else _Nullness.VALUE
        if isinstance(node, _VALUE_NODES):
            return _Nullness.VALUE
        match node:
            case ast.Call(func=ast.Name(id=callee)) if callee[:1].isupper() or callee in _VALUE_BUILTINS:
                return _Nullness.VALUE
            case ast.IfExp(body=body, orelse=orelse):
                kinds = {self.of(body, depth), self.of(orelse, depth)}
                return kinds.pop() if len(kinds) == 1 else _Nullness.UNKNOWN
            case ast.Name(id=name) if depth < _MAX_NAME_DEPTH:
                return self._name(node, name, depth)
            case _:
                return _Nullness.UNKNOWN

    def _name(self, node: ast.Name, name: str, depth: int) -> _Nullness:
        if self._narrowed(node, name):
            return _Nullness.VALUE
        values = self._values.get(name)
        if not values or name in self._parameters or name in self._rebound:
            return _Nullness.UNKNOWN
        kinds = {self.of(value, depth + 1) for value in values}
        return kinds.pop() if len(kinds) == 1 else _Nullness.UNKNOWN

    def _narrowed(self, use: ast.Name, name: str) -> bool:
        child: ast.AST = use
        parent = self._parents.get(use)
        while parent is not None:
            if _guarded(parent, child, name) or any(
                _early_exit(statement, name) for statement in _preceding(parent, child)
            ):
                return True
            if parent is self._function:
                return False
            child, parent = parent, self._parents.get(parent)
        return False


def _guarded(parent: ast.AST, child: ast.AST, name: str) -> bool:
    match parent:
        case ast.If(test=test, body=body, orelse=orelse):
            return (child in orelse and _none_test(test, name, ast.Is)) or (
                child in body and _none_test(test, name, ast.IsNot)
            )
        case _:
            return False


def _preceding(parent: ast.AST, child: ast.AST) -> list[ast.stmt]:
    match parent:
        case ast.If() | ast.For() | ast.AsyncFor() | ast.While() | ast.Try() | ast.TryStar():
            blocks = [
                parent.body,
                parent.orelse,
                *([parent.finalbody] if isinstance(parent, ast.Try | ast.TryStar) else []),
            ]
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.With() | ast.AsyncWith() | ast.ExceptHandler():
            blocks = [parent.body]
        case _:
            blocks = []
    for block in blocks:
        if isinstance(child, ast.stmt) and child in block:
            return block[: block.index(child)]
    return []


def _early_exit(statement: ast.stmt, name: str) -> bool:
    return (
        isinstance(statement, ast.If)
        and not statement.orelse
        and _none_test(statement.test, name, ast.Is)
        and isinstance(statement.body[-1], _EXITS)
    )


def _none_test(test: ast.expr, name: str, operator: type[ast.cmpop]) -> bool:
    match test:
        case ast.Compare(left=ast.Name(id=tested), ops=[op], comparators=[ast.Constant(value=None)]):
            return tested == name and isinstance(op, operator)
        case _:
            return False


def _stored(targets: Sequence[ast.expr]) -> Iterator[str]:
    for target in targets:
        for node in walk_ast(target):
            if isinstance(node, ast.Name):
                yield node.id
