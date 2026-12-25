import ast
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._httpx_clients import stable_binding
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


OPAQUE_SCOPES = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
NESTED_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_BUILTIN_TYPES = frozenset(
    {"bool", "bytes", "complex", "dict", "float", "frozenset", "int", "list", "set", "str", "tuple"}
)
_IMPORTED_TYPES: Final[Mapping[str, frozenset[str]]] = {
    "collections.abc": frozenset({"Mapping", "MutableMapping", "Sequence"}),
    "dataclasses": frozenset({"dataclass"}),
    "datetime": frozenset({"date", "datetime", "time", "timedelta"}),
    "decimal": frozenset({"Decimal"}),
    "pathlib": frozenset({"Path"}),
    "pydantic": frozenset({"BaseModel", "JsonValue"}),
    "typing": frozenset({"Literal", "Mapping", "MutableMapping", "NamedTuple", "Optional", "Sequence", "TypedDict"}),
    "uuid": frozenset({"UUID"}),
}
_JSON_ALIASES = frozenset({"JsonArray", "JsonObject", "JsonValue"})
_GENERIC_TYPES = frozenset(
    {"Mapping", "MutableMapping", "Optional", "Sequence", "dict", "frozenset", "list", "set", "tuple"}
)
_RECORD_BASES = frozenset({"BaseModel", "NamedTuple", "TypedDict"})
_INCOMPLETE_TYPES = _GENERIC_TYPES | _RECORD_BASES | {"Literal", "dataclass"}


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
    if (
        not isinstance(parent, ast.ClassDef)
        or receiver is None
        or receiver.arg != owner
        or _rebinds(function, owner)
        or _overridden(parent, name, context)
    ):
        return None
    match context.binding_inventory.bindings.get(parent, {}).get(name, ()):
        case [ast.FunctionDef(decorator_list=[]) | ast.AsyncFunctionDef(decorator_list=[]) as method]:
            return None if replaces_attribute(name, context) else method
        case _:
            return None


def _rebinds(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    return any(
        isinstance(node, ast.Name) and node.id == name and not isinstance(node.ctx, ast.Load) for node in walk(function)
    )


def _overridden(owner: ast.ClassDef, name: str, context: PythonFileContext) -> bool:
    bindings = context.binding_inventory.bindings
    return any(node is not owner and name in bindings.get(node, {}) for node in context.nodes(ast.ClassDef))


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
        and "__del__" not in context.source
        and _PlainTypes(context).covers(function.returns)
    )


@final
class _PlainTypes:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._visited: set[str] = set()

    def covers(self, annotation: ast.expr) -> bool:
        match annotation:
            case ast.Constant(value=None):
                return True
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                return self.covers(left) and self.covers(right)
            case ast.Name(id=name):
                if name in self._visited:
                    return True
                self._visited.add(name)
                return self._named(annotation)
            case ast.Subscript(value=ast.Name(id="Literal") as literal):
                return self._known(literal)
            case ast.Subscript(value=ast.Name(id=name) as container, slice=arguments):
                items = arguments.elts if isinstance(arguments, ast.Tuple) else [arguments]
                return (
                    name in _GENERIC_TYPES
                    and self._known(container)
                    and all(
                        (isinstance(item, ast.Constant) and item.value is ...) or self.covers(item) for item in items
                    )
                )
            case _:
                return False

    def _named(self, name: ast.Name) -> bool:
        match self._bindings(name.id):
            case [ast.ClassDef(type_params=[], keywords=[]) as record]:
                return self._record(record)
            case [ast.Name() as target] if isinstance(alias := self._context.parents.get(target), ast.TypeAlias):
                return not alias.type_params and self.covers(alias.value)
            case _:
                return name.id not in _INCOMPLETE_TYPES and self._known(name)

    def _bindings(self, name: str) -> tuple[ast.AST, ...]:
        return tuple(
            node for scope in self._context.binding_inventory.bindings.values() for node in scope.get(name, ())
        )

    def _known(self, name: ast.expr) -> bool:
        if not isinstance(name, ast.Name):
            return False
        match self._bindings(name.id):
            case []:
                return name.id in _BUILTIN_TYPES and not self._context.has_wildcard_import
            case [ast.alias(name=imported, asname=None) as alias]:
                source = self._context.parents.get(alias)
                return isinstance(source, ast.ImportFrom) and (
                    imported in _JSON_ALIASES
                    or (source.level == 0 and imported in _IMPORTED_TYPES.get(source.module or "", ()))
                )
            case _:
                return False

    def _record(self, record: ast.ClassDef) -> bool:
        decorators = [item.func if isinstance(item, ast.Call) else item for item in record.decorator_list]
        kinds = [item for item in decorators if terminal_name(item) != "final"]
        subclassed = any(
            terminal_name(base) == record.name for node in self._context.nodes(ast.ClassDef) for base in node.bases
        )
        match kinds, record.bases:
            case ([ast.Name(id="dataclass") as kind], []) | ([], [ast.Name() as kind]):
                known = self._known(kind) and kind.id in {"dataclass", *_RECORD_BASES}
            case _:
                return False
        return (
            known
            and not subclassed
            and all(
                (isinstance(item, ast.AnnAssign) and self.covers(item.annotation))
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
