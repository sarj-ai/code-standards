import ast
from collections import defaultdict
import re
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import nodes, share_module
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._closed_helpers import call_matches, plain_call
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
        self, path: Path, calls: Mapping[str, Sequence[ast.Call]], files: Mapping[Path, frozenset[str]], root: Path
    ) -> None:
        self.unknown: set[str] = set()
        self._root = root
        self._module = _module_of(path, root)
        self._modules: defaultdict[str, set[_Module]] = defaultdict(set)
        for file, names in files.items():
            if file != path:
                for name in names:
                    self._modules[name].add(_module_of(file, root))
        self._owned: defaultdict[str, dict[_Module, bool]] = defaultdict(dict)
        self._importers: defaultdict[str, set[_Module]] = defaultdict(set)
        self._calls: Mapping[str, list[ast.Call]] = {name: list(own) for name, own in calls.items()}
        self._called_outside_tests = {name for name, own in calls.items() if own}

    def read(self, path: Path, tree: ast.Module, names: frozenset[str]) -> None:
        shared = share_module(tree)
        if any(alias.name == "*" for alias in nodes(tree, ast.alias, index=shared.index)):
            self.unknown |= names
            return
        imports = self._imports(path, shared.index, names)
        is_test = is_test_path(path) or is_test_support_path(path)
        for node in shared.index.query((ast.Name, ast.Attribute, ast.Constant)):
            match node:
                case ast.Name(id=local) if (target := imports.get(local)) and target[-1] in names:
                    name, module = target[-1], target[:-1]
                case ast.Attribute(attr=name, value=value) if name in names:
                    module = _dotted(value, imports)
                case ast.Constant(value=str(text)):
                    self.unknown |= names.intersection(_WORD.findall(text))
                    continue
                case _:
                    continue
            if not self._owns(name, module):
                continue
            if (call := plain_call(node, shared.index.parents)) is None:
                self.unknown.add(name)
                continue
            self._calls[name].append(call)
            if not is_test:
                self._called_outside_tests.add(name)

    def settled(self, functions: Sequence[Function]) -> Mapping[str, Sequence[ast.Call]]:
        reexported = {
            name
            for name, importers in self._importers.items()
            if any(_is_same(module, importer) for module in self._owned[name] for importer in importers)
        }
        known = self._called_outside_tests - self.unknown - reexported
        return {
            function.name: self._calls[function.name]
            for function in functions
            if function.name in known and all(call_matches(function, call) for call in self._calls[function.name])
        }

    def _imports(self, path: Path, index: NodeIndex, names: frozenset[str]) -> Mapping[str, _Module]:
        folder = (_FROM_ROOT, *path.relative_to(self._root).parts[:-1])
        targets: defaultdict[str, set[_Module]] = defaultdict(set)
        for statement in nodes(index.tree, ast.Import, ast.ImportFrom, index=index):
            for alias in statement.names:
                targets[alias.asname or alias.name.partition(".")[0]].add(_target(statement, alias, folder))
        rebound = {name for node in index.query(_BINDINGS) for name in binding_names(node)}
        imports = {
            local: next(iter(found)) for local, found in targets.items() if len(found) == 1 and local not in rebound
        }
        for local, found in targets.items():
            for name in self._functions_among(found, names):
                self._importers[name].add(_module_of(path, self._root))
                if path.name == "__init__.py" or local not in imports:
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
            is_own = _is_same(module, self._module)
            is_another = any(_is_same(module, other) for other in self._modules[name])
            if is_own is is_another and (is_own or self._may_lead_here(module)):
                self.unknown.add(name)
            owned[module] = is_own
        return owned[module]

    def _may_lead_here(self, module: _Module) -> bool:
        return module[-1:] == self._module[-1:] or any(
            _is_same(module, self._module[:length]) for length in range(len(self._module))
        )


def _module_of(path: Path, root: Path) -> _Module:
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
