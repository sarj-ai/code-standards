import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._httpx_clients import stable_binding
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


OPAQUE_SCOPES = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
NESTED_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_PLAIN_TYPES = frozenset(
    {
        "Decimal",
        "Path",
        "JsonArray",
        "JsonObject",
        "JsonValue",
        "UUID",
        "bool",
        "bytes",
        "complex",
        "date",
        "datetime",
        "float",
        "int",
        "str",
        "time",
        "timedelta",
    }
)
_PLAIN_CONTAINERS = frozenset(
    {"Mapping", "MutableMapping", "Optional", "Sequence", "dict", "frozenset", "list", "set", "tuple"}
)


def builtin_instance(owner: ast.Name, context: PythonFileContext) -> bool:
    names = RuntimeNames(context)
    match names.assigned_value(owner):
        case ast.List() | ast.Dict() | ast.Set() | ast.ListComp() | ast.DictComp() | ast.SetComp() | ast.JoinedStr():
            return True
        case ast.Call(func=ast.Attribute(value=ast.Name(id="re")) as callee):
            return names.imported_qualified(callee) == "re.compile"
        case _:
            return False


def own_method(node: ast.expr, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    match node:
        case ast.Attribute(value=ast.Name(id=owner), attr=name):
            pass
        case _:
            return None
    function = context.parents.get(node)
    while function is not None and not isinstance(function, (*NESTED_DEFINITIONS, *OPAQUE_SCOPES)):
        function = context.parents.get(function)
    if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) or function.decorator_list:
        return None
    parent = context.parents.get(function)
    receiver = next(iter((*function.args.posonlyargs, *function.args.args)), None)
    if not isinstance(parent, ast.ClassDef) or receiver is None or receiver.arg != owner:
        return None
    match context.binding_inventory.bindings.get(parent, {}).get(name, ()):
        case [ast.FunctionDef(decorator_list=[]) | ast.AsyncFunctionDef(decorator_list=[]) as method]:
            return None if replaces_attribute(name, context) else method
        case _:
            return None


def declares_plain_data(context: PythonFileContext, value: ast.Call | ast.Await) -> bool:
    match value:
        case ast.Await(value=ast.Call(func=callee)):
            expected = ast.AsyncFunctionDef
        case ast.Call(func=callee):
            expected = ast.FunctionDef
        case _:
            return False
    function = (
        stable_binding(context, callee.id, callee) if isinstance(callee, ast.Name) else own_method(callee, context)
    )
    return (
        isinstance(function, expected)
        and not function.decorator_list
        and function.returns is not None
        and _plain_annotation(context, function.returns, frozenset())
    )


def _plain_annotation(context: PythonFileContext, annotation: ast.expr, seen: frozenset[str]) -> bool:
    match annotation:
        case ast.Constant(value=None) | ast.Subscript(value=ast.Name(id="Literal")):
            return True
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _plain_annotation(context, left, seen) and _plain_annotation(context, right, seen)
        case ast.Name(id=name):
            return name in seen or _plain_type(context, annotation, seen | {name})
        case ast.Subscript(value=ast.Name(id=name), slice=arguments):
            items = arguments.elts if isinstance(arguments, ast.Tuple) else [arguments]
            return name in _PLAIN_CONTAINERS and all(
                (isinstance(item, ast.Constant) and item.value is ...) or _plain_annotation(context, item, seen)
                for item in items
            )
        case _:
            return False


def _plain_type(context: PythonFileContext, name: ast.Name, seen: frozenset[str]) -> bool:
    match context.binding_inventory.bindings.get(context.tree, {}).get(name.id, ()):
        case [ast.ClassDef(type_params=[], keywords=[]) as record]:
            return _plain_record(context, record, seen)
        case [ast.Name() as target] if isinstance(alias := context.parents.get(target), ast.TypeAlias):
            return not alias.type_params and _plain_annotation(context, alias.value, seen)
        case [] | [ast.alias()]:
            return name.id in _PLAIN_TYPES
        case _:
            return False


def _plain_record(context: PythonFileContext, record: ast.ClassDef, seen: frozenset[str]) -> bool:
    bases = {terminal_name(base) for base in record.bases}
    decorators = {
        terminal_name(item.func if isinstance(item, ast.Call) else item) for item in record.decorator_list
    } - {"final"}
    return (not bases if decorators == {"dataclass"} else not decorators and len(bases) == 1) and (
        bases <= {"BaseModel", "NamedTuple", "TypedDict"}
        and all(
            (isinstance(item, ast.AnnAssign) and _plain_annotation(context, item.annotation, seen))
            or isinstance(item, ast.Pass)
            or (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant))
            for item in record.body
        )
    )


def replaces_attribute(name: str, context: PythonFileContext) -> bool:
    return any(
        node.attr == name and isinstance(node.ctx, ast.Store | ast.Del) for node in context.nodes(ast.Attribute)
    ) or any(
        terminal_name(call.func) in {"setattr", "delattr", "__setattr__", "patch", "object"}
        for call in context.nodes(ast.Call)
    )
