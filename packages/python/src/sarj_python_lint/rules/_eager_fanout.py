import ast
from enum import Enum, auto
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
_CREATE_TASK_KEYWORDS: Final = frozenset({"context", "eager_start", "name"})
_ENUMERATE_MAX_ARGS: Final = 2
_MAP_MIN_ARGS: Final = 2
_MIN_SIBLING_PARAMS: Final = 2
_STARMAP_ARGS: Final = 2
_COMPREHENSION_NODES: Final = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_ORDER_COMPARE_OPS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_TASK_AWAIT_APIS: Final = ("asyncio.wait", "asyncio.gather", "asyncio.as_completed")


class BroadFanoutKind(Enum):
    GATHER = auto()
    MAPPER = auto()
    TASK_GROUP = auto()
    TASK_COLLECTION = auto()


class _CollectionAwaitShape(Enum):
    DIRECT = auto()
    DICT_VALUES = auto()
    DICT_KEYS = auto()


class BroadFanout(NamedTuple):
    task: ast.Call
    kind: BroadFanoutKind


class _SiblingCandidate(NamedTuple):
    method: ast.AsyncFunctionDef
    self_param: ast.arg


class _ClassFanoutInfo(NamedTuple):
    sem_attrs: tuple[str, ...]
    sibling_workers: Mapping[str, str]


type ClassFanoutCache = dict[ast.ClassDef, _ClassFanoutInfo]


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


class _Position(NamedTuple):
    line: int
    col: int


class _SourceTarget(NamedTuple):
    name: ast.Name
    is_mapping_view: bool


class _ScanFrame(NamedTuple):
    node: ast.AST
    in_logger: bool


class _CappingSite(NamedTuple):
    pos: _Position
    node: ast.AST


class _CappingKey(NamedTuple):
    name: str
    attr: str | None


class _SourceCheck(NamedTuple):
    iter_expr: ast.expr
    origin: ast.stmt
    allow_attr_root: bool


class _LoopTaskEntry(NamedTuple):
    container: str
    task: ast.Call
    is_dict: bool


class FanoutContext(NamedTuple):
    function: ast.AsyncFunctionDef
    params: frozenset[ast.arg]
    receiver_param: ast.arg | None
    workers: Mapping[ast.AsyncFunctionDef, _SemaphoreRef]
    sibling_workers: Mapping[str, _SemaphoreRef]
    locals_map: Mapping[str, _LocalDef]
    mutated: frozenset[str]
    proof: AsyncApiProof
    capping_index: Mapping[_CappingKey, tuple[_CappingSite, ...]]


def build_source_context(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> FanoutContext:
    bindings = _local_definitions(function)
    return FanoutContext(
        function=function,
        params=frozenset(all_params(function)),
        receiver_param=_method_receiver_param(function, proof),
        workers={},
        sibling_workers={},
        locals_map=bindings.defs,
        mutated=bindings.mutated,
        proof=proof,
        capping_index=_build_capping_index(function),
    )


def broad_fanout_dispatches(
    function: ast.AsyncFunctionDef,
    proof: AsyncApiProof,
    *,
    class_cache: ClassFanoutCache | None = None,
) -> list[BroadFanout]:
    if not _safe_decorators(function, proof):
        return []
    cache = class_cache if class_cache is not None else {}
    semaphores = _discover_semaphores(function, proof, cache)
    if not semaphores:
        return []
    bindings = _local_definitions(function)
    workers = _discover_workers(function, semaphores, proof)
    sibling_workers = _discover_sibling_workers(function, semaphores, bindings.mutated, proof, cache)
    if not workers and not sibling_workers:
        return []
    ctx = FanoutContext(
        function=function,
        params=frozenset(all_params(function)),
        receiver_param=_method_receiver_param(function, proof),
        workers=workers,
        sibling_workers=sibling_workers,
        locals_map=bindings.defs,
        mutated=bindings.mutated,
        proof=proof,
        capping_index=_build_capping_index(function),
    )
    found: list[BroadFanout] = []
    _collect_dispatches(function.body, ctx, found)
    return found


def _safe_decorators(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> bool:
    for decorator in function.decorator_list:
        match decorator:
            case ast.Name(id=name) if name in _BUILTIN_SAFE_DECORATORS and is_unshadowed_builtin(name, function, proof):
                continue
            case ast.Name() | ast.Attribute() if resolves_to_any(decorator, _OVERRIDE_DECORATORS, function, proof):
                continue
            case _:
                return False
    return True


def _discover_semaphores(
    function: ast.AsyncFunctionDef, proof: AsyncApiProof, class_cache: ClassFanoutCache
) -> list[_SemaphoreRef]:
    params = all_params(function)
    semaphores = [
        _SemaphoreRef(binding=param, self_param=None, attr=None)
        for param in params
        if param.annotation is not None and _is_semaphore_annotation(param.annotation, function, proof)
    ]
    local_counts = _store_counts(function)
    for statement in non_loop_statements(function.body):
        assigned = simple_assign(statement)
        if (
            assigned is not None
            and isinstance(assigned.value, ast.Call)
            and local_counts.get(assigned.target.id, 0) == 1
            and _broad_semaphore_constructor(assigned.value, params, proof)
        ):
            semaphores.append(_SemaphoreRef(binding=assigned.target, self_param=None, attr=None))
    self_param = _instance_self_param(function, proof)
    if self_param is not None and isinstance((owner := proof.context.parents.get(function)), ast.ClassDef):
        class_info = _class_fanout_info(owner, proof, class_cache)
        semaphores.extend(
            _SemaphoreRef(binding=None, self_param=self_param, attr=attr) for attr in class_info.sem_attrs
        )
    return semaphores


def _is_semaphore_annotation(annotation: ast.expr, owner: ast.AST, proof: AsyncApiProof) -> bool:
    if (unwrapped := unwrap_plain_annotated(annotation, owner, proof)) is None:
        return False
    return resolves_to_any(unwrapped, _SEMAPHORE_TYPES, owner, proof)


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


def _class_fanout_info(owner: ast.ClassDef, proof: AsyncApiProof, class_cache: ClassFanoutCache) -> _ClassFanoutInfo:
    if (cached := class_cache.get(owner)) is not None:
        return cached
    init_method = next(
        (node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "__init__"),
        None,
    )
    sem_candidates = _init_semaphore_candidates(init_method, proof)
    if not sem_candidates:
        info = _ClassFanoutInfo(sem_attrs=(), sibling_workers={})
        class_cache[owner] = info
        return info
    candidate_methods = _collect_sibling_candidates(owner, _class_body_name_counts(owner), proof)
    sem_attrs = tuple(sorted(sem_candidates - _reassigned_self_attrs(owner, init_method, sem_candidates)))
    if not sem_attrs:
        info = _ClassFanoutInfo(sem_attrs=(), sibling_workers={})
        class_cache[owner] = info
        return info
    self_written_methods = _any_written_self_attrs(owner, {entry.method.name for entry in candidate_methods})
    stable_candidates = [entry for entry in candidate_methods if entry.method.name not in self_written_methods]
    sibling_workers = _resolve_class_sibling_workers(stable_candidates, frozenset(sem_attrs), proof)
    info = _ClassFanoutInfo(sem_attrs=sem_attrs, sibling_workers=sibling_workers)
    class_cache[owner] = info
    return info


def _init_semaphore_candidates(init_method: ast.FunctionDef | None, proof: AsyncApiProof) -> set[str]:
    if init_method is None:
        return set()
    positional = [*init_method.args.posonlyargs, *init_method.args.args]
    if not positional:
        return set()
    init_params = all_params(init_method)
    self_name = positional[0].arg
    candidates: set[str] = set()
    for statement in non_loop_statements(init_method.body):
        assigned = _self_attr_assign(statement, self_name)
        if (
            assigned is not None
            and isinstance(assigned.value, ast.Call)
            and _broad_semaphore_constructor(assigned.value, init_params, proof)
        ):
            candidates.add(assigned.attr)
    return candidates


def _class_body_name_counts(owner: ast.ClassDef) -> dict[str, int]:
    counts: dict[str, int] = {}
    for node in owner.body:
        match node:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                counts[name] = counts.get(name, 0) + 1
            case ast.Assign(targets=targets):
                for target in targets:
                    for name in target_names(target):
                        counts[name] = counts.get(name, 0) + 1
            case ast.AnnAssign(target=ast.Name(id=name)):
                counts[name] = counts.get(name, 0) + 1
            case ast.Delete(targets=targets):
                for target in targets:
                    for name in target_names(target):
                        counts[name] = counts.get(name, 0) + 1
            case _:
                pass
    return counts


def _collect_sibling_candidates(
    owner: ast.ClassDef, body_name_counts: Mapping[str, int], proof: AsyncApiProof
) -> list[_SiblingCandidate]:
    candidates: list[_SiblingCandidate] = []
    for node in owner.body:
        if (
            not isinstance(node, ast.AsyncFunctionDef)
            or body_name_counts.get(node.name, 0) != 1
            or not _eligible_sibling_worker(node, proof)
        ):
            continue
        positional = [*node.args.posonlyargs, *node.args.args]
        candidates.append(_SiblingCandidate(method=node, self_param=positional[0]))
    return candidates


def _any_written_self_attrs(owner: ast.ClassDef, names: Collection[str]) -> set[str]:
    if not names:
        return set()
    written: set[str] = set()
    for node in owner.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        positional = [*node.args.posonlyargs, *node.args.args]
        if positional:
            written.update(_written_self_attrs(node, positional[0].arg, names))
    return written


def _resolve_class_sibling_workers(
    candidates: Sequence[_SiblingCandidate], sem_attrs: frozenset[str], proof: AsyncApiProof
) -> dict[str, str]:
    direct: dict[str, str] = {}
    for entry in candidates:
        method_sems = [_SemaphoreRef(binding=None, self_param=entry.self_param, attr=attr) for attr in sem_attrs]
        matched = _worker_semaphore(entry.method, method_sems, proof)
        if matched is not None and matched.attr is not None:
            direct[entry.method.name] = matched.attr
    if not direct:
        return {}
    siblings: dict[str, str] = dict(direct)
    for entry in candidates:
        if entry.method.name in siblings:
            continue
        forwarded = _forwarded_sibling_semaphore(entry.method, entry.self_param, direct, sem_attrs, proof)
        if forwarded is not None:
            siblings[entry.method.name] = forwarded
    return siblings


def _reassigned_self_attrs(
    owner: ast.ClassDef, init_method: ast.FunctionDef | None, candidates: Collection[str]
) -> set[str]:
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
    for child in walk_without_nested(method):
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


def _discover_sibling_workers(
    function: ast.AsyncFunctionDef,
    semaphores: Sequence[_SemaphoreRef],
    mutated: frozenset[str],
    proof: AsyncApiProof,
    class_cache: ClassFanoutCache,
) -> dict[str, _SemaphoreRef]:
    self_param = _instance_self_param(function, proof)
    owner = proof.context.parents.get(function)
    if self_param is None or self_param.arg in mutated or not isinstance(owner, ast.ClassDef):
        return {}
    class_sems = {sem.attr: sem for sem in semaphores if sem.self_param is self_param and sem.attr is not None}
    if not class_sems:
        return {}
    info = _class_fanout_info(owner, proof, class_cache)
    if not info.sibling_workers:
        return {}
    acquired_attrs = _acquired_self_sem_attrs(function, self_param, frozenset(class_sems), proof)
    return {
        name: class_sems[attr]
        for name, attr in info.sibling_workers.items()
        if name != function.name and attr in class_sems and attr not in acquired_attrs
    }


def _eligible_sibling_worker(method: ast.AsyncFunctionDef, proof: AsyncApiProof) -> bool:
    if method.args.vararg is not None or method.args.kwarg is not None:
        return False
    for decorator in method.decorator_list:
        if not (
            isinstance(decorator, (ast.Name, ast.Attribute))
            and resolves_to_any(decorator, _OVERRIDE_DECORATORS, method, proof)
        ):
            return False
    positional = [*method.args.posonlyargs, *method.args.args]
    if not positional or len(positional) + len(method.args.kwonlyargs) < _MIN_SIBLING_PARAMS:
        return False
    body = method.body[1:] if ast.get_docstring(method, clean=False) is not None else method.body
    match body:
        case [] | [ast.Pass()]:
            return False
        case [ast.Expr(value=ast.Constant(value=value))] if value is Ellipsis:
            return False
        case _:
            return True


def _forwarded_sibling_semaphore(
    method: ast.AsyncFunctionDef,
    method_self: ast.arg,
    direct: Mapping[str, str],
    sem_attrs: frozenset[str],
    proof: AsyncApiProof,
) -> str | None:
    if _acquired_self_sem_attrs(method, method_self, sem_attrs, proof):
        return None
    for statement in _branching_non_loop_statements(method.body):
        for node in expr_walk_without_nested(statement):
            match node:
                case ast.Call(func=ast.Attribute(value=ast.Name() as receiver, attr=attr)) if (
                    attr in direct and proof.provenance.binding(receiver.id, receiver) is method_self
                ):
                    return direct[attr]
                case _:
                    pass
    return None


def _acquired_self_sem_attrs(
    function: ast.AsyncFunctionDef,
    self_param: ast.arg,
    sem_attrs: frozenset[str],
    proof: AsyncApiProof,
) -> set[str]:
    acquired: set[str] = set()
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        match node:
            case ast.AsyncWith(items=items):
                for item in items:
                    if (attr := _matching_self_sem_attr(item.context_expr, self_param, sem_attrs, proof)) is not None:
                        acquired.add(attr)
                pending.extend(children(node))
            case ast.Call(func=ast.Attribute(value=receiver, attr="acquire")):
                if (attr := _matching_self_sem_attr(receiver, self_param, sem_attrs, proof)) is not None:
                    acquired.add(attr)
                pending.extend(children(node))
            case _:
                pending.extend(children(node))
    return acquired


def _matching_self_sem_attr(
    expr: ast.expr, self_param: ast.arg, sem_attrs: frozenset[str], proof: AsyncApiProof
) -> str | None:
    match expr:
        case ast.Attribute(value=ast.Name() as receiver, attr=attr) if (
            attr in sem_attrs and proof.provenance.binding(receiver.id, receiver) is self_param
        ):
            return attr
        case _:
            return None


def _branching_non_loop_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        match statement:
            case ast.For() | ast.AsyncFor() | ast.While() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                continue
            case ast.If(test=ast.Constant(value=value), body=inner, orelse=orelse):
                yield from _branching_non_loop_statements(inner if value else orelse)
            case (
                ast.If(body=inner, orelse=orelse)
                | ast.Try(body=inner, orelse=orelse)
                | ast.TryStar(body=inner, orelse=orelse)
            ):
                yield statement
                yield from _branching_non_loop_statements(inner)
                yield from _branching_non_loop_statements(orelse)
            case ast.With(body=inner) | ast.AsyncWith(body=inner):
                yield statement
                yield from _branching_non_loop_statements(inner)
            case _:
                yield statement


def expr_walk_without_nested(statement: ast.stmt) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [statement]
    while pending:
        node = pending.pop()
        if isinstance(node, (*_NESTED_SCOPES, *_COMPREHENSION_NODES, ast.For, ast.AsyncFor, ast.While)):
            continue
        yield node
        match node:
            case ast.If(test=test):
                pending.append(test)
            case ast.Try() | ast.TryStar() | ast.With() | ast.AsyncWith():
                continue
            case _:
                pending.extend(reversed(children(node)))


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
    worker: ast.AsyncFunctionDef | None,
    sem: _SemaphoreRef,
    proof: AsyncApiProof,
) -> bool:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if (worker is not None and node is worker) or isinstance(node, _NESTED_SCOPES):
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


def _collect_dispatches(body: Sequence[ast.stmt], ctx: FanoutContext, found: list[BroadFanout]) -> None:
    for statement in body:
        match statement:
            case ast.For() as loop_stmt:
                if (task := _broad_task_collection_loop(loop_stmt, ctx)) is not None:
                    found.append(BroadFanout(task=task, kind=BroadFanoutKind.TASK_COLLECTION))
                continue
            case ast.AsyncFor() | ast.While() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                continue
            case ast.AsyncWith() as group_block if _is_task_group(group_block, ctx.proof):
                if (task := _broad_task_group(group_block, ctx)) is not None:
                    found.append(BroadFanout(task=task, kind=BroadFanoutKind.TASK_GROUP))
                continue
            case (
                ast.Return(value=ast.Await(value=ast.Call() as gather))
                | ast.Expr(value=ast.Await(value=ast.Call() as gather))
                | ast.Assign(value=ast.Await(value=ast.Call() as gather))
                | ast.AnnAssign(value=ast.Await(value=ast.Call() as gather))
            ):
                if (fanout := _broad_gather(gather, statement, ctx)) is not None:
                    found.append(fanout)
                continue
            case (
                ast.Assign(
                    targets=[ast.Name() as target], value=(ast.ListComp() | ast.SetComp() | ast.DictComp()) as comp
                )
                | ast.AnnAssign(
                    target=ast.Name() as target,
                    simple=1,
                    value=(ast.ListComp() | ast.SetComp() | ast.DictComp()) as comp,
                )
            ):
                if (task := _broad_task_collection_comp(target, comp, statement, ctx)) is not None:
                    found.append(BroadFanout(task=task, kind=BroadFanoutKind.TASK_COLLECTION))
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


def _broad_gather(gather: ast.Call, statement: ast.stmt, ctx: FanoutContext) -> BroadFanout | None:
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
        if not isinstance(arg, ast.Starred):
            continue
        match arg.value:
            case ast.GeneratorExp() | ast.ListComp() as comp:
                if (task := _broad_gather_comp(comp, statement, ctx)) is not None:
                    return BroadFanout(task=task, kind=BroadFanoutKind.GATHER)
            case ast.Call() as mapper:
                if (task := _broad_gather_mapper(mapper, statement, ctx)) is not None:
                    return BroadFanout(task=task, kind=BroadFanoutKind.MAPPER)
            case _:
                pass
    return None


def _broad_gather_mapper(mapper: ast.Call, statement: ast.stmt, ctx: FanoutContext) -> ast.Call | None:
    if any(isinstance(arg, ast.Starred) for arg in mapper.args):
        return None
    if is_map_mapper(mapper, ctx):
        worker_expr = mapper.args[0]
        sources = mapper.args[1:]
        return (
            mapper
            if _is_worker_ref(worker_expr, statement, ctx) and _all_sources_unbounded(sources, statement, ctx)
            else None
        )
    if (
        not mapper.keywords
        and ctx.proof.imported(mapper.func, "itertools.starmap")
        and len(mapper.args) == _STARMAP_ARGS
    ):
        worker_expr, iter_expr = mapper.args
        if not _is_worker_ref(worker_expr, statement, ctx):
            return None
        sources = _unwrap_starmap_sources(iter_expr, ctx)
        return mapper if _all_sources_unbounded(sources, statement, ctx) else None
    return None


def is_map_mapper(mapper: ast.Call, ctx: FanoutContext) -> bool:
    return (
        isinstance(mapper.func, ast.Name)
        and mapper.func.id == "map"
        and len(mapper.args) >= _MAP_MIN_ARGS
        and all(kw.arg == "strict" for kw in mapper.keywords)
        and is_unshadowed_builtin("map", ctx.function, ctx.proof)
    )


def _all_sources_unbounded(sources: Sequence[ast.expr], statement: ast.stmt, ctx: FanoutContext) -> bool:
    return (
        bool(sources)
        and not any(is_empty_iterable(src) for src in sources)
        and all(is_unbounded_source(src, statement, ctx, seen=frozenset()) for src in sources)
    )


def _unwrap_starmap_sources(iter_expr: ast.expr, ctx: FanoutContext) -> Sequence[ast.expr]:
    match iter_expr:
        case ast.Call(func=ast.Name(id="enumerate"), args=[src, *_] as args) if (
            len(args) <= _ENUMERATE_MAX_ARGS
            and not any(isinstance(a, ast.Starred) for a in args)
            and all(kw.arg == "start" for kw in iter_expr.keywords)
            and is_unshadowed_builtin("enumerate", ctx.function, ctx.proof)
        ):
            return (src,)
        case ast.Call(func=ast.Name(id="zip"), args=args) if (
            args
            and not any(isinstance(a, ast.Starred) for a in args)
            and all(kw.arg == "strict" for kw in iter_expr.keywords)
            and is_unshadowed_builtin("zip", ctx.function, ctx.proof)
        ):
            return args
        case _:
            return (iter_expr,)


def _broad_gather_comp(
    comp: ast.GeneratorExp | ast.ListComp, statement: ast.stmt, ctx: FanoutContext
) -> ast.Call | None:
    if contains_await(comp) or any(gen.is_async for gen in comp.generators):
        return None
    match comp.elt:
        case ast.Call() as task if _is_worker_call(task.func, task, statement, ctx):
            worker_call = task
        case ast.Call(args=[ast.Call() as inner]) as task if is_create_task_call(task, ctx.proof) and _is_worker_call(
            inner.func, inner, statement, ctx
        ):
            worker_call = inner
        case _:
            return None
    unbounded_targets = _unbounded_generator_targets(comp.generators, statement, ctx)
    if not unbounded_targets:
        return None
    return task if _call_uses_any_target(worker_call, unbounded_targets) else None


def _broad_task_collection_comp(
    target: ast.Name,
    comp: ast.ListComp | ast.SetComp | ast.DictComp,
    statement: ast.stmt,
    ctx: FanoutContext,
) -> ast.Call | None:
    if (
        target.id in ctx.mutated
        or contains_await(comp)
        or any(gen.is_async for gen in comp.generators)
        or (extracted := _task_comp_entry(comp, statement, ctx)) is None
    ):
        return None
    unbounded_targets = _unbounded_generator_targets(comp.generators, statement, ctx)
    if not unbounded_targets or not _call_uses_any_target(extracted.worker_call, unbounded_targets):
        return None
    return extracted.task if _collection_is_awaited(target, statement, ctx, shape=extracted.shape) else None


class _CompTaskEntry(NamedTuple):
    task: ast.Call
    worker_call: ast.Call
    shape: _CollectionAwaitShape


def _task_comp_entry(
    comp: ast.ListComp | ast.SetComp | ast.DictComp, statement: ast.stmt, ctx: FanoutContext
) -> _CompTaskEntry | None:
    if isinstance(comp, ast.DictComp):
        if (
            entry := _extract_create_task_entry(comp.value, statement, ctx, _CollectionAwaitShape.DICT_VALUES)
        ) is not None:
            return entry
        return _extract_create_task_entry(comp.key, statement, ctx, _CollectionAwaitShape.DICT_KEYS)
    return _extract_create_task_entry(comp.elt, statement, ctx, _CollectionAwaitShape.DIRECT)


def _extract_create_task_entry(
    expr: ast.expr | None,
    statement: ast.stmt,
    ctx: FanoutContext,
    shape: _CollectionAwaitShape,
) -> _CompTaskEntry | None:
    match expr:
        case ast.Call(args=[ast.Call() as worker_call]) if is_create_task_call(expr, ctx.proof) and _is_worker_call(
            worker_call.func, worker_call, statement, ctx
        ):
            return _CompTaskEntry(task=expr, worker_call=worker_call, shape=shape)
        case _:
            return None


def _broad_task_collection_loop(loop_stmt: ast.For, ctx: FanoutContext) -> ast.Call | None:
    if (
        loop_stmt.orelse
        or contains_await(loop_stmt)
        or _contains_break(loop_stmt.body)
        or not is_unbounded_source(loop_stmt.iter, loop_stmt, ctx, seen=frozenset())
    ):
        return None
    extracted = _collection_task_from_loop_body(loop_stmt.body, loop_stmt, target_names(loop_stmt.target), ctx)
    if extracted is None or extracted.container in ctx.mutated:
        return None
    local_def = ctx.locals_map.get(extracted.container)
    if (
        local_def is None
        or _stmt_start(local_def.statement) >= _stmt_start(loop_stmt)
        or not _is_empty_collection_init(local_def.value, is_dict=extracted.is_dict, ctx=ctx)
        or (assigned := simple_assign(local_def.statement)) is None
    ):
        return None
    shape = _CollectionAwaitShape.DICT_VALUES if extracted.is_dict else _CollectionAwaitShape.DIRECT
    return extracted.task if _collection_is_awaited(assigned.target, loop_stmt, ctx, shape=shape) else None


def _collection_task_from_loop_body(
    body: Sequence[ast.stmt],
    origin: ast.stmt,
    targets: frozenset[str],
    ctx: FanoutContext,
) -> _LoopTaskEntry | None:
    match body:
        case [
            ast.Expr(
                value=ast.Call(
                    func=ast.Attribute(value=ast.Name(id=name), attr=("append" | "add")),
                    args=[ast.Call() as task],
                    keywords=[],
                )
            )
        ]:
            if _is_create_task_worker(task, origin, targets, ctx):
                return _LoopTaskEntry(container=name, task=task, is_dict=False)
            return None
        case [ast.Assign(targets=[ast.Subscript(value=ast.Name(id=name))], value=ast.Call() as task)]:
            if _is_create_task_worker(task, origin, targets, ctx):
                return _LoopTaskEntry(container=name, task=task, is_dict=True)
            return None
        case [ast.If(test=test, body=inner, orelse=[])] if not _has_bound_check(test):
            return _collection_task_from_loop_body(inner, origin, targets, ctx)
        case _:
            return None


def _is_create_task_worker(call: ast.Call, origin: ast.stmt, targets: frozenset[str], ctx: FanoutContext) -> bool:
    match call:
        case ast.Call(args=[ast.Call() as worker_call]) if (
            is_create_task_call(call, ctx.proof)
            and _is_worker_call(worker_call.func, worker_call, origin, ctx)
            and _call_uses_any_target(worker_call, targets)
        ):
            return True
        case _:
            return False


def is_create_task_call(call: ast.Call, proof: AsyncApiProof) -> bool:
    return (
        len(call.args) == 1
        and all(kw.arg in _CREATE_TASK_KEYWORDS for kw in call.keywords)
        and proof.imported(call.func, "asyncio.create_task")
    )


def _is_empty_collection_init(expr: ast.expr, *, is_dict: bool, ctx: FanoutContext) -> bool:
    if is_dict:
        return (isinstance(expr, ast.Dict) and not expr.keys) or (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Name)
            and expr.func.id == "dict"
            and not expr.args
            and not expr.keywords
            and is_unshadowed_builtin("dict", ctx.function, ctx.proof)
        )
    return (isinstance(expr, ast.List) and not expr.elts) or (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id in {"list", "set"}
        and not expr.args
        and not expr.keywords
        and is_unshadowed_builtin(expr.func.id, ctx.function, ctx.proof)
    )


def _collection_is_awaited(
    binding: ast.Name,
    origin: ast.stmt,
    ctx: FanoutContext,
    *,
    shape: _CollectionAwaitShape,
) -> bool:
    after = _stmt_end(origin)
    pending: list[ast.AST] = list(ctx.function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES) or node is origin:
            continue
        if (
            isinstance(node, ast.Call)
            and _Position(node.lineno, node.col_offset) >= after
            and _awaits_task_collection(node, binding, ctx.proof, shape=shape)
        ):
            return True
        pending.extend(children(node))
    return False


def _awaits_task_collection(
    call: ast.Call, binding: ast.Name, proof: AsyncApiProof, *, shape: _CollectionAwaitShape
) -> bool:
    if not any(proof.imported(call.func, api) for api in _TASK_AWAIT_APIS):
        return False
    is_gather = proof.imported(call.func, "asyncio.gather")
    for arg in call.args:
        expr = arg.value if (is_gather and isinstance(arg, ast.Starred)) else arg
        if is_gather and not isinstance(arg, ast.Starred):
            continue
        if _matches_collection_ref(expr, binding, proof, shape=shape):
            return True
    if proof.imported(call.func, "asyncio.wait"):
        for keyword in call.keywords:
            if keyword.arg == "fs" and _matches_collection_ref(keyword.value, binding, proof, shape=shape):
                return True
    return False


def _matches_collection_ref(
    expr: ast.expr, binding: ast.Name, proof: AsyncApiProof, *, shape: _CollectionAwaitShape
) -> bool:
    match expr:
        case ast.Name() as ref if shape is not _CollectionAwaitShape.DICT_VALUES:
            return proof.provenance.binding(ref.id, ref) is binding
        case ast.Call(func=ast.Attribute(value=ast.Name() as ref, attr="values"), args=[], keywords=[]) if (
            shape is _CollectionAwaitShape.DICT_VALUES
        ):
            return proof.provenance.binding(ref.id, ref) is binding
        case ast.Call(func=ast.Attribute(value=ast.Name() as ref, attr="keys"), args=[], keywords=[]) if (
            shape is _CollectionAwaitShape.DICT_KEYS
        ):
            return proof.provenance.binding(ref.id, ref) is binding
        case _:
            return False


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


def _broad_task_group(group_block: ast.AsyncWith, ctx: FanoutContext) -> ast.Call | None:
    group_binding = group_block.items[0].optional_vars
    if not isinstance(group_binding, ast.Name):
        return None
    for statement in group_block.body:
        match statement:
            case ast.For(target=target, iter=iter_expr, body=loop_body, orelse=[]):
                if (
                    contains_await(statement)
                    or _contains_break(loop_body)
                    or not is_unbounded_source(iter_expr, statement, ctx, seen=frozenset())
                ):
                    continue
                if (
                    task := _task_from_loop_body(loop_body, group_binding, statement, target_names(target), ctx)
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
    ctx: FanoutContext,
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
    ctx: FanoutContext,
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
    ctx: FanoutContext,
) -> ast.Call | None:
    if contains_await(comp) or any(gen.is_async for gen in comp.generators):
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
    ctx: FanoutContext,
) -> bool:
    match call:
        case ast.Call(
            func=ast.Attribute(value=ast.Name() as receiver, attr="create_task"),
            args=[ast.Call() as worker_call],
        ):
            return (
                ctx.proof.provenance.binding(receiver.id, receiver) is group_binding
                and _is_worker_call(worker_call.func, worker_call, origin, ctx)
                and _call_uses_any_target(worker_call, targets)
            )
        case _:
            return False


def _is_worker_ref(expr: ast.expr, origin: ast.stmt, ctx: FanoutContext) -> bool:
    if ctx.proof.provenance.dynamic_namespace:
        return False
    match expr:
        case ast.Name() as coroutine:
            if coroutine.id in ctx.mutated:
                return False
            binding = ctx.proof.provenance.binding(coroutine.id, coroutine)
            if isinstance(binding, ast.AsyncFunctionDef):
                return binding in ctx.workers and binding.lineno < origin.lineno
            target_fn = ctx.proof.provenance.async_function(coroutine, coroutine)
            return target_fn is not None and target_fn in ctx.workers and target_fn.lineno < origin.lineno
        case ast.Attribute(value=ast.Name() as receiver, attr=attr):
            return (
                ctx.receiver_param is not None
                and ctx.proof.provenance.binding(receiver.id, receiver) is ctx.receiver_param
                and attr in ctx.sibling_workers
            )
        case _:
            return False


def _is_worker_call(coroutine: ast.expr, call: ast.Call, origin: ast.stmt, ctx: FanoutContext) -> bool:
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):
        return False
    return _is_worker_ref(coroutine, origin, ctx)


def _call_uses_any_target(call: ast.Call, targets: frozenset[str]) -> bool:
    values = [*call.args, *(kw.value for kw in call.keywords)]
    if not values or not all(isinstance(v, (ast.Name, ast.Attribute, ast.Constant)) for v in values):
        return False
    for value in values:
        match value:
            case ast.Name(id=name) if name in targets:
                return True
            case ast.Attribute() if (root := _attribute_root_name(value)) is not None and root.id in targets:
                return True
            case _:
                pass
    return False


def _unbounded_generator_targets(
    generators: Sequence[ast.comprehension], origin: ast.stmt, ctx: FanoutContext
) -> frozenset[str]:
    if any(is_empty_iterable(gen.iter) for gen in generators):
        return frozenset()
    names: set[str] = set()
    shadowed: set[str] = set()
    for gen in generators:
        if is_unbounded_source(gen.iter, origin, ctx, seen=frozenset(shadowed)):
            names.update(target_names(gen.target))
        shadowed.update(target_names(gen.target))
    return frozenset(names)


class _AttrRootMode(Enum):
    ALLOW = auto()
    STRICT = auto()


def is_unbounded_source(iter_expr: ast.expr, origin: ast.stmt, ctx: FanoutContext, *, seen: frozenset[str]) -> bool:
    return _check_unbounded_source(iter_expr, origin, ctx, seen=seen, mode=_AttrRootMode.ALLOW)


def is_strict_unbounded_source(
    iter_expr: ast.expr, origin: ast.stmt, ctx: FanoutContext, *, seen: frozenset[str]
) -> bool:
    return _check_unbounded_source(iter_expr, origin, ctx, seen=seen, mode=_AttrRootMode.STRICT)


def _check_unbounded_source(
    iter_expr: ast.expr,
    origin: ast.stmt,
    ctx: FanoutContext,
    *,
    seen: frozenset[str],
    mode: _AttrRootMode,
) -> bool:
    visited: set[str] = set(seen)
    pending: list[_SourceCheck] = [_SourceCheck(iter_expr=iter_expr, origin=origin, allow_attr_root=False)]
    while pending:
        item = pending.pop()
        if (
            item.allow_attr_root
            and mode is _AttrRootMode.ALLOW
            and _is_uncapped_attr_source(item.iter_expr, item.origin, ctx, visited)
        ):
            return True
        source = _unwrap_source_name(item.iter_expr)
        if source is None or source.name.id in ctx.mutated or source.name.id in visited:
            continue
        if _check_source_target(source, item.origin, ctx, visited, pending, mode=mode):
            return True
    return False


def _check_source_target(
    source: _SourceTarget,
    origin: ast.stmt,
    ctx: FanoutContext,
    visited: set[str],
    pending: list[_SourceCheck],
    *,
    mode: _AttrRootMode,
) -> bool:
    binding = ctx.proof.provenance.binding(source.name.id, source.name)
    if isinstance(binding, ast.arg):
        return (
            binding in ctx.params
            and _is_unbounded_annotation(
                binding.annotation, ctx.function, ctx.proof, is_mapping_view=source.is_mapping_view
            )
            and _is_locally_uncapped(source.name.id, ctx, origin, def_stmt=None)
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
        or not _is_locally_uncapped(source.name.id, ctx, origin, def_stmt=local_def.statement)
    ):
        return False
    match local_def.value:
        case ast.Await(value=ast.Call() as call):
            return _is_unbounded_await_call(call, ctx.proof)
        case ast.ListComp() | ast.SetComp() | ast.DictComp() as comp:
            _enqueue_comp_sources(
                comp,
                local_def.statement,
                pending,
                is_mapping_view=source.is_mapping_view,
                mode=mode,
            )
            return False
        case _:
            return False


def _is_uncapped_attr_source(
    iter_expr: ast.expr, origin: ast.stmt, ctx: FanoutContext, visited: Collection[str]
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
                and _is_locally_uncapped(root.id, ctx, origin, def_stmt=None, attr=attr)
            )
        case _:
            return False


def _enqueue_comp_sources(
    comp: ast.ListComp | ast.SetComp | ast.DictComp,
    origin: ast.stmt,
    pending: list[_SourceCheck],
    *,
    is_mapping_view: bool,
    mode: _AttrRootMode,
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
            pending.append(_SourceCheck(iter_expr=gen.iter, origin=origin, allow_attr_root=mode is _AttrRootMode.ALLOW))
        shadowed.update(target_names(gen.target))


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
    if annotation is None or (unwrapped := unwrap_plain_annotated(annotation, owner, proof)) is None:
        return False
    if isinstance(unwrapped, ast.Subscript):
        base = unwrapped.value
        if resolves_to_any(base, _TUPLE_TYPES, owner, proof):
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
        return resolves_to_any(target, _BUILTIN_MAPPING_TYPES | _QUALIFIED_MAPPING_TYPES, owner, proof)
    return resolves_to_any(target, _BUILTIN_COLLECTION_TYPES | _QUALIFIED_COLLECTION_TYPES, owner, proof)


def unwrap_plain_annotated(annotation: ast.expr, owner: ast.AST, proof: AsyncApiProof) -> ast.expr | None:
    current = annotation
    while (
        isinstance(current, ast.Subscript)
        and resolves_to_any(current.value, _ANNOTATED_TYPES, owner, proof)
        and isinstance(current.slice, ast.Tuple)
        and current.slice.elts
    ):
        if any(not isinstance(meta, ast.Constant) or type(meta.value) is not str for meta in current.slice.elts[1:]):
            return None
        current = current.slice.elts[0]
    return current


def is_unshadowed_builtin(name: str, owner: ast.AST, proof: AsyncApiProof) -> bool:
    if (
        proof.provenance.binding(name, owner) is not None
        or name in proof.provenance.mutated
        or name in proof.provenance.external_bindings
    ):
        return False
    return not any(name in scope_bindings for scope_bindings in proof.provenance.bindings.values())


def resolves_to_any(expr: ast.expr, allowed: frozenset[str], owner: ast.AST, proof: AsyncApiProof) -> bool:
    if isinstance(expr, ast.Name):
        if (binding := proof.provenance.binding(expr.id, owner)) is None:
            return expr.id in allowed and is_unshadowed_builtin(expr.id, owner, proof)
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


def _build_capping_index(function: ast.AsyncFunctionDef) -> Mapping[_CappingKey, tuple[_CappingSite, ...]]:
    buckets: dict[_CappingKey, list[_CappingSite]] = {}
    pending: list[_ScanFrame] = [_ScanFrame(stmt, in_logger=False) for stmt in function.body]
    while pending:
        frame = pending.pop()
        node = frame.node
        if isinstance(node, _NESTED_SCOPES):
            continue
        if isinstance(node, (ast.stmt, ast.expr)):
            _record_capping_targets(node, in_logger=frame.in_logger, buckets=buckets)
        next_in_logger = frame.in_logger or (isinstance(node, ast.Call) and _is_logger_call(node))
        pending.extend(_ScanFrame(child, next_in_logger) for child in children(node))
    return {key: tuple(sites) for key, sites in buckets.items()}


def _record_capping_targets(
    node: ast.stmt | ast.expr, *, in_logger: bool, buckets: dict[_CappingKey, list[_CappingSite]]
) -> None:
    site = _CappingSite(pos=_Position(node.lineno, node.col_offset), node=node)
    match node:
        case ast.Subscript(value=target, slice=ast.Slice()):
            if (key := _capping_key(target)) is not None:
                buckets.setdefault(key, []).append(site)
        case ast.Attribute(value=ast.Name(id=owner), attr=field, ctx=(ast.Store() | ast.Del())):
            buckets.setdefault(_CappingKey(owner, field), []).append(site)
        case ast.Call() if not in_logger and not _is_logger_call(node):
            _record_call_capping_targets(node, site, buckets)
        case _:
            pass


def _record_call_capping_targets(
    call: ast.Call, site: _CappingSite, buckets: dict[_CappingKey, list[_CappingSite]]
) -> None:
    match call.func:
        case ast.Name(id="bool"):
            return
        case ast.Attribute(value=receiver, attr=method) if method not in _MAPPING_VIEWS:
            if (key := _capping_key(receiver)) is not None:
                buckets.setdefault(key, []).append(site)
        case _:
            pass
    for arg in call.args:
        actual = arg.value if isinstance(arg, ast.Starred) else arg
        if (key := _capping_key(actual)) is not None:
            buckets.setdefault(key, []).append(site)
    for kw in call.keywords:
        if (key := _capping_key(kw.value)) is not None:
            buckets.setdefault(key, []).append(site)


def _capping_key(expr: ast.expr) -> _CappingKey | None:
    match expr:
        case ast.Name(id=target):
            return _CappingKey(target, None)
        case ast.Attribute(value=ast.Name(id=owner), attr=field):
            return _CappingKey(owner, field)
        case _:
            return None


def _is_locally_uncapped(
    name: str,
    ctx: FanoutContext,
    dispatch: ast.stmt,
    *,
    def_stmt: ast.stmt | None,
    attr: str | None = None,
) -> bool:
    start = _stmt_end(def_stmt) if def_stmt is not None else _Position(0, 0)
    end = _stmt_start(dispatch)
    keys = (_CappingKey(name, None),) if attr is None else (_CappingKey(name, None), _CappingKey(name, attr))
    return not any(
        site.node is not dispatch and site.node is not def_stmt and start <= site.pos < end
        for key in keys
        for site in ctx.capping_index.get(key, ())
    )


def _stmt_start(statement: ast.stmt) -> _Position:
    return _Position(statement.lineno, statement.col_offset)


def _stmt_end(statement: ast.stmt) -> _Position:
    return _Position(
        statement.end_lineno if statement.end_lineno is not None else statement.lineno,
        statement.end_col_offset if statement.end_col_offset is not None else statement.col_offset,
    )


def _is_logger_call(call: ast.Call) -> bool:
    root = _attribute_root_name(call.func) if isinstance(call.func, ast.Attribute) else None
    return root is not None and root.id in _LOGGER_NAMES


def _local_definitions(function: ast.AsyncFunctionDef) -> _LocalBindings:
    counts = _store_counts(function)
    for param in all_params(function):
        counts[param.arg] = counts.get(param.arg, 0) + 1
    mutated = frozenset(name for name, count in counts.items() if count > 1)
    defs: dict[str, _LocalDef] = {}
    for statement in non_loop_statements(function.body):
        assigned = simple_assign(statement)
        if assigned is not None and assigned.target.id not in mutated:
            defs[assigned.target.id] = _LocalDef(
                statement=statement, value=assigned.value, annotation=assigned.annotation
            )
    return _LocalBindings(defs=defs, mutated=mutated)


def _store_counts(function: ast.AsyncFunctionDef) -> dict[str, int]:
    counts: dict[str, int] = {}
    pending: list[ast.AST] = list(children(function))
    while pending:
        node = pending.pop()
        match node:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                counts[name] = counts.get(name, 0) + 1
            case ast.Lambda():
                pass
            case ast.Name(id=name, ctx=(ast.Store() | ast.Del())):
                counts[name] = counts.get(name, 0) + 1
                pending.extend(children(node))
            case _:
                pending.extend(children(node))
    return counts


def walk_without_nested(root: ast.AST) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(children(root))
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        yield node
        pending.extend(children(node))


def non_loop_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        yield statement
        match statement:
            case ast.Try(body=inner, orelse=orelse) | ast.TryStar(body=inner, orelse=orelse):
                yield from non_loop_statements(inner)
                yield from non_loop_statements(orelse)
            case ast.With(body=inner) | ast.AsyncWith(body=inner):
                yield from non_loop_statements(inner)
            case _:
                pass


def simple_assign(statement: ast.stmt) -> _SimpleAssign | None:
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


def all_params(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[ast.arg, ...]:
    return (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)


def _attribute_root_name(expr: ast.expr) -> ast.Name | None:
    current = expr
    while isinstance(current, ast.Attribute):
        current = current.value
    return current if isinstance(current, ast.Name) else None


def target_names(target: ast.expr) -> frozenset[str]:
    names: set[str] = set()
    pending: list[ast.AST] = [target]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Name):
            names.add(node.id)
        else:
            pending.extend(children(node))
    return frozenset(names)


def contains_await(root: ast.AST) -> bool:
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


def is_empty_iterable(expr: ast.expr) -> bool:
    match expr:
        case (
            ast.Tuple(elts=[])
            | ast.List(elts=[])
            | ast.Set(elts=[])
            | ast.Dict(keys=[])
            | ast.Constant(value="" | b"")
            | ast.Call(func=ast.Name(id="range"), args=[ast.Constant(value=0)], keywords=[])
        ):
            return True
        case _:
            return False
