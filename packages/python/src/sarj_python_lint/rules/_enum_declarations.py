from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts, written_attribute_roots


if TYPE_CHECKING:
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


class ClosedEnum(NamedTuple):
    declared: DeclaredClass
    members: frozenset[str]


def stdlib_enum_base(base: ast.expr, imports: ImportIndex) -> str | None:
    return imports.resolved_symbol(base, sources=frozenset({"enum"}))


def class_enum_members(declaration: ast.ClassDef) -> frozenset[str]:
    return frozenset(
        target.id
        for statement in declaration.body
        if isinstance(statement, ast.Assign | ast.AnnAssign)
        and (not isinstance(statement, ast.AnnAssign) or statement.value is not None)
        for target in (statement.targets if isinstance(statement, ast.Assign) else (statement.target,))
        if isinstance(target, ast.Name) and not target.id.startswith("_")
    )


def closed_enum_class(
    expression: ast.expr, contracts: DeclaredContracts, *, at: ast.AST | None = None
) -> ClosedEnum | None:
    context = contracts.context
    match expression:
        case (ast.Name() as root) | ast.Attribute(value=ast.Name() as root):
            pass
        case _:
            return None
    unit = contracts.unit
    if unit is None or context.has_wildcard_import:
        return None
    symbol = contracts.project.resolve(unit, expression)
    if symbol is None or (provider := contracts.project.source_unit(symbol.module)) is None:
        return None
    binding = context.static_resource_provenance.runtime_binding(root.id, at or root)
    parent = context.parents.get(binding) if binding is not None else None
    if isinstance(binding, ast.alias) and parent is not None:
        parent = context.parents.get(parent)
    if parent is not context.tree:
        return None
    declared = contracts.class_type(expression, at=at) or _reexported_class(contracts, provider, symbol.name)
    if declared is None or (tree := declared.unit.tree) is None:
        return None
    enum = declared.declaration
    if enum.name in written_attribute_roots(tree) or len(enum.bases) != 1:
        return None
    base = stdlib_enum_base(enum.bases[0], contracts.imports_for(declared.unit))
    if base not in {"Enum", "StrEnum", "IntEnum"}:
        return None
    members = _literal_members(enum, base)
    return ClosedEnum(declared, members) if members else None


def _reexported_class(contracts: DeclaredContracts, provider: SourceUnit, name: str) -> DeclaredClass | None:
    context = PythonFileContext(provider.path, provider.source, contracts.context.session)
    if context.tree is None or context.has_wildcard_import:
        return None
    match context.binding_inventory.bindings.get(context.tree, {}).get(name, ()):
        case [ast.alias() as binding]:
            statement = context.parents.get(binding)
            if isinstance(statement, ast.ImportFrom) and context.parents.get(statement) is context.tree:
                return contracts.class_type(ast.Name(id=name, ctx=ast.Load()), provider)
        case _:
            pass
    return None


def _literal_members(declaration: ast.ClassDef, base: str) -> frozenset[str]:
    members: set[str] = set()
    values: set[str | int] = set()
    for statement in declaration.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=str() | int() as value))
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.Constant(value=str() | int() as value))
            ):
                if name.startswith("_") or name in members or value in values:
                    return frozenset()
                if (base == "StrEnum" and not isinstance(value, str)) or (
                    base == "IntEnum" and not isinstance(value, int)
                ):
                    return frozenset()
                members.add(name)
                values.add(value)
            case ast.Expr(value=ast.Constant(value=str())) | ast.AnnAssign(target=ast.Name(), value=None):
                continue
            case _:
                return frozenset()
    return frozenset(members)
