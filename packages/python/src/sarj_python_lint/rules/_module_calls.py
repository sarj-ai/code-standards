import ast
from collections import defaultdict
from functools import cached_property
import re
from sys import stdlib_module_names
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import nodes, share_module
from sarj_python_lint.rules._ast_names import unqualified_name
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._closed_helpers import call_matches, drops_result, plain_call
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
_HELPER_ENDINGS: Final = ("helpers", "support", "utils")
_IMPORTERS: Final = ("import_module", "__import__")
_MEMBER_BY_NAME: Final = frozenset({"delattr", "getattr", "hasattr", "object", "setattr"})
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
class CallerModule:
    def __init__(self, path: Path, tree: ast.Module, root: Path) -> None:
        self.path = path
        self.is_test = is_test_path(path) or is_test_support_path(path)
        self.tree = tree
        self.index = share_module(tree).index
        self.targets = _targets(path, self.index, root)

    @cached_property
    def is_dynamic(self) -> bool:
        return any(
            alias.name == "*" for alias in nodes(self.tree, ast.alias, index=self.index)
        ) or dynamic_namespace_access(
            self.index.query((ast.AST,)), ImportIndex.from_tree(self.tree), self.index.parents
        )

    @cached_property
    def imports(self) -> Mapping[str, _Module]:
        stable = {
            _imported_name(alias)
            for statement in self.tree.body
            if isinstance(statement, ast.Import | ast.ImportFrom)
            for alias in statement.names
        } - {name for node in self.index.query(_BINDINGS) for name in binding_names(node)}
        return {
            local: next(iter(found)) for local, found in self.targets.items() if len(found) == 1 and local in stable
        }

    @cached_property
    def names(self) -> Mapping[str, Sequence[ast.Name]]:
        found: defaultdict[str, list[ast.Name]] = defaultdict(list)
        for name in nodes(self.tree, ast.Name, index=self.index):
            found[name.id].append(name)
        return found

    @cached_property
    def attributes(self) -> Mapping[str, Sequence[ast.Attribute]]:
        found: defaultdict[str, list[ast.Attribute]] = defaultdict(list)
        for attribute in nodes(self.tree, ast.Attribute, index=self.index):
            found[attribute.attr].append(attribute)
        return found

    @cached_property
    def words_in_text(self) -> frozenset[str]:
        texts = (_text(constant.value) for constant in nodes(self.tree, ast.Constant, index=self.index))
        return frozenset[str]().union(*(_WORD.findall(text) for text in texts if text is not None))

    @cached_property
    def _imports_by_name(self) -> bool:
        return any(name in self.names or name in self.attributes for name in _IMPORTERS)

    def exposes(self, module: _Module, root: Path, *, members_are_visible: bool) -> bool:
        members_are_visible |= is_test_module(self.path)
        imports = {local: next(iter(found)) for local, found in self.targets.items() if len(found) == 1}
        if _exposed_by_import(module, self.path, self.index, root) and not (
            members_are_visible and self._only_reads_members(module, imports)
        ):
            return True
        return any(
            _is_same(_dotted(attribute, imports) or (), module)
            and not (members_are_visible and self._reads_a_named_member(attribute))
            for attribute in self.attributes.get(module[-1], ())
        ) or any(
            isinstance(constant.value, str)
            and (
                "." in constant.value.lstrip(".")
                or len(module) == 1
                or (constant.value.startswith(".") and (self._imports_by_name or not is_test_module(self.path)))
            )
            and _is_same(tuple(constant.value.lstrip(".").split(".")), module)
            for constant in nodes(self.tree, ast.Constant, index=self.index)
        )

    def _only_reads_members(self, module: _Module, imports: Mapping[str, _Module]) -> bool:
        if self.is_dynamic or (self.path.name == "__init__.py" and not is_test_module(self.path)):
            return False
        bound = [local for local, found in self.targets.items() if any(_is_same(target, module) for target in found)]
        if not is_test_module(self.path) and not (bound and all(local in self.names for local in bound)):
            return False
        return all(
            local in imports and all(map(self._reads_a_named_member, self.names.get(local, ()))) for local in bound
        )

    def _reads_a_named_member(self, reference: ast.expr) -> bool:
        match self.index.parents.get(reference):
            case ast.Attribute(attr=name):
                return is_test_module(self.path) or not name.startswith("__")
            case ast.Call(func=function, args=[first, ast.Constant(value=str()), *_]):
                return first is reference and unqualified_name(function) in _MEMBER_BY_NAME
            case _:
                return False


def is_test_module(path: Path) -> bool:
    return path.stem.startswith("test_") and not path.stem.endswith(_HELPER_ENDINGS) and is_test_path(path)


def _text(value: object) -> str | None:
    match value:
        case str():
            return value
        case bytes():
            return value.decode("ascii", errors="replace")
        case _:
            return None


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
        only_dropped: Mapping[str, Function],
    ) -> None:
        self.unknown: set[str] = set()
        self._root = root
        self._module_parts = module_parts
        self._module_owners = module_owners
        self._folder = path.parent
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
        self._only_dropped = only_dropped
        self._production_calls = {name for name in only_dropped if calls[name]}

    def read(self, caller: CallerModule, names: frozenset[str]) -> None:
        if caller.is_dynamic:
            self.unknown |= names
            return
        self.unknown |= names & caller.words_in_text
        imports = self._imports(caller, names)
        for local, target in imports.items():
            if target[-1] in names and self._owns(target[-1], target[:-1], caller):
                for node in caller.names.get(local, ()):
                    self._record_call(target[-1], node, caller.index, production=not caller.is_test)
        for name in names:
            for node in caller.attributes.get(name, ()):
                if self._owns(name, _dotted(node.value, imports), caller):
                    self._record_call(name, node, caller.index, production=not caller.is_test)

    def _record_call(self, name: str, node: ast.Name | ast.Attribute, index: NodeIndex, *, production: bool) -> None:
        call, function = plain_call(node, index.parents), self._only_dropped.get(name)
        if call is None or (function is not None and not drops_result(function, call, index.parents)):
            self.unknown.add(name)
            return
        self._calls[name].append(call)
        if production:
            self._production_calls.add(name)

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
        known = self._production_calls - self.unknown - reexported
        return {
            function.name: self._calls[function.name]
            for function in functions
            if function.name in known and all(call_matches(function, call) for call in self._calls[function.name])
        }

    def binding_files(self, name: str) -> Collection[Path]:
        return self._importers.get(name, ())

    def _imports(self, caller: CallerModule, names: frozenset[str]) -> Mapping[str, _Module]:
        for local, found in caller.targets.items():
            for name in self._functions_among(found, names, caller):
                self._importers[name].add(caller.path)
                if caller.path.name == "__init__.py" or local != name or local not in caller.imports:
                    self.unknown.add(name)
        return caller.imports

    def _functions_among(self, targets: Collection[_Module], names: frozenset[str], caller: CallerModule) -> list[str]:
        return [target[-1] for target in targets if target[-1] in names and self._owns(target[-1], target[:-1], caller)]

    def _owns(self, name: str, module: _Module | None, caller: CallerModule) -> bool:
        if module is None:
            self.unknown.add(name)
            return False
        if name in self._only_dropped and self._is_beside(module, caller):
            module = (_FROM_ROOT, *self._file_module)
        owned = self._owned[name]
        if module not in owned:
            by_ending = module[:1] == (_FROM_ROOT,) or (name in self._only_dropped and module[1:] != ())
            is_own = _is_same(module, self._file_module) if by_ending else module == self._absolute_module
            if is_own:
                if self._module_owners.get(module, 0) != 1 or module[0] in stdlib_module_names:
                    self.unknown.add(name)
            elif _is_same(module, self._file_module) or not (
                self._unshadowed_stdlib(module) or any(_is_same(module, other) for other in self._modules[name])
            ):
                self.unknown.add(name)
            owned[module] = is_own
        return owned[module]

    def _is_beside(self, module: _Module, caller: CallerModule) -> bool:
        return (
            caller.path.parent == self._folder
            and module == self._file_module[-1:]
            and stdlib_module_names.isdisjoint(module)
            and not (self._folder / "__init__.py").is_file()
        )

    def _unshadowed_stdlib(self, module: _Module) -> bool:
        return bool(module) and module[0] in stdlib_module_names and module[0] not in self._module_parts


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
