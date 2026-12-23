from __future__ import annotations

import ast
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, has_own_yield, walk as walk_ast
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._store_writes import (
    StoreOwners,
    bulk_key,
    collection_method,
    compatible_collection_pair,
    depends_on_target,
    discarded_call,
    is_task_group_binding,
    known_single_iteration,
    method_parameters,
    methods,
    own_nodes,
    read_pair,
)


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._store_writes import Function


_CONTRACT = "class UserStore:\n    async def upsert(self, user: UserInput) -> User:\n        ...\n    async def upsert_many(self, users: list[UserInput]) -> list[User]:\n        ...\n"
_READ_CONTRACT = "class UserStore:\n    async def get(self, key: str) -> User | None:\n        ...\n    async def get_many(self, keys: list[str]) -> list[User]:\n        ...\n"
_WRITE_PAIRS: Final[Mapping[str, str]] = MappingProxyType(
    {name: name + "_many" for name in ("upsert", "create", "insert", "update", "delete")}
)
_READ_BULK_NAMES = ("get_many", "get_by_ids")
_BULK_NAMES = frozenset((*_WRITE_PAIRS.values(), *_READ_BULK_NAMES))


@dataclass(frozen=True, slots=True)
class _BulkCandidate:
    call: ast.Call
    bulk_name: str
    fan_out: bool = False
    singleton_batch: bool = False


@dataclass(frozen=True, slots=True)
class _CallShape:
    call: ast.Call
    awaited: bool
    target: ast.expr


@final
class PreferBulkUpsert(ProjectRule):
    id = "prefer-bulk-upsert"
    code = "SARJ516"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use declared compatible bulk APIs for repeated singleton reads and writes.",
        rationale="Serial singleton calls and eager coroutine fan-out can repeat database or remote work. A source-declared compatible bulk API identifies an opportunity to review batching, including bulk implementations that repeat backend singleton calls.",
        remediation="Collect inputs and use the declared bulk API in bounded batches after reviewing missing rows, cardinality, duplicate keys, ordering, failure atomicity, concurrency, cancellation, backpressure, tenant scope, and transaction or snapshot behavior. Preserve deliberately per-row transactions or effects with an exact suppression.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Synchronous for loops require one discarded singleton call. List/dict comprehensions require one synchronous generator and a value consisting solely of the singleton call. Writes use compatible upsert/create/insert/update/delete and corresponding *_many pairs; get uses get_many or get_by_ids. Await mode must match the declared method.",
            "Eager fan-out requires a directly awaited, import-proven stdlib asyncio.gather with one starred list/generator comprehension, a raw async singleton element, no filters, additional calls or keywords, and an async compatible bulk peer. TaskGroup, task factories and opaque scheduling are excluded. Concurrency, failure, cancellation and backpressure require review.",
            "Receivers must resolve to typed parameters or constructor-injected attributes. Signatures require one required input and matching scalar/collection input types. Other parameters are shared context only when the bulk method declares each with the same name, type and position, and the call passes each as a loop-invariant name or attribute. Writes retain matching scalar/collection output types. Read output may be T or T | None/Optional[T] versus list/Sequence[T] or dict/Mapping[K, T], with K matching the input key type. Missing-row placeholders, duplicate keys, cardinality and request order require review.",
            "Annotated first-party imports use the project index; unresolved, inherited, overloaded, decorated, rebound, reassigned and dynamic contracts are excluded, as are explicit metaclasses and class keywords. Unknown backend APIs and dictionary/cache joins do not prove a batch opportunity.",
            "Other result-dependent loops, filtered/nested comprehensions, async streams, loop else clauses, extra effects and per-row exception or transaction blocks are excluded. Batch atomicity and tenant/auth or snapshot behavior require review; this remains a warning without an autofix.",
            "An explicit one-item list/tuple passed to a declared CRUD/read bulk collection parameter is also checked in synchronous for loops, including result-dependent/effectful bodies and one directly awaited same-class private helper. Inputs must retain their loop-target or helper-parameter binding. Helpers are not followed recursively; deferred scopes, comprehensions, yielding/decorated/replaced helpers, terminal loops, unknown contracts and multiple context parameters are excluded. Intentional per-row transactions require an exact suppression at the bulk call.",
            "Maintained tests are checked; generated/vendor sources are excluded. A bulk method is not invented when none is declared.",
        ),
        examples={
            "singleton-bulk-input": RuleExample(
                scenario="singleton-bulk-input",
                title="A bulk method called with one item still repeats the backend operation",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": _CONTRACT
                    + "async def save(store: UserStore, users):\n    for user in users:\n        saved = await store.upsert_many([user])\n        record(saved)\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "collected-bulk-input": RuleExample(
                scenario="singleton-bulk-input",
                title="Collect inputs before the bulk call",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": _CONTRACT
                    + "async def save(store: UserStore, users):\n    saved = await store.upsert_many(users)\n    record(saved)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "serial-upserts": RuleExample(
                title="Collect writes for an available bulk command",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": _CONTRACT
                    + "async def save(store: UserStore, users: list[UserInput]):\n    for user in users:\n        await store.upsert(user)\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "bulk-upsert": RuleExample(
                title="Use the existing bulk command",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": _CONTRACT
                    + "async def save(store: UserStore, users: list[UserInput]):\n    await store.upsert_many(users)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "read-comprehension": RuleExample(
                scenario="read-comprehension",
                title="Review repeated reads against an available bulk API",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": _READ_CONTRACT
                    + "async def load(store: UserStore, keys: list[str]):\n    return [await store.get(key) for key in keys]\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "bulk-read": RuleExample(
                scenario="read-comprehension",
                title="Read the batch after reviewing missing rows and ordering",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": _READ_CONTRACT
                    + "async def load(store: UserStore, keys: list[str]):\n    return await store.get_many(keys)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "write-comprehension": RuleExample(
                scenario="write-comprehension",
                title="Review a comprehension of singleton writes",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": _CONTRACT
                    + "async def save(store: UserStore, users: list[UserInput]):\n    return [await store.upsert(user) for user in users]\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "bulk-write-results": RuleExample(
                scenario="write-comprehension",
                title="Return bulk results after reviewing cardinality and failures",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": _CONTRACT
                    + "async def save(store: UserStore, users: list[UserInput]):\n    return await store.upsert_many(users)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "eager-read-fanout": RuleExample(
                scenario="async-fanout",
                title="Concurrency still schedules one operation per input",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "import asyncio\n"
                    + _READ_CONTRACT
                    + "async def load(store: UserStore, keys: list[str]):\n    return await asyncio.gather(*(store.get(key) for key in keys))\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "bulk-read-without-fanout": RuleExample(
                scenario="async-fanout",
                title="Use bounded bulk reads after reviewing concurrency and failures",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": _READ_CONTRACT
                    + "async def load(store: UserStore, keys: list[str]):\n    return await store.get_many(keys)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or not any(name in context.symbol_source for name in (*_WRITE_PAIRS, "get"))
            or context.tree is None
        ):
            return []
        owners = StoreOwners(context)
        if owners.provenance.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        reported: set[ast.Call] = set()
        for match in _bulk_candidates(owners):
            call, bulk_name = match.call, match.bulk_name
            if call in reported or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            reported.add(call)
            detail = (
                f"Repeated `{bulk_name}` receives one item per loop iteration"
                if match.singleton_batch
                else f"This {'fan-out' if match.fan_out else 'serial'} {call.func.attr if isinstance(call.func, ast.Attribute) else 'singleton call'} has a declared compatible `{bulk_name}`"
            )
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=f"{detail}; review bounded batching while preserving missing rows, cardinality, order, duplicate-key, atomicity, concurrency, failure, cancellation, backpressure, tenant, and transaction semantics.",
                )
            )
        return findings


def _bulk_candidates(owners: StoreOwners) -> list[_BulkCandidate]:
    candidates: list[_BulkCandidate] = []
    for node in owners.context.nodes(ast.For, ast.ListComp, ast.DictComp, ast.Await):
        if candidate := _bulk_candidate(node, owners):
            candidates.append(candidate)
        if isinstance(node, ast.For):
            candidates.extend(_singleton_bulk_calls(node, owners))
    return candidates


def _singleton_bulk_calls(loop: ast.For, owners: StoreOwners) -> list[_BulkCandidate]:
    if (
        loop.orelse
        or known_single_iteration(loop.iter)
        or any(isinstance(node, ast.Break | ast.Return | ast.Raise) for node in own_nodes(loop))
    ):
        return []
    inputs = {
        node.id: node
        for node in walk_ast(loop.target)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }
    candidates: list[_BulkCandidate] = []
    for call in _eager_calls(loop):
        if candidate := _singleton_bulk_call(call, inputs, owners):
            candidates.append(candidate)
        candidates.extend(_helper_bulk_calls(call, inputs, owners))
    return candidates


def _helper_bulk_calls(
    call: ast.Call, inputs: Mapping[str, ast.Name | ast.arg], owners: StoreOwners
) -> list[_BulkCandidate]:
    helper = _private_helper(call, owners)
    if helper is None or (arguments := _method_arguments(call, helper)) is None:
        return []
    parameters = {parameter.arg: parameter for parameter in method_parameters(helper) or ()}
    dependent = {
        name: parameters[name] for name, argument in arguments.items() if _reads_inputs(argument, inputs, owners)
    }
    if not dependent:
        return []
    return [
        candidate
        for inner in _eager_calls(helper)
        if (candidate := _singleton_bulk_call(inner, dependent, owners)) is not None
    ]


def _eager_calls(root: ast.AST) -> list[ast.Call]:
    pending = list(child_nodes(root))
    calls: list[ast.Call] = []
    while pending:
        node = pending.pop()
        match node:
            case (
                ast.FunctionDef()
                | ast.AsyncFunctionDef()
                | ast.ClassDef()
                | ast.Lambda()
                | ast.GeneratorExp()
                | ast.ListComp()
                | ast.SetComp()
                | ast.DictComp()
            ):
                continue
            case ast.Call():
                calls.append(node)
            case _:
                pass
        pending.extend(child_nodes(node))
    return calls


def _reads_inputs(expression: ast.expr, inputs: Mapping[str, ast.Name | ast.arg], owners: StoreOwners) -> bool:
    return any(
        isinstance(node, ast.Name)
        and isinstance(node.ctx, ast.Load)
        and node.id in inputs
        and owners.provenance.binding(node.id, node) is inputs[node.id]
        for node in own_nodes(expression)
    )


def _singleton_bulk_call(
    call: ast.Call, inputs: Mapping[str, ast.Name | ast.arg], owners: StoreOwners
) -> _BulkCandidate | None:
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _BULK_NAMES:
        return None
    owner = owners.receiver(call.func.value, call)
    method = collection_method(*owner, call.func.attr) if owner is not None else None
    if method is None or has_own_yield(method):
        return None
    if isinstance(method, ast.AsyncFunctionDef) != isinstance(owners.context.parents.get(call), ast.Await):
        return None
    arguments = _method_arguments(call, method)
    argument = next(iter(arguments.values())) if arguments else None
    if not isinstance(argument, ast.List | ast.Tuple) or len(argument.elts) != 1:
        return None
    item = argument.elts[0]
    if isinstance(item, ast.Starred) or not _reads_inputs(item, inputs, owners):
        return None
    return _BulkCandidate(call, call.func.attr, singleton_batch=True)


def _private_helper(call: ast.Call, owners: StoreOwners) -> Function | None:
    function = call.func
    if (
        not isinstance(function, ast.Attribute)
        or not isinstance(function.value, ast.Name)
        or function.value.id != "self"
    ):
        return None
    if not function.attr.startswith("_") or function.attr.startswith("__"):
        return None
    binding = owners.provenance.binding("self", function.value)
    arguments = owners.context.parents.get(binding) if binding is not None else None
    method = owners.context.parents.get(arguments) if arguments is not None else None
    owner = owners.context.parents.get(method) if method is not None else None
    if (
        not isinstance(binding, ast.arg)
        or not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
        or not isinstance(owner, ast.ClassDef)
    ):
        return None
    if (
        [*method.args.posonlyargs, *method.args.args][:1] != [binding]
        or owner.keywords
        or owner.decorator_list
        or owner.name in owners.provenance.mutated
    ):
        return None
    helper = methods(owner).get(function.attr)
    if (
        helper is None
        or helper.decorator_list
        or has_own_yield(helper)
        or owners.instance_member_replaced(owner, function.attr)
    ):
        return None
    if isinstance(helper, ast.AsyncFunctionDef) != isinstance(owners.context.parents.get(call), ast.Await):
        return None
    return helper


def _method_arguments(call: ast.Call, helper: Function) -> dict[str, ast.expr] | None:
    parameters = method_parameters(helper)
    positional = [*helper.args.posonlyargs, *helper.args.args][1:]
    if parameters is None or len(call.args) > len(positional) or any(isinstance(arg, ast.Starred) for arg in call.args):
        return None
    values = {parameter.arg: value for parameter, value in zip(positional, call.args, strict=False)}
    names = {parameter.arg for parameter in parameters}
    positional_only = {parameter.arg for parameter in helper.args.posonlyargs}
    for keyword in call.keywords:
        if keyword.arg is None or keyword.arg not in names or keyword.arg in values or keyword.arg in positional_only:
            return None
        values[keyword.arg] = keyword.value
    return values if values.keys() == names else None


def _bulk_candidate(
    node: ast.For | ast.ListComp | ast.DictComp | ast.Await, owners: StoreOwners
) -> _BulkCandidate | None:
    match node:
        case ast.For():
            if (task_group := _task_group_for_candidate(node, owners)) is not None:
                return task_group
            candidate = discarded_call(node)
            if candidate is None:
                return None
            call, awaited = candidate
            if (
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "get"
                and (not _isolated_call(node, call) or not _simple_target(node.target))
            ):
                return None
            return _shape_candidate(_CallShape(call, awaited, node.target), owners)
        case ast.Await():
            return _gather_candidate(node, owners)
        case _:
            if (task_group := _task_group_comp_candidate(node, owners)) is not None:
                return task_group
            shape = _comprehension_shape(node)
            return _shape_candidate(shape, owners) if shape is not None else None


def _shape_candidate(shape: _CallShape, owners: StoreOwners, *, fan_out: bool = False) -> _BulkCandidate | None:
    call = shape.call
    if not isinstance(call.func, ast.Attribute):
        return None
    owner = owners.receiver(call.func.value, call)
    if owner is None:
        return None
    names = _READ_BULK_NAMES if call.func.attr == "get" else (_WRITE_PAIRS.get(call.func.attr),)
    for bulk_name in names:
        if bulk_name is None:
            continue
        pair = (
            read_pair(*owner, bulk_name, shared_context=True)
            if call.func.attr == "get"
            else compatible_collection_pair(*owner, call.func.attr, bulk_name, shared_context=True)
        )
        if pair is None:
            continue
        if fan_out and (has_own_yield(pair.singleton) or has_own_yield(pair.bulk)):
            continue
        if _call_binds(shape, pair.singleton, pair.bulk, fan_out=fan_out):
            return _BulkCandidate(call, bulk_name, fan_out)
    return None


def _call_binds(shape: _CallShape, singleton: Function, bulk: Function, *, fan_out: bool) -> bool:
    if isinstance(singleton, ast.AsyncFunctionDef) != (shape.awaited or fan_out):
        return False
    parameters = method_parameters(singleton)
    key = bulk_key(singleton, bulk, shared_context=True)
    arguments = _method_arguments(shape.call, singleton)
    if parameters is None or key is None or arguments is None:
        return False
    return all(
        depends_on_target(arguments[parameter.arg], shape.target)
        if index == key
        else _passed_through(arguments[parameter.arg], shape.target)
        for index, parameter in enumerate(parameters)
    )


def _passed_through(argument: ast.expr, target: ast.expr) -> bool:
    match argument:
        case ast.Constant():
            return True
        case ast.Tuple(elts=elts):
            return all(not isinstance(elt, ast.Starred) and _passed_through(elt, target) for elt in elts)
        case _:
            reference = argument
            while isinstance(reference, ast.Attribute):
                reference = reference.value
            return isinstance(reference, ast.Name) and not depends_on_target(argument, target)


def _comprehension_shape(node: ast.ListComp | ast.DictComp | ast.GeneratorExp) -> _CallShape | None:
    if len(node.generators) != 1:
        return None
    generator = node.generators[0]
    if generator.is_async or generator.ifs or known_single_iteration(generator.iter):
        return None
    value = node.value if isinstance(node, ast.DictComp) else node.elt
    awaited = isinstance(value, ast.Await)
    call = value.value if awaited else value
    if not isinstance(call, ast.Call) or not _isolated_call(node, call):
        return None
    if not _simple_target(generator.target):
        return None
    return _CallShape(call, awaited, generator.target)


def _simple_target(target: ast.expr) -> bool:
    return not any(isinstance(child, ast.Attribute | ast.Subscript) for child in walk_ast(target))


def _isolated_call(node: ast.AST, call: ast.Call, *, allowed: ast.Call | None = None) -> bool:
    return not any(
        (isinstance(child, ast.Call) and child is not call and child is not allowed)
        or (isinstance(child, ast.Await) and child.value is not call)
        or isinstance(child, ast.NamedExpr | ast.Lambda)
        or (isinstance(child, ast.ListComp | ast.DictComp | ast.SetComp | ast.GeneratorExp) and child is not node)
        for child in walk_ast(node)
    )


def _task_group_for_candidate(node: ast.For, owners: StoreOwners) -> _BulkCandidate | None:
    if node.orelse or known_single_iteration(node.iter) or len(node.body) != 1 or not _simple_target(node.target):
        return None
    statement = node.body[0]
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return None
    outer = statement.value
    inner = _task_group_scheduled_call(outer, owners)
    if inner is None or not _isolated_call(node, inner, allowed=outer):
        return None
    return _shape_candidate(_CallShape(inner, awaited=False, target=node.target), owners, fan_out=True)


def _task_group_comp_candidate(node: ast.ListComp | ast.DictComp, owners: StoreOwners) -> _BulkCandidate | None:
    if len(node.generators) != 1:
        return None
    generator = node.generators[0]
    if (
        generator.is_async
        or generator.ifs
        or known_single_iteration(generator.iter)
        or not _simple_target(generator.target)
    ):
        return None
    outer = node.value if isinstance(node, ast.DictComp) else node.elt
    if not isinstance(outer, ast.Call):
        return None
    inner = _task_group_scheduled_call(outer, owners)
    if inner is None or not _isolated_call(node, inner, allowed=outer):
        return None
    return _shape_candidate(_CallShape(inner, awaited=False, target=generator.target), owners, fan_out=True)


def _task_group_scheduled_call(call: ast.Call, owners: StoreOwners) -> ast.Call | None:
    match call:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id=group_name), attr="create_task"),
            args=[ast.Call() as inner],
            keywords=[],
        ) if is_task_group_binding(group_name, call, owners):
            return inner
        case _:
            return None


def _gather_candidate(node: ast.Await, owners: StoreOwners) -> _BulkCandidate | None:
    call = node.value
    if (
        not isinstance(call, ast.Call)
        or call.keywords
        or len(call.args) != 1
        or not isinstance(call.args[0], ast.Starred)
        or not isinstance(comprehension := call.args[0].value, ast.ListComp | ast.GeneratorExp)
    ):
        return None
    shape = _comprehension_shape(comprehension)
    if shape is None or any(isinstance(child, ast.Await) for child in walk_ast(comprehension)):
        return None
    if not _stdlib_gather(call.func, owners) or not _gather_namespace_untouched(owners):
        return None
    return _shape_candidate(shape, owners, fan_out=True)


def _stdlib_gather(function: ast.expr, owners: StoreOwners) -> bool:
    root = function.value if isinstance(function, ast.Attribute) else function
    if not isinstance(root, ast.Name) or owners.provenance.wildcard:
        return False
    binding = owners.provenance.runtime_binding(root.id, function)
    return (
        isinstance(binding, ast.alias)
        and import_name_for_binding(function, binding, owners.context.parents.get(binding)) == "asyncio.gather"
    )


def _gather_namespace_untouched(owners: StoreOwners) -> bool:
    for node in owners.context.nodes(ast.Name, ast.Attribute):
        parent = owners.context.parents.get(node)
        for qualified in _gather_import_references(node, owners):
            if qualified == "asyncio":
                if isinstance(parent, ast.Attribute) and parent.value is node and not parent.attr.startswith("__"):
                    continue
            elif qualified == "asyncio.gather" and isinstance(parent, ast.Call) and parent.func is node:
                continue
            return False
    return True


def _gather_import_references(node: ast.Name | ast.Attribute, owners: StoreOwners) -> tuple[str, ...]:
    root: ast.expr = node
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return ()
    provenance = owners.provenance
    bindings = provenance.runtime_bindings.lookup(provenance.scope(root), root.id)
    if bindings is None:
        bindings = tuple(binding for names in provenance.bindings.values() for binding in names.get(root.id, ()))
    return tuple(
        qualified
        for binding in bindings
        if isinstance(binding, ast.alias)
        and (qualified := import_name_for_binding(node, binding, owners.context.parents.get(binding)))
        in {"asyncio", "asyncio.gather"}
    )
