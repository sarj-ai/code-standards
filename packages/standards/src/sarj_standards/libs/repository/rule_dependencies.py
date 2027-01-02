from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass, field
from importlib.resources import as_file, files
import json
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, Literal, TypedDict, final, override

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, RootModel

from sarj_standards.libs.json_boundary import parse_json, parse_unique_json
from sarj_standards.libs.release.process import ProcessFailureError, ProcessInputRunner
from sarj_standards.libs.repository.immutable_git import MAX_MODULES, ImmutableGit


if TYPE_CHECKING:
    from pathlib import Path


_TS_SUFFIXES: Final = frozenset({".ts", ".tsx", ".js", ".mjs", ".cjs"})
_BINDING_KEYWORDS: Final = ("TYPE_CHECKING", "importlib", "__import__", "MappingProxyType")
type ModuleFingerprint = tuple[tuple[str, str], ...]


_RULE_HELPER_DIRS: Final = frozenset({"rules", "text_rules", "utils"})


def _is_rule_helper_module(path: str, source_dir: PurePosixPath) -> bool:
    pure = PurePosixPath(path)
    return pure.parent.name in _RULE_HELPER_DIRS or (pure.parent == source_dir and pure.name.startswith("_"))


class _LockedParserPackage(BaseModel):
    model_config = ConfigDict(strict=True)
    name: str
    version: str


class _ParserLock(BaseModel):
    model_config = ConfigDict(strict=True)
    lockfile_version: Literal[3] = Field(alias="lockfileVersion")
    packages: dict[str, object]  # sarj-noqa: SARJ528 -- Unselected lock entries stay unvalidated.


@dataclass(frozen=True, slots=True)
class _ParserPins:
    node: str
    package: str
    runtime: str


def _parser_pins(root: Path) -> _ParserPins:
    try:
        node = "v" + (root / ".node-version").read_text(encoding="utf-8").strip().removeprefix("v")
        locked = _ParserLock.model_validate(
            parse_unique_json((root / "packages/typescript/package-lock.json").read_text(encoding="utf-8"))
        )
        package = _LockedParserPackage.model_validate(locked.packages["node_modules/typescript"])
        runtime = _LockedParserPackage.model_validate(locked.packages["node_modules/@typescript/old"])
    except (
        OSError,
        UnicodeError,
        ValueError,
        KeyError,
    ) as error:  # sarj-noqa: SARJ585 -- Comparison setup must reject incomplete installed compiler closure as ValueError.
        msg = "rule comparison requires preinstalled Node/compiler matching authoring .node-version and package-lock.json; use documented repository setup"
        raise ValueError(msg) from error
    if package.name != "@typescript/typescript6" or runtime.name != "typescript":
        msg = "rule comparison requires the locked @typescript/typescript6 compiler and its typescript runtime"
        raise ValueError(msg)
    return _ParserPins(node, package.version, runtime.version)


class _ImportReference(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    specifier: str
    resolved: str | None


class _ModuleReport(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    error: str | None
    imports: list[_ImportReference]
    common_js_references: list[str] = Field(default_factory=list, alias="commonJsReferences")


class _ParserReport(RootModel[dict[str, _ModuleReport]]):
    model_config = ConfigDict(strict=True)


class _TsCachedEntryPayload(TypedDict):
    error: str | None
    references: list[str]
    commonJsReferences: list[str]


class _TsRequestPayload(TypedDict):
    paths: list[str]
    sources: dict[str, str]
    cached: dict[str, _TsCachedEntryPayload]
    roots: list[str]


@dataclass(frozen=True, slots=True)
class _ImportFacts:
    proven: Mapping[str, str]
    shadowed: frozenset[str]
    mutated_attributes: Mapping[str, frozenset[str]]


@dataclass(frozen=True, slots=True)
class _ImportAlias:
    name: str
    asname: str | None


@dataclass(frozen=True, slots=True)
class _PlainImport:
    names: tuple[str, ...]
    kind: Literal["import"] = "import"


@dataclass(frozen=True, slots=True)
class _FromImport:
    module: str | None
    level: int
    names: tuple[_ImportAlias, ...]
    kind: Literal["from"] = "from"


type _RawImport = _PlainImport | _FromImport


@dataclass(frozen=True, slots=True)
class _RegistryFacts:
    ok: bool
    dict_id_names: frozenset[str]
    non_id_attr_names: frozenset[str]


_NO_REGISTRY: Final = _RegistryFacts(
    ok=False,
    dict_id_names=frozenset(),
    non_id_attr_names=frozenset(),
)


@dataclass(frozen=True, slots=True)
class _StatementImports:
    imports: tuple[_RawImport, ...]
    has_def_or_class: bool


@dataclass(frozen=True, slots=True)
class _ParsedPythonModule:
    syntax_error: bool
    imports: tuple[_RawImport, ...]
    dynamic_names: frozenset[str]
    registry: _RegistryFacts


_SYNTAX_ERROR_MODULE: Final = _ParsedPythonModule(
    syntax_error=True,
    imports=(),
    dynamic_names=frozenset(),
    registry=_NO_REGISTRY,
)


@dataclass(frozen=True, slots=True)
class _TsBlobKey:
    path: str
    oid: str


@dataclass(frozen=True, slots=True)
class _ParsedTypeScriptModule:
    error: str | None
    references: tuple[str, ...]
    common_js_references: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _TypeScriptSnapshotCache:
    root: Path
    all_paths: frozenset[str]
    visited_oids: Mapping[str, str]
    graph: Mapping[str, frozenset[str]]
    errors: Mapping[str, str]


@dataclass(slots=True)
class DependencyCache:
    python_blobs: dict[str, _ParsedPythonModule] = field(default_factory=dict)
    ts_blobs: dict[_TsBlobKey, _ParsedTypeScriptModule] = field(default_factory=dict)
    ts_snapshot: _TypeScriptSnapshotCache | None = None


@dataclass(slots=True)
class _TarjanFrame:
    node: str
    neighbors: list[str]
    cursor: NonNegativeInt


@dataclass(slots=True)
class _TarjanState:
    next_index: NonNegativeInt = 0
    indices: dict[str, int] = field(default_factory=dict)
    lowlink: dict[str, int] = field(default_factory=dict)
    on_stack: set[str] = field(default_factory=set)
    tarjan_stack: list[str] = field(default_factory=list)
    call_stack: list[_TarjanFrame] = field(default_factory=list)


@final
class RuleDependencies:
    def __init__(
        self,
        snapshot: ImmutableGit,
        authored_sources: frozenset[str],
        *,
        parser_runner: ProcessInputRunner,
        owned_roots: frozenset[str],
        cache: DependencyCache,
    ) -> None:
        self.snapshot = snapshot
        self.authored_sources = authored_sources
        self.authored_leaves = frozenset(PurePosixPath(path).stem for path in authored_sources if path.endswith(".py"))
        self.modules: dict[str, str] = {}
        self.names: dict[str, str] = {}
        self.graph: dict[str, set[str]] = {}
        self.errors: dict[str, str] = dict(snapshot.encoding_errors)
        self.registries: set[str] = set()
        self._closures: dict[str, frozenset[str]] = {}
        self._fingerprints: dict[str, ModuleFingerprint] = {}
        self._index_python_modules(snapshot)
        self.roots = frozenset(name.split(".")[0] for name in self.modules)
        self.namespaces = frozenset(
            name.rsplit(".", level)[0] for name in self.modules for level in range(1, name.count(".") + 1)
        )
        py_roots = [path for path in owned_roots if path.endswith(".py") and path in self.names]
        self._resolve_python_reachable(py_roots, cache.python_blobs)
        ts_roots = frozenset(path for path in owned_roots if PurePosixPath(path).suffix in _TS_SUFFIXES)
        if ts_roots:
            self._typescript(parser_runner, ts_roots=ts_roots, cache=cache)
        self._prepare_data_leaves(owned_roots)

    def _index_python_modules(self, snapshot: ImmutableGit) -> None:
        for path in snapshot.modules:
            if not path.endswith(".py"):
                continue
            name = (path.split("/src/", 1)[1] if "/src/" in path else path)[: -len(".py")].replace("/", ".")
            name = name.removesuffix(".__init__")
            if name in self.modules:
                msg = f"ambiguous immutable Python module: {name}"
                raise ValueError(msg)
            self.modules[name] = path
            self.names[path] = name

    def _prepare_data_leaves(self, roots: frozenset[str]) -> None:
        pending = list(roots)
        seen: set[str] = set()
        leaves: set[str] = set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            if current.startswith("<missing>"):
                continue
            if PurePosixPath(current).suffix == ".json":
                leaves.add(current)
            else:
                pending.extend(self.graph.get(current, ()))
        if leaves:
            self.snapshot.read_blobs(sorted(leaves))

    def fingerprint(self, path: str) -> ModuleFingerprint:
        if (cached := self._fingerprints.get(path)) is not None:
            return cached
        closure = self._closure(path)
        result = tuple(sorted((current, self.snapshot.oid(current)) for current in closure))
        self._fingerprints[path] = result
        return result

    def direct_source_fingerprint(self, path: str) -> ModuleFingerprint:
        source_dir = PurePosixPath(path).parent
        seen = {path}
        pending: list[str] = []
        for neighbor in self._direct_owned_neighbors(path, root=path):
            seen.add(neighbor)
            if _is_rule_helper_module(neighbor, source_dir):
                pending.append(neighbor)
        while pending:
            current = pending.pop()
            for neighbor in self._direct_owned_neighbors(current, root=path):
                if neighbor in seen or not _is_rule_helper_module(neighbor, source_dir):
                    continue
                seen.add(neighbor)
                pending.append(neighbor)
        return tuple(sorted((current, self.snapshot.oid(current)) for current in seen))

    def _direct_owned_neighbors(self, current: str, *, root: str) -> list[str]:
        return [
            neighbor
            for neighbor in self.graph.get(current, ())
            if not neighbor.startswith("<missing>")
            and PurePosixPath(neighbor).name != "__init__.py"
            and (neighbor == root or neighbor not in self.authored_sources)
        ]

    def _closure(self, root: str) -> frozenset[str]:
        if (cached := self._closures.get(root)) is not None:
            return cached
        state = _TarjanState()
        self._enter_tarjan(root, state)
        while state.call_stack:
            frame = state.call_stack[-1]
            if frame.cursor < len(frame.neighbors):
                neighbor = frame.neighbors[frame.cursor]
                frame.cursor += 1
                self._visit_tarjan_edge(frame.node, neighbor, state)
                continue
            state.call_stack.pop()
            if state.call_stack:
                parent = state.call_stack[-1].node
                state.lowlink[parent] = min(state.lowlink[parent], state.lowlink[frame.node])
            if state.lowlink[frame.node] == state.indices[frame.node]:
                self._commit_scc(frame.node, state)
        return self._closures[root]

    def _enter_tarjan(self, node: str, state: _TarjanState) -> None:
        if node.startswith("<missing>"):
            msg = f"missing immutable local import: {node[len('<missing>') :]}"
            raise ValueError(msg)
        if (error := self.errors.get(node)) is not None:
            raise ValueError(error)
        self.snapshot.oid(node)
        index = state.next_index
        state.next_index = index + 1
        state.indices[node] = index
        state.lowlink[node] = index
        state.tarjan_stack.append(node)
        state.on_stack.add(node)
        state.call_stack.append(_TarjanFrame(node, list(self.graph.get(node, ())), 0))

    def _visit_tarjan_edge(self, node: str, neighbor: str, state: _TarjanState) -> None:
        if neighbor in self._closures:
            return
        if neighbor not in state.indices:
            self._enter_tarjan(neighbor, state)
        elif neighbor in state.on_stack:
            state.lowlink[node] = min(state.lowlink[node], state.indices[neighbor])

    def _commit_scc(self, root: str, state: _TarjanState) -> None:
        component: list[str] = []
        while True:
            member = state.tarjan_stack.pop()
            state.on_stack.remove(member)
            component.append(member)
            if member == root:
                break
        closure: set[str] = set(component)
        for member in component:
            for neighbor in self.graph.get(member, ()):
                if (neighbor_closure := self._closures.get(neighbor)) is not None:
                    closure.update(neighbor_closure)
        if len(closure) > MAX_MODULES:
            msg = "immutable import closure exceeds module limit"
            raise ValueError(msg)
        frozen = frozenset(closure)
        for member in component:
            self._closures[member] = frozen

    def _qualified(self, name: str, context: str) -> str:
        if "/tests/" not in context:
            return name
        prefix = context.split("/tests/", 1)[0].replace("/", ".")
        if name == "tests" or name.startswith("tests."):
            return prefix + "." + name
        local = prefix + ".tests." + name
        return local if name.split(".", maxsplit=1)[0] not in self.roots and local in self.modules else name

    def _resolve_python_reachable(self, roots: Sequence[str], blob_cache: dict[str, _ParsedPythonModule]) -> None:
        pending = list(roots)
        visited: set[str] = set()
        while pending:
            path = pending.pop()
            if path in visited:
                continue
            visited.add(path)
            if path in self.errors:
                continue
            oid = self.snapshot.oid(path)
            parsed = blob_cache.get(oid)
            if parsed is None:
                parsed = _parse_python_source(self.snapshot.modules[path])
                blob_cache[oid] = parsed
            dependencies = self._python_dependencies(path=path, parsed=parsed)
            self.graph[path] = dependencies
            pending.extend(dep for dep in dependencies if dep in self.names and dep not in visited)

    def _python_dependencies(self, *, path: str, parsed: _ParsedPythonModule) -> set[str]:
        if parsed.syntax_error:
            self.errors[path] = f"malformed immutable Python module: {path}"
            return set()
        module = self.names[path]
        package = module if PurePosixPath(path).name == "__init__.py" else module.rsplit(".", 1)[0]
        dependencies = self._resolve(module, path)
        dependencies.discard(path)
        for imported in parsed.imports:
            for name in self._python_names(imported, package=package, path=path):
                dependencies.update(self._resolve(name, path))
        for name in parsed.dynamic_names:
            dependencies.update(self._resolve(name, path))
        if _is_data_registry(parsed, self.authored_leaves):
            self.registries.add(path)
            dependencies.difference_update(self.authored_sources)
        return dependencies

    def _python_names(self, imported: _RawImport, *, package: str, path: str) -> list[str]:
        if isinstance(imported, _PlainImport):
            return list(imported.names)
        if imported.module == "__future__":
            return []
        if (name := _relative_name(imported.module or "", imported.level, package)) is None:
            self.errors[path] = f"invalid relative immutable Python import: {path}"
            return []
        names = [name]
        names.extend(
            name + "." + alias.name
            for alias in imported.names
            if self._qualified(name + "." + alias.name, path) in self.modules
        )
        return names

    def _resolve(self, name: str, context: str) -> set[str]:
        name = self._qualified(name, context)
        if name not in self.modules and name not in self.namespaces:
            return {"<missing>" + name} if name.split(".")[0] in self.roots else set()
        targets: set[str] = set()
        pieces = name.split(".")
        for length in range(1, len(pieces) + 1):
            target = self.modules.get(".".join(pieces[:length]))
            if target is not None:
                targets.add(target)
        return targets

    def _typescript(
        self,
        runner: ProcessInputRunner,
        *,
        ts_roots: frozenset[str],
        cache: DependencyCache,
    ) -> None:
        all_paths = frozenset(path for path in self.snapshot.modules if PurePosixPath(path).suffix in _TS_SUFFIXES)
        if not all_paths or self._reuse_ts_snapshot(all_paths=all_paths, ts_roots=ts_roots, cached=cache.ts_snapshot):
            return
        compiler = self.snapshot.root / "packages/typescript/node_modules/typescript/lib/typescript.js"
        pins = _parser_pins(self.snapshot.root)
        prerequisite = f"rule comparison requires preinstalled Node {pins.node} and locked @typescript/typescript6 {pins.package} (compiler {pins.runtime}); use documented repository setup; no automatic installation or fallback"
        if not compiler.is_file():
            raise ValueError(prerequisite)
        payload = self._ts_request_payload(all_paths=all_paths, ts_roots=ts_roots, ts_blobs=cache.ts_blobs)
        resource = files("sarj_standards.libs.repository").joinpath("rule_imports.mts")
        try:
            with as_file(resource) as frontend:
                result = runner(
                    ("node", str(frontend), str(compiler), pins.node, pins.package, pins.runtime, "--structured"),
                    cwd=self.snapshot.root,
                    input_text=json.dumps(payload),
                )
        except (FileNotFoundError, ProcessFailureError) as error:
            raise ValueError(prerequisite) from error
        if result.returncode != 0:
            raise ValueError(prerequisite)
        reports = _ParserReport.model_validate(parse_json(result.stdout)).root
        self._apply_ts_reports(all_paths=all_paths, ts_roots=ts_roots, reports=reports, cache=cache)

    def _reuse_ts_snapshot(
        self,
        *,
        all_paths: frozenset[str],
        ts_roots: frozenset[str],
        cached: _TypeScriptSnapshotCache | None,
    ) -> bool:
        if (
            cached is None
            or cached.root != self.snapshot.root
            or cached.all_paths != all_paths
            or not all(root in cached.visited_oids for root in ts_roots if root in all_paths)
            or not all(self.snapshot.oid(path) == oid for path, oid in cached.visited_oids.items())
        ):
            return False
        for path, deps in cached.graph.items():
            self.graph[path] = set(deps)
        self.errors.update(cached.errors)
        return True

    def _ts_request_payload(
        self,
        *,
        all_paths: frozenset[str],
        ts_roots: frozenset[str],
        ts_blobs: Mapping[_TsBlobKey, _ParsedTypeScriptModule],
    ) -> _TsRequestPayload:
        sources: dict[str, str] = {}
        cached: dict[str, _TsCachedEntryPayload] = {}
        for path in sorted(all_paths):
            entry = ts_blobs.get(_TsBlobKey(path, self.snapshot.oid(path)))
            if entry is not None:
                cached[path] = {
                    "error": entry.error,
                    "references": list(entry.references),
                    "commonJsReferences": list(entry.common_js_references),
                }
            else:
                sources[path] = self.snapshot.modules[path]
        return {
            "paths": sorted(all_paths),
            "sources": sources,
            "cached": cached,
            "roots": sorted(root for root in ts_roots if root in all_paths),
        }

    def _apply_ts_reports(
        self,
        *,
        all_paths: frozenset[str],
        ts_roots: frozenset[str],
        reports: Mapping[str, _ModuleReport],
        cache: DependencyCache,
    ) -> None:
        required_roots = {root for root in ts_roots if root in all_paths}
        if not required_roots.issubset(reports) or not set(reports).issubset(all_paths):
            msg = "TypeScript frontend returned invalid module ownership map"
            raise ValueError(msg)
        visited_oids: dict[str, str] = {}
        visited_graph: dict[str, frozenset[str]] = {}
        visited_errors: dict[str, str] = {}
        staged_blobs: dict[_TsBlobKey, _ParsedTypeScriptModule] = {}
        for path, report in reports.items():
            oid = self.snapshot.oid(path)
            visited_oids[path] = oid
            staged_blobs[_TsBlobKey(path, oid)] = _ParsedTypeScriptModule(
                error=report.error,
                references=tuple(reference.specifier for reference in report.imports),
                common_js_references=tuple(report.common_js_references),
            )
            visited_graph[path] = self._typescript_dependencies(path, report, visited_errors)
        for deps in visited_graph.values():
            if any(PurePosixPath(dep).suffix != ".json" and dep not in reports for dep in deps):
                msg = "TypeScript frontend returned invalid module ownership map"
                raise ValueError(msg)
        cache.ts_blobs.update(staged_blobs)
        for path, deps in visited_graph.items():
            self.graph[path] = set(deps)
        self.errors.update(visited_errors)
        cache.ts_snapshot = _TypeScriptSnapshotCache(
            root=self.snapshot.root,
            all_paths=all_paths,
            visited_oids=visited_oids,
            graph=visited_graph,
            errors=visited_errors,
        )

    def _typescript_dependencies(self, path: str, report: _ModuleReport, errors: dict[str, str]) -> frozenset[str]:
        if report.error is not None:
            errors[path] = report.error
            return frozenset()
        dependencies: set[str] = set()
        for reference in report.imports:
            if not reference.specifier.startswith("."):
                continue
            if reference.resolved is None:
                errors[path] = f"missing immutable TypeScript import: {path} {reference.specifier}"
                continue
            if PurePosixPath(reference.resolved).suffix == ".json":
                dependencies.add(reference.resolved)
                continue
            if reference.resolved not in self.snapshot.modules:
                msg = "TypeScript frontend returned escaping or missing module"
                raise ValueError(msg)
            dependencies.add(reference.resolved)
        return frozenset(dependencies)


def _relative_name(name: str, level: int, package: str) -> str | None:
    if not level:
        return name
    pieces = package.split(".")
    if level > len(pieces):
        return None
    prefix = ".".join(pieces[: len(pieces) - level + 1])
    return ".".join(part for part in (prefix, name) if part)


def _to_raw_import(node: ast.Import | ast.ImportFrom) -> _RawImport:
    if isinstance(node, ast.Import):
        return _PlainImport(names=tuple(alias.name for alias in node.names))
    return _FromImport(
        module=node.module,
        level=node.level,
        names=tuple(_ImportAlias(alias.name, alias.asname) for alias in node.names),
    )


def _parse_python_source(source: str) -> _ParsedPythonModule:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _SYNTAX_ERROR_MODULE
    needs_bindings = (not source.isascii()) or any(keyword in source for keyword in _BINDING_KEYWORDS)
    if not needs_bindings:
        collected = _collect_statement_imports(tree.body)
        registry = _NO_REGISTRY if collected.has_def_or_class else _registry_scan(tree, bindings=None)
        return _ParsedPythonModule(
            syntax_error=False,
            imports=collected.imports,
            dynamic_names=frozenset(),
            registry=registry,
        )
    facts = _bindings(tree)
    collector = _PythonImports(facts)
    collector.visit(tree)
    has_top_def = any(isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for stmt in tree.body)
    registry = _NO_REGISTRY if has_top_def else _registry_scan(tree, bindings=facts.proven)
    return _ParsedPythonModule(
        syntax_error=False,
        imports=tuple(_to_raw_import(node) for node in collector.imports),
        dynamic_names=frozenset(collector.dynamic_names),
        registry=registry,
    )


def _collect_statement_imports(body: Sequence[ast.stmt]) -> _StatementImports:
    imports: list[_RawImport] = []
    has_def_or_class = False
    stack: list[Sequence[ast.stmt]] = [body]
    while stack:
        for stmt in stack.pop():
            match stmt:
                case ast.Import() | ast.ImportFrom():
                    imports.append(_to_raw_import(stmt))
                case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                    has_def_or_class = True
                    stack.append(stmt.body)
                case _:
                    _enqueue_child_statements(stmt, stack)
    return _StatementImports(imports=tuple(imports), has_def_or_class=has_def_or_class)


def _enqueue_child_statements(stmt: ast.stmt, stack: list[Sequence[ast.stmt]]) -> None:
    match stmt:
        case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
            if stmt.orelse:
                stack.append(stmt.orelse)
            stack.append(stmt.body)
        case ast.With() | ast.AsyncWith():
            stack.append(stmt.body)
        case ast.Try() | ast.TryStar():
            if stmt.finalbody:
                stack.append(stmt.finalbody)
            if stmt.orelse:
                stack.append(stmt.orelse)
            stack.extend(handler.body for handler in reversed(stmt.handlers))
            stack.append(stmt.body)
        case ast.Match():
            stack.extend(case.body for case in reversed(stmt.cases))
        case _:
            pass


class _PythonImports(ast.NodeVisitor):
    def __init__(self, facts: _ImportFacts) -> None:
        self.bindings = facts.proven
        self.shadowed = facts.shadowed
        self.mutated_attributes = facts.mutated_attributes
        self.imports: list[ast.Import | ast.ImportFrom] = []
        self.dynamic_names: set[str] = set()

    @override
    def visit_If(self, node: ast.If) -> None:
        guard = self._target(node.test)
        if guard == "typing.TYPE_CHECKING":
            for child in node.orelse:
                self.visit(child)
        else:
            self.generic_visit(node)

    @override
    def visit_Import(self, node: ast.Import) -> None:
        self.imports.append(node)

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.imports.append(node)

    @override
    def visit_Call(self, node: ast.Call) -> None:
        name = self._dynamic_name(node)
        if name is not None:
            self.dynamic_names.add(name)
        self.generic_visit(node)

    def _dynamic_name(self, node: ast.Call) -> str | None:
        if not node.args:
            return None
        builtin = isinstance(node.func, ast.Name) and node.func.id == "__import__" and "__import__" not in self.shadowed
        if (
            (self._target(node.func) != "importlib.import_module" and not builtin)
            or (name := _literal(node.args[0])) is None
            or (
                builtin
                and any(
                    keyword.arg == "level"
                    and not (isinstance(keyword.value, ast.Constant) and keyword.value.value == 0)
                    for keyword in node.keywords
                )
            )
        ):
            return None
        package = _package_argument(node) if not builtin else None
        level = len(name) - len(name.lstrip("."))
        if level and package is None:
            return None
        return _relative_name(name.lstrip("."), level, package or "") if level else name

    def _target(self, node: ast.AST) -> str | None:
        match node:
            case ast.Name():
                return self.bindings.get(node.id)
            case ast.Attribute() if isinstance(node.value, ast.Name):
                if node.attr in self.mutated_attributes.get(node.value.id, frozenset()):
                    return None
                target = self.bindings.get(node.value.id)
                return target + "." + node.attr if target is not None else None
            case _:
                pass
        return None


def _literal(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _package_argument(node: ast.Call) -> str | None:
    for keyword in node.keywords:
        if keyword.arg == "package":
            return _literal(keyword.value)
    return _literal(node.args[1]) if len(node.args) > 1 else None


def _bindings(tree: ast.Module) -> _ImportFacts:
    bindings: dict[str, str] = {}
    counts: dict[str, int] = {}
    overwritten: set[str] = set()
    mutated_attributes: dict[str, set[str]] = {}
    body_nodes = frozenset(tree.body)
    for node in ast.walk(tree):
        match node:
            case (
                ast.Name(id=name, ctx=ast.Store() | ast.Del())
                | ast.arg(arg=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
            ):
                overwritten.add(name)
            case ast.Attribute(value=ast.Name(id=owner), attr=attribute, ctx=ast.Store() | ast.Del()):
                mutated_attributes.setdefault(owner, set()).add(attribute)
            case ast.Import() | ast.ImportFrom():
                targets = _import_bindings(node)
                for name in targets:
                    counts[name] = counts.get(name, 0) + 1
                if node in body_nodes:
                    bindings.update(targets)
            case _:
                pass
    proven = {name: target for name, target in bindings.items() if counts[name] == 1 and name not in overwritten}
    return _ImportFacts(
        proven,
        frozenset(overwritten | set(counts)),
        {owner: frozenset(attributes) for owner, attributes in mutated_attributes.items()},
    )


def _import_bindings(node: ast.Import | ast.ImportFrom) -> dict[str, str]:
    if isinstance(node, ast.Import):
        return {
            alias.asname or alias.name.split(".")[0]: alias.name if alias.asname else alias.name.split(".")[0]
            for alias in node.names
        }
    return {alias.asname or alias.name: (node.module or "") + "." + alias.name for alias in node.names}


def _registry_scan(tree: ast.Module, *, bindings: Mapping[str, str] | None) -> _RegistryFacts:
    dict_id_names: set[str] = set()
    non_id_attr_names: set[str] = set()
    for node in ast.walk(tree):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                return _NO_REGISTRY
            case ast.Call() if not (
                bindings is not None
                and isinstance(node.func, ast.Name)
                and bindings.get(node.func.id) == "types.MappingProxyType"
            ):
                return _NO_REGISTRY
            case ast.Dict():
                for key in node.keys:
                    if isinstance(key, ast.Attribute) and key.attr == "id" and isinstance(key.value, ast.Name):
                        dict_id_names.add(key.value.id)
            case ast.Attribute(value=ast.Name(id=owner), attr=attribute) if attribute != "id":
                non_id_attr_names.add(owner)
            case _:
                pass
    return _RegistryFacts(
        ok=True,
        dict_id_names=frozenset(dict_id_names),
        non_id_attr_names=frozenset(non_id_attr_names),
    )


def _is_data_registry(parsed: _ParsedPythonModule, leaves: frozenset[str]) -> bool:
    if not parsed.registry.ok:
        return False
    rule_names = _registry_names(parsed.imports, leaves)
    return (
        bool(rule_names)
        and rule_names.isdisjoint(parsed.registry.non_id_attr_names)
        and not rule_names.isdisjoint(parsed.registry.dict_id_names)
    )


def _registry_names(imports: Sequence[_RawImport], leaves: AbstractSet[str]) -> set[str]:
    rule_names: set[str] = set()
    for imported in imports:
        if isinstance(imported, _FromImport) and (imported.module or "").rsplit(".", 1)[-1] in leaves:
            rule_names.update(alias.asname or alias.name for alias in imported.names)
    return rule_names
