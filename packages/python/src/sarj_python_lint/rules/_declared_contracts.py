from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, module_rebindings
from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import (
    expression_root as _subscripted_attribute_root,
    root_name as _attribute_root,
)
from sarj_python_lint.rules._binding_inventory import binding_names, scope_binding_names
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


MODEL_BASES = frozenset({"pydantic.BaseModel", "pydantic.main.BaseModel"})
SETTINGS_BASES = frozenset({"pydantic_settings.BaseSettings", "pydantic_settings.main.BaseSettings"})
_PYDANTIC_CONFIG_KEYWORDS = frozenset(
    {
        "arbitrary_types_allowed",
        "extra",
        "from_attributes",
        "frozen",
        "populate_by_name",
        "str_strip_whitespace",
        "strict",
        "use_enum_values",
        "validate_assignment",
        "validate_by_alias",
        "validate_by_name",
    }
)
_MAX_DEPTH = 8
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})


_WRITTEN_ATTRIBUTE_ROOTS: WeakKeyDictionary[ast.Module, frozenset[str | None]] = WeakKeyDictionary()
_WRITTEN_SUBSCRIPTED_ATTRIBUTE_ROOTS: WeakKeyDictionary[ast.Module, frozenset[str | None]] = WeakKeyDictionary()
_MODULE_STATEMENT_BINDINGS: WeakKeyDictionary[ast.Module, frozenset[str]] = WeakKeyDictionary()


def written_attribute_roots(tree: ast.Module, *, through_subscripts: bool = False) -> frozenset[str | None]:
    cache = _WRITTEN_SUBSCRIPTED_ATTRIBUTE_ROOTS if through_subscripts else _WRITTEN_ATTRIBUTE_ROOTS
    roots = cache.get(tree)
    if roots is None:
        root_of = _subscripted_attribute_root if through_subscripts else _attribute_root
        roots = cache[tree] = frozenset(
            root_of(node) for node in nodes(tree, ast.Attribute) if not isinstance(node.ctx, ast.Load)
        )
    return roots


def _module_statement_bindings(tree: ast.Module) -> frozenset[str]:
    names = _MODULE_STATEMENT_BINDINGS.get(tree)
    if names is None:
        names = _MODULE_STATEMENT_BINDINGS[tree] = frozenset(
            name
            for statement in tree.body
            if not isinstance(statement, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            for node in walk_ast(statement)
            for name in binding_names(node)
        )
    return names


def _implicit_alias(tree: ast.Module, name: str) -> ast.expr | None:
    if name in module_rebindings(tree):
        return None
    for statement in tree.body:
        match statement:
            case ast.Assign(
                targets=[ast.Name(id=bound)], value=ast.Subscript() | ast.BinOp(op=ast.BitOr()) as value
            ) if bound == name:
                return value
            case _:
                pass
    return None


@dataclass(frozen=True, slots=True)
class DeclaredClass:
    unit: SourceUnit
    declaration: ast.ClassDef


@dataclass(frozen=True, slots=True)
class DeclaredAnnotation:
    unit: SourceUnit
    expression: ast.expr


def _class_metadata_annotation(annotation: ast.expr, semantics: AnnotationSemantics) -> bool:
    seen: set[str] = set()
    node = semantics.parse(annotation)
    while node is not None:
        if isinstance(node, ast.Name) and node.id in semantics.aliases and node.id not in seen:
            seen.add(node.id)
            node = semantics.parse(semantics.aliases[node.id])
            continue
        if not isinstance(node, ast.Subscript):
            return False
        wrapper = semantics.imports.resolved_symbol(node.value, sources=_TYPING_SOURCES)
        if wrapper in {"ClassVar", "Final"}:
            return True
        if wrapper != "Annotated":
            return False
        if isinstance(node.slice, ast.Tuple) and not node.slice.elts:
            return True
        node = semantics.parse(node.slice.elts[0] if isinstance(node.slice, ast.Tuple) else node.slice)
    return True


class DeclaredContracts:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self._field_cache: dict[tuple[ast.ClassDef, bool], dict[str, ast.AnnAssign]] = {}
        self._module_annotations: dict[Path, AnnotationSemantics] = {}
        self._scope_names: dict[ast.AST, frozenset[str]] = {}
        self.project = context.session.project or ProjectIndexSet.single(context.path, context.source)
        self.unit = self.project.unit(context.path)
        if self.unit is not None and self.unit.tree is not context.tree:
            self.unit = SourceUnit(self.unit.path, self.unit.module, self.unit.source, context.tree, self.unit.imports)
            self.project = self.project.with_unit(self.unit)
        if self.unit is not None and self.unit.module is None:
            self.unit = SourceUnit(
                context.path,
                "__snippet__",
                context.source,
                context.tree,
                {
                    name: SymbolRef(target.module, target.symbol or "")
                    for name, target in context.module_imports.bindings.items()
                },
            )
            self.project = self.project.with_unit(self.unit)

    def class_type(
        self, expression: ast.expr, unit: SourceUnit | None = None, *, at: ast.AST | None = None
    ) -> DeclaredClass | None:
        owner = unit or self.unit
        if owner is None or not self._lookup_allowed(expression, owner, at):
            return None
        summary = self.project.class_for(owner, expression)
        source = self.project.source_unit(summary.symbol.module) if summary is not None else None
        if source is None or source.tree is None or summary is None:
            return None
        declaration = self._stable_declaration(source, summary.symbol.name)
        return DeclaredClass(source, declaration) if declaration is not None else None

    def alias_value(self, expression: ast.expr, unit: SourceUnit | None = None) -> DeclaredAnnotation | None:
        owner = unit or self.unit
        symbol = self.project.resolve(owner, expression) if owner is not None else None
        provider = self.project.source_unit(symbol.module) if symbol is not None else None
        if owner is None or symbol is None or provider is None or provider.tree is None:
            return None
        value = self.semantics_for(provider).aliases.get(symbol.name) or _implicit_alias(provider.tree, symbol.name)
        allowed = provider.path == owner.path or self._lookup_allowed(expression, owner, None)
        return DeclaredAnnotation(provider, value) if value is not None and allowed else None

    def _lookup_allowed(self, expression: ast.expr, owner: SourceUnit, at: ast.AST | None) -> bool:
        root = expression
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return True
        if owner is not self.unit:
            return self._foreign_lookup_allowed(owner, root.id)
        if (at or expression) not in self.context.parents:
            return True
        binding = self.context.static_resource_provenance.binding(root.id, at or expression)
        return (
            isinstance(binding, ast.alias | ast.ClassDef)
            and root.id not in self.context.static_resource_provenance.mutated
        )

    def _foreign_lookup_allowed(self, owner: SourceUnit, name: str) -> bool:
        if owner.tree is None:
            return False
        if name not in owner.imports:
            return True
        imports = self.semantics_for(owner).imports
        if name in imports.shadowed_names:
            return False
        return name not in written_attribute_roots(owner.tree)

    def _stable_declaration(self, source: SourceUnit, name: str) -> ast.ClassDef | None:
        if source.tree is None:
            return None
        declarations = [node for node in source.tree.body if isinstance(node, ast.ClassDef) and node.name == name]
        if len(declarations) != 1:
            return None
        declaration = declarations[0]
        if declaration.keywords and not self.pydantic_config_keywords(DeclaredClass(source, declaration)):
            return None
        if any(
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name for node in source.tree.body
        ):
            return None
        if not self._identity_decorators(source, declaration):
            return None
        if name in _module_statement_bindings(source.tree):
            return None
        return declaration

    def _identity_decorators(self, source: SourceUnit, declaration: ast.ClassDef) -> bool:
        if not declaration.decorator_list:
            return True
        if source.tree is None:
            return False
        imports = (
            self.context.module_imports
            if source.path == self.context.path
            else ImportIndex.from_tree(source.tree, module_scope_only=True)
        )
        return all(
            imports.resolves(decorator, sources=_TYPING_SOURCES, symbol="final")
            for decorator in declaration.decorator_list
        )

    def inherits(self, model: DeclaredClass, bases: frozenset[str]) -> bool:
        return self.project.class_inherits_from(model.unit, model.declaration.name, bases)

    def pydantic_config_keywords(self, model: DeclaredClass) -> bool:
        return all(
            keyword.arg in _PYDANTIC_CONFIG_KEYWORDS for keyword in model.declaration.keywords
        ) and self.inherits(model, MODEL_BASES | SETTINGS_BASES)

    def model_fields(
        self, model: DeclaredClass, *, inherited: bool = False, seen: frozenset[ast.ClassDef] = frozenset()
    ) -> Mapping[str, ast.AnnAssign]:
        if model.unit.tree is None:
            return {}
        key = (model.declaration, inherited)
        cached = self._field_cache.get(key)
        if cached is not None:
            return cached
        if model.declaration in seen or len(seen) >= _MAX_DEPTH:
            return {}
        semantics = self.semantics_for(model.unit)
        fields: dict[str, ast.AnnAssign] = {}
        if inherited and len(model.declaration.bases) == 1:
            parent = self.class_type(model.declaration.bases[0], model.unit)
            if parent is not None:
                fields.update(self.model_fields(parent, inherited=True, seen=seen | {model.declaration}))
        for node in model.declaration.body:
            if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
                continue
            name = node.target.id
            if name.startswith("_") or name == "model_config" or _class_metadata_annotation(node.annotation, semantics):
                fields.pop(name, None)
            else:
                fields[name] = node
        self._field_cache[key] = fields
        return fields

    def semantics_for(self, unit: SourceUnit) -> AnnotationSemantics:
        if unit.tree is None:
            return self.context.annotation_semantics
        semantics = self._module_annotations.get(unit.path)
        if semantics is None:
            imports = (
                self.context.module_imports
                if unit.path == self.context.path
                else ImportIndex.from_tree(unit.tree, module_scope_only=True)
            )
            semantics = AnnotationSemantics.from_imports(unit.tree, imports)
            self._module_annotations[unit.path] = semantics
        return semantics

    def imports_for(self, unit: SourceUnit) -> ImportIndex:
        return self.semantics_for(unit).imports

    def bound_names(self, statement: ast.AST) -> frozenset[str]:
        if statement not in self._scope_names:
            self._scope_names[statement] = scope_binding_names(statement)
        return self._scope_names[statement]

    def annotation(self, expression: ast.expr, unit: SourceUnit | None = None) -> DeclaredClass | None:
        semantics = self.context.annotation_semantics
        if unit is not None and unit is not self.unit and unit.tree is not None:
            semantics = self.semantics_for(unit)
        candidates = [
            model
            for member in semantics.transparent_members(expression)
            if (model := self.class_type(member, unit, at=expression)) is not None
        ]
        return candidates[0] if len(candidates) == 1 else None

    def value(self, expression: ast.expr, *, depth: int = 0) -> DeclaredClass | None:
        if depth > _MAX_DEPTH:
            return None
        match expression:
            case ast.Await():
                return self.value(expression.value, depth=depth + 1)
            case ast.Name():
                return self._local_value(expression, depth)
            case ast.Call():
                return self.class_type(expression.func) or self._call_result(expression, depth)
            case _:
                return None

    def _local_value(self, expression: ast.Name, depth: int) -> DeclaredClass | None:
        binding = self.context.static_resource_provenance.binding(expression.id, expression)
        if isinstance(binding, ast.arg) and binding.annotation is not None:
            return self.annotation(binding.annotation)
        parent = self.context.parents.get(binding) if binding is not None else None
        if isinstance(parent, ast.AnnAssign):
            return self.annotation(parent.annotation)
        if isinstance(binding, ast.Name):
            value = self.context.static_resource_provenance.assignment_value(binding, expression)
            return self.value(value, depth=depth + 1) if value is not None else None
        return None

    def _call_result(self, expression: ast.Call, depth: int) -> DeclaredClass | None:
        match expression.func:
            case ast.Name():
                binding = self.context.static_resource_provenance.binding(expression.func.id, expression)
                if isinstance(binding, ast.FunctionDef | ast.AsyncFunctionDef) and binding.returns is not None:
                    return self.annotation(binding.returns)
                return None
            case ast.Attribute():
                return self._method_result(expression.func, depth)
            case _:
                return None

    def _method_result(self, target: ast.Attribute, depth: int) -> DeclaredClass | None:
        model = self.class_type(target.value) or self.value(target.value, depth=depth + 1)
        if model is None:
            return None
        if target.attr in {"model_validate", "model_validate_json", "model_copy"} and self.inherits(
            model, MODEL_BASES | SETTINGS_BASES
        ):
            return model
        methods = [
            node
            for node in model.declaration.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == target.attr
        ]
        if len(methods) == 1 and methods[0].returns is not None and not methods[0].decorator_list:
            return self.annotation(methods[0].returns, model.unit)
        return None


def ordinary_pytest_test(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    if not function.name.startswith("test_"):
        return False
    owner = context.parents.get(function)
    if isinstance(owner, ast.ClassDef) and (owner.bases or owner.decorator_list or owner.keywords):
        return False
    for decorator in function.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        qualified = context.imports.resolved_qualified_name(target)
        if qualified is None or not qualified.startswith("pytest.mark."):
            return False
    return True
