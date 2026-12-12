import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_NONEMPTY_WRAPPERS = frozenset({"enumerate", "frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"})
_NONEMPTY_MAPPING_VIEWS = frozenset({"items", "keys", "values"})
_EXITS = (ast.Return, ast.Raise, ast.Break, ast.Continue)
_MAX_NONEMPTY_DEPTH = 6
_MAX_INT_RESOLVE_DEPTH = 4


def enclosing_function(node: ast.AST, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    scope = context.static_resource_provenance.scope(node)
    return scope if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) else None


def is_builtin_call(call: ast.Call, name: str, context: PythonFileContext) -> bool:
    if not isinstance(call.func, ast.Name) or call.func.id != name:
        return False
    return context.static_resource_provenance.binding(name, call) is None


def in_try_except(node: ast.AST, context: PythonFileContext, exception_names: frozenset[str]) -> bool:
    current = node
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                return False
            case ast.Try(body=body, handlers=handlers) | ast.TryStar(body=body, handlers=handlers) if current in body:
                if any(
                    handler.type is None or _catches_exception(handler.type, exception_names) for handler in handlers
                ):
                    return True
            case _:
                pass
        current = parent
    return False


def _catches_exception(exc_type: ast.expr, names: frozenset[str]) -> bool:
    for node in ast.walk(exc_type):
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name) if name in names:
                return True
            case _:
                pass
    return False


def is_provably_nonempty(expr: ast.expr, at: ast.AST, context: PythonFileContext, *, depth: int = 0) -> bool:
    if depth > _MAX_NONEMPTY_DEPTH:
        return False
    if _is_nonempty_literal(expr, context):
        return True
    if (unwrapped := _unwrap_nonempty_preserving(expr, context)) is not None:
        return is_provably_nonempty(unwrapped, at, context, depth=depth + 1)
    if isinstance(expr, ast.Name) and _is_constant_nonempty_binding(expr, at, context, depth=depth):
        return True
    return _dominated_by_nonempty_guard(expr, at, context)


def _is_nonempty_literal(expr: ast.expr, context: PythonFileContext) -> bool:
    match expr:
        case ast.List(elts=elts) | ast.Tuple(elts=elts) | ast.Set(elts=elts):
            return any(not isinstance(elt, ast.Starred) for elt in elts)
        case ast.Dict(keys=keys):
            return any(key is not None for key in keys)
        case ast.Constant(value=(str() | bytes()) as value):
            return bool(value)
        case ast.Call(func=ast.Name(id="range"), args=args, keywords=[]):
            return _is_nonempty_range(args, context)
        case _:
            return False


def _is_nonempty_range(args: list[ast.expr], context: PythonFileContext) -> bool:
    ints = [_int_literal(arg, context) for arg in args]
    if any(val is None for val in ints):
        return False
    match ints:
        case [int() as stop]:
            return stop > 0
        case [int() as start, int() as stop]:
            return stop > start
        case [int() as start, int() as stop, int() as step]:
            return (step > 0 and stop > start) or (step < 0 and stop < start)
        case _:
            return False


def _unwrap_nonempty_preserving(expr: ast.expr, context: PythonFileContext) -> ast.expr | None:
    match expr:
        case (
            ast.ListComp(generators=[gen])
            | ast.SetComp(generators=[gen])
            | ast.DictComp(generators=[gen])
            | ast.GeneratorExp(generators=[gen])
        ) if not gen.ifs:
            return gen.iter
        case ast.Call(func=ast.Name(id=name), args=[inner]) if name in _NONEMPTY_WRAPPERS and is_builtin_call(
            expr, name, context
        ):
            return inner
        case ast.Call(func=ast.Name(id="map"), args=[_, inner]) if is_builtin_call(expr, "map", context):
            return inner
        case ast.Call(func=ast.Attribute(value=receiver, attr=attr), args=[], keywords=[]) if (
            attr in _NONEMPTY_MAPPING_VIEWS
        ):
            return receiver
        case _:
            return None


def _is_constant_nonempty_binding(expr: ast.Name, at: ast.AST, context: PythonFileContext, *, depth: int) -> bool:
    if (binding := context.static_resource_provenance.binding(expr.id, at)) is None:
        return False
    if (value := _assigned_value(context.parents.get(binding), binding)) is None:
        return False
    scope = context.static_resource_provenance.scope(binding)
    if scope is context.tree:
        if expr.id in context.static_resource_provenance.mutated:
            return False
        return is_provably_nonempty(value, binding, context, depth=depth + 1)
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        bindings = context.runtime_bindings.lookup(scope, expr.id)
        if bindings and len(bindings) == 1 and bindings[0] is binding and not _mutated_to_empty(scope, expr.id):
            return _is_nonempty_literal(value, context)
    return False


def _assigned_value(parent: ast.AST | None, binding: ast.AST) -> ast.expr | None:
    match parent:
        case ast.Assign(targets=[target], value=value) if target is binding:
            return value
        case ast.AnnAssign(target=target, value=value) if target is binding:
            return value
        case _:
            return None


def _mutated_to_empty(scope: ast.AST, name: str) -> bool:
    for node in ast.walk(scope):
        match node:
            case ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id=target),
                    attr="clear" | "pop" | "popleft" | "popitem" | "remove" | "discard",
                )
            ) if target == name:
                return True
            case _:
                pass
    return False


def _dominated_by_nonempty_guard(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    target = ast.dump(expr)
    current: ast.AST = at
    while (parent := context.parents.get(current)) is not None:
        if _branch_proves_nonempty(parent, current, target, context):
            return True
        if isinstance(current, ast.stmt) and any(
            _statement_proves_nonempty(sibling, target, context) for sibling in previous_statements(current, parent)
        ):
            return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return False
        current = parent
    return False


def _branch_proves_nonempty(parent: ast.AST, child: ast.AST, target: str, context: PythonFileContext) -> bool:
    match parent:
        case ast.If():
            return _if_branch_proves_nonempty(parent, child, target, context)
        case ast.IfExp():
            return _ifexp_branch_proves_nonempty(parent, child, target, context)
        case ast.While(test=test, body=body) if child in body:
            return _test_proves_nonempty(test, target, context)
        case ast.BoolOp(op=op, values=values) if isinstance(child, ast.expr) and child in values:
            preceding = values[: values.index(child)]
            predicate = _test_proves_nonempty if isinstance(op, ast.And) else _test_proves_empty
            return any(predicate(prev, target, context) for prev in preceding)
        case (
            ast.ListComp(generators=gens)
            | ast.SetComp(generators=gens)
            | ast.DictComp(generators=gens)
            | ast.GeneratorExp(generators=gens)
        ):
            return any(_test_proves_nonempty(cond, target, context) for gen in gens for cond in gen.ifs)
        case _:
            return False


def _if_branch_proves_nonempty(node: ast.If, child: ast.AST, target: str, context: PythonFileContext) -> bool:
    if child in node.body:
        return _test_proves_nonempty(node.test, target, context)
    if child in node.orelse:
        return _test_proves_empty(node.test, target, context)
    return False


def _ifexp_branch_proves_nonempty(node: ast.IfExp, child: ast.AST, target: str, context: PythonFileContext) -> bool:
    if child is node.body:
        return _test_proves_nonempty(node.test, target, context)
    if child is node.orelse:
        return _test_proves_empty(node.test, target, context)
    return False


def _statement_proves_nonempty(statement: ast.stmt, target: str, context: PythonFileContext) -> bool:
    match statement:
        case ast.If(test=test, body=[*_, last]) if isinstance(last, _EXITS) and not statement.orelse:
            return _test_proves_empty(test, target, context)
        case ast.Assert(test=test):
            return _test_proves_nonempty(test, target, context)
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=receiver, attr="append" | "add"))) if (
            ast.dump(receiver) == target
        ):
            return True
        case ast.Assign(targets=[ast.Subscript(value=receiver)]) if ast.dump(receiver) == target:
            return True
        case _:
            return False


def _test_proves_nonempty(test: ast.expr, target: str, context: PythonFileContext) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_test_proves_nonempty(v, target, context) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _test_proves_empty(operand, target, context)
        case ast.Compare(left=_, ops=[ast.In()], comparators=[right]) if ast.dump(right) == target:
            return True
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _compare_proves_nonempty(left, op, right, target, context)
        case _:
            return ast.dump(test) == target


def _test_proves_empty(test: ast.expr, target: str, context: PythonFileContext) -> bool:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_test_proves_empty(v, target, context) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _test_proves_nonempty(operand, target, context)
        case ast.Compare(left=_, ops=[ast.NotIn()], comparators=[right]) if ast.dump(right) == target:
            return True
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _compare_proves_empty(left, op, right, target, context)
        case _:
            return False


def _compare_proves_nonempty(
    left: ast.expr, op: ast.cmpop, right: ast.expr, target: str, context: PythonFileContext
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
    left: ast.expr, op: ast.cmpop, right: ast.expr, target: str, context: PythonFileContext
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


def _is_len_of(expr: ast.expr, target: str) -> bool:
    match expr:
        case ast.Call(func=ast.Name(id="len"), args=[arg], keywords=[]):
            return ast.dump(arg) == target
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
        case ast.Name(id=name):
            binding = context.static_resource_provenance.binding(name, expr)
            if (
                binding is None
                or context.static_resource_provenance.scope(binding) is not context.tree
                or name in context.static_resource_provenance.mutated
            ):
                return None
            value = _assigned_value(context.parents.get(binding), binding)
            return _int_literal(value, context, depth=depth + 1) if value is not None else None
        case _:
            return None
