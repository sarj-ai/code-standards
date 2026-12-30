from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rules._imports import ImportIndex


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MAX_ALIAS_DEPTH = 32
_JSON_SCALARS = frozenset({"bool", "float", "int", "str"})
_MAPPING_ANNOTATIONS = frozenset(
    {
        "typing.Dict",
        "typing.Mapping",
        "typing.MutableMapping",
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
        "collections.UserDict",
    }
)


@dataclass(frozen=True, slots=True)
class ResolvedAnnotation:
    expression: ast.expr
    at: ast.expr


class AnnotationOrigins:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.provenance = context.static_resource_provenance
        self.imports = {
            node: ImportIndex.from_tree(ast.Module(body=[node], type_ignores=[]))
            for node in context.nodes(ast.Import, ast.ImportFrom)
        }
        self._import_names = frozenset(name for index in self.imports.values() for name in index.bindings)
        self._recursive_json_cache: dict[ast.expr, bool] = {}
        self._plain_json_cache: dict[ast.expr, bool] = {}

    def alias_value(self, node: ast.Name, at: ast.AST) -> ast.expr | None:
        value = self.context.annotation_semantics.aliases.get(node.id)
        if value is None:
            return None
        binding = self.binding(node.id, at)
        if not isinstance(binding, ast.Name):
            return None
        parent = self.context.parents.get(binding)
        if isinstance(parent, ast.TypeAlias | ast.AnnAssign) and parent.value is value:
            return value
        return None

    def recursive_json_alias(self, node: ast.Name, at: ast.AST) -> bool:
        if (value := self.alias_value(node, at)) is None:
            return False
        if value not in self._recursive_json_cache:
            self._recursive_json_cache[value] = self._has_recursive_union(node.id, value)
        return self._recursive_json_cache[value]

    def plain_json_alias(self, node: ast.Name, at: ast.AST) -> bool:
        if (value := self.alias_value(node, at)) is None:
            return False
        if value not in self._plain_json_cache:
            self._plain_json_cache[value] = self._plain_json_members(node.id, value)
        return self._plain_json_cache[value]

    def _plain_json_members(self, name: str, value: ast.expr) -> bool:
        pending = [(value, value)]
        expanded = {name}
        parse = self.context.annotation_semantics.parse
        while pending:
            expression, at = pending.pop()
            parsed = parse(expression) if isinstance(expression, ast.Constant) else expression
            if (members := self._union_members(parsed, at)) is not None:
                pending.extend((member, at) for member in members)
            elif isinstance(parsed, ast.Name) and (inner := self._alias_member(parsed, at)) is not None:
                if parsed.id not in expanded:
                    expanded.add(parsed.id)
                    pending.append((inner, inner))
            elif not self._plain_json_leaf(parsed, name, at):
                return False
        return True

    def _plain_json_leaf(self, node: ast.expr | None, name: str, at: ast.expr) -> bool:
        match node:
            case ast.Constant(value=None):
                return True
            case ast.Name(id=scalar) if scalar in _JSON_SCALARS:
                return self.builtin(node, scalar, at)
            case ast.Subscript(value=origin, slice=element):
                if self._self_keyed_mapping(node, name, at):
                    return True
                member = self.context.annotation_semantics.parse(element)
                return (
                    (self.builtin(origin, "list", at) or self.qualified(origin, at) == "typing.List")
                    and isinstance(member, ast.Name)
                    and member.id == name
                )
            case _:
                return False

    def _has_recursive_union(self, name: str, value: ast.expr) -> bool:
        pending = [(value, value)]
        expanded = {name}
        union = False
        recursive = False
        parse = self.context.annotation_semantics.parse
        while pending:
            expression, at = pending.pop()
            parsed = parse(expression) if isinstance(expression, ast.Constant) else expression
            if (members := self._union_members(parsed, at)) is not None:
                union = True
                pending.extend((member, at) for member in members)
            elif isinstance(parsed, ast.Name) and parsed.id not in expanded:
                expanded.add(parsed.id)
                if (inner := self._alias_member(parsed, at)) is not None:
                    pending.append((inner, inner))
            elif isinstance(parsed, ast.Subscript):
                recursive |= self._self_keyed_mapping(parsed, name, at)
            if union and recursive:
                return True
        return False

    def _union_members(self, node: ast.expr | None, at: ast.expr) -> list[ast.expr] | None:
        match node:
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                return [left, right]
            case ast.Subscript(value=origin, slice=ast.Tuple(elts=members)) if self.qualified(origin, at) in {
                "typing.Union",
                "typing_extensions.Union",
            }:
                return members
            case _:
                return None

    def _alias_member(self, node: ast.Name, at: ast.expr) -> ast.expr | None:
        if (value := self.alias_value(node, at)) is not None:
            return value
        match self.binding(node.id, at):
            case ast.ClassDef(
                bases=[ast.Subscript() as base], keywords=[], decorator_list=[], body=[ast.Pass()], type_params=[]
            ):
                return base
            case _:
                return None

    def mapping_value(self, node: ast.expr) -> ast.expr | None:
        match self.context.annotation_semantics.parse(node):
            case ast.Subscript(value=origin, slice=ast.Tuple(elts=[_, value])) if self._mapping(origin, node):
                return value
            case _:
                return None

    def _mapping(self, origin: ast.expr, at: ast.AST) -> bool:
        return self.builtin(origin, "dict", at) or self.qualified(origin, at) in _MAPPING_ANNOTATIONS

    def _self_keyed_mapping(self, node: ast.Subscript, alias: str, at: ast.AST) -> bool:
        match node.slice:
            case ast.Tuple(elts=[key, value]):
                member = self.context.annotation_semantics.parse(value)
                return (
                    self._mapping(node.value, at)
                    and self.builtin(key, "str", at)
                    and isinstance(member, ast.Name)
                    and member.id == alias
                )
            case _:
                return False

    def resolve_annotation(self, node: ast.expr, *, at: ast.expr | None = None) -> ResolvedAnnotation | None:
        current = node
        scope = node if at is None else at
        seen: set[str] = set()
        for _ in range(_MAX_ALIAS_DEPTH):
            parsed = self.context.annotation_semantics.parse(current)
            if parsed is None:
                return None
            if isinstance(parsed, ast.Name):
                if self.shadowed(parsed.id, scope):
                    return None
                value = self.alias_value(parsed, scope)
                if value is not None:
                    if parsed.id in seen:
                        return None
                    seen.add(parsed.id)
                    current = scope = value
                    continue
            return ResolvedAnnotation(parsed, scope)
        return None

    def shadowed(self, name: str, at: ast.AST) -> bool:
        return type_parameter_shadow(name, at, self.context)

    def qualified(self, node: ast.expr, at: ast.AST) -> str | None:
        root = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if (
            not isinstance(root, ast.Name)
            or root.id not in self._import_names
            or root.id in self.provenance.mutated
            or root.id in self.provenance.external_bindings
        ):
            return None
        binding = self.binding(root.id, at)
        parent = self.context.parents.get(binding) if binding is not None else None
        index = self.imports.get(parent) if isinstance(parent, ast.Import | ast.ImportFrom) else None
        return index.resolved_qualified_name(node) if index is not None else None

    def builtin(self, node: ast.expr, name: str, at: ast.AST) -> bool:
        if not (
            self.provenance.builtin_namespace_only_read
            and isinstance(node, ast.Name)
            and node.id == name
            and not type_parameter_shadow(name, at, self.context)
            and self.binding(name, at) is None
        ):
            return False
        scope = self.provenance.scope(self._lookup_at(at))
        while scope is not None:
            if name in self.provenance.bindings.get(scope, {}):
                return False
            scope = self.provenance.scope(scope)
        return True

    def binding(self, name: str, at: ast.AST) -> ast.AST | None:
        if type_parameter_shadow(name, at, self.context):
            return None
        return self.provenance.binding(name, self._lookup_at(at))

    def _lookup_at(self, at: ast.AST) -> ast.AST:
        current = at
        while (parent := self.context.parents.get(current)) is not None:
            match parent:
                case ast.Lambda() | ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                    return at
                case ast.arg() if current is parent.annotation:
                    arguments = self.context.parents.get(parent)
                    function = self.context.parents.get(arguments) if arguments is not None else None
                    return function if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) else at
                case ast.FunctionDef() | ast.AsyncFunctionDef() if current is parent.returns:
                    return parent
                case _:
                    current = parent
        return at


def annotation_reference(node: ast.expr, context: PythonFileContext) -> bool:
    child: ast.AST = node
    parent = context.parents.get(child)
    while isinstance(parent, ast.Subscript | ast.BinOp | ast.Tuple):
        child = parent
        parent = context.parents.get(child)
    match parent:
        case ast.arg(annotation=value) | ast.AnnAssign(annotation=value) | ast.TypeAlias(value=value):
            return value is child
        case ast.FunctionDef(returns=value) | ast.AsyncFunctionDef(returns=value):
            return value is child
        case _:
            return False


def type_parameter_shadow(name: str, at: ast.AST, context: PythonFileContext) -> bool:
    if name not in context.type_parameter_names:
        return False
    outside: set[ast.AST] = set()
    current = at
    while (parent := context.parents.get(current)) is not None:
        if (
            isinstance(parent, ast.arguments)
            and (current in parent.defaults or current in parent.kw_defaults)
            and (owner := context.parents.get(parent)) is not None
        ):
            outside.add(owner)
        if (
            isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.TypeAlias)
            and parent not in outside
            and not (
                isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
                and current in parent.decorator_list
            )
            and any(
                isinstance(parameter, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple) and parameter.name == name
                for parameter in parent.type_params
            )
        ):
            return True
        current = parent
    return False
