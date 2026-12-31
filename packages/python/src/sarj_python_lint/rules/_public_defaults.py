import ast
from collections import defaultdict
import re
import tomllib
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint._repository_words import checkout_files
from sarj_python_lint._source import read_python_source
from sarj_python_lint.json_boundary import is_object_mapping
from sarj_python_lint.rules._closed_helpers import plain_call
from sarj_python_lint.rules._module_calls import ModuleCalls
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._private_default_edits import names_reached


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._private_default_edits import Function
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_PUBLIC_DEFINITION: Final = re.compile(rb"^(?:async[ \t]+)?def[ \t]+[^\W_]\w*", re.MULTILINE)
_ESCAPES: Final = (rb"\n", rb"\r", rb"\t", rb"\b")
_COMMENT_LINE: Final = re.compile(rb"^[ \t]*#.*", re.MULTILINE)
_WORD_BYTES: Final = bytes(code if chr(code).isalnum() or code == ord("_") else ord(" ") for code in range(256))
_SEARCHES_BEFORE_INDEXING: Final = 8
_CANNOT_CALL_PYTHON: Final = re.compile(
    r".*(?:\.(?:[cm]?jsx?|tsx?|s?css|gif|ico|jpg|lock|mp3|pcm|pdf|png|sql|svg|wav|woff2)|baseline\.(?:json|txt))"
)
_INDEX_METADATA: Final = frozenset({"classifiers", "keywords", "license", "readme", "urls"})


def public_functions(context: PythonFileContext) -> list[Function]:
    if context.tree is None or is_test_path(context.path) or is_test_support_path(context.path):
        return []
    return [
        node
        for node in context.tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and (node.args.defaults or any(node.args.kw_defaults))
        and not node.name.startswith("_")
        and node.name != "main"
        and not (node.decorator_list or node.type_params or node.args.vararg or node.args.kwarg)
    ]


def calls_in_own_module(functions: Sequence[Function], context: PythonFileContext) -> dict[str, list[ast.Call]]:
    names = frozenset(function.name for function in functions)
    calls: dict[str, list[ast.Call]] = {name: [] for name in names - names_reached(context.tree, names)}
    other_uses: set[str] = set()
    for reference in context.nodes(ast.Name):
        if reference.id not in calls:
            continue
        if (call := plain_call(reference, context.parents)) is None:
            other_uses.add(reference.id)
        else:
            calls[reference.id].append(call)
    return {name: found for name, found in calls.items() if name not in other_uses}


def stable_functions(functions: Sequence[Function], context: PythonFileContext) -> list[Function]:
    if not functions or context.rebinds_names or context.has_wildcard_import:
        return []
    provenance = context.resource_provenance
    by_name = {function.name: function for function in functions}
    replaced = {
        reference.id
        for reference in context.nodes(ast.Name)
        if reference.id in by_name and provenance.binding(reference.id, reference) is not by_name[reference.id]
    }
    return [
        function
        for function in functions
        if function.name not in replaced and provenance.binding(function.name, function) is function
    ]


@final
class RepositoryCallers:
    def __init__(self, project: ProjectIndexSet) -> None:
        self._project = project
        self._units: Mapping[Path, SourceUnit] | None = None
        self._repositories: dict[Path, _Repository] = {}
        self._published: dict[Path, bool] = {}

    def calls(
        self, path: Path, functions: Sequence[Function], own: Mapping[str, Sequence[ast.Call]]
    ) -> Mapping[str, Sequence[ast.Call]]:
        path = path.absolute()
        root = next((parent for parent in path.parents if (parent / ".git").exists()), None)
        if root is None or self._is_published(path.parent, root):
            return {}
        if root not in self._repositories:
            self._repositories[root] = _Repository(root)
        names = frozenset(function.name for function in functions)
        found = self._repositories[root].files_with(names)
        uses = ModuleCalls(path, own, found, root)
        uses.unknown |= names - found.get(path, frozenset())
        for other in sorted(found, key=lambda file: file.suffix == ".py"):
            mentioned = found[other] - uses.unknown
            if other == path or not mentioned:
                continue
            if other.suffix != ".py":
                uses.unknown |= mentioned & _words(_COMMENT_LINE.sub(b"", _source(other)))
            elif (tree := self._tree(other)) is None:
                uses.unknown |= mentioned
            else:
                uses.read(other, tree, mentioned)
        return uses.settled(functions)

    def _tree(self, path: Path) -> ast.Module | None:
        if self._units is None:
            self._units = {unit.path.absolute(): unit for unit in self._project.source_units}
        if (unit := self._units.get(path)) is not None:
            return unit.tree
        try:
            return ast.parse(read_python_source(path))
        except OSError, SyntaxError, ValueError, RecursionError:
            return None

    def _is_published(self, folder: Path, root: Path) -> bool:
        if folder not in self._published:
            declared = _declares_publication(folder)
            self._published[folder] = (
                declared if declared is not None else folder != root and self._is_published(folder.parent, root)
            )
        return self._published[folder]


@final
class _Repository:
    def __init__(self, root: Path) -> None:
        self._files = frozenset(
            file
            for file in (() if (root / ".gitmodules").exists() else checkout_files(root))
            if not _CANNOT_CALL_PYTHON.fullmatch(file.name)
        )
        self._searches = 0
        self._index: Mapping[str, Sequence[Path]] | None = None

    def files_with(self, names: frozenset[str]) -> Mapping[Path, frozenset[str]]:
        self._searches += 1
        if self._searches <= _SEARCHES_BEFORE_INDEXING:
            return self._read(names)
        if self._index is None:
            self._index = self._indexed()
        files: defaultdict[Path, set[str]] = defaultdict(set)
        for name in names:
            for file in self._index.get(name, ()):
                files[file].add(name)
        return {file: frozenset(found) for file, found in files.items()}

    def _read(self, names: frozenset[str]) -> Mapping[Path, frozenset[str]]:
        wanted = [name.encode() for name in names]
        files: dict[Path, frozenset[str]] = {}
        for file in self._files:
            source = _source(file)
            if any(name in source for name in wanted) and (found := names & _words(source)):
                files[file] = found
        return files

    def _indexed(self) -> Mapping[str, Sequence[Path]]:
        defined = {
            definition.group().split()[-1].decode("latin-1")
            for file in self._files
            if file.suffix == ".py"
            for definition in _PUBLIC_DEFINITION.finditer(_source(file))
        }
        index: defaultdict[str, list[Path]] = defaultdict(list)
        for file in self._files:
            for name in defined & _words(_source(file)):
                index[name].append(file)
        return index


def _source(file: Path) -> bytes:  # sarj-noqa: SARJ760 -- the twin is in another package, which this one cannot import.
    try:
        return file.read_bytes()
    except OSError:
        return b""


def _words(source: bytes) -> set[str]:
    for escape in _ESCAPES:
        source = source.replace(escape, b" ")
    return set(source.translate(_WORD_BYTES).decode("latin-1").split())


def _declares_publication(folder: Path) -> bool | None:
    if b"setuptools" in _source(folder / "setup.py"):
        return True
    settings = folder / "pyproject.toml"
    if not settings.is_file():
        return None
    try:
        document: dict[str, object] = tomllib.loads(settings.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return True
    project = document.get("project")
    if "build-system" not in document:
        return None if project is None else False
    return not is_object_mapping(project) or not _INDEX_METADATA.isdisjoint(project)
