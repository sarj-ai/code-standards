from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Self
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_index import children as child_nodes, comprehension_results, walk as walk_ast


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


ABC_SOURCES = frozenset({"abc"})
TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_BASE_MODEL_SOURCES = frozenset({"pydantic", "pydantic.main"})
_CONFIG_SOURCES = frozenset({"pydantic", "pydantic.config"})
_SHARED_MODEL_SETTINGS = frozenset({"extra", "frozen", "hide_input_in_errors", "strict"})


@dataclass(frozen=True, slots=True)
class _ImportTarget:
    module: str
    symbol: str | None


_BASE_MODEL = _ImportTarget("pydantic", "BaseModel")


@dataclass(frozen=True, slots=True)
class ImportIndex:
    bindings: Mapping[str, _ImportTarget]
    shadowed_names: frozenset[str]
    shared_model_configs: Mapping[str, ast.Call] = MappingProxyType({})

    @classmethod
    def from_tree(cls, tree: ast.Module, *, module_scope_only: bool = False) -> Self:
        cache = _MODULE_SCOPE_INDEXES if module_scope_only else _INDEXES
        hit = cache.get(tree)
        if type(hit) is cls:
            return hit
        built = cls._build(tree, module_scope_only=module_scope_only)
        cache[tree] = built
        return built

    @classmethod
    def _build(cls, tree: ast.Module, *, module_scope_only: bool) -> Self:
        candidates: dict[str, set[_ImportTarget]] = {}
        statements = _module_import_statements(tree) if module_scope_only else tree.body
        _collect_import_candidates(statements, candidates)

        imported_names = frozenset(candidates)
        non_import_bindings = _module_non_import_bindings(tree) if module_scope_only else _non_import_bindings(tree)
        rebound = non_import_bindings & imported_names
        bindings = {
            local: next(iter(targets))
            for local, targets in candidates.items()
            if len(targets) == 1 and local not in rebound
        }
        imports = cls(MappingProxyType(bindings), frozenset(non_import_bindings))
        return replace(imports, shared_model_configs=_shared_model_configs(tree, imports))

    def resolves(self, node: ast.expr, *, sources: frozenset[str], symbol: str) -> bool:
        resolved = self._resolve(node)
        return resolved is not None and resolved.module in sources and resolved.symbol == symbol

    def resolved_symbol(self, node: ast.expr, *, sources: frozenset[str]) -> str | None:
        resolved = self._resolve(node)
        if resolved is None or resolved.module not in sources:
            return None
        return resolved.symbol

    def resolved_qualified_name(self, node: ast.expr) -> str | None:
        resolved = self._resolve(node)
        if resolved is None or resolved.symbol is None:
            return None
        return f"{resolved.module}.{resolved.symbol}"

    def with_shared_models_of(self, tree: ast.Module) -> Self:
        shared = ImportIndex.from_tree(tree, module_scope_only=True).shared_model_configs
        return replace(self, shared_model_configs=shared)

    def shares_model_config(self, base: ast.expr) -> bool:
        return isinstance(base, ast.Name) and base.id in self.shared_model_configs

    def builtin_is_unshadowed(self, name: str) -> bool:
        return name not in self.shadowed_names and name not in self.bindings

    def _resolve(self, node: ast.expr) -> _ImportTarget | None:
        match node:
            case ast.Name(id=local):
                target = _BASE_MODEL if local in self.shared_model_configs else self.bindings.get(local)
                return target if target is not None and target.symbol is not None else None
            case ast.Attribute():
                parts: list[str] = []
                current: ast.expr = node
                while isinstance(current, ast.Attribute):
                    parts.append(current.attr)
                    current = current.value
                if not isinstance(current, ast.Name):
                    return None
                target = self.bindings.get(current.id)
                if target is None or target.symbol is not None or not parts:
                    return None
                ordered = list(reversed(parts))
                return _ImportTarget(".".join((target.module, *ordered[:-1])), ordered[-1])
            case _:
                return None


_INDEXES: WeakKeyDictionary[ast.Module, ImportIndex] = WeakKeyDictionary()
_MODULE_SCOPE_INDEXES: WeakKeyDictionary[ast.Module, ImportIndex] = WeakKeyDictionary()


def ambiguous_import_names(context: PythonFileContext) -> frozenset[str]:
    return frozenset(
        alias.asname or alias.name.partition(".")[0]
        for node in context.nodes(ast.Import, ast.ImportFrom)
        for alias in node.names
        if context.parents[node] is not context.tree
        or (isinstance(node, ast.ImportFrom) and node.level > 0)
        or alias.name == "*"
    )


def _shared_model_configs(tree: ast.Module, imports: ImportIndex) -> Mapping[str, ast.Call]:
    configs = {
        node.name: config
        for node in tree.body
        if isinstance(node, ast.ClassDef) and (config := _only_model_config(node, imports)) is not None
    }
    if not configs:
        return MappingProxyType(configs)
    bound = Counter(name for node in walk_ast(tree) if (name := _bound_name(node)) is not None)
    return MappingProxyType({name: config for name, config in configs.items() if bound[name] == 1})


def _bound_name(node: ast.AST) -> str | None:
    match node:
        case (
            ast.FunctionDef(name=name)
            | ast.AsyncFunctionDef(name=name)
            | ast.ClassDef(name=name)
            | ast.Name(id=name, ctx=(ast.Store() | ast.Del()))
            | ast.arg(arg=name)
        ):
            return name
        case _:
            return None


def _only_model_config(node: ast.ClassDef, imports: ImportIndex) -> ast.Call | None:
    match node:
        case ast.ClassDef(
            bases=[base],
            keywords=[],
            decorator_list=[],
            type_params=[],
            body=[
                ast.Assign(targets=[ast.Name(id="model_config")], value=ast.Call(args=[]) as config)
                | ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.Call(args=[]) as config)
            ],
        ) if (
            node.name.startswith("_")
            and imports.resolves(base, sources=_BASE_MODEL_SOURCES, symbol="BaseModel")
            and imports.resolves(config.func, sources=_CONFIG_SOURCES, symbol="ConfigDict")
            and all(
                setting.arg in _SHARED_MODEL_SETTINGS and isinstance(setting.value, ast.Constant)
                for setting in config.keywords
            )
        ):
            return config
        case _:
            return None


def _non_import_bindings(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case (
                ast.Name(id=name, ctx=(ast.Store() | ast.Del()))
                | ast.arg(arg=name)
                | ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
            ):
                names.add(name)
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                names.add(node.name)
            case ast.alias():
                continue
            case _:
                pass
    return names


def _module_non_import_bindings(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for statement in tree.body:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                names.add(statement.name)
            case ast.Assign(targets=targets):
                for target in targets:
                    names.update(target_names(target))
            case ast.AnnAssign(target=target) | ast.AugAssign(target=target):
                names.update(target_names(target))
            case ast.TypeAlias(name=ast.Name(id=name)):
                names.add(name)
            case ast.Import() | ast.ImportFrom():
                continue
            case _:
                _collect_module_bindings(statement, names)
    return names


def target_names(node: ast.expr) -> set[str]:
    match node:
        case ast.Name():
            return {node.id}
        case ast.Tuple() | ast.List():
            return {name for element in node.elts for name in target_names(element)}
        case _:
            pass
    return set()


def _collect_module_bindings(node: ast.AST, names: set[str]) -> None:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            names.add(node.name)
            return
        case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
            for result in comprehension_results(node):
                _collect_module_bindings(result, names)
            _collect_comprehension_bindings(node.generators, names)
            return
        case ast.Lambda():
            return
        case (
            ast.Name(id=name, ctx=(ast.Store() | ast.Del()))
            | ast.ExceptHandler(name=str() as name)
            | ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
        ):
            names.add(name)
        case _:
            pass
    for child in child_nodes(node):
        _collect_module_bindings(child, names)


def _collect_comprehension_bindings(generators: Sequence[ast.comprehension], names: set[str]) -> None:
    for generator in generators:
        _collect_module_bindings(generator.iter, names)
        for condition in generator.ifs:
            _collect_module_bindings(condition, names)


def _module_import_statements(tree: ast.Module) -> list[ast.stmt]:
    statements = list(tree.body)
    for statement in tree.body:
        if not isinstance(statement, ast.If) or not _is_type_checking_guard(statement.test):
            continue
        statements.extend(child for child in statement.body if isinstance(child, (ast.Import, ast.ImportFrom)))
    return statements


def _is_type_checking_guard(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "TYPE_CHECKING") or (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in {"typing", "typing_extensions"}
        and node.attr == "TYPE_CHECKING"
    )


def _collect_import_candidates(statements: Sequence[ast.stmt], candidates: dict[str, set[_ImportTarget]]) -> None:
    for statement in statements:
        match statement:
            case ast.Import(names=names):
                for alias in names:
                    local = alias.asname or alias.name.partition(".")[0]
                    module = alias.name if alias.asname else alias.name.partition(".")[0]
                    candidates.setdefault(local, set()).add(_ImportTarget(module, None))
            case ast.ImportFrom(module=str(module), names=names, level=0):
                for alias in names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    candidates.setdefault(local, set()).add(_ImportTarget(module, alias.name))
            case _:
                pass
