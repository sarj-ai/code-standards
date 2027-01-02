import ast
from enum import StrEnum
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._annotation_semantics import bit_or_members
from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._own_item_search import first_answer
from sarj_python_lint.rules._rebuilt_set_ops import (
    contains_continue,
    is_truth_test,
    nested_scope_names,
    target_names,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping, Sequence

    from sarj_python_lint.rules._runtime_names import RuntimeNames


_SMALL_BOUND: Final = 8
_MAX_UNWRAP_DEPTH: Final = 8
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_SEQUENCE_CONTAINERS: Final = frozenset(
    {
        "builtins.list",
        "typing.List",
        "collections.abc.Sequence",
        "typing.Sequence",
        "collections.abc.MutableSequence",
        "typing.MutableSequence",
    }
)
_TUPLE_CONTAINERS: Final = frozenset({"builtins.tuple", "typing.Tuple"})
_UNION_ANNOTATIONS: Final = frozenset({"typing.Union"})
_OPTIONAL_ANNOTATIONS: Final = frozenset({"typing.Optional"})
_ANNOTATED_ANNOTATIONS: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_NEWTYPE_CALLS: Final = frozenset({"typing.NewType", "typing_extensions.NewType"})
_HASHABLE_SCALARS: Final = frozenset(
    {
        "builtins.bytes",
        "builtins.float",
        "builtins.int",
        "builtins.str",
        "datetime.date",
        "datetime.datetime",
        "datetime.time",
        "datetime.timedelta",
        "decimal.Decimal",
        "ipaddress.IPv4Address",
        "ipaddress.IPv4Network",
        "ipaddress.IPv6Address",
        "ipaddress.IPv6Network",
        "pathlib.Path",
        "pathlib.PurePath",
        "pathlib.PurePosixPath",
        "pathlib.PureWindowsPath",
        "uuid.UUID",
    }
)
_READ_BUILTINS: Final = frozenset(
    {"bool", "enumerate", "frozenset", "iter", "len", "list", "reversed", "set", "sorted", "tuple"}
)


class _BoundPolarity(StrEnum):
    POSITIVE = "positive"
    NEGATED = "negated"


class _ExitKind(StrEnum):
    NONE = "none"
    BREAK = "break"
    RETURN = "return"


class SequenceParamLookup(NamedTuple):
    node: ast.Compare
    message: str


class ModuleScalarAlias(NamedTuple):
    declaration: ast.AST
    base: ast.expr


class ModuleSmallInt(NamedTuple):
    declaration: ast.AST
    value: int


class _ParamInfo(NamedTuple):
    immutable: bool


class _UnwrapStep(NamedTuple):
    node: ast.expr | None
    changed: bool


class _LoopEntry(NamedTuple):
    loop: ast.AST
    small: bool


class _WalkFrame(NamedTuple):
    node: ast.AST
    loops: tuple[_LoopEntry, ...]
    bounded: frozenset[str]


def module_scalar_aliases(tree: ast.Module, names: RuntimeNames) -> Mapping[str, ModuleScalarAlias]:
    aliases: dict[str, ModuleScalarAlias] = {}
    ambiguous: set[str] = set()
    top_level = set(tree.body)
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            if not isinstance(node, ast.Lambda):
                ambiguous.add(node.name)
            continue
        _record_module_alias(node, top_level, names, aliases, ambiguous)
        pending.extend(children(node))
    return {name: alias for name, alias in aliases.items() if name not in ambiguous}


def module_small_ints(tree: ast.Module) -> Mapping[str, ModuleSmallInt]:
    values: dict[str, ModuleSmallInt] = {}
    ambiguous: set[str] = set()
    top_level = set(tree.body)
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            if not isinstance(node, ast.Lambda):
                ambiguous.add(node.name)
            continue
        _record_module_int(node, top_level, values, ambiguous)
        pending.extend(children(node))
    return {name: entry for name, entry in values.items() if name not in ambiguous}


def sequence_param_lookups(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    names: RuntimeNames,
    stable_params: frozenset[str],
    *,
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    small_ints: Mapping[str, ModuleSmallInt],
    is_small_loop: Callable[[ast.For | ast.AsyncFor | ast.While], bool],
    is_small_iterable: Callable[[ast.expr], bool],
) -> Iterator[SequenceParamLookup]:
    if not stable_params:
        return
    parents = names.context.parents
    shadowed = _enclosing_class_bindings(function, parents)
    eligible = _eligible_params(function, names, stable_params, scalar_aliases, shadowed)
    if not eligible:
        return
    escaped = _escaped_or_captured(function, parents, names)
    eligible = {name: info for name, info in eligible.items() if info.immutable or name not in escaped}
    if not eligible:
        return
    small_locals = _small_immutable_locals(function, is_small_iterable)

    def small_iter(expr: ast.expr) -> bool:
        return is_small_iterable(expr) or (isinstance(expr, ast.Name) and expr.id in small_locals)

    def small_loop(loop: ast.For | ast.AsyncFor | ast.While) -> bool:
        return is_small_loop(loop) or (isinstance(loop, (ast.For, ast.AsyncFor)) and small_iter(loop.iter))

    pending = list(reversed(list(_suite_frames(function.body, (), frozenset(), names, small_ints))))
    while pending:
        frame = pending.pop()
        if isinstance(frame.node, _NESTED_SCOPES):
            continue
        outermost = _outermost_non_small(frame.loops)
        if outermost is not None and (
            finding := _membership_finding(
                frame.node,
                outermost,
                eligible,
                bounded=frame.bounded,
                parents=parents,
                names=names,
            )
        ):
            yield finding
        children_frames = list(
            _scoped_children(
                frame,
                parents=parents,
                names=names,
                small_ints=small_ints,
                is_small_loop=small_loop,
                is_small_iterable=small_iter,
            )
        )
        pending.extend(reversed(children_frames))


def _record_module_alias(
    node: ast.AST,
    top_level: Collection[ast.stmt],
    names: RuntimeNames,
    aliases: dict[str, ModuleScalarAlias],
    ambiguous: set[str],
) -> None:
    match node:
        case ast.Assign(
            targets=[ast.Name(id=name) as target],
            value=ast.Call(func=func, args=[_, base], keywords=[]),
        ) if node in top_level and names.imported_qualified(func) in _NEWTYPE_CALLS:
            _store_unique(name, ModuleScalarAlias(target, base), aliases, ambiguous)
        case ast.TypeAlias(name=ast.Name(id=name) as target, type_params=[], value=base) if node in top_level:
            _store_unique(name, ModuleScalarAlias(target, base), aliases, ambiguous)
        case ast.TypeAlias(name=ast.Name(id=name)):
            ambiguous.add(name)
        case _:
            ambiguous.update(_statement_bound_names(node))


def _record_module_int(
    node: ast.AST,
    top_level: Collection[ast.stmt],
    values: dict[str, ModuleSmallInt],
    ambiguous: set[str],
) -> None:
    match node:
        case (
            ast.Assign(targets=[ast.Name(id=name) as target], value=ast.Constant(value=int() as number))
            | ast.AnnAssign(target=ast.Name(id=name) as target, value=ast.Constant(value=int() as number))
        ) if node in top_level and not isinstance(number, bool) and 0 <= number <= _SMALL_BOUND + 1:
            _store_unique(name, ModuleSmallInt(target, number), values, ambiguous)
        case _:
            ambiguous.update(_statement_bound_names(node))


def _store_unique[T](name: str, entry: T, mapping: dict[str, T], ambiguous: set[str]) -> None:
    if name in mapping:
        ambiguous.add(name)
    else:
        mapping[name] = entry


def _statement_bound_names(node: ast.AST) -> Iterator[str]:
    match node:
        case ast.Assign(targets=targets):
            for target in targets:
                yield from target_names(target)
        case (
            ast.AnnAssign(target=target)
            | ast.AugAssign(target=target)
            | ast.NamedExpr(target=target)
            | ast.For(target=target)
            | ast.AsyncFor(target=target)
            | ast.comprehension(target=target)
        ):
            yield from target_names(target)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    yield from target_names(item.optional_vars)
        case (
            ast.ExceptHandler(name=str() as name)
            | ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
        ):
            yield name
        case ast.Global(names=declared) | ast.Nonlocal(names=declared):
            yield from declared
        case ast.Import(names=imported) | ast.ImportFrom(names=imported):
            for alias in imported:
                yield alias.asname or alias.name.split(".")[0]
        case _:
            pass


def _enclosing_class_bindings(
    function: ast.FunctionDef | ast.AsyncFunctionDef, parents: Mapping[ast.AST, ast.AST]
) -> frozenset[str]:
    parent = parents.get(function)
    if not isinstance(parent, ast.ClassDef):
        return frozenset()
    bound: set[str] = set()
    for statement in parent.body:
        match statement:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                bound.add(name)
            case ast.TypeAlias(name=ast.Name(id=name)):
                bound.add(name)
            case _:
                bound.update(_statement_bound_names(statement))
    return frozenset(bound)


def _eligible_params(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    names: RuntimeNames,
    stable_params: frozenset[str],
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    shadowed: frozenset[str],
) -> dict[str, _ParamInfo]:
    arguments = (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    eligible: dict[str, _ParamInfo] = {}
    memo: dict[str, bool] = {}
    for argument in arguments:
        if argument.arg not in stable_params or argument.annotation is None:
            continue
        if (
            info := _classify_sequence_annotation(
                argument.annotation, names, scalar_aliases, shadowed=shadowed, memo=memo
            )
        ) is not None:
            eligible[argument.arg] = info
    return eligible


def _classify_sequence_annotation(
    annotation: ast.expr,
    names: RuntimeNames,
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    *,
    shadowed: frozenset[str],
    memo: dict[str, bool],
) -> _ParamInfo | None:
    unwrapped = _unwrap_optional_and_annotated(annotation, names)
    if unwrapped is None or not isinstance(unwrapped, ast.Subscript):
        return None
    qualified = _qualified_type(unwrapped.value, names)
    if qualified in _SEQUENCE_CONTAINERS:
        if _is_unbounded_hashable(
            unwrapped.slice, names, scalar_aliases, shadowed=shadowed, seen=frozenset(), memo=memo
        ):
            return _ParamInfo(immutable=False)
        return None
    if qualified in _TUPLE_CONTAINERS:
        match unwrapped.slice:
            case ast.Tuple(elts=[element, ast.Constant(value=ellipsis)]) if ellipsis is Ellipsis:
                if _is_unbounded_hashable(
                    element, names, scalar_aliases, shadowed=shadowed, seen=frozenset(), memo=memo
                ):
                    return _ParamInfo(immutable=True)
            case _:
                pass
    return None


def _unwrap_optional_and_annotated(annotation: ast.expr, names: RuntimeNames) -> ast.expr | None:
    current: ast.expr = annotation
    for _ in range(_MAX_UNWRAP_DEPTH):
        step = _unwrap_one_layer(current, names)
        if step.node is None:
            return None
        if not step.changed:
            return step.node
        current = step.node
    return None


def _unwrap_one_layer(node: ast.expr, names: RuntimeNames) -> _UnwrapStep:
    match node:
        case ast.Subscript(value=base, slice=slice_node):
            return _unwrap_subscript_layer(node, base, slice_node, names)
        case ast.BinOp(op=ast.BitOr()):
            return _UnwrapStep(_single_non_none(bit_or_members(node)), changed=True)
        case _:
            return _UnwrapStep(node, changed=False)


def _unwrap_subscript_layer(
    original: ast.Subscript, base: ast.expr, slice_node: ast.expr, names: RuntimeNames
) -> _UnwrapStep:
    qualified = _qualified_type(base, names)
    if qualified in _ANNOTATED_ANNOTATIONS:
        inner = slice_node.elts[0] if isinstance(slice_node, ast.Tuple) and slice_node.elts else slice_node
        return _UnwrapStep(inner, changed=True)
    if qualified in _OPTIONAL_ANNOTATIONS:
        return _UnwrapStep(slice_node, changed=True)
    if qualified in _UNION_ANNOTATIONS:
        parts = slice_node.elts if isinstance(slice_node, ast.Tuple) else (slice_node,)
        return _UnwrapStep(_single_non_none(parts), changed=True)
    return _UnwrapStep(original, changed=False)


def _single_non_none(parts: Sequence[ast.expr]) -> ast.expr | None:
    non_none = [part for part in parts if not _is_none_type(part)]
    return non_none[0] if len(non_none) == 1 else None


def _is_unbounded_hashable(
    annotation: ast.expr,
    names: RuntimeNames,
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    *,
    shadowed: frozenset[str],
    seen: frozenset[str],
    memo: dict[str, bool],
) -> bool:
    match annotation:
        case ast.BinOp(op=ast.BitOr()):
            return _all_unbounded_hashable(
                bit_or_members(annotation), names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo
            )
        case ast.Subscript(value=base, slice=slice_node):
            return _is_hashable_subscript(
                base, slice_node, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo
            )
        case ast.Name(id=name) if (
            name not in shadowed
            and (alias := scalar_aliases.get(name)) is not None
            and names.declarations(annotation) == (alias.declaration,)
        ):
            return _resolve_scalar_alias(
                name, alias.base, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo
            )
        case ast.Name(id=name) if name in shadowed:
            return False
        case _:
            return _qualified_type(annotation, names) in _HASHABLE_SCALARS


def _resolve_scalar_alias(
    name: str,
    base: ast.expr,
    names: RuntimeNames,
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    *,
    shadowed: frozenset[str],
    seen: frozenset[str],
    memo: dict[str, bool],
) -> bool:
    if (cached := memo.get(name)) is not None:
        return cached
    if name in seen:
        return False
    result = _is_unbounded_hashable(base, names, scalar_aliases, shadowed=shadowed, seen=seen | {name}, memo=memo)
    memo[name] = result
    return result


def _is_hashable_subscript(
    base: ast.expr,
    slice_node: ast.expr,
    names: RuntimeNames,
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    *,
    shadowed: frozenset[str],
    seen: frozenset[str],
    memo: dict[str, bool],
) -> bool:
    qualified = _qualified_type(base, names)
    if qualified in _ANNOTATED_ANNOTATIONS:
        inner = slice_node.elts[0] if isinstance(slice_node, ast.Tuple) and slice_node.elts else slice_node
        return _is_unbounded_hashable(inner, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)
    if qualified in _OPTIONAL_ANNOTATIONS:
        return _is_unbounded_hashable(slice_node, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)
    if qualified in _UNION_ANNOTATIONS:
        parts = slice_node.elts if isinstance(slice_node, ast.Tuple) else (slice_node,)
        return _all_unbounded_hashable(parts, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)
    if qualified in _TUPLE_CONTAINERS:
        return _is_hashable_tuple(slice_node, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)
    return False


def _all_unbounded_hashable(
    parts: Sequence[ast.expr],
    names: RuntimeNames,
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    *,
    shadowed: frozenset[str],
    seen: frozenset[str],
    memo: dict[str, bool],
) -> bool:
    non_none = [part for part in parts if not _is_none_type(part)]
    return bool(non_none) and all(
        _is_unbounded_hashable(part, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)
        for part in non_none
    )


def _is_hashable_tuple(
    slice_node: ast.expr,
    names: RuntimeNames,
    scalar_aliases: Mapping[str, ModuleScalarAlias],
    *,
    shadowed: frozenset[str],
    seen: frozenset[str],
    memo: dict[str, bool],
) -> bool:
    match slice_node:
        case ast.Tuple(elts=[element, ast.Constant(value=ellipsis)]) if ellipsis is Ellipsis:
            return _is_unbounded_hashable(element, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)
        case ast.Tuple(elts=[]):
            return False
        case ast.Tuple(elts=elements):
            return all(
                _is_unbounded_hashable(element, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)
                for element in elements
            )
        case _:
            return _is_unbounded_hashable(slice_node, names, scalar_aliases, shadowed=shadowed, seen=seen, memo=memo)


def _qualified_type(node: ast.expr, names: RuntimeNames) -> str | None:
    if isinstance(node, ast.Name) and names.builtin(node):
        return f"builtins.{node.id}"
    return names.imported_qualified(node)


def _is_none_type(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _escaped_or_captured(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
) -> frozenset[str]:
    excluded: set[str] = set()
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            excluded.update(nested_scope_names(node))
            continue
        if (rhs := _assigned_value(node)) is not None:
            excluded.update(_unsafe_rhs_names(rhs, parents, names))
        pending.extend(children(node))
    return frozenset(excluded)


def _assigned_value(node: ast.AST) -> ast.expr | None:
    match node:
        case ast.Assign(value=value) | ast.NamedExpr(value=value):
            return value
        case ast.AnnAssign(value=ast.expr() as value):
            return value
        case _:
            return None


def _unsafe_rhs_names(rhs: ast.expr, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames) -> Iterator[str]:
    pending: list[ast.AST] = [rhs]
    while pending:
        current = pending.pop()
        if isinstance(current, _NESTED_SCOPES):
            continue
        if (
            isinstance(current, ast.Name)
            and isinstance(current.ctx, ast.Load)
            and not _is_safe_use(current, parents, names)
        ):
            yield current.id
        pending.extend(children(current))


def _small_immutable_locals(
    function: ast.FunctionDef | ast.AsyncFunctionDef, is_small_iterable: Callable[[ast.expr], bool]
) -> frozenset[str]:
    param_names = {
        arg.arg
        for arg in (
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
            function.args.vararg,
            function.args.kwarg,
        )
        if arg is not None
    }
    proofs: dict[str, list[bool]] = {name: [False] for name in param_names}
    top_level = set(function.body)
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        _record_local_binding(node, top_level, is_small_iterable, proofs)
        pending.extend(children(node))
    return frozenset(name for name, flags in proofs.items() if flags == [True])


def _record_local_binding(
    node: ast.AST,
    top_level: Collection[ast.stmt],
    is_small_iterable: Callable[[ast.expr], bool],
    proofs: dict[str, list[bool]],
) -> None:
    match node:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
        ):
            immutable_small = isinstance(value, (ast.Tuple, ast.Call, ast.Name)) and is_small_iterable(value)
            proofs.setdefault(name, []).append(node in top_level and immutable_small)
        case _:
            for name in _statement_bound_names(node):
                proofs.setdefault(name, []).append(False)


def _outermost_non_small(loops: tuple[_LoopEntry, ...]) -> ast.AST | None:
    return next((entry.loop for entry in loops if not entry.small), None)


def _membership_finding(
    node: ast.AST,
    outermost_loop: ast.AST,
    eligible: Mapping[str, _ParamInfo],
    *,
    bounded: frozenset[str],
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
) -> SequenceParamLookup | None:
    if not isinstance(node, ast.Compare):
        return None
    for operator, comparator in zip(node.ops, node.comparators, strict=True):
        if not isinstance(operator, (ast.In, ast.NotIn)) or not isinstance(comparator, ast.Name):
            continue
        info = eligible.get(comparator.id)
        if info is None or comparator.id in bounded:
            continue
        if info.immutable or _only_read_safely(comparator.id, outermost_loop, parents, names):
            return SequenceParamLookup(
                node,
                f"`in` scans the sequence parameter `{comparator.id}` on every iteration; "
                "build a set (or frozenset) once before the loop.",
            )
    return None


def _only_read_safely(name: str, loop: ast.AST, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames) -> bool:
    return all(
        _is_safe_use(node, parents, names)
        for root in _repeated_roots(loop)
        for node in walk(root)
        if isinstance(node, ast.Name) and node.id == name
    )


def _repeated_roots(loop: ast.AST) -> tuple[ast.AST, ...]:
    match loop:
        case ast.For(iter=iterable, body=body) | ast.AsyncFor(iter=iterable, body=body):
            return (*_nested_generators(iterable), *body)
        case ast.While(test=test, body=body):
            return (test, *body)
        case (
            ast.ListComp(elt=elt, generators=gens)
            | ast.SetComp(elt=elt, generators=gens)
            | ast.GeneratorExp(elt=elt, generators=gens)
        ):
            first, *rest = gens
            return (*_nested_generators(first.iter), *first.ifs, *rest, elt)
        case ast.DictComp(key=key, value=value, generators=gens):
            first, *rest = gens
            tail: tuple[ast.AST, ...] = tuple(part for part in (key, value) if part is not None)
            return (*_nested_generators(first.iter), *first.ifs, *rest, *tail)
        case _:
            return (loop,)


def _nested_generators(expression: ast.expr) -> tuple[ast.GeneratorExp, ...]:
    found: list[ast.GeneratorExp] = []
    pending: list[ast.AST] = [expression]
    while pending:
        current = pending.pop()
        if isinstance(current, _NESTED_SCOPES):
            continue
        if isinstance(current, ast.GeneratorExp):
            found.append(current)
            continue
        pending.extend(children(current))
    return tuple(found)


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
        case ast.Compare(left=left, ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)]) if (
            left is use
        ):
            return True
        case ast.Compare(left=ast.Constant(value=None), ops=[ast.Is() | ast.IsNot()], comparators=[right]) if (
            right is use
        ):
            return True
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable) if iterable is use:
            return True
        case ast.Subscript(value=value, ctx=ast.Load()) if value is use:
            return True
        case ast.Starred(value=value, ctx=ast.Load()) if value is use:
            return isinstance(parents.get(parent), (ast.Tuple, ast.List, ast.Set))
        case _:
            return is_truth_test(use, parents)


def _scoped_children(
    frame: _WalkFrame,
    *,
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
    small_ints: Mapping[str, ModuleSmallInt],
    is_small_loop: Callable[[ast.For | ast.AsyncFor | ast.While], bool],
    is_small_iterable: Callable[[ast.expr], bool],
) -> Iterator[_WalkFrame]:
    node, loops, bounded = frame
    match node:
        case ast.For() | ast.AsyncFor() | ast.While():
            yield from _loop_children(
                node, loops, bounded, names=names, small_ints=small_ints, is_small_loop=is_small_loop
            )
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            yield from _comprehension_children(
                node,
                loops,
                bounded,
                parents=parents,
                names=names,
                is_small_iterable=is_small_iterable,
            )
        case ast.Return() | ast.Raise():
            yield from (_WalkFrame(child, (), bounded) for child in children(node))
        case ast.Assert(test=test):
            yield _WalkFrame(test, loops, bounded)
        case ast.If(test=test, body=body, orelse=orelse):
            yield _WalkFrame(test, loops, bounded)
            yield from _suite_frames(
                body, loops, bounded | _bounded_when_true(test, names, small_ints), names, small_ints
            )
            yield from _suite_frames(
                orelse, loops, bounded | _bounded_when_false(test, names, small_ints), names, small_ints
            )
        case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body):
            yield from (_WalkFrame(item, loops, bounded) for item in items)
            yield from _suite_frames(body, loops, bounded, names, small_ints)
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            yield from _try_frames(
                body, handlers, orelse, finalbody, loops=loops, bounded=bounded, names=names, small_ints=small_ints
            )
        case ast.ExceptHandler(type=exc_type, body=body):
            if exc_type is not None:
                yield _WalkFrame(exc_type, loops, bounded)
            yield from _suite_frames(body, loops, bounded, names, small_ints)
        case ast.Match(subject=subject, cases=cases):
            yield _WalkFrame(subject, loops, bounded)
            yield from (_WalkFrame(case, loops, bounded) for case in cases)
        case ast.match_case(pattern=pattern, guard=guard, body=body):
            yield _WalkFrame(pattern, loops, bounded)
            if guard is not None:
                yield _WalkFrame(guard, loops, bounded)
            yield from _suite_frames(body, loops, bounded, names, small_ints)
        case _:
            yield from (_WalkFrame(child, loops, bounded) for child in children(node))


def _try_frames(
    body: Sequence[ast.stmt],
    handlers: Sequence[ast.ExceptHandler],
    orelse: Sequence[ast.stmt],
    finalbody: Sequence[ast.stmt],
    *,
    loops: tuple[_LoopEntry, ...],
    bounded: frozenset[str],
    names: RuntimeNames,
    small_ints: Mapping[str, ModuleSmallInt],
) -> Iterator[_WalkFrame]:
    if handlers:
        current_bounded = bounded
        for statement in body:
            yield _WalkFrame(statement, loops, current_bounded)
            current_bounded |= _early_exit_len_bounds(statement, names, small_ints)
    else:
        yield from _suite_frames(body, loops, bounded, names, small_ints)
    yield from (_WalkFrame(handler, loops, bounded) for handler in handlers)
    yield from _suite_frames(orelse, loops, bounded, names, small_ints)
    yield from _suite_frames(finalbody, loops, bounded, names, small_ints)


def _suite_frames(
    suite: Sequence[ast.stmt],
    loops: tuple[_LoopEntry, ...],
    bounded: frozenset[str],
    names: RuntimeNames,
    small_ints: Mapping[str, ModuleSmallInt],
) -> Iterator[_WalkFrame]:
    exits = _suite_exit_loops(suite, loops) if loops else {}
    current_bounded = bounded
    for statement in suite:
        yield _WalkFrame(statement, exits.get(statement, loops), current_bounded)
        current_bounded |= _early_exit_len_bounds(statement, names, small_ints)


def _loop_children(
    node: ast.For | ast.AsyncFor | ast.While,
    loops: tuple[_LoopEntry, ...],
    bounded: frozenset[str],
    *,
    names: RuntimeNames,
    small_ints: Mapping[str, ModuleSmallInt],
    is_small_loop: Callable[[ast.For | ast.AsyncFor | ast.While], bool],
) -> Iterator[_WalkFrame]:
    inner = (*loops, _LoopEntry(node, small=is_small_loop(node)))
    if isinstance(node, (ast.For, ast.AsyncFor)):
        yield _WalkFrame(node.target, loops, bounded)
        yield _WalkFrame(node.iter, loops, bounded)
    else:
        yield _WalkFrame(node.test, inner, bounded)
    yield from _suite_frames(node.body, inner, bounded, names, small_ints)
    yield from _suite_frames(node.orelse, loops, bounded, names, small_ints)


def _comprehension_children(
    node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    loops: tuple[_LoopEntry, ...],
    bounded: frozenset[str],
    *,
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
    is_small_iterable: Callable[[ast.expr], bool],
) -> Iterator[_WalkFrame]:
    current_loops = loops
    for generator in node.generators:
        yield _WalkFrame(generator.iter, current_loops, bounded)
        current_loops = (*current_loops, _LoopEntry(node, small=is_small_iterable(generator.iter)))
        yield from (_WalkFrame(condition, current_loops, bounded) for condition in generator.ifs)
    if (
        isinstance(node, ast.GeneratorExp)
        and (parent := parents.get(node)) is not None
        and first_answer(parent, names) is node
    ):
        yield _WalkFrame(node.elt, loops, bounded)
        return
    elements: tuple[ast.expr, ...] = (
        tuple(part for part in (node.key, node.value) if part is not None)
        if isinstance(node, ast.DictComp)
        else (node.elt,)
    )
    yield from (_WalkFrame(element, current_loops, bounded) for element in elements)


def _suite_exit_loops(
    suite: Sequence[ast.stmt], loops: tuple[_LoopEntry, ...]
) -> dict[ast.AST, tuple[_LoopEntry, ...]]:
    if not suite:
        return {}
    exit_kind = _statement_exit_kind(suite[-1])
    if exit_kind is _ExitKind.NONE:
        return {}
    exit_loops = loops[:-1] if exit_kind is _ExitKind.BREAK else ()
    start = 0
    for index, statement in enumerate(suite[:-1]):
        if contains_continue((statement,)):
            start = index + 1
    return dict.fromkeys(suite[start:], exit_loops)


def _statement_exit_kind(statement: ast.stmt) -> _ExitKind:
    match statement:
        case ast.Return() | ast.Raise():
            return _ExitKind.RETURN
        case ast.Break():
            return _ExitKind.BREAK
        case ast.If(body=body, orelse=orelse) if body and orelse:
            return _combine_exit_kinds(_statement_exit_kind(body[-1]), _statement_exit_kind(orelse[-1]))
        case _:
            return _ExitKind.NONE


def _combine_exit_kinds(left: _ExitKind, right: _ExitKind) -> _ExitKind:
    if left is _ExitKind.NONE or right is _ExitKind.NONE:
        return _ExitKind.NONE
    if left is _ExitKind.BREAK or right is _ExitKind.BREAK:
        return _ExitKind.BREAK
    return _ExitKind.RETURN


def _early_exit_len_bounds(
    statement: ast.stmt, names: RuntimeNames, small_ints: Mapping[str, ModuleSmallInt]
) -> frozenset[str]:
    match statement:
        case ast.If(test=test, body=body, orelse=orelse):
            if _suite_always_returns(body):
                return _bounded_when_false(test, names, small_ints)
            if orelse and _suite_always_returns(orelse):
                return _bounded_when_true(test, names, small_ints)
        case ast.Assert(test=test):
            return _bounded_when_true(test, names, small_ints)
        case _:
            pass
    return frozenset()


def _suite_always_returns(suite: Sequence[ast.stmt]) -> bool:
    if not suite:
        return False
    match suite[-1]:
        case ast.Return() | ast.Raise():
            return True
        case ast.If(body=body, orelse=orelse) if orelse:
            return _suite_always_returns(body) and _suite_always_returns(orelse)
        case _:
            return False


def _bounded_when_true(test: ast.expr, names: RuntimeNames, small_ints: Mapping[str, ModuleSmallInt]) -> frozenset[str]:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            found: set[str] = set()
            for value in values:
                found.update(_bounded_when_true(value, names, small_ints))
            return frozenset(found)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _bounded_when_false(operand, names, small_ints)
        case ast.Compare():
            return _compare_len_bounds(test, names, small_ints, polarity=_BoundPolarity.POSITIVE)
        case _:
            return frozenset()


def _bounded_when_false(
    test: ast.expr, names: RuntimeNames, small_ints: Mapping[str, ModuleSmallInt]
) -> frozenset[str]:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            found: set[str] = set()
            for value in values:
                found.update(_bounded_when_false(value, names, small_ints))
            return frozenset(found)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _bounded_when_true(operand, names, small_ints)
        case ast.Compare():
            return _compare_len_bounds(test, names, small_ints, polarity=_BoundPolarity.NEGATED)
        case _:
            return frozenset()


def _compare_len_bounds(
    compare: ast.Compare,
    names: RuntimeNames,
    small_ints: Mapping[str, ModuleSmallInt],
    *,
    polarity: _BoundPolarity,
) -> frozenset[str]:
    if polarity is _BoundPolarity.NEGATED and len(compare.ops) != 1:
        return frozenset()
    found: set[str] = set()
    operands = (compare.left, *compare.comparators)
    for left, operator, right in zip(operands, compare.ops, compare.comparators, strict=False):
        name = _bounded_len_name(
            left, operator, right, names=names, small_ints=small_ints, polarity=polarity
        ) or _bounded_len_name(
            right, _flip_operator(operator), left, names=names, small_ints=small_ints, polarity=polarity
        )
        if name is not None:
            found.add(name)
    return frozenset(found)


def _bounded_len_name(
    length_expr: ast.expr,
    operator: ast.cmpop,
    limit_expr: ast.expr,
    *,
    names: RuntimeNames,
    small_ints: Mapping[str, ModuleSmallInt],
    polarity: _BoundPolarity,
) -> str | None:
    name = _len_of_name(length_expr, names)
    limit = _small_int_value(limit_expr, names, small_ints)
    if name is not None and limit is not None and _proves_small_upper(operator, limit, polarity=polarity):
        return name
    return None


def _len_of_name(expr: ast.expr, names: RuntimeNames) -> str | None:
    match expr:
        case ast.Call(func=ast.Name(id="len") as callee, args=[ast.Name(id=name)], keywords=[]) if names.builtin(
            callee
        ):
            return name
        case _:
            return None


def _small_int_value(expr: ast.expr, names: RuntimeNames, small_ints: Mapping[str, ModuleSmallInt]) -> int | None:
    match expr:
        case ast.Constant(value=int() as number) if not isinstance(number, bool) and 0 <= number <= _SMALL_BOUND + 1:
            return number
        case ast.Name(id=name) if (entry := small_ints.get(name)) is not None and names.declarations(expr) == (
            entry.declaration,
        ):
            return entry.value
        case _:
            return None


def _proves_small_upper(operator: ast.cmpop, limit: int, *, polarity: _BoundPolarity) -> bool:
    if polarity is _BoundPolarity.POSITIVE:
        return (isinstance(operator, (ast.LtE, ast.Eq)) and limit <= _SMALL_BOUND) or (
            isinstance(operator, ast.Lt) and limit <= _SMALL_BOUND + 1
        )
    return (isinstance(operator, (ast.Gt, ast.NotEq)) and limit <= _SMALL_BOUND) or (
        isinstance(operator, ast.GtE) and limit <= _SMALL_BOUND + 1
    )


def _flip_operator(operator: ast.cmpop) -> ast.cmpop:
    match operator:
        case ast.Lt():
            return ast.Gt()
        case ast.LtE():
            return ast.GtE()
        case ast.Gt():
            return ast.Lt()
        case ast.GtE():
            return ast.LtE()
        case _:
            return operator
