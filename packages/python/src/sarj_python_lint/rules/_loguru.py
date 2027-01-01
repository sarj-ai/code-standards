from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._namespace_access import dynamic_file_namespace_references, is_plain_object


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_READ_ONLY_GENERIC_ATTRS = frozenset({"__origin__", "__args__", "__parameters__"})
_BLOCKED_IMPORT_TOP_LEVEL = frozenset({"sys", "builtins", "importlib", "inspect", "unittest", "loguru", "__main__"})
_SAFE_BUILTIN_TYPES = frozenset(
    {
        "type",
        "object",
        "str",
        "int",
        "float",
        "bool",
        "bytes",
        "dict",
        "list",
        "tuple",
        "set",
        "frozenset",
        "BaseException",
        "Exception",
    }
)
_SAFE_PROTOCOL_BASES = frozenset({"typing.Protocol", "typing_extensions.Protocol"})
_SAFE_CLASS_DECORATORS = frozenset(
    {"typing.runtime_checkable", "typing_extensions.runtime_checkable", "typing.final", "typing_extensions.final"}
)
_UNSAFE_CLASS_HOOKS = frozenset({"__instancecheck__", "__subclasscheck__", "__subclasshook__"})


def logger_imports_untouched(context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    if _has_non_module_loguru_import(context) or (
        context.dynamic_namespace and not _dynamic_namespace_leaves_loguru_untouched(context, provenance)
    ):
        return False
    for node in context.nodes(ast.Name, ast.Attribute):
        qualified = context.imports.resolved_qualified_name(node)
        if qualified in {"loguru", "loguru.logger"} and not provenance.imported(node, qualified):
            return False
    return True


def _has_non_module_loguru_import(context: PythonFileContext) -> bool:
    for node in context.nodes(ast.Import, ast.ImportFrom):
        parent = context.parents.get(node)
        if parent is context.tree or _is_type_checking_import(node, parent, context):
            continue
        match node:
            case ast.Import(names=aliases) if any(
                alias.name == "loguru" or alias.name.startswith("loguru.") for alias in aliases
            ):
                return True
            case ast.ImportFrom(level=0, module=module) if module is not None and (
                module == "loguru" or module.startswith("loguru.")
            ):
                return True
            case _:
                pass
    return False


def _is_type_checking_import(
    node: ast.Import | ast.ImportFrom, parent: ast.AST | None, context: PythonFileContext
) -> bool:
    return (
        isinstance(parent, ast.If)
        and context.parents.get(parent) is context.tree
        and node in parent.body
        and context.imports.resolves(
            parent.test, sources=frozenset({"typing", "typing_extensions"}), symbol="TYPE_CHECKING"
        )
    )


def _dynamic_namespace_leaves_loguru_untouched(context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    imported_names = _all_imported_names(context)
    return all(
        _leaves_loguru_untouched(node, context, provenance, imported_names)
        for node in dynamic_file_namespace_references(context.nodes(ast.AST), context.imports, context.parents)
    )


def _all_imported_names(context: PythonFileContext) -> frozenset[str]:
    names: set[str] = set()
    for alias in context.nodes(ast.alias):
        if alias.asname:
            names.add(alias.asname)
        elif isinstance(context.parents.get(alias), ast.Import):
            names.add(alias.name.partition(".")[0])
        else:
            names.add(alias.name)
    return frozenset(names)


def _leaves_loguru_untouched(
    node: ast.AST, context: PythonFileContext, provenance: ResourceProvenance, imported_names: frozenset[str]
) -> bool:
    parent = context.parents.get(node)
    match node, parent:
        case ast.Name(id=name), ast.Attribute() as member if name != "__builtins__":
            return _leaves_loguru_untouched(member, context, provenance, imported_names)
        case ast.Attribute(attr=attr, ctx=ast.Load()), _ if attr in _READ_ONLY_GENERIC_ATTRS:
            return True
        case (
            ast.Attribute(value=ast.Name(id="object") as object_name, attr="__setattr__" | "__delattr__"),
            ast.Call(func=function, args=[ast.Name(id="self") as self_arg, *_]),
        ):
            return (
                function is node
                and _unshadowed_builtin("object", object_name, context, provenance, imported_names)
                and _is_method_self(self_arg, provenance)
            )
        case ast.Attribute(attr="__dict__", value=value), _:
            return _is_plain_non_module_object(value, context, imported_names)
        case ast.Name(id="vars"), ast.Call(func=function, args=[value], keywords=[]):
            return (
                function is node
                and _unshadowed_builtin("vars", node, context, provenance, imported_names)
                and (
                    _is_plain_non_module_object(value, context, imported_names)
                    or _is_safe_import_module_vars(parent, value, context, provenance)
                    or _is_read_only_self_module_vars(parent, context, provenance, imported_names)
                )
            )
        case ast.Attribute(attr="import_module") | ast.Name(), ast.Call(func=function) if function is node:
            return _is_safe_import_module_call(parent, context, provenance)
        case ast.Attribute(attr="modules"), ast.Subscript(value=owner, slice=ast.Name(id="__name__") as module_name):
            return (
                owner is node
                and provenance.imported(node, "sys.modules")
                and _is_unshadowed_module_name(module_name, provenance)
                and _is_read_only_self_module_vars(context.parents.get(parent), context, provenance, imported_names)
            )
        case _:
            return False


def _is_plain_non_module_object(value: ast.expr, context: PythonFileContext, imported_names: frozenset[str]) -> bool:
    return is_plain_object(value, context.imports) and not any(
        isinstance(child, ast.Name) and (child.id == "__builtins__" or child.id in imported_names)
        for child in walk_ast(value)
    )


def _has_no_binding(name: str, node: ast.AST, provenance: ResourceProvenance) -> bool:
    scope = provenance.scope(node)
    while scope is not None:
        if name in provenance.bindings.get(scope, {}):
            return False
        scope = provenance.scope(scope)
    return True


def _unshadowed_builtin(
    name: str,
    node: ast.Name,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    return (
        context.imports.builtin_is_unshadowed(name)
        and name not in provenance.external_bindings
        and name not in provenance.mutated
        and name not in imported_names
        and _has_no_binding(name, node, provenance)
    )


def _is_unshadowed_module_name(node: ast.Name, provenance: ResourceProvenance) -> bool:
    return (
        _has_no_binding("__name__", node, provenance)
        and "__name__" not in provenance.mutated
        and "__name__" not in provenance.external_bindings
    )


def _is_method_self(self_arg: ast.Name, provenance: ResourceProvenance) -> bool:
    binding = provenance.binding("self", self_arg)
    if not isinstance(binding, ast.arg):
        return False
    function = provenance.scope(self_arg)
    if (
        not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        or not isinstance(provenance.scope(function), ast.ClassDef)
        or provenance.scope(binding) is not function
        or function.decorator_list
    ):
        return False
    positional = function.args.posonlyargs or function.args.args
    return bool(positional) and positional[0] is binding


def _is_safe_import_module_call(node: ast.expr, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    match node:
        case ast.Call(func=function, args=[ast.Constant(value=str() as target)], keywords=[]):
            return (
                provenance.imported(function, "importlib.import_module")
                and bool(target)
                and not target.startswith(".")
                and target.partition(".")[0] not in _BLOCKED_IMPORT_TOP_LEVEL
                and not _shares_current_file_path(target, context.path)
            )
        case _:
            return False


def _is_safe_import_module_vars(
    call: ast.Call, value: ast.expr, context: PythonFileContext, provenance: ResourceProvenance
) -> bool:
    if not _is_safe_import_module_call(value, context, provenance):
        return False
    if _is_non_dunder_get_call(call, context):
        return True
    function = provenance.scope(call)
    if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    target = _single_local_assignment_target(call, context, provenance, function)
    if target is None or len(provenance.bindings.get(function, {}).get(target.id, ())) != 1:
        return False
    return all(
        _is_non_dunder_get_call(read, context) for read in _reads_within_function(target.id, function, provenance)
    )


def _is_non_dunder_get_call(expression: ast.expr, context: PythonFileContext) -> bool:
    match context.parents.get(expression):
        case ast.Attribute(value=owner, attr="get") as attribute if owner is expression:
            match context.parents.get(attribute):
                case ast.Call(func=called, args=[key, *_]) if called is attribute:
                    return not (
                        isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value.startswith("__")
                    )
                case _:
                    return False
        case _:
            return False


def _shares_current_file_path(target: str, path: Path) -> bool:
    path_parts = set(path.with_suffix("").parts)
    if path.name == "__init__.py":
        path_parts.discard("__init__")
    return any(part in path_parts for part in target.split("."))


def _is_read_only_self_module_vars(
    call: ast.AST | None,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    match call:
        case ast.Call(
            func=ast.Name(id="vars") as vars_name,
            args=[ast.Subscript(value=modules, slice=ast.Name(id="__name__") as module_name)],
            keywords=[],
        ):
            if not (
                _unshadowed_builtin("vars", vars_name, context, provenance, imported_names)
                and provenance.imported(modules, "sys.modules")
                and _is_unshadowed_module_name(module_name, provenance)
            ):
                return False
        case _:
            return False
    function = provenance.scope(call)
    if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    if _is_read_only_namespace_use(call, context, provenance, function, imported_names):
        return True
    target = _single_local_assignment_target(call, context, provenance, function)
    if target is None or len(provenance.bindings.get(function, {}).get(target.id, ())) != 1:
        return False
    return all(
        _is_read_only_namespace_use(read, context, provenance, function, imported_names)
        for read in _reads_within_function(target.id, function, provenance)
    )


def _single_local_assignment_target(
    value: ast.expr,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> ast.Name | None:
    match context.parents.get(value):
        case ast.Assign(targets=[ast.Name(ctx=ast.Store()) as target], value=assigned) if assigned is value:
            pass
        case ast.AnnAssign(target=ast.Name(ctx=ast.Store()) as target, value=assigned) if assigned is value:
            pass
        case _:
            return None
    if provenance.scope(target) is not function or _is_declared_external_inside(
        target.id, function, context, provenance
    ):
        return None
    return target


def _is_declared_external_inside(
    name: str,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    provenance: ResourceProvenance,
) -> bool:
    return any(
        provenance.contains(function, statement) and name in statement.names
        for statement in context.nodes(ast.Global, ast.Nonlocal)
    )


def _reads_within_function(
    name: str,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    provenance: ResourceProvenance,
) -> tuple[ast.Name, ...]:
    return tuple(read for read in provenance.reads.get(name, ()) if provenance.contains(function, read))


def _is_read_only_namespace_use(
    expression: ast.expr,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    imported_names: frozenset[str],
) -> bool:
    match context.parents.get(expression):
        case ast.Compare(ops=[ast.In() | ast.NotIn()], comparators=[container]) if container is expression:
            return True
        case ast.Attribute(value=owner, attr="get") as attribute if owner is expression:
            match context.parents.get(attribute):
                case ast.Call(func=called) as get_call if called is attribute:
                    return _is_safe_looked_up_value(get_call, context, provenance, function, imported_names)
                case _:
                    return False
        case _:
            return False


def _is_safe_looked_up_value(
    expression: ast.expr,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    imported_names: frozenset[str],
) -> bool:
    if _is_non_escaping_value_read(expression, context, provenance, imported_names):
        return True
    target = _single_local_assignment_target(expression, context, provenance, function)
    if target is None or any(
        provenance.contains(function, statement)
        and isinstance(statement.target, ast.Name)
        and statement.target.id == target.id
        for statement in context.nodes(ast.AugAssign)
    ):
        return False
    return all(
        _is_non_escaping_value_read(read, context, provenance, imported_names)
        for read in _reads_within_function(target.id, function, provenance)
    )


def _is_non_escaping_value_read(
    expression: ast.expr,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    match context.parents.get(expression):
        case ast.Compare() as comparison:
            return _is_none_identity_check(expression, comparison)
        case ast.UnaryOp(op=ast.Not(), operand=operand) if operand is expression:
            return True
        case ast.If(test=test) if test is expression:
            return True
        case ast.Call() as call:
            return _is_safe_value_call(expression, call, context, provenance, imported_names)
        case _:
            return False


def _is_none_identity_check(expression: ast.expr, comparison: ast.Compare) -> bool:
    if not all(isinstance(op, ast.Is | ast.IsNot) for op in comparison.ops):
        return False
    operands = (comparison.left, *comparison.comparators)
    return all(
        operand is expression or (isinstance(operand, ast.Constant) and operand.value is None) for operand in operands
    )


def _is_safe_value_call(
    expression: ast.expr,
    call: ast.Call,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    if call.func is expression:
        return all(arg is not expression for arg in call.args) and all(
            keyword.value is not expression for keyword in call.keywords
        )
    match call:
        case ast.Call(func=ast.Name(id="callable") as pred, args=[first], keywords=[]) if first is expression:
            return _unshadowed_builtin("callable", pred, context, provenance, imported_names)
        case ast.Call(
            func=ast.Name(id="isinstance" | "issubclass" as name) as pred, args=[first, target_type], keywords=[]
        ) if first is expression and target_type is not expression:
            return _unshadowed_builtin(name, pred, context, provenance, imported_names) and _is_safe_type_target(
                target_type, context, provenance, imported_names
            )
        case _:
            return False


def _is_safe_type_target(
    node: ast.expr,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    match node:
        case ast.Tuple(elts=elements):
            return all(_is_safe_type_target(element, context, provenance, imported_names) for element in elements)
        case ast.Name(id=name) if name in _SAFE_BUILTIN_TYPES and _unshadowed_builtin(
            name, node, context, provenance, imported_names
        ):
            return True
        case ast.Name(id=name):
            binding = provenance.binding(name, node)
            return isinstance(binding, ast.ClassDef) and _is_plain_local_class(
                binding, context, provenance, imported_names
            )
        case _:
            return False


def _is_plain_local_class(
    cls: ast.ClassDef,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    return (
        _has_plain_class_header(cls, provenance)
        and all(_is_inert_protocol_member(statement) for statement in cls.body)
        and all(
            _is_safe_class_ref(read, context, provenance, imported_names) for read in provenance.reads.get(cls.name, ())
        )
        and all(_is_safe_class_base(base, context, provenance, imported_names) for base in cls.bases)
        and all(_is_safe_class_decorator(decorator, context, provenance) for decorator in cls.decorator_list)
    )


def _has_plain_class_header(cls: ast.ClassDef, provenance: ResourceProvenance) -> bool:
    return (
        not cls.keywords
        and isinstance(provenance.scope(cls), ast.Module)
        and cls.name not in provenance.mutated
        and cls.name not in provenance.external_bindings
        and _UNSAFE_CLASS_HOOKS.isdisjoint(provenance.bindings.get(cls, {}))
    )


def _is_inert_protocol_member(statement: ast.stmt) -> bool:
    match statement:
        case ast.Pass() | ast.AnnAssign(value=None):
            return True
        case ast.Expr(value=ast.Constant(value=value)) if value is Ellipsis or isinstance(value, str):
            return True
        case ast.FunctionDef(decorator_list=[], body=body) | ast.AsyncFunctionDef(decorator_list=[], body=body):
            return all(
                isinstance(item, ast.Pass)
                or (
                    isinstance(item, ast.Expr)
                    and isinstance(item.value, ast.Constant)
                    and (item.value.value is Ellipsis or isinstance(item.value.value, str))
                )
                for item in body
            )
        case _:
            return False


def _is_safe_class_ref(
    read: ast.Name,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    match context.parents.get(read):
        case ast.Call(func=ast.Name(id="isinstance" | "issubclass" as name) as pred, args=[_, second], keywords=[]) if (
            second is read
        ):
            return _unshadowed_builtin(name, pred, context, provenance, imported_names)
        case ast.Tuple() as group:
            match context.parents.get(group):
                case ast.Call(
                    func=ast.Name(id="isinstance" | "issubclass" as name) as pred, args=[_, second], keywords=[]
                ) if second is group:
                    return _unshadowed_builtin(name, pred, context, provenance, imported_names)
                case _:
                    return False
        case _:
            return False


def _is_safe_class_decorator(decorator: ast.expr, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    qualified = context.imports.resolved_qualified_name(decorator)
    if qualified not in _SAFE_CLASS_DECORATORS:
        return False
    owner = qualified.rpartition(".")[0]
    if isinstance(decorator, ast.Attribute):
        return provenance.imported(decorator.value, owner)
    if (
        not isinstance(decorator, ast.Name)
        or decorator.id in provenance.mutated
        or decorator.id in provenance.external_bindings
    ):
        return False
    binding = provenance.binding(decorator.id, decorator)
    if not isinstance(binding, ast.alias) or not isinstance(provenance.scope(binding), ast.Module):
        return False
    return all(
        provenance.imported(node, owner)
        for node in context.nodes(ast.Name)
        if context.imports.resolved_qualified_name(node) == owner
    ) and all(
        isinstance(parent := context.parents.get(read), ast.ClassDef) and read in parent.decorator_list
        for read in provenance.reads.get(decorator.id, ())
    )


def _is_safe_class_base(
    base: ast.expr,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    imported_names: frozenset[str],
) -> bool:
    if (
        isinstance(base, ast.Name)
        and base.id == "object"
        and _unshadowed_builtin("object", base, context, provenance, imported_names)
    ):
        return True
    return any(provenance.imported(base, allowed) for allowed in _SAFE_PROTOCOL_BASES)
