import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Mapping


_READ_METHODS: Final = frozenset({"get", "items", "keys", "values", "__getitem__", "__contains__"})
_VIEW_METHODS: Final = frozenset({"items", "keys", "values"})
_READING_CALLS: Final = frozenset(
    {
        "all",
        "any",
        "dict",
        "enumerate",
        "filter",
        "frozenset",
        "iter",
        "len",
        "list",
        "map",
        "max",
        "min",
        "set",
        "sorted",
        "sum",
        "tuple",
        "zip",
        "MappingProxyType",
    }
)


def unread_names(
    node: ast.AST, parents: Mapping[ast.AST, ast.AST], bare: frozenset[str], candidates: frozenset[str]
) -> frozenset[str]:
    match node:
        case ast.Name(id=name, ctx=ast.Load()) if name in bare:
            unread = not is_read(node, parents)
        case ast.Attribute(attr=name, ctx=ast.Load()) if name in candidates:
            unread = not is_read(node, parents)
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if name in bare:
            unread = not _declaration(node, parents)
        case ast.Attribute(attr=name, ctx=ast.Store() | ast.Del()) if name in candidates:
            unread = True
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return candidates.intersection(names)
        case ast.ImportFrom(names=aliases):
            return candidates.intersection(alias.name for alias in aliases if alias.asname not in {None, alias.name})
        case _:
            return frozenset()
    return frozenset({name}) if unread else frozenset()


def _declaration(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(node):
        case ast.AnnAssign(target=target) as statement if target is node:
            return isinstance(parents.get(statement), ast.Module | ast.ClassDef)
        case ast.Assign(targets=targets) as statement if any(target is node for target in targets):
            return isinstance(parents.get(statement), ast.ClassDef)
        case _:
            return False


def is_read(node: ast.expr, parents: Mapping[ast.AST, ast.AST], *, aliased: bool = False) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.Subscript(value=value, ctx=ast.Load()) if value is node:
            return True
        case ast.Attribute(value=value, attr=attribute) if value is node:
            call = parents.get(parent)
            return (
                attribute in _READ_METHODS
                and isinstance(call, ast.Call)
                and call.func is parent
                and not _reversed_view(call, attribute, parents)
            )
        case ast.Compare(ops=[ast.Eq() | ast.NotEq()]):
            return True
        case ast.Compare(comparators=comparators, ops=ops):
            return any(item is node for item in comparators) and all(isinstance(op, ast.In | ast.NotIn) for op in ops)
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is node
        case ast.Call(func=ast.Name(id=function), args=args) if function in _READING_CALLS:
            return any(argument is node for argument in args)
        case ast.Call(func=ast.Attribute(value=ast.Constant(value=str()), attr="join"), args=[argument]):
            return argument is node
        case ast.IfExp(test=test):
            return test is not node and is_read(parent, parents, aliased=aliased)
        case ast.Assign(targets=[ast.Name(id=alias)]):
            return not aliased and _alias_read(alias, parent, parents)
        case ast.keyword(arg=None) | ast.Starred():
            return True
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case ast.Return():
            return _returns_mapping(parent, parents)
        case _:
            return False


def _reversed_view(call: ast.Call, method: str, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(call):
        case ast.Call(func=ast.Name(id="reversed")):
            return method in _VIEW_METHODS
        case _:
            return False


def _alias_read(alias: str, statement: ast.Assign, parents: Mapping[ast.AST, ast.AST]) -> bool:
    scope = parents.get(statement)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        scope = parents.get(scope)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    return all(_keeps_alias_read_only(node, alias, parents) for node in walk_ast(scope))


def _keeps_alias_read_only(node: ast.AST, alias: str, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match node:
        case ast.Name(id=name, ctx=ast.Load()) if name == alias:
            return is_read(node, parents, aliased=True)
        case ast.Name(id=name) if name == alias:
            match parents.get(node):
                case ast.Assign(targets=[_], value=ast.Name() | ast.Attribute() | ast.IfExp()):
                    return True
                case _:
                    return False
        case ast.arg(arg=name):
            return name != alias
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return alias not in names
        case _:
            return True


def _returns_mapping(statement: ast.Return, parents: Mapping[ast.AST, ast.AST]) -> bool:
    scope = parents.get(statement)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        scope = parents.get(scope)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    match scope.returns:
        case ast.Subscript(value=ast.Name(id="Mapping") | ast.Attribute(attr="Mapping")) | (
            ast.Name(id="Mapping") | ast.Attribute(attr="Mapping")
        ):
            return True
        case _:
            return False


def exported_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for statement in tree.body:
        if _targets_dunder_all(statement):
            names.update(
                node.value
                for node in walk_ast(statement)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            )
    return frozenset(names)


def _targets_dunder_all(statement: ast.stmt) -> bool:
    match statement:
        case ast.Assign(targets=targets):
            return any(isinstance(target, ast.Name) and target.id == "__all__" for target in targets)
        case (ast.AnnAssign(target=ast.Name(id="__all__")) | ast.AugAssign(target=ast.Name(id="__all__"))) | ast.Expr(
            value=ast.Call(func=ast.Attribute(value=ast.Name(id="__all__")))
        ):
            return True
        case _:
            return False
