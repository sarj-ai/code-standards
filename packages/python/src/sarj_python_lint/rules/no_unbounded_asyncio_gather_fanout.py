import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._async_lifecycle import AsyncApiProof
from sarj_python_lint.rules._eager_fanout import (
    FanoutContext,
    all_params,
    build_source_context,
    contains_await,
    expr_walk_without_nested,
    is_create_task_call,
    is_empty_iterable,
    is_map_mapper,
    is_strict_unbounded_source,
    is_unshadowed_builtin,
    non_loop_statements,
    resolves_to_any,
    simple_assign,
    target_names,
    unwrap_plain_annotated,
    walk_without_nested,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MESSAGE: Final = (
    "Unbounded asyncio.gather fan-out launches one concurrent operation per item. "
    "Bound concurrency with fixed-size batches (itertools.batched) or a bounded worker pool."
)

_LIMITER_TYPES: Final = frozenset({"anyio.CapacityLimiter", "asyncio.BoundedSemaphore", "asyncio.Semaphore"})
_EXCLUDED_METHODS: Final = frozenset(
    {
        "aclose",
        "cancel",
        "close",
        "drain",
        "join",
        "run_in_executor",
        "shutdown",
        "stop",
        "wait_closed",
        "wait_finished",
    }
)
_NON_SHRINKING_WRAPPERS: Final = frozenset({"frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"})
_UNWRAP_BUILTINS: Final = _NON_SHRINKING_WRAPPERS | frozenset({"enumerate", "zip"})
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_BUILTIN_SAFE_DECORATORS: Final = frozenset({"classmethod", "staticmethod"})
_ENUMERATE_MAX_ARGS: Final = 2
_STARMAP_ARGS: Final = 2

_BAD_GATHER: Final = """\
from collections.abc import Sequence
import asyncio


async def fetch_all(urls: Sequence[str], fetch):
    return await asyncio.gather(*(fetch(url) for url in urls))
"""

_GOOD_BATCHED: Final = """\
from collections.abc import Sequence
from itertools import batched
import asyncio


async def fetch_all(urls: Sequence[str], fetch):
    results = []
    for batch in batched(urls, 16, strict=False):
        results.extend(await asyncio.gather(*(fetch(url) for url in batch)))
    return results
"""

_BAD_MAP: Final = """\
from collections.abc import Sequence
import asyncio


async def sync_all(ids: Sequence[str], sync_one):
    return await asyncio.gather(*map(sync_one, ids))
"""

_GOOD_SLICED: Final = """\
from collections.abc import Sequence
import asyncio


async def sync_all(ids: Sequence[str], sync_one):
    return await asyncio.gather(*map(sync_one, ids[:8]))
"""


class _ClassLimiterInfo(NamedTuple):
    limiter_attrs: frozenset[str]
    guarded_methods: frozenset[str]


class _MethodCandidate(NamedTuple):
    method: ast.AsyncFunctionDef
    self_param: ast.arg


class _GatherCheckContext(NamedTuple):
    source_ctx: FanoutContext
    guarded_methods: frozenset[str]
    guarded_functions: frozenset[ast.AsyncFunctionDef]


@final
class NoUnboundedAsyncioGatherFanout(Rule):
    id = "no-unbounded-asyncio-gather-fanout"
    code = "SARJ881"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Bound concurrency on asyncio.gather fan-out over dynamic collections.",
        rationale=(
            "Unpacking a comprehension, map, or itertools.starmap over a dynamic collection into asyncio.gather "
            "launches one concurrent coroutine per item without any concurrency ceiling, risking rate-limit exhaustion, "
            "connection-pool starvation, and memory spikes under large inputs."
        ),
        remediation=(
            "Process fixed-size chunks sequentially with itertools.batched or run a bounded worker pool "
            "(for example a sliding-window asyncio.wait pool) so at most a fixed number of operations are in flight. "
            "Preserve result ordering, exception handling, and cancellation cleanup."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports import-proven asyncio.gather calls that unpack a comprehension, list comprehension, "
                "builtin map, or itertools.starmap over a locally uncapped typed collection parameter, "
                "unbounded awaited fetch, or comprehension derived from those sources."
            ),
            (
                "Functions that construct or receive an asyncio.Semaphore, asyncio.BoundedSemaphore, or "
                "anyio.CapacityLimiter, class methods invoking semaphore-guarded sibling or local workers "
                "(owned by SARJ624), and module-level or local semaphore-guarded workers are excluded to avoid "
                "duplicate diagnostics."
            ),
            (
                "Loops (such as batched chunk loops), finally cleanup blocks, cleanup/join/shield/wait_for-task "
                "calls, explicit loop.run_in_executor calls (asyncio.to_thread still contends on the shared default "
                "executor and is reported), small literals, slices, enumerate index caps, length-checked or "
                "helper-validated inputs, awaited calls with explicit limit/batch/page_size parameters, tests, "
                "and generated files are excluded."
            ),
        ),
        examples={
            "unbounded-gather-comprehension": RuleExample(
                title="Unbounded asyncio.gather comprehension over dynamic URLs",
                outcome=ExampleOutcome.MATCH,
                files={"app/fetch.py": _BAD_GATHER},
                focus_path="app/fetch.py",
                expected_count=1,
                public=True,
            ),
            "batched-gather-comprehension": RuleExample(
                title="Fixed-size batched asyncio.gather loop",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/fetch.py": _GOOD_BATCHED},
                focus_path="app/fetch.py",
                expected_count=0,
                public=True,
            ),
            "unbounded-gather-map": RuleExample(
                scenario="map-fanout",
                title="Unbounded asyncio.gather map over dynamic IDs",
                outcome=ExampleOutcome.MATCH,
                files={"app/sync.py": _BAD_MAP},
                focus_path="app/sync.py",
                expected_count=1,
                public=True,
            ),
            "sliced-gather-map": RuleExample(
                scenario="map-fanout",
                title="Bounded slice passed to asyncio.gather map",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/sync.py": _GOOD_SLICED},
                focus_path="app/sync.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "gather" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []

        proof = AsyncApiProof(context)
        class_cache: dict[ast.ClassDef, _ClassLimiterInfo] = {}
        module_limiters = _discover_module_limiters(context.tree, proof)
        module_guarded_fns = _discover_module_guarded_fns(context.tree, module_limiters, proof)
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(ast.AsyncFunctionDef):
            if _has_function_limiter(function, proof) or not _function_has_starred_gather(function, proof):
                continue
            source_ctx = build_source_context(function, proof)
            class_info = _function_class_limiter_info(
                function, source_ctx.receiver_param, source_ctx.mutated, proof, class_cache
            )
            guarded_fns = module_guarded_fns | _local_guarded_fns(
                function, module_limiters, source_ctx.receiver_param, class_info.limiter_attrs, proof
            )
            gather_ctx = _GatherCheckContext(
                source_ctx=source_ctx,
                guarded_methods=class_info.guarded_methods,
                guarded_functions=guarded_fns,
            )
            for gather_call in _unbounded_gather_calls(function.body, gather_ctx):
                if context.suppressions.is_suppressed(gather_call.lineno, self.code):
                    continue
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=gather_call.lineno,
                        col=gather_call.col_offset + 1,
                        code=self.code,
                        message=_MESSAGE,
                        severity=Severity.WARNING,
                    )
                )
        return diagnostics


def _function_has_starred_gather(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> bool:
    for node in walk_without_nested(function):
        if (
            isinstance(node, ast.Call)
            and any(isinstance(arg, ast.Starred) for arg in node.args)
            and proof.imported(node.func, "asyncio.gather")
        ):
            return True
    return False


def _discover_module_limiters(tree: ast.Module, proof: AsyncApiProof) -> Mapping[str, ast.Name]:
    limiters: dict[str, ast.Name] = {}
    for statement in tree.body:
        assigned = simple_assign(statement)
        if (
            assigned is not None
            and isinstance(assigned.value, ast.Call)
            and _is_limiter_constructor(assigned.value, proof)
        ):
            limiters[assigned.target.id] = assigned.target
    return limiters


def _discover_module_guarded_fns(
    tree: ast.Module, module_limiters: Mapping[str, ast.Name], proof: AsyncApiProof
) -> frozenset[ast.AsyncFunctionDef]:
    if not module_limiters:
        return frozenset()
    return frozenset(
        statement
        for statement in tree.body
        if isinstance(statement, ast.AsyncFunctionDef)
        and _body_acquires_module_limiter(statement, module_limiters, proof)
    )


def _local_guarded_fns(
    function: ast.AsyncFunctionDef,
    module_limiters: Mapping[str, ast.Name],
    receiver_param: ast.arg | None,
    class_limiter_attrs: frozenset[str],
    proof: AsyncApiProof,
) -> frozenset[ast.AsyncFunctionDef]:
    if not module_limiters and not (receiver_param is not None and class_limiter_attrs):
        return frozenset()
    guarded: set[ast.AsyncFunctionDef] = set()
    for statement in function.body:
        if not isinstance(statement, ast.AsyncFunctionDef):
            continue
        if (module_limiters and _body_acquires_module_limiter(statement, module_limiters, proof)) or (
            receiver_param is not None
            and class_limiter_attrs
            and _method_acquires_self_attr(statement, receiver_param, class_limiter_attrs, proof)
        ):
            guarded.add(statement)
    return frozenset(guarded)


def _body_acquires_module_limiter(
    function: ast.AsyncFunctionDef, module_limiters: Mapping[str, ast.Name], proof: AsyncApiProof
) -> bool:
    for node in walk_without_nested(function):
        match node:
            case ast.AsyncWith(items=items):
                if any(_is_module_limiter_ref(item.context_expr, module_limiters, proof) for item in items):
                    return True
            case ast.Call(func=ast.Attribute(value=receiver, attr="acquire")) if _is_module_limiter_ref(
                receiver, module_limiters, proof
            ):
                return True
            case _:
                pass
    return False


def _is_module_limiter_ref(expr: ast.expr, module_limiters: Mapping[str, ast.Name], proof: AsyncApiProof) -> bool:
    if not isinstance(expr, ast.Name):
        return False
    expected = module_limiters.get(expr.id)
    return expected is not None and proof.provenance.binding(expr.id, expr) is expected


def _has_function_limiter(function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> bool:
    for param in all_params(function):
        if param.annotation is not None and _is_limiter_annotation(param.annotation, function, proof):
            return True
    return any(
        isinstance(node, ast.Call) and _is_limiter_constructor(node, proof) for node in walk_without_nested(function)
    )


def _is_limiter_constructor(call: ast.Call, proof: AsyncApiProof) -> bool:
    return any(proof.imported(call.func, api) for api in _LIMITER_TYPES)


def _is_limiter_annotation(annotation: ast.expr, owner: ast.AST, proof: AsyncApiProof) -> bool:
    if (unwrapped := unwrap_plain_annotated(annotation, owner, proof)) is None:
        return False
    return resolves_to_any(unwrapped, _LIMITER_TYPES, owner, proof)


def _function_class_limiter_info(
    function: ast.AsyncFunctionDef,
    receiver_param: ast.arg | None,
    mutated: frozenset[str],
    proof: AsyncApiProof,
    class_cache: dict[ast.ClassDef, _ClassLimiterInfo],
) -> _ClassLimiterInfo:
    empty = _ClassLimiterInfo(limiter_attrs=frozenset(), guarded_methods=frozenset())
    if (
        receiver_param is None
        or receiver_param.arg in mutated
        or any(
            isinstance(decorator, ast.Name) and decorator.id in _BUILTIN_SAFE_DECORATORS
            for decorator in function.decorator_list
        )
    ):
        return empty
    owner = proof.context.parents.get(function)
    if not isinstance(owner, ast.ClassDef):
        return empty
    return _class_limiter_info(owner, proof, class_cache)


def _class_limiter_info(
    owner: ast.ClassDef, proof: AsyncApiProof, class_cache: dict[ast.ClassDef, _ClassLimiterInfo]
) -> _ClassLimiterInfo:
    if (cached := class_cache.get(owner)) is not None:
        return cached
    init_method = next(
        (node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "__init__"),
        None,
    )
    limiter_attrs = _class_body_limiter_attrs(owner, proof) | _init_limiter_attrs(init_method, proof)
    if not limiter_attrs:
        info = _ClassLimiterInfo(limiter_attrs=frozenset(), guarded_methods=frozenset())
        class_cache[owner] = info
        return info
    direct: set[str] = set()
    candidates: list[_MethodCandidate] = []
    for node in owner.body:
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        positional = [*node.args.posonlyargs, *node.args.args]
        if not positional:
            continue
        self_param = positional[0]
        candidates.append(_MethodCandidate(method=node, self_param=self_param))
        if _method_acquires_self_attr(node, self_param, limiter_attrs, proof):
            direct.add(node.name)
    guarded = set(direct)
    if direct:
        for candidate in candidates:
            if candidate.method.name not in guarded and _method_calls_sibling(
                candidate.method, candidate.self_param, direct, proof
            ):
                guarded.add(candidate.method.name)
    info = _ClassLimiterInfo(limiter_attrs=limiter_attrs, guarded_methods=frozenset(guarded))
    class_cache[owner] = info
    return info


def _class_body_limiter_attrs(owner: ast.ClassDef, proof: AsyncApiProof) -> frozenset[str]:
    attrs: set[str] = set()
    for statement in owner.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, simple=1) if _is_limiter_annotation(
                annotation, owner, proof
            ):
                attrs.add(name)
            case _:
                if (
                    (assigned := simple_assign(statement)) is not None
                    and isinstance(assigned.value, ast.Call)
                    and _is_limiter_constructor(assigned.value, proof)
                ):
                    attrs.add(assigned.target.id)
    return frozenset(attrs)


def _init_limiter_attrs(init_method: ast.FunctionDef | None, proof: AsyncApiProof) -> frozenset[str]:
    if init_method is None:
        return frozenset()
    positional = [*init_method.args.posonlyargs, *init_method.args.args]
    if not positional:
        return frozenset()
    self_name = positional[0].arg
    limiter_params = frozenset(
        param.arg
        for param in all_params(init_method)
        if param.annotation is not None and _is_limiter_annotation(param.annotation, init_method, proof)
    )
    attrs: set[str] = set()
    for statement in non_loop_statements(init_method.body):
        if (attr := _assigned_self_limiter_attr(statement, self_name, limiter_params, init_method, proof)) is not None:
            attrs.add(attr)
    return frozenset(attrs)


def _assigned_self_limiter_attr(
    statement: ast.stmt,
    self_name: str,
    limiter_params: frozenset[str],
    init_method: ast.FunctionDef,
    proof: AsyncApiProof,
) -> str | None:
    match statement:
        case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=owner), attr=attr)], value=value) if (
            owner == self_name
        ):
            annotation = None
        case ast.AnnAssign(
            target=ast.Attribute(value=ast.Name(id=owner), attr=attr), annotation=annotation, value=value
        ) if owner == self_name and value is not None:
            pass
        case _:
            return None
    return attr if _is_limiter_value(value, annotation, limiter_params, init_method, proof) else None


def _is_limiter_value(
    value: ast.expr,
    annotation: ast.expr | None,
    limiter_params: frozenset[str],
    init_method: ast.FunctionDef,
    proof: AsyncApiProof,
) -> bool:
    match value:
        case ast.Call() if _is_limiter_constructor(value, proof):
            return True
        case ast.Name(id=name) if name in limiter_params:
            return True
        case _:
            return annotation is not None and _is_limiter_annotation(annotation, init_method, proof)


def _method_acquires_self_attr(
    method: ast.AsyncFunctionDef, self_param: ast.arg, attrs: frozenset[str], proof: AsyncApiProof
) -> bool:
    for node in walk_without_nested(method):
        match node:
            case ast.AsyncWith(items=items):
                if any(_is_self_attr_ref(item.context_expr, self_param, attrs, proof) for item in items):
                    return True
            case ast.Call(func=ast.Attribute(value=receiver, attr="acquire")) if _is_self_attr_ref(
                receiver, self_param, attrs, proof
            ):
                return True
            case _:
                pass
    return False


def _method_calls_sibling(
    method: ast.AsyncFunctionDef, self_param: ast.arg, direct: Collection[str], proof: AsyncApiProof
) -> bool:
    for node in walk_without_nested(method):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name() as receiver, attr=attr)) if (
                attr in direct and proof.provenance.binding(receiver.id, receiver) is self_param
            ):
                return True
            case _:
                pass
    return False


def _is_self_attr_ref(expr: ast.expr, self_param: ast.arg, attrs: frozenset[str], proof: AsyncApiProof) -> bool:
    match expr:
        case ast.Attribute(value=ast.Name() as receiver, attr=attr):
            return attr in attrs and proof.provenance.binding(receiver.id, receiver) is self_param
        case _:
            return False


def _unbounded_gather_calls(body: Sequence[ast.stmt], ctx: _GatherCheckContext) -> Iterator[ast.Call]:
    for statement in body:
        yield from _unbounded_gathers_in_stmt(statement, ctx)


def _unbounded_gathers_in_stmt(statement: ast.stmt, ctx: _GatherCheckContext) -> Iterator[ast.Call]:
    match statement:
        case ast.For() | ast.AsyncFor() | ast.While() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return
        case (
            ast.Try(body=inner, orelse=orelse, handlers=handlers)
            | ast.TryStar(body=inner, orelse=orelse, handlers=handlers)
        ):
            yield from _unbounded_gather_calls(inner, ctx)
            yield from _unbounded_gather_calls(orelse, ctx)
            for handler in handlers:
                yield from _unbounded_gather_calls(handler.body, ctx)
        case ast.If(test=test, body=inner, orelse=orelse):
            yield from _unbounded_gathers_in_expr(test, statement, ctx)
            yield from _unbounded_gather_calls(inner, ctx)
            yield from _unbounded_gather_calls(orelse, ctx)
        case ast.With(items=items, body=inner) | ast.AsyncWith(items=items, body=inner):
            for item in items:
                yield from _unbounded_gathers_in_expr(item.context_expr, statement, ctx)
            yield from _unbounded_gather_calls(inner, ctx)
        case ast.Match(subject=subject, cases=cases):
            yield from _unbounded_gathers_in_match(statement, subject, cases, ctx)
        case _:
            yield from _unbounded_gathers_in_simple_stmt(statement, ctx)


def _unbounded_gathers_in_match(
    statement: ast.stmt, subject: ast.expr, cases: Sequence[ast.match_case], ctx: _GatherCheckContext
) -> Iterator[ast.Call]:
    yield from _unbounded_gathers_in_expr(subject, statement, ctx)
    for case in cases:
        if case.guard is not None:
            yield from _unbounded_gathers_in_expr(case.guard, statement, ctx)
        yield from _unbounded_gather_calls(case.body, ctx)


def _unbounded_gathers_in_simple_stmt(statement: ast.stmt, ctx: _GatherCheckContext) -> Iterator[ast.Call]:
    for node in expr_walk_without_nested(statement):
        if (
            isinstance(node, ast.Call)
            and ctx.source_ctx.proof.imported(node.func, "asyncio.gather")
            and _is_unbounded_gather(node, statement, ctx)
        ):
            yield node


def _unbounded_gathers_in_expr(expr: ast.expr, statement: ast.stmt, ctx: _GatherCheckContext) -> Iterator[ast.Call]:
    pending: list[ast.AST] = [expr]
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        if (
            isinstance(node, ast.Call)
            and ctx.source_ctx.proof.imported(node.func, "asyncio.gather")
            and _is_unbounded_gather(node, statement, ctx)
        ):
            yield node
        pending.extend(reversed(children(node)))


def _is_unbounded_gather(gather: ast.Call, statement: ast.stmt, ctx: _GatherCheckContext) -> bool:
    for arg in gather.args:
        if not isinstance(arg, ast.Starred):
            continue
        match arg.value:
            case ast.GeneratorExp() | ast.ListComp() as comp:
                if _is_unbounded_comp(comp, statement, ctx):
                    return True
            case ast.Call() as mapper:
                if _is_unbounded_mapper(mapper, statement, ctx):
                    return True
            case _:
                pass
    return False


def _is_unbounded_comp(comp: ast.GeneratorExp | ast.ListComp, statement: ast.stmt, ctx: _GatherCheckContext) -> bool:
    if contains_await(comp) or any(gen.is_async for gen in comp.generators):
        return False
    elt = _unwrap_task_wrappers(comp.elt, ctx.source_ctx.proof)
    all_targets = {name for gen in comp.generators for name in target_names(gen.target)}
    if (
        not isinstance(elt, ast.Call)
        or _is_excluded_call(elt, ctx)
        or (isinstance(elt.func, ast.Name) and elt.func.id in all_targets)
        or any(is_empty_iterable(gen.iter) for gen in comp.generators)
    ):
        return False
    unbounded_targets: set[str] = set()
    shadowed: set[str] = set()
    for gen in comp.generators:
        if not _has_enumerate_index_cap(gen, ctx.source_ctx) and _is_iter_unbounded(
            gen.iter, statement, ctx.source_ctx, seen=frozenset(shadowed)
        ):
            unbounded_targets.update(target_names(gen.target))
        shadowed.update(target_names(gen.target))
    return bool(unbounded_targets) and _expr_references_any(elt, unbounded_targets)


def _unwrap_task_wrappers(expr: ast.expr, proof: AsyncApiProof) -> ast.expr:
    current = expr
    while isinstance(current, ast.Call) and current.args:
        if is_create_task_call(current, proof) or proof.imported(current.func, "asyncio.wait_for"):
            current = current.args[0]
            continue
        break
    return current


def _has_enumerate_index_cap(gen: ast.comprehension, ctx: FanoutContext) -> bool:
    if not gen.ifs or not _is_enumerate_call(gen.iter, ctx.function, ctx.proof):
        return False
    match gen.target:
        case ast.Tuple(elts=[index_target, *_]) | ast.List(elts=[index_target, *_]):
            index_names = target_names(index_target)
        case _:
            return False
    return bool(index_names) and any(_expr_references_any(cond, index_names) for cond in gen.ifs)


def _is_enumerate_call(expr: ast.expr, function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> bool:
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "enumerate"
        and 1 <= len(expr.args) <= _ENUMERATE_MAX_ARGS
        and not any(isinstance(arg, ast.Starred) for arg in expr.args)
        and _only_kw(expr.keywords, {"start"})
        and is_unshadowed_builtin("enumerate", function, proof)
    )


def _is_unbounded_mapper(mapper: ast.Call, statement: ast.stmt, ctx: _GatherCheckContext) -> bool:
    if any(isinstance(arg, ast.Starred) for arg in mapper.args):
        return False
    if is_map_mapper(mapper, ctx.source_ctx):
        return not _is_excluded_callable(mapper.args[0], ctx) and all(
            _is_iter_unbounded(source, statement, ctx.source_ctx, seen=frozenset()) for source in mapper.args[1:]
        )
    if (
        not mapper.keywords
        and ctx.source_ctx.proof.imported(mapper.func, "itertools.starmap")
        and len(mapper.args) == _STARMAP_ARGS
    ):
        return not _is_excluded_callable(mapper.args[0], ctx) and _is_iter_unbounded(
            mapper.args[1], statement, ctx.source_ctx, seen=frozenset()
        )
    return False


def _is_excluded_call(call: ast.Call, ctx: _GatherCheckContext) -> bool:
    return ctx.source_ctx.proof.imported(call.func, "asyncio.shield") or _is_excluded_callable(call.func, ctx)


def _is_excluded_callable(func: ast.expr, ctx: _GatherCheckContext) -> bool:
    if ctx.source_ctx.proof.imported(func, "asyncio.shield"):
        return True
    match func:
        case ast.Attribute(attr=attr) if attr in _EXCLUDED_METHODS:
            return True
        case ast.Attribute(value=ast.Name() as receiver, attr=attr) if (
            ctx.source_ctx.receiver_param is not None
            and attr in ctx.guarded_methods
            and ctx.source_ctx.proof.provenance.binding(receiver.id, receiver) is ctx.source_ctx.receiver_param
        ):
            return True
        case ast.Name(id=name) if ctx.guarded_functions:
            binding = ctx.source_ctx.proof.provenance.binding(name, func)
            return isinstance(binding, ast.AsyncFunctionDef) and binding in ctx.guarded_functions
        case _:
            return False


def _is_iter_unbounded(expr: ast.expr, statement: ast.stmt, ctx: FanoutContext, *, seen: frozenset[str]) -> bool:
    sources = _unwrap_iter_sources(expr, ctx.function, ctx.proof)
    if not sources or any(is_empty_iterable(source) for source in sources):
        return False
    checked_names: set[str] = set()
    for source in sources:
        if isinstance(source, ast.Name):
            if source.id in checked_names:
                continue
            checked_names.add(source.id)
        if not is_strict_unbounded_source(source, statement, ctx, seen=seen):
            return False
    return True


def _unwrap_iter_sources(expr: ast.expr, function: ast.AsyncFunctionDef, proof: AsyncApiProof) -> tuple[ast.expr, ...]:
    leaves: list[ast.expr] = []
    pending: list[ast.expr] = [expr]
    while pending:
        current = pending.pop()
        unwrapped = _unwrap_one_iter_step(current, function, proof)
        if unwrapped is None:
            leaves.append(current)
        else:
            pending.extend(reversed(unwrapped))
    return tuple(leaves)


def _unwrap_one_iter_step(
    expr: ast.expr, function: ast.AsyncFunctionDef, proof: AsyncApiProof
) -> Sequence[ast.expr] | None:
    if (
        not isinstance(expr, ast.Call)
        or not isinstance(expr.func, ast.Name)
        or expr.func.id not in _UNWRAP_BUILTINS
        or any(isinstance(arg, ast.Starred) for arg in expr.args)
        or not is_unshadowed_builtin(expr.func.id, function, proof)
    ):
        return None
    name = expr.func.id
    if name == "enumerate" and 1 <= len(expr.args) <= _ENUMERATE_MAX_ARGS and _only_kw(expr.keywords, {"start"}):
        return (expr.args[0],)
    if name == "zip" and expr.args and _only_kw(expr.keywords, {"strict"}):
        return expr.args
    if name in _NON_SHRINKING_WRAPPERS and len(expr.args) == 1 and _wrapper_keywords_ok(name, expr.keywords):
        return (expr.args[0],)
    return None


def _only_kw(keywords: Sequence[ast.keyword], allowed: Collection[str]) -> bool:
    return all(kw.arg in allowed for kw in keywords)


def _wrapper_keywords_ok(name: str, keywords: Sequence[ast.keyword]) -> bool:
    return not keywords or (name == "sorted" and _only_kw(keywords, {"key", "reverse"}))


def _expr_references_any(root: ast.AST, names: Collection[str]) -> bool:
    pending: list[ast.AST] = [root]
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        if isinstance(node, ast.Name) and node.id in names:
            return True
        pending.extend(children(node))
    return False
