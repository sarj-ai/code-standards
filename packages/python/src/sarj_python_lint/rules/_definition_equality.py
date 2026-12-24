import ast
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, TypeIs, final

from sarj_python_lint.rules._alias_structures import canonical_name
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._imports import ImportIndex


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_IGNORED_FIELDS: Final = frozenset({"ctx", "type_comment"})
_MAXIMUM_REEXPORTS: Final = 8


@dataclass(frozen=True, slots=True)
class _Scope:
    unit: SourceUnit
    imports: ImportIndex
    definitions: Mapping[str, ast.stmt]


@dataclass(frozen=True, slots=True)
class _Site:
    scope: _Scope
    node: ast.AST
    local: frozenset[str] = frozenset()
    names: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _NodePair:
    left: ast.AST
    right: ast.AST


@dataclass(frozen=True, slots=True)
class _Comparison:
    left: _Site
    left_value: object
    right: _Site
    right_value: object


@final
@dataclass(slots=True)
class DefinitionComparer:
    project: ProjectIndexSet
    _scopes: dict[Path, _Scope] = field(default_factory=dict, init=False)
    _equal: set[_NodePair] = field(default_factory=set, init=False)

    def same_definition(self, left: Path, right: Path, name: str) -> bool:
        left_unit, right_unit = self.project.unit(left), self.project.unit(right)
        if left_unit is None or right_unit is None:
            return False
        first, second = self._definition(left_unit, name), self._definition(right_unit, name)
        if first is None or second is None:
            return False
        pending = [
            _Comparison(first, _assigned(first.node) or first.node, second, _assigned(second.node) or second.node)
        ]
        assumed = {_NodePair(first.node, second.node)}
        while pending:
            inner = self._inner(pending.pop(), assumed)
            if inner is None:
                return False
            pending.extend(inner)
        self._equal |= assumed
        return True

    def _inner(self, item: _Comparison, assumed: set[_NodePair]) -> Sequence[_Comparison] | None:
        left, right = item.left_value, item.right_value
        if isinstance(left, ast.AST) and isinstance(right, ast.AST):
            source = _Site(item.left.scope, left, item.left.local)
            target = _Site(item.right.scope, right, item.right.local)
            if (origin := _origin(source)) is not None and origin == _origin(target):
                return ()
            return self._inner_nodes(self._meaning(source), self._meaning(target), assumed)
        if _is_list(left) and _is_list(right):
            first, second = _comparable(left), _comparable(right)
            if len(first) != len(second):
                return None
            return [_Comparison(item.left, one, item.right, other) for one, other in zip(first, second, strict=True)]
        return () if type(left) is type(right) and left == right else None

    def _inner_nodes(self, left: _Site, right: _Site, assumed: set[_NodePair]) -> Sequence[_Comparison] | None:
        if left.names and right.names and left.names.isdisjoint(right.names):
            return None
        if left.names or right.names:
            pair = _NodePair(left.node, right.node)
            if left.node is right.node or pair in assumed or pair in self._equal:
                return ()
            assumed.add(pair)
        origins = (_origin(left), _origin(right))
        if origins[0] is not None and origins[0] == origins[1]:
            return ()
        if type(left.node) is not type(right.node) or (
            origins != (None, None) and not isinstance(left.node, ast.Attribute)
        ):
            return None
        return _children(left, right)

    def _definition(self, unit: SourceUnit, name: str) -> _Site | None:
        if unit.module is None or unit.tree is None:
            return None
        if (scope := self._scopes.get(unit.path)) is None:
            scope = _Scope(unit, ImportIndex.from_tree(unit.tree, module_scope_only=True), _definitions(unit.tree))
            self._scopes[unit.path] = scope
        node = scope.definitions.get(name)
        return None if node is None else _Site(scope, node, names=frozenset({name}))

    def _meaning(self, site: _Site) -> _Site:
        seen: set[ast.AST] = set()
        while site.node not in seen and (found := self._resolve(site)) is not None:
            seen.add(site.node)
            site = _Site(found.scope, _assigned(found.node) or found.node, names=site.names | found.names)
        return site

    def _resolve(self, site: _Site) -> _Site | None:
        node = site.node
        if not _is_reference(node) or not isinstance(node.ctx, ast.Load) or root_name(node) in site.local:
            return None
        symbol = self.project.resolve(site.scope.unit, node)
        for _ in range(_MAXIMUM_REEXPORTS):
            if symbol is None:
                return None
            own = site.scope.unit
            if (unit := own if symbol.module == own.module else self.project.source_unit(symbol.module)) is None:
                return None
            if (found := self._definition(unit, symbol.name)) is not None:
                return found
            symbol = unit.imports.get(symbol.name)
        return None


def _children(left: _Site, right: _Site) -> list[_Comparison]:
    inner_left = _Site(left.scope, left.node, left.local | _bound(left.node))
    inner_right = _Site(right.scope, right.node, right.local | _bound(right.node))
    values: dict[str, object] = dict(ast.iter_fields(left.node))
    others: dict[str, object] = dict(ast.iter_fields(right.node))
    return [
        _Comparison(inner_left, value, inner_right, others.get(name))
        for name, value in values.items()
        if name not in _IGNORED_FIELDS
    ]


def _origin(site: _Site) -> str | None:
    node = site.node
    if not _is_reference(node) or not isinstance(node.ctx, ast.Load):
        return None
    attributes: list[str] = []
    root: ast.expr = node
    while isinstance(root, ast.Attribute):
        attributes.append(root.attr)
        root = root.value
    if not isinstance(root, ast.Name):
        return None
    if root.id in site.local:
        return None if attributes else f"local {root.id}"
    if (target := site.scope.imports.bindings.get(root.id)) is None:
        return None
    parts = (target.module, *(() if target.symbol is None else (target.symbol,)), *reversed(attributes))
    return canonical_name(".".join(parts))


def _bound(node: ast.AST) -> frozenset[str]:
    match node:
        case (
            ast.FunctionDef()
            | ast.AsyncFunctionDef()
            | ast.Lambda()
            | ast.ListComp()
            | ast.SetComp()
            | ast.DictComp()
            | ast.GeneratorExp()
        ):
            return frozenset(name for child in walk_ast(node) if (name := _binding(child)) is not None)
        case ast.ClassDef(type_params=parameters) | ast.TypeAlias(type_params=parameters):
            return frozenset(name for parameter in parameters if (name := _binding(parameter)) is not None)
        case _:
            return frozenset()


def _binding(node: ast.AST) -> str | None:
    match node:
        case (
            ast.arg(arg=name)
            | ast.Name(id=name, ctx=ast.Store())
            | ast.ExceptHandler(name=name)
            | ast.MatchAs(name=name)
            | ast.MatchStar(name=name)
            | ast.MatchMapping(rest=name)
            | ast.TypeVar(name=name)
            | ast.ParamSpec(name=name)
            | ast.TypeVarTuple(name=name)
        ):
            return name
        case ast.alias(name=name, asname=renamed):
            return renamed or name.partition(".")[0]
        case _:
            return None


def _is_reference(node: ast.AST) -> TypeIs[ast.Name | ast.Attribute]:
    return isinstance(node, (ast.Name, ast.Attribute))


def _is_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _comparable(items: Sequence[object]) -> list[object]:
    kept = [item for item in items if not _docstring(item)]
    if all(isinstance(item, ast.keyword) for item in kept):
        kept.sort(key=lambda item: (item.arg or "") if isinstance(item, ast.keyword) else "")
    return kept


def _docstring(statement: object) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _definitions(tree: ast.Module) -> dict[str, ast.stmt]:
    rebound = module_rebindings(tree)
    found: dict[str, ast.stmt] = {}
    for statement in tree.body:
        match statement:
            case (
                ast.ClassDef(name=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.TypeAlias(name=ast.Name(id=name))
                | ast.Assign(targets=[ast.Name(id=name)])
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr())
            ) if name not in rebound:
                found[name] = statement
            case _:
                continue
    return found


def _assigned(statement: ast.AST) -> ast.expr | None:
    match statement:
        case ast.TypeAlias(type_params=[], value=value) | ast.Assign(value=value) | ast.AnnAssign(value=value):
            return value
        case _:
            return None
