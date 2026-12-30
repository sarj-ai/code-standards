import ast
from enum import StrEnum
from typing import TYPE_CHECKING, Final, NamedTuple, final

from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._ast_position import AstPosition, ast_position
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Loop = ast.For | ast.AsyncFor | ast.While


class AccumulatorKind(StrEnum):
    BYTES = "bytes"
    DICT = "dict"
    LIST = "list"
    TUPLE = "tuple"


class CopiedAccumulator(NamedTuple):
    statement: ast.AugAssign | ast.Assign
    kind: AccumulatorKind


class _Growth(NamedTuple):
    name: ast.Name
    operand: ast.Name
    kinds: frozenset[AccumulatorKind]
    additions: tuple[ast.expr, ...]


class _GrowthKey(NamedTuple):
    loop: _Loop
    name: str


class _Ancestor(NamedTuple):
    parent: ast.AST
    child: ast.AST


class _Siblings(NamedTuple):
    before: Sequence[ast.stmt]
    after: Sequence[ast.stmt]


class _GrowthLoops(NamedTuple):
    repeating: _Loop
    outermost: _Loop


class _Exit(StrEnum):
    BREAK = "break"
    FUNCTION = "function"
    NEXT_ITERATION = "next-iteration"


_SCOPES: Final = (
    ast.Module,
    ast.ClassDef,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.Lambda,
)
_FRESH_COPIES: Final = frozenset({AccumulatorKind.LIST, AccumulatorKind.DICT})
_IMMUTABLE_ADDITION: Final = frozenset({AccumulatorKind.BYTES, AccumulatorKind.TUPLE})
_SEQUENCE_ADDITION: Final = _IMMUTABLE_ADDITION | {AccumulatorKind.LIST}
_SMALL_BOUND: Final = 100


def copied_accumulators(
    context: PythonFileContext, statements: Sequence[ast.AugAssign | ast.Assign]
) -> list[CopiedAccumulator]:
    candidates = [(statement, growth) for statement in statements if (growth := _growth(statement)) is not None]
    if not candidates:
        return []
    analysis = _Accumulators(context)
    found: dict[_GrowthKey, CopiedAccumulator] = {}
    for statement, growth in candidates:
        loops = analysis.loops(statement, growth.name.id)
        if loops is None or (key := _GrowthKey(loops.repeating, growth.name.id)) in found:
            continue
        if (kind := analysis.copied_kind(statement, growth, loops)) is not None:
            found[key] = CopiedAccumulator(statement, kind)
    return list(found.values())


def _growth(statement: ast.AST | None) -> _Growth | None:
    match statement:
        case ast.AugAssign(target=ast.Name() as name, op=ast.Add(), value=value) if not _is_other_constant(value):
            return _Growth(name, name, _IMMUTABLE_ADDITION, (value,))
        case ast.Assign(targets=[ast.Name() as name], value=value):
            return _rebuilt(name, value)
        case _:
            return None


def _is_other_constant(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and not isinstance(value.value, bytes)


def _rebuilt(name: ast.Name, value: ast.expr) -> _Growth | None:
    match value:
        case ast.List(elts=[ast.Starred(value=ast.Name() as first), _, *_]):
            kinds, additions = frozenset({AccumulatorKind.LIST}), tuple(value.elts[1:])
        case ast.Tuple(elts=[ast.Starred(value=ast.Name() as first), _, *_]):
            kinds, additions = frozenset({AccumulatorKind.TUPLE}), tuple(value.elts[1:])
        case ast.Dict(keys=[None, _, *_], values=[ast.Name() as first, *_]):
            kinds, additions = frozenset({AccumulatorKind.DICT}), _added_keys(value, start=1)
        case ast.BinOp(op=(ast.Add() | ast.BitOr()) as operator):
            operands = tuple(_operands(value, type(operator)))
            if not isinstance(first := operands[0], ast.Name):
                return None
            additions = operands[1:]
            kinds = _SEQUENCE_ADDITION
            if isinstance(operator, ast.BitOr):
                kinds = frozenset({AccumulatorKind.DICT})
                additions = tuple(
                    key
                    for operand in additions
                    for key in (_added_keys(operand, start=0) if isinstance(operand, ast.Dict) else (operand,))
                )
        case _:
            return None
    return _Growth(name, first, kinds, additions) if first.id == name.id else None


def _operands(value: ast.expr, operator: type[ast.operator]) -> Iterator[ast.expr]:
    if isinstance(value, ast.BinOp) and isinstance(value.op, operator):
        yield from _operands(value.left, operator)
        yield value.right
    else:
        yield value


def _added_keys(value: ast.Dict, *, start: int) -> tuple[ast.expr, ...]:
    return tuple(
        item if key is None else key for key, item in zip(value.keys[start:], value.values[start:], strict=True)
    )


@final
class _Accumulators:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._parents = context.parents

    def loops(self, statement: ast.stmt, name: str) -> _GrowthLoops | None:
        repeating = self._repeating_loop(statement, name)
        return None if repeating is None else _GrowthLoops(repeating, self._outermost_loop(repeating, name))

    def _repeating_loop(self, statement: ast.stmt, name: str) -> _Loop | None:
        leaves: _Exit | None = None
        for parent, node in self._ancestors(statement):
            before, after = _siblings(parent, node)
            leaves = leaves or _next_jump(node, after)
            if (
                leaves is _Exit.FUNCTION
                or _adds_once(parent, node, name)
                or any(_stops_small(sibling, name) for sibling in (*before, *after))
            ):
                return None
            if isinstance(parent, ast.For | ast.AsyncFor | ast.While) and node in parent.body:
                if leaves is not _Exit.BREAK and not _is_fixed(parent):
                    return parent
                leaves = None
        return None

    def _outermost_loop(self, repeating: _Loop, name: str) -> _Loop:
        outermost = repeating
        for parent, node in self._ancestors(repeating):
            if any(_binds(sibling, name) for sibling in _siblings(parent, node).before):
                break
            if isinstance(parent, ast.For | ast.AsyncFor | ast.While) and node in parent.body:
                outermost = parent
        return outermost

    def _ancestors(self, node: ast.AST) -> Iterator[_Ancestor]:
        while (parent := self._parents.get(node)) is not None and not isinstance(parent, _SCOPES):
            yield _Ancestor(parent, node)
            node = parent

    def copied_kind(self, statement: ast.stmt, growth: _Growth, loops: _GrowthLoops) -> AccumulatorKind | None:
        function = self._function(loops.outermost)
        inventory = self._context.binding_inventory
        name = growth.name.id
        if function is None or name in inventory.external_bindings:
            return None
        bindings = inventory.bindings.get(function, {}).get(name, ())
        for kind in sorted(growth.kinds):
            start = self._own_start(bindings, kind, loops.outermost)
            if start is None:
                continue
            if kind is AccumulatorKind.DICT and not _adds_new_keys(growth, loops.repeating):
                return None
            reads = (read for read in inventory.reads.get(name, ()) if self._inside(read, function))
            return kind if all(self._harmless(read, kind, statement, loops, start) for read in reads) else None
        return None

    def _function(self, node: ast.AST) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        parent = self._parents.get(node)
        while parent is not None and not isinstance(parent, _SCOPES):
            parent = self._parents.get(parent)
        return parent if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef) else None

    def _inside(self, node: ast.AST, owner: ast.AST) -> bool:
        parent: ast.AST | None = node
        while parent is not None and parent is not owner:
            parent = self._parents.get(parent)
        return parent is owner

    def _own_start(self, bindings: tuple[ast.AST, ...], kind: AccumulatorKind, loop: _Loop) -> AstPosition | None:
        start: AstPosition | None = None
        for binding in bindings:
            parent = self._parents.get(binding)
            if self._inside(binding, loop):
                if not self._adds_to(parent, kind):
                    return None
            elif (position := ast_position(binding, missing=0)) < ast_position(loop, missing=0):
                if self._adds_to(parent, kind):
                    continue
                if not self._starts_as(binding, kind):
                    return None
                start = max(position, start or position)
        return start

    def _adds_to(self, statement: ast.AST | None, kind: AccumulatorKind) -> bool:
        if isinstance(statement, ast.AugAssign):
            return isinstance(statement.op, ast.BitOr if kind is AccumulatorKind.DICT else ast.Add)
        return (growth := _growth(statement)) is not None and kind in growth.kinds

    def _starts_as(self, binding: ast.AST, kind: AccumulatorKind) -> bool:
        match parent := self._parents.get(binding):
            case ast.arguments() if binding is not parent.vararg:
                return isinstance(binding, ast.arg) and _annotated_as(binding.annotation, kind)
            case ast.Assign(targets=targets, value=value) if binding in targets:
                return (len(targets) == 1 or kind not in _FRESH_COPIES) and self._value_is(value, kind)
            case ast.AnnAssign(value=ast.expr() as value, annotation=annotation):
                return self._value_is(value, kind) or _annotated_as(annotation, kind)
            case _:
                return False

    def _value_is(self, value: ast.expr, kind: AccumulatorKind) -> bool:
        match value:
            case ast.Constant(value=bytes()):
                return kind is AccumulatorKind.BYTES
            case ast.Tuple():
                return kind is AccumulatorKind.TUPLE
            case ast.List() | ast.ListComp():
                return kind is AccumulatorKind.LIST
            case ast.Dict() | ast.DictComp():
                return kind is AccumulatorKind.DICT
            case ast.Call(func=ast.Name() as function) | ast.Call(func=ast.Subscript(value=ast.Name() as function)):
                return function.id == kind and RuntimeNames(self._context).builtin(function)
            case _:
                return False

    def _harmless(
        self, read: ast.Name, kind: AccumulatorKind, statement: ast.stmt, loops: _GrowthLoops, start: AstPosition
    ) -> bool:
        growth = _growth(self._statement(read))
        if growth is not None and growth.operand is read:
            return True
        loop_ends = loops.outermost.end_lineno or loops.outermost.lineno
        if read.lineno <= loop_ends and self._function(read) is not self._function(statement):
            return False
        if not self._inside(read, loops.outermost):
            return (
                kind not in _FRESH_COPIES
                or not start < ast_position(read, missing=0) < ast_position(loops.outermost, missing=0)
                or self._keeps_no_reference(read, kind)
            )
        if any(self._iterates(loop, read) for loop in self._enclosing_loops(statement, loops.outermost)):
            return False
        return self._keeps_no_reference(read, kind) or self._leaves(read, loops.outermost)

    def _statement(self, node: ast.AST) -> ast.AST | None:
        parent: ast.AST | None = node
        while parent is not None and not isinstance(parent, ast.stmt):
            parent = self._parents.get(parent)
        return parent

    def _enclosing_loops(self, statement: ast.stmt, outermost: _Loop) -> Iterator[_Loop]:
        node: ast.AST | None = statement
        while node is not None and node is not outermost:
            node = self._parents.get(node)
            if isinstance(node, ast.For | ast.AsyncFor | ast.While):
                yield node

    def _iterates(self, loop: _Loop, read: ast.Name) -> bool:
        return isinstance(loop, ast.For | ast.AsyncFor) and self._inside(read, loop.iter)

    def _leaves(self, read: ast.Name, loop: _Loop) -> bool:
        node: ast.AST = read
        leaves: _Exit | None = None
        while node is not loop:
            if isinstance(node, ast.Return | ast.Raise):
                return True
            parent = self._parents[node]
            if isinstance(node, ast.stmt):
                leaves = leaves or _next_jump(node, _siblings(parent, node).after)
            if leaves is _Exit.FUNCTION:
                return True
            if isinstance(parent, ast.For | ast.AsyncFor | ast.While) and parent is not loop:
                leaves = None
            node = parent
        return leaves is _Exit.BREAK

    def _keeps_no_reference(self, read: ast.Name, kind: AccumulatorKind) -> bool:
        parent = self._parents[read]
        if _is_length(parent, read.id) or self._is_truth_test(read):
            return True
        match parent:
            case ast.Compare(ops=[ast.In() | ast.NotIn()], comparators=[operand]) if operand is read:
                return kind is not AccumulatorKind.BYTES
            case ast.Subscript(value=value, slice=index, ctx=ast.Load()) if value is read:
                return kind in _FRESH_COPIES or (kind is AccumulatorKind.TUPLE and not isinstance(index, ast.Slice))
            case _:
                return False

    def _is_truth_test(self, node: ast.expr) -> bool:
        match self._parents[node]:
            case ast.UnaryOp(op=ast.Not()):
                return True
            case ast.BoolOp() as parent:
                return self._is_truth_test(parent)
            case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
                return test is node
            case _:
                return False


def _siblings(parent: ast.AST, node: ast.AST) -> _Siblings:
    match parent:
        case ast.For() | ast.AsyncFor() | ast.While() | ast.If():
            blocks = (parent.body, parent.orelse)
        case ast.Try() | ast.TryStar():
            blocks = (parent.body, parent.orelse, parent.finalbody)
        case ast.With() | ast.AsyncWith() | ast.ExceptHandler() | ast.match_case():
            blocks = (parent.body,)
        case _:
            return _Siblings((), ())
    for block in blocks:
        for index, statement in enumerate(block):
            if statement is node:
                return _Siblings(block[:index], block[index + 1 :])
    return _Siblings((), ())


def _next_jump(node: ast.AST, following: Sequence[ast.stmt]) -> _Exit | None:
    if _continues(node):
        return _Exit.NEXT_ITERATION
    for statement in following:
        match statement:
            case ast.Return() | ast.Raise():
                return _Exit.FUNCTION
            case ast.Break():
                return _Exit.BREAK
            case _ if _continues(statement):
                return _Exit.NEXT_ITERATION
            case _:
                pass
    return None


def _continues(node: ast.AST) -> bool:
    match node:
        case ast.Continue():
            return True
        case ast.For() | ast.AsyncFor() | ast.While():
            return any(_continues(statement) for statement in node.orelse)
        case _:
            return any(_continues(child) for child in children(node) if not isinstance(child, ast.expr))


def _stops_small(statement: ast.stmt, name: str) -> bool:
    match statement:
        case ast.If(
            test=ast.Compare(left=left, ops=[ast.Gt() | ast.GtE() | ast.Eq()], comparators=[limit]),
            body=[*_, ast.Return() | ast.Raise() | ast.Break()],
        ):
            return _is_length(left, name) and _is_small(limit)
        case _:
            return False


def _binds(statement: ast.stmt, name: str) -> bool:
    match statement:
        case ast.Assign(targets=targets):
            return _growth(statement) is None and any(
                isinstance(target, ast.Name) and target.id == name for target in targets
            )
        case ast.AnnAssign(target=ast.Name(id=target), value=ast.expr()):
            return target == name
        case _:
            return False


def _is_fixed(loop: _Loop) -> bool:
    if isinstance(loop, ast.While):
        return False
    match loop.iter:
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            return not any(isinstance(item, ast.Starred) for item in items)
        case ast.Call(func=ast.Name(id="range"), args=arguments):
            return all(_is_small(argument) for argument in arguments)
        case _:
            return False


def _is_small(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and isinstance(value.value, int) and value.value <= _SMALL_BOUND


def _adds_once(parent: ast.AST, node: ast.AST, name: str) -> bool:
    match parent:
        case ast.If(test=test, body=body) if node in body:
            return _limits(test, name)
        case ast.If(test=ast.Name(id=tested), orelse=orelse) if node in orelse:
            return tested == name
        case ast.While(test=test):
            return _limits(test, name)
        case _:
            return False


def _limits(test: ast.expr, name: str) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_limits(value, name) for value in values)
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=tested)):
            return tested == name
        case ast.Compare(left=ast.Constant(), ops=[ast.NotIn()], comparators=[ast.Name(id=tested)]):
            return tested == name
        case ast.Compare(left=left, ops=[ast.Lt() | ast.LtE() | ast.Eq()], comparators=[limit]):
            return _is_length(left, name) and _is_small(limit)
        case _:
            return False


def _is_length(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Call(func=ast.Name(id="len"), args=[ast.Name(id=measured)]):
            return measured == name
        case _:
            return False


def _adds_new_keys(growth: _Growth, loop: _Loop) -> bool:
    changing = {
        node.id
        for child in children(loop)
        for node in walk(child)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }
    return any(isinstance(node, ast.Name) and node.id in changing for item in growth.additions for node in walk(item))


def _annotated_as(annotation: ast.expr | None, kind: AccumulatorKind) -> bool:
    match annotation:
        case ast.Name(id=name) | ast.Subscript(value=ast.Name(id=name)):
            return kind in _IMMUTABLE_ADDITION and name == kind
        case _:
            return False
