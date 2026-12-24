import ast
import builtins
from collections import defaultdict
import sys
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules._scalar_aliases import module_alias, new_type_supertype


if TYPE_CHECKING:
    from collections.abc import Iterable

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_CONTEXTUAL_TYPING_NAMES = frozenset({"Self", "AnyStr"})
_BINDINGS: WeakKeyDictionary[ast.Module, dict[str, tuple[ast.AST, ...]]] = WeakKeyDictionary()


def is_closed_type(symbol: SymbolRef, project: ProjectIndexSet) -> bool:
    pending, seen = [symbol], {symbol}
    while pending:
        references = _references(pending.pop(), project)
        if references is None:
            return False
        unseen = set(references) - seen
        seen |= unseen
        pending.extend(unseen)
    return True


def _references(symbol: SymbolRef, project: ProjectIndexSet) -> Iterable[SymbolRef] | None:
    if (source := project.source_unit(symbol.module)) is None:
        return () if _library_type(symbol) else None
    if source.tree is None:
        return None
    match _bindings(source.tree, symbol.name):
        case []:
            return () if isinstance(vars(builtins).get(symbol.name), type) else None
        case [ast.ClassDef() as declaration] if declaration in source.tree.body:
            return ()
        case [ast.alias()] if (target := source.imports.get(symbol.name)) is not None:
            return (target,)
        case [ast.Name()]:
            definition = module_alias(source.tree, symbol.name) or new_type_supertype(source.tree, symbol.name)
            return None if definition is None else _expression_references(definition, source, project)
        case _:
            return None


def _library_type(symbol: SymbolRef) -> bool:
    if symbol.module in TYPING_SOURCES:
        return bool(symbol.name) and symbol.name not in _CONTEXTUAL_TYPING_NAMES
    return bool(symbol.name) and symbol.module.partition(".")[0] in sys.stdlib_module_names


def _bindings(tree: ast.Module, name: str) -> tuple[ast.AST, ...]:
    index = _BINDINGS.get(tree)
    if index is None:
        collected: defaultdict[str, list[ast.AST]] = defaultdict(list)
        for node in walk_ast(tree):
            if (bound := _bound_name(node)) is not None:
                collected[bound].append(node)
        index = _BINDINGS[tree] = {bound: tuple(nodes) for bound, nodes in collected.items()}
    return (*index.get(name, ()), *index.get("*", ()))


def _bound_name(node: ast.AST) -> str | None:
    match node:
        case ast.ClassDef(name=bound) | ast.FunctionDef(name=bound) | ast.AsyncFunctionDef(name=bound):
            return bound
        case ast.Name(id=bound, ctx=ast.Store() | ast.Del()):
            return bound
        case ast.alias(name=imported, asname=local):
            return local or imported.partition(".")[0]
        case ast.ExceptHandler(name=bound) | ast.MatchAs(name=bound) | ast.MatchStar(name=bound):
            return bound
        case ast.MatchMapping(rest=bound):
            return bound
        case _:
            return None


def _expression_references(
    expression: ast.expr, source: SourceUnit, project: ProjectIndexSet
) -> Iterable[SymbolRef] | None:
    references: set[SymbolRef] = set()
    pending = [expression]
    while pending:
        match pending.pop():
            case ast.Name(id=name) if source.module is not None:
                references.add(SymbolRef(source.module, name))
            case ast.Attribute(value=ast.Name(id=root)) as member if (
                source.tree is not None
                and len(_bindings(source.tree, root)) == 1
                and (symbol := project.resolve(source, member)) is not None
            ):
                references.add(symbol)
            case ast.Subscript(value=wrapper, slice=argument):
                compared = _compared_arguments(project.resolve(source, wrapper), argument)
                if compared is None:
                    return None
                pending.extend((wrapper, *compared))
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                pending.extend((left, right))
            case ast.Tuple(elts=elements) | ast.List(elts=elements):
                pending.extend(elements)
            case ast.Constant(value=value) if value is None or value is Ellipsis:
                pass
            case _:
                return None
    return references


def _compared_arguments(wrapper: SymbolRef | None, argument: ast.expr) -> tuple[ast.expr, ...] | None:
    name = wrapper.name if wrapper is not None and wrapper.module in TYPING_SOURCES else None
    match name, argument:
        case "Literal", _:
            return ()
        case "Annotated", ast.Tuple(elts=[annotated, *_]):
            return (annotated,)
        case "Annotated", _:
            return None
        case _:
            return (argument,)
