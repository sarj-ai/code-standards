import ast
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from sarj_python_lint.rules._async_lifecycle import AsyncApiProof


_BUILTIN_SAFE_DECORATORS: Final = frozenset({"classmethod", "staticmethod"})
_OVERRIDE_DECORATORS: Final = frozenset({"typing.override", "typing_extensions.override"})
_BUILTIN_COLLECTION_TYPES: Final = frozenset({"dict", "frozenset", "list", "set"})
_BUILTIN_MAPPING_TYPES: Final = frozenset({"dict"})
_QUALIFIED_COLLECTION_TYPES: Final = frozenset(
    {
        "collections.abc.Collection",
        "collections.abc.Iterable",
        "collections.abc.Iterator",
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
        "collections.abc.MutableSequence",
        "collections.abc.MutableSet",
        "collections.abc.Sequence",
        "collections.abc.Set",
        "typing.AbstractSet",
        "typing.Collection",
        "typing.Dict",
        "typing.FrozenSet",
        "typing.Iterable",
        "typing.Iterator",
        "typing.List",
        "typing.Mapping",
        "typing.MutableMapping",
        "typing.MutableSequence",
        "typing.MutableSet",
        "typing.Sequence",
        "typing.Set",
    }
)
_QUALIFIED_MAPPING_TYPES: Final = frozenset(
    {
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
        "typing.Dict",
        "typing.Mapping",
        "typing.MutableMapping",
    }
)
_TUPLE_TYPES: Final = frozenset({"tuple", "typing.Tuple"})
_ANNOTATED_TYPES: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_MAPPING_VIEWS: Final = frozenset({"items", "keys", "values"})
_BOUNDING_KEYWORDS: Final = frozenset(
    {"batch_size", "count", "limit", "max_items", "max_results", "page_size", "size", "top_k"}
)
_BOUNDING_CALL_NAMES: Final = frozenset({"batched", "bounded", "islice"})
_LOGGER_NAMES: Final = frozenset({"log", "logger", "logging"})
_SEMAPHORE_TYPES: Final = frozenset({"asyncio.BoundedSemaphore", "asyncio.Semaphore"})
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_COMPOUND_BLOCKS: Final = (ast.If, ast.Try, ast.TryStar, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While)
_ORDER_COMPARE_OPS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)


class BroadFanout(NamedTuple):
    task: ast.Call
    is_task_group: bool


class _SemaphoreRef(NamedTuple):
    binding: ast.AST | None
    self_param: ast.arg | None
    attr: str | None


class _LocalDef(NamedTuple):
    statement: ast.stmt
    value: ast.expr
    annotation: ast.expr | None


class _LocalBindings(NamedTuple):
    defs: Mapping[str, _LocalDef]
    mutated: frozenset[str]


class _SimpleAssign(NamedTuple):
    target: ast.Name
    value: ast.expr
    annotation: ast.expr | None


class _SelfAttrAssign(NamedTuple):
    attr: str
    value: ast.expr


class _SourceTarget(NamedTuple):
    name: ast.Name
    is_mapping_view: bool


class _ScanFrame(NamedTuple):
    node: ast.AST
    in_logger: bool


class _Position(NamedTuple):
    line: int
    col: int


class _SourceCheck(NamedTuple):
    iter_expr: ast.expr
    origin: ast.stmt
    allow_attr_root: bool


class _FanoutContext(NamedTuple):
    function: ast.AsyncFunctionDef
    params: frozenset[ast.arg]
    receiver_param: ast.arg | None
    workers: Mapping[ast.AsyncFunctionDef, _SemaphoreRef]
    locals_map: Mapping[str, _LocalDef]
    mutated: frozenset[str]
    proof: AsyncApiProof


def broad_fanout_dispatches(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> list[BroadFanout]:
    if not _safe_decorators(function, proof):
        return []
    semaphores = _discover_semaphores(function, proof)
    if not semaphores:
        return []
    bindings = _local_definitions(function)
    workers = _discover_workers(function, semaphores, proof)
    if not workers:
        return []
    ctx = _FanoutContext(
        function=function,
        params=frozenset(_all_params(function)),
        receiver_param=_method_receiver_param(function, proof),
        workers=workers,
        locals_map=bindings.defs,
        mutated=bindings.mutated,
        proof=proof,
    )
    found: list[BroadFanout] = []
    _collect_dispatches(function.body, ctx, found)
    return found


def _safe_decorators(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> bool:
    for decorator in function.decorator_list:
        match decorator:
            case ast.Name(id=name) if name in _BUILTIN_SAFE_DECORATORS and _is_unshadowed_builtin(
                name, function, proof
            ):
                continue
            case ast.Name() | ast.Attribute() if _resolves_to_any(decorator, _OVERRIDE_DECORATORS, function, proof):
                continue
            case _:
                return False
    return True


def _discover_semaphores(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> list[_SemaphoreRef]:
    params = _all_params(function)
    semaphores = [
        _SemaphoreRef(binding=param, self_param=None, attr=None)
        for param in params
        if param.annotation is not None and _is_semaphore_annotation(param.annotation, function, proof)
    ]
    local_counts = _store_counts(function)
    for statement in _non_loop_statements(function.body):
        assigned = _simple_assign(statement)
        if (
            assigned is not None
            and isinstance(assigned.value, ast.Call)
            and local_counts.get(assigned.target.id, 0) == 1
            and _broad_semaphore_constructor(assigned.value, params, proof)
        ):
            semaphores.append(_SemaphoreRef(binding=assigned.target, self_param=None, attr=None))
    self_param = _instance_self_param(function, proof)
    if self_param is not None and isinstance((owner := proof.context.parents.get(function)), ast.ClassDef):
        semaphores.extend(
            _SemaphoreRef(binding=None, self_param=self_param, attr=attr)
            for attr in _class_semaphore_attrs(owner, proof)
        )
    return semaphores


def _is_semaphore_annotation(annotation: ast.expr, owner: ast.AST, proof: AsyncApiProof) -> bool:
    if (unwrapped := _unwrap_plain_annotated(annotation, owner, proof)) is None:
        return False
    return _resolves_to_any(unwrapped, _SEMAPHORE_TYPES, owner, proof)


def _broad_semaphore_constructor(call: ast.Call, params: Sequence[ast.arg], proof: AsyncApiProof) -> bool:
    if (
        call.keywords
        or len(call.args) > 1
        or not (proof.imported(call.func, "asyncio.Semaphore") or proof.imported(call.func, "asyncio.BoundedSemaphore"))
    ):
        return False
    if not call.args:
        return True
    match call.args[0]:
        case ast.Constant(value=value):
            return type(value) is int and value > 0
        case ast.Name(id=name) as size:
            if any(param.arg == name for param in params):
                return True
            if (assignment := proof.assignment(size, size)) is not None:
                return (
                    isinstance(assignment.value, ast.Constant)
                    and type(assignment.value.value) is int
                    and assignment.value.value > 0
                )
            return False
        case ast.Attribute() as size:
            root = _attribute_root_name(size)
            return root is not None and any(param.arg == root.id for param in params)
        case _:
            return False


def _instance_self_param(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> ast.arg | None:
    if not isinstance(proof.context.parents.get(function), ast.ClassDef) or any(
        isinstance(decorator, ast.Name) and decorator.id in _BUILTIN_SAFE_DECORATORS
        for decorator in function.decorator_list
    ):
        return None
    positional = [*function.args.posonlyargs, *function.args.args]
    return positional[0] if positional else None


def _method_receiver_param(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> ast.arg | None:
    if not isinstance(proof.context.parents.get(function), ast.ClassDef) or any(
        isinstance(decorator, ast.Name) and decorator.id == "staticmethod" for decorator in function.decorator_list
    ):
        return None
    positional = [*function.args.posonlyargs, *function.args.args]
    return positional[0] if positional else None


def _class_semaphore_attrs(owner: ast.ClassDef, proof: AsyncApiProof) -> list[str]:
    init_method = next(
        (node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "__init__"),
        None,
    )
    if init_method is None:
        return []
    positional = [*init_method.args.posonlyargs, *init_method.args.args]
    if not positional:
        return []
    init_params = _all_params(init_method)
    self_name = positional[0].arg
    candidates: set[str] = set()
    for statement in _non_loop_statements(init_method.body):
        assigned = _self_attr_assign(statement, self_name)
        if (
            assigned is not None
            and isinstance(assigned.value, ast.Call)
            and _broad_semaphore_constructor(assigned.value, init_params, proof)
        ):
            candidates.add(assigned.attr)
    if not candidates:
        return []
    return sorted(candidates - _reassigned_self_attrs(owner, init_method, candidates))


def _reassigned_self_attrs(owner: ast.ClassDef, init_method: ast.FunctionDef, candidates: Collection[str]) -> set[str]:
    reassigned: set[str] = set()
    init_counts: dict[str, int] = dict.fromkeys(candidates, 0)
    for node in owner.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        positional = [*node.args.posonlyargs, *node.args.args]
        if not positional:
            continue
        for attr in _written_self_attrs(node, positional[0].arg, candidates):
            if node is not init_method:
                reassigned.add(attr)
            else:
                init_counts[attr] += 1
                if init_counts[attr] > 1:
                    reassigned.add(attr)
    return reassigned


def _written_self_attrs(
    method: ast.FunctionDef | ast.AsyncFunctionDef, self_name: str, candidates: Collection[str]
) -> Iterator[str]:
    for child in _walk_without_nested(method):
        match child:
            case ast.Attribute(value=ast.Name(id=owner_name), attr=attr, ctx=(ast.Store() | ast.Del())) if (
                owner_name == self_name and attr in candidates
            ):
                yield attr
            case _:
                pass


def _discover_workers(
    function: ast.AsyncFunctionDef,
    semaphores: Sequence[_SemaphoreRef],
    proof: AsyncApiProof,
) -> dict[ast.AsyncFunctionDef, _SemaphoreRef]:
    workers: dict[ast.AsyncFunctionDef, _SemaphoreRef] = {}
    for statement in function.body:
        if (
            not isinstance(statement, ast.AsyncFunctionDef)
            or statement.decorator_list
            or statement.args.vararg is not None
            or statement.args.kwarg is not None
            or len(statement.args.posonlyargs) + len(statement.args.args) + len(statement.args.kwonlyargs) == 0
        ):
            continue
        matched = _worker_semaphore(statement, semaphores, proof)
        if matched is not None and not _outer_acquires_semaphore(function, statement, matched, proof):
            workers[statement] = matched
    return workers


def _worker_semaphore(
    worker: ast.AsyncFunctionDef, semaphores: Sequence[_SemaphoreRef], proof: AsyncApiProof
) -> _SemaphoreRef | None:
    for statement in _straight_worker_statements(worker.body):
        if not isinstance(statement, ast.AsyncWith):
            continue
        for item in statement.items:
            if item.optional_vars is not None:
                continue
            for sem in semaphores:
                if _matches_semaphore(item.context_expr, sem, proof):
                    return sem
    return None


def _straight_worker_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        yield statement
        match statement:
            case ast.Try(body=inner) | ast.TryStar(body=inner) | ast.With(body=inner) | ast.AsyncWith(body=inner):
                yield from _straight_worker_statements(inner)
            case _:
                pass


def _matches_semaphore(expr: ast.expr, sem: _SemaphoreRef, proof: AsyncApiProof) -> bool:
    if sem.binding is not None and isinstance(expr, ast.Name):
        return proof.provenance.binding(expr.id, expr) is sem.binding
    if (
        sem.self_param is not None
        and sem.attr is not None
        and isinstance(expr, ast.Attribute)
        and expr.attr == sem.attr
        and isinstance(expr.value, ast.Name)
    ):
        return proof.provenance.binding(expr.value.id, expr.value) is sem.self_param
    return False


def _outer_acquires_semaphore(
    function: ast.AsyncFunctionDef,
    worker: ast.AsyncFunctionDef,
    sem: _SemaphoreRef,
    proof: AsyncApiProof,
) -> bool:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if node is worker or isinstance(node, _NESTED_SCOPES):
            continue
        match node:
            case ast.AsyncWith(items=items) if any(_matches_semaphore(item.context_expr, sem, proof) for item in items):
                return True
            case ast.Call(func=ast.Attribute(value=receiver, attr="acquire")) if _matches_semaphore(
                receiver, sem, proof
            ):
                return True
            case _:
                pending.extend(children(node))
    return False


def _collect_dispatches(body: Sequence[ast.stmt], ctx: _FanoutContext, found: list[BroadFanout]) -> None:
    for statement in body:
        match statement:
            case ast.For() | ast.AsyncFor() | ast.While() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                continue
            case ast.AsyncWith() as group_block if _is_task_group(group_block, ctx.proof):
                if (task := _broad_task_group(group_block, ctx)) is not None:
                    found.append(BroadFanout(task=task, is_task_group=True))
                continue
            case (
                ast.Return(value=ast.Await(value=ast.Call() as gather))
                | ast.Expr(value=ast.Await(value=ast.Call() as gather))
                | ast.Assign(value=ast.Await(value=ast.Call() as gather))
                | ast.AnnAssign(value=ast.Await(value=ast.Call() as gather))
            ):
                if (task := _broad_gather(gather, statement, ctx)) is not None:
                    found.append(BroadFanout(task=task, is_task_group=False))
                continue
            case (
                ast.Try(body=inner, orelse=orelse)
                | ast.TryStar(body=inner, orelse=orelse)
                | ast.If(body=inner, orelse=orelse)
            ):
                _collect_dispatches(inner, ctx, found)
                _collect_dispatches(orelse, ctx, found)
            case ast.With(body=inner) | ast.AsyncWith(body=inner):
                _collect_dispatches(inner, ctx, found)
            case _:
                pass


def _broad_gather(gather: ast.Call, statement: ast.stmt, ctx: _FanoutContext) -> ast.Call | None:
    if (
        not ctx.proof.imported(gather.func, "asyncio.gather")
        or len(gather.keywords) > 1
        or not all(
            keyword.arg == "return_exceptions"
            and isinstance(keyword.value, ast.Constant)
            and type(keyword.value.value) is bool
            for keyword in gather.keywords
        )
    ):
        return None
    for arg in gather.args:
        if not isinstance(arg, ast.Starred) or not isinstance(arg.value, (ast.GeneratorExp, ast.ListComp)):
            continue
        if (task := _broad_gather_comp(arg.value, statement, ctx)) is not None:
            return task
    return None


def _broad_gather_comp(
    comp: ast.GeneratorExp | ast.ListComp, statement: ast.stmt, ctx: _FanoutContext
) -> ast.Call | None:
    if _contains_await(comp) or any(gen.is_async for gen in comp.generators):
        return None
    match comp.elt:
        case ast.Call(func=ast.Name() as coroutine) as task if _is_worker_call(coroutine, task, statement, ctx):
            worker_call = task
        case ast.Call(args=[ast.Call(func=ast.Name() as coroutine) as inner], keywords=[]) as task if (
            ctx.proof.imported(task.func, "asyncio.create_task") and _is_worker_call(coroutine, inner, statement, ctx)
        ):
            worker_call = inner
        case _:
            return None
    unbounded_targets = _unbounded_generator_targets(comp.generators, statement, ctx)
    if not unbounded_targets:
        return None
    return task if _call_uses_any_target(worker_call, unbounded_targets) else None


def _is_task_group(group_block: ast.AsyncWith, proof: AsyncApiProof) -> bool:
    match group_block.items:
        case [
            ast.withitem(
                context_expr=ast.Call(args=[], keywords=[]) as group_call,
                optional_vars=ast.Name(),
            )
        ]:
            return proof.imported(group_call.func, "asyncio.TaskGroup")
        case _:
            return False


def _broad_task_group(group_block: ast.AsyncWith, ctx: _FanoutContext) -> ast.Call | None:
    group_binding = group_block.items[0].optional_vars
    if not isinstance(group_binding, ast.Name):
        return None
    for statement in group_block.body:
        match statement:
            case ast.For(target=target, iter=iter_expr, body=loop_body, orelse=[]):
                if (
                    _contains_await(statement)
                    or _contains_break(loop_body)
                    or not _is_unbounded_source(iter_expr, statement, ctx, seen=frozenset())
                ):
                    continue
                if (
                    task := _task_from_loop_body(loop_body, group_binding, statement, _target_names(target), ctx)
                ) is not None:
                    return task
            case (
                ast.Assign(value=(ast.ListComp() | ast.SetComp() | ast.DictComp()) as comp)
                | ast.AnnAssign(value=(ast.ListComp() | ast.SetComp() | ast.DictComp()) as comp)
                | ast.Expr(value=(ast.ListComp() | ast.SetComp() | ast.DictComp()) as comp)
            ):
                if (task := _task_from_group_comp(comp, group_binding, statement, ctx)) is not None:
                    return task
            case _:
                pass
    return None


def _task_from_loop_body(
    body: Sequence[ast.stmt],
    group_binding: ast.Name,
    origin: ast.stmt,
    targets: frozenset[str],
    ctx: _FanoutContext,
) -> ast.Call | None:
    match body:
        case [
            ast.Expr(value=ast.Call() as call)
            | ast.Assign(value=ast.Call() as call)
            | ast.AnnAssign(value=ast.Call() as call)
        ]:
            return _extract_group_task(call, group_binding, origin, targets, ctx)
        case [ast.If(test=test, body=inner, orelse=[])] if not _has_bound_check(test):
            return _task_from_loop_body(inner, group_binding, origin, targets, ctx)
        case _:
            return None


def _has_bound_check(test: ast.expr) -> bool:
    pending: list[ast.AST] = [test]
    while pending:
        node = pending.pop()
        match node:
            case ast.Call(func=ast.Name(id="len")):
                return True
            case ast.Compare(ops=ops) if any(isinstance(op, _ORDER_COMPARE_OPS) for op in ops):
                return True
            case _:
                pending.extend(children(node))
    return False


def _extract_group_task(
    call: ast.Call,
    group_binding: ast.Name,
    origin: ast.stmt,
    targets: frozenset[str],
    ctx: _FanoutContext,
) -> ast.Call | None:
    if _is_group_create_task(call, group_binding, origin, targets, ctx):
        return call
    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "append"
        and len(call.args) == 1
        and isinstance(call.args[0], ast.Call)
        and _is_group_create_task(call.args[0], group_binding, origin, targets, ctx)
    ):
        return call.args[0]
    return None


def _task_from_group_comp(
    comp: ast.ListComp | ast.SetComp | ast.DictComp,
    group_binding: ast.Name,
    origin: ast.stmt,
    ctx: _FanoutContext,
) -> ast.Call | None:
    if _contains_await(comp) or any(gen.is_async for gen in comp.generators):
        return None
    elt = comp.value if isinstance(comp, ast.DictComp) else comp.elt
    if not isinstance(elt, ast.Call):
        return None
    unbounded_targets = _unbounded_generator_targets(comp.generators, origin, ctx)
    if not unbounded_targets:
        return None
    return elt if _is_group_create_task(elt, group_binding, origin, unbounded_targets, ctx) else None


def _is_group_create_task(
    call: ast.Call,
    group_binding: ast.Name,
    origin: ast.stmt,
    targets: frozenset[str],
    ctx: _FanoutContext,
) -> bool:
    match call:
        case ast.Call(
            func=ast.Attribute(value=ast.Name() as receiver, attr="create_task"),
            args=[ast.Call(func=ast.Name() as coroutine) as worker_call],
        ):
            return (
                ctx.proof.provenance.binding(receiver.id, receiver) is group_binding
                and _is_worker_call(coroutine, worker_call, origin, ctx)
                and _call_uses_any_target(worker_call, targets)
            )
        case _:
            return False


def _is_worker_call(coroutine: ast.Name, call: ast.Call, origin: ast.stmt, ctx: _FanoutContext) -> bool:
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):
        return False
    target_fn = ctx.proof.provenance.async_function(coroutine, coroutine)
    return target_fn is not None and target_fn in ctx.workers and target_fn.lineno < origin.lineno


def _call_uses_any_target(call: ast.Call, targets: frozenset[str]) -> bool:
    values = [*call.args, *(kw.value for kw in call.keywords)]
    if not values or not all(isinstance(v, (ast.Name, ast.Attribute, ast.Constant)) for v in values):
        return False
    return any(isinstance(v, ast.Name) and v.id in targets for v in values)


def _unbounded_generator_targets(
    generators: Sequence[ast.comprehension], origin: ast.stmt, ctx: _FanoutContext
) -> frozenset[str]:
    if any(_is_empty_iterable(gen.iter) for gen in generators):
        return frozenset()
    names: set[str] = set()
    shadowed: set[str] = set()
    for gen in generators:
        if _is_unbounded_source(gen.iter, origin, ctx, seen=frozenset(shadowed)):
            names.update(_target_names(gen.target))
        shadowed.update(_target_names(gen.target))
    return frozenset(names)


def _is_unbounded_source(iter_expr: ast.expr, origin: ast.stmt, ctx: _FanoutContext, *, seen: frozenset[str]) -> bool:
    visited: set[str] = set(seen)
    pending: list[_SourceCheck] = [_SourceCheck(iter_expr=iter_expr, origin=origin, allow_attr_root=False)]
    while pending:
        item = pending.pop()
        if item.allow_attr_root and _is_uncapped_attr_source(item.iter_expr, item.origin, ctx, visited):
            return True
        source = _unwrap_source_name(item.iter_expr)
        if source is None or source.name.id in ctx.mutated or source.name.id in visited:
            continue
        if _check_source_target(source, item.origin, ctx, visited, pending):
            return True
    return False


def _check_source_target(
    source: _SourceTarget,
    origin: ast.stmt,
    ctx: _FanoutContext,
    visited: set[str],
    pending: list[_SourceCheck],
) -> bool:
    binding = ctx.proof.provenance.binding(source.name.id, source.name)
    if isinstance(binding, ast.arg):
        return (
            binding in ctx.params
            and _is_unbounded_annotation(
                binding.annotation, ctx.function, ctx.proof, is_mapping_view=source.is_mapping_view
            )
            and _is_locally_uncapped(source.name.id, ctx.function, origin, def_stmt=None)
        )
    visited.add(source.name.id)
    local_def = ctx.locals_map.get(source.name.id)
    if (
        local_def is None
        or _stmt_start(local_def.statement) >= _stmt_start(origin)
        or (
            local_def.annotation is not None
            and not _is_unbounded_annotation(
                local_def.annotation, ctx.function, ctx.proof, is_mapping_view=source.is_mapping_view
            )
        )
        or not _is_locally_uncapped(source.name.id, ctx.function, origin, def_stmt=local_def.statement)
    ):
        return False
    match local_def.value:
        case ast.Await(value=ast.Call() as call):
            return _is_unbounded_await_call(call, ctx.proof)
        case ast.ListComp() | ast.SetComp() | ast.DictComp() as comp:
            _enqueue_comp_sources(comp, local_def.statement, pending, is_mapping_view=source.is_mapping_view)
            return False
        case _:
            return False


def _is_uncapped_attr_source(
    iter_expr: ast.expr, origin: ast.stmt, ctx: _FanoutContext, visited: Collection[str]
) -> bool:
    match iter_expr:
        case ast.Attribute(value=ast.Name() as root, attr=attr) if (
            root.id not in ctx.mutated and root.id not in visited
        ):
            binding = ctx.proof.provenance.binding(root.id, root)
            return (
                isinstance(binding, ast.arg)
                and binding in ctx.params
                and binding is not ctx.receiver_param
                and _is_locally_uncapped(root.id, ctx.function, origin, def_stmt=None, attr=attr)
            )
        case _:
            return False


def _enqueue_comp_sources(
    comp: ast.ListComp | ast.SetComp | ast.DictComp,
    origin: ast.stmt,
    pending: list[_SourceCheck],
    *,
    is_mapping_view: bool,
) -> None:
    if (
        (is_mapping_view and not isinstance(comp, ast.DictComp))
        or any(gen.is_async for gen in comp.generators)
        or _comp_has_enumerate_cap(comp)
    ):
        return
    shadowed: set[str] = set()
    for gen in comp.generators:
        if not (isinstance(gen.iter, ast.Name) and gen.iter.id in shadowed):
            pending.append(_SourceCheck(iter_expr=gen.iter, origin=origin, allow_attr_root=True))
        shadowed.update(_target_names(gen.target))


def _unwrap_source_name(expr: ast.expr) -> _SourceTarget | None:
    match expr:
        case ast.Name() as name:
            return _SourceTarget(name=name, is_mapping_view=False)
        case ast.Call(func=ast.Attribute(value=ast.Name() as receiver, attr=method), args=[], keywords=[]) if (
            method in _MAPPING_VIEWS
        ):
            return _SourceTarget(name=receiver, is_mapping_view=True)
        case _:
            return None


def _is_unbounded_annotation(
    annotation: ast.expr | None,
    owner: ast.AsyncFunctionDef,
    proof: AsyncApiProof,
    *,
    is_mapping_view: bool,
) -> bool:
    if annotation is None or (unwrapped := _unwrap_plain_annotated(annotation, owner, proof)) is None:
        return False
    if isinstance(unwrapped, ast.Subscript):
        base = unwrapped.value
        if _resolves_to_any(base, _TUPLE_TYPES, owner, proof):
            if is_mapping_view or not isinstance(unwrapped.slice, ast.Tuple):
                return False
            match unwrapped.slice.elts:
                case [_, ast.Constant(value=second)] if second is Ellipsis:
                    return True
                case _:
                    return False
        target = base
    else:
        target = unwrapped
    if is_mapping_view:
        return _resolves_to_any(target, _BUILTIN_MAPPING_TYPES | _QUALIFIED_MAPPING_TYPES, owner, proof)
    return _resolves_to_any(target, _BUILTIN_COLLECTION_TYPES | _QUALIFIED_COLLECTION_TYPES, owner, proof)


def _unwrap_plain_annotated(annotation: ast.expr, owner: ast.AST, proof: AsyncApiProof) -> ast.expr | None:
    current = annotation
    while (
        isinstance(current, ast.Subscript)
        and _resolves_to_any(current.value, _ANNOTATED_TYPES, owner, proof)
        and isinstance(current.slice, ast.Tuple)
        and current.slice.elts
    ):
        if any(not isinstance(meta, ast.Constant) or type(meta.value) is not str for meta in current.slice.elts[1:]):
            return None
        current = current.slice.elts[0]
    return current


def _is_unshadowed_builtin(name: str, owner: ast.AST, proof: AsyncApiProof) -> bool:
    if (
        proof.provenance.binding(name, owner) is not None
        or name in proof.provenance.mutated
        or name in proof.provenance.external_bindings
    ):
        return False
    return not any(name in scope_bindings for scope_bindings in proof.provenance.bindings.values())


def _resolves_to_any(expr: ast.expr, allowed: frozenset[str], owner: ast.AST, proof: AsyncApiProof) -> bool:
    if isinstance(expr, ast.Name):
        if (binding := proof.provenance.binding(expr.id, owner)) is None:
            return expr.id in allowed and _is_unshadowed_builtin(expr.id, owner, proof)
        return (
            isinstance(binding, ast.alias)
            and import_name_for_binding(expr, binding, proof.context.parents.get(binding)) in allowed
        )
    if (root := _attribute_root_name(expr)) is None:
        return False
    binding = proof.provenance.binding(root.id, owner)
    return (
        isinstance(binding, ast.alias)
        and import_name_for_binding(expr, binding, proof.context.parents.get(binding)) in allowed
    )


def _is_unbounded_await_call(call: ast.Call, proof: AsyncApiProof) -> bool:
    current = call
    while (
        (proof.imported(current.func, "asyncio.wait_for") or proof.imported(current.func, "asyncio.shield"))
        and current.args
        and isinstance(current.args[0], ast.Call)
    ):
        current = current.args[0]
    if any(kw.arg in _BOUNDING_KEYWORDS for kw in current.keywords) or (
        proof.imported(current.func, "asyncio.gather") and not any(isinstance(arg, ast.Starred) for arg in current.args)
    ):
        return False
    match current.func:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name not in _BOUNDING_CALL_NAMES
        case _:
            return True


def _comp_has_enumerate_cap(comp: ast.ListComp | ast.SetComp | ast.DictComp) -> bool:
    return any(
        isinstance(gen.iter, ast.Call) and isinstance(gen.iter.func, ast.Name) and gen.iter.func.id == "enumerate"
        for gen in comp.generators
    )


def _is_locally_uncapped(
    name: str,
    function: ast.AsyncFunctionDef,
    dispatch: ast.stmt,
    *,
    def_stmt: ast.stmt | None,
    attr: str | None = None,
) -> bool:
    start = _stmt_end(def_stmt) if def_stmt is not None else _Position(0, 0)
    end = _stmt_start(dispatch)
    pending: list[_ScanFrame] = [_ScanFrame(stmt, in_logger=False) for stmt in function.body]
    while pending:
        frame = pending.pop()
        node = frame.node
        if (
            isinstance(node, _NESTED_SCOPES)
            or node is dispatch
            or node is def_stmt
            or _outside_window(node, start, end)
        ):
            continue
        if _is_capping_use(node, name, in_logger=frame.in_logger, attr=attr):
            return False
        next_in_logger = frame.in_logger or (isinstance(node, ast.Call) and _is_logger_call(node))
        pending.extend(_ScanFrame(child, next_in_logger) for child in children(node))
    return True


def _stmt_start(statement: ast.stmt) -> _Position:
    return _Position(statement.lineno, statement.col_offset)


def _stmt_end(statement: ast.stmt) -> _Position:
    return _Position(
        statement.end_lineno if statement.end_lineno is not None else statement.lineno,
        statement.end_col_offset if statement.end_col_offset is not None else statement.col_offset,
    )


def _outside_window(node: ast.AST, start: _Position, end: _Position) -> bool:
    if isinstance(node, _COMPOUND_BLOCKS) or not isinstance(node, (ast.stmt, ast.expr)):
        return False
    pos = _Position(node.lineno, node.col_offset)
    return pos < start or pos >= end


def _is_capping_use(node: ast.AST, name: str, *, in_logger: bool, attr: str | None) -> bool:
    match node:
        case ast.Subscript(value=target, slice=ast.Slice()) if _matches_target(target, name, attr):
            return True
        case ast.Attribute(value=ast.Name(id=owner), attr=field, ctx=(ast.Store() | ast.Del())) if (
            attr is not None and owner == name and field == attr
        ):
            return True
        case ast.Call() if not in_logger and not _is_logger_call(node) and _call_takes_target(node, name, attr):
            return True
        case _:
            return False


def _matches_target(expr: ast.expr, name: str, attr: str | None) -> bool:
    match expr:
        case ast.Name(id=target):
            return target == name
        case ast.Attribute(value=ast.Name(id=owner), attr=field) if attr is not None:
            return owner == name and field == attr
        case _:
            return False


def _is_logger_call(call: ast.Call) -> bool:
    root = _attribute_root_name(call.func) if isinstance(call.func, ast.Attribute) else None
    return root is not None and root.id in _LOGGER_NAMES


def _call_takes_target(call: ast.Call, name: str, attr: str | None) -> bool:
    match call.func:
        case ast.Name(id="bool"):
            return False
        case ast.Attribute(value=receiver, attr=method) if (
            _matches_target(receiver, name, attr) and method not in _MAPPING_VIEWS
        ):
            return True
        case _:
            pass
    for arg in call.args:
        actual = arg.value if isinstance(arg, ast.Starred) else arg
        if _matches_target(actual, name, attr):
            return True
    return any(_matches_target(kw.value, name, attr) for kw in call.keywords)


def _local_definitions(function: ast.AsyncFunctionDef) -> _LocalBindings:
    counts = _store_counts(function)
    for param in _all_params(function):
        counts[param.arg] = counts.get(param.arg, 0) + 1
    mutated = frozenset(name for name, count in counts.items() if count > 1)
    defs: dict[str, _LocalDef] = {}
    for statement in _non_loop_statements(function.body):
        assigned = _simple_assign(statement)
        if assigned is not None and assigned.target.id not in mutated:
            defs[assigned.target.id] = _LocalDef(
                statement=statement, value=assigned.value, annotation=assigned.annotation
            )
    return _LocalBindings(defs=defs, mutated=mutated)


def _store_counts(function: ast.AsyncFunctionDef) -> dict[str, int]:
    counts: dict[str, int] = {}
    for node in _walk_without_nested(function):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            counts[node.id] = counts.get(node.id, 0) + 1
    return counts


def _walk_without_nested(root: ast.AST) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(children(root))
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        yield node
        pending.extend(children(node))


def _non_loop_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        yield statement
        match statement:
            case ast.Try(body=inner, orelse=orelse) | ast.TryStar(body=inner, orelse=orelse):
                yield from _non_loop_statements(inner)
                yield from _non_loop_statements(orelse)
            case ast.With(body=inner) | ast.AsyncWith(body=inner):
                yield from _non_loop_statements(inner)
            case _:
                pass


def _simple_assign(statement: ast.stmt) -> _SimpleAssign | None:
    match statement:
        case ast.Assign(targets=[ast.Name() as target], value=value):
            return _SimpleAssign(target=target, value=value, annotation=None)
        case ast.AnnAssign(target=ast.Name() as target, annotation=annotation, simple=1, value=value) if (
            value is not None
        ):
            return _SimpleAssign(target=target, value=value, annotation=annotation)
        case _:
            return None


def _self_attr_assign(statement: ast.stmt, self_name: str) -> _SelfAttrAssign | None:
    match statement:
        case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=owner), attr=attr)], value=value) if (
            owner == self_name
        ):
            return _SelfAttrAssign(attr=attr, value=value)
        case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=owner), attr=attr), value=value) if (
            owner == self_name and value is not None
        ):
            return _SelfAttrAssign(attr=attr, value=value)
        case _:
            return None


def _all_params(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[ast.arg, ...]:
    return (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)


def _attribute_root_name(expr: ast.expr) -> ast.Name | None:
    current = expr
    while isinstance(current, ast.Attribute):
        current = current.value
    return current if isinstance(current, ast.Name) else None


def _target_names(target: ast.expr) -> frozenset[str]:
    names: set[str] = set()
    pending: list[ast.AST] = [target]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Name):
            names.add(node.id)
        else:
            pending.extend(children(node))
    return frozenset(names)


def _contains_await(root: ast.AST) -> bool:
    pending: list[ast.AST] = [root]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Await):
            return True
        if isinstance(node, _NESTED_SCOPES):
            continue
        pending.extend(children(node))
    return False


def _contains_break(statements: Sequence[ast.stmt]) -> bool:
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Break):
            return True
        if isinstance(node, (*_NESTED_SCOPES, ast.For, ast.AsyncFor, ast.While)):
            continue
        pending.extend(children(node))
    return False


def _is_empty_iterable(expr: ast.expr) -> bool:
    match expr:
        case (
            ast.Tuple(elts=[])
            | ast.List(elts=[])
            | ast.Set(elts=[])
            | ast.Call(func=ast.Name(id="range"), args=[ast.Constant(value=0)], keywords=[])
        ):
            return True
        case _:
            return False
