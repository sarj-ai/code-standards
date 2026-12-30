import ast
from typing import TYPE_CHECKING, NamedTuple

from sarj_python_lint.rules._ast_index import parent_map, walk
from sarj_python_lint.rules._ast_names import unqualified_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


class Construction(NamedTuple):
    unit: SourceUnit
    tree: ast.Module
    call: ast.Call


class ConstructorParameter(NamedTuple):
    argument: ast.arg
    position: int | None

    def passed_in(self, call: ast.Call) -> ast.expr | None:
        if any(isinstance(argument, ast.Starred) for argument in call.args) or any(
            keyword.arg is None for keyword in call.keywords
        ):
            return None
        for keyword in call.keywords:
            if keyword.arg == self.argument.arg:
                return keyword.value
        return call.args[self.position] if self.position is not None and self.position < len(call.args) else None


def constructor_parameters(constructor: ast.FunctionDef) -> list[ConstructorParameter]:
    arguments = constructor.args
    positional = [*arguments.posonlyargs, *arguments.args][1:]
    return [
        *(ConstructorParameter(argument, position) for position, argument in enumerate(positional)),
        *(ConstructorParameter(argument, None) for argument in arguments.kwonlyargs),
    ]


def constructions(
    project: ProjectIndexSet, owner: SymbolRef, units: Iterable[SourceUnit]
) -> Sequence[Construction] | None:
    found: list[Construction] = []
    for unit in units:
        if not project.unit_may_contain_all(unit, (owner.name,)) or (tree := unit.tree_without_keeping_it()) is None:
            continue
        if (calls := _unit_calls(project, unit, tree, owner)) is None:
            return None
        found.extend(Construction(unit, tree, call) for call in calls)
    return found


def is_for_tests(unit: SourceUnit) -> bool:
    return is_test_path(unit.path) or is_test_support_path(unit.path)


def resolve_name(unit: SourceUnit, node: ast.expr) -> SymbolRef | None:
    match node:
        case ast.Name(id=name):
            return unit.imports.get(name) or (None if unit.module is None else SymbolRef(unit.module, name))
        case ast.Attribute(value=ast.Name(id=name), attr=attribute) if (root := unit.imports.get(name)) is not None:
            return SymbolRef(".".join(part for part in (root.module, root.name) if part), attribute)
        case _:
            return None


def defines(
    project: ProjectIndexSet,
    symbol: SymbolRef,
    *kinds: type[ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef],
) -> bool:
    unit = project.source_unit(symbol.module)
    tree = None if unit is None else unit.tree_without_keeping_it()
    return tree is not None and any(isinstance(item, kinds) and item.name == symbol.name for item in tree.body)


def _unit_calls(
    project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module, owner: SymbolRef
) -> Sequence[ast.Call] | None:
    if any(isinstance(node, ast.alias) and _renames(node, owner.name) for node in walk(tree)):
        return None
    parents = parent_map(tree)
    calls: list[ast.Call] = []
    for node in walk(tree):
        if not isinstance(node, ast.Name | ast.Attribute) or unqualified_name(node) != owner.name:
            continue
        symbol = resolve_name(unit, node)
        if symbol is not None and symbol != owner and defines(project, symbol, ast.ClassDef):
            continue
        parent = parents.get(node)
        if symbol == owner and isinstance(parent, ast.Call) and parent.func is node:
            calls.append(parent)
        elif symbol != owner or not _is_annotation(node, parents):
            return None
    return calls


def _renames(node: ast.alias, name: str) -> bool:
    return node.name == name and node.asname not in {None, name}


def _is_annotation(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current: ast.AST = node
    while isinstance(parent := parents.get(current), ast.expr) and not isinstance(parent, ast.Call):
        current = parent
    match parent:
        case ast.arg():
            return True
        case ast.AnnAssign(annotation=annotation) | ast.FunctionDef(returns=annotation):
            return annotation is current
        case ast.AsyncFunctionDef(returns=annotation):
            return annotation is current
        case _:
            return False
