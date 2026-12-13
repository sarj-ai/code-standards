from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._enum_declarations import class_enum_members
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from sarj_python_lint.rules._project_index import SymbolRef


ENUM_BASES: Final = frozenset({"enum.Enum", "enum.StrEnum", "enum.IntEnum"})
_ENUM_DECORATORS: Final = frozenset({"enum.unique", "enum.verify", "typing.final", "typing_extensions.final"})
MAX_DEPTH: Final = 8


@dataclass(frozen=True, slots=True)
class ResolvedClass:
    node: ast.ClassDef
    facts: AnnotationOrigins


class ClassResolver:
    def __init__(self, context: PythonFileContext) -> None:
        self.local = AnnotationOrigins(context)
        self.project = context.session.project
        self.modules: dict[str, AnnotationOrigins | None] = {}
        if self.project is not None and (unit := self.project.unit(context.path)) is not None and unit.module:
            self.modules[unit.module] = self.local

    def qualified_name(self, model: ResolvedClass) -> str:
        path = model.facts.context.path
        unit = self.project.unit(path) if self.project is not None else None
        module = unit.module if unit is not None and unit.module is not None else path.stem
        return f"{module}.{model.node.name}"

    def reference(self, node: ast.expr, facts: AnnotationOrigins, at: ast.AST) -> ResolvedClass | None:
        root = _root_name(node, facts)
        return self._resolve(node, root, facts.binding(root.id, at), facts) if root is not None else None

    def runtime_reference(self, node: ast.expr, facts: AnnotationOrigins, at: ast.AST) -> ResolvedClass | None:
        if (root := _root_name(node, facts)) is None:
            return None
        return self._resolve(node, root, facts.provenance.runtime_binding(root.id, at), facts)

    def _resolve(
        self, node: ast.expr, root: ast.Name, binding: ast.AST | None, facts: AnnotationOrigins
    ) -> ResolvedClass | None:
        match binding, node:
            case ast.ClassDef(), _ if root is node:
                return ResolvedClass(binding, facts)
            case ast.alias(), ast.Name() | ast.Attribute():
                return self._imported(self._import_symbol(node, binding, facts))
            case _:
                return None

    def _import_symbol(
        self, node: ast.Name | ast.Attribute, binding: ast.alias, facts: AnnotationOrigins
    ) -> SymbolRef | None:
        if self.project is None or (unit := self.project.unit(facts.context.path)) is None:
            return None
        statement = facts.context.parents.get(binding)
        if isinstance(statement, ast.Import | ast.ImportFrom):
            return ProjectIndexSet.imported_symbol(unit, node, statement)
        return None

    def _imported(self, symbol: SymbolRef | None) -> ResolvedClass | None:
        for _ in range(MAX_DEPTH):
            if symbol is None or (facts := self._module(symbol.module)) is None:
                return None
            context = facts.context
            if symbol.name in facts.provenance.mutated | facts.provenance.external_bindings:
                return None
            match facts.provenance.bindings.get(context.tree, {}).get(symbol.name, ()):
                case [ast.ClassDef() as declaration]:
                    return ResolvedClass(declaration, facts)
                case [ast.alias() as binding]:
                    symbol = self._import_symbol(ast.Name(id=symbol.name, ctx=ast.Load()), binding, facts)
                case _:
                    return None
        return None

    def _module(self, name: str) -> AnnotationOrigins | None:
        if name not in self.modules:
            self.modules[name] = None
            if self.project is not None and (unit := self.project.source_unit(name)) is not None:
                context = PythonFileContext(unit.path, unit.source, self.local.context.session)
                if context.tree is not None and not context.has_wildcard_import and not context.dynamic_namespace:
                    self.modules[name] = AnnotationOrigins(context)
        return self.modules[name]

    def is_enum(self, model: ResolvedClass, *, depth: int = 0) -> bool:
        if depth >= MAX_DEPTH or model.node.keywords:
            return False
        for decorator in model.node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if model.facts.qualified(target, target) not in _ENUM_DECORATORS:
                return False
        return any(self._enum_base(base, model.facts, depth) for base in model.node.bases)

    def _enum_base(self, base: ast.expr, facts: AnnotationOrigins, depth: int) -> bool:
        if facts.qualified(base, base) in ENUM_BASES:
            return True
        parent = self.reference(base, facts, base)
        return parent is not None and self.is_enum(parent, depth=depth + 1)

    def value_type(self, node: ast.expr, *, depth: int = 0) -> ResolvedClass | None:
        if depth >= MAX_DEPTH:
            return None
        match node:
            case ast.Name():
                return self._bound_type(node, depth)
            case ast.Attribute(value=receiver, attr=field):
                return self._attribute_type(receiver, field, depth)
            case ast.Call(func=callee):
                return self.runtime_reference(callee, self.local, callee)
            case _:
                return None

    def _bound_type(self, node: ast.Name, depth: int) -> ResolvedClass | None:
        context = self.local.context
        provenance = self.local.provenance
        if node.id in provenance.mutated | provenance.external_bindings:
            return None
        match provenance.runtime_binding(node.id, node):
            case ast.arg(annotation=ast.expr() as annotation) as argument:
                parameters = context.parents.get(argument)
                if isinstance(parameters, ast.arguments) and argument not in {parameters.vararg, parameters.kwarg}:
                    return self._annotation_type(annotation, self.local)
            case ast.Name() as binding:
                if (value := provenance.assignment_value(binding, node)) is not None:
                    if isinstance(statement := context.parents.get(binding), ast.AnnAssign):
                        return self._annotation_type(statement.annotation, self.local)
                    return self.value_type(value, depth=depth + 1)
            case ast.MatchAs(pattern=ast.MatchClass(cls=cls)) as pattern:
                if in_match_case(pattern, node, context):
                    return self.runtime_reference(cls, self.local, cls)
            case _:
                pass
        return None

    def _attribute_type(self, receiver: ast.expr, field: str, depth: int) -> ResolvedClass | None:
        if (model := self.value_type(receiver, depth=depth + 1)) is not None:
            fields = [
                statement.annotation
                for statement in model.node.body
                if isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
                and statement.target.id == field
            ]
            if len(fields) == 1:
                return self._annotation_type(fields[0], model.facts)
        declaration = self.runtime_reference(receiver, self.local, receiver)
        if declaration is not None and self.is_enum(declaration) and field in class_enum_members(declaration.node):
            return declaration
        return None

    def _annotation_type(self, annotation: ast.expr, facts: AnnotationOrigins) -> ResolvedClass | None:
        members = [
            member
            for member in facts.context.annotation_semantics.transparent_members(annotation)
            if not (isinstance(member, ast.Constant) and member.value is None)
        ]
        return self.reference(members[0], facts, annotation) if len(members) == 1 else None


def _root_name(node: ast.expr, facts: AnnotationOrigins) -> ast.Name | None:
    root = node
    while isinstance(root, ast.Attribute):
        root = root.value
    match root:
        case ast.Name(id=name) if name not in facts.provenance.mutated | facts.provenance.external_bindings:
            return root
        case _:
            return None


def in_match_case(pattern: ast.MatchAs, node: ast.Name, context: PythonFileContext) -> bool:
    parent = context.parents.get(pattern)
    while isinstance(parent, ast.pattern):
        parent = context.parents.get(parent)
    return isinstance(parent, ast.match_case) and context.static_resource_provenance.contains(parent, node)
