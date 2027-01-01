import ast
from collections import Counter, OrderedDict, defaultdict
from enum import StrEnum
import re
from stat import S_ISLNK, S_ISREG
from string import ascii_letters, digits
import tomllib
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint._repository_words import checkout_files
from sarj_python_lint._source import python_source_encoding, read_python_source, symbol_prefilter_source
from sarj_python_lint.json_boundary import is_object_mapping
from sarj_python_lint.rules._ast_index import object_list
from sarj_python_lint.rules._closed_helpers import plain_call
from sarj_python_lint.rules._module_calls import (
    CallerModule,
    ModuleCalls,
    is_test_module,
    module_import_keys,
    module_of,
)
from sarj_python_lint.rules._module_holders import module_holder
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._private_default_edits import names_reached
from sarj_python_lint.rules._project_index import module_name_for_path


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._module_holders import ModuleHolder
    from sarj_python_lint.rules._private_default_edits import Function
    from sarj_python_lint.rules._project_index import SourceUnit


_TOKEN_GAP: Final = rb"(?:[ \t\f]|\\(?:\r\n?|\n))+"
_PUBLIC_DEFINITION: Final = re.compile(
    rb"(?:^|\r)(?:\xef\xbb\xbf)?\f*(?:async" + _TOKEN_GAP + rb")?def" + _TOKEN_GAP + rb"([A-Za-z][A-Za-z0-9_]*)",
    re.MULTILINE,
)
_ESCAPES: Final = (rb"\n", rb"\r", rb"\t", rb"\b")
_IDENTIFIER_BYTES: Final = (ascii_letters + digits + "_").encode()
_WORD_BYTES: Final = bytes(code if code in _IDENTIFIER_BYTES else ord(" ") for code in range(256))
_SEARCHES_BEFORE_INDEXING: Final = 4
_MOST_FILES_WITH_A_NAME: Final = 20
_REMEMBERED_CALLERS: Final = 64
_LARGEST_TEXT: Final = 5_000_000
_LARGEST_CALLER_SOURCE: Final = 524_288
_SETUP_CALL: Final = re.compile(rb"^[ \t]*(?:\w+\.)?setup\(", re.MULTILINE)
_CANNOT_CALL_PYTHON: Final = re.compile(r".*\.(?:gif|ico|jpg|mp3|pcm|pdf|png|svg|wav|woff2)")
_DIAGNOSTIC_FILES: Final = frozenset(
    {"baseline.json", "diagnostic-baseline.json", ".basedpyright-baseline.json", "uv.lock"}
)
_INDEX_METADATA: Final = frozenset({"classifiers", "keywords", "license", "readme", "urls"})


def public_functions(context: PythonFileContext) -> list[Function]:
    if (
        context.tree is None
        or is_test_path(context.path)
        or is_test_support_path(context.path)
        or any(alias.name == "fire" for statement in context.nodes(ast.Import) for alias in statement.names)
        or any(statement.module == "fire" for statement in context.nodes(ast.ImportFrom))
    ):
        return []
    return [
        node
        for node in context.tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and not node.name.startswith("_")
        and node.name != "main"
        and node.name.isascii()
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


def repository_callers(session: AnalysisSession) -> RepositoryCallers:
    project = session.project
    if project not in session.repository_callers:
        session.repository_callers[project] = RepositoryCallers(() if project is None else project.source_units)
    return session.repository_callers[project]


class CallerSearch(StrEnum):
    EVERY_CALL = "every call"
    ONLY_DROPPED = "only calls that drop the result"


@final
class RepositoryCallers:
    def __init__(self, source_units: Sequence[SourceUnit]) -> None:
        self._source_units = source_units
        self._units: Mapping[Path, SourceUnit] | None = None
        self._repositories: dict[Path, _Repository] = {}
        self._published: dict[Path, bool] = {}
        self._project_files: dict[Path, bool] = {}
        self._callers: OrderedDict[Path, CallerModule | None] = OrderedDict()

    def calls(
        self,
        path: Path,
        functions: Sequence[Function],
        own: Mapping[str, Sequence[ast.Call]],
        *,
        search: CallerSearch,
    ) -> Mapping[str, Sequence[ast.Call]]:
        only_dropped = search is CallerSearch.ONLY_DROPPED
        path = path.absolute()
        if (repository := self._repository_of(path)) is None:
            return {}
        module = module_of(path, repository.root)
        if not repository.is_complete or not module or not module[-1].isascii():
            return {}
        absolute_name = module_name_for_path(
            path, (repository.root,), pyproject_cache=self._project_files, already_resolved=True
        )
        if absolute_name is None and not only_dropped:
            return {}
        names = frozenset(function.name for function in functions)
        found = repository.files_with(names | {module[-1]})
        mentions = _bounded_mentions(names, found)
        uses = ModuleCalls(
            path,
            own,
            mentions,
            repository.root,
            absolute_name=absolute_name or "",
            module_owners=repository.module_owners,
            module_parts=repository.module_parts,
            only_dropped={function.name: function for function in functions} if only_dropped else {},
        )
        uses.unknown |= names - mentions.get(path, set())
        self._read_callers(repository, path, mentions, uses)
        if not repository.is_complete:
            return {}
        settled = uses.settled(functions)
        if not settled or self._module_escapes(repository, path, found[module[-1]], members_are_visible=only_dropped):
            return {}
        return self._without_escaped_importers(repository, uses, settled, members_are_visible=only_dropped)

    def _without_escaped_importers(
        self,
        repository: _Repository,
        uses: ModuleCalls,
        settled: Mapping[str, Sequence[ast.Call]],
        *,
        members_are_visible: bool,
    ) -> Mapping[str, Sequence[ast.Call]]:
        importers = {name: {file for file in uses.binding_files(name) if not is_test_module(file)} for name in settled}
        modules = {file: module_of(file, repository.root)[-1] for files in importers.values() for file in files}
        mentions = repository.files_with(frozenset(modules.values()))
        escaped = {
            file
            for file, name in modules.items()
            if self._module_escapes(repository, file, mentions[name], members_are_visible=members_are_visible)
        }
        if not repository.is_complete:
            return {}
        return {name: calls for name, calls in settled.items() if escaped.isdisjoint(importers[name])}

    def _module_escapes(
        self, repository: _Repository, definition: Path, files: Sequence[Path], *, members_are_visible: bool
    ) -> bool:
        module = module_of(definition, repository.root)
        if (holders := repository.holders.get(module[-1])) is None:
            found = ((file, repository.source(file)) for file in files if file.suffix == ".py")
            holders = {file: holder for file, source in found if (holder := module_holder(module[-1], source))}
            repository.holders[module[-1]] = holders
        suspects = [file for file, holder in holders.items() if file != definition and holder.may_hold(module)]
        return len(suspects) > _MOST_FILES_WITH_A_NAME or any(
            (caller := self._caller(repository, file)) is None
            or caller.exposes(module, repository.root, members_are_visible=members_are_visible)
            for file in suspects
        )

    def _read_callers(
        self, repository: _Repository, definition: Path, mentions: Mapping[Path, set[str]], uses: ModuleCalls
    ) -> None:
        for other in sorted(mentions, key=lambda file: file.suffix == ".py"):
            mentioned = frozenset(mentions[other] - uses.unknown)
            if other == definition or not mentioned:
                continue
            if other.suffix != ".py":
                uses.unknown |= mentioned & _words(repository.source(other))
            elif (caller := self._caller(repository, other)) is None:
                uses.unknown |= mentioned
            else:
                uses.read(caller, mentioned)

    def _caller(self, repository: _Repository, path: Path) -> CallerModule | None:
        if path in self._callers:
            self._callers.move_to_end(path)
            return self._callers[path]
        tree = None if path in repository.large_callers else self._tree(path)
        caller = None if tree is None else CallerModule(path, tree, repository.root)
        self._callers[path] = caller
        if len(self._callers) > _REMEMBERED_CALLERS:
            self._callers.popitem(last=False)
        return caller

    def _repository_of(self, path: Path) -> _Repository | None:
        roots = [parent for parent in path.parents if (parent / ".git").is_file() or (parent / ".git/HEAD").exists()]
        if len(roots) != 1 or self._is_published(path.parent, roots[0]):
            return None
        [root] = roots
        if root not in self._repositories:
            self._repositories[root] = _Repository(root)
        return self._repositories[root]

    def _tree(self, path: Path) -> ast.Module | None:
        if self._units is None:
            self._units = {unit.path.absolute(): unit for unit in self._source_units}
        try:
            if (unit := self._units.get(path)) is not None:
                return unit.tree
            return ast.parse(read_python_source(path))
        except OSError, SyntaxError, ValueError, RecursionError, MemoryError:
            return None

    def _is_published(self, folder: Path, root: Path) -> bool:
        if folder not in self._published:
            declared = _declares_publication(folder)
            self._project_files[folder] = declared is not None and (folder / "pyproject.toml").is_file()
            self._published[folder] = (
                declared if declared is not None else folder != root and self._is_published(folder.parent, root)
            )
        return self._published[folder]


@final
class _Repository:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.is_complete = not (root / ".gitmodules").exists()
        self.large_callers: set[Path] = set()
        self.holders: dict[str, Mapping[Path, ModuleHolder]] = {}
        self._files: list[Path] = []
        for file in checkout_files(root):
            self._add_file(file)
        modules = [module_of(file, root) for file in self._files if file.suffix in {".py", ".pyi"}]
        self.module_owners = Counter(key for module in modules for key in module_import_keys(module))
        self.module_parts = frozenset(part for module in modules for part in module)
        self._searches = 0
        self._index: Mapping[str, Sequence[Path]] | None = None

    def _add_file(self, file: Path) -> None:
        if file.name in _DIAGNOSTIC_FILES or _CANNOT_CALL_PYTHON.fullmatch(file.name):
            return
        try:
            status = file.lstat()
            target = file.resolve() if S_ISLNK(status.st_mode) else None
        except OSError, RuntimeError:
            self.is_complete = False
            return
        if target is not None:
            self.is_complete &= file.suffix != ".py" and target.suffix != ".py" and not target.is_dir()
            return
        if not S_ISREG(status.st_mode) or status.st_size > _LARGEST_TEXT:
            self.is_complete = False
            return
        self._files.append(file)
        if file.suffix == ".py" and status.st_size > _LARGEST_CALLER_SOURCE:
            self.large_callers.add(file)

    def source(self, file: Path) -> bytes:
        try:
            source = file.read_bytes()
            if file.suffix == ".py" and not source.isascii():
                source = symbol_prefilter_source(source.decode(python_source_encoding(source))).encode()
        except LookupError, OSError, SyntaxError, UnicodeError:
            self.is_complete = False
            return b""
        return source

    def files_with(self, names: frozenset[str]) -> Mapping[str, Sequence[Path]]:
        self._searches += 1
        if self._index is None and self._searches > _SEARCHES_BEFORE_INDEXING:
            self._index = self._indexed()
        if self._index is not None:
            return {name: self._index.get(name, ()) for name in names}
        wanted = [name.encode() for name in names]
        return self._find(names, lambda source: any(name in source for name in wanted))

    def _indexed(self) -> Mapping[str, Sequence[Path]]:
        modules = [file for file in self._files if file.suffix == ".py"]
        defined = {
            definition.group(1).decode("ascii")
            for file in modules
            for definition in _PUBLIC_DEFINITION.finditer(self.source(file))
        }
        return self._find(defined.union(*(module_of(file, self.root)[-1:] for file in modules)), lambda _: True)

    def _find(self, names: AbstractSet[str], may_match: Callable[[bytes], bool]) -> Mapping[str, Sequence[Path]]:
        found: dict[str, list[Path]] = {name: [] for name in names}
        for file in self._files:
            source = self.source(file)
            if may_match(source):
                for name in names & _words(source):
                    found[name].append(file)
        return found


def _bounded_mentions(names: frozenset[str], found: Mapping[str, Sequence[Path]]) -> dict[Path, set[str]]:
    mentions: defaultdict[Path, set[str]] = defaultdict(set)
    for name in names:
        if len(found[name]) > _MOST_FILES_WITH_A_NAME:
            continue
        for file in found[name]:
            mentions[file].add(name)
    return mentions


def _words(source: bytes) -> set[str]:
    for escape in _ESCAPES:
        source = source.replace(escape, b" ")
    return set(source.translate(_WORD_BYTES).decode("latin-1").split())


def _declares_publication(folder: Path) -> bool | None:
    script, settings = folder / "setup.py", folder / "pyproject.toml"
    try:
        if (
            (folder / "py.typed").is_file()
            or (folder / "setup.cfg").is_file()
            or (script.is_file() and _SETUP_CALL.search(script.read_bytes()))
        ):
            return True
        if not settings.is_file():
            return None
        text = settings.read_text(encoding="utf-8")
        document: dict[str, object] = tomllib.loads(text)
    except OSError, ValueError:
        return True
    project = document.get("project")
    if not is_object_mapping(project):
        return True if "build-system" in document else None
    dynamic = project.get("dynamic")
    declared = {*project, *(dynamic if object_list(dynamic) else ())}
    return "publish-url" in text or not _INDEX_METADATA.isdisjoint(declared)
