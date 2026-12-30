from __future__ import annotations

import ast
from enum import Enum, auto
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import is_none, parameters_with_defaults
from sarj_python_lint.rules._nonempty_guards import assigned_value
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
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
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    record: ast.Subscript,
    semantics: AnnotationSemantics,
    context: PythonFileContext,
    *,
    infer_payloads: bool,
) -> bool:
    if not isinstance(record.slice, ast.Tuple):
        return False
    optional = [_nullable(slot, semantics) for slot in record.slice.elts]
    returns = [statement.value for statement in _own_returns(function)]
    rows = [value.elts for value in returns if isinstance(value, ast.Tuple) and len(value.elts) == len(optional)]
    if not any(optional) or len(rows) < _PAIR or len(rows) != len(returns):
        return False
    infer_payloads = infer_payloads and not any(
        _tags_may_alias([row[index] for row in rows]) for index, nullable in enumerate(optional) if not nullable
    )
    states = _FunctionNullness(function, context, infer_payloads=infer_payloads).payload_states(rows, optional)
    return _tag_decides_payload(rows, states, optional) or _none_together(states, optional)


def _tags_may_alias(column: Sequence[ast.expr]) -> bool:
    tags = {_tag(node) for node in column}
    values = {node.value for node in column if isinstance(node, ast.Constant)}
    return None not in tags and len(tags) > len(values)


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


def _non_null_type(annotation: ast.expr, origins: AnnotationOrigins) -> bool:
    if (resolved := origins.resolve_annotation(annotation)) is None:
        return False
    node, at = resolved.expression, resolved.at
    if isinstance(node, ast.Subscript):
        provider = origins.qualified(node.value, at)
        parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if provider in {"typing.Literal", "typing_extensions.Literal"}:
            return bool(parts) and all(isinstance(part, ast.Constant) and part.value is not None for part in parts)
        if provider in {"typing.Annotated", "typing_extensions.Annotated"} and len(parts) >= _PAIR:
            node = parts[0]
        elif isinstance(node.value, ast.Name) and node.value.id in {"list", "dict", "set", "tuple", "frozenset"}:
            return origins.builtin(node.value, node.value.id, at)
    if origins.qualified(node, at) in {"uuid.UUID", "datetime.date", "datetime.datetime"}:
        return True
    return isinstance(node, ast.Name) and _non_null_name(node, at, origins)


def _non_null_name(node: ast.Name, at: ast.expr, origins: AnnotationOrigins) -> bool:
    match origins.binding(node.id, at):
        case ast.ClassDef(bases=[], type_params=[]):
            return True
        case ast.Name() as binding:
            match assigned_value(origins.context.parents.get(binding), binding):
                case ast.Call(func=callee, args=[ast.Constant(value=name), ast.Name() as base], keywords=[]) if (
                    name == node.id
                    and origins.qualified(callee, callee) in {"typing.NewType", "typing_extensions.NewType"}
                ):
                    node = at = base
                case _:
                    return False
        case _:
            pass
    return node.id in {"bool", "bytes", "float", "int", "str"} and origins.builtin(node, node.id, at)


class _FunctionNullness:
    def __init__(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, *, infer_payloads: bool
    ) -> None:
        self._function = function
        self._parents = context.parents
        self._bindings = context.binding_inventory.bindings.get(function, {})
        self._external: set[str] = set()
        self._origins = AnnotationOrigins(context)
        self._check_writes = infer_payloads
        self._infer_payloads = infer_payloads
        self._assumed_value = False
        self._annotations: Mapping[ast.arg, ast.expr] = {
            argument: argument.annotation
            for argument, default in parameters_with_defaults(function.args)
            if argument.annotation is not None and not is_none(default)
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
            case ast.Nonlocal(names=names):
                self._external.update(names)
            case ast.GeneratorExp():
                self._external.update(item.target.id for item in walk_ast(node) if isinstance(item, ast.NamedExpr))
            case _:
                return

    def payload_states(self, rows: Sequence[Sequence[ast.expr]], optional: Sequence[bool]) -> list[list[_Nullness]]:
        def evaluate() -> list[list[_Nullness]]:
            return [
                [self.of(value) if optional[index] else _Nullness.UNKNOWN for index, value in enumerate(row)]
                for row in rows
            ]

        states = evaluate()
        if self._assumed_value:
            self._infer_payloads = False
            states = evaluate()
        return states

    def of(self, node: ast.expr, depth: int = 0) -> _Nullness:
        if isinstance(node, ast.Constant):
            return _Nullness.NONE if node.value is None else _Nullness.VALUE
        if isinstance(node, _VALUE_NODES):
            return _Nullness.VALUE
        match node:
            case ast.Call(func=ast.Name(id=callee)) if callee[:1].isupper() or callee in _VALUE_BUILTINS:
                if self._infer_payloads and (
                    callee not in _VALUE_BUILTINS or not self._origins.builtin(node.func, callee, node.func)
                ):
                    self._assumed_value = True
                return _Nullness.VALUE
            case ast.IfExp(body=body, orelse=orelse):
                kinds = {self.of(body, depth), self.of(orelse, depth)}
                return kinds.pop() if len(kinds) == 1 else _Nullness.UNKNOWN
            case ast.Name(id=name) if depth < _MAX_NAME_DEPTH:
                return self._name(node, name, depth)
            case _:
                return _Nullness.UNKNOWN

    def _name(self, node: ast.Name, name: str, depth: int) -> _Nullness:
        bindings = self._bindings.get(name, ())
        if self._check_writes and (
            name in self._external or any(isinstance(binding, ast.Global) for binding in bindings)
        ):
            return _Nullness.UNKNOWN
        direct = self._infer_payloads and isinstance(self._parents.get(node), ast.Tuple)
        if self._narrowed(node, name, bindings, direct=direct):
            return _Nullness.VALUE
        if direct and len(bindings) == 1 and isinstance(bindings[0], ast.arg):
            annotation = self._annotations.get(bindings[0])
            if annotation is not None and _non_null_type(annotation, self._origins):
                return _Nullness.VALUE
        return self._assigned_nullness(name, bindings, depth)

    def _assigned_nullness(self, name: str, bindings: Sequence[ast.AST], depth: int) -> _Nullness:
        values = self._values.get(name)
        if not values or name in self._parameters or name in self._rebound:
            return _Nullness.UNKNOWN
        if self._infer_payloads and (
            len(values) != len(bindings)
            or any(assigned_value(self._parents.get(binding), binding) is None for binding in bindings)
        ):
            self._assumed_value = True
        kinds = {self.of(value, depth + 1) for value in values}
        return kinds.pop() if len(kinds) == 1 else _Nullness.UNKNOWN

    def _narrowed(self, use: ast.Name, name: str, bindings: Sequence[ast.AST], *, direct: bool) -> bool:
        local = direct and name in self._bindings
        for child in self._enclosing_statements(use):
            parent = self._parents[child]
            if self._check_writes and self._entry_may_change(child, use, bindings):
                return False
            for statement in reversed(previous_statements(child, parent)):
                if _early_exit(statement, name, local=local):
                    return True
                if self._check_writes and (not bindings or self._writes(statement, bindings)):
                    return False
            if isinstance(parent, ast.If) and _guard(parent.test, name, positive=child in parent.body, local=local):
                return True
        return False

    def _enclosing_statements(self, use: ast.Name) -> Iterator[ast.stmt]:
        child: ast.AST = use
        while (child := self._parents[child]) is not self._function:
            if not self._check_writes and isinstance(self._parents[child], ast.match_case):
                continue
            if isinstance(child, ast.stmt):
                yield child

    def _entry_may_change(self, statement: ast.stmt, use: ast.Name, bindings: Sequence[ast.AST]) -> bool:
        if not bindings:
            return not (
                isinstance(statement, ast.Return)
                and isinstance(statement.value, ast.Tuple)
                and all(isinstance(item, ast.Constant | ast.Name) for item in statement.value.elts)
            )
        match statement:
            case ast.If(test=test):
                return self._writes(test, bindings)
            case ast.With(items=items) | ast.AsyncWith(items=items):
                return any(self._writes(item, bindings) for item in items)
            case ast.Try(body=body) | ast.TryStar(body=body) if any(
                self._origins.provenance.contains(item, use) for item in body
            ):
                return False
            case _:
                return self._writes(statement, bindings)

    def _writes(self, node: ast.AST, bindings: Sequence[ast.AST]) -> bool:
        for binding in bindings:
            if self._origins.provenance.contains(node, binding):
                value = assigned_value(self._parents.get(binding), binding)
                if not isinstance(value, ast.Constant) or value.value is None:
                    return True
        return False


def _early_exit(statement: ast.stmt, name: str, *, local: bool) -> bool:
    return (
        isinstance(statement, ast.If)
        and not statement.orelse
        and isinstance(statement.body[-1], _EXITS)
        and _guard(statement.test, name, positive=False, local=local)
    )


def _guard(test: ast.expr, name: str, *, positive: bool, local: bool) -> bool:
    match test:
        case ast.Name(id=tested):
            return local and positive and tested == name
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=tested)):
            return local and not positive and tested == name
        case ast.Compare(left=ast.Name(id=tested), ops=[op], comparators=[ast.Constant(value=None)]):
            return tested == name and isinstance(op, ast.IsNot if positive else ast.Is)
        case _:
            return False


def _stored(targets: Sequence[ast.expr]) -> Iterator[str]:
    for target in targets:
        for node in walk_ast(target):
            if isinstance(node, ast.Name):
                yield node.id
