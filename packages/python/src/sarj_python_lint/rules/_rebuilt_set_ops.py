import ast
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._own_item_search import first_answer


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from sarj_python_lint.rules._runtime_names import RuntimeNames


_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_EXITS: Final = (ast.Return, ast.Raise, ast.Break)
_SET_BUILTINS: Final = frozenset({"frozenset", "set"})
_READ_BUILTINS: Final = frozenset({"bool", "frozenset", "len", "list", "set", "sorted", "tuple"})
_SET_READ_METHODS: Final = frozenset(
    {"difference", "intersection", "isdisjoint", "issubset", "issuperset", "symmetric_difference", "union"}
)
_VIEW_METHODS: Final = frozenset({"items", "keys", "values"})
_ITERATOR_TYPES: Final = frozenset(
    {
        "collections.abc.AsyncGenerator",
        "collections.abc.AsyncIterator",
        "collections.abc.Generator",
        "collections.abc.Iterator",
        "typing.AsyncGenerator",
        "typing.AsyncIterator",
        "typing.Generator",
        "typing.Iterator",
    }
)
_UNION_ANNOTATIONS: Final = frozenset({"typing.Optional", "typing.Union"})
_ANNOTATED_ANNOTATIONS: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})


class RebuiltSetOp(NamedTuple):
    call: ast.Call
    message: str


class _WalkFrame(NamedTuple):
    node: ast.AST
    loops: tuple[ast.AST, ...]


def iterator_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef, names: RuntimeNames) -> frozenset[str]:
    arguments = (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    return frozenset(
        argument.arg
        for argument in arguments
        if argument.annotation is not None and _is_iterator_annotation(argument.annotation, names)
    )


def rebuilt_set_operations(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    names: RuntimeNames,
    eligible: frozenset[str],
    is_small_loop: Callable[[ast.For | ast.AsyncFor | ast.While], bool],
    is_small_iterable: Callable[[ast.expr], bool],
) -> Iterator[RebuiltSetOp]:
    if not eligible:
        return
    parents = names.context.parents
    unaliased = eligible - aliased_or_captured(function)
    if not unaliased:
        return
    pending = [_WalkFrame(statement, ()) for statement in function.body]
    while pending:
        frame = pending.pop()
        if isinstance(frame.node, _NESTED_SCOPES):
            continue
        if frame.loops and (finding := _rebuilt_set_call(frame.node, frame.loops[-1], unaliased, parents, names)):
            yield finding
        pending.extend(
            _scoped_children(
                frame,
                parents=parents,
                names=names,
                is_small_loop=is_small_loop,
                is_small_iterable=is_small_iterable,
            )
        )


def _rebuilt_set_call(
    node: ast.AST,
    innermost_loop: ast.AST,
    unaliased: frozenset[str],
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
) -> RebuiltSetOp | None:
    match node:
        case ast.Call(func=ast.Name(id=builtin) as callee, args=[ast.Name(id=name)], keywords=[]) if (
            builtin in _SET_BUILTINS
            and name in unaliased
            and names.builtin(callee)
            and _is_readonly_set_use(node, parents)
            and _only_read_safely(name, innermost_loop, parents, names)
        ):
            return RebuiltSetOp(
                node,
                f"`{ast.unparse(node)}` is rebuilt on every iteration; build the set once before the loop.",
            )
        case _:
            return None


def _is_iterator_annotation(annotation: ast.expr, names: RuntimeNames) -> bool:
    match annotation:
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _is_iterator_annotation(left, names) or _is_iterator_annotation(right, names)
        case ast.Subscript(value=base, slice=slice_node):
            qualified = names.imported_qualified(base)
            if qualified in _ITERATOR_TYPES:
                return True
            if qualified in _UNION_ANNOTATIONS:
                parts = slice_node.elts if isinstance(slice_node, ast.Tuple) else (slice_node,)
                return any(_is_iterator_annotation(part, names) for part in parts)
            if qualified in _ANNOTATED_ANNOTATIONS:
                inner = slice_node.elts[0] if isinstance(slice_node, ast.Tuple) and slice_node.elts else slice_node
                return _is_iterator_annotation(inner, names)
            return False
        case _:
            return names.imported_qualified(annotation) in _ITERATOR_TYPES


def aliased_or_captured(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    excluded: set[str] = set()
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            excluded.update(nested_scope_names(node))
            continue
        match node:
            case ast.Assign(value=value) | ast.NamedExpr(value=value):
                excluded.update(_direct_value_names(value))
            case ast.AnnAssign(value=value) if value is not None:
                excluded.update(_direct_value_names(value))
            case _:
                pass
        pending.extend(children(node))
    return frozenset(excluded)


def nested_scope_names(scope: ast.AST) -> Iterator[str]:
    for node in walk(scope):
        match node:
            case ast.Name(id=name):
                yield name
            case ast.Nonlocal(names=declared) | ast.Global(names=declared):
                yield from declared
            case _:
                pass


def _direct_value_names(value: ast.expr) -> Iterator[str]:
    match value:
        case ast.Name(id=name):
            yield name
        case ast.BoolOp(values=values):
            for item in values:
                yield from _direct_value_names(item)
        case ast.IfExp(body=body, orelse=orelse):
            yield from _direct_value_names(body)
            yield from _direct_value_names(orelse)
        case ast.NamedExpr(value=inner):
            yield from _direct_value_names(inner)
        case _:
            pass


def target_names(target: ast.expr) -> Iterator[str]:
    for node in walk(target):
        if isinstance(node, ast.Name):
            yield node.id


def _is_readonly_set_use(call: ast.Call, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(call)
    match parent:
        case ast.BinOp(op=ast.BitAnd() | ast.Sub() | ast.BitOr() | ast.BitXor()):
            return True
        case ast.Compare(ops=ops) if all(
            isinstance(op, (ast.LtE, ast.Lt, ast.GtE, ast.Gt, ast.Eq, ast.NotEq)) for op in ops
        ):
            return True
        case ast.Attribute(value=receiver, attr=attr) if receiver is call and attr in _SET_READ_METHODS:
            grandparent = parents.get(parent)
            return isinstance(grandparent, ast.Call) and grandparent.func is parent
        case _:
            return False


def _only_read_safely(name: str, loop: ast.AST, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames) -> bool:
    return all(
        _is_safe_use(node, parents, names) for node in walk(loop) if isinstance(node, ast.Name) and node.id == name
    )


def _is_safe_use(use: ast.Name, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames) -> bool:
    if not isinstance(use.ctx, ast.Load):
        return False
    parent = parents.get(use)
    match parent:
        case ast.Call(func=ast.Name(id=builtin) as callee, args=[arg], keywords=[]) if (
            arg is use and builtin in _READ_BUILTINS and names.builtin(callee)
        ):
            return True
        case ast.Compare(ops=ops, comparators=comparators) if (
            all(isinstance(op, (ast.In, ast.NotIn)) for op in ops) and use in comparators
        ):
            return True
        case ast.Attribute(value=receiver, attr=attr) if receiver is use and attr in _VIEW_METHODS:
            grandparent = parents.get(parent)
            return (
                isinstance(grandparent, ast.Call)
                and grandparent.func is parent
                and not grandparent.args
                and not grandparent.keywords
            )
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable) if iterable is use:
            return True
        case _:
            return is_truth_test(use, parents)


def is_truth_test(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current: ast.AST = node
    while (parent := parents.get(current)) is not None:
        match parent:
            case ast.UnaryOp(op=ast.Not()):
                return True
            case ast.BoolOp():
                current = parent
            case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
                return test is current
            case ast.comprehension(ifs=conditions):
                return current in conditions
            case _:
                return False
    return False


def _scoped_children(
    frame: _WalkFrame,
    *,
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
    is_small_loop: Callable[[ast.For | ast.AsyncFor | ast.While], bool],
    is_small_iterable: Callable[[ast.expr], bool],
) -> Iterator[_WalkFrame]:
    node, loops = frame
    match node:
        case ast.For() | ast.AsyncFor() | ast.While():
            yield from _loop_children(node, loops, is_small_loop)
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            yield from _comprehension_children(node, loops, parents, names, is_small_iterable)
        case ast.Return() | ast.Raise():
            yield from (_WalkFrame(child, ()) for child in children(node))
        case ast.Assert(test=test):
            yield _WalkFrame(test, loops)
        case _:
            exiting = _exiting_statement_loops(node, loops) if loops else {}
            yield from (_WalkFrame(child, exiting.get(child, loops)) for child in children(node))


def _loop_children(
    node: ast.For | ast.AsyncFor | ast.While,
    loops: tuple[ast.AST, ...],
    is_small_loop: Callable[[ast.For | ast.AsyncFor | ast.While], bool],
) -> Iterator[_WalkFrame]:
    inner = loops if is_small_loop(node) else (*loops, node)
    if isinstance(node, (ast.For, ast.AsyncFor)):
        yield _WalkFrame(node.target, loops)
        yield _WalkFrame(node.iter, loops)
    else:
        yield _WalkFrame(node.test, inner)
    tail_loops = suite_exiting_tail_loops(node.body, inner)
    yield from (_WalkFrame(statement, tail_loops.get(statement, inner)) for statement in node.body)
    yield from (_WalkFrame(statement, loops) for statement in node.orelse)


def _comprehension_children(
    node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    loops: tuple[ast.AST, ...],
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
    is_small_iterable: Callable[[ast.expr], bool],
) -> Iterator[_WalkFrame]:
    current_loops = loops
    for generator in node.generators:
        yield _WalkFrame(generator.iter, current_loops)
        if not is_small_iterable(generator.iter):
            current_loops = (*current_loops, node)
        yield from (_WalkFrame(condition, current_loops) for condition in generator.ifs)
    if (
        isinstance(node, ast.GeneratorExp)
        and (parent := parents.get(node)) is not None
        and first_answer(parent, names) is node
    ):
        yield _WalkFrame(node.elt, loops)
        return
    elements = (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
    yield from (_WalkFrame(element, current_loops) for element in elements)


def _exiting_statement_loops(node: ast.AST, loops: tuple[ast.AST, ...]) -> dict[ast.AST, tuple[ast.AST, ...]]:
    suites: tuple[list[ast.stmt], ...]
    match node:
        case ast.If(body=body, orelse=orelse):
            suites = (body, orelse)
        case (
            ast.Try(body=body, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, orelse=orelse, finalbody=finalbody)
        ):
            suites = (body, orelse, finalbody)
        case ast.With(body=body) | ast.AsyncWith(body=body) | ast.ExceptHandler(body=body) | ast.match_case(body=body):
            suites = (body,)
        case _:
            return {}
    result: dict[ast.AST, tuple[ast.AST, ...]] = {}
    for suite in suites:
        result.update(suite_exiting_tail_loops(suite, loops))
    return result


def suite_exiting_tail_loops(
    suite: Sequence[ast.stmt], loops: tuple[ast.AST, ...]
) -> dict[ast.AST, tuple[ast.AST, ...]]:
    if not suite or not isinstance(suite[-1], _EXITS):
        return {}
    exit_loops = loops[:-1] if isinstance(suite[-1], ast.Break) else ()
    start = 0
    for index, statement in enumerate(suite[:-1]):
        if contains_continue((statement,)):
            start = index + 1
    return dict.fromkeys(suite[start:], exit_loops)


def contains_continue(statements: Sequence[ast.stmt]) -> bool:
    pending: list[ast.AST] = list(statements)
    while pending:
        current = pending.pop()
        if isinstance(current, ast.Continue):
            return True
        if isinstance(current, (*_NESTED_SCOPES, ast.For, ast.AsyncFor, ast.While)):
            continue
        pending.extend(children(current))
    return False
