import ast
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._declared_types import DeclaredTypes
from sarj_python_lint.rules._inline_proofs import replaces_attribute


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_types import ClassSite, KnownType


_VALUES: Final = frozenset(
    {
        "...",
        "Literal",
        "None",
        "bool",
        "bytes",
        "complex",
        "datetime.date",
        "datetime.datetime",
        "datetime.time",
        "datetime.timedelta",
        "decimal.Decimal",
        "float",
        "fractions.Fraction",
        "int",
        "pathlib.Path",
        "pathlib.PurePath",
        "pathlib.PurePosixPath",
        "range",
        "str",
        "uuid.UUID",
    }
)
_CONTAINERS: Final = frozenset(
    {"Mapping", "MutableMapping", "Sequence", "dict", "frozenset", "list", "set", "tuple", "|"}
)
_FIXED: Final = frozenset(
    {"bytes", "dict", "list", "pathlib.Path", "pathlib.PurePath", "pathlib.PurePosixPath", "set", "str"}
)
_JSON: Final = "?pydantic.JsonValue"
_ENUMS: Final = frozenset({"enum.Enum", "enum.IntEnum", "enum.StrEnum"})
_RECORDS: Final = frozenset(
    {"pydantic.BaseModel", "typing.NamedTuple", "typing.TypedDict", "typing_extensions.TypedDict"}
)
_HIDDEN_WRITES: Final = frozenset({"__dict__", "__setattr__", "setattr", "vars"})
_DATACLASS: Final = "dataclasses.dataclass"
_KEEPING: Final = frozenset({_DATACLASS, "enum.unique", "typing.final"})
_METHOD_KEEPING: Final = frozenset({"abc.abstractmethod", "typing.final", "typing.override"})
_METHOD_DECORATORS: Final = frozenset(
    {
        "classmethod",
        "property",
        "pydantic.computed_field",
        "pydantic.field_serializer",
        "pydantic.field_validator",
        "pydantic.model_serializer",
        "pydantic.model_validator",
        "staticmethod",
        "typing.override",
    }
)
_HOOKS: Final = frozenset({"__del__", "__init__", "__new__", "__post_init__", "__setattr__", "model_post_init"})


@final
class PlainRecords:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._types = DeclaredTypes(context)
        self._visited: dict[str, bool] = {}

    @property
    def types(self) -> DeclaredTypes:
        return self._types

    def is_data(self, value: ast.expr) -> bool:
        known = self._types.of(value)
        self._visited.clear()
        return known is not None and self._covers(known)

    def holds(self, value: ast.expr) -> bool:
        call = value.value if isinstance(value, ast.Await) else value
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and not self.has_fixed_method(call.func):
            return False
        self._types.start_reading()
        return self.is_data(value)

    def stays_the_same(self, value: ast.expr, before: Sequence[ast.expr]) -> bool:
        lookups = [node for node in before if isinstance(node, ast.Attribute)]
        self._types.start_reading()
        for node in (*walk(value), *(node.value for node in lookups)):
            if isinstance(node, ast.Call | ast.Await | ast.Name):
                self._types.of(node)
        files = self._types.files_read
        return not any(
            word in context.source
            for word in ("__dict__", "__getattribute__", "ctypes", "weakref")
            for context in files
        ) and not any(replaces_attribute(node.attr, context) for node in lookups for context in files[1:])

    def may_be_reassigned(self, node: ast.Attribute) -> bool:
        return self._types.may_be_reassigned(node)

    def has_fixed_method(self, node: ast.Attribute) -> bool:
        if (owner := self._types.of(node.value)) is None:
            return False
        if owner.head in _FIXED:
            return True
        site = self._types.class_of(owner)
        return (
            site is not None
            and node.attr in site.context.binding_inventory.bindings.get(site.node, {})
            and all(self._keeps_method(node.attr, context) for context in (site.context, self._context))
        )

    def _keeps_method(self, name: str, context: PythonFileContext) -> bool:
        bindings = context.binding_inventory.bindings
        return not replaces_attribute(name, context) and all(
            isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
            and all(self._types.origin(item, context) in _METHOD_KEEPING for item in method.decorator_list)
            for node in context.nodes(ast.ClassDef)
            for method in bindings.get(node, {}).get(name, ())
        )

    def _covers(self, known: KnownType) -> bool:
        if known.head in _VALUES or known.head == _JSON or known.is_repeated_alias:
            return True
        if known.head in _CONTAINERS:
            return all(self._covers(part) for part in known.args)
        if (base := self._types.base_of(known)) is not None:
            return self._covers(base)
        if (site := self._types.class_of(known)) is None:
            return False
        if known.head not in self._visited:
            self._visited[known.head] = True
            self._visited[known.head] = self._record(site) and not any(
                _may_be_replaced(site.node, context) for context in self._types.files_read
            )
        return self._visited[known.head]

    def _record(self, site: ClassSite) -> bool:
        node = site.node
        decorators = {
            self._types.origin(item.func if isinstance(item, ast.Call) else item, site.context)
            for item in node.decorator_list
        }
        if node.keywords or not decorators <= _KEEPING:
            return False
        match node.bases:
            case []:
                return _DATACLASS in decorators and self._fields(site)
            case [base]:
                pass
            case _:
                return False
        origin = self._types.origin(base, site.context)
        if origin in _ENUMS:
            return not any(isinstance(item, ast.FunctionDef) and item.name in _HOOKS for item in node.body)
        parent = self._types.annotated(base, site.context)
        above = None if parent is None else self._types.class_of(parent)
        return self._fields(site) and (origin in _RECORDS or (above is not None and self._record(above)))

    def _fields(self, site: ClassSite) -> bool:
        return all(self._keeps_data(item, site) for item in site.node.body)

    def _keeps_data(self, item: ast.stmt, site: ClassSite) -> bool:
        match item:
            case (
                ast.Assign(targets=[ast.Name(id="model_config")], value=ast.expr() as config)
                | ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.expr() as config)
            ):
                return self._forbids_extras(config, site)
            case ast.AnnAssign(annotation=ast.Subscript(value=ast.Name(id="ClassVar"))) | ast.Pass():
                return True
            case ast.AnnAssign(annotation=annotation):
                known = self._types.annotated(annotation, site.context)
                return known is not None and self._covers(known)
            case ast.Expr(value=ast.Constant()):
                return True
            case ast.FunctionDef(name=name, decorator_list=decorators):
                return (
                    name not in _HOOKS
                    and all(self._origin_or_name(decorator, site) in _METHOD_DECORATORS for decorator in decorators)
                    and not any(map(_may_store, walk(item)))
                )
            case _:
                return False

    def _forbids_extras(self, config: ast.expr, site: ClassSite) -> bool:
        context = site.context
        if isinstance(config, ast.Name):
            if (alias := self._types.alias_value(config, context)) is None:
                return False
            config, context = alias.value, alias.context
        match config:
            case ast.Call(func=callee, args=[], keywords=keywords):
                extras = [item.value for item in keywords if item.arg in {None, "extra"}]
                return self._types.origin(callee, context) == "pydantic.ConfigDict" and all(
                    isinstance(item, ast.Constant) and item.value in {"forbid", "ignore"} for item in extras
                )
            case _:
                return False

    def _origin_or_name(self, decorator: ast.expr, site: ClassSite) -> str | None:
        written = decorator.func if isinstance(decorator, ast.Call) else decorator
        return self._types.origin(written, site.context) or (written.id if isinstance(written, ast.Name) else None)


def _may_be_replaced(record: ast.ClassDef, context: PythonFileContext) -> bool:
    return (
        "__del__" in context.source
        or any(
            node is not record and record.name in {node.name, *map(terminal_name, node.bases)}
            for node in context.nodes(ast.ClassDef)
        )
        or any(
            isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name | ast.Subscript | ast.Call)
            and not (isinstance(node.value, ast.Name) and node.value.id in {"cls", "self"})
            for node in context.nodes(ast.Attribute)
        )
        or any(terminal_name(call.func) in {"__setattr__", "setattr"} for call in context.nodes(ast.Call))
    )


def _may_store(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(ctx=ast.Store()):
            return True
        case ast.Name() | ast.Attribute():
            return terminal_name(node) in _HIDDEN_WRITES
        case _:
            return False
