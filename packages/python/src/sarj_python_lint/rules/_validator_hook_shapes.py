from __future__ import annotations

import ast
from collections import Counter
from typing import TYPE_CHECKING, Final, Literal

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


type Hook = ast.FunctionDef | ast.AsyncFunctionDef
type LeafKind = Literal["presence", "flag", "tag", "other"]

_CLOCK_READS = frozenset({("datetime", "now"), ("datetime", "utcnow"), ("datetime", "today"), ("date", "today")})
_TAG_OPS = ast.Is | ast.IsNot | ast.Eq | ast.NotEq | ast.In | ast.NotIn
MISSING_SENTINELS: Final = frozenset({"pydantic.MISSING", "pydantic.experimental.missing_sentinel.MISSING"})
_SAME_OPS = ast.Eq | ast.NotEq | ast.In | ast.NotIn


def helpers(function: Hook, context: PythonFileContext) -> list[Hook]:
    tree = context.tree
    if tree is None:
        return []
    module = _functions(tree.body)
    owner = context.parents.get(function)
    methods = _functions(owner.body) if isinstance(owner, ast.ClassDef) else {}
    found: list[Hook] = []
    for node in walk_ast(function):
        match node:
            case ast.Call(func=ast.Name(id=name)) if name in module:
                found.append(module[name])
            case ast.Call(func=ast.Name() as func):
                found.extend(_project_functions(func, context))
            case ast.Call(func=ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name)) if name in methods:
                found.append(methods[name])
            case _:
                pass
    return [helper for helper in dict.fromkeys(found) if helper is not function]


def _functions(body: Sequence[ast.stmt]) -> dict[str, Hook]:
    return {node.name: node for node in body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}


def _project_functions(func: ast.Name, context: PythonFileContext) -> tuple[Hook, ...]:
    project = context.session.project
    unit = project.unit(context.path) if project is not None else None
    if (
        project is None
        or unit is None
        or (symbol := project.resolve(unit, func)) is None
        or symbol.module == unit.module
    ):
        return ()
    source = project.source_unit(symbol.module)
    if source is None or source.tree is None:
        return ()
    return tuple(
        node
        for node in source.tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == symbol.name
    )


def reads_clock(bodies: tuple[Hook, ...]) -> bool:
    return any(
        isinstance(node, ast.Call) and (parts := dotted_parts(node.func)) is not None and parts[-2:] in _CLOCK_READS
        for body in bodies
        for node in walk_ast(body)
    )


def tested_for_emptiness(test: ast.expr) -> ast.expr | None:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return operand
        case ast.Compare(
            left=left,
            ops=[ast.Eq()],
            comparators=[ast.Call(func=ast.Name(id="set"), args=[], keywords=[]) | ast.Dict(keys=[])],
        ):
            return left
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len"), args=[measured], keywords=[]),
            ops=[ast.Eq()],
            comparators=[ast.Constant(value=0)],
        ):
            return measured
        case _:
            return None


def only_refuses_empty_update(function: Hook, context: PythonFileContext) -> bool:
    match function.body:
        case [
            *docstring,
            ast.If(test=test, body=[*message, ast.Raise()], orelse=[]),
            ast.Return(value=ast.Name(id="self")),
        ]:
            return (
                _runs_after(function)
                and len(docstring) <= 1
                and all(isinstance(statement, ast.Expr) for statement in docstring)
                and all(isinstance(statement, ast.Assign) for statement in message)
                and _no_field_given(test, context)
            )
        case _:
            return False


def _runs_after(function: Hook) -> bool:
    match function.decorator_list:
        case [ast.Call(args=[], keywords=[ast.keyword(arg="mode", value=ast.Constant(value="after"))])]:
            return True
        case _:
            return False


def _no_field_given(test: ast.expr, context: PythonFileContext) -> bool:
    match test:
        case ast.Call(
            func=ast.Name(id="all"),
            args=[
                ast.GeneratorExp(
                    elt=ast.Compare(left=ast.Name(id=compared), ops=[ast.Is()], comparators=[sentinel]),
                    generators=[ast.comprehension(ifs=[]) as fields],
                )
            ],
            keywords=[],
        ):
            return (
                compared == _own_field_value(fields)
                and context.imports.resolved_qualified_name(sentinel) in MISSING_SENTINELS
            )
        case _:
            tested = tested_for_emptiness(test)
            return tested is not None and dotted_parts(tested) == ("self", "model_fields_set")


def _own_field_value(fields: ast.comprehension) -> str | None:
    match fields:
        case ast.comprehension(target=ast.Tuple(elts=[ast.Name(), ast.Name(id=value)]), iter=ast.Name(id="self")):
            return value
        case ast.comprehension(
            target=ast.Name(id=value),
            iter=ast.Call(
                func=ast.Attribute(
                    value=ast.Call(
                        func=ast.Name(id="dict") | ast.Subscript(value=ast.Name(id="dict")),
                        args=[ast.Name(id="self")],
                        keywords=[],
                    ),
                    attr="values",
                ),
                args=[],
                keywords=[],
            ),
        ):
            return value
        case _:
            return None


def raises(bodies: tuple[Hook, ...]) -> bool:
    return any(isinstance(node, ast.Raise) for body in bodies for node in walk_ast(body))


def self_root(node: ast.AST) -> str | None:
    if isinstance(node, ast.Attribute) and (parts := dotted_parts(node)) and parts[0] == "self":
        return parts[1]
    return None


def roots(node: ast.AST) -> set[str]:
    return {root for child in walk_ast(node) if (root := self_root(child)) is not None}


def single_assignments(function: Hook) -> dict[str, ast.expr]:
    stores = Counter(
        node.id for node in walk_ast(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    )
    values: dict[str, ast.expr] = {}
    for node in walk_ast(function):
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.NamedExpr(target=ast.Name(id=name), value=value)
            ):
                values[name] = value
            case _:
                pass
    return {name: value for name, value in values.items() if stores[name] == 1}


class ModelShape:
    def __init__(self, function: Hook, context: PythonFileContext) -> None:
        owner = context.parents.get(function)
        self.annotations: Mapping[str, ast.expr] = (
            {
                statement.target.id: statement.annotation
                for statement in owner.body
                if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
            }
            if isinstance(owner, ast.ClassDef)
            else {}
        )
        self.locals = single_assignments(function)
        self.function = function
        conditions = [node.test for node in walk_ast(function) if isinstance(node, ast.If | ast.IfExp)]
        subjects = [node.subject for node in walk_ast(function) if isinstance(node, ast.Match)]
        self.leaves = [
            leaf for test in conditions for leaf in _at_least_one(test, list(self._leaves(test, frozenset())))
        ]
        self.leaves.extend(("tag", root) for subject in subjects for root in self._expanded_roots(subject))

    def selection(self) -> bool:
        tagged = {root for kind, root in self.leaves if kind in {"tag", "flag"}}
        return bool(tagged) and bool({root for _, root in self.leaves} - tagged)

    def presence(self) -> bool:
        return (
            bool(self.leaves)
            and all(kind == "presence" for kind, _ in self.leaves)
            and len({root for _, root in self.leaves}) > 1
        )

    def derived(self) -> bool:
        return any(
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and isinstance(node.ops[0], _SAME_OPS)
            and not any(map(self._boolean, (node.left, node.comparators[0])))
            and (left := self._expanded_roots(node.left))
            and (right := self._expanded_roots(node.comparators[0]))
            and left != right
            for node in walk_ast(self.function)
        )

    def _boolean(self, node: ast.expr) -> bool:
        return _boolean_test(self.locals.get(node.id, node) if isinstance(node, ast.Name) else node)

    def _expanded_roots(self, node: ast.expr) -> set[str]:
        found = roots(node)
        for child in walk_ast(node):
            if isinstance(child, ast.Name) and (value := self.locals.get(child.id)) is not None:
                found |= roots(value)
        return found

    def _leaves(self, test: ast.expr, seen: frozenset[str]) -> Iterator[tuple[LeafKind, str]]:
        match test:
            case ast.BoolOp(values=values):
                for value in values:
                    yield from self._leaves(value, seen)
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                yield from self._leaves(operand, seen)
            case ast.Name(id=name) if name in self.locals and name not in seen:
                yield from self._leaves(self.locals[name], seen | {name})
            case ast.Compare(left=left, ops=[ast.Eq() | ast.NotEq()], comparators=[right]) if any(
                map(self._boolean, (left, right))
            ):
                yield from self._leaves(left, seen)
                yield from self._leaves(right, seen)
            case _:
                yield from self._leaf(test)

    def _leaf(self, test: ast.expr) -> Iterator[tuple[LeafKind, str]]:
        match test:
            case ast.Compare(left=left, ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)]) if (
                root := self_root(left)
            ):
                yield "presence", root
            case ast.Call(func=ast.Name(id="bool" | "len"), args=[field]) if root := self_root(field):
                yield "presence", root
            case ast.Attribute() if root := self_root(test):
                yield ("flag" if _boolean(self.annotations.get(root)) else "presence"), root
            case ast.Compare(left=left, ops=[op], comparators=[right]) if isinstance(op, _TAG_OPS) and (
                tagged := _tagged(left, right) or _tagged(right, left)
            ):
                yield "tag", tagged
                yield from _others(roots(test) - {tagged})
            case ast.Call(func=ast.Name(id="isinstance"), args=[field, _]) if root := self_root(field):
                yield "tag", root
            case _:
                yield from _others(roots(test))


def _others(names: AbstractSet[str]) -> Iterator[tuple[LeafKind, str]]:
    for name in names:
        yield "other", name


def _boolean_test(node: ast.expr) -> bool:
    match node:
        case ast.Compare() | ast.BoolOp() | ast.UnaryOp(op=ast.Not()) | ast.Call(func=ast.Name(id="bool")):
            return True
        case _:
            return False


def _at_least_one(test: ast.expr, leaves: list[tuple[LeafKind, str]]) -> list[tuple[LeafKind, str]]:
    while isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        test = test.operand
    if (
        isinstance(test, ast.BoolOp)
        and isinstance(test.op, ast.Or)
        and {kind for kind, _ in leaves} == {"presence", "flag"}
    ):
        return [("presence", root) for _, root in leaves]
    return leaves


def _tagged(field: ast.expr, constant: ast.expr) -> str | None:
    return self_root(field) if _tag_constant(constant) else None


def _tag_constant(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=value):
            return value is not None
        case ast.Tuple(elts=items) | ast.Set(elts=items) | ast.List(elts=items):
            return bool(items) and all(map(_tag_constant, items))
        case ast.Name(id=name):
            return name.lstrip("_").isupper()
        case ast.Attribute():
            parts = dotted_parts(node)
            return parts is not None and parts[0] not in {"self", "cls"} and parts[-1].lstrip("_").isupper()
        case _:
            return False


def _boolean(annotation: ast.expr | None) -> bool:
    return isinstance(annotation, ast.Name) and annotation.id == "bool"


def rewrites(function: Hook) -> bool:
    return any(
        (
            isinstance(node, ast.Assign | ast.AugAssign)
            and any(isinstance(target, ast.Attribute | ast.Subscript) for target in _targets(node))
        )
        or (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "model_copy")
        for node in walk_ast(function)
    )


def _targets(node: ast.Assign | ast.AugAssign) -> list[ast.expr]:
    return list(node.targets) if isinstance(node, ast.Assign) else [node.target]
