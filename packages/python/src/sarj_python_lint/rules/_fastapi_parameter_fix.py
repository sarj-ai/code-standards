import ast
import builtins
from functools import cached_property
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._abc_import_edit import missing_from_import, missing_typing_import
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._declared_types import Alias, DeclaredTypes
from sarj_python_lint.rules._fastapi import path_parameters


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory
    from sarj_python_lint.rules._fastapi import Route


_DEPENDENCIES: Final = frozenset({"Depends", "Security"})
_FIELDS: Final = frozenset({"Path", "Query", "Header", "Cookie", "Body", "Form", "File"})
_BODY_FIELDS: Final = frozenset({"Body", "Form", "File"})
_BODYLESS_METHODS: Final = frozenset({"get", "head"})
_MARKER_MODULES: Final = frozenset({"fastapi", "fastapi.param_functions"})
_SCALARS: Final = frozenset({"str", "int", "float", "bool", "bytes"})
_BUILTINS: Final = frozenset(dir(builtins))
_ANNOTATED: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_BODY_METHODS: Final = frozenset({"delete", "patch", "post", "put"})
_FINAL: Final = frozenset({"typing.final", "typing_extensions.final"})
_VALIDATORS: Final = frozenset({"pydantic.AfterValidator", "pydantic.BeforeValidator"})
_MAX_MODEL_BASES: Final = 6
_CONTAINERS: Final = frozenset({"list", "dict", "set", "tuple"})
_KNOWN_TYPES: Final = frozenset(
    {
        "uuid.UUID",
        "datetime.datetime",
        "datetime.date",
        "datetime.time",
        "datetime.timedelta",
        "decimal.Decimal",
        "fastapi.UploadFile",
    }
)


class _Marker(NamedTuple):
    name: str
    call: ast.Call


class _Split(NamedTuple):
    metadata: str
    default: ast.expr | None


class ParameterFixes:
    def __init__(
        self,
        context: PythonFileContext,
        function: ast.FunctionDef | ast.AsyncFunctionDef,
        routes: Sequence[Route],
    ) -> None:
        self._context = context
        self._function = function
        self._routes = routes
        self._imports = context.module_imports

    def of(self, parameter: ast.arg, default: ast.expr | None) -> tuple[Fix, ...]:
        annotation = parameter.annotation
        if not self._only_routes_use_the_function or annotation is None or not self._runtime_type(annotation):
            return ()
        annotated = self._local_name(_ANNOTATED)
        if annotated is None:
            typing_import = missing_typing_import("Annotated", self._context, before_line=self._function.lineno)
            if typing_import is None:
                return ()
            imports = [typing_import]
            annotated = "Annotated"
        else:
            imports = []
        edit = (
            self._undeclared_edit(parameter, annotation, annotated, imports)
            if default is None
            else self._default_edit(parameter, annotation, default, annotated)
        )
        if edit is None:
            return ()
        return (
            Fix(
                "Declare the parameter with Annotated",
                AutofixPolicy.SAFE,
                python_source_hash(self._context.source),
                tuple(sorted((*imports, edit), key=lambda item: (item.start_line, item.start_col))),
            ),
        )

    def is_runtime_name(self, node: ast.expr) -> bool:
        return isinstance(node, ast.Name) and not self._inventory.wildcard and self._runtime_type(node)

    @property
    def _inventory(self) -> BindingInventory:
        return self._context.binding_inventory

    @cached_property
    def _only_routes_use_the_function(self) -> bool:
        inventory = self._inventory
        name = self._function.name
        return (
            not inventory.wildcard
            and {id(route.decorator) for route in self._routes} == set(map(id, self._function.decorator_list))
            and name not in inventory.reads
            and name not in inventory.external_bindings
            and not self._read_as_attribute(name)
        )

    def _read_as_attribute(self, name: str) -> bool:
        return not isinstance(self._context.parents[self._function], ast.FunctionDef | ast.AsyncFunctionDef) and any(
            node.attr == name for node in self._context.nodes(ast.Attribute)
        )

    def _in_every_path(self, parameter: ast.arg) -> bool:
        return all(route.path is not None and parameter.arg in path_parameters(route.path) for route in self._routes)

    def _undeclared_edit(
        self, parameter: ast.arg, annotation: ast.expr, annotated: str, imports: list[TextEdit]
    ) -> TextEdit | None:
        name = self._undeclared_marker(parameter, annotation)
        if name is None or self._before_type(parameter, annotation) != ":":
            return None
        marker = self._local_name(frozenset({f"fastapi.{name}"}))
        if marker is None:
            marker = name
            fastapi_import = missing_from_import("fastapi", marker, self._context, before_line=self._function.lineno)
            if fastapi_import is None:
                return None
            imports.append(fastapi_import)
        return self._replacement(annotation, annotation, f"{annotated}[{self._text(annotation)}, {marker}()]")

    def _undeclared_marker(self, parameter: ast.arg, annotation: ast.expr) -> str | None:
        if self._in_every_path(parameter):
            is_scalar = self._plain_type(annotation) and not _accepts(annotation, None)
            return "Path" if is_scalar or self._is_checked_scalar(annotation) else None
        is_body = (
            not self._in_a_path(parameter.arg)
            and all(route.method in _BODY_METHODS for route in self._routes)
            and self._is_model(annotation)
        )
        return "Body" if is_body else None

    def _is_checked_scalar(self, annotation: ast.expr) -> bool:
        types = DeclaredTypes(self._context, refuses_rebinding=True)
        if not isinstance(annotation, ast.Name) or (alias := types.alias_value(annotation, self._context)) is None:
            return False
        match alias:
            case Alias(
                context=context,
                value=ast.Subscript(value=ast.Name() as head, slice=ast.Tuple(elts=[scalar, *metadata])),
            ):
                pass
            case _:
                return False
        return (
            types.origin(head, context) in _ANNOTATED
            and types.is_bare_scalar(scalar, context)
            and all(isinstance(item, ast.Call) and types.origin(item.func, context) in _VALIDATORS for item in metadata)
        )

    def _is_model(self, annotation: ast.expr) -> bool:
        types = DeclaredTypes(self._context, refuses_rebinding=True)
        base = annotation
        context = self._context
        for _ in range(_MAX_MODEL_BASES):
            if (site := types.bare_class(base, context)) is None:
                return base is not annotation and types.origin(base, context) == "pydantic.BaseModel"
            if len(site.node.bases) != 1 or any(
                types.origin(item, site.context) not in _FINAL for item in site.node.decorator_list
            ):
                return False
            base, context = site.node.bases[0], site.context
        return False

    def _default_edit(
        self, parameter: ast.arg, annotation: ast.expr, default: ast.expr, annotated: str
    ) -> TextEdit | None:
        marker = self._marker(parameter, default)
        if (
            marker is None
            or self._before_type(parameter, annotation) != ":"
            or self._before_default(annotation, default) != "="
            or not self._unparenthesized_end(default)
        ):
            return None
        split = self._split(parameter, marker, annotation)
        if split is None or (split.default is None and self._follows_a_default(parameter)):
            return None
        suffix = "" if split.default is None else f" = {self._text(split.default)}"
        return self._replacement(
            annotation, default, f"{annotated}[{self._text(annotation)}, {split.metadata}]{suffix}"
        )

    def _marker(self, parameter: ast.arg, node: ast.expr) -> _Marker | None:
        if (
            not isinstance(node, ast.Call)
            or not self._stable_expression(node.func)
            or (qualified := self._imports.resolved_qualified_name(node.func)) is None
        ):
            return None
        module, _, name = qualified.rpartition(".")
        if module not in _MARKER_MODULES or name not in _FIELDS | _DEPENDENCIES:
            return None
        return _Marker(name, node) if name == "Path" or not self._in_a_path(parameter.arg) else None

    def _in_a_path(self, name: str) -> bool:
        return any(route.path is not None and name in path_parameters(route.path) for route in self._routes)

    def _split(self, parameter: ast.arg, marker: _Marker, annotation: ast.expr) -> _Split | None:
        call = marker.call
        if any(keyword.arg in {None, "default_factory"} for keyword in call.keywords):
            return None
        if marker.name in _DEPENDENCIES:
            return self._metadata(call, call.args, call.keywords, None)
        defaults = [*call.args, *(keyword.value for keyword in call.keywords if keyword.arg == "default")]
        if (
            not self._plain_type(annotation)
            or len(defaults) > 1
            or not self._fits_the_routes(parameter, marker, annotation)
        ):
            return None
        default = next((value for value in defaults if not _is_ellipsis(value)), None)
        if default is not None and (marker.name == "Path" or not _matches(annotation, default)):
            return None
        return self._metadata(call, [], [keyword for keyword in call.keywords if keyword.arg != "default"], default)

    def _fits_the_routes(self, parameter: ast.arg, marker: _Marker, annotation: ast.expr) -> bool:
        if marker.name in _BODY_FIELDS and any(route.method in _BODYLESS_METHODS for route in self._routes):
            return False
        if marker.name != "Path":
            return all(self._separate_alias(item.value) for item in marker.call.keywords if item.arg == "alias")
        return (
            self._in_every_path(parameter)
            and not _accepts(annotation, None)
            and not any(keyword.arg in {"alias", "validation_alias"} for keyword in marker.call.keywords)
        )

    def _separate_alias(self, alias: ast.expr) -> bool:
        return isinstance(alias, ast.Constant) and isinstance(alias.value, str) and not self._in_a_path(alias.value)

    def _metadata(
        self, call: ast.Call, args: Sequence[ast.expr], keywords: Sequence[ast.keyword], default: ast.expr | None
    ) -> _Split | None:
        values = (*args, *(keyword.value for keyword in keywords))
        if not all(map(self._stable_expression, values)):
            return None
        text = f"{self._text(call.func)}({', '.join(map(self._text, (*args, *keywords)))})"
        expected = ast.Call(func=call.func, args=list(args), keywords=list(keywords))
        try:
            parsed = ast.parse(text, mode="eval").body
        except SyntaxError:
            return None
        return _Split(text, default) if ast.dump(parsed) == ast.dump(expected) else None

    def _follows_a_default(self, parameter: ast.arg) -> bool:
        arguments = self._function.args
        positional = [*arguments.posonlyargs, *arguments.args]
        return parameter in positional and positional.index(parameter) > len(positional) - len(arguments.defaults)

    def _runtime_type(self, node: ast.expr) -> bool:
        match node:
            case ast.Constant(value=None):
                return True
            case ast.Name(id=name):
                return self._stable_name(node) and not isinstance(self._module_binding(name), ast.Assign)
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                return all(self._runtime_type(item) and self._plain_type(item) for item in (left, right))
            case ast.Subscript(value=ast.Name(id=name) as value, slice=item) if name in _CONTAINERS:
                items = item.elts if isinstance(item, ast.Tuple) else [item]
                return self._stable_name(value) and all(map(self._runtime_type, items))
            case _:
                return False

    def _plain_type(self, node: ast.expr) -> bool:
        match node:
            case ast.Constant(value=None):
                return True
            case ast.Name(id=name):
                return (
                    (name in _SCALARS and self._imports.builtin_is_unshadowed(name))
                    or self._imports.resolved_qualified_name(node) in _KNOWN_TYPES
                    or isinstance(self._module_binding(name), ast.ClassDef)
                )
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                return self._plain_type(left) and self._plain_type(right)
            case ast.Subscript(value=ast.Name(id="list"), slice=item):
                return self._plain_type(item)
            case _:
                return False

    def _stable_expression(self, node: ast.expr) -> bool:
        match node:
            case ast.Constant():
                return True
            case ast.Name():
                return self._stable_name(node)
            case ast.Attribute(value=value):
                return isinstance(value, ast.Name | ast.Attribute) and self._stable_expression(value)
            case ast.UnaryOp(operand=operand):
                return self._stable_expression(operand)
            case ast.BinOp(left=left, right=right):
                return self._stable_expression(left) and self._stable_expression(right)
            case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
                return all(map(self._stable_expression, items))
            case ast.Dict(keys=keys, values=values):
                return all(key is not None and self._stable_expression(key) for key in keys) and all(
                    map(self._stable_expression, values)
                )
            case _:
                return False

    def _stable_name(self, node: ast.Name) -> bool:
        name = node.id
        inventory = self._inventory
        if name in inventory.external_bindings or name in inventory.mutated:
            return False
        scope = inventory.scope(self._function)
        while scope is not None and not isinstance(scope, ast.Module):
            if name in inventory.bindings.get(scope, {}) or name in _type_parameters(scope):
                return False
            scope = inventory.scope(scope)
        if name in _type_parameters(self._function):
            return False
        if name not in inventory.bindings.get(self._context.tree, {}):
            return name in _BUILTINS
        return self._module_binding(name) is not None

    def _module_binding(self, name: str) -> ast.stmt | None:
        tree = self._context.tree
        bound = self._inventory.bindings.get(tree, {}).get(name, ())
        if tree is None or len(bound) != 1:
            return None
        parents = self._context.parents
        binding = bound[0]
        statement = binding if isinstance(binding, ast.stmt) else parents[binding]
        if (
            not isinstance(
                statement,
                ast.Import | ast.ImportFrom | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef | ast.Assign,
            )
            or parents[statement] is not tree
        ):
            return None
        holder = max((item.lineno for item in tree.body if item.lineno <= self._function.lineno), default=0)
        return statement if statement.lineno < holder else None

    def _local_name(self, qualified_names: frozenset[str]) -> str | None:
        for name, target in self._imports.bindings.items():
            if f"{target.module}.{target.symbol}" in qualified_names and self._stable_name(ast.Name(name, ast.Load())):
                return name
        return None

    def _text(self, node: ast.expr | ast.keyword) -> str:
        return ast.get_source_segment(self._context.source, node) or ""

    def _before_type(self, parameter: ast.arg, annotation: ast.expr) -> str:
        return self._slice(
            parameter.lineno,
            parameter.col_offset + len(parameter.arg.encode("utf-8")),
            annotation.lineno,
            annotation.col_offset,
        ).strip()

    def _before_default(self, annotation: ast.expr, default: ast.expr) -> str:
        return self._slice(
            annotation.end_lineno or annotation.lineno,
            annotation.end_col_offset or annotation.col_offset,
            default.lineno,
            default.col_offset,
        ).strip()

    def _unparenthesized_end(self, node: ast.expr) -> bool:
        lines = self._context.source_lines
        line = node.end_lineno or node.lineno
        rest = lines[line - 1].encode("utf-8")[node.end_col_offset :].decode("utf-8").strip()
        while not rest and line < len(lines):
            line += 1
            rest = lines[line - 1].strip()
        return rest.startswith((",", ")"))

    def _slice(self, line: int, column: int, end_line: int, end_column: int) -> str:
        lines = [text.encode("utf-8") for text in self._context.source_lines[line - 1 : end_line]]
        lines[-1] = lines[-1][:end_column]
        lines[0] = lines[0][column:]
        return b"\n".join(lines).decode("utf-8")

    def _replacement(self, first: ast.expr, last: ast.expr, text: str) -> TextEdit | None:
        end_line = last.end_lineno or last.lineno
        covered = range(first.lineno, end_line + 1)
        if not comment_line_numbers(self._context.source).isdisjoint(covered):
            return None
        return TextEdit(first.lineno, first.col_offset + 1, end_line, (last.end_col_offset or 0) + 1, text)


def _is_ellipsis(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def _matches(annotation: ast.expr, default: ast.expr) -> bool:
    match default:
        case ast.Constant(value=value):
            return _accepts(annotation, value)
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as value)):
            return not isinstance(value, bool) and _accepts(annotation, value)
        case _:
            return False


def _accepts(annotation: ast.expr, value: object) -> bool:
    match annotation:
        case ast.Constant(value=None):
            return value is None
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _accepts(left, value) or _accepts(right, value)
        case ast.Name(id=name):
            return type(value).__name__ == name or (name == "float" and type(value) is int)
        case _:
            return False


def _type_parameters(scope: ast.AST) -> frozenset[str]:
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return frozenset()
    return frozenset(
        node.name
        for item in scope.type_params
        for node in walk(item)
        if isinstance(node, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple)
    )
