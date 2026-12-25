import ast
from functools import cached_property
import re
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_execution_calls


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_MARKER: Final = "_"
_ASSIGNMENT: Final = re.compile(r"_[ \t]*=[ \t]*")
_FUTURE_TYPES: Final = frozenset({"asyncio.Future", "asyncio.Task"})
_FUTURE_MAKERS: Final = frozenset({"asyncio.create_task", "asyncio.ensure_future"})
_DATABASE_HANDLES: Final[Mapping[str, bool]] = {
    f"psycopg.{prefix}{kind}": bool(prefix) for prefix in ("", "Async") for kind in ("Connection", "Cursor")
}
_DATABASE_OWNERS: Final = frozenset(
    {*_DATABASE_HANDLES, "psycopg_pool.ConnectionPool", "psycopg_pool.AsyncConnectionPool"}
)
_HANDLE_SOURCES: Final = frozenset({"connection", "cursor"})
_COLLECTIONS: Final = frozenset({"builtins.frozenset", "builtins.list", "builtins.set", "builtins.tuple"})


@final
class DiscardFixes:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.names = RuntimeNames(context)
        self.inventory = context.binding_inventory
        self._databases: dict[tuple[_Function, str], bool] = {}

    @cached_property
    def removable_name(self) -> bool:
        return (
            not self.context.dynamic_namespace
            and _MARKER not in self.inventory.external_bindings
            and not any(node.id == _MARKER and isinstance(node.ctx, ast.Del) for node in self.context.nodes(ast.Name))
            and not any(
                isinstance(node.target, ast.Name) and node.target.id == _MARKER
                for node in self.context.nodes(ast.AugAssign)
            )
        )

    def unbound(self, assignment: ast.Assign, binding: str) -> bool:
        function = self.inventory.scope(assignment)
        return (
            isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
            and _ASSIGNMENT.fullmatch(binding) is not None
            and self._retains_nothing(assignment.value, function)
        )

    def _retains_nothing(self, value: ast.expr, function: _Function) -> bool:
        match value:
            case ast.Await(value=ast.Call() as call):
                return self._executes_query(call, function, awaited=True) or (
                    not self._repeats(value, function) and self._waits_for_held_futures(call, function)
                )
            case ast.Await(value=ast.Name() as name):
                return not self._repeats(value, function) and self._keeps_future(name, function)
            case ast.Call(func=ast.Attribute(value=ast.Name() as name, attr="cancel")):
                return self._holds_future(name, function)
            case ast.Call():
                return self._executes_query(value, function, awaited=False)
            case _:
                return False

    @cached_property
    def _queries(self) -> frozenset[ast.Call]:
        return frozenset(psycopg_execution_calls(self.context, include_injected=True, include_probes=True))

    def _executes_query(self, call: ast.Call, function: _Function, *, awaited: bool) -> bool:
        match call.func:
            case ast.Attribute(value=ast.Name() as handle, attr="execute"):
                bindings = self._bindings(handle, function)
                return (
                    bool(bindings)
                    and all(self._binds_handle(binding, function, awaited=awaited) for binding in bindings)
                    and call in self._queries
                )
            case _:
                return False

    def _binds_handle(self, binding: ast.AST, function: _Function, *, awaited: bool) -> bool:
        parent = self.context.parents.get(binding)
        match binding, parent:
            case ast.arg(), ast.arguments():
                declared = self._declared_type(binding, parent)
                return declared is not None and _DATABASE_HANDLES.get(declared) is awaited
            case (
                ast.Name(),
                ast.withitem(context_expr=ast.Call(func=ast.Attribute(value=owner, attr=source)), optional_vars=target),
            ):
                return (
                    target is binding
                    and source in _HANDLE_SOURCES
                    and self._is_database(owner, function)
                    and isinstance(self.context.parents.get(parent), ast.AsyncWith) is awaited
                )
            case _:
                return False

    def _is_database(self, owner: ast.expr, function: _Function) -> bool:
        match owner:
            case ast.Attribute(value=ast.Name(id="self")):
                return True
            case ast.Name(id=name):
                if (known := self._databases.get((function, name))) is not None:
                    return known
                self._databases[function, name] = False
                bindings = self._bindings(owner, function)
                proven = bool(bindings) and all(self._binds_database(binding, function) for binding in bindings)
                self._databases[function, name] = proven
                return proven
            case _:
                return False

    def _binds_database(self, binding: ast.AST, function: _Function) -> bool:
        parent = self.context.parents.get(binding)
        match binding, parent:
            case ast.arg(), ast.arguments():
                return self._declared_type(binding, parent) in _DATABASE_OWNERS
            case (
                ast.Name(),
                ast.withitem(context_expr=ast.Call(func=ast.Attribute(value=owner, attr=source)), optional_vars=target),
            ):
                return target is binding and source in _HANDLE_SOURCES and self._is_database(owner, function)
            case _:
                return False

    def _declared_type(self, parameter: ast.arg, arguments: ast.arguments) -> str | None:
        if parameter.annotation is None or parameter is arguments.vararg or parameter is arguments.kwarg:
            return None
        annotation = parameter.annotation
        declared = annotation.value if isinstance(annotation, ast.Subscript) else annotation
        root = root_name(declared)
        if root is None or root in self.context.type_parameter_names or root in self._class_names:
            return None
        return self.names.imported_qualified(declared)

    @cached_property
    def _class_names(self) -> frozenset[str]:
        return frozenset(
            name
            for scope, names in self.inventory.bindings.items()
            if isinstance(scope, ast.ClassDef)
            for name in names
        )

    def _repeats(self, node: ast.AST, function: _Function) -> bool:
        while (parent := self.context.parents.get(node)) is not None and parent is not function:
            if isinstance(parent, ast.For | ast.AsyncFor | ast.While):
                return True
            node = parent
        return False

    def _bindings(self, name: ast.Name, function: _Function) -> Sequence[ast.AST]:
        if name.id in self.inventory.external_bindings:
            return ()
        return self.inventory.bindings.get(function, {}).get(name.id, ())

    def _keeps_future(self, name: ast.Name, function: _Function) -> bool:
        return len(self._bindings(name, function)) == 1 and self._holds_future(name, function)

    def _holds_future(self, name: ast.Name, function: _Function) -> bool:
        bindings = self._bindings(name, function)
        return bool(bindings) and all(map(self._binds_future, bindings))

    def _binds_future(self, binding: ast.AST) -> bool:
        parent = self.context.parents.get(binding)
        match binding, parent:
            case ast.arg(), ast.arguments():
                return self._declared_type(binding, parent) in _FUTURE_TYPES
            case _:
                value = _assigned_value(binding, parent)
                return isinstance(value, ast.Call) and self.names.imported_qualified(value.func) in _FUTURE_MAKERS

    def _waits_for_held_futures(self, call: ast.Call, function: _Function) -> bool:
        if call.keywords or len(call.args) != 1 or self.names.imported_qualified(call.func) != "asyncio.wait":
            return False
        match call.args[0]:
            case ast.Name() as name:
                return self._holds_collection(name, function)
            case ast.Tuple(elts=elements) | ast.List(elts=elements) | ast.Set(elts=elements):
                return all(
                    isinstance(element, ast.Name) and len(self._bindings(element, function)) == 1
                    for element in elements
                )
            case _:
                return False

    def _holds_collection(self, name: ast.Name, function: _Function) -> bool:
        if any(
            isinstance(self.context.parents.get(read), ast.Attribute | ast.Subscript)
            for read in self.inventory.reads.get(name.id, ())
        ):
            return False
        match self._bindings(name, function):
            case [binding]:
                value = _assigned_value(binding, self.context.parents.get(binding))
            case _:
                return False
        return isinstance(value, ast.List | ast.Set | ast.Tuple | ast.ListComp | ast.SetComp) or (
            isinstance(value, ast.Call) and self.names.qualified(value.func) in _COLLECTIONS
        )


def _assigned_value(binding: ast.AST, parent: ast.AST | None) -> ast.expr | None:
    match parent:
        case ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=value) if target is binding:
            return value
        case _:
            return None
