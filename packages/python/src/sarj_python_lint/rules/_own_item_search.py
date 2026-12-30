import ast
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import chain
from typing import Final, NamedTuple

from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._ast_names import dotted_name
from sarj_python_lint.rules._runtime_names import RuntimeNames


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_ORDERED: Final = frozenset({"list", "tuple"})
_REORDERED: Final = frozenset({"frozenset", "reversed", "set", "sorted"})
_CHANGES: Final = frozenset(
    {
        "append",
        "appendleft",
        "clear",
        "extend",
        "extendleft",
        "insert",
        "pop",
        "popleft",
        "remove",
        "reverse",
        "rotate",
        "sort",
    }
)
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_EXITS: Final = (ast.Return, ast.Raise, ast.Break)


class OwnItemSearch(NamedTuple):
    call: ast.Call
    message: str


class _Iteration(NamedTuple):
    target: ast.expr
    iterable: ast.expr
    repeated: Sequence[ast.AST]


class _CurrentItem(NamedTuple):
    item: ast.expr
    source: ast.expr
    reordered: bool


def own_item_searches(
    function: _Function, names: RuntimeNames, is_small: Callable[[ast.expr], bool]
) -> Iterator[OwnItemSearch]:
    answered: set[ast.AST] = set()
    small_locals: frozenset[str] | None = None
    for loop in _scope_nodes(function):
        if (first := _first_answer(loop, names)) is not None:
            answered.add(first)
        for iteration in _iterations(loop, runs_once=loop in answered):
            searches = _searches_in(iteration, names, is_small)
            if searches and small_locals is None:
                small_locals = _small_locals(function, is_small)
            yield from (search for search in searches if _sequence_of(search.call) not in (small_locals or ()))


def _searches_in(
    iteration: _Iteration, names: RuntimeNames, is_small: Callable[[ast.expr], bool]
) -> list[OwnItemSearch]:
    item, source, reordered = _current_item(iteration.target, iteration.iterable, names)
    if (sequence := dotted_name(source)) is None or is_small(source):
        return []
    calls = [
        call
        for part in iteration.repeated
        for call in _run_per_item(part, names)
        if _sequence_of(call) == sequence and ast.unparse(call.args[0]) == ast.unparse(item)
    ]
    if not calls or _rebinds(iteration.repeated, sequence, item):
        return []
    return [OwnItemSearch(call, _message(call, sequence, reordered=reordered)) for call in calls]


def _scope_nodes(function: _Function) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        yield node
        pending.extend(children(node))


def _first_answer(node: ast.AST, names: RuntimeNames) -> ast.GeneratorExp | None:
    match node:
        case ast.Call(func=ast.Name(id="next") as function, args=[ast.GeneratorExp() as generator, *_]) if (
            names.builtin(function)
        ):
            return generator
        case _:
            return None


def _iterations(loop: ast.AST, *, runs_once: bool) -> Iterator[_Iteration]:
    match loop:
        case (
            ast.For(target=target, iter=iterable, body=body) | ast.AsyncFor(target=target, iter=iterable, body=body)
        ) if not isinstance(body[-1], _EXITS):
            yield _Iteration(target, iterable, body)
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            elements = (loop.key, loop.value) if isinstance(loop, ast.DictComp) else () if runs_once else (loop.elt,)
            for position, generator in enumerate(loop.generators):
                yield _Iteration(
                    generator.target, generator.iter, [*elements, *generator.ifs, *loop.generators[position + 1 :]]
                )
        case _:
            pass


def _current_item(target: ast.expr, iterable: ast.expr, names: RuntimeNames) -> _CurrentItem:
    reordered = False
    while True:
        match iterable, target:
            case (
                ast.Call(func=ast.Name(id="enumerate") as function, args=[source, *_]),
                ast.Tuple(elts=[_, item]),
            ) if names.builtin(function):
                target, iterable = item, source
            case ast.Call(func=ast.Name(id=name) as function, args=[source]), _ if (
                name in _ORDERED | _REORDERED and names.builtin(function)
            ):
                iterable = source
                reordered = reordered or name in _REORDERED
            case _:
                return _CurrentItem(target, iterable, reordered)


def _run_per_item(node: ast.AST, names: RuntimeNames) -> Iterator[ast.Call]:
    pending = [node]
    while pending:
        current = pending.pop()
        match current:
            case ast.Return() | ast.Raise():
                continue
            case ast.Assert(test=test):
                pending.append(test)
                continue
            case ast.Expr(value=ast.Call() as command) | ast.Await(value=ast.Call() as command):
                pending.extend(children(command))
                continue
            case ast.Call():
                if (first := _first_answer(current, names)) is not None:
                    pending.extend(first.generators)
                    continue
                yield current
            case _ if isinstance(current, _NESTED_SCOPES):
                continue
            case _:
                pass
        left = _suites_that_leave(current)
        pending.extend(child for child in children(current) if child not in left)


def _suites_that_leave(node: ast.AST) -> set[ast.AST]:
    suites: tuple[list[ast.stmt], ...]
    match node:
        case ast.If(body=body, orelse=orelse):
            suites = (body, orelse)
        case (
            ast.Try(body=body)
            | ast.TryStar(body=body)
            | ast.With(body=body)
            | ast.AsyncWith(body=body)
            | ast.ExceptHandler(body=body)
            | ast.match_case(body=body)
        ):
            suites = (body,)
        case _:
            suites = ()
    return {statement for suite in suites if suite and isinstance(suite[-1], _EXITS) for statement in suite}


def _sequence_of(call: ast.Call) -> str | None:
    match call:
        case ast.Call(func=ast.Attribute(value=receiver, attr="count" | "index"), args=[_], keywords=[]):
            return dotted_name(receiver)
        case _:
            return None


def _rebinds(repeated: Iterable[ast.AST], sequence: str, item: ast.expr) -> bool:
    names = {node.id for node in walk(item) if isinstance(node, ast.Name)} | {sequence.partition(".")[0]}
    return any(
        _bound_name(node) in names or _changed_sequence(node) == sequence
        for node in chain.from_iterable(map(walk, repeated))
    )


def _bound_name(node: ast.AST) -> str | None:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()) | ast.ExceptHandler(name=name) | ast.MatchAs(name=name):
            return name
        case _:
            return None


def _changed_sequence(node: ast.AST) -> str | None:
    match node:
        case ast.Attribute(ctx=ast.Store() | ast.Del()):
            return dotted_name(node)
        case ast.Subscript(value=owner, ctx=ast.Store() | ast.Del()):
            return dotted_name(owner)
        case ast.Call(func=ast.Attribute(value=owner, attr=method)) if method in _CHANGES:
            return dotted_name(owner)
        case _:
            return None


def _small_locals(function: _Function, is_small: Callable[[ast.expr], bool]) -> frozenset[str]:
    return frozenset(
        name
        for node in _scope_nodes(function)
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and is_small(node.value)
        for name in map(dotted_name, node.targets if isinstance(node, ast.Assign) else (node.target,))
        if name is not None
    )


def _message(call: ast.Call, sequence: str, *, reordered: bool) -> str:
    match call.func:
        case ast.Attribute(attr="count"):
            remedy = "count once with `collections.Counter` before the loop"
        case _ if reordered:
            remedy = "store each first position in a dict before the loop"
        case _:
            remedy = (
                "`index()` also returns the first position of a repeated item. Take the current position from "
                "`enumerate()`, or drop repeats with `dict.fromkeys()`"
            )
    return f"`{ast.unparse(call)}` searches `{sequence}` again for each of its own items; {remedy}."
