from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, bit_or_members, module_rebindings
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._project_index import SourceUnit


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._declared_contracts import DeclaredContracts
    from sarj_python_lint.rules._project_index import ProjectIndexSet


_SCALARS = frozenset({"int", "float", "str"})
_BUILTINS_SOURCES = frozenset({"builtins"})
_MAX_DEPTH = 16
_UNION_WRAPPERS = frozenset({"Optional", "Union"})
_TRANSPARENT_WRAPPERS = frozenset({"ClassVar", "Final", "NotRequired", "ReadOnly", "Required"})
_FIELD_PROVIDERS = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_BOUND_KEYWORDS = frozenset({"gt", "ge", "lt", "le"})
_ANNOTATED_BOUNDS = frozenset(f"annotated_types.{name}" for name in ("Gt", "Ge", "Lt", "Le", "Interval"))


@dataclass(frozen=True, slots=True)
class MetadataItem:
    expression: ast.expr
    imports: ImportIndex


@dataclass(frozen=True, slots=True)
class ScalarMember:
    primitive: str
    node: ast.Name | ast.Attribute
    local: bool
    alias: str | None
    metadata: tuple[MetadataItem, ...]


@dataclass(frozen=True, slots=True)
class _AliasRef:
    module: str | None
    name: str


@dataclass(frozen=True, slots=True)
class _AliasTarget:
    owner: SourceUnit
    name: str
    value: ast.expr
    new_type: bool = False


@dataclass(frozen=True, slots=True)
class _Path:
    alias: str | None
    metadata: tuple[MetadataItem, ...]
    seen: frozenset[_AliasRef]
    depth: int
    local: bool
    new_types: bool = False


def scalar_members(
    annotation: ast.expr, unit: SourceUnit | None, project: ProjectIndexSet
) -> tuple[ScalarMember | None, ...]:
    if unit is None or unit.tree is None:
        return ()
    return tuple(_members(annotation, unit, project, _Path(None, (), frozenset(), 0, local=True)))


def new_type_scalar_members(
    annotation: ast.expr, unit: SourceUnit, project: ProjectIndexSet
) -> tuple[ScalarMember | None, ...]:
    path = _Path(None, (), frozenset(), 0, local=True, new_types=True)
    return tuple(_members(annotation, unit, project, path)) if unit.tree is not None else ()


def _members(
    annotation: ast.expr | None, unit: SourceUnit, project: ProjectIndexSet, path: _Path
) -> Iterator[ScalarMember | None]:
    node = AnnotationSemantics.parse(annotation)
    if node is None or path.depth > _MAX_DEPTH or unit.tree is None:
        yield None
        return
    imports = ImportIndex.from_tree(unit.tree, module_scope_only=True)
    match node:
        case ast.Constant(value=None):
            return
        case ast.BinOp(op=ast.BitOr()):
            for member in bit_or_members(node):
                yield from _members(member, unit, project, path)
        case ast.Subscript():
            yield from _subscript_members(node, unit, project, path, imports)
        case ast.Name(id=name) if name in _SCALARS and imports.builtin_is_unshadowed(name):
            yield ScalarMember(name, node, path.local, path.alias, path.metadata)
        case ast.Attribute(attr=name) if name in _SCALARS and imports.resolves(
            node, sources=_BUILTINS_SOURCES, symbol=name
        ):
            yield ScalarMember(name, node, path.local, path.alias, path.metadata)
        case _:
            yield from _alias_members(node, unit, project, path)


def _subscript_members(
    node: ast.Subscript, unit: SourceUnit, project: ProjectIndexSet, path: _Path, imports: ImportIndex
) -> Iterator[ScalarMember | None]:
    wrapper = imports.resolved_symbol(node.value, sources=TYPING_SOURCES)
    items = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
    if wrapper in _UNION_WRAPPERS or (wrapper in _TRANSPARENT_WRAPPERS and len(items) == 1):
        for member in items:
            yield from _members(member, unit, project, path)
    elif wrapper == "Annotated" and items:
        metadata = (*path.metadata, *(MetadataItem(item, imports) for item in items[1:]))
        nested = _Path(path.alias, metadata, path.seen, path.depth + 1, local=path.local, new_types=path.new_types)
        yield from _members(items[0], unit, project, nested)
    else:
        yield None


def _alias_members(
    node: ast.expr, unit: SourceUnit, project: ProjectIndexSet, path: _Path
) -> Iterator[ScalarMember | None]:
    target = _alias_target(node, unit, project, new_types=path.new_types)
    reference = _AliasRef(target.owner.module, target.name) if target is not None else None
    if target is None or reference is None or reference in path.seen:
        yield None
        return
    nested = _Path(
        path.alias if target.new_type else path.alias or target.name,
        path.metadata,
        path.seen | {reference},
        path.depth + 1,
        local=path.local and target.owner is unit,
        new_types=path.new_types,
    )
    yield from _members(target.value, target.owner, project, nested)


def _alias_target(
    node: ast.expr, unit: SourceUnit, project: ProjectIndexSet, *, new_types: bool
) -> _AliasTarget | None:
    if isinstance(node, ast.Name) and (target := _declared_alias(unit, node.id, new_types=new_types)) is not None:
        return target
    symbol = project.resolve(unit, node)
    if symbol is None or symbol.module == unit.module:
        return None
    owner = project.source_unit(symbol.module)
    return _declared_alias(owner, symbol.name, new_types=new_types) if owner is not None else None


def _declared_alias(owner: SourceUnit, name: str, *, new_types: bool) -> _AliasTarget | None:
    if owner.tree is None:
        return None
    if (value := module_alias(owner.tree, name)) is not None:
        return _AliasTarget(owner, name, value)
    if new_types and (supertype := _new_type_supertype(owner.tree, name)) is not None:
        return _AliasTarget(owner, name, supertype, new_type=True)
    return None


def _new_type_supertype(tree: ast.Module, name: str) -> ast.expr | None:
    if name in module_rebindings(tree):
        return None
    imports = ImportIndex.from_tree(tree, module_scope_only=True)
    for statement in tree.body:
        match statement:
            case ast.Assign(
                targets=[ast.Name(id=alias)],
                value=ast.Call(func=function, args=[ast.Constant(value=declared), supertype], keywords=[]),
            ) if alias == name == declared and imports.resolves(function, sources=TYPING_SOURCES, symbol="NewType"):
                return supertype
            case _:
                pass
    return None


def module_alias(tree: ast.Module, name: str) -> ast.expr | None:
    if name in module_rebindings(tree):
        return None
    imports = ImportIndex.from_tree(tree, module_scope_only=True)
    for statement in tree.body:
        match statement:
            case ast.TypeAlias(name=ast.Name(id=alias), value=value, type_params=[]) if alias == name:
                return value
            case ast.AnnAssign(target=ast.Name(id=alias), annotation=annotation, value=value) if (
                alias == name
                and value is not None
                and imports.resolves(annotation, sources=TYPING_SOURCES, symbol="TypeAlias")
            ):
                return value
            case ast.Assign(targets=[ast.Name(id=alias)], value=value) if alias == name and _type_expression(
                value, imports
            ):
                return value
            case _:
                pass
    return None


def _type_expression(value: ast.expr, imports: ImportIndex) -> bool:
    match value:
        case ast.BinOp(op=ast.BitOr()):
            return True
        case ast.Subscript(value=wrapper):
            return imports.resolved_symbol(wrapper, sources=TYPING_SOURCES) in {"Annotated", "Optional", "Union"}
        case _:
            return False


def declares_bound(member: ScalarMember) -> bool:
    return any(_bound(item) for item in member.metadata)


def plain_str(
    annotation: ast.expr, facts: AnnotationOrigins, contracts: DeclaredContracts, *, allow_metadata: bool = False
) -> bool:
    members = scalar_members(annotation, contracts.unit, contracts.project)
    return (
        len(members) == 1
        and (member := members[0]) is not None
        and member.primitive == "str"
        and member.alias is None
        and (allow_metadata or not member.metadata)
        and (
            facts.builtin(member.node, "str", annotation) or facts.qualified(member.node, annotation) == "builtins.str"
        )
    )


def _bound(item: MetadataItem) -> bool:
    if not isinstance(item.expression, ast.Call):
        return False
    provider = item.imports.resolved_qualified_name(item.expression.func)
    if provider in _ANNOTATED_BOUNDS:
        return True
    return provider in _FIELD_PROVIDERS and any(keyword.arg in _BOUND_KEYWORDS for keyword in item.expression.keywords)
