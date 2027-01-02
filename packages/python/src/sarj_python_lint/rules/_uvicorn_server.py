import ast
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import (
    assigned_names,
    assigned_values,
    dotted_parts,
    enclosing_scope,
    parameters_with_defaults,
    root_name,
)
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory


RUN_TARGETS: Final = frozenset({"uvicorn.run", "uvicorn.main.run"})
CONFIG_TARGETS: Final = frozenset({"uvicorn.Config", "uvicorn.config.Config"})
UVICORN_TARGETS: Final = RUN_TARGETS | CONFIG_TARGETS
LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "::1", "localhost"})
_TYPE_CHECKING_MODULES: Final = frozenset({"typing", "typing_extensions"})
_NON_INIT_FIELD_TYPES: Final = frozenset(
    {
        "typing.ClassVar",
        "typing_extensions.ClassVar",
        "dataclasses.InitVar",
    }
)
_SETDEFAULT_ARGC: Final = 2


@final
@dataclass(frozen=True, slots=True)
class UvicornInvocation:
    call: ast.Call
    options: Mapping[str, tuple[ast.expr, ...]]
    unconditional: frozenset[str]


@final
@dataclass(frozen=True, slots=True)
class _ClassUvicornDefaults:
    class_node: ast.ClassDef
    attributes: frozenset[str]
    positional_field_indices: Mapping[str, int]


@final
@dataclass(frozen=True, slots=True)
class _ImportTarget:
    module: str
    symbol: str | None


@final
@dataclass(frozen=True, slots=True)
class _DictEntry:
    key: str
    value: ast.expr


@final
@dataclass(slots=True)
class _ResolvedDict:
    init_stmt: ast.stmt | None
    options: dict[str, list[ast.expr]]
    unconditional: set[str]


@final
@dataclass(slots=True)
class _PositionalFieldTracker:
    indices: dict[str, int]
    seen: set[str]
    reliable: bool


@final
@dataclass(slots=True)
class _ClassBodyInfo:
    attr_values: dict[str, list[ast.expr]]
    positional_field_indices: dict[str, int]


def public_uvicorn_invocations(context: PythonFileContext) -> list[UvicornInvocation]:
    if (
        "uvicorn" not in context.symbol_source
        or context.tree is None
        or context.generated
        or is_test_path(context.path)
        or is_test_support_path(context.path)
    ):
        return []
    inventory = context.binding_inventory
    if inventory.wildcard:
        return []
    class_defaults = _collect_class_uvicorn_defaults(context, inventory)
    invocations: list[UvicornInvocation] = []
    for call in context.nodes(ast.Call):
        if (
            _is_inactive_branch(call, context.parents, inventory)
            or not _starts_uvicorn(call, context, inventory, class_defaults)
            or (invocation := _resolve_invocation(call, inventory)) is None
            or _is_local_tool(invocation, inventory)
        ):
            continue
        invocations.append(invocation)
    return invocations


def public_uvicorn_calls(context: PythonFileContext) -> list[ast.Call]:
    if (
        "uvicorn" not in context.symbol_source
        or context.tree is None
        or context.generated
        or is_test_path(context.path)
        or is_test_support_path(context.path)
    ):
        return []
    shadowed = ambiguous_import_names(context)
    if "*" in shadowed:
        return []
    return [
        call
        for call in context.nodes(ast.Call)
        if not has_unpacking(call)
        and _legacy_starts_uvicorn(call, context, shadowed)
        and not _legacy_is_local_tool(call, context.tree)
    ]


def has_unpacking(call: ast.Call) -> bool:
    return any(isinstance(argument, ast.Starred) for argument in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    )


def _legacy_starts_uvicorn(call: ast.Call, context: PythonFileContext, shadowed: frozenset[str]) -> bool:
    if _legacy_names_one_of(call.func, UVICORN_TARGETS, context, shadowed):
        return True
    if not isinstance(call.func, ast.Name):
        return False
    name = call.func.id
    match enclosing_scope(context.parents, call, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        case ast.FunctionDef(args=arguments, body=body) | ast.AsyncFunctionDef(args=arguments, body=body):
            stored = assigned_names(node for statement in body for node in walk_ast(statement))
            return name not in set(stored) and any(
                parameter.arg == name
                and default is not None
                and _legacy_names_one_of(default, RUN_TARGETS, context, shadowed)
                for parameter, default in parameters_with_defaults(arguments)
            )
        case _:
            return False


def _legacy_names_one_of(
    node: ast.expr, names: frozenset[str], context: PythonFileContext, shadowed: frozenset[str]
) -> bool:
    return root_name(node) not in shadowed and context.imports.resolved_qualified_name(node) in names


def _legacy_is_local_tool(call: ast.Call, tree: ast.Module) -> bool:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    match options.get("reload"):
        case ast.Constant(value=True):
            return True
        case _:
            pass
    host = call.args[1] if len(call.args) > 1 else options.get("host")
    if host is None:
        return not options.keys() & {"uds", "fd"}
    return _legacy_is_loopback(host, tree)


def _legacy_is_loopback(host: ast.expr, tree: ast.Module) -> bool:
    match host:
        case ast.Constant(value=str(address)):
            return address in LOOPBACK_HOSTS
        case ast.Name(id=name):
            values = [
                value
                for target, value in assigned_values(tree.body)
                if isinstance(target, ast.Name) and target.id == name
            ]
            return bool(values) and all(
                isinstance(value, ast.Constant) and value.value in LOOPBACK_HOSTS for value in values
            )
        case _:
            return False


def _collect_class_uvicorn_defaults(
    context: PythonFileContext,
    inventory: BindingInventory,
) -> Mapping[ast.ClassDef, _ClassUvicornDefaults]:
    result: dict[ast.ClassDef, _ClassUvicornDefaults] = {}
    for cls in context.nodes(ast.ClassDef):
        if (
            cls.bases
            or _is_inactive_branch(cls, context.parents, inventory)
            or (defaults := _extract_class_uvicorn_defaults(cls, inventory)) is None
        ):
            continue
        result[cls] = defaults
    return result


def _extract_class_uvicorn_defaults(
    cls: ast.ClassDef,
    inventory: BindingInventory,
) -> _ClassUvicornDefaults | None:
    body = _scan_class_body(cls, inventory)
    class_bindings = inventory.bindings.get(cls, {})
    candidates = {
        attr
        for attr, values in body.attr_values.items()
        if len(class_bindings.get(attr, ())) == len(values)
        and all(_resolve_uvicorn_target(value, value, inventory) in UVICORN_TARGETS for value in values)
    }
    if not candidates:
        return None
    _discard_method_reassigned_attrs(cls, candidates)
    if not candidates:
        return None
    return _ClassUvicornDefaults(
        class_node=cls,
        attributes=frozenset(candidates),
        positional_field_indices=MappingProxyType(body.positional_field_indices),
    )


def _scan_class_body(cls: ast.ClassDef, inventory: BindingInventory) -> _ClassBodyInfo:
    attr_values: dict[str, list[ast.expr]] = {}
    tracker = _PositionalFieldTracker(indices={}, seen=set(), reliable=not _dataclass_has_kw_only(cls))
    for stmt in cls.body:
        match stmt:
            case ast.AnnAssign(target=ast.Name(id=attr), annotation=ann, value=rhs):
                if tracker.reliable:
                    _record_positional_field(attr, ann, rhs, tracker, inventory)
                if rhs is not None:
                    attr_values.setdefault(attr, []).append(rhs)
            case ast.Assign(targets=[ast.Name(id=attr)], value=rhs):
                attr_values.setdefault(attr, []).append(rhs)
            case _:
                pass
    return _ClassBodyInfo(attr_values=attr_values, positional_field_indices=tracker.indices)


def _dataclass_has_kw_only(cls: ast.ClassDef) -> bool:
    for decorator in cls.decorator_list:
        if isinstance(decorator, ast.Call) and any(
            kw.arg == "kw_only" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False)
            for kw in decorator.keywords
        ):
            return True
    return False


def _record_positional_field(
    attr: str,
    annotation: ast.expr,
    rhs: ast.expr | None,
    tracker: _PositionalFieldTracker,
    inventory: BindingInventory,
) -> None:
    if _is_non_init_field_annotation(annotation, inventory):
        return
    if attr in tracker.seen or isinstance(rhs, ast.Call):
        tracker.reliable = False
        return
    tracker.seen.add(attr)
    tracker.indices[attr] = len(tracker.indices)


def _is_non_init_field_annotation(annotation: ast.expr, inventory: BindingInventory) -> bool:
    target = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    if _resolve_import_expr(target, annotation, inventory) in _NON_INIT_FIELD_TYPES:
        return True
    match target:
        case ast.Name(id="ClassVar" | "InitVar") | ast.Attribute(attr="ClassVar" | "InitVar"):
            return True
        case _:
            return False


def _discard_method_reassigned_attrs(cls: ast.ClassDef, candidates: set[str]) -> None:
    for stmt in cls.body:
        if (
            not isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef)
            or (first_param := _first_method_parameter(stmt)) is None
        ):
            continue
        for node in walk_ast(stmt):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Store | ast.Del)
                and isinstance(node.value, ast.Name)
                and node.value.id == first_param
            ):
                candidates.discard(node.attr)


def _starts_uvicorn(
    call: ast.Call,
    context: PythonFileContext,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> bool:
    if _resolve_uvicorn_target(call.func, call, inventory) in UVICORN_TARGETS:
        return True
    match call.func:
        case ast.Name(id=name):
            return _is_defaulted_uvicorn_parameter(name, call, context.parents, inventory)
        case ast.Attribute(value=ast.Name(id=obj_name), attr=attr_name) if class_defaults:
            return _is_class_default_uvicorn_attr(obj_name, attr_name, call, inventory, class_defaults)
        case _:
            return False


def _is_defaulted_uvicorn_parameter(
    name: str,
    call: ast.Call,
    parents: Mapping[ast.AST, ast.AST],
    inventory: BindingInventory,
) -> bool:
    if name in inventory.external_bindings:
        return False
    scope = enclosing_scope(parents, call, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef))
    match scope:
        case ast.FunctionDef(args=arguments) | ast.AsyncFunctionDef(args=arguments):
            bindings = inventory.bindings.get(scope, {}).get(name, ())
            return len(bindings) == 1 and any(
                parameter is bindings[0]
                and parameter.arg == name
                and default is not None
                and _resolve_uvicorn_target(default, default, inventory) in RUN_TARGETS
                for parameter, default in parameters_with_defaults(arguments)
            )
        case _:
            return False


def _is_class_default_uvicorn_attr(
    obj_name: str,
    attr_name: str,
    call: ast.Call,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> bool:
    if not any(attr_name in info.attributes for info in class_defaults.values()) or (
        obj_name in inventory.external_bindings
    ):
        return False
    immediate_scope = inventory.scope(call)
    if _is_method_self_for_class_default(obj_name, attr_name, immediate_scope, inventory, class_defaults):
        return True
    if (
        _attribute_mutated_in_scope(obj_name, attr_name, immediate_scope, inventory)
        or (binding := _find_single_binding(obj_name, call, inventory)) is None
    ):
        return False
    binding_scope = inventory.scope(binding)
    if binding_scope is not immediate_scope and _attribute_mutated_in_scope(
        obj_name, attr_name, binding_scope, inventory
    ):
        return False
    if isinstance(binding, ast.arg):
        return _param_has_class_default(binding, attr_name, inventory, class_defaults)
    if not isinstance(binding, ast.Name):
        return False
    match inventory.parents.get(binding):
        case ast.Assign(targets=[target], value=rhs) if target is binding:
            return _rhs_yields_class_default(rhs, attr_name, binding, inventory, class_defaults)
        case ast.AnnAssign(target=target, value=rhs) if target is binding and rhs is not None:
            return _rhs_yields_class_default(rhs, attr_name, binding, inventory, class_defaults)
        case _:
            return False


def _is_method_self_for_class_default(
    obj_name: str,
    attr_name: str,
    immediate_scope: ast.AST | None,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> bool:
    if not isinstance(immediate_scope, ast.FunctionDef | ast.AsyncFunctionDef) or _has_staticmethod_decorator(
        immediate_scope
    ):
        return False
    owner = inventory.parents.get(immediate_scope)
    if not isinstance(owner, ast.ClassDef):
        return False
    info = class_defaults.get(owner)
    if info is None or attr_name not in info.attributes or _first_method_parameter(immediate_scope) != obj_name:
        return False
    bindings = inventory.bindings.get(immediate_scope, {}).get(obj_name, ())
    return len(bindings) == 1 and isinstance(bindings[0], ast.arg)


def _has_staticmethod_decorator(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        (isinstance(decorator, ast.Name) and decorator.id == "staticmethod")
        or (isinstance(decorator, ast.Attribute) and decorator.attr == "staticmethod")
        for decorator in method.decorator_list
    )


def _first_method_parameter(method: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    positional = [*method.args.posonlyargs, *method.args.args]
    return positional[0].arg if positional else None


def _attribute_mutated_in_scope(
    obj_name: str,
    attr_name: str,
    scope: ast.AST | None,
    inventory: BindingInventory,
) -> bool:
    if scope is None:
        return False
    return any(
        _scope_is_nested_inside(inventory.scope(read), scope, inventory)
        and isinstance((parent := inventory.parents.get(read)), ast.Attribute)
        and parent.value is read
        and parent.attr == attr_name
        and isinstance(parent.ctx, ast.Store | ast.Del)
        for read in inventory.reads.get(obj_name, ())
    )


def _param_has_class_default(
    param: ast.arg,
    attr_name: str,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> bool:
    fn = inventory.scope(param)
    if (
        param.annotation is None
        or not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef)
        or not _annotation_matches_class_default(param.annotation, attr_name, fn, inventory, class_defaults)
    ):
        return False
    return not any(
        candidate_param is param
        and default is not None
        and _is_direct_class_ctor_call(default, default, inventory, class_defaults)
        and not _rhs_yields_class_default(default, attr_name, default, inventory, class_defaults)
        for candidate_param, default in parameters_with_defaults(fn.args)
    )


def _annotation_matches_class_default(
    annotation: ast.expr,
    attr_name: str,
    use_node: ast.AST,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> bool:
    if (cls_name := _extract_class_name_from_annotation(annotation)) is None:
        return False
    cls = _resolve_class_def(cls_name, use_node, inventory, class_defaults)
    return cls is not None and attr_name in class_defaults[cls].attributes


def _extract_class_name_from_annotation(annotation: ast.expr) -> str | None:
    match annotation:
        case ast.Name(id=name):
            return name
        case ast.BinOp(left=left, op=ast.BitOr(), right=ast.Constant(value=None)):
            return _extract_class_name_from_annotation(left)
        case ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=right):
            return _extract_class_name_from_annotation(right)
        case ast.Subscript(value=ast.Name(id="Optional") | ast.Attribute(attr="Optional"), slice=inner):
            return _extract_class_name_from_annotation(inner)
        case ast.Subscript(
            value=ast.Name(id="Annotated") | ast.Attribute(attr="Annotated"),
            slice=ast.Tuple(elts=[inner, *_]),
        ):
            return _extract_class_name_from_annotation(inner)
        case _:
            return None


def _is_direct_class_ctor_call(
    expr: ast.expr,
    use_node: ast.AST,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> bool:
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and _resolve_class_def(expr.func.id, use_node, inventory, class_defaults) is not None
    )


def _rhs_yields_class_default(
    rhs: ast.expr,
    attr_name: str,
    use_node: ast.AST,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> bool:
    match rhs:
        case ast.Call(func=ast.Name(id=cls_name)):
            if (cls := _resolve_class_def(cls_name, use_node, inventory, class_defaults)) is None:
                return False
            info = class_defaults[cls]
            return attr_name in info.attributes and not _ctor_overrides_attr(rhs, attr_name, info, inventory)
        case ast.Call(func=ast.Attribute(attr="ensure_object"), args=[ast.Name(id=cls_name)], keywords=[]):
            cls = _resolve_class_def(cls_name, use_node, inventory, class_defaults)
            return cls is not None and attr_name in class_defaults[cls].attributes
        case _:
            return False


def _ctor_overrides_attr(
    rhs: ast.Call,
    attr_name: str,
    info: _ClassUvicornDefaults,
    inventory: BindingInventory,
) -> bool:
    if has_unpacking(rhs) or any(
        kw.arg == attr_name and _resolve_uvicorn_target(kw.value, kw.value, inventory) not in UVICORN_TARGETS
        for kw in rhs.keywords
    ):
        return True
    if not rhs.args:
        return False
    field_idx = info.positional_field_indices.get(attr_name)
    return field_idx is None or len(rhs.args) > field_idx


def _resolve_class_def(
    name: str,
    use_node: ast.AST,
    inventory: BindingInventory,
    class_defaults: Mapping[ast.ClassDef, _ClassUvicornDefaults],
) -> ast.ClassDef | None:
    binding = _find_single_binding(name, use_node, inventory)
    if isinstance(binding, ast.ClassDef) and binding in class_defaults:
        return binding
    return None


def _find_single_binding(name: str, use_node: ast.AST, inventory: BindingInventory) -> ast.AST | None:
    if name in inventory.external_bindings:
        return None
    immediate = inventory.scope(use_node)
    scope = immediate
    while scope is not None:
        if (not isinstance(scope, ast.ClassDef) or scope is immediate) and name in inventory.bindings.get(scope, {}):
            bindings = inventory.bindings[scope][name]
            return bindings[0] if len(bindings) == 1 else None
        scope = inventory.scope(scope)
    return None


def _resolve_uvicorn_target(expr: ast.expr, use_node: ast.AST, inventory: BindingInventory) -> str | None:
    return _resolve_import_expr(expr, use_node, inventory)


def _resolve_import_expr(expr: ast.expr, use_node: ast.AST, inventory: BindingInventory) -> str | None:
    if (parts := dotted_parts(expr)) is None:
        return None
    root, attrs = parts[0], parts[1:]
    if root in inventory.external_bindings:
        return None
    immediate = inventory.scope(use_node)
    scope = immediate
    while scope is not None:
        if (not isinstance(scope, ast.ClassDef) or scope is immediate) and root in inventory.bindings.get(scope, {}):
            return _resolve_import_bindings(inventory.bindings[scope][root], attrs, inventory)
        scope = inventory.scope(scope)
    return None


def _resolve_import_bindings(
    bindings: tuple[ast.AST, ...],
    attrs: tuple[str, ...],
    inventory: BindingInventory,
) -> str | None:
    targets: set[_ImportTarget] = set()
    for binding in bindings:
        if not isinstance(binding, ast.alias):
            return None
        parent = inventory.parents.get(binding)
        if parent is None or _is_inactive_branch(parent, inventory.parents, inventory):
            continue
        match parent:
            case ast.Import():
                module = binding.name if binding.asname is not None else binding.name.partition(".")[0]
                targets.add(_ImportTarget(module=module, symbol=None))
            case ast.ImportFrom(module=str() as module, level=0) if binding.name != "*":
                targets.add(_ImportTarget(module=module, symbol=binding.name))
            case _:
                return None
    if len(targets) != 1:
        return None
    target = next(iter(targets))
    if target.symbol is None:
        return ".".join((target.module, *attrs)) if attrs else None
    return ".".join((target.module, target.symbol, *attrs))


def _resolve_invocation(call: ast.Call, inventory: BindingInventory) -> UvicornInvocation | None:
    if any(isinstance(argument, ast.Starred) for argument in call.args):
        return None
    options: dict[str, list[ast.expr]] = {}
    unconditional: set[str] = set()
    for keyword in call.keywords:
        if keyword.arg is not None:
            continue
        if (unpacked := _resolve_unpacked_dict(keyword.value, call, inventory)) is None:
            return None
        for key, values in unpacked.options.items():
            options.setdefault(key, []).extend(values)
        unconditional.update(unpacked.unconditional)
    for keyword in call.keywords:
        if keyword.arg is not None:
            options[keyword.arg] = [keyword.value]
            unconditional.add(keyword.arg)
    return UvicornInvocation(
        call=call,
        options=MappingProxyType({key: tuple(values) for key, values in options.items()}),
        unconditional=frozenset(unconditional),
    )


def _resolve_unpacked_dict(
    expr: ast.expr,
    call: ast.Call,
    inventory: BindingInventory,
) -> _ResolvedDict | None:
    if isinstance(expr, ast.Dict):
        if (literal := _literal_dict_entries(expr)) is None:
            return None
        return _ResolvedDict(
            init_stmt=None,
            options={entry.key: [entry.value] for entry in literal},
            unconditional={entry.key for entry in literal},
        )
    if (
        not isinstance(expr, ast.Name)
        or expr.id in inventory.external_bindings
        or (scope := inventory.scope(call)) is None
        or (resolved := _initial_resolved_dict(expr.id, scope, call, inventory)) is None
        or not _apply_dict_reads(expr, scope, call, inventory, resolved)
    ):
        return None
    return resolved


def _initial_resolved_dict(
    var: str,
    scope: ast.AST,
    call: ast.Call,
    inventory: BindingInventory,
) -> _ResolvedDict | None:
    if (
        (init_stmt := _init_literal_dict_stmt(var, scope, call, inventory)) is None
        or (init_dict := _stmt_dict_value(init_stmt)) is None
        or (literal := _literal_dict_entries(init_dict)) is None
    ):
        return None
    return _ResolvedDict(
        init_stmt=init_stmt,
        options={entry.key: [entry.value] for entry in literal},
        unconditional={entry.key for entry in literal},
    )


def _init_literal_dict_stmt(
    var: str,
    scope: ast.AST,
    call: ast.Call,
    inventory: BindingInventory,
) -> ast.stmt | None:
    bindings = inventory.bindings.get(scope, {}).get(var, ())
    if len(bindings) != 1 or not isinstance(bindings[0], ast.Name):
        return None
    binding = bindings[0]
    init_stmt = inventory.parents.get(binding)
    match init_stmt:
        case ast.Assign(targets=[target], value=ast.Dict()) if target is binding:
            return init_stmt if _dominates_statement(init_stmt, call, inventory.parents) else None
        case ast.AnnAssign(target=target, value=ast.Dict()) if target is binding:
            return init_stmt if _dominates_statement(init_stmt, call, inventory.parents) else None
        case _:
            return None


def _stmt_dict_value(stmt: ast.stmt) -> ast.Dict | None:
    match stmt:
        case ast.Assign(value=ast.Dict() as value) | ast.AnnAssign(value=ast.Dict() as value):
            return value
        case _:
            return None


def _apply_dict_reads(
    expr: ast.Name,
    scope: ast.AST,
    call: ast.Call,
    inventory: BindingInventory,
    resolved: _ResolvedDict,
) -> bool:
    same_scope_reads: list[ast.Name] = []
    for read in inventory.reads.get(expr.id, ()):
        if read is expr:
            continue
        read_scope = inventory.scope(read)
        if read_scope is not scope:
            if _scope_is_nested_inside(read_scope, scope, inventory):
                return False
            continue
        same_scope_reads.append(read)
    same_scope_reads.sort(key=lambda node: (node.lineno, node.col_offset))
    return all(_apply_dict_mutation(read, call, inventory, resolved) for read in same_scope_reads)


def _scope_is_nested_inside(candidate: ast.AST | None, ancestor: ast.AST, inventory: BindingInventory) -> bool:
    current = candidate
    while current is not None:
        if current is ancestor:
            return True
        current = inventory.scope(current)
    return False


def _apply_dict_mutation(
    read: ast.Name,
    call: ast.Call,
    inventory: BindingInventory,
    resolved: _ResolvedDict,
) -> bool:
    match inventory.parents.get(read):
        case ast.Subscript(value=value, slice=ast.Constant(value=str(key)), ctx=ast.Store()) as sub if value is read:
            return _apply_subscript_mutation(sub, key, call, inventory, resolved)
        case ast.Attribute(value=value, attr="update") as attr if value is read:
            return _apply_update_mutation(attr, call, inventory, resolved)
        case ast.Attribute(value=value, attr="setdefault") as attr if value is read:
            return _apply_setdefault_mutation(attr, call, inventory, resolved)
        case _:
            return False


def _apply_subscript_mutation(
    sub: ast.Subscript,
    key: str,
    call: ast.Call,
    inventory: BindingInventory,
    resolved: _ResolvedDict,
) -> bool:
    stmt = inventory.parents.get(sub)
    if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and stmt.targets[0] is sub):
        return False
    if _dominates_statement(stmt, call, inventory.parents):
        resolved.options[key] = [stmt.value]
        resolved.unconditional.add(key)
    elif resolved.init_stmt is not None and _mutation_reaches_call(stmt, resolved.init_stmt, call, inventory.parents):
        resolved.options.setdefault(key, []).append(stmt.value)
    return True


def _apply_update_mutation(
    attr: ast.Attribute,
    call: ast.Call,
    inventory: BindingInventory,
    resolved: _ResolvedDict,
) -> bool:
    method_call = inventory.parents.get(attr)
    if not isinstance(method_call, ast.Call) or method_call.func is not attr:
        return False
    stmt = inventory.parents.get(method_call)
    if not isinstance(stmt, ast.Expr) or (entries := _dict_update_entries(method_call)) is None:
        return False
    is_uncond = _dominates_statement(stmt, call, inventory.parents)
    if is_uncond or (
        resolved.init_stmt is not None and _mutation_reaches_call(stmt, resolved.init_stmt, call, inventory.parents)
    ):
        for entry in entries:
            if is_uncond:
                resolved.options[entry.key] = [entry.value]
                resolved.unconditional.add(entry.key)
            else:
                resolved.options.setdefault(entry.key, []).append(entry.value)
    return True


def _apply_setdefault_mutation(
    attr: ast.Attribute,
    call: ast.Call,
    inventory: BindingInventory,
    resolved: _ResolvedDict,
) -> bool:
    method_call = inventory.parents.get(attr)
    if not isinstance(method_call, ast.Call) or method_call.func is not attr:
        return False
    stmt = inventory.parents.get(method_call)
    if (
        not isinstance(stmt, ast.Expr)
        or len(method_call.args) != _SETDEFAULT_ARGC
        or method_call.keywords
        or not isinstance(method_call.args[0], ast.Constant)
        or not isinstance(method_call.args[0].value, str)
    ):
        return False
    key = method_call.args[0].value
    is_uncond = _dominates_statement(stmt, call, inventory.parents)
    if (
        is_uncond
        or (
            resolved.init_stmt is not None and _mutation_reaches_call(stmt, resolved.init_stmt, call, inventory.parents)
        )
    ) and key not in resolved.unconditional:
        resolved.options.setdefault(key, []).append(method_call.args[1])
        if is_uncond:
            resolved.unconditional.add(key)
    return True


def _dict_update_entries(call: ast.Call) -> list[_DictEntry] | None:
    if len(call.args) > 1:
        return None
    entries: list[_DictEntry] = []
    if len(call.args) == 1:
        arg = call.args[0]
        if not isinstance(arg, ast.Dict) or (literal := _literal_dict_entries(arg)) is None:
            return None
        entries.extend(literal)
    for kw in call.keywords:
        if kw.arg is None:
            return None
        entries.append(_DictEntry(key=kw.arg, value=kw.value))
    return entries


def _literal_dict_entries(node: ast.Dict) -> list[_DictEntry] | None:
    entries: list[_DictEntry] = []
    for key, value in zip(node.keys, node.values, strict=True):
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            return None
        entries.append(_DictEntry(key=key.value, value=value))
    return entries


def _dominates_statement(stmt: ast.AST, target: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if not isinstance(stmt, ast.stmt) or (stmt_parent := parents.get(stmt)) is None:
        return False
    current: ast.AST | None = target
    while current is not None:
        parent = parents.get(current)
        if parent is stmt_parent:
            if not isinstance(current, ast.stmt):
                return False
            for block in _child_statement_lists(stmt_parent):
                if stmt in block and current in block:
                    return block.index(stmt) < block.index(current)
            return False
        current = parent
    return False


def _mutation_reaches_call(
    stmt: ast.stmt,
    init_stmt: ast.stmt,
    call: ast.Call,
    parents: Mapping[ast.AST, ast.AST],
) -> bool:
    if _shares_loop_outside_init(stmt, init_stmt, call, parents):
        return True
    return _can_precede_without_loop(stmt, call, parents)


def _shares_loop_outside_init(
    stmt: ast.AST,
    init_stmt: ast.AST,
    call: ast.AST,
    parents: Mapping[ast.AST, ast.AST],
) -> bool:
    init_loops = _enclosing_loops(init_stmt, parents)
    stmt_loops = _enclosing_loops(stmt, parents) - init_loops
    if not stmt_loops:
        return False
    return bool(stmt_loops & _enclosing_loops(call, parents))


def _enclosing_loops(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> set[ast.AST]:
    loops: set[ast.AST] = set()
    cur = parents.get(node)
    while cur is not None:
        if isinstance(cur, ast.For | ast.AsyncFor | ast.While):
            loops.add(cur)
        cur = parents.get(cur)
    return loops


def _can_precede_without_loop(stmt: ast.AST, call: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    stmt_chain = _ancestor_chain(stmt, parents)
    call_chain = _ancestor_chain(call, parents)
    stmt_set = set(stmt_chain)
    for idx, node in enumerate(call_chain):
        if node not in stmt_set:
            continue
        stmt_idx = stmt_chain.index(node)
        if stmt_idx == 0 or idx == 0:
            return False
        stmt_child = stmt_chain[stmt_idx - 1]
        call_child = call_chain[idx - 1]
        if isinstance(node, ast.Try | ast.TryStar) and _try_branch_precedes(node, stmt_child, call_child):
            return True
        if isinstance(stmt_child, ast.stmt) and isinstance(call_child, ast.stmt):
            for block in _child_statement_lists(node):
                if stmt_child in block and call_child in block:
                    return block.index(stmt_child) < block.index(call_child)
        return False
    return False


def _try_branch_precedes(node: ast.Try | ast.TryStar, first: ast.AST, second: ast.AST) -> bool:
    if first in node.body and (second in node.handlers or second in node.orelse or second in node.finalbody):
        return True
    return second in node.finalbody and (first in node.handlers or first in node.orelse)


def _ancestor_chain(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> list[ast.AST]:
    chain: list[ast.AST] = []
    cur: ast.AST | None = node
    while cur is not None:
        chain.append(cur)
        cur = parents.get(cur)
    return chain


def _child_statement_lists(node: ast.AST) -> tuple[list[ast.stmt], ...]:
    match node:
        case (
            ast.Module(body=body)
            | ast.FunctionDef(body=body)
            | ast.AsyncFunctionDef(body=body)
            | ast.ClassDef(body=body)
            | ast.With(body=body)
            | ast.AsyncWith(body=body)
            | ast.ExceptHandler(body=body)
            | ast.match_case(body=body)
        ):
            return (body,)
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return (body, orelse)
        case (
            ast.Try(body=body, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, orelse=orelse, finalbody=finalbody)
        ):
            return (body, orelse, finalbody)
        case _:
            return ()


def _is_local_tool(invocation: UvicornInvocation, inventory: BindingInventory) -> bool:
    reload_values = invocation.options.get("reload", ())
    if (
        "reload" in invocation.unconditional
        and reload_values
        and all(isinstance(value, ast.Constant) and value.value is True for value in reload_values)
    ):
        return True
    positional_host = (invocation.call.args[1],) if len(invocation.call.args) > 1 else ()
    host_values = positional_host or invocation.options.get("host", ())
    if not host_values:
        return not (invocation.options.keys() & {"uds", "fd"})
    return all(_is_loopback(host, invocation.call, inventory) for host in host_values)


def _is_loopback(host: ast.expr, call: ast.Call, inventory: BindingInventory) -> bool:
    match host:
        case ast.Constant(value=str(address)):
            return address in LOOPBACK_HOSTS
        case ast.Name(id=name):
            if name in inventory.external_bindings:
                return False
            immediate = inventory.scope(call)
            scope = immediate
            while scope is not None:
                if (not isinstance(scope, ast.ClassDef) or scope is immediate) and name in inventory.bindings.get(
                    scope, {}
                ):
                    bindings = inventory.bindings[scope][name]
                    return bool(bindings) and all(
                        _binding_is_loopback(binding, inventory.parents) for binding in bindings
                    )
                scope = inventory.scope(scope)
            return False
        case _:
            return False


def _binding_is_loopback(binding: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if not isinstance(binding, ast.Name):
        return False
    match parents.get(binding):
        case ast.Assign(targets=[target], value=ast.Constant(value=str(address))) if target is binding:
            return address in LOOPBACK_HOSTS
        case ast.AnnAssign(target=target, value=ast.Constant(value=str(address))) if target is binding:
            return address in LOOPBACK_HOSTS
        case _:
            return False


def _is_inactive_branch(
    node: ast.AST,
    parents: Mapping[ast.AST, ast.AST],
    inventory: BindingInventory,
) -> bool:
    current = node
    parent = parents.get(current)
    while parent is not None:
        if isinstance(parent, ast.If) and _is_dead_if_branch(parent, current, inventory):
            return True
        current = parent
        parent = parents.get(current)
    return False


def _is_dead_if_branch(if_node: ast.If, child: ast.AST, inventory: BindingInventory) -> bool:
    if child in if_node.body and _is_always_false_test(if_node.test, if_node, inventory):
        return True
    return child in if_node.orelse and isinstance(if_node.test, ast.Constant) and if_node.test.value is True


def _is_always_false_test(test: ast.expr, if_node: ast.If, inventory: BindingInventory) -> bool:
    if isinstance(test, ast.Constant) and test.value is False:
        return True
    if (parts := dotted_parts(test)) is None:
        return False
    root, attrs = parts[0], parts[1:]
    if root in inventory.external_bindings:
        return False
    immediate = inventory.scope(if_node)
    scope = immediate
    while scope is not None:
        if (not isinstance(scope, ast.ClassDef) or scope is immediate) and root in inventory.bindings.get(scope, {}):
            bindings = inventory.bindings[scope][root]
            return bool(bindings) and all(_alias_is_type_checking(binding, attrs, inventory) for binding in bindings)
        scope = inventory.scope(scope)
    return False


def _alias_is_type_checking(binding: ast.AST, attrs: tuple[str, ...], inventory: BindingInventory) -> bool:
    if not isinstance(binding, ast.alias):
        return False
    match inventory.parents.get(binding):
        case ast.ImportFrom(module=str() as module, level=0) if (
            module in _TYPE_CHECKING_MODULES and binding.name == "TYPE_CHECKING" and not attrs
        ):
            return True
        case ast.Import() if (
            binding.name if binding.asname is not None else binding.name.partition(".")[0]
        ) in _TYPE_CHECKING_MODULES and attrs == ("TYPE_CHECKING",):
            return True
        case _:
            return False
