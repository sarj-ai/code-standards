from __future__ import annotations

import ast
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass
from fnmatch import fnmatch
from functools import cached_property
from http import HTTPMethod
from importlib.util import resolve_name
from keyword import iskeyword
import os
from pathlib import Path
import re
import sys
import tomllib
from types import MappingProxyType
from typing import TYPE_CHECKING, Self, TypeGuard, final

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from sarj_python_lint._prepared_sources import NeedsSerialSourceError
from sarj_python_lint._source import read_python_source, symbol_prefilter_source
from sarj_python_lint.rules._ast_index import NodeIndex, import_statements, walk as walk_ast
from sarj_python_lint.rules._first_party import distribution_root, has_distribution_marker
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._literal_domains import LiteralDomainIndex, StringDomain, string_domains
from sarj_python_lint.rules._paths import GeneratedPathFacts, is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

    from sarj_python_lint.rules._first_party import FirstPartyFacts
    from sarj_python_lint.rules._literal_domains import DomainDeclaration
    from sarj_python_lint.rules._project_index import SourceUnit


_MAX_FILES = 5_000
_MAX_DIRECTORIES = 3_000
_MAX_BYTES = 500_000
_MAX_TOTAL_BYTES = 25_000_000
_CODING_COOKIE_SCAN_BYTES = 256
_IDENTIFIER = re.compile(r"\w+")
_SKIP = frozenset({"node_modules", "vendor", "vendored", "build", "dist", "__pycache__", "venv"})


@final
class _UnloadedTextType:
    pass


_UNLOADED_TEXT = _UnloadedTextType()


def _no_unit(_path: Path) -> SourceUnit | None:
    return None


@final
class NominalSource:
    def __init__(
        self,
        path: Path,
        text: str | _UnloadedTextType = _UNLOADED_TEXT,
        parsed: ast.Module | None = None,
        unit_lookup: Callable[[Path], SourceUnit | None] | None = None,
    ) -> None:
        self.path = path
        self.parsed = parsed
        self._unit_lookup = unit_lookup
        self._unreadable = False
        self._raw_bytes: bytes | None = None
        if not isinstance(text, _UnloadedTextType):
            self.text = text

    @classmethod
    def lazy(cls, path: Path, *, unit_lookup: Callable[[Path], SourceUnit | None] | None = None) -> Self:
        return cls(path, _UNLOADED_TEXT, unit_lookup=unit_lookup)

    @cached_property
    def text(self) -> str:
        self._raw_bytes = None
        if (unit := self._project_unit()) is not None:
            loaded = unit.source
            if unit.source_unreadable:
                self._unreadable = True
                return ""
            return loaded
        try:
            return read_python_source(self.path)
        except OSError, UnicodeError, SyntaxError:
            self._unreadable = True
            return ""

    def loaded_text_if_present(self) -> str | None:
        loaded = vars(self).get("text")
        return loaded if isinstance(loaded, str) else None

    def raw_bytes_if_unloaded(self) -> bytes | None:
        if self.loaded_text_if_present() is not None:
            return None
        if (unit := self._project_unit()) is not None:
            return unit.raw_bytes_if_unloaded()
        if self._raw_bytes is None:
            try:
                raw = self.path.read_bytes()
            except OSError:
                return None
            if raw and not raw.isascii():
                raw = symbol_prefilter_source(raw.decode("utf-8", errors="ignore")).encode("utf-8")
            self._raw_bytes = raw
        return self._raw_bytes

    def is_readable(self) -> bool:
        return bool(self.text) or not self._unreadable

    def raw_contains_any(self, tokens: tuple[str, ...]) -> bool:
        if not tokens:
            return False
        if (loaded := self.loaded_text_if_present()) is not None:
            text = loaded if loaded.isascii() else symbol_prefilter_source(loaded)
            return any(token in text for token in tokens)
        if (unit := self._project_unit()) is not None:
            return ProjectIndexSet.unit_may_contain_any(unit, tokens)
        if (raw := self.raw_bytes_if_unloaded()) is None:
            return False
        return any(token.encode("utf-8") in raw for token in tokens)

    def raw_contains_all(self, tokens: tuple[str, ...]) -> bool:
        if not tokens:
            return True
        if (loaded := self.loaded_text_if_present()) is not None:
            text = loaded if loaded.isascii() else symbol_prefilter_source(loaded)
            return all(token in text for token in tokens)
        if (unit := self._project_unit()) is not None:
            return ProjectIndexSet.unit_may_contain_all(unit, tokens)
        if (raw := self.raw_bytes_if_unloaded()) is None:
            return False
        return all(token.encode("utf-8") in raw for token in tokens)

    def may_name(self, letters: str) -> bool:
        if not letters or self.raw_bytes_if_unloaded() is not None or not self.text.isascii():
            return True
        return letters in self._identifiers

    @cached_property
    def _identifiers(self) -> frozenset[str]:
        return frozenset(map(sys.intern, _IDENTIFIER.findall(self.text.lower().replace("_", ""))))

    def raw_matches_regex(self, bytes_pattern: re.Pattern[bytes] | None, text_pattern: re.Pattern[str]) -> bool:
        if (raw := self.raw_bytes_if_unloaded()) is None:
            text = self.text if self.text.isascii() else symbol_prefilter_source(self.text)
            return text_pattern.search(text) is not None
        if bytes_pattern is not None:
            return bytes_pattern.search(raw) is not None
        return text_pattern.search(raw.decode("utf-8", errors="ignore")) is not None

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        if not isinstance(other, NominalSource):
            return NotImplemented
        return self.path == other.path and self.text == other.text

    def __hash__(self) -> int:
        return hash((self.path, self.text))

    def __repr__(self) -> str:
        return f"NominalSource(path={self.path!r})"

    @cached_property
    def constructor_names(self) -> frozenset[str]:
        if "NewType" not in self.text or (tree := self._parse_tree()) is None:
            return frozenset()
        return nominal_constructor_names(tree)

    @cached_property
    def closed_string_domains(self) -> tuple[StringDomain, ...]:
        if not ("Literal" in self.text or ("enum" in self.text and "Enum" in self.text)):
            return ()
        tree = self.tree
        if tree is None:
            return ()
        imports = ImportIndex.from_tree(tree, module_scope_only=True)
        domains = string_domains(tree, imports, self.path)
        if not domains:
            return ()
        stable = _without_namespace_writes(imports, walk_ast(tree))
        return domains if stable.bindings == imports.bindings else string_domains(tree, stable, self.path)

    @cached_property
    def node_index(self) -> NodeIndex | None:
        tree = self.tree
        if tree is None:
            return None
        shared = NodeIndex.shared(tree)
        return shared if shared is not None else NodeIndex(tree)

    @cached_property
    def tree(self) -> ast.Module | None:
        tree = self._parse_tree()
        if tree is None or any(
            isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names)
            for node in import_statements(tree)
        ):
            return None
        return tree

    def _parse_tree(self) -> ast.Module | None:
        if self.parsed is not None:
            return self.parsed
        if (unit := self._project_unit()) is not None and unit.source == self.text:
            return unit.tree
        try:
            return ast.parse(self.text, filename=str(self.path))
        except SyntaxError:
            return None

    def _project_unit(self) -> SourceUnit | None:
        if self._unit_lookup is None:
            return None
        with suppress(NeedsSerialSourceError):
            return self._unit_lookup(self.path)
        return None

    @cached_property
    def imports(self) -> ImportIndex:
        tree = self.tree
        node_index = self.node_index
        if tree is None or node_index is None:
            return ImportIndex(MappingProxyType({}), frozenset())
        return _without_namespace_writes(ImportIndex.from_tree(tree), node_index.query((ast.Attribute,)))


def _without_namespace_writes(imports: ImportIndex, nodes: Iterable[ast.AST]) -> ImportIndex:
    mutated = {
        ast.unparse(node).partition(".")[0]
        for node in nodes
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del))
    }
    return ImportIndex(
        MappingProxyType({name: target for name, target in imports.bindings.items() if name not in mutated}),
        imports.shadowed_names | mutated,
    )


def nominal_constructor_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for statement in tree.body:
        if (declaration := nominal_factory_call(statement)) is not None:
            target, _, _ = declaration
            names.add(target.id)
    return frozenset(names)


def nominal_factory_call(statement: ast.AST) -> tuple[ast.Name, ast.expr, ast.expr] | None:
    match statement:
        case ast.Assign(
            targets=[ast.Name(id=name) as target],
            value=ast.Call(func=factory, args=[ast.Constant(value=title), carrier], keywords=[]),
        ) if title == name:
            return target, factory, carrier
        case _:
            return None


def _unique_source(candidates: Iterable[NominalSource | None]) -> NominalSource | None:
    source = None
    for candidate in candidates:
        if candidate is None:
            continue
        if source is not None:
            return None
        source = candidate
    return source


@final
class _DistributionSources:
    def __init__(
        self, entries: list[tuple[str, NominalSource]], generated_paths: GeneratedPathFacts, *, include_generated: bool
    ) -> None:
        self._entries = entries
        self._generated_paths = generated_paths
        self._include_generated = include_generated
        self._modules: dict[str, list[NominalSource]] = defaultdict(list)
        self._resolved: dict[str, NominalSource | None] = {}
        self._valid_declarations: dict[Path, bool] = {}
        for module, source in entries:
            self._modules[module].append(source)

    @cached_property
    def nominal_modules(self) -> frozenset[str]:
        return frozenset(module for module, source in self._entries if source.raw_contains_any(("NewType",)))

    @cached_property
    def paths(self) -> dict[Path, str]:
        return {source.path: module for module, source in self._entries}

    def module_names(self) -> Iterable[str]:
        return self._modules.keys()

    def get(self, module: str) -> NominalSource | None:
        if module not in self._resolved:
            self._resolved[module] = _unique_source(
                source for source in self._modules.get(module, ()) if self.is_valid_declaration(source)
            )
        return self._resolved[module]

    @cached_property
    def sources(self) -> dict[str, NominalSource]:
        return {module: source for module, source in self._entries if self.get(module) is source}

    @cached_property
    def declaration_sources(self) -> tuple[NominalSource, ...]:
        return tuple(source for _, source in self._entries if self.is_valid_declaration(source))

    def iter_candidate_entries(self) -> Sequence[tuple[str, NominalSource]]:
        return self._entries

    def is_valid_declaration(self, source: NominalSource) -> bool:
        if (cached := self._valid_declarations.get(source.path)) is not None:
            return cached
        if source.loaded_text_if_present() is None:
            raw = source.raw_bytes_if_unloaded()
            if raw is not None and raw.isascii() and b"coding" not in raw[:_CODING_COOKIE_SCAN_BYTES]:
                if self._include_generated:
                    self._valid_declarations[source.path] = True
                    return True
                if (verdict := self._generated_paths.is_generated_from_raw(source.path, raw)) is not None:
                    result = not verdict
                    self._valid_declarations[source.path] = result
                    return result
        result = source.is_readable() and (
            self._include_generated or not self._generated_paths.is_generated(source.path, source.text)
        )
        self._valid_declarations[source.path] = result
        return result

    @cached_property
    def literal_domains(self) -> LiteralDomainIndex:
        return LiteralDomainIndex.build(
            {
                module: source
                for module, source in self._entries
                if (source.raw_contains_any(("Literal",)) or source.raw_contains_all(("enum", "Enum")))
                and self.get(module) is source
            }
        )

    def literal_domains_for_members(
        self,
        member_sets: frozenset[frozenset[str]],
        *,
        include_tests: bool = True,
    ) -> LiteralDomainIndex:
        if "literal_domains" in vars(self) or (token_groups := _member_token_groups(member_sets)) is None:
            return self.literal_domains
        matching: dict[str, NominalSource] = {}
        for module, source in self._entries:
            if not _source_matches_literal_tokens(source, token_groups, include_tests=include_tests):
                continue
            if self.get(module) is source:
                matching[module] = source
        return LiteralDomainIndex.build(matching)


def _member_token_groups(member_sets: frozenset[frozenset[str]]) -> tuple[tuple[str, ...], ...] | None:
    if not member_sets:
        return None
    token_groups: list[tuple[str, ...]] = []
    for members in member_sets:
        if any(
            not value.isascii() or not value.isprintable() or "\\" in value or "'" in value or '"' in value
            for value in members
        ):
            return None
        tokens = tuple(sorted((value for value in members if value), key=len, reverse=True))
        if not tokens:
            return None
        token_groups.append(tokens)
    return tuple(token_groups)


def _source_matches_literal_tokens(
    source: NominalSource,
    token_groups: Sequence[tuple[str, ...]],
    *,
    include_tests: bool,
) -> bool:
    if (not include_tests and is_test_path(source.path)) or not (
        source.raw_contains_any(("Literal",)) or source.raw_contains_all(("enum", "Enum"))
    ):
        return False
    return any(source.raw_contains_all(tokens) for tokens in token_groups)


@final
class NominalScope:
    def __init__(self, distributions: tuple[_DistributionSources, ...]) -> None:
        self._distributions = distributions
        self._resolved: dict[str, NominalSource | None] = {}

    def get(self, module: str) -> NominalSource | None:
        if module not in self._resolved:
            self._resolved[module] = _unique_source(distribution.get(module) for distribution in self._distributions)
        return self._resolved[module]

    def modules_with_prefix(self, prefix: str) -> tuple[str, ...]:
        dotted = f"{prefix}."
        found: list[str] = []
        seen: set[str] = set()
        for distribution in self._distributions:
            for module in distribution.module_names():
                if (module == prefix or module.startswith(dotted)) and module not in seen:
                    seen.add(module)
                    found.append(module)
        return tuple(found)

    def iter_entries(self) -> Iterable[tuple[str, NominalSource, _DistributionSources]]:
        for distribution in self._distributions:
            for module, source in distribution.iter_candidate_entries():
                yield module, source, distribution

    def module_for(self, path: Path) -> str | None:
        for distribution in self._distributions:
            if (module := distribution.paths.get(path)) is None:
                continue
            source = self.get(module)
            if source is not None and source.path == path:
                return module
        return None

    @cached_property
    def constructor_names(self) -> frozenset[str]:
        modules = {module for distribution in self._distributions for module in distribution.nominal_modules}
        return frozenset(
            name for module in modules if (source := self.get(module)) is not None for name in source.constructor_names
        )

    @cached_property
    def sources(self) -> dict[str, NominalSource]:
        return {
            module: source
            for distribution in self._distributions
            for module, source in distribution.sources.items()
            if self.get(module) is source
        }

    @cached_property
    def declaration_sources(self) -> dict[Path, NominalSource]:
        return {
            source.path: source for distribution in self._distributions for source in distribution.declaration_sources
        }


@dataclass(frozen=True, slots=True)
class _Workspace:
    root: Path
    members: tuple[str, ...]
    excludes: tuple[str, ...]

    def contains(self, path: Path) -> bool:
        if path == self.root:
            return True
        if not path.is_relative_to(self.root):
            return False
        relative = path.relative_to(self.root)
        return any(relative.full_match(pattern) for pattern in self.members) and not any(
            relative.full_match(pattern) for pattern in self.excludes
        )


@dataclass(frozen=True, slots=True)
class _Distribution:
    root: Path
    name: str | None
    dependencies: frozenset[str]
    workspace: _Workspace | None
    unconditional_dependencies: frozenset[str] = frozenset()
    declared_dependencies: frozenset[str] | None = None


@final
class NominalProjectFacts:
    def __init__(self, generated_paths: GeneratedPathFacts | None = None) -> None:
        self._generated_paths = generated_paths if generated_paths is not None else GeneratedPathFacts()
        self._distributions: dict[Path, tuple[_Distribution, ...]] = {}
        self._entries: dict[Path, list[tuple[str, NominalSource]]] = {}
        self._sources: dict[tuple[Path, bool], _DistributionSources] = {}
        self._scopes: dict[tuple[Path, bool], NominalScope] = {}
        self._directory_scopes: dict[tuple[Path, bool], NominalScope] = {}
        self._manifests: dict[Path, _Distribution | None] = {}
        self._runtime_edges: dict[Path, dict[Path, tuple[Path, ...]]] = {}
        self._reachable: dict[tuple[Path, Path], frozenset[Path]] = {}
        self._literal_dependency_domains: dict[Path, LiteralDomainIndex | None] = {}
        self._closures: dict[Path, frozenset[str] | None] = {}
        self._complete_manifests: dict[Path, bool] = {}
        self._unrelated: dict[Path, dict[Path, bool]] = {}

    def literal_domains(self, owner: Path, *, project: ProjectIndexSet | None = None) -> LiteralDomainIndex:
        return self._distribution_sources(owner, project, include_generated=False).literal_domains

    def literal_domains_for_members(
        self,
        owner: Path,
        member_sets: frozenset[frozenset[str]],
        *,
        include_tests: bool = True,
        unit_lookup: Callable[[Path], SourceUnit | None] = _no_unit,
    ) -> LiteralDomainIndex:
        return self._distribution_sources_with_lookup(
            owner, unit_lookup, include_generated=False
        ).literal_domains_for_members(member_sets, include_tests=include_tests)

    def literal_dependency_domains(
        self, owner: Path, root: Path, *, project: ProjectIndexSet | None = None
    ) -> LiteralDomainIndex | None:
        if owner not in self._literal_dependency_domains:
            self._literal_dependency_domains[owner] = self._dependency_domains(owner, root, project)
        return self._literal_dependency_domains[owner]

    def literal_dependency_domains_for_members(
        self,
        owner: Path,
        root: Path,
        member_sets: frozenset[frozenset[str]],
        *,
        include_tests: bool = True,
        unit_lookup: Callable[[Path], SourceUnit | None] = _no_unit,
    ) -> LiteralDomainIndex | None:
        if (cached := self._literal_dependency_domains.get(owner)) is not None or (
            owner in self._literal_dependency_domains
        ):
            return cached
        return self._dependency_domains_for_members(
            owner, root, member_sets, include_tests=include_tests, unit_lookup=unit_lookup
        )

    def snapshot_literal_dependencies(
        self, paths: Iterable[Path], first_party: FirstPartyFacts, *, project: ProjectIndexSet | None
    ) -> dict[Path, LiteralDomainIndex | None]:
        for path in paths:
            owner = distribution_root(path, facts=first_party)
            root = first_party.project_root(path)
            if owner is not None and root is not None:
                self.literal_dependency_domains(owner, root, project=project)
        return self._literal_dependency_domains.copy()

    def restore_literal_dependencies(self, snapshot: dict[Path, LiteralDomainIndex | None]) -> None:
        self._literal_dependency_domains.update(snapshot)

    def _dependency_domains(
        self, owner: Path, root: Path, project: ProjectIndexSet | None
    ) -> LiteralDomainIndex | None:
        own = self._manifest(owner)
        if own is None or not own.unconditional_dependencies:
            return None
        root = self._workspace_root(owner, root)
        reachable = self._reachable_dependencies(owner, root)
        dependencies = tuple(
            self._distribution_sources(path, project, include_generated=False)
            for path in sorted(reachable)
            if owner not in self._reachable_dependencies(path, root)
        )
        if not dependencies:
            return None
        own_sources = self._distribution_sources(owner, project, include_generated=False)
        scope = NominalScope((own_sources, *dependencies))
        indexes = [dependency.literal_domains for dependency in dependencies]
        return LiteralDomainIndex(
            _importable_domains(scope, (index.aliases for index in indexes)),
            _importable_domains(scope, (index.enums for index in indexes)),
            _summed_counts(index.inline for index in indexes),
            _importable_domains(scope, (index.fields for index in indexes)),
        )

    def _dependency_domains_for_members(
        self,
        owner: Path,
        root: Path,
        member_sets: frozenset[frozenset[str]],
        *,
        include_tests: bool,
        unit_lookup: Callable[[Path], SourceUnit | None],
    ) -> LiteralDomainIndex | None:
        own = self._manifest(owner)
        if own is None or not own.unconditional_dependencies:
            return None
        root = self._workspace_root(owner, root)
        reachable = self._reachable_dependencies(owner, root)
        dependencies = tuple(
            self._distribution_sources_with_lookup(path, unit_lookup, include_generated=False)
            for path in sorted(reachable)
            if owner not in self._reachable_dependencies(path, root)
        )
        if not dependencies:
            return None
        scope = NominalScope(
            (self._distribution_sources_with_lookup(owner, unit_lookup, include_generated=False), *dependencies)
        )
        indexes = [
            dependency.literal_domains_for_members(member_sets, include_tests=include_tests)
            for dependency in dependencies
        ]
        return LiteralDomainIndex(
            _importable_domains(scope, (index.aliases for index in indexes)),
            _importable_domains(scope, (index.enums for index in indexes)),
            _summed_counts(index.inline for index in indexes),
            _importable_domains(scope, (index.fields for index in indexes)),
        )

    def _manifest(self, root: Path) -> _Distribution | None:
        if root not in self._manifests:
            self._manifests[root] = _distribution(root / "pyproject.toml")
        return self._manifests[root]

    def _workspace_root(self, owner: Path, root: Path) -> Path:
        git_root = (root / ".git").exists()
        for parent in (owner, *owner.parents):
            manifest = self._manifest(parent)
            if manifest is not None and manifest.workspace is not None and manifest.workspace.contains(owner):
                return parent
            if git_root and parent == root:
                break
        return root

    def _reachable_dependencies(self, owner: Path, root: Path) -> frozenset[Path]:
        key = (root, owner)
        if key not in self._reachable:
            edges = self._runtime_graph(root)
            visited = {owner}
            pending = list(edges.get(owner, ()))
            while pending:
                dependency = pending.pop()
                if dependency not in visited:
                    visited.add(dependency)
                    pending.extend(edges.get(dependency, ()))
            self._reachable[key] = frozenset(visited - {owner})
        return self._reachable[key]

    def _runtime_graph(self, root: Path) -> Mapping[Path, tuple[Path, ...]]:
        if root not in self._runtime_edges:
            distributions = self._repository_distributions(root)
            self._runtime_edges[root] = {
                distribution.root: tuple(
                    dependency.root
                    for dependency in _dependencies(
                        _workspace_distributions(distributions, distribution.root),
                        distribution.unconditional_dependencies,
                    )
                )
                for distribution in distributions
                if distribution.unconditional_dependencies
            }
        return self._runtime_edges[root]

    def sources(
        self,
        path: Path,
        first_party: FirstPartyFacts,
        *,
        include_generated: bool = False,
        project: ProjectIndexSet | None = None,
    ) -> dict[str, NominalSource]:
        return self.scope(path, first_party, include_generated=include_generated, project=project).sources

    def scope(
        self,
        path: Path,
        first_party: FirstPartyFacts,
        *,
        include_generated: bool = False,
        project: ProjectIndexSet | None = None,
    ) -> NominalScope:
        try:
            path = path.resolve()
        except OSError:
            return NominalScope(())
        key = (path.parent, include_generated)
        if key not in self._directory_scopes:
            self._directory_scopes[key] = self._scope(
                path, first_party, include_generated=include_generated, project=project
            )
        return self._directory_scopes[key]

    def _scope(
        self, path: Path, first_party: FirstPartyFacts, *, include_generated: bool, project: ProjectIndexSet | None
    ) -> NominalScope:
        owner = distribution_root(path, facts=first_party)
        root = first_party.project_root(path)
        if owner is None or root is None:
            return NominalScope(())
        key = (owner, include_generated)
        if key in self._scopes:
            return self._scopes[key]
        distributions = self._accessible_distributions(owner, root)
        scope = NominalScope(
            tuple(
                self._distribution_sources(distribution.root, project, include_generated=include_generated)
                for distribution in distributions
            )
        )
        self._scopes[key] = scope
        return scope

    def owns_source(self, path: Path, source: Path, first_party: FirstPartyFacts) -> bool:
        if (root := first_party.project_root(path)) is None:
            return False
        owner = self._package_root(path, root, first_party)
        target = self._package_root(source, root, first_party)
        if owner is None or target is None:
            return False
        return any(distribution.root == target for distribution in self._accessible_distributions(owner, root))

    def proves_unlinked(self, left: Path, right: Path, first_party: FirstPartyFacts, project: ProjectIndexSet) -> bool:
        return self.proves_unrelated(left, right, first_party, project) and self.proves_unrelated(
            right, left, first_party, project
        )

    def proves_unrelated(
        self, path: Path, source: Path, first_party: FirstPartyFacts, project: ProjectIndexSet
    ) -> bool:
        if (root := first_party.project_root(path)) is None:
            return False
        owner = self._package_root(path, root, first_party)
        target = self._package_root(source, root, first_party)
        if owner is None or target is None or owner == target:
            return False
        judged = self._unrelated.setdefault(owner, {})
        if target not in judged:
            owned = self._first_party_closure(owner, root)
            targeted = self._first_party_closure(target, root)
            judged[target] = (
                owned is not None
                and targeted is not None
                and owned.isdisjoint(targeted)
                and self._has_complete_manifests(root)
                and not self._imports_package(owner, target, root, project=project, first_party=first_party)
            )
        return judged[target]

    def _package_root(self, path: Path, root: Path, first_party: FirstPartyFacts) -> Path | None:
        found = distribution_root(path, facts=first_party)
        while (
            found is not None
            and found != root
            and _is_unnamed(self._manifest(found))
            and not _has_setuptools_manifest(found)
        ):
            found = distribution_root(found, facts=first_party)
        return found

    def _has_complete_manifests(self, root: Path) -> bool:
        if root not in self._complete_manifests:
            self._complete_manifests[root] = all(
                (distribution := self._manifest(manifest.parent)) is not None
                and (distribution.name is not None or distribution.declared_dependencies is not None)
                for manifest in _files(root, "pyproject.toml")
            ) and not any(
                _is_setuptools_manifest(manifest)
                for name in ("setup.py", "setup.cfg")
                for manifest in _files(root, name)
                if _is_unnamed(self._manifest(manifest.parent))
            )
        return self._complete_manifests[root]

    def _imports_package(
        self, owner: Path, target: Path, root: Path, *, project: ProjectIndexSet, first_party: FirstPartyFacts
    ) -> bool:
        packages: dict[Path, Path | None] = {}
        modules: dict[Path, set[str]] = {owner: set(), target: set()}
        owned: list[SourceUnit] = []
        for unit in project.source_units:
            directory = unit.path.parent
            if directory not in packages:
                packages[directory] = self._package_root(unit.path, root, first_party)
            package = packages[directory]
            if package == owner:
                owned.append(unit)
            if package in modules and unit.module is not None:
                modules[package].update(_module_ancestry(unit.module))
        exposed = modules[target] - modules[owner]
        return any(unit.tree is None or not exposed.isdisjoint(_imported_modules(unit, unit.tree)) for unit in owned)

    def _first_party_closure(self, owner: Path, root: Path) -> frozenset[str] | None:
        if owner not in self._closures:
            self._closures[owner] = _declared_closure(self._manifest(owner), self._repository_distributions(root))
        return self._closures[owner]

    def _repository_distributions(self, root: Path) -> tuple[_Distribution, ...]:
        if root not in self._distributions:
            self._distributions[root] = tuple(
                distribution
                for manifest in _files(root, "pyproject.toml")
                if (distribution := self._manifest(manifest.parent)) is not None
            )
        return self._distributions[root]

    def _accessible_distributions(self, owner: Path, root: Path) -> tuple[_Distribution, ...]:
        distributions = self._repository_distributions(root)
        own = next(
            (
                distribution
                for distribution in distributions
                if distribution.root == owner and distribution.name is not None
            ),
            None,
        )
        if own is None:
            return ()
        dependencies = _dependencies(_workspace_distributions(distributions, owner), own.dependencies)
        return tuple(
            distribution for distribution in distributions if distribution == own or distribution in dependencies
        )

    def _distribution_sources(
        self, root: Path, project: ProjectIndexSet | None, *, include_generated: bool
    ) -> _DistributionSources:
        return self._distribution_sources_with_lookup(
            root, _no_unit if project is None else project.unit, include_generated=include_generated
        )

    def _distribution_sources_with_lookup(
        self, root: Path, unit_lookup: Callable[[Path], SourceUnit | None], *, include_generated: bool
    ) -> _DistributionSources:
        key = (root, include_generated)
        if key not in self._sources:
            if root not in self._entries:
                self._entries[root] = _source_entries(root, None if unit_lookup is _no_unit else unit_lookup)
            self._sources[key] = _DistributionSources(
                self._entries[root], self._generated_paths, include_generated=include_generated
            )
        return self._sources[key]


def _is_unnamed(distribution: _Distribution | None) -> bool:
    return distribution is None or distribution.name is None


def _has_setuptools_manifest(directory: Path) -> bool:
    return any(
        manifest.exists() and _is_setuptools_manifest(manifest)
        for manifest in (directory / "setup.py", directory / "setup.cfg")
    )


def _is_setuptools_manifest(manifest: Path) -> bool:
    try:
        text = manifest.read_text(encoding="utf-8")
    except OSError, ValueError:
        return True
    return any(marker in text for marker in ("setuptools", "distutils", "[metadata]"))


def _imported_modules(unit: SourceUnit, tree: ast.Module) -> Iterator[str]:
    module = unit.module or ""
    package = module if unit.path.name == "__init__.py" else module.rpartition(".")[0]
    for statement in import_statements(tree):
        match statement:
            case ast.Import(names=names):
                for alias in names:
                    yield from _module_ancestry(alias.name)
            case ast.ImportFrom(module=imported, names=names, level=level):
                with suppress(ImportError):
                    source = resolve_name("." * level + (imported or ""), package)
                    yield from _module_ancestry(source)
                    yield from (f"{source}.{alias.name}" for alias in names)


def _module_ancestry(module: str) -> Iterator[str]:
    parts = module.split(".")
    return (".".join(parts[:end]) for end in range(1, len(parts) + 1))


def _declared_closure(owner: _Distribution | None, distributions: Iterable[_Distribution]) -> frozenset[str] | None:
    if owner is None or owner.name is None:
        return None
    declared: defaultdict[str, list[_Distribution]] = defaultdict(list)
    for distribution in distributions:
        if distribution.name is not None:
            declared[distribution.name].append(distribution)
    if owner not in declared[owner.name]:
        return None
    visited: set[str] = set()
    pending = [owner.name]
    while pending:
        name = pending.pop()
        if name in visited or name not in declared:
            continue
        visited.add(name)
        for distribution in declared[name]:
            if distribution.declared_dependencies is None:
                return None
            pending.extend(distribution.declared_dependencies)
    return frozenset(visited)


def _summed_counts(counts: Iterable[Mapping[frozenset[str], int]]) -> dict[frozenset[str], int]:
    total: dict[frozenset[str], int] = {}
    for mapping in counts:
        for key, count in mapping.items():
            total[key] = total.get(key, 0) + count
    return total


def _importable_domains(
    scope: NominalScope, indexes: Iterable[Mapping[frozenset[str], list[DomainDeclaration]]]
) -> dict[frozenset[str], list[DomainDeclaration]]:
    domains: defaultdict[frozenset[str], list[DomainDeclaration]] = defaultdict(list)
    for index in indexes:
        for members, declarations in index.items():
            if all(member.upper() in HTTPMethod for member in members):
                continue
            for declaration in declarations:
                if _is_importable(scope, declaration):
                    domains[members].append(declaration)
    return dict(domains)


def _is_importable(scope: NominalScope, declaration: DomainDeclaration) -> bool:
    return (
        not declaration.name.startswith("_")
        and not is_test_path(declaration.path)
        and all(
            part.isidentifier() and not part.startswith("_") and not iskeyword(part)
            for part in declaration.module.split(".")
        )
        and (source := scope.get(declaration.module)) is not None
        and source.path == declaration.path
    )


def _dependencies(distributions: tuple[_Distribution, ...], names: frozenset[str]) -> tuple[_Distribution, ...]:
    by_name: defaultdict[str, list[_Distribution]] = defaultdict(list)
    for distribution in distributions:
        if distribution.name is not None and distribution.name in names:
            by_name[distribution.name].append(distribution)
    return tuple(matches[0] for matches in by_name.values() if len(matches) == 1)


def _workspace_distributions(distributions: tuple[_Distribution, ...], owner: Path) -> tuple[_Distribution, ...]:
    workspaces = [
        distribution.workspace
        for distribution in distributions
        if distribution.workspace is not None and distribution.workspace.contains(owner)
    ]
    if workspaces:
        workspace = max(workspaces, key=lambda scope: len(scope.root.parts))
        distributions = tuple(distribution for distribution in distributions if workspace.contains(distribution.root))
    return distributions


def _distribution(manifest: Path) -> _Distribution | None:
    try:
        if manifest.is_symlink() or manifest.stat().st_size > _MAX_BYTES:
            return None
        document: object = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not _is_mapping(document):
        return None
    workspace = _workspace(manifest.parent, document)
    project = document.get("project")
    if not _is_mapping(project):
        return (
            _Distribution(
                manifest.parent,
                None,
                frozenset(),
                workspace,
                declared_dependencies=_declared_dependencies(document, {}),
            )
            if workspace is not None
            else None
        )
    name = project.get("name")
    dependencies = project.get("dependencies", [])
    if not isinstance(name, str) or not _is_list(dependencies):
        return None
    names: set[str] = set()
    unconditional: set[str] = set()
    for dependency in dependencies:
        if not isinstance(dependency, str):
            continue
        try:
            requirement = Requirement(dependency)
        except InvalidRequirement:
            continue
        normalized = canonicalize_name(requirement.name)
        names.add(normalized)
        if requirement.marker is None and requirement.url is None:
            unconditional.add(normalized)
    return _Distribution(
        manifest.parent,
        canonicalize_name(name),
        frozenset(names),
        workspace,
        frozenset(unconditional),
        _declared_dependencies(document, project),
    )


def _declared_dependencies(
    document: Mapping[object, object], project: Mapping[object, object]
) -> frozenset[str] | None:
    dynamic = project.get("dynamic", [])
    tool = document.get("tool", {})
    if (
        not _is_list(dynamic)
        or not {"dependencies", "optional-dependencies"}.isdisjoint(map(str, dynamic))
        or not _is_mapping(tool)
        or "poetry" in tool
        or any(_is_mapping(table := tool.get(name)) and "dev-dependencies" in table for name in ("uv", "pdm"))
    ):
        return None
    names: set[str] = set()
    for groups in (
        {"runtime": project.get("dependencies", [])},
        project.get("optional-dependencies", {}),
        document.get("dependency-groups", {}),
    ):
        if (declared := _requirement_names(groups)) is None:
            return None
        names.update(declared)
    return frozenset(names)


def _requirement_names(groups: object) -> frozenset[str] | None:
    if not _is_mapping(groups):
        return None
    requirements: list[object] = []
    for group in groups.values():
        if not _is_list(group):
            return None
        requirements.extend(entry for entry in group if not (_is_mapping(entry) and set(entry) == {"include-group"}))
    readable = [requirement for requirement in requirements if isinstance(requirement, str)]
    if len(readable) != len(requirements):
        return None
    with suppress(InvalidRequirement):
        return frozenset(canonicalize_name(Requirement(requirement).name) for requirement in readable)
    return None


def _workspace(
    root: Path,
    document: dict[  # sarj-noqa: SARJ528 -- preserve unchecked TOML children while the cursor validates each nested table.
        object, object
    ],
) -> _Workspace | None:
    value: object = document
    for key in ("tool", "uv", "workspace"):
        if not _is_mapping(value):
            return None
        value = value.get(key)
    if not _is_mapping(value):
        return None
    members = _patterns(value.get("members"))
    excludes = _patterns(value.get("exclude", []))
    if members is None or excludes is None:
        return None
    return _Workspace(root, members, excludes)


def _patterns(value: object) -> tuple[str, ...] | None:
    if not _is_list(value) or any(not isinstance(item, str) for item in value):
        return None
    return tuple(item for item in value if isinstance(item, str))


@dataclass(frozen=True, slots=True)
class _ScannedDir:
    matched: tuple[Path, ...]
    next_dirs: tuple[str, ...]


def _files(root: Path, pattern: str, *, distribution_only: bool = False) -> list[Path]:
    found: list[Path] = []
    has_glob = "*" in pattern or "?" in pattern or "[" in pattern
    exact = None if has_glob else pattern
    suffix = pattern[1:] if pattern.startswith("*") and not any(ch in pattern[1:] for ch in "*?[") else None
    stack: list[tuple[str, bool]] = [(str(root), True)]
    count = 0
    with suppress(OSError):
        while stack:
            if count >= _MAX_DIRECTORIES or len(found) >= _MAX_FILES:
                return []
            directory_str, is_root = stack.pop()
            count += 1
            scanned = _scan_files_in_dir(
                directory_str,
                is_root=is_root,
                pattern=pattern,
                exact=exact,
                suffix=suffix,
                distribution_only=distribution_only,
            )
            found.extend(scanned.matched)
            if len(found) > _MAX_FILES:
                return []
            stack.extend((child_path, False) for child_path in scanned.next_dirs)
        return found
    return []


def _scan_files_in_dir(
    directory_str: str,
    *,
    is_root: bool,
    pattern: str,
    exact: str | None,
    suffix: str | None,
    distribution_only: bool,
) -> _ScannedDir:
    with os.scandir(directory_str) as it:
        entries = list(it)
    if not is_root and any(entry.name == ".git" for entry in entries):
        return _ScannedDir((), ())
    child_dirs: list[os.DirEntry[str]] = []
    matched_files: list[str] = []
    for entry in entries:
        name = entry.name
        if entry.is_dir(follow_symlinks=False):
            if (
                not name.startswith(".")
                and name not in _SKIP
                and (not distribution_only or not has_distribution_marker(Path(entry.path)))
            ):
                child_dirs.append(entry)
        elif _name_matches_pattern(name, pattern, exact, suffix):
            matched_files.append(name)
    matched_files.sort()
    dir_path = Path(directory_str)
    child_dirs.sort(key=lambda e: e.name, reverse=True)
    return _ScannedDir(tuple(dir_path / name for name in matched_files), tuple(child.path for child in child_dirs))


def _name_matches_pattern(name: str, pattern: str, exact: str | None, suffix: str | None) -> bool:
    if exact is not None:
        return name == exact
    if suffix is not None:
        return name.endswith(suffix)
    return fnmatch(name, pattern)


def _source_entries(
    root: Path, unit_lookup: Callable[[Path], SourceUnit | None] | None
) -> list[tuple[str, NominalSource]]:
    sources: list[tuple[str, NominalSource]] = []
    total_bytes = 0
    for path in _files(root, "*.py", distribution_only=True):
        try:
            st = path.lstat()
        except OSError:
            continue
        if path.is_symlink():
            continue
        size = st.st_size
        total_bytes += size
        if total_bytes > _MAX_TOTAL_BYTES:
            return []
        if size > _MAX_BYTES:
            continue
        module = _module_name(root, path)
        if not module:
            continue
        sources.append((module, NominalSource.lazy(path, unit_lookup=unit_lookup)))
    return sources


def _module_name(root: Path, path: Path) -> str | None:
    relative = path.relative_to(root)
    parts = relative.parts[1:] if relative.parts[0] == "src" else relative.parts
    return ".".join(parts[:-1] if parts[-1] == "__init__.py" else (*parts[:-1], path.stem)) or None


def _is_mapping(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)
