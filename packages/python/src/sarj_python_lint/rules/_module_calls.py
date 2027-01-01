import ast
from collections import defaultdict
import re
from sys import stdlib_module_names
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import nodes, share_module
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._closed_helpers import call_matches, plain_call
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint.rules._ast_index import NodeIndex
    from sarj_python_lint.rules._private_default_edits import Function


type _Module = tuple[str, ...]


_FROM_ROOT: Final = "/"
_WORD: Final = re.compile(r"\w+")
_BINDINGS: Final = (
    ast.Name,
    ast.arg,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.ExceptHandler,
    ast.MatchAs,
    ast.MatchStar,
    ast.MatchMapping,
)


@final
class ModuleCalls:
    def __init__(
        self,
        path: Path,
        calls: Mapping[str, Sequence[ast.Call]],
        files: Mapping[Path, Collection[str]],
        root: Path,
        *,
        absolute_name: str,
        module_owners: Mapping[_Module, int],
        module_parts: frozenset[str],
    ) -> None:
        self.unknown: set[str] = set()
        self._root = root
        self._module_parts = module_parts
        self._module_owners = module_owners
        self._file_module = module_of(path, root)
        self._absolute_module = tuple(absolute_name.split("."))
        self._modules: defaultdict[str, set[_Module]] = defaultdict(set)
        for file, names in files.items():
            if file != path and file.suffix == ".py":
                for name in names:
                    self._modules[name].add(module_of(file, root))
        self._owned: defaultdict[str, dict[_Module, bool]] = defaultdict(dict)
        self._importers: defaultdict[str, set[Path]] = defaultdict(set)
        self._calls: Mapping[str, list[ast.Call]] = {name: list(own) for name, own in calls.items()}
        self._external_production_calls: set[str] = set()

    def read(self, path: Path, tree: ast.Module, names: frozenset[str]) -> None:
        shared = share_module(tree)
        if any(alias.name == "*" for alias in nodes(tree, ast.alias, index=shared.index)) or dynamic_namespace_access(
            shared.index.query((ast.AST,)), ImportIndex.from_tree(tree), shared.index.parents
        ):
            self.unknown |= names
            return
        imports = self._imports(path, tree, shared.index, names)
        production = not (is_test_path(path) or is_test_support_path(path))
        for node in shared.index.query((ast.Name, ast.Attribute, ast.Constant)):
            match node:
                case ast.Name(id=local) if (target := imports.get(local)) and target[-1] in names:
                    name, module = target[-1], target[:-1]
                case ast.Attribute(attr=name, value=value) if name in names:
                    module = _dotted(value, imports)
                case ast.Constant(value=str() | bytes() as text):
                    decoded = text.decode("ascii", errors="replace") if isinstance(text, bytes) else text
                    self.unknown |= names.intersection(_WORD.findall(decoded))
                    continue
                case _:
                    continue
            if self._owns(name, module):
                self._record_call(name, node, shared.index, production=production)

    def _record_call(self, name: str, node: ast.Name | ast.Attribute, index: NodeIndex, *, production: bool) -> None:
        if (call := plain_call(node, index.parents)) is None:
            self.unknown.add(name)
            return
        self._calls[name].append(call)
        if production:
            self._external_production_calls.add(name)

    def settled(self, functions: Sequence[Function]) -> Mapping[str, Sequence[ast.Call]]:
        reexported = {
            name
            for name, importers in self._importers.items()
            if any(
                _is_same(module, module_of(importer, self._root))
                for module in self._owned[name]
                for importer in importers
            )
        }
        known = self._external_production_calls - self.unknown - reexported
        return {
            function.name: self._calls[function.name]
            for function in functions
            if function.name in known and all(call_matches(function, call) for call in self._calls[function.name])
        }

    def binding_files(self, name: str) -> Collection[Path]:
        return self._importers.get(name, ())

    def _imports(self, path: Path, tree: ast.Module, index: NodeIndex, names: frozenset[str]) -> Mapping[str, _Module]:
        targets = _targets(path, index, self._root)
        top_level = {
            _imported_name(alias)
            for statement in tree.body
            if isinstance(statement, ast.Import | ast.ImportFrom)
            for alias in statement.names
        }
        rebound = {name for node in index.query(_BINDINGS) for name in binding_names(node)}
        stable = top_level - rebound
        imports = {local: next(iter(found)) for local, found in targets.items() if len(found) == 1 and local in stable}
        for local, found in targets.items():
            for name in self._functions_among(found, names):
                self._importers[name].add(path)
                if path.name == "__init__.py" or local != name or local not in imports:
                    self.unknown.add(name)
        return imports

    def _functions_among(self, targets: Collection[_Module], names: frozenset[str]) -> list[str]:
        return [target[-1] for target in targets if target[-1] in names and self._owns(target[-1], target[:-1])]

    def _owns(self, name: str, module: _Module | None) -> bool:
        if module is None:
            self.unknown.add(name)
            return False
        owned = self._owned[name]
        if module not in owned:
            relative = module[:1] == (_FROM_ROOT,)
            is_own = _is_same(module, self._file_module) if relative else module == self._absolute_module
            if is_own:
                if self._module_owners.get(module, 0) != 1 or module[0] in stdlib_module_names:
                    self.unknown.add(name)
            elif _is_same(module, self._file_module) or not (
                self._unshadowed_stdlib(module) or any(_is_same(module, other) for other in self._modules[name])
            ):
                self.unknown.add(name)
            owned[module] = is_own
        return owned[module]

    def _unshadowed_stdlib(self, module: _Module) -> bool:
        return bool(module) and module[0] in stdlib_module_names and module[0] not in self._module_parts


def exposes_module(module: _Module, path: Path, tree: ast.Module, root: Path) -> bool:
    index = share_module(tree).index
    if _exposed_by_import(module, path, index, root):
        return True
    imports = {
        local: next(iter(targets)) for local, targets in _targets(path, index, root).items() if len(targets) == 1
    }
    return any(
        _is_same(_dotted(attribute, imports) or (), module) for attribute in nodes(tree, ast.Attribute, index=index)
    ) or any(
        isinstance(constant.value, str)
        and ("." in constant.value or len(module) == 1)
        and _is_same(tuple(constant.value.lstrip(".").split(".")), module)
        for constant in nodes(tree, ast.Constant, index=index)
    )


def _exposed_by_import(module: _Module, path: Path, index: NodeIndex, root: Path) -> bool:
    folder = (_FROM_ROOT, *path.relative_to(root).parts[:-1])
    for statement in nodes(index.tree, ast.Import, ast.ImportFrom, index=index):
        for alias in statement.names:
            if isinstance(statement, ast.Import):
                target = tuple(alias.name.split("."))
            else:
                target = _target(statement, alias, folder)
                if alias.name == "*":
                    target = target[:-1]
            if _is_same(target, module):
                return True
    return False


def _targets(path: Path, index: NodeIndex, root: Path) -> Mapping[str, set[_Module]]:
    folder = (_FROM_ROOT, *path.relative_to(root).parts[:-1])
    targets: defaultdict[str, set[_Module]] = defaultdict(set)
    for statement in nodes(index.tree, ast.Import, ast.ImportFrom, index=index):
        for alias in statement.names:
            targets[_imported_name(alias)].add(_target(statement, alias, folder))
    return targets


def _imported_name(alias: ast.alias) -> str:
    return alias.asname or alias.name.partition(".")[0]


def module_import_keys(module: _Module) -> tuple[_Module, ...]:
    return ((_FROM_ROOT, *module), *(module[start:] for start in range(len(module))))


def module_of(path: Path, root: Path) -> _Module:
    parts = path.relative_to(root).with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts


def _is_same(module: _Module, file: _Module) -> bool:
    if module[:1] == (_FROM_ROOT,):
        return module[1:] == file
    return bool(module) and file[-len(module) :] == module


def _target(statement: ast.Import | ast.ImportFrom, alias: ast.alias, folder: _Module) -> _Module:
    parts = tuple(alias.name.split("."))
    if isinstance(statement, ast.Import):
        return parts if alias.asname else parts[:1]
    module = tuple(statement.module.split(".")) if statement.module else ()
    parents = folder[: len(folder) - statement.level + 1] if statement.level else ()
    return (*parents, *module, *parts)


def _dotted(node: ast.expr, imports: Mapping[str, _Module]) -> _Module | None:
    match node:
        case ast.Name(id=name):
            return imports.get(name)
        case ast.Attribute(value=value, attr=attribute):
            return None if (owner := _dotted(value, imports)) is None else (*owner, attribute)
        case _:
            return None
