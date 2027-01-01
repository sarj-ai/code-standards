import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sarj_python_lint.rules._ast_index import children as child_nodes, has_own_yield, walk as walk_ast
from sarj_python_lint.rules._binding_inventory import enclosing_scope
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type PresenceKind = Literal["truthy", "not-none"]

_NONEMPTY_WRAPPERS = frozenset({"enumerate", "frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"})
_NONEMPTY_MAPPING_VIEWS = frozenset({"items", "keys", "values"})
_EXHAUSTIBLE_BUILTINS = frozenset({"enumerate", "filter", "iter", "map", "reversed", "zip"})
_NOT_NONE_BUILTINS = frozenset({"bool", "bytes", "dict", "float", "int", "len", "list", "set", "str", "tuple"})
_ENUM_SOURCES = frozenset({"enum"})
_ENUM_BASE_NAMES = frozenset({"Enum", "Flag", "IntEnum", "IntFlag", "ReprEnum", "StrEnum"})
_CONTEXTLIB_SOURCES = frozenset({"contextlib"})
_ITERTOOLS_SOURCES = frozenset({"itertools"})
_SHRINKING_METHODS = frozenset(
    {
        "clear",
        "difference_update",
        "discard",
        "intersection_update",
        "pop",
        "popitem",
        "popleft",
        "remove",
        "symmetric_difference_update",
    }
)
_SHRINKING_AUG_OPS = (ast.Sub, ast.BitAnd, ast.BitXor, ast.Mult)
_EXITS = (ast.Return, ast.Raise, ast.Break, ast.Continue)
_BRANCHING_OR_EXIT_STMTS = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.TryStar,
    ast.Match,
    ast.Return,
    ast.Raise,
    ast.With,
    ast.AsyncWith,
)
_SKIP_GUARD_EXPRS = (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp, ast.IfExp)
_MAX_NONEMPTY_DEPTH = 10
_MAX_INT_RESOLVE_DEPTH = 4
_MIN_MAP_ARGS = 2


@dataclass(frozen=True, slots=True)
class _ExprTarget:
    name: str | None
    node_type: type[ast.expr]
    dump: str | None
    prefix_names: frozenset[str]
    prefix_dumps: frozenset[str]


@dataclass(frozen=True, slots=True)
class _AnyFilterTarget:
    iter_target: _ExprTarget
    cond_targets: tuple[_ExprTarget, ...]
    iter_dump: str
    target_dump: str
    cond_dump: str


def enclosing_function(node: ast.AST, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    scope = enclosing_scope(context.parents, node)
    return scope if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) else None


def is_builtin_call(call: ast.Call, name: str, context: PythonFileContext) -> bool:
    if not isinstance(call.func, ast.Name) or call.func.id != name:
        return False
    return context.static_resource_provenance.binding(name, call) is None


def in_try_except(node: ast.AST, context: PythonFileContext, exception_names: frozenset[str]) -> bool:
    check_suppress = "suppress" in context.source
    current = node
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                return False
            case ast.Try(body=body, handlers=handlers) | ast.TryStar(body=body, handlers=handlers) if current in body:
                if _handlers_catch_exception(handlers, exception_names):
                    return True
            case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body) if (
                check_suppress and current in body
            ):
                if _with_items_suppress_exception(items, context, exception_names):
                    return True
            case _:
                pass
        current = parent
    return False


def _handlers_catch_exception(handlers: Sequence[ast.ExceptHandler], exception_names: frozenset[str]) -> bool:
    return any(handler.type is None or _catches_exception(handler.type, exception_names) for handler in handlers)


def _with_items_suppress_exception(
    items: Sequence[ast.withitem], context: PythonFileContext, exception_names: frozenset[str]
) -> bool:
    return any(_suppresses_exception(item.context_expr, context, exception_names) for item in items)


def _suppresses_exception(expr: ast.expr, context: PythonFileContext, exception_names: frozenset[str]) -> bool:
    return (
        isinstance(expr, ast.Call)
        and bool(expr.args)
        and context.imports.resolved_symbol(expr.func, sources=_CONTEXTLIB_SOURCES) == "suppress"
        and any(not isinstance(arg, ast.Starred) and _catches_exception(arg, exception_names) for arg in expr.args)
    )


def _catches_exception(exc_type: ast.expr, names: frozenset[str]) -> bool:
    for node in walk_ast(exc_type):
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name) if name in names:
                return True
            case _:
                pass
    return False


def is_provably_nonempty(expr: ast.expr, at: ast.AST, context: PythonFileContext, *, depth: int = 0) -> bool:
    if depth > _MAX_NONEMPTY_DEPTH:
        return False
    return (
        _is_nonempty_literal(expr, at, context, depth=depth)
        or (not isinstance(expr, _SKIP_GUARD_EXPRS) and _dominated_by_nonempty_guard(expr, at, context))
        or _is_nonempty_filtered_not_none_comp(expr, at, context)
        or _dominated_by_any_guard(expr, at, context)
        or _unwrap_nonempty_preserving(expr, at, context, depth=depth)
        or _is_nonempty_composite(expr, at, context, depth=depth)
        or (isinstance(expr, ast.Name) and _is_constant_nonempty_binding(expr, at, context, depth=depth))
    )


def resolve_static_int(expr: ast.expr, context: PythonFileContext) -> int | None:
    return _int_literal(expr, context)


def _is_nonempty_literal(expr: ast.expr, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    match expr:
        case ast.List(elts=elts) | ast.Tuple(elts=elts) | ast.Set(elts=elts):
            return any(not isinstance(elt, ast.Starred) for elt in elts)
        case ast.Dict(keys=keys):
            return any(key is not None for key in keys)
        case ast.Constant(value=(str() | bytes()) as value):
            return bool(value)
        case ast.Call(func=ast.Name(id="range"), args=args, keywords=[]):
            return _is_nonempty_range(args, at, context, depth=depth)
        case _:
            return False


def _is_nonempty_range(args: Sequence[ast.expr], at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    ints = [_int_literal(arg, context) for arg in args]
    if not any(val is None for val in ints):
        match ints:
            case [int() as stop]:
                return stop > 0
            case [int() as start, int() as stop]:
                return stop > start
            case [int() as start, int() as stop, int() as step]:
                return (step > 0 and stop > start) or (step < 0 and stop < start)
            case _:
                return False
    match args:
        case [stop_expr] if (inner := _len_arg(stop_expr)) is not None:
            return is_provably_nonempty(inner, at, context, depth=depth + 1)
        case [start_expr, stop_expr] if (
            _int_literal(start_expr, context) == 0 and (inner := _len_arg(stop_expr)) is not None
        ):
            return is_provably_nonempty(inner, at, context, depth=depth + 1)
        case [start_expr, stop_expr, step_expr] if (
            _int_literal(start_expr, context) == 0
            and (step_val := _int_literal(step_expr, context)) is not None
            and step_val > 0
            and (inner := _len_arg(stop_expr)) is not None
        ):
            return is_provably_nonempty(inner, at, context, depth=depth + 1)
        case _:
            return False


def _len_arg(expr: ast.expr) -> ast.expr | None:
    match expr:
        case ast.Call(func=ast.Name(id="len"), args=[arg], keywords=[]):
            return arg
        case _:
            return None


def _is_nonempty_filtered_not_none_comp(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    match expr:
        case ast.GeneratorExp(generators=[gen]) | ast.ListComp(generators=[gen]) | ast.SetComp(generators=[gen]) if (
            isinstance(gen.target, ast.Name) and len(gen.ifs) == 1 and _is_not_none_check(gen.ifs[0], gen.target.id)
        ):
            container = _resolve_literal_sequence(gen.iter, at, context)
            if container is None:
                return False
            return any(
                not isinstance(elt, ast.Starred) and _is_provably_not_none(elt, context) for elt in container.elts
            )
        case _:
            return False


def _is_not_none_check(cond: ast.expr, var_name: str) -> bool:
    match cond:
        case ast.Compare(left=ast.Name(id=left), ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            return left == var_name
        case ast.Compare(left=ast.Constant(value=None), ops=[ast.IsNot()], comparators=[ast.Name(id=right)]):
            return right == var_name
        case _:
            return False


def _resolve_literal_sequence(
    expr: ast.expr, at: ast.AST, context: PythonFileContext
) -> ast.Tuple | ast.List | ast.Set | None:
    if isinstance(expr, ast.Tuple | ast.List | ast.Set):
        return expr
    if not isinstance(expr, ast.Name):
        return None
    if (binding := context.static_resource_provenance.binding(expr.id, at)) is None:
        return None
    value = assigned_value(context.parents.get(binding), binding)
    if not isinstance(value, ast.Tuple | ast.List | ast.Set):
        return None
    scope = context.static_resource_provenance.scope(binding)
    if scope is context.tree:
        return None if expr.id in context.static_resource_provenance.mutated else value
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        bindings = context.runtime_bindings.lookup(scope, expr.id)
        if bindings and len(bindings) == 1 and bindings[0] is binding and not _mutated_to_empty(scope, expr.id):
            return value
    return None


def _is_provably_not_none(elt: ast.expr, context: PythonFileContext) -> bool:
    match elt:
        case ast.Constant(value=value):
            return value is not None
        case ast.Call(func=ast.Name(id=name)) if name in _NOT_NONE_BUILTINS:
            return is_builtin_call(elt, name, context)
        case (
            ast.List()
            | ast.Tuple()
            | ast.Set()
            | ast.Dict()
            | ast.ListComp()
            | ast.SetComp()
            | ast.DictComp()
            | ast.JoinedStr()
            | ast.BinOp()
            | ast.UnaryOp()
            | ast.Compare()
        ):
            return True
        case _:
            return False


def _unwrap_nonempty_preserving(expr: ast.expr, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    match expr:
        case (
            ast.ListComp(generators=gens)
            | ast.SetComp(generators=gens)
            | ast.DictComp(generators=gens)
            | ast.GeneratorExp(generators=gens)
        ) if gens and all(not gen.ifs for gen in gens):
            return all(is_provably_nonempty(gen.iter, at, context, depth=depth + 1) for gen in gens)
        case ast.Call(func=ast.Name(id=name)):
            return _is_nonempty_wrapper_call(expr, name, at, context, depth=depth)
        case ast.Call(func=ast.Attribute(value=receiver, attr=attr), args=[], keywords=[]) if (
            attr in _NONEMPTY_MAPPING_VIEWS
        ):
            return is_provably_nonempty(receiver, at, context, depth=depth + 1)
        case _:
            return False


def _is_nonempty_wrapper_call(
    expr: ast.Call, name: str, at: ast.AST, context: PythonFileContext, *, depth: int
) -> bool:
    if name in _NONEMPTY_WRAPPERS:
        return (
            len(expr.args) == 1
            and not isinstance(expr.args[0], ast.Starred)
            and is_provably_nonempty(expr.args[0], at, context, depth=depth + 1)
            and is_builtin_call(expr, name, context)
        )
    if name == "map":
        return _is_nonempty_map_call(expr, at, context, depth=depth)
    if name == "zip":
        return _is_nonempty_zip_call(expr, at, context, depth=depth)
    return False


def _is_nonempty_map_call(expr: ast.Call, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    if len(expr.args) < _MIN_MAP_ARGS or expr.keywords or any(isinstance(arg, ast.Starred) for arg in expr.args):
        return False
    return all(is_provably_nonempty(arg, at, context, depth=depth + 1) for arg in expr.args[1:]) and is_builtin_call(
        expr, "map", context
    )


def _is_nonempty_zip_call(expr: ast.Call, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    if (
        not expr.args
        or any(isinstance(arg, ast.Starred) for arg in expr.args)
        or any(kw.arg != "strict" for kw in expr.keywords)
    ):
        return False
    return all(is_provably_nonempty(arg, at, context, depth=depth + 1) for arg in expr.args) and is_builtin_call(
        expr, "zip", context
    )


def _is_nonempty_composite(expr: ast.expr, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    match expr:
        case ast.IfExp(body=body, orelse=orelse):
            return is_provably_nonempty(body, body, context, depth=depth + 1) and is_provably_nonempty(
                orelse, orelse, context, depth=depth + 1
            )
        case ast.Call():
            return (
                _is_explicit_sep_split(expr)
                or _is_nonempty_itertools_chain(expr, at, context, depth=depth)
                or _is_nonempty_helper_call(expr, at, context, depth=depth)
            )
        case _:
            return False


def _is_explicit_sep_split(expr: ast.Call) -> bool:
    if not isinstance(expr.func, ast.Attribute) or expr.func.attr not in {"split", "rsplit"}:
        return False
    if expr.args:
        first = expr.args[0]
        return isinstance(first, ast.Constant) and isinstance(first.value, str | bytes) and bool(first.value)
    return any(
        kw.arg == "sep"
        and isinstance(kw.value, ast.Constant)
        and isinstance(kw.value.value, str | bytes)
        and bool(kw.value.value)
        for kw in expr.keywords
    )


def _is_nonempty_itertools_chain(expr: ast.Call, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    if (
        not expr.args
        or "itertools" not in context.source
        or context.imports.resolved_symbol(expr.func, sources=_ITERTOOLS_SOURCES) != "chain"
    ):
        return False
    return any(
        not isinstance(arg, ast.Starred) and is_provably_nonempty(arg, at, context, depth=depth + 1)
        for arg in expr.args
    )


def _is_nonempty_helper_call(expr: ast.Call, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    if not isinstance(expr.func, ast.Name):
        return False
    fn_name = expr.func.id
    binding = context.static_resource_provenance.binding(fn_name, at)
    if (
        not isinstance(binding, ast.FunctionDef)
        or context.parents.get(binding) is not context.tree
        or binding.decorator_list
        or fn_name in context.static_resource_provenance.mutated
    ):
        return False
    body = _skip_docstring(binding.body)
    if not body:
        return False
    if _unconditionally_yields(body):
        return True
    if has_own_yield(binding) or not _always_terminates(body):
        return False
    returns = _own_returns(body)
    return bool(returns) and all(
        ret.value is not None and is_provably_nonempty(ret.value, ret, context, depth=depth + 1) for ret in returns
    )


def _skip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def _unconditionally_yields(body: Sequence[ast.stmt]) -> bool:
    for stmt in body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Yield):
            return True
        if isinstance(stmt, _BRANCHING_OR_EXIT_STMTS):
            return False
    return False


def _always_terminates(body: Sequence[ast.stmt]) -> bool:
    if not body:
        return False
    match body[-1]:
        case ast.Return() | ast.Raise():
            return True
        case ast.If(body=if_body, orelse=orelse) if orelse:
            return _always_terminates(if_body) and _always_terminates(orelse)
        case _:
            return False


def _own_returns(body: Sequence[ast.stmt]) -> list[ast.Return]:
    returns: list[ast.Return] = []
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        if isinstance(node, ast.Return):
            returns.append(node)
        else:
            stack.extend(child_nodes(node))
    return returns


def _is_constant_nonempty_binding(expr: ast.Name, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    if (binding := context.static_resource_provenance.binding(expr.id, at)) is None:
        return False
    if isinstance(binding, ast.ClassDef):
        return (
            context.parents.get(binding) is context.tree
            and expr.id not in context.static_resource_provenance.mutated
            and _is_nonempty_enum_class(binding, context)
        )
    if isinstance(binding, ast.alias) and isinstance(context.parents.get(binding), ast.ImportFrom):
        return expr.id not in context.static_resource_provenance.mutated and _is_imported_nonempty_symbol(
            expr, context, depth=depth
        )
    if (value := assigned_value(context.parents.get(binding), binding)) is None:
        return False
    scope = context.static_resource_provenance.scope(binding)
    if scope is context.tree:
        if expr.id in context.static_resource_provenance.mutated or _is_exhaustible_iterator(value, binding, context):
            return False
        return is_provably_nonempty(value, binding, context, depth=depth + 1)
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        if not _local_binding_is_safe(expr.id, binding, value, at=at, scope=scope, context=context):
            return False
        return is_provably_nonempty(value, binding, context, depth=depth + 1)
    return False


def _is_imported_nonempty_symbol(expr: ast.Name, context: PythonFileContext, *, depth: int) -> bool:
    project = context.session.project
    if project is None or (unit := project.unit(context.path)) is None:
        return False
    symbol = project.resolve(unit, expr)
    if symbol is None or symbol.module == unit.module or (target_unit := project.source_unit(symbol.module)) is None:
        return False
    target_ctx = type(context)(target_unit.path, target_unit.source, context.session)
    if (tree := target_ctx.tree) is None or symbol.name in target_ctx.static_resource_provenance.mutated:
        return False
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == symbol.name:
            return _is_nonempty_enum_class(stmt, target_ctx)
        if (target := _module_binding_target(stmt, symbol.name)) is not None and (
            value := assigned_value(stmt, target)
        ) is not None:
            return not _is_exhaustible_iterator(value, target, target_ctx) and is_provably_nonempty(
                value, target, target_ctx, depth=depth + 1
            )
    return False


def _module_binding_target(stmt: ast.stmt, name: str) -> ast.Name | None:
    match stmt:
        case ast.Assign(targets=[ast.Name(id=target_name) as target]) if target_name == name:
            return target
        case ast.AnnAssign(target=ast.Name(id=target_name) as target, value=value) if (
            target_name == name and value is not None
        ):
            return target
        case _:
            return None


def _local_binding_is_safe(
    name: str,
    binding: ast.AST,
    value: ast.expr,
    *,
    at: ast.AST,
    scope: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
) -> bool:
    bindings = context.runtime_bindings.lookup(scope, name)
    if not bindings or len(bindings) != 1 or bindings[0] is not binding or _mutated_to_empty(scope, name):
        return False
    if not _is_exhaustible_iterator(value, binding, context):
        return True
    return len(context.static_resource_provenance.binding_reads(name, binding)) == 1 and not _inside_loop_relative_to(
        at, binding, context
    )


def _is_nonempty_enum_class(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    if "enum" not in context.source or not any(
        context.imports.resolved_symbol(base, sources=_ENUM_SOURCES) in _ENUM_BASE_NAMES for base in cls.bases
    ):
        return False
    for stmt in cls.body:
        match stmt:
            case ast.Assign(targets=targets) if any(
                isinstance(target, ast.Name) and not target.id.startswith("_") for target in targets
            ):
                return True
            case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None and not name.startswith("_"):
                return True
            case _:
                pass
    return False


def _is_exhaustible_iterator(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    match expr:
        case ast.GeneratorExp():
            return True
        case ast.Call(func=ast.Name(id=name)) if name in _EXHAUSTIBLE_BUILTINS:
            return True
        case ast.Call(func=ast.Name(id=fn_name)):
            binding = context.static_resource_provenance.binding(fn_name, at)
            return isinstance(binding, ast.FunctionDef) and has_own_yield(binding)
        case ast.Call():
            return (
                "itertools" in context.source
                and context.imports.resolved_symbol(expr.func, sources=_ITERTOOLS_SOURCES) is not None
            )
        case ast.IfExp(body=body, orelse=orelse):
            return _is_exhaustible_iterator(body, at, context) or _is_exhaustible_iterator(orelse, at, context)
        case _:
            return False


def _inside_loop_relative_to(at: ast.AST, binding: ast.AST, context: PythonFileContext) -> bool:
    binding_ancestors: set[ast.AST] = set()
    cur: ast.AST | None = binding
    while cur is not None:
        binding_ancestors.add(cur)
        cur = context.parents.get(cur)
    cur = at
    while cur is not None and cur not in binding_ancestors:
        if isinstance(
            cur,
            ast.For
            | ast.AsyncFor
            | ast.While
            | ast.comprehension
            | ast.ListComp
            | ast.SetComp
            | ast.DictComp
            | ast.GeneratorExp,
        ):
            return True
        cur = context.parents.get(cur)
    return False


def assigned_value(parent: ast.AST | None, binding: ast.AST) -> ast.expr | None:
    match parent:
        case ast.Assign(targets=[target], value=value) if target is binding:
            return value
        case ast.AnnAssign(target=target, value=value) if target is binding:
            return value
        case _:
            return None


def _mutated_to_empty(scope: ast.AST, name: str) -> bool:
    stack: list[ast.AST] = list(child_nodes(scope))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        if _node_mutates_name_to_empty(node, name):
            return True
        stack.extend(child_nodes(node))
    return False


def _node_mutates_name_to_empty(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=target), attr=attr)):
            return target == name and attr in _SHRINKING_METHODS
        case ast.AugAssign(target=ast.Name(id=target), op=op):
            return target == name and isinstance(op, _SHRINKING_AUG_OPS)
        case ast.Delete(targets=targets):
            return any(_delete_target_shrinks_name(lhs, name) for lhs in targets)
        case ast.Assign(targets=targets):
            return any(_slice_assign_shrinks_name(lhs, name) for lhs in targets)
        case _:
            return False


def _delete_target_shrinks_name(lhs: ast.expr, name: str) -> bool:
    match lhs:
        case ast.Name(id=target):
            return target == name
        case ast.Subscript(value=ast.Name(id=target)):
            return target == name
        case _:
            return False


def _slice_assign_shrinks_name(lhs: ast.expr, name: str) -> bool:
    return (
        isinstance(lhs, ast.Subscript)
        and isinstance(lhs.slice, ast.Slice)
        and isinstance(lhs.value, ast.Name)
        and lhs.value.id == name
    )


def _dominated_by_any_guard(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    match expr:
        case ast.GeneratorExp(generators=[gen]) | ast.ListComp(generators=[gen]) | ast.SetComp(generators=[gen]) if (
            len(gen.ifs) == 1 and not gen.is_async
        ):
            pass
        case _:
            return False
    if "any" not in context.source:
        return False
    if (guard_call := _find_dominating_any_guard(_make_any_filter_target(gen), at, context)) is None:
        return False
    return is_builtin_call(guard_call, "any", context) and not _is_iterable_exhaustible(gen.iter, at, context)


def _make_any_filter_target(gen: ast.comprehension) -> _AnyFilterTarget:
    bound_names = {node.id for node in walk_ast(gen.target) if isinstance(node, ast.Name)}
    cond_names = {node.id for node in walk_ast(gen.ifs[0]) if isinstance(node, ast.Name) and node.id not in bound_names}
    cond_targets = tuple(
        _ExprTarget(
            name=name,
            node_type=ast.Name,
            dump=None,
            prefix_names=frozenset(),
            prefix_dumps=frozenset(),
        )
        for name in cond_names
    )
    return _AnyFilterTarget(
        iter_target=_make_target(gen.iter),
        cond_targets=cond_targets,
        iter_dump=ast.dump(gen.iter),
        target_dump=ast.dump(gen.target),
        cond_dump=ast.dump(gen.ifs[0]),
    )


def _is_iterable_exhaustible(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    if _is_exhaustible_iterator(expr, at, context):
        return True
    if isinstance(expr, ast.Name):
        binding = context.static_resource_provenance.binding(expr.id, at)
        if binding is not None:
            value = assigned_value(context.parents.get(binding), binding)
            if value is not None and _is_exhaustible_iterator(value, binding, context):
                return True
    return False


def _statement_invalidates_filter(statement: ast.stmt, target: _AnyFilterTarget) -> bool:
    if _statement_invalidates_nonempty(statement, target.iter_target):
        return True
    return any(_statement_invalidates_nonempty(statement, cond_target) for cond_target in target.cond_targets)


def _find_dominating_any_guard(
    filter_target: _AnyFilterTarget,
    at: ast.AST,
    context: PythonFileContext,
) -> ast.Call | None:
    current: ast.AST = at
    while (parent := context.parents.get(current)) is not None:
        if isinstance(current, ast.stmt):
            for sibling in reversed(previous_statements(current, parent)):
                if (guard := _statement_proves_any(sibling, filter_target)) is not None:
                    return guard
                if _statement_invalidates_filter(sibling, filter_target):
                    return None
        if (guard := _branch_proves_any(parent, current, filter_target)) is not None:
            return guard
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return None
        current = parent
    return None


def _statement_proves_any(statement: ast.stmt, target: _AnyFilterTarget) -> ast.Call | None:
    match statement:
        case ast.If():
            return _if_statement_proves_any(statement, target)
        case ast.Assert(test=test):
            return _test_proves_any(test, target)
        case _:
            return None


def _if_statement_proves_any(statement: ast.If, target: _AnyFilterTarget) -> ast.Call | None:
    if (
        statement.body
        and isinstance(statement.body[-1], _EXITS)
        and (guard := _test_disproves_any(statement.test, target)) is not None
        and not _block_invalidates_filter(statement.orelse, target)
    ):
        return guard
    if (
        statement.orelse
        and isinstance(statement.orelse[-1], _EXITS)
        and not isinstance(statement.orelse[0], ast.If)
        and (guard := _test_proves_any(statement.test, target)) is not None
        and not _block_invalidates_filter(statement.body, target)
    ):
        return guard
    return None


def _block_invalidates_filter(statements: Sequence[ast.stmt], target: _AnyFilterTarget) -> bool:
    return any(_statement_invalidates_filter(stmt, target) for stmt in statements)


def _branch_proves_any(parent: ast.AST, child: ast.AST, target: _AnyFilterTarget) -> ast.Call | None:
    match parent:
        case ast.If(test=test, body=body, orelse=orelse):
            return _if_branch_proves_any(test, target, in_body=child in body, in_orelse=child in orelse)
        case ast.IfExp(test=test, body=body, orelse=orelse):
            return _if_branch_proves_any(test, target, in_body=child is body, in_orelse=child is orelse)
        case ast.While(test=test, body=body) if child in body:
            return _test_proves_any(test, target)
        case ast.BoolOp(op=op, values=values) if isinstance(child, ast.expr) and child in values:
            return _boolop_proves_any(op, values, child, target)
        case _:
            return None


def _if_branch_proves_any(
    test: ast.expr, target: _AnyFilterTarget, *, in_body: bool, in_orelse: bool
) -> ast.Call | None:
    if in_body:
        return _test_proves_any(test, target)
    if in_orelse:
        return _test_disproves_any(test, target)
    return None


def _boolop_proves_any(
    op: ast.boolop, values: Sequence[ast.expr], child: ast.expr, target: _AnyFilterTarget
) -> ast.Call | None:
    matcher = _test_proves_any if isinstance(op, ast.And) else _test_disproves_any
    for prev in values[: values.index(child)]:
        if (guard := matcher(prev, target)) is not None:
            return guard
    return None


def _test_proves_any(test: ast.expr, target: _AnyFilterTarget) -> ast.Call | None:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            for value in values:
                if (guard := _test_proves_any(value, target)) is not None:
                    return guard
            return None
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _test_disproves_any(operand, target)
        case ast.Call(func=ast.Name(id="bool"), args=[inner], keywords=[]):
            return _test_proves_any(inner, target)
        case ast.Call() if _any_call_matches_filter(test, target):
            return test
        case _:
            return None


def _test_disproves_any(test: ast.expr, target: _AnyFilterTarget) -> ast.Call | None:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            for value in values:
                if (guard := _test_disproves_any(value, target)) is not None:
                    return guard
            return None
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _test_proves_any(operand, target)
        case _:
            return None


def _any_call_matches_filter(call: ast.Call, target: _AnyFilterTarget) -> bool:
    if not isinstance(call.func, ast.Name) or call.func.id != "any" or len(call.args) != 1 or call.keywords:
        return False
    match call.args[0]:
        case (
            ast.GeneratorExp(elt=elt, generators=[gen])
            | ast.ListComp(elt=elt, generators=[gen])
            | ast.SetComp(elt=elt, generators=[gen])
        ) if not gen.is_async:
            if ast.dump(gen.iter) != target.iter_dump or ast.dump(gen.target) != target.target_dump:
                return False
            if not gen.ifs:
                return ast.dump(elt) == target.cond_dump
            return len(gen.ifs) == 1 and ast.dump(gen.ifs[0]) == target.cond_dump
        case _:
            return False


def _dominated_by_nonempty_guard(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    target = _make_target(expr)
    current: ast.AST = at
    while (parent := context.parents.get(current)) is not None:
        if isinstance(current, ast.stmt):
            for sibling in reversed(previous_statements(current, parent)):
                if _statement_proves_nonempty(sibling, target, context):
                    return True
                if _statement_invalidates_nonempty(sibling, target):
                    return False
        if _branch_proves_nonempty(parent, current, target, context):
            return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return False
        current = parent
    return False


def _make_target(expr: ast.expr) -> _ExprTarget:
    if isinstance(expr, ast.Name):
        return _ExprTarget(
            name=expr.id,
            node_type=ast.Name,
            dump=None,
            prefix_names=frozenset(),
            prefix_dumps=frozenset(),
        )
    prefix_names: set[str] = set()
    prefix_dumps: set[str] = set()
    current: ast.expr = expr
    while isinstance(current, ast.Attribute | ast.Subscript):
        current = current.value
        if isinstance(current, ast.Name):
            prefix_names.add(current.id)
        else:
            prefix_dumps.add(ast.dump(current))
    return _ExprTarget(
        name=None,
        node_type=type(expr),
        dump=ast.dump(expr),
        prefix_names=frozenset(prefix_names),
        prefix_dumps=frozenset(prefix_dumps),
    )


def _matches_target(node: ast.expr, target: _ExprTarget) -> bool:
    if target.name is not None:
        return isinstance(node, ast.Name) and node.id == target.name
    return type(node) is target.node_type and ast.dump(node) == target.dump


def _matches_or_prefix(node: ast.expr, target: _ExprTarget) -> bool:
    if _matches_target(node, target):
        return True
    if isinstance(node, ast.Name):
        return node.id in target.prefix_names
    return bool(target.prefix_dumps) and ast.dump(node) in target.prefix_dumps


def _statement_invalidates_nonempty(statement: ast.stmt, target: _ExprTarget) -> bool:
    stack: list[ast.AST] = [statement]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        if _node_invalidates_target(node, target):
            return True
        stack.extend(child_nodes(node))
    return False


def _node_invalidates_target(node: ast.AST, target: _ExprTarget) -> bool:
    match node:
        case ast.Assign(targets=targets):
            return any(_assign_target_invalidates(lhs, target) for lhs in targets)
        case ast.AnnAssign(target=lhs, value=value) if value is not None:
            return _assign_target_invalidates(lhs, target)
        case ast.AugAssign(target=lhs, op=op):
            if _matches_target(lhs, target):
                return isinstance(op, _SHRINKING_AUG_OPS)
            return _matches_or_prefix(lhs, target)
        case ast.Delete(targets=targets):
            return any(
                _assign_target_invalidates(lhs, target)
                or (isinstance(lhs, ast.Subscript) and _matches_target(lhs.value, target))
                for lhs in targets
            )
        case ast.NamedExpr(target=lhs) | ast.For(target=lhs) | ast.AsyncFor(target=lhs):
            return _assign_target_invalidates(lhs, target)
        case ast.withitem(optional_vars=lhs) if lhs is not None:
            return _assign_target_invalidates(lhs, target)
        case ast.ExceptHandler(name=exc_name) if exc_name is not None:
            return exc_name == target.name or exc_name in target.prefix_names
        case ast.Call(func=ast.Attribute(value=receiver, attr=attr)) if attr in _SHRINKING_METHODS:
            return _matches_target(receiver, target)
        case _:
            return False


def _assign_target_invalidates(lhs: ast.expr, target: _ExprTarget) -> bool:
    match lhs:
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            return any(_assign_target_invalidates(elt, target) for elt in elts)
        case ast.Starred(value=inner):
            return _assign_target_invalidates(inner, target)
        case ast.Subscript(value=receiver, slice=ast.Slice()) if _matches_target(receiver, target):
            return True
        case _:
            return _matches_or_prefix(lhs, target)


def _branch_proves_nonempty(parent: ast.AST, child: ast.AST, target: _ExprTarget, context: PythonFileContext) -> bool:
    match parent:
        case ast.If():
            return _if_branch_proves_nonempty(parent, child, target, context)
        case ast.IfExp():
            return _ifexp_branch_proves_nonempty(parent, child, target, context)
        case ast.While(test=test, body=body) if child in body:
            return _test_proves_nonempty(test, target, context)
        case ast.BoolOp(op=op, values=values) if isinstance(child, ast.expr) and child in values:
            predicate = _test_proves_nonempty if isinstance(op, ast.And) else _test_proves_empty
            return any(predicate(prev, target, context) for prev in values[: values.index(child)])
        case ast.comprehension() | ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            return _comp_branch_proves_nonempty(parent, child, target, context)
        case _:
            return False


def _comp_branch_proves_nonempty(
    parent: ast.comprehension | ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    child: ast.AST,
    target: _ExprTarget,
    context: PythonFileContext,
) -> bool:
    if isinstance(parent, ast.comprehension):
        if isinstance(child, ast.expr) and child in parent.ifs:
            return any(_test_proves_nonempty(cond, target, context) for cond in parent.ifs[: parent.ifs.index(child)])
        return False
    gens = parent.generators
    prior_gens = gens[: gens.index(child)] if isinstance(child, ast.comprehension) and child in gens else gens
    return any(_test_proves_nonempty(cond, target, context) for gen in prior_gens for cond in gen.ifs)


def _if_branch_proves_nonempty(node: ast.If, child: ast.AST, target: _ExprTarget, context: PythonFileContext) -> bool:
    if child in node.body:
        return _test_proves_nonempty(node.test, target, context)
    if child in node.orelse:
        return _test_proves_empty(node.test, target, context)
    return False


def _ifexp_branch_proves_nonempty(
    node: ast.IfExp, child: ast.AST, target: _ExprTarget, context: PythonFileContext
) -> bool:
    if child is node.body:
        return _test_proves_nonempty(node.test, target, context)
    if child is node.orelse:
        return _test_proves_empty(node.test, target, context)
    return False


def _statement_proves_nonempty(statement: ast.stmt, target: _ExprTarget, context: PythonFileContext) -> bool:
    match statement:
        case ast.If():
            return _if_statement_proves_nonempty(statement, target, context)
        case ast.Assert(test=test):
            return _test_proves_nonempty(test, target, context)
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=receiver, attr="append" | "add"))):
            return _matches_target(receiver, target)
        case ast.Assign():
            return _assign_proves_nonempty(statement, target)
        case _:
            return False


def _if_statement_proves_nonempty(statement: ast.If, target: _ExprTarget, context: PythonFileContext) -> bool:
    if statement.body and isinstance(statement.body[-1], _EXITS):
        return not any(
            _statement_invalidates_nonempty(stmt, target) for stmt in statement.orelse
        ) and _test_proves_empty(statement.test, target, context)
    if statement.orelse and isinstance(statement.orelse[-1], _EXITS) and not isinstance(statement.orelse[0], ast.If):
        return not any(
            _statement_invalidates_nonempty(stmt, target) for stmt in statement.body
        ) and _test_proves_nonempty(statement.test, target, context)
    return False


def _assign_proves_nonempty(statement: ast.Assign, target: _ExprTarget) -> bool:
    if len(statement.targets) == 1:
        lhs = statement.targets[0]
        if isinstance(lhs, ast.Subscript) and not isinstance(lhs.slice, ast.Slice):
            return _matches_target(lhs.value, target)
    if not _matches_target(statement.value, target):
        return False
    has_nonempty_unpack = any(
        isinstance(t, ast.Tuple | ast.List) and any(not isinstance(e, ast.Starred) for e in t.elts)
        for t in statement.targets
    )
    return has_nonempty_unpack and not any(_assign_target_invalidates(t, target) for t in statement.targets)


def _test_proves_nonempty(test: ast.expr, target: _ExprTarget, context: PythonFileContext) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_test_proves_nonempty(v, target, context) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _test_proves_empty(operand, target, context)
        case ast.NamedExpr(target=named_target):
            return _matches_target(named_target, target)
        case ast.Call(func=ast.Name(id="bool" | "len"), args=[inner], keywords=[]):
            return _matches_target(inner, target) or (
                isinstance(inner, ast.NamedExpr) and _matches_target(inner.target, target)
            )
        case ast.Compare(left=_, ops=[ast.In()], comparators=[right]) if _matches_target(right, target):
            return True
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _compare_proves_nonempty(left, op, right, target, context)
        case _:
            return _matches_target(test, target)


def _test_proves_empty(test: ast.expr, target: _ExprTarget, context: PythonFileContext) -> bool:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_test_proves_empty(v, target, context) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _test_proves_nonempty(operand, target, context)
        case ast.Compare(left=_, ops=[ast.NotIn()], comparators=[right]) if _matches_target(right, target):
            return True
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _compare_proves_empty(left, op, right, target, context)
        case _:
            return False


def _compare_proves_nonempty(
    left: ast.expr, op: ast.cmpop, right: ast.expr, target: _ExprTarget, context: PythonFileContext
) -> bool:
    if _is_len_of(left, target) and (num := _int_literal(right, context)) is not None:
        return (
            (isinstance(op, ast.Gt) and num >= 0)
            or (isinstance(op, ast.GtE) and num >= 1)
            or (isinstance(op, ast.Eq) and num >= 1)
            or (isinstance(op, ast.NotEq) and num == 0)
        )
    if _is_len_of(right, target) and (num := _int_literal(left, context)) is not None:
        return (
            (isinstance(op, ast.Lt) and num >= 0)
            or (isinstance(op, ast.LtE) and num >= 1)
            or (isinstance(op, ast.Eq) and num >= 1)
            or (isinstance(op, ast.NotEq) and num == 0)
        )
    return False


def _compare_proves_empty(
    left: ast.expr, op: ast.cmpop, right: ast.expr, target: _ExprTarget, context: PythonFileContext
) -> bool:
    if _is_len_of(left, target) and (num := _int_literal(right, context)) is not None:
        return (
            (isinstance(op, ast.Eq) and num == 0)
            or (isinstance(op, ast.LtE) and num >= 0)
            or (isinstance(op, ast.Lt) and num >= 1)
            or (isinstance(op, ast.NotEq) and num >= 1)
        )
    if _is_len_of(right, target) and (num := _int_literal(left, context)) is not None:
        return (
            (isinstance(op, ast.Eq) and num == 0)
            or (isinstance(op, ast.GtE) and num >= 0)
            or (isinstance(op, ast.Gt) and num >= 1)
            or (isinstance(op, ast.NotEq) and num >= 1)
        )
    return False


def _is_len_of(expr: ast.expr, target: _ExprTarget) -> bool:
    match expr:
        case ast.Call(func=ast.Name(id="len"), args=[arg], keywords=[]):
            return _matches_target(arg, target) or (
                isinstance(arg, ast.NamedExpr) and _matches_target(arg.target, target)
            )
        case _:
            return False


def _int_literal(expr: ast.expr, context: PythonFileContext, *, depth: int = 0) -> int | None:
    if depth > _MAX_INT_RESOLVE_DEPTH:
        return None
    match expr:
        case ast.Constant(value=int() as value) if not isinstance(value, bool):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as value)) if not isinstance(value, bool):
            return -value
        case ast.Call(func=ast.Name(id="len"), args=[arg], keywords=[]):
            return _literal_length(arg, context, depth=depth + 1)
        case ast.Name(id=name):
            value = module_constant_value(name, expr, context)
            return _int_literal(value, context, depth=depth + 1) if value is not None else None
        case _:
            return None


def _literal_length(expr: ast.expr, context: PythonFileContext, *, depth: int) -> int | None:
    if depth > _MAX_INT_RESOLVE_DEPTH:
        return None
    match expr:
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            return None if any(isinstance(e, ast.Starred) for e in elts) else len(elts)
        case ast.Set(elts=elts):
            return _constant_unique_count(elts)
        case ast.Dict(keys=keys):
            return _constant_unique_count(keys)
        case ast.Constant(value=(str() | bytes()) as value):
            return len(value)
        case ast.Name(id=name):
            value = module_constant_value(name, expr, context)
            return _literal_length(value, context, depth=depth + 1) if value is not None else None
        case _:
            return None


def _constant_unique_count(items: Sequence[ast.expr | None]) -> int | None:
    values: set[object] = set()
    for item in items:
        if not isinstance(item, ast.Constant):
            return None
        values.add(item.value)
    return len(values)


def module_constant_value(name: str, at: ast.AST, context: PythonFileContext) -> ast.expr | None:
    binding = context.static_resource_provenance.binding(name, at)
    if (
        binding is None
        or context.static_resource_provenance.scope(binding) is not context.tree
        or name in context.static_resource_provenance.mutated
    ):
        return None
    return assigned_value(context.parents.get(binding), binding)
