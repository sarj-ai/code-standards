from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Set as AbstractSet

    from sarj_python_lint.rules._imports import ImportIndex


_NAMESPACE_APIS = frozenset({"globals", "locals", "vars", "exec", "eval", "__import__"})
_DYNAMIC_MEMBERS = frozenset(
    {
        "__dict__",
        "__globals__",
        "__code__",
        "__origin__",
        "__args__",
        "__parameters__",
        "__setattr__",
        "__delattr__",
        "__getattribute__",
        "f_globals",
        "f_locals",
        "f_builtins",
    }
)
_MODULE_APIS: Final[Mapping[str, frozenset[str]]] = {
    "sys": frozenset({"modules", "_getframe"}),
    "inspect": frozenset({"currentframe"}),
    "importlib": frozenset({"import_module"}),
    "builtins": _NAMESPACE_APIS,
}
_RESOLVED_MEMBERS = _NAMESPACE_APIS | {"modules", "import_module"}
_NAME_COLLECTIONS = frozenset({"list", "tuple", "set", "frozenset", "sorted", "len"})


def dynamic_namespace_access(
    nodes: Iterable[ast.AST], imports: ImportIndex, parents: Mapping[ast.AST, ast.AST]
) -> bool:
    return _has_namespace_reference(tuple(nodes), imports, parents, readers=frozenset())


def dynamic_file_namespace(nodes: Iterable[ast.AST], imports: ImportIndex, parents: Mapping[ast.AST, ast.AST]) -> bool:
    indexed = tuple(nodes)
    return _has_namespace_reference(indexed, imports, parents, readers=_name_readers(indexed, imports))


def _has_namespace_reference(
    nodes: tuple[ast.AST, ...],
    imports: ImportIndex,
    parents: Mapping[ast.AST, ast.AST],
    *,
    readers: AbstractSet[str],
) -> bool:
    aliases = _namespace_api_aliases(nodes)
    modules = _namespace_module_bindings(nodes)
    return any(_namespace_reference(node, aliases, modules, imports, parents, readers=readers) for node in nodes)


def _name_readers(nodes: Iterable[ast.AST], imports: ImportIndex) -> frozenset[str]:
    rebound: set[str] = set()
    for node in nodes:
        match node:
            case ast.alias(name="*"):
                return frozenset()
            case ast.alias(name=name, asname=asname):
                rebound.add(asname or name)
            case ast.Attribute(attr=name, ctx=ast.Store() | ast.Del()):
                rebound.add(name)
            case _:
                pass
    return frozenset(name for name in _NAME_COLLECTIONS - rebound if imports.builtin_is_unshadowed(name))


def _namespace_api_aliases(nodes: Iterable[ast.AST]) -> set[str]:
    aliases = set(_NAMESPACE_APIS) | {"__builtins__"}
    for node in nodes:
        if not isinstance(node, ast.ImportFrom) or node.level != 0 or node.module not in _MODULE_APIS:
            continue
        members = _MODULE_APIS[node.module]
        aliases.update(alias.asname or alias.name for alias in node.names if alias.name in members)
    return aliases


def _namespace_module_bindings(nodes: Iterable[ast.AST]) -> dict[str, str]:
    modules: dict[str, str] = {}
    for node in nodes:
        if not isinstance(node, ast.Import):
            continue
        modules.update({alias.asname or alias.name: alias.name for alias in node.names if alias.name in _MODULE_APIS})
    return modules


def _namespace_reference(
    node: ast.AST,
    aliases: AbstractSet[str],
    modules: Mapping[str, str],
    imports: ImportIndex,
    parents: Mapping[ast.AST, ast.AST],
    *,
    readers: AbstractSet[str],
) -> bool:
    if isinstance(node, ast.Attribute):
        if node.attr in _DYNAMIC_MEMBERS:
            return True
        if node.attr not in _RESOLVED_MEMBERS:
            return False
        qualified = imports.resolved_qualified_name(node)
        return (
            qualified == "importlib.import_module"
            or (qualified == "sys.modules" and not _reads_names_only(node, parents, readers))
            or imports.resolved_symbol(node, sources=frozenset({"builtins"})) in _NAMESPACE_APIS
        )
    if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Load):
        return False
    if node.id in aliases:
        return True
    module = modules.get(node.id)
    if module is None:
        return False
    parent = parents.get(node)
    if not isinstance(parent, ast.Attribute) or parent.value is not node:
        return True
    if module == "sys" and parent.attr == "modules" and _reads_names_only(parent, parents, readers):
        return False
    return parent.attr in _MODULE_APIS[module]


def _reads_names_only(modules: ast.expr, parents: Mapping[ast.AST, ast.AST], readers: AbstractSet[str]) -> bool:
    match parents.get(modules):
        case ast.Call(func=ast.Name(id=name), args=[argument]):
            return argument is modules and name in readers
        case ast.Compare(ops=[ast.In() | ast.NotIn()], comparators=[container]):
            return container is modules
        case ast.For(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is modules
        case _:
            return False
