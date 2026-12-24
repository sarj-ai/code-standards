from __future__ import annotations

import ast
from collections import Counter, defaultdict, deque
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from functools import cached_property, partial
from itertools import chain
import os
from pathlib import Path
import re
import stat
from types import MappingProxyType
from typing import TYPE_CHECKING, TypeIs, final
from weakref import WeakKeyDictionary, WeakMethod

from sarj_rule_contracts import SourceSnapshot

from sarj_python_lint._collector import retained_allocations
from sarj_python_lint._prepared_sources import CapturedSource, NeedsSerialSourceError
from sarj_python_lint._source import decode_python_source, read_python_source, symbol_prefilter_source
from sarj_python_lint.json_boundary import is_object_mapping
from sarj_python_lint.rules._annotation_semantics import (
    AnnotationSemantics,
    bit_or_members,
    module_rebindings,
    union_members,
)
from sarj_python_lint.rules._ast_index import (
    NodeIndex,
    SharedModule,
    children,
    import_statements,
    index_for,
    nodes,
    parent_map,
    share_module,
    walk as walk_ast,
)
from sarj_python_lint.rules._ast_names import unqualified_name as _tail
from sarj_python_lint.rules._first_party import FirstPartyFacts, project_root
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._paths import GeneratedPathFacts, is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence, Set as AbstractSet
    from typing import Self

    from sarj_python_lint._prepared_sources import PreparedSourceInputs


_SKIP_DIRS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "site-packages",
        "vendor",
        "vendored",
        "venv",
    }
)
_MAX_ROOTS = 8
_MAX_DIRS_PER_ROOT = 3_000
_MAX_FILES_PER_ROOT = 10_000
_MAX_FILE_BYTES = 500_000
_MAX_SOURCE_CHARS_PER_ROOT = 50_000_000
_MAX_VALUE_ORIGIN_STATES = 4_096
_TRANSFERABLE_FACTS = (
    "_escaped_nominal_classes",
    "_runtime_origins",
    "_runtime_namespaces",
    "_runtime_type_provider_namespaces",
    "_local_value_roots",
    "_constructor_consumers",
    "_constructor_operations",
    "_direct_subclasses",
    "_potential_bases",
    "_typed_class_consumers",
    "_mock_specs",
    "_field_consensuses",
)
_NEW_TYPE_MIN_ARGS = 2
_MIN_SHARED_ROLE_TOKENS = 2
_NOMINAL_CARRIERS = frozenset({"UUID", "int", "str"})
_FORMAT_VALIDATORS = frozenset({"AfterValidator", "BeforeValidator", "PlainValidator", "WrapValidator"})
_FIELD_CARRIERS = frozenset({"str", "int", "float"})
_RECORD_BASES = frozenset(
    {"pydantic.BaseModel", "pydantic.main.BaseModel"}
    | {f"{module}.{name}" for module in TYPING_SOURCES for name in ("NamedTuple", "TypedDict")}
)
_DATACLASS_DECORATORS = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_FIELD_PROVIDERS = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_FIELD_BOUNDS = frozenset({"gt", "ge", "lt", "le", "min_length", "max_length", "pattern", "multiple_of"})
_REFINEMENTS = MappingProxyType(
    {
        "PositiveInt": "int",
        "NonNegativeInt": "int",
        "PositiveFloat": "float",
        "NonNegativeFloat": "float",
        "SecretStr": "str",
    }
)
_MIN_FIELD_VOTES = 5
_FIELD_VOTE_RATIO = 2
_FIELD_VOTE_DOMINANCE = 0.8
_FIELD_CONSENSUS_FULL_THRESHOLD = 256
_NOMINAL_USES_FULL_THRESHOLD = 256
_CLASS_VALUE_NODES = (ast.Name, ast.Attribute)
_BUILTIN_TYPE_PROVIDERS = frozenset({"dict", "frozenset", "list", "set", "tuple", "type"})
_GENERIC_TYPE_SOURCES = frozenset({"typing", "typing_extensions", "collections.abc"})
_TYPE_PROVIDER_NAMESPACES = _GENERIC_TYPE_SOURCES | {"collections", "builtins"}
_TYPE_PROVIDER_IMPORT_SEEDS = frozenset({"typing", "typing_extensions", "collections", "abc", "builtins"})
_TYPE_PROVIDER_MODULE_IMPORT_BYTES_RE = re.compile(
    rb"\bimport(?:[ \t]|\\\r?\n)+(?:typing|typing_extensions|collections|builtins)\b"
    rb"|\bfrom[ \t]+collections[ \t]+import[ \t]+[^\n]*\babc\b"
)
_TYPE_HELPER_CALLS = frozenset(
    {
        "TypeVar",
        "TypeVarTuple",
        "ParamSpec",
        "NewType",
        "NamedTuple",
        "TypedDict",
        "TypeAliasType",
        "cast",
        "final",
        "override",
        "overload",
        "get_type_hints",
        "get_args",
        "get_origin",
        "assert_type",
        "assert_never",
        "reveal_type",
        "runtime_checkable",
        "dataclass_transform",
    }
)
_GENERIC_TYPE_PROVIDERS = frozenset(
    {
        "AsyncGenerator",
        "AsyncIterable",
        "AsyncIterator",
        "Awaitable",
        "Callable",
        "ClassVar",
        "Collection",
        "Container",
        "Coroutine",
        "Dict",
        "Final",
        "FrozenSet",
        "Generator",
        "Generic",
        "Iterable",
        "Iterator",
        "List",
        "Mapping",
        "MutableMapping",
        "MutableSequence",
        "MutableSet",
        "NotRequired",
        "Optional",
        "Protocol",
        "ReadOnly",
        "Required",
        "Sequence",
        "Set",
        "Tuple",
        "Type",
        "Union",
    }
)
_TYPE_PROVIDER_DIRECT_SYMBOLS = _GENERIC_TYPE_PROVIDERS | _BUILTIN_TYPE_PROVIDERS
_TYPE_CONTEXT_PARENTS = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Module,
    ast.Lambda,
    ast.arg,
    ast.AnnAssign,
    ast.Call,
)


@dataclass(frozen=True, slots=True)
class SymbolRef:
    module: str
    name: str


@dataclass(frozen=True, slots=True)
class ClassSummary:
    symbol: SymbolRef
    fields: Mapping[str, ast.expr]
    bases: tuple[SymbolRef, ...]
    is_enum: bool


@final
class _UnparsedType:
    pass


@final
class _UnloadedType:
    pass


_UNPARSED = _UnparsedType()
_UNLOADED = _UnloadedType()
_EMPTY_RUNTIME_ORIGINS: Mapping[str, frozenset[SymbolRef]] = MappingProxyType({})
_SCOPED_SUBCLASS_THRESHOLD = 128
_SCOPED_DYNAMIC_THRESHOLD = 256
_SCOPED_CLASS_REF_MAX_CANDIDATES = 32
_SMALL_PROJECT_UNIT_THRESHOLD = 32


@dataclass(slots=True)
class _TypedFieldVotes:
    typed: Counter[SymbolRef]
    bare: Counter[tuple[str, str]]
    bare_only_units: tuple[SourceUnit, ...]


@dataclass(frozen=True, slots=True)
class _ImportTokenIndex:
    by_token: Mapping[str, tuple[SourceUnit, ...]]
    aliased_by_token: Mapping[str, tuple[SourceUnit, ...]]
    star_units: tuple[SourceUnit, ...]
    non_ascii_units: tuple[SourceUnit, ...]
    unit_order: Mapping[Path, int]


@dataclass(frozen=True, slots=True)
class _UnitEscapeUses:
    normal_by_root: Mapping[str, tuple[_ClassValueUse, ...]]
    opaque_only_by_root: Mapping[str, tuple[_ClassValueUse, ...]]
    all_normal: tuple[_ClassValueUse, ...]
    all_opaque_only: tuple[_ClassValueUse, ...]


@final
class SourceUnit:
    def __init__(  # ruff: ignore[too-many-positional-parameters] -- Preserve the six-field SourceUnit constructor contract.
        self,
        path: Path,
        module: str | None,
        source: str | _UnloadedType,
        tree: ast.Module | _UnparsedType | None,
        imports: Mapping[str, SymbolRef] | _UnparsedType,
        captured: CapturedSource | None = None,
    ) -> None:
        self.path = path
        self.module = module
        self.captured = captured
        self._shared: list[SharedModule] = []
        self._source_loader: Callable[[], LoadedSource | None] | None = None
        self._source_unreadable = False
        self._raw_bytes: bytes | None = None
        self._import_region: bytes | None = None
        if not isinstance(source, _UnloadedType):
            self.source = source
        if not isinstance(tree, _UnparsedType):
            self.tree = tree
            if tree is not None:
                self._shared.append(share_module(tree))
        if not isinstance(imports, _UnparsedType):
            self.imports = imports

    @classmethod
    def lazy(
        cls,
        path: Path,
        module: str | None,
        source: str,
        *,
        captured: CapturedSource | None = None,
    ) -> Self:
        return cls(path, module, source, _UNPARSED, _UNPARSED, captured=captured)

    @classmethod
    def lazy_file(
        cls,
        path: Path,
        module: str | None,
        *,
        loader: Callable[[], LoadedSource | None],
    ) -> Self:
        unit = cls(path, module, _UNLOADED, _UNPARSED, _UNPARSED)
        unit._source_loader = loader
        return unit

    @cached_property
    def source(self) -> str:
        loader = self._source_loader
        if loader is None:
            return ""
        self._source_loader = None
        self._raw_bytes = None
        if (loaded := loader()) is None:
            self._source_unreadable = True
            return ""
        if loaded.captured is not None and self.captured is None:
            self.captured = loaded.captured
        return loaded.source

    @property
    def source_unreadable(self) -> bool:
        return self._source_unreadable

    def raw_bytes_if_unloaded(self) -> bytes | None:
        if self.loaded_source_if_present() is not None:
            return None
        if self._raw_bytes is None:
            try:
                raw = self.path.read_bytes()
            except OSError:
                raw = b""
            if raw and not raw.isascii():
                raw = symbol_prefilter_source(raw.decode("utf-8", errors="ignore")).encode("utf-8")
            self._raw_bytes = raw
        return self._raw_bytes

    def import_region_bytes(self) -> bytes:
        if self._import_region is not None:
            return self._import_region
        if (loaded := self.loaded_source_if_present()) is not None:
            text = loaded if loaded.isascii() else self.prefilter_text
            raw = text.encode("utf-8")
        else:
            raw = self.raw_bytes_if_unloaded() or b""
        self._import_region = _extract_import_region_bytes(raw)
        return self._import_region

    def loaded_source_if_present(self) -> str | None:
        loaded = vars(self).get("source")
        return loaded if isinstance(loaded, str) else None

    @cached_property
    def prefilter_text(self) -> str:
        text = self.source
        return text if text.isascii() else symbol_prefilter_source(text)

    @cached_property
    def tree(self) -> ast.Module | None:
        text = self.source
        if self._source_unreadable:
            return None
        parsed: ast.Module | None = None
        with suppress(SyntaxError):
            parsed = ast.parse(text, filename=str(self.path))
        if parsed is not None:
            self._shared.append(share_module(parsed))
        return parsed

    @cached_property
    def imports(self) -> Mapping[str, SymbolRef]:
        return MappingProxyType(_imports(self.module, self.tree, is_package=self.path.name == "__init__.py"))

    def parsed_tree_if_loaded(self) -> ast.Module | None:
        loaded = vars(self).get("tree")
        return loaded if isinstance(loaded, ast.Module) else None

    def __repr__(self) -> str:
        return f"SourceUnit(path={self.path!r}, module={self.module!r})"


@dataclass(frozen=True, slots=True)
class _AmbiguousModuleSources:
    paths: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class LoadedSource:
    path: Path
    source: str
    captured: CapturedSource | None = None


@dataclass(frozen=True, slots=True)
class _IndexedSource:
    key: Path
    path: Path
    module: str | None
    source: str | None
    captured: CapturedSource | None = None
    lazy_disk: bool = False


@dataclass(frozen=True, slots=True)
class ProjectSourceSnapshot:
    roots: tuple[Path, ...]
    units: tuple[_IndexedSource, ...]
    aliases: tuple[tuple[Path, Path], ...] = ()
    facts: ProjectFacts | None = None


@dataclass(frozen=True, slots=True)
class _ClassValueUse:
    reference: ast.Name | ast.Attribute
    type_or_constructor: bool
    namespace_value: bool


@dataclass(frozen=True, slots=True)
class _TypeProviderFacts:
    imports: ImportIndex
    opaque: bool


@dataclass(frozen=True, slots=True)
class _ImportNamespaceWrites:
    modules: frozenset[str]
    dependencies: frozenset[str]
    incomplete: bool


def parsed_tree(project: ProjectIndexSet, path: Path, source: str) -> ast.Module | None:
    unit: SourceUnit | None = None
    with suppress(NeedsSerialSourceError):
        unit = project.unit(path)
    return unit.tree if unit is not None and unit.source == source else None


def imports_outside(tree: ast.Module | None, modules: frozenset[str]) -> bool:
    if tree is None:
        return True
    for node in walk_ast(tree):
        if isinstance(node, ast.Import) and any(alias.name not in modules for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and (node.level != 0 or node.module not in modules):
            return True
    return False


@final
class ImportNamespaceMutations:
    def __init__(
        self,
        load: Callable[[], Callable[[], Mapping[str, _ImportNamespaceWrites]] | None],
        load_module: Callable[[], Callable[[str], _ImportNamespaceWrites | None] | None] | None = None,
    ) -> None:
        self._load = load
        self._load_module = load_module
        self._facts: Mapping[str, _ImportNamespaceWrites] | None = None
        self._module_facts: dict[str, _ImportNamespaceWrites | None] = {}
        self._reachable: dict[str, frozenset[str] | None] = {}

    @property
    def loaded_facts(self) -> Mapping[str, _ImportNamespaceWrites] | None:
        return self._facts

    @property
    def reachable(self) -> Mapping[str, frozenset[str] | None]:
        return self._reachable

    def restore(
        self, facts: Mapping[str, _ImportNamespaceWrites] | None, reachable: dict[str, frozenset[str] | None]
    ) -> None:
        self._facts = facts
        self._reachable.update(reachable)

    def for_unit(self, unit: SourceUnit) -> frozenset[str] | None:
        if unit.module is None:
            return frozenset()
        if unit.module in self._reachable:
            return self._reachable[unit.module]
        pending = list(_module_prefixes(unit.module))
        visited: set[str] = set()
        mutated: set[str] = set()
        if self._facts is None:
            if self._load_module is None:
                if (load := self._load()) is None:
                    return None
                self._facts = load()
            elif self._load_module() is None:
                return None
        while pending:
            module = pending.pop()
            if module in visited:
                continue
            visited.add(module)
            fact = self._fact_for(module)
            if fact is None:
                continue
            if fact.incomplete:
                self._reachable[unit.module] = None
                return None
            mutated.update(fact.modules)
            pending.extend(fact.dependencies - visited)
        result = frozenset(mutated)
        self._reachable[unit.module] = result
        return result

    def _fact_for(self, module: str) -> _ImportNamespaceWrites | None:
        if self._facts is not None:
            return self._facts.get(module)
        if module in self._module_facts:
            return self._module_facts[module]
        if self._load_module is not None and (loader := self._load_module()) is not None:
            fact = loader(module)
            self._module_facts[module] = fact
            return fact
        if (load := self._load()) is None:
            return None
        self._facts = load()
        return self._facts.get(module)


class _UnitScope(StrEnum):
    PRODUCTION = "production"
    ALL = "all"


@dataclass(frozen=True, slots=True)
class _ScopedUnits:
    units: tuple[SourceUnit, ...]
    namespaces: Mapping[str, frozenset[SymbolRef]]


@dataclass(slots=True)
class _LoadedSources:
    sources: dict[Path, str]
    captures: dict[Path, CapturedSource]
    aliases: dict[Path, Path]


@dataclass(frozen=True, slots=True)
class ProjectFacts:
    cached: tuple[tuple[str, object], ...]
    canonical_values: tuple[tuple[SymbolRef, tuple[SymbolRef, ...]], ...]
    bound_value_prefixes: tuple[tuple[str, bool], ...]
    namespace_mutation: tuple[tuple[str, bool], ...]
    namespace_writes: tuple[tuple[str, _ImportNamespaceWrites], ...] | None
    reachable: tuple[tuple[str, frozenset[str] | None], ...]


def _plain(value: object) -> object:
    if _is_proxy(value):
        return {key: _plain(item) for key, item in value.items()}
    return value


def _is_proxy(value: object) -> TypeIs[MappingProxyType[object, object]]:
    return isinstance(value, MappingProxyType)


def _proxied(value: object) -> object:
    if is_object_mapping(value):
        return MappingProxyType({key: _proxied(item) for key, item in value.items()})
    return value


@final  # ruff: ignore[too-many-public-methods] -- one index owns the whole-project fact caches that spawned workers restore and check.
class ProjectIndexSet:
    def __init__(
        self,
        units: Mapping[Path, SourceUnit],
        roots: Sequence[Path] = (),
        *,
        aliases: Mapping[Path, Path] | None = None,
        sealed: bool = False,
        reuse_symbols: Mapping[Path, tuple[SourceUnit, _UnitSymbols | None]] | None = None,
    ) -> None:
        self._units = MappingProxyType(dict(units))
        self.source_units: tuple[SourceUnit, ...] = tuple(self._units.values())
        self._roots = tuple(roots)
        self._aliases = MappingProxyType({} if aliases is None else dict(aliases))
        self._sealed = sealed
        self._namespace_mutation: dict[str, bool] = {}
        self._canonical_values: dict[SymbolRef, tuple[SymbolRef, ...]] = {}
        self._type_providers: dict[ast.Module, _TypeProviderFacts] = {}
        self._bound_value_prefixes: dict[str, bool] = {}
        self._value_origins_incomplete = False
        self.import_namespace_mutations = ImportNamespaceMutations(
            WeakMethod(self._namespace_write_inventory),
            None
            if sealed or len(units) <= _SMALL_PROJECT_UNIT_THRESHOLD
            else WeakMethod(self._namespace_write_for_module),
        )
        by_module: dict[str, dict[Path, SourceUnit]] = {}
        units_by_module: dict[str, list[tuple[Path, SourceUnit]]] = {}
        for key, unit in units.items():
            if unit.module is not None:
                by_module.setdefault(unit.module, {})[unit.path] = unit
                units_by_module.setdefault(unit.module, []).append((key, unit))
        self._by_module = MappingProxyType(_resolve_by_module(by_module))
        self._units_by_module = MappingProxyType({module: tuple(items) for module, items in units_by_module.items()})
        self._reuse_symbols = reuse_symbols
        self._unit_symbols: dict[Path, tuple[SourceUnit, _UnitSymbols | None]] = {}
        self._classes_cache: dict[SymbolRef, ClassSummary] = {}
        self._module_classes_loaded: set[str] = set()
        self._all_classes_loaded = False
        self._nominal_uses_by_field: dict[str, frozenset[SymbolRef]] = {}
        self._field_consensus_by_name: dict[str, Mapping[str, FieldConsensus]] = {}
        self._refined_types_by_module: dict[str, Mapping[SymbolRef, str]] = {}
        self._module_scope_imports: dict[Path, ImportIndex] = {}
        self._runtime_origins_cache: dict[str, Mapping[str, frozenset[SymbolRef]]] = {}
        self._may_be_subclassed_cache: dict[SymbolRef, bool] = {}
        self._escaped_symbol_cache: dict[SymbolRef, bool] = {}
        self._constructor_consumers_by_symbol: dict[SymbolRef, frozenset[tuple[Path, str]]] = {}
        self._constructor_operations_by_symbol: dict[SymbolRef, frozenset[tuple[Path, str]]] = {}
        self._direct_subclasses_by_symbol: dict[SymbolRef, frozenset[tuple[Path, str]]] = {}
        self._typed_class_consumers_by_symbol: dict[SymbolRef, frozenset[tuple[Path, str]]] = {}
        self._mock_specs_by_symbol: dict[SymbolRef, frozenset[Path]] = {}
        self._generated_facts = GeneratedPathFacts()
        self._generated_units: dict[Path, bool] = {}
        self._import_token_indexes: dict[_UnitScope, _ImportTokenIndex] = {}
        self._unit_escape_uses: dict[ast.Module, _UnitEscapeUses] = {}

    def is_generated_unit(self, unit: SourceUnit) -> bool:
        if (cached := self._generated_units.get(unit.path)) is None:
            if (
                unit.loaded_source_if_present() is None
                and (raw := unit.raw_bytes_if_unloaded()) is not None
                and (verdict := self._generated_facts.is_generated_from_raw(unit.path, raw)) is not None
            ):
                self._generated_units[unit.path] = verdict
                return verdict
            cached = self._generated_facts.is_generated(unit.path, unit.source)
            self._generated_units[unit.path] = cached
        return cached

    @staticmethod
    def unit_may_contain_all(unit: SourceUnit, tokens: tuple[str, ...]) -> bool:
        return _unit_may_contain_all_tokens(unit, tokens)

    @staticmethod
    def unit_may_contain_any(unit: SourceUnit, tokens: tuple[str, ...]) -> bool:
        return _unit_may_contain_any_token(unit, tokens)

    @staticmethod
    def unit_may_match_regex(unit: SourceUnit, bytes_pattern: re.Pattern[bytes], str_pattern: re.Pattern[str]) -> bool:
        return _unit_may_match_regex(unit, bytes_pattern, str_pattern)

    def _symbols_for(self, key: Path, unit: SourceUnit) -> _UnitSymbols | None:
        if (existing := self._unit_symbols.get(key)) is not None:
            return existing[1]
        previous = self._reuse_symbols.get(key) if self._reuse_symbols is not None else None
        collected = previous[1] if previous is not None and previous[0] is unit else _unit_symbols(unit)
        self._unit_symbols[key] = (unit, collected)
        return collected

    def _class_summary(self, symbol: SymbolRef) -> ClassSummary | None:
        if not self._all_classes_loaded and symbol.module not in self._module_classes_loaded:
            self._module_classes_loaded.add(symbol.module)
            for key, unit in self._units_by_module.get(symbol.module, ()):
                if not _unit_may_contain_all_tokens(unit, ("class",)):
                    continue
                if (collected := self._symbols_for(key, unit)) is not None:
                    self._classes_cache.update(collected.classes)
        return self._classes_cache.get(symbol)

    @cached_property
    def _classes(self) -> Mapping[SymbolRef, ClassSummary]:
        with retained_allocations():
            for key, unit in self._units.items():
                if (
                    unit.module is None
                    or unit.module in self._module_classes_loaded
                    or not _unit_may_contain_all_tokens(unit, ("class",))
                ):
                    continue
                if (collected := self._symbols_for(key, unit)) is not None:
                    self._classes_cache.update(collected.classes)
        self._all_classes_loaded = True
        return MappingProxyType(self._classes_cache)

    @cached_property
    def _nominal_index(self) -> _NominalIndex:
        collected_symbols: list[_UnitSymbols] = []
        for key, unit in self._units.items():
            if (
                unit.module is None
                or is_test_path(unit.path)
                or is_test_support_path(unit.path)
                or "scripts" in unit.path.parts
                or not _unit_may_declare_nominal(unit)
            ):
                continue
            if (collected := self._symbols_for(key, unit)) is not None and collected.nominals:
                collected_symbols.append(collected)
        return _NominalIndex.collect(collected_symbols)

    @property
    def value_origins_complete(self) -> bool:
        return not self._value_origins_incomplete

    def source_snapshot(self, *, with_facts: bool = False) -> ProjectSourceSnapshot:
        indexed: list[_IndexedSource] = []
        for key, unit in self._units.items():
            if unit.captured is not None and unit.captured.snapshot is not None:
                indexed.append(_IndexedSource(key, unit.path, unit.module, None, unit.captured))
            elif (loaded := unit.loaded_source_if_present()) is None and not self._sealed:
                indexed.append(_IndexedSource(key, unit.path, unit.module, None, unit.captured, lazy_disk=True))
            else:
                indexed.append(
                    _IndexedSource(
                        key, unit.path, unit.module, unit.source if loaded is None else loaded, unit.captured
                    )
                )
        return ProjectSourceSnapshot(
            self._roots,
            tuple(indexed),
            tuple(self._aliases.items()),
            self._memoized_facts() if with_facts else None,
        )

    def _memoized_facts(self) -> ProjectFacts | None:
        if self._value_origins_incomplete:
            return None
        mutations = self.import_namespace_mutations
        memoized = dict[str, object](vars(self))
        return ProjectFacts(
            tuple((name, _plain(memoized[name])) for name in _TRANSFERABLE_FACTS if name in memoized),
            tuple(self._canonical_values.items()),
            tuple(self._bound_value_prefixes.items()),
            tuple(self._namespace_mutation.items()),
            None if mutations.loaded_facts is None else tuple(mutations.loaded_facts.items()),
            tuple(mutations.reachable.items()),
        )

    def _restore_facts(self, facts: ProjectFacts) -> None:
        for name, value in facts.cached:
            vars(self)[name] = _proxied(value)
        self._canonical_values.update(facts.canonical_values)
        self._bound_value_prefixes.update(facts.bound_value_prefixes)
        self._namespace_mutation.update(facts.namespace_mutation)
        self.import_namespace_mutations.restore(
            None if facts.namespace_writes is None else MappingProxyType(dict(facts.namespace_writes)),
            dict(facts.reachable),
        )

    @classmethod
    def from_source_snapshot(cls, snapshot: ProjectSourceSnapshot, *, sealed: bool = False) -> Self:
        units: dict[Path, SourceUnit] = {}
        for source in snapshot.units:
            if source.lazy_disk and not sealed:
                units[source.key] = SourceUnit.lazy_file(
                    path=source.path,
                    module=source.module,
                    loader=_lazy_disk_loader(source.path),
                )
                continue
            text = source.source
            if text is None:
                if source.captured is None or source.captured.snapshot is None:
                    raise NeedsSerialSourceError
                try:
                    text = decode_python_source(source.captured.snapshot)
                except UnicodeError, SyntaxError:
                    raise NeedsSerialSourceError from None
            units[source.key] = SourceUnit.lazy(
                path=source.path,
                module=source.module,
                source=text,
                captured=source.captured,
            )
        index = cls(units, snapshot.roots, aliases=dict(snapshot.aliases), sealed=sealed)
        if snapshot.facts is not None:
            index._restore_facts(snapshot.facts)
        return index

    @classmethod
    def build(
        cls,
        paths: Sequence[Path],
        loaded: Mapping[Path, str],
        *,
        facts: FirstPartyFacts | None = None,
        source_inputs: PreparedSourceInputs | None = None,
        lazy_sources: bool | None = None,
    ) -> Self:
        roots = _project_roots(paths, facts=facts)
        loaded_sources = _resolve_loaded_sources(
            loaded, associate_selected=None if source_inputs is None else source_inputs.associate_selected
        )
        use_lazy = (source_inputs is None) if lazy_sources is None else lazy_sources
        if not use_lazy:
            for root in roots:
                if source_inputs is None:
                    _load_root_sources(root, loaded_sources.sources)
                else:
                    _load_root_sources(
                        root, loaded_sources.sources, captures=loaded_sources.captures, source_inputs=source_inputs
                    )
        units = _materialize_units(
            loaded_sources.sources,
            roots,
            captures=loaded_sources.captures,
            remember_capture=None if source_inputs is None else source_inputs.remember,
        )
        if use_lazy:
            make_loader: Callable[[Path], Callable[[], LoadedSource | None]] = (
                _lazy_disk_loader
                if source_inputs is None
                else partial(_lazy_captured_disk_loader, source_inputs=source_inputs)
            )
            for root in roots:
                _discover_root_units(root, units, already_loaded=loaded_sources.sources.keys(), make_loader=make_loader)
        return cls(units, roots) if source_inputs is None else cls(units, roots, aliases=loaded_sources.aliases)

    @classmethod
    def single(cls, path: Path, source: str) -> Self:
        return cls(_units({path: source}))

    def with_unit(self, unit: SourceUnit) -> Self:
        return type(self)(
            {**self._units, unit.path: unit},
            self._roots,
            aliases=self._aliases,
            sealed=self._sealed,
            reuse_symbols=self._unit_symbols,
        )

    def unit(self, path: Path) -> SourceUnit | None:
        if (direct := self._units.get(path)) is not None:
            return direct
        if path in self._aliases:
            return self._units.get(self._aliases[path])
        if self._sealed:
            raise NeedsSerialSourceError
        try:
            return self._units.get(path.resolve())
        except OSError:
            return None

    def unit_or_source(self, path: Path, source: str, tree: ast.Module) -> SourceUnit | None:
        if (indexed := self.unit(path)) is not None:
            return indexed
        if (module := _module_name(path, self._roots)) is None:
            return None
        return SourceUnit(
            path=path,
            module=module,
            source=source,
            tree=tree,
            imports=MappingProxyType(_imports(module, tree, is_package=path.name == "__init__.py")),
        )

    def nominal_for_field(self, name: str) -> NominalType | None:
        if not self._nominal_index.types:
            return None
        if (direct := self._nominal_index.named.get(name)) is not None:
            return self._nominal_index.types[next(iter(direct))] if len(direct) == 1 else None
        candidates = frozenset(
            symbol for symbol in self._nominal_index.types if _shared_role(name, _field_key(symbol.name))
        )
        if not candidates:
            return None
        matches = self._nominal_uses_for_field(name, candidates)
        return self._nominal_index.types[next(iter(matches))] if len(matches) == 1 else None

    def _nominal_uses_for_field(self, name: str, candidates: frozenset[SymbolRef]) -> frozenset[SymbolRef]:
        if "_nominal_uses" in vars(self) or len(self._nominal_uses_by_field) >= _NOMINAL_USES_FULL_THRESHOLD:
            return self._nominal_uses.get(name, frozenset()) & candidates
        if (cached := self._nominal_uses_by_field.get(name)) is not None:
            return cached
        result = _scan_field_nominal_uses(self._units.values(), name, candidates)
        self._nominal_uses_by_field[name] = result
        return result

    @cached_property
    def _nominal_uses(self) -> Mapping[str, frozenset[SymbolRef]]:
        types = self._nominal_index.types
        if not types:
            return MappingProxyType({})
        nominal_modules = frozenset(symbol.module for symbol in types)
        nominal_names = tuple({symbol.name for symbol in types})
        uses: dict[str, set[SymbolRef]] = {}
        for unit in self._units.values():
            if not _nominal_use_candidate(unit, nominal_modules, nominal_names):
                continue
            if not _unit_imports_nominal(unit, types, nominal_modules) or (tree := unit.tree) is None:
                continue
            for name, used in _named_uses(unit, tree):
                if used in types:
                    uses.setdefault(name, set()).add(used)
        return MappingProxyType({key: frozenset(value) for key, value in uses.items()})

    def consensus_for_field(self, name: str, carrier: str) -> FieldConsensus | None:
        if carrier not in _FIELD_CARRIERS:
            return None
        if "_field_consensuses" in vars(self):
            return self._field_consensuses.get((name, carrier))
        if (cached := self._field_consensus_by_name.get(name)) is not None:
            return cached.get(carrier)
        if len(self._field_consensus_by_name) >= _FIELD_CONSENSUS_FULL_THRESHOLD:
            return self._field_consensuses.get((name, carrier))
        by_carrier = self._compute_field_consensus_for_name(name)
        self._field_consensus_by_name[name] = by_carrier
        return by_carrier.get(carrier)

    @cached_property
    def _consensus_candidate_units(self) -> tuple[SourceUnit, ...]:
        return tuple(
            unit
            for unit in self._by_module.values()
            if isinstance(unit, SourceUnit)
            and {"scripts", "tools"}.isdisjoint(unit.path.parts)
            and not is_test_path(unit.path)
            and not is_test_support_path(unit.path)
        )

    def _imports_for_unit(self, unit: SourceUnit, tree: ast.Module) -> ImportIndex:
        if (cached := self._module_scope_imports.get(unit.path)) is None:
            cached = ImportIndex.from_tree(tree, module_scope_only=True)
            self._module_scope_imports[unit.path] = cached
        return cached

    def _compute_field_consensus_for_name(self, name: str) -> Mapping[str, FieldConsensus]:
        if name.startswith("_") or name == "model_config":
            return MappingProxyType({})
        votes = self._collect_typed_field_votes(name)
        if not votes.typed:
            return MappingProxyType({})
        carriers = {
            symbol: resolved
            for symbol, count in votes.typed.items()
            if (count >= _MIN_FIELD_VOTES or len(votes.typed) > 1)
            and (resolved := self._refined_carrier(symbol)) is not None
        }
        if not any(count >= _MIN_FIELD_VOTES for symbol, count in votes.typed.items() if symbol in carriers):
            return MappingProxyType({})
        for unit in votes.bare_only_units:
            if not self.is_generated_unit(unit):
                self._collect_field_votes_for_unit(unit, name, votes.typed, votes.bare)
        findings = _strong_field_consensuses({name: votes.typed}, votes.bare, carriers)
        return MappingProxyType({carrier: consensus for (_, carrier), consensus in findings.items()})

    def _collect_typed_field_votes(self, name: str) -> _TypedFieldVotes:
        escaped = re.escape(name)
        field_pattern = re.compile(rf"{escaped}[ \t]*:(?!=)[ \t]*([^\r\n#]+)")
        field_bytes_pattern = (
            re.compile(rf"{escaped}[ \t]*:(?!=)[ \t]*([^\r\n#]+)".encode("ascii")) if name.isascii() else None
        )
        typed: Counter[SymbolRef] = Counter()
        bare: Counter[tuple[str, str]] = Counter()
        bare_only_units: list[SourceUnit] = []
        tokens = (name, "class")
        for unit in self._consensus_candidate_units:
            if not _unit_may_contain_all_tokens(unit, tokens):
                continue
            verdict = _classify_consensus_unit_raw(unit, field_bytes_pattern)
            if verdict is _ConsensusUnitVerdict.SKIP:
                continue
            if verdict is _ConsensusUnitVerdict.BARE_ONLY:
                bare_only_units.append(unit)
                continue
            if self.is_generated_unit(unit):
                continue
            text_verdict = _classify_consensus_text(unit.prefilter_text, name, field_pattern)
            if text_verdict is _ConsensusUnitVerdict.BARE_ONLY:
                bare_only_units.append(unit)
            elif text_verdict is _ConsensusUnitVerdict.PARSE:
                self._collect_field_votes_for_unit(unit, name, typed, bare)
        return _TypedFieldVotes(typed, bare, tuple(bare_only_units))

    def _collect_field_votes_for_unit(
        self,
        unit: SourceUnit,
        name: str,
        typed: Counter[SymbolRef],
        bare: Counter[tuple[str, str]],
    ) -> None:
        if (tree := unit.tree) is None:
            return
        imports: ImportIndex | None = None
        for owner in tree.body:
            if not isinstance(owner, ast.ClassDef):
                continue
            declaration = _declared_field(owner, name)
            if declaration is None:
                continue
            if imports is None:
                imports = self._imports_for_unit(unit, tree)
            if not _is_field_record(owner, unit, self, imports):
                continue
            if (vote := field_vote(declaration, unit, imports)) is not None:
                if isinstance(vote, str):
                    bare[name, vote] += 1
                else:
                    typed[vote] += 1

    def _refined_carrier(self, symbol: SymbolRef) -> str | None:
        provider = self.source_unit(symbol.module)
        if (
            provider is not None
            and {"scripts", "tools"}.isdisjoint(provider.path.parts)
            and not is_test_path(provider.path)
            and not is_test_support_path(provider.path)
            and not self.is_generated_unit(provider)
        ):
            module_carriers = self._refined_types_by_module.get(symbol.module)
            if module_carriers is None:
                if (tree := provider.tree) is None:
                    module_carriers = MappingProxyType[SymbolRef, str]({})
                else:
                    imports = self._imports_for_unit(provider, tree)
                    module_carriers = MappingProxyType(dict(_refined_types(provider, imports)))
                self._refined_types_by_module[symbol.module] = module_carriers
            if (carrier := module_carriers.get(symbol)) is not None:
                return carrier
        if (nominal := self._nominal_index.types.get(symbol)) is not None:
            return nominal.carrier
        if symbol.module == "pydantic" and (refinement := _REFINEMENTS.get(symbol.name)) is not None:
            return refinement
        return None

    @cached_property
    def _field_consensuses(self) -> Mapping[tuple[str, str], FieldConsensus]:
        units = (
            unit for unit in self._by_module.values() if isinstance(unit, SourceUnit) and _counts_consensus_fields(unit)
        )
        return self._nominal_index.field_consensuses(self, units)

    @staticmethod
    def resolve(unit: SourceUnit, expression: ast.expr) -> SymbolRef | None:
        if unit.module is None:
            return None
        if isinstance(expression, ast.Name):
            return unit.imports.get(expression.id) or SymbolRef(unit.module, expression.id)
        if (
            isinstance(expression, ast.Attribute)
            and isinstance(expression.value, ast.Name)
            and (root := unit.imports.get(expression.value.id)) is not None
        ):
            return SymbolRef(root.module, expression.attr) if not root.name else None
        return None

    def class_for(self, unit: SourceUnit, expression: ast.expr) -> ClassSummary | None:
        symbol = self.resolve(unit, expression)
        return self._class_summary(symbol) if symbol is not None else None

    def annotation_contains_enum(self, unit: SourceUnit, annotation: ast.expr) -> bool:
        for member in walk_ast(annotation):
            if not isinstance(member, (ast.Name, ast.Attribute)):
                continue
            symbol = self.resolve(unit, member)
            summary = self._class_summary(symbol) if symbol is not None else None
            if summary is not None and summary.is_enum:
                return True
        return False

    def source_unit(self, module: str) -> SourceUnit | None:
        source = self._by_module.get(module)
        return source if isinstance(source, SourceUnit) else None

    def class_references(
        self, candidates: frozenset[SymbolRef]
    ) -> Iterator[tuple[SourceUnit, ast.Name | ast.Attribute | None, frozenset[SymbolRef]]]:
        if not candidates:
            return
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_runtime_namespaces" not in vars(self)
            and len(candidates) <= _SCOPED_CLASS_REF_MAX_CANDIDATES
        ):
            yield from self._scoped_class_references(candidates)
            return
        excluded = self._classes.keys() - candidates
        local: dict[str, set[str]] = {}
        for candidate in candidates:
            local.setdefault(candidate.module, set()).add(candidate.name)
        for unit in self.source_units:
            if is_test_path(unit.path) or is_test_support_path(unit.path):
                continue
            roots = frozenset(local.get(unit.module or "", ()))
            yield from self._unit_class_references(unit, roots, candidates, excluded)

    def _scoped_class_references(
        self, candidates: frozenset[SymbolRef]
    ) -> Iterator[tuple[SourceUnit, ast.Name | ast.Attribute | None, frozenset[SymbolRef]]]:
        scoped = self._scoped_units_and_namespaces(candidates, scope=_UnitScope.PRODUCTION)
        local: dict[str, set[str]] = {}
        for candidate in candidates:
            local.setdefault(candidate.module, set()).add(candidate.name)
        for unit in scoped.units:
            if (tree := unit.tree) is None:
                continue
            yield from self._scoped_unit_class_references(
                unit, tree, frozenset(local.get(unit.module or "", ())), candidates, scoped.namespaces
            )

    def _scoped_unit_class_references(
        self,
        unit: SourceUnit,
        tree: ast.Module,
        local_names: frozenset[str],
        candidates: frozenset[SymbolRef],
        namespaces: Mapping[str, frozenset[SymbolRef]],
    ) -> Iterator[tuple[SourceUnit, ast.Name | ast.Attribute | None, frozenset[SymbolRef]]]:
        imports = _runtime_import_origins(unit) if unit.module is None else self._runtime_origins_for(unit.module)
        for star in imports.get("*", ()):
            if targets := namespaces.get(_qualified_symbol(star), frozenset()) & candidates:
                yield unit, None, targets
        roots = local_names | frozenset(
            name
            for name, origins in imports.items()
            if self._scoped_value_targets(iter(origins), candidates, namespaces)
        )
        if not roots or roots.isdisjoint(_tree_names(tree)):
            return
        for use in _runtime_class_value_uses(
            tree, roots=roots, opaque_type_providers=True, reference_contexts=(ast.Load, ast.Store, ast.Del)
        ):
            symbols = self._scoped_value_targets(
                _possible_class_symbols(unit, use.reference, imports), candidates, namespaces
            )
            targets = frozenset(symbols)
            if use.namespace_value and not use.type_or_constructor:
                targets |= frozenset(
                    chain.from_iterable(namespaces.get(_qualified_symbol(symbol), ()) for symbol in symbols)
                )
            if targets := targets & candidates:
                yield unit, use.reference, targets

    def _scoped_value_targets(
        self,
        symbols: Iterator[SymbolRef],
        candidates: AbstractSet[SymbolRef],
        namespaces: Mapping[str, frozenset[SymbolRef]],
    ) -> tuple[SymbolRef, ...]:
        return tuple(
            target
            for symbol in symbols
            for target in self._canonical_value_symbols(symbol)
            if target in candidates or bool(namespaces.get(_qualified_symbol(target)))
        )

    def _scoped_units_and_namespaces(
        self,
        candidates: frozenset[SymbolRef],
        *,
        scope: _UnitScope,
    ) -> _ScopedUnits:
        token_index = self._import_token_index_for(scope)
        alias_names = self._import_alias_names(frozenset(c.name for c in candidates), token_index=token_index)
        values: dict[str, set[SymbolRef]] = {}
        links: dict[str, set[str]] = {}
        watched_modules: set[str] = set()
        for candidate in candidates:
            for prefix in _module_prefixes(candidate.module):
                values.setdefault(prefix, set()).add(candidate)
                watched_modules.add(prefix)
        watched_leaves: set[str] = {part for mod in watched_modules for part in mod.split(".") if part}
        matched_units: dict[Path, SourceUnit] = {}
        seen_modules: set[str] = set()
        seen_tokens: set[str] = set()
        checked_stars = False
        while True:
            new_modules = watched_modules - seen_modules
            seen_modules.update(new_modules)
            new_tokens = (alias_names | watched_leaves) - seen_tokens
            seen_tokens.update(new_tokens)
            newly_matched = self._match_indexed_scoped_units(
                token_index,
                matched_units,
                new_modules,
                new_tokens,
                scope=scope,
                include_stars=not checked_stars,
            )
            checked_stars = True
            if not newly_matched or not self._link_scoped_units(
                newly_matched, candidates, values, links, watched_modules, watched_leaves
            ):
                break
        relevant = tuple(sorted(matched_units.values(), key=lambda unit: token_index.unit_order.get(unit.path, 0)))
        return _ScopedUnits(relevant, _namespace_closure(values, links))

    def _import_token_index_for(self, scope: _UnitScope) -> _ImportTokenIndex:
        if (cached := self._import_token_indexes.get(scope)) is not None:
            return cached
        if scope is _UnitScope.PRODUCTION:
            prod = _build_import_token_index(
                tuple(
                    unit
                    for unit in self.source_units
                    if not is_test_path(unit.path) and not is_test_support_path(unit.path)
                )
            )
            self._import_token_indexes[scope] = prod
            return prod
        base = self._import_token_indexes.get(_UnitScope.PRODUCTION)
        if base is not None:
            test_units = tuple(
                unit for unit in self.source_units if is_test_path(unit.path) or is_test_support_path(unit.path)
            )
            combined = _extend_import_token_index(base, test_units, self.source_units)
        else:
            combined = _build_import_token_index(self.source_units)
        self._import_token_indexes[scope] = combined
        return combined

    def _match_indexed_scoped_units(
        self,
        token_index: _ImportTokenIndex,
        matched_units: dict[Path, SourceUnit],
        new_modules: AbstractSet[str],
        new_tokens: AbstractSet[str],
        *,
        scope: _UnitScope,
        include_stars: bool,
    ) -> list[SourceUnit]:
        newly_matched: list[SourceUnit] = []
        prod_only = scope is _UnitScope.PRODUCTION

        def consider(unit: SourceUnit) -> None:
            if unit.path in matched_units or (
                prod_only and (is_test_path(unit.path) or is_test_support_path(unit.path))
            ):
                return
            matched_units[unit.path] = unit
            newly_matched.append(unit)

        for module in new_modules:
            for _, unit in self._units_by_module.get(module, ()):
                consider(unit)
        for token in new_tokens:
            for unit in token_index.by_token.get(token, ()):
                consider(unit)
        if include_stars:
            for unit in token_index.star_units:
                consider(unit)
        for unit in _non_ascii_matching_units(token_index.non_ascii_units, new_tokens, matched_units):
            consider(unit)
        return newly_matched

    def _link_scoped_units(  # ruff: ignore[too-many-positional-parameters] -- internal scoped namespace closure accumulator.
        self,
        newly_matched: Sequence[SourceUnit],
        candidates: frozenset[SymbolRef],
        values: dict[str, set[SymbolRef]],
        links: dict[str, set[str]],
        watched_modules: set[str],
        watched_leaves: set[str],
    ) -> bool:
        grew_leaves = False
        for unit in newly_matched:
            if unit.module is None or unit.tree is None:
                continue
            linked_bindings = self._link_unit_namespaces(unit.module, candidates, values, links)
            if not linked_bindings:
                continue
            grew_leaves = _record_watched_links(unit.module, linked_bindings, watched_modules, watched_leaves) or (
                grew_leaves
            )
        return grew_leaves

    def _link_unit_namespaces(
        self,
        module: str,
        candidates: frozenset[SymbolRef],
        values: dict[str, set[SymbolRef]],
        links: dict[str, set[str]],
    ) -> set[str]:
        bindings = self._runtime_origins_for(module)
        linked_names: set[str] = set()
        for name, origins in bindings.items():
            for origin in origins:
                for target in self._canonical_value_symbols(origin):
                    qualified = _qualified_symbol(target)
                    if target in candidates or qualified in values:
                        linked_names.add(name)
                        _record_scoped_namespace_link(module, target, qualified, candidates, values, links)
                if self._value_origins_incomplete:
                    return linked_names
        return linked_names

    def _import_alias_names(self, seed_names: frozenset[str], *, token_index: _ImportTokenIndex) -> frozenset[str]:
        known = set(seed_names)
        frontier = set(seed_names)
        while frontier:
            next_frontier: set[str] = set()
            for unit in _alias_candidate_units(token_index, frontier):
                if (tree := unit.tree) is not None:
                    next_frontier.update(_collect_import_aliases(tree, frontier, known))
            frontier = next_frontier
        return frozenset(known)

    def _unit_class_references(
        self,
        unit: SourceUnit,
        names: frozenset[str],
        candidates: frozenset[SymbolRef],
        excluded: AbstractSet[SymbolRef],
    ) -> Iterator[tuple[SourceUnit, ast.Name | ast.Attribute | None, frozenset[SymbolRef]]]:
        namespaces = self._runtime_namespaces
        imports = (
            self._runtime_origins.get(unit.module, _EMPTY_RUNTIME_ORIGINS)
            if unit.module is not None
            else _runtime_import_origins(unit)
        )
        for star in imports.get("*", ()):
            if (targets := namespaces.get(_qualified_symbol(star), frozenset()) & candidates) and unit.tree is not None:
                yield unit, None, targets
        roots = names | frozenset(
            name
            for name, origins in imports.items()
            if self._owned_value_targets(iter(origins), namespaces, already_escaped=excluded)
        )
        if (
            not roots
            or not _unit_may_contain_any_token(unit, tuple(roots))
            or (tree := unit.tree) is None
            or roots.isdisjoint(_tree_names(tree))
        ):
            return
        for use in _runtime_class_value_uses(
            tree, roots=roots, opaque_type_providers=True, reference_contexts=(ast.Load, ast.Store, ast.Del)
        ):
            origins = _possible_class_symbols(unit, use.reference, imports)
            symbols = self._owned_value_targets(origins, namespaces, already_escaped=excluded)
            targets = frozenset(symbols)
            if use.namespace_value and not use.type_or_constructor:
                targets |= frozenset(
                    chain.from_iterable(namespaces.get(_qualified_symbol(symbol), ()) for symbol in symbols)
                )
            if targets := targets & candidates:
                yield unit, use.reference, targets

    @staticmethod
    def imported_symbol(
        unit: SourceUnit, reference: ast.Name | ast.Attribute, statement: ast.Import | ast.ImportFrom
    ) -> SymbolRef | None:
        package = (unit.module or "") if unit.path.name == "__init__.py" else (unit.module or "").rpartition(".")[0]
        bindings = {name: (origin,) for name, origin in _statement_import_origins(statement, package).items()}
        return next(_imported_class_symbols(reference, bindings), None)

    def _namespace_write_inventory(self) -> Mapping[str, _ImportNamespaceWrites]:
        def resolve(origin: SymbolRef) -> tuple[SymbolRef, ...] | None:
            values = self._canonical_value_symbols(origin)
            return None if not values and self._value_origins_incomplete else values

        return _import_namespace_write_facts(self._units, self._runtime_origins, resolve)

    def _namespace_write_for_module(self, module: str) -> _ImportNamespaceWrites | None:
        entries = self._units_by_module.get(module)
        if not entries:
            return None

        def resolve(origin: SymbolRef) -> tuple[SymbolRef, ...] | None:
            values = self._canonical_value_symbols(origin)
            return None if not values and self._value_origins_incomplete else values

        origins = self._runtime_origins_for(module)
        combined: _ImportNamespaceWrites | None = None
        for _, unit in entries:
            if unit.tree is None:
                continue
            current = _unit_import_namespace_writes(unit, origins, resolve)
            if combined is None:
                combined = current
            else:
                combined = _ImportNamespaceWrites(
                    combined.modules | current.modules,
                    combined.dependencies | current.dependencies,
                    combined.incomplete or current.incomplete,
                )
        return combined

    def nominal_membership_is_dynamic(self, symbol: SymbolRef) -> bool:
        if symbol.module not in self._namespace_mutation:
            unit = self.source_unit(symbol.module)
            self._namespace_mutation[symbol.module] = (
                unit is None
                or unit.tree is None
                or dynamic_namespace_access(
                    walk_ast(unit.tree), ImportIndex.from_tree(unit.tree), parent_map(unit.tree)
                )
            )
        if self._namespace_mutation[symbol.module]:
            return True
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_escaped_nominal_classes" not in vars(self)
            and len(self._escaped_symbol_cache) < _SCOPED_DYNAMIC_THRESHOLD
        ):
            if (cached := self._escaped_symbol_cache.get(symbol)) is None:
                cached = self._scoped_nominal_is_escaped(symbol)
                self._escaped_symbol_cache[symbol] = cached
            return cached
        return symbol in self._escaped_nominal_classes

    def _scoped_nominal_is_escaped(self, symbol: SymbolRef) -> bool:
        if self._class_summary(symbol) is None:
            return False
        candidates = frozenset({symbol})
        scoped = self._scoped_units_and_namespaces(candidates, scope=_UnitScope.ALL)
        if self._value_origins_incomplete:
            return True
        has_opaque_candidate = False
        for unit in scoped.units:
            if (tree := unit.tree) is None:
                continue
            imports = _runtime_import_origins(unit) if unit.module is None else self._runtime_origins_for(unit.module)
            roots = self._scoped_nominal_unit_roots(unit, imports, symbol, candidates, scoped.namespaces)
            if roots is not None and (not roots or roots.isdisjoint(_tree_names(tree))):
                continue
            cached_uses = self._escape_uses_for_tree(tree)
            if (
                self._uses_escape_symbol(
                    unit,
                    imports,
                    _select_escape_uses(cached_uses.all_normal, cached_uses.normal_by_root, roots),
                    symbol,
                    candidates,
                    scoped.namespaces,
                )
                or self._value_origins_incomplete
            ):
                return True
            if not has_opaque_candidate and self._uses_escape_symbol(
                unit,
                imports,
                _select_escape_uses(cached_uses.all_opaque_only, cached_uses.opaque_only_by_root, roots),
                symbol,
                candidates,
                scoped.namespaces,
            ):
                has_opaque_candidate = True
        return (has_opaque_candidate and self._runtime_type_providers_opaque) or self._value_origins_incomplete

    def _escape_uses_for_tree(self, tree: ast.Module) -> _UnitEscapeUses:
        if (cached := self._unit_escape_uses.get(tree)) is not None:
            return cached
        collected = _collect_unit_escape_uses(tree, self._type_providers.get(tree))
        if collected.type_providers is not None and tree not in self._type_providers:
            self._type_providers[tree] = collected.type_providers
        self._unit_escape_uses[tree] = collected.uses
        return collected.uses

    def _scoped_nominal_unit_roots(
        self,
        unit: SourceUnit,
        imports: Mapping[str, frozenset[SymbolRef]],
        symbol: SymbolRef,
        candidates: AbstractSet[SymbolRef],
        namespaces: Mapping[str, frozenset[SymbolRef]],
    ) -> frozenset[str] | None:
        if unit.module is None or "*" in imports or self._value_origins_incomplete:
            return None
        local_roots: set[str] = set()
        if unit.module == symbol.module:
            local_roots.add(symbol.name.split(".", 1)[0])
        for namespace, targets in namespaces.items():
            if targets:
                parent, _, leaf = namespace.rpartition(".")
                if parent == unit.module:
                    local_roots.add(leaf)
        local_roots.update(
            name
            for name, origins in imports.items()
            if self._scoped_value_targets(iter(origins), candidates, namespaces)
        )
        return None if self._value_origins_incomplete else frozenset(local_roots)

    def _uses_escape_symbol(  # ruff: ignore[too-many-positional-parameters] -- internal scoped escape check shares resolved unit context.
        self,
        unit: SourceUnit,
        imports: Mapping[str, frozenset[SymbolRef]],
        uses: Iterable[_ClassValueUse],
        symbol: SymbolRef,
        candidates: AbstractSet[SymbolRef],
        namespaces: Mapping[str, frozenset[SymbolRef]],
    ) -> bool:
        for use in uses:
            targets = self._scoped_value_targets(
                _possible_class_symbols(unit, use.reference, imports), candidates, namespaces
            )
            if any(
                target == symbol or (use.namespace_value and symbol in namespaces.get(_qualified_symbol(target), ()))
                for target in targets
            ):
                return True
        return False

    def _runtime_origins_for(self, module: str) -> Mapping[str, frozenset[SymbolRef]]:
        if "_runtime_origins" in vars(self):
            return self._runtime_origins.get(module, _EMPTY_RUNTIME_ORIGINS)
        if (cached := self._runtime_origins_cache.get(module)) is not None:
            return cached
        entries = self._units_by_module.get(module)
        if not entries:
            self._runtime_origins_cache[module] = _EMPTY_RUNTIME_ORIGINS
            return _EMPTY_RUNTIME_ORIGINS
        bindings: dict[str, set[SymbolRef]] = {}
        for _, unit in entries:
            if unit.tree is None:
                continue
            for name, targets in _runtime_import_origins(unit).items():
                bindings.setdefault(name, set()).update(targets)
        result = (
            MappingProxyType({name: frozenset(targets) for name, targets in bindings.items()})
            if bindings
            else _EMPTY_RUNTIME_ORIGINS
        )
        self._runtime_origins_cache[module] = result
        return result

    @cached_property
    def _escaped_nominal_classes(self) -> frozenset[SymbolRef]:
        escaped: set[SymbolRef] = set()
        namespaces = self._runtime_namespaces
        if self._value_origins_incomplete:
            return frozenset(self._classes)
        for unit in self._units.values():
            if len(escaped) == len(self._classes):
                break
            escaped.update(self._unit_escaped_classes(unit, namespaces, already_escaped=escaped))
            if self._value_origins_incomplete:
                return frozenset(self._classes)
        return frozenset(escaped)

    @cached_property
    def _runtime_origins(self) -> Mapping[str, Mapping[str, frozenset[SymbolRef]]]:
        origins: dict[str, dict[str, set[SymbolRef]]] = {}
        for unit in self._units.values():
            if unit.module is None or unit.tree is None:
                continue
            bindings = origins.setdefault(unit.module, {})
            for name, targets in _runtime_import_origins(unit).items():
                bindings.setdefault(name, set()).update(targets)
        return MappingProxyType(
            {
                module: MappingProxyType({name: frozenset(targets) for name, targets in bindings.items()})
                for module, bindings in origins.items()
            }
        )

    @cached_property
    def _runtime_namespaces(self) -> Mapping[str, frozenset[SymbolRef]]:
        values = {name: set(targets) for name, targets in _class_namespaces(self._classes).items()}
        for module in self._runtime_origins:
            for prefix in _module_prefixes(module):
                values.setdefault(prefix, set())
        links: dict[str, set[str]] = {}
        for module, bindings in self._runtime_origins.items():
            for origin in chain.from_iterable(bindings.values()):
                for target in self._canonical_value_symbols(origin):
                    _link_namespace_value(module, target, self._classes, values, links)
                if self._value_origins_incomplete:
                    return _namespace_closure(values, links)
        return _namespace_closure(values, links)

    def _canonical_value_symbols(self, symbol: SymbolRef) -> tuple[SymbolRef, ...]:
        if self._value_origins_incomplete:
            return ()
        if not self._has_value_origin(symbol):
            return (symbol,)
        cached = self._canonical_values.get(symbol)
        if cached is None:
            cached = tuple(self._value_symbol_origins(symbol))
            self._canonical_values[symbol] = cached
        return cached

    def _module_may_import_name_or_star(self, module: str, name: str) -> bool:
        if "_runtime_origins" in vars(self):
            bindings = self._runtime_origins.get(module, _EMPTY_RUNTIME_ORIGINS)
            return bool(bindings.get(name) or bindings.get("*"))
        if (cached := self._runtime_origins_cache.get(module)) is not None:
            return bool(cached.get(name) or cached.get("*"))
        entries = self._units_by_module.get(module)
        if not entries:
            return False
        return any(_unit_may_import_name_or_star(unit, name) for _, unit in entries)

    def _has_value_origin(self, symbol: SymbolRef) -> bool:
        if self._module_has_import_origin(symbol.module, symbol.name):
            return True
        if symbol.module not in self._bound_value_prefixes:
            parts = symbol.module.split(".")
            bound = False
            for size in range(len(parts) - 1, 0, -1):
                if self._module_has_import_origin(".".join(parts[:size]), parts[size]):
                    bound = True
                    break
            self._bound_value_prefixes[symbol.module] = bound
        return self._bound_value_prefixes[symbol.module]

    def _module_has_import_origin(self, module: str, name: str) -> bool:
        if not self._module_may_import_name_or_star(module, name):
            return False
        bindings = self._runtime_origins_for(module)
        return bool(bindings.get(name) or bindings.get("*"))

    def _value_symbol_origins(self, symbol: SymbolRef) -> Iterator[SymbolRef]:
        pending: list[tuple[SymbolRef, Mapping[tuple[str, str], int]]] = [(symbol, {})]
        remaining = _MAX_VALUE_ORIGIN_STATES
        while pending:
            if remaining == 0:
                self._value_origins_incomplete = True
                return
            remaining -= 1
            current, seen = pending.pop()
            yield current
            parts = _qualified_symbol(current).split(".")
            for size in range(len(parts) - 1, 0, -1):
                module, name = ".".join(parts[:size]), parts[size]
                suffix = parts[size + 1 :]
                previous = seen.get((module, name))
                if (previous is not None and len(suffix) >= previous) or not self._module_may_import_name_or_star(
                    module, name
                ):
                    continue
                bindings = self._runtime_origins_for(module)
                origins = bindings.get(name, ())
                stars = bindings.get("*", ())
                if not origins and not stars:
                    continue
                next_trace = {**seen, (module, name): len(suffix)}
                pending.extend((_symbol_with_suffix(origin, suffix), next_trace) for origin in origins)
                pending.extend((_symbol_with_suffix(origin, [name, *suffix]), next_trace) for origin in stars)

    def _unit_escaped_classes(
        self,
        unit: SourceUnit,
        namespaces: Mapping[str, frozenset[SymbolRef]],
        *,
        already_escaped: AbstractSet[SymbolRef] = frozenset(),
    ) -> frozenset[SymbolRef]:
        if unit.tree is None:
            return frozenset()
        shared = share_module(unit.tree)
        escaped = set(already_escaped)
        imports = self._runtime_origins[unit.module] if unit.module is not None else _runtime_import_origins(unit)
        roots = self._unit_value_roots(unit, imports, namespaces, already_escaped=escaped)
        if roots is not None and (not roots or roots.isdisjoint(_tree_names(unit.tree))):
            return frozenset(escaped)
        for use in _runtime_class_value_uses(
            shared.tree,
            roots=roots,
            opaque_type_providers=self._runtime_type_providers_opaque,
            type_providers=self._type_providers.get(unit.tree),
        ):
            targets = self._owned_value_targets(
                _possible_class_symbols(unit, use.reference, imports), namespaces, already_escaped=escaped
            )
            if not targets or use.type_or_constructor:
                continue
            for symbol in targets:
                if symbol in self._classes:
                    escaped.add(symbol)
                if use.namespace_value:
                    escaped.update(namespaces.get(_qualified_symbol(symbol), ()))
        return frozenset(escaped)

    @cached_property
    def _runtime_type_providers_opaque(self) -> bool:
        if "_runtime_origins" in vars(self):
            return self._runtime_type_providers_opaque_eager()
        return self._runtime_type_providers_opaque_scoped()

    def _runtime_type_providers_opaque_eager(self) -> bool:
        namespaces = self._runtime_type_provider_namespaces
        if self._value_origins_incomplete:
            return True
        for unit in self._units.values():
            if unit.tree is None:
                continue
            roots = self._unit_type_provider_roots(unit, namespaces)
            if self._value_origins_incomplete:
                return True
            if not roots:
                continue
            facts = _type_provider_facts(unit.tree, known_roots=roots)
            self._type_providers[unit.tree] = facts
            if facts.opaque:
                return True
        return False

    def _runtime_type_providers_opaque_scoped(self) -> bool:
        token_index = self._import_token_index_for(_UnitScope.ALL)
        if self._star_units_make_type_providers_opaque(token_index.star_units):
            return True
        providers = set(_TYPE_PROVIDER_NAMESPACES)
        matched_units: dict[Path, SourceUnit] = {}
        checked_roots: dict[Path, frozenset[str]] = {}
        watched_modules: set[str] = set()
        watched_leaves: set[str] = set(_TYPE_PROVIDER_IMPORT_SEEDS)
        checked_leaves: set[str] = set()
        star_paths = frozenset(unit.path for unit in token_index.star_units)
        non_ascii_paths = frozenset(unit.path for unit in token_index.non_ascii_units)
        initial_wave = True
        while True:
            if (new_leaves := watched_leaves - checked_leaves) or initial_wave:
                checked_leaves.update(new_leaves)
                wave = self._collect_type_provider_wave(
                    token_index,
                    matched_units,
                    new_leaves,
                    initial_wave=initial_wave,
                    star_paths=star_paths,
                    non_ascii_paths=non_ascii_paths,
                )
                initial_wave = False
                if self._check_type_provider_wave(wave, providers, checked_roots, watched_modules, watched_leaves):
                    return True
                continue
            grew = self._recheck_type_provider_units(
                matched_units, providers, checked_roots, watched_modules, watched_leaves
            )
            if grew is None:
                return True
            if not grew:
                return False

    def _star_units_make_type_providers_opaque(self, star_units: Sequence[SourceUnit]) -> bool:
        for unit in star_units:
            if unit.tree is not None and self._star_unit_touches_type_provider(unit):
                if self._value_origins_incomplete:
                    return True
                facts = _type_provider_facts(unit.tree, known_roots=frozenset({"*"}))
                self._type_providers[unit.tree] = facts
                if facts.opaque:
                    return True
        return False

    def _star_unit_touches_type_provider(self, unit: SourceUnit) -> bool:
        imports = _runtime_import_origins(unit) if unit.module is None else self._runtime_origins_for(unit.module)
        if self._imports_touch_direct_type_provider(imports):
            return True
        return any(
            star_target.module in _TYPE_PROVIDER_NAMESPACES
            or self._imports_touch_direct_type_provider(self._runtime_origins_for(star_target.module))
            for star_target in imports.get("*", ())
        )

    def _imports_touch_direct_type_provider(self, imports: Mapping[str, frozenset[SymbolRef]]) -> bool:
        for targets in imports.values():
            for origin in targets:
                for canonical in self._canonical_value_symbols(origin):
                    if _type_provider_origin(canonical):
                        return True
                if self._value_origins_incomplete:
                    return True
        return False

    def _collect_type_provider_wave(
        self,
        token_index: _ImportTokenIndex,
        matched_units: dict[Path, SourceUnit],
        new_leaves: AbstractSet[str],
        *,
        initial_wave: bool,
        star_paths: frozenset[Path],
        non_ascii_paths: frozenset[Path],
    ) -> list[SourceUnit]:
        candidates: list[SourceUnit] = []
        seen: set[Path] = set()

        def consider(unit: SourceUnit) -> None:
            if unit.path in matched_units or unit.path in seen:
                return
            seen.add(unit.path)
            if (
                initial_wave
                and unit.path not in star_paths
                and unit.path not in non_ascii_paths
                and not _unit_may_directly_import_type_provider(unit)
            ):
                return
            matched_units[unit.path] = unit
            candidates.append(unit)

        for token in new_leaves:
            for unit in token_index.by_token.get(token, ()):
                consider(unit)
        if initial_wave:
            for unit in token_index.star_units:
                consider(unit)
        for unit in _non_ascii_matching_units(token_index.non_ascii_units, new_leaves, matched_units):
            consider(unit)
        return candidates

    def _check_type_provider_wave(
        self,
        wave: Sequence[SourceUnit],
        providers: set[str],
        checked_roots: dict[Path, frozenset[str]],
        watched_modules: set[str],
        watched_leaves: set[str],
    ) -> bool:
        for unit in wave:
            if unit.tree is None:
                continue
            roots = self._scoped_type_provider_roots(unit, providers)
            if self._value_origins_incomplete:
                return True
            if not roots:
                continue
            checked_roots[unit.path] = roots
            facts = _type_provider_facts(unit.tree, known_roots=roots)
            self._type_providers[unit.tree] = facts
            if facts.opaque:
                return True
            if unit.module is not None:
                providers.update(_module_prefixes(unit.module))
                _record_watched_links(unit.module, roots, watched_modules, watched_leaves)
        return False

    def _recheck_type_provider_units(
        self,
        matched_units: Mapping[Path, SourceUnit],
        providers: set[str],
        checked_roots: dict[Path, frozenset[str]],
        watched_modules: set[str],
        watched_leaves: set[str],
    ) -> bool | None:
        grew = False
        for unit in matched_units.values():
            if unit.tree is None:
                continue
            roots = self._scoped_type_provider_roots(unit, providers)
            if self._value_origins_incomplete:
                return None
            if roots <= checked_roots.get(unit.path, frozenset()):
                continue
            checked_roots[unit.path] = roots
            facts = _type_provider_facts(unit.tree, known_roots=roots)
            self._type_providers[unit.tree] = facts
            if facts.opaque:
                return None
            if unit.module is not None:
                before = len(providers)
                providers.update(_module_prefixes(unit.module))
                if len(providers) > before or _record_watched_links(
                    unit.module, roots, watched_modules, watched_leaves
                ):
                    grew = True
        return grew

    def _scoped_type_provider_roots(self, unit: SourceUnit, namespaces: AbstractSet[str]) -> frozenset[str]:
        imports = _runtime_import_origins(unit) if unit.module is None else self._runtime_origins_for(unit.module)
        return frozenset(
            name
            for name, targets in imports.items()
            for origin in targets
            for canonical in self._canonical_value_symbols(origin)
            if _type_provider_origin(canonical) or _qualified_symbol(canonical) in namespaces
        )

    def _unit_type_provider_roots(self, unit: SourceUnit, namespaces: frozenset[str]) -> frozenset[str]:
        imports = self._runtime_origins[unit.module] if unit.module is not None else _runtime_import_origins(unit)
        return frozenset(
            name
            for name, targets in imports.items()
            for origin in targets
            for canonical in self._canonical_value_symbols(origin)
            if _type_provider_origin(canonical) or _qualified_symbol(canonical) in namespaces
        )

    @cached_property
    def _runtime_type_provider_namespaces(self) -> frozenset[str]:
        reverse: dict[str, set[str]] = {}
        providers = set(_TYPE_PROVIDER_NAMESPACES)
        for module, bindings in self._runtime_origins.items():
            prefixes = _module_prefixes(module)
            for targets in bindings.values():
                for origin in targets:
                    for canonical in self._canonical_value_symbols(origin):
                        qualified = _qualified_symbol(canonical)
                        reverse.setdefault(qualified, set()).update(prefixes)
                        if _type_provider_origin(canonical):
                            providers.add(qualified)
        return _reachable_namespaces(providers, reverse)

    @cached_property
    def _local_value_roots(self) -> Mapping[str, frozenset[str]]:
        roots: dict[str, set[str]] = {}
        for symbol in self._classes:
            roots.setdefault(symbol.module, set()).add(symbol.name.split(".", 1)[0])
        for namespace, targets in self._runtime_namespaces.items():
            if targets:
                parent, _, name = namespace.rpartition(".")
                roots.setdefault(parent, set()).add(name)
        return MappingProxyType({module: frozenset(names) for module, names in roots.items()})

    def _unit_value_roots(
        self,
        unit: SourceUnit,
        imports: Mapping[str, frozenset[SymbolRef]],
        namespaces: Mapping[str, frozenset[SymbolRef]],
        *,
        already_escaped: AbstractSet[SymbolRef],
    ) -> frozenset[str] | None:
        if unit.module is None or "*" in imports or self._value_origins_incomplete:
            return None
        roots = set(self._local_value_roots.get(unit.module, ()))
        roots.update(
            name
            for name, origins in imports.items()
            if self._owned_value_targets(iter(origins), namespaces, already_escaped=already_escaped)
        )
        return None if self._value_origins_incomplete else frozenset(roots)

    def _owned_value_targets(
        self,
        symbols: Iterator[SymbolRef],
        namespaces: Mapping[str, frozenset[SymbolRef]],
        *,
        already_escaped: AbstractSet[SymbolRef] = frozenset(),
    ) -> tuple[SymbolRef, ...]:
        return tuple(
            target
            for symbol in symbols
            for target in self._canonical_value_symbols(symbol)
            if (target in self._classes and target not in already_escaped)
            or not namespaces.get(_qualified_symbol(target), frozenset()).issubset(already_escaped)
        )

    def constructor_consumers(self, unit: SourceUnit, name: str) -> frozenset[tuple[Path, str]]:
        if unit.module is None:
            return frozenset()
        target = SymbolRef(unit.module, name)
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_constructor_consumers" not in vars(self)
            and len(self._constructor_consumers_by_symbol) < _SCOPED_SUBCLASS_THRESHOLD
        ):
            if (cached := self._constructor_consumers_by_symbol.get(target)) is None:
                cached = self._scoped_constructor_consumers(target)
                self._constructor_consumers_by_symbol[target] = cached
            return cached
        return self._constructor_consumers.get(target, frozenset())

    def _scoped_constructor_consumers(self, target: SymbolRef) -> frozenset[tuple[Path, str]]:
        owners: set[tuple[Path, str]] = set()
        tokens = (target.name, "class", "__init__")
        for candidate in self._units.values():
            if not _unit_may_contain_all_tokens(candidate, tokens) or candidate.tree is None:
                continue
            for symbol, owner in _unit_constructor_consumers(candidate, candidate.tree):
                if symbol == target:
                    owners.add((candidate.path, owner))
        return frozenset(owners)

    @cached_property
    def _constructor_consumers(self) -> Mapping[SymbolRef, frozenset[tuple[Path, str]]]:
        consumers: dict[SymbolRef, set[tuple[Path, str]]] = {}
        for candidate in self._units.values():
            if candidate.source.isascii() and ("class" not in candidate.source or "__init__" not in candidate.source):
                continue
            if candidate.tree is None:
                continue
            for symbol, owner in _unit_constructor_consumers(candidate, candidate.tree):
                consumers.setdefault(symbol, set()).add((candidate.path, owner))
        return MappingProxyType({symbol: frozenset(owners) for symbol, owners in consumers.items()})

    @cached_property
    def _owned_modules(self) -> frozenset[str]:
        return frozenset(module for module, entries in self._units_by_module.items() if len(entries) == 1)

    def constructor_operations(self, unit: SourceUnit, name: str) -> frozenset[tuple[Path, str]]:
        if unit.module is None:
            return frozenset()
        target = SymbolRef(unit.module, name)
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_constructor_operations" not in vars(self)
            and len(self._constructor_operations_by_symbol) < _SCOPED_SUBCLASS_THRESHOLD
        ):
            if (cached := self._constructor_operations_by_symbol.get(target)) is None:
                cached = self._scoped_constructor_operations(target)
                self._constructor_operations_by_symbol[target] = cached
            return cached
        return self._constructor_operations.get(target, frozenset())

    def _scoped_constructor_operations(self, target: SymbolRef) -> frozenset[tuple[Path, str]]:
        owned_modules = self._owned_modules
        if target.module not in owned_modules or self._class_summary(target) is None:
            return frozenset()
        calls: set[tuple[Path, str]] = set()
        tokens = (target.name, "def", ".")
        for candidate in self._units.values():
            if (
                candidate.module not in owned_modules
                or not _unit_may_contain_all_tokens(candidate, tokens)
                or self.is_generated_unit(candidate)
                or (tree := candidate.tree) is None
            ):
                continue
            for symbol, operation in _unit_constructor_operations(candidate, tree, owned_modules):
                if symbol == target:
                    calls.add((candidate.path, operation))
        return frozenset(calls)

    @cached_property
    def _constructor_operations(self) -> Mapping[SymbolRef, frozenset[tuple[Path, str]]]:
        owned_modules = self._owned_modules
        operations: dict[SymbolRef, set[tuple[Path, str]]] = {}
        for unit in self._units.values():
            if unit.module not in owned_modules or unit.tree is None or self.is_generated_unit(unit):
                continue
            for symbol, operation in _unit_constructor_operations(unit, unit.tree, owned_modules):
                if symbol in self._classes:
                    operations.setdefault(symbol, set()).add((unit.path, operation))
        return MappingProxyType({symbol: frozenset(calls) for symbol, calls in operations.items()})

    def direct_subclasses(self, unit: SourceUnit, name: str) -> frozenset[tuple[Path, str]]:
        if unit.module is None:
            return frozenset()
        target = SymbolRef(unit.module, name)
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_direct_subclasses" not in vars(self)
            and len(self._direct_subclasses_by_symbol) < _SCOPED_SUBCLASS_THRESHOLD
        ):
            if (cached := self._direct_subclasses_by_symbol.get(target)) is None:
                cached = self._scoped_direct_subclasses(target)
                self._direct_subclasses_by_symbol[target] = cached
            return cached
        return self._direct_subclasses.get(target, frozenset())

    def _scoped_direct_subclasses(self, target: SymbolRef) -> frozenset[tuple[Path, str]]:
        owners: set[tuple[Path, str]] = set()
        tokens = (target.name, "class")
        for candidate in self._units.values():
            if not _unit_may_contain_all_tokens(candidate, tokens) or candidate.tree is None:
                continue
            for node in candidate.tree.body:
                if isinstance(node, ast.ClassDef) and any(
                    _direct_base_symbol(candidate, base) == target for base in node.bases
                ):
                    owners.add((candidate.path, node.name))
        return frozenset(owners)

    def may_be_subclassed(self, unit: SourceUnit, name: str) -> bool:
        if unit.module is None:
            return True
        target = SymbolRef(unit.module, name)
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_potential_bases" not in vars(self)
            and len(self._may_be_subclassed_cache) < _SCOPED_SUBCLASS_THRESHOLD
        ):
            if (cached := self._may_be_subclassed_cache.get(target)) is None:
                cached = self._scoped_may_be_subclassed(target)
                self._may_be_subclassed_cache[target] = cached
            return cached or not self.value_origins_complete
        return target in self._potential_bases or not self.value_origins_complete

    def _scoped_may_be_subclassed(self, target: SymbolRef) -> bool:
        if self._class_summary(target) is None:
            return False
        known_names: set[str] = {target.name}
        frontier: set[str] = {target.name}
        while frontier:
            tokens = tuple(frontier)
            next_frontier: set[str] = set()
            for candidate in self.source_units:
                if not _unit_may_contain_any_token(candidate, tokens) or (tree := candidate.tree) is None:
                    continue
                next_frontier.update(_collect_import_aliases(tree, frontier, known_names))
                if self._tree_subclasses_target(candidate, tree, known_names, target):
                    return True
            frontier = next_frontier
        return not self.value_origins_complete

    def _tree_subclasses_target(
        self,
        candidate: SourceUnit,
        tree: ast.Module,
        known_names: AbstractSet[str],
        target: SymbolRef,
    ) -> bool:
        imports = (
            _runtime_import_origins(candidate)
            if candidate.module is None
            else self._runtime_origins_for(candidate.module)
        )
        for reference in _potential_base_references(tree):
            if _tail(reference) not in known_names:
                continue
            for origin in _possible_class_symbols(candidate, reference, imports):
                canonical = self._canonical_value_symbols(origin)
                if not self.value_origins_complete or target in canonical:
                    return True
        return False

    @cached_property
    def _potential_bases(self) -> frozenset[SymbolRef]:
        bases: set[SymbolRef] = set()
        for unit in self.source_units:
            if unit.tree is None:
                continue
            imports = _runtime_import_origins(unit) if unit.module is None else self._runtime_origins[unit.module]
            for reference in _potential_base_references(unit.tree):
                for origin in _possible_class_symbols(unit, reference, imports):
                    bases.update(self._classes.keys() & self._canonical_value_symbols(origin))
            if not self.value_origins_complete:
                return frozenset()
        return frozenset(bases)

    @cached_property
    def _direct_subclasses(self) -> Mapping[SymbolRef, frozenset[tuple[Path, str]]]:
        subclasses: dict[SymbolRef, set[tuple[Path, str]]] = {}
        for candidate in self._units.values():
            if "class" not in candidate.source or candidate.tree is None:
                continue
            for node in candidate.tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                for base in node.bases:
                    if (symbol := _direct_base_symbol(candidate, base)) is not None:
                        subclasses.setdefault(symbol, set()).add((candidate.path, node.name))
        return MappingProxyType({symbol: frozenset(owners) for symbol, owners in subclasses.items()})

    def typed_class_consumers(self, unit: SourceUnit, name: str) -> frozenset[tuple[Path, str]]:
        if unit.module is None:
            return frozenset()
        target = SymbolRef(unit.module, name)
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_typed_class_consumers" not in vars(self)
            and len(self._typed_class_consumers_by_symbol) < _SCOPED_SUBCLASS_THRESHOLD
        ):
            if (cached := self._typed_class_consumers_by_symbol.get(target)) is None:
                cached = self._scoped_typed_class_consumers(target)
                self._typed_class_consumers_by_symbol[target] = cached
            return cached
        return self._typed_class_consumers.get(target, frozenset())

    def _scoped_typed_class_consumers(self, target: SymbolRef) -> frozenset[tuple[Path, str]]:
        owners: set[tuple[Path, str]] = set()
        tokens = ("class", target.name)
        for candidate in self._units.values():
            if not _unit_may_contain_all_tokens(candidate, tokens) or candidate.tree is None:
                continue
            for owner in candidate.tree.body:
                if isinstance(owner, ast.ClassDef) and target in _class_typed_dependencies(candidate, owner):
                    owners.add((candidate.path, owner.name))
        return frozenset(owners)

    @cached_property
    def _typed_class_consumers(self) -> Mapping[SymbolRef, frozenset[tuple[Path, str]]]:
        consumers: dict[SymbolRef, set[tuple[Path, str]]] = {}
        for candidate in self._units.values():
            if "class" not in candidate.source or candidate.tree is None:
                continue
            for owner in candidate.tree.body:
                if isinstance(owner, ast.ClassDef):
                    for symbol in _class_typed_dependencies(candidate, owner):
                        consumers.setdefault(symbol, set()).add((candidate.path, owner.name))
        return MappingProxyType({symbol: frozenset(owners) for symbol, owners in consumers.items()})

    @cached_property
    def _mock_specs(self) -> Mapping[SymbolRef, frozenset[Path]]:
        specs: dict[SymbolRef, set[Path]] = {}
        for candidate in self._units.values():
            if candidate.source.isascii() and "mock" not in candidate.source:
                continue
            if candidate.tree is None or not _imports_unittest_mock(candidate):
                continue
            for call in walk_ast(candidate.tree):
                if isinstance(call, ast.Call):
                    for target in _mock_spec_targets(candidate, call):
                        specs.setdefault(target, set()).add(candidate.path)
        return MappingProxyType({target: frozenset(paths) for target, paths in specs.items()})

    def test_mock_specs(self, unit: SourceUnit, name: str) -> frozenset[Path]:
        if unit.module is None:
            return frozenset()
        target = SymbolRef(unit.module, name)
        if (
            not self._sealed
            and len(self._units) > _SMALL_PROJECT_UNIT_THRESHOLD
            and "_mock_specs" not in vars(self)
            and len(self._mock_specs_by_symbol) < _SCOPED_SUBCLASS_THRESHOLD
        ):
            if (cached := self._mock_specs_by_symbol.get(target)) is None:
                cached = self._scoped_mock_specs(target)
                self._mock_specs_by_symbol[target] = cached
            return cached
        return self._mock_specs.get(target, frozenset())

    def _scoped_mock_specs(self, target: SymbolRef) -> frozenset[Path]:
        paths: set[Path] = set()
        tokens = ("mock", target.name)
        for candidate in self._units.values():
            if not _unit_may_contain_all_tokens(candidate, tokens):
                continue
            if candidate.tree is None or not _imports_unittest_mock(candidate):
                continue
            for call in walk_ast(candidate.tree):
                if isinstance(call, ast.Call) and target in _mock_spec_targets(candidate, call):
                    paths.add(candidate.path)
        return frozenset(paths)

    def class_inherits_from(self, unit: SourceUnit, name: str, qualified_bases: frozenset[str]) -> bool:
        if unit.module is None:
            return False
        pending = [SymbolRef(unit.module, name)]
        seen: set[SymbolRef] = set()
        while pending:
            symbol = pending.pop()
            if symbol in seen:
                continue
            seen.add(symbol)
            summary = self._class_summary(symbol)
            if summary is None:
                continue
            for base in summary.bases:
                if f"{base.module}.{base.name}" in qualified_bases:
                    return True
                pending.append(base)
        return False

    def ancestors(self, symbol: SymbolRef) -> Iterator[SymbolRef]:
        pending = [symbol]
        seen = {symbol}
        while pending:
            summary = self._class_summary(pending.pop())
            for base in summary.bases if summary is not None else ():
                if base not in seen:
                    seen.add(base)
                    pending.append(base)
                    yield base

    def symbol_inherits_builtin(self, symbol: SymbolRef, builtin_names: AbstractSet[str]) -> bool:
        pending = [symbol]
        seen: set[SymbolRef] = set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            summary = self._class_summary(current)
            if summary is None:
                continue
            for base in summary.bases:
                if self._class_summary(base) is None and base.module == current.module and base.name in builtin_names:
                    return True
                pending.append(base)
        return False


def _class_namespaces(classes: Mapping[SymbolRef, ClassSummary]) -> dict[str, frozenset[SymbolRef]]:
    namespaces: dict[str, set[SymbolRef]] = {}
    for symbol in classes:
        parts = symbol.module.split(".")
        for size in range(1, len(parts) + 1):
            namespaces.setdefault(".".join(parts[:size]), set()).add(symbol)
    return {name: frozenset(symbols) for name, symbols in namespaces.items()}


def _module_prefixes(module: str) -> tuple[str, ...]:
    parts = module.split(".")
    return tuple(".".join(parts[:size]) for size in range(1, len(parts) + 1))


def _symbol_with_suffix(symbol: SymbolRef, suffix: Sequence[str]) -> SymbolRef:
    parts = [*_qualified_symbol(symbol).split("."), *suffix]
    return SymbolRef(".".join(parts[:-1]), parts[-1])


def _link_namespace_value(
    module: str,
    target: SymbolRef,
    classes: Mapping[SymbolRef, ClassSummary],
    values: Mapping[str, set[SymbolRef]],
    links: dict[str, set[str]],
) -> None:
    qualified = _qualified_symbol(target)
    for prefix in _module_prefixes(module):
        if target in classes:
            values[prefix].add(target)
        if qualified in values:
            links.setdefault(prefix, set()).add(qualified)


def _namespace_closure(
    values: Mapping[str, set[SymbolRef]], links: Mapping[str, set[str]]
) -> Mapping[str, frozenset[SymbolRef]]:
    changed = True
    while changed:
        changed = False
        for namespace, targets in links.items():
            before = len(values[namespace])
            for target in targets:
                values[namespace].update(values[target])
            changed = changed or len(values[namespace]) != before
    return MappingProxyType({name: frozenset(targets) for name, targets in values.items()})


def _import_namespace_write_facts(
    units: Mapping[Path, SourceUnit],
    runtime_origins: Mapping[str, Mapping[str, frozenset[SymbolRef]]],
    resolve: Callable[[SymbolRef], tuple[SymbolRef, ...] | None],
) -> Mapping[str, _ImportNamespaceWrites]:
    facts: dict[str, _ImportNamespaceWrites] = {}
    for unit in units.values():
        if unit.module is None or unit.tree is None:
            continue
        current = _unit_import_namespace_writes(unit, runtime_origins.get(unit.module, {}), resolve)
        previous = facts.get(unit.module)
        if previous is not None:
            current = _ImportNamespaceWrites(
                previous.modules | current.modules,
                previous.dependencies | current.dependencies,
                previous.incomplete or current.incomplete,
            )
        facts[unit.module] = current
    return MappingProxyType(facts)


def _unit_import_namespace_writes(
    unit: SourceUnit,
    origins: Mapping[str, frozenset[SymbolRef]],
    resolve: Callable[[SymbolRef], tuple[SymbolRef, ...] | None],
) -> _ImportNamespaceWrites:
    targets: set[str] = set()
    incomplete = False
    if unit.tree is not None:
        for node in walk_ast(unit.tree):
            reference = _namespace_write_owner(node)
            if reference is None:
                continue
            for origin in _possible_class_symbols(unit, reference, origins):
                resolved = resolve(origin)
                if resolved is None:
                    incomplete = True
                else:
                    targets.update(symbol.module or symbol.name for symbol in resolved)
    return _ImportNamespaceWrites(frozenset(targets), _runtime_dependency_modules(unit), incomplete)


def _namespace_write_owner(node: ast.AST) -> ast.Name | ast.Attribute | None:
    owner: ast.expr | None = None
    match node:
        case ast.Attribute(value=value, ctx=ast.Store() | ast.Del()):
            owner = value
        case ast.Call(func=ast.Name(id="setattr" | "delattr"), args=[value, _, *_]):
            owner = value
        case _:
            pass
    return owner if isinstance(owner, ast.Name | ast.Attribute) else None


def _runtime_dependency_modules(unit: SourceUnit) -> frozenset[str]:
    if unit.tree is None:
        return frozenset()
    package = (unit.module or "") if unit.path.name == "__init__.py" else (unit.module or "").rpartition(".")[0]
    dependencies: set[str] = set()
    for statement in import_statements(unit.tree):
        match statement:
            case ast.Import(names=aliases):
                for alias in aliases:
                    dependencies.update(_module_prefixes(alias.name))
            case ast.ImportFrom(module=module, level=level, names=aliases):
                target = _relative_module(package, level, module)
                if target is None:
                    continue
                dependencies.update(_module_prefixes(target))
                dependencies.update(f"{target}.{alias.name}" for alias in aliases if alias.name != "*")
    return frozenset(dependencies)


def _runtime_import_origins(
    unit: SourceUnit, *, node_index: NodeIndex | None = None
) -> dict[str, frozenset[SymbolRef]]:
    origins: dict[str, set[SymbolRef]] = {name: {symbol} for name, symbol in unit.imports.items()}
    if unit.tree is not None:
        package = (unit.module or "") if unit.path.name == "__init__.py" else (unit.module or "").rpartition(".")[0]
        statements = (
            nodes(unit.tree, ast.Import, ast.ImportFrom, index=node_index)
            if node_index is not None
            else import_statements(unit.tree)
        )
        for node in statements:
            for name, symbol in _statement_import_origins(node, package).items():
                origins.setdefault(name, set()).add(symbol)
    return {name: frozenset(symbols) for name, symbols in origins.items()}


def _statement_import_origins(node: ast.Import | ast.ImportFrom, package: str) -> dict[str, SymbolRef]:
    imported: dict[str, SymbolRef] = {}
    _record_import(node, package, imported)
    if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names):
        target = _relative_module(package, node.level, node.module)
        if target is not None:
            imported["*"] = SymbolRef(target, "")
    return imported


def _possible_class_symbols(
    unit: SourceUnit, reference: ast.Name | ast.Attribute, imports: Mapping[str, frozenset[SymbolRef]]
) -> Iterator[SymbolRef]:
    resolved = ProjectIndexSet.resolve(unit, reference)
    if resolved is not None:
        yield resolved
    yield from _imported_class_symbols(reference, imports)


def _imported_class_symbols(
    reference: ast.Name | ast.Attribute, imports: Mapping[str, Sequence[SymbolRef] | AbstractSet[SymbolRef]]
) -> Iterator[SymbolRef]:
    attributes: list[str] = []
    root: ast.expr = reference
    while isinstance(root, ast.Attribute):
        attributes.append(root.attr)
        root = root.value
    if isinstance(root, ast.Name):
        suffix = tuple(reversed(attributes))
        for origin in imports.get(root.id, ()):
            yield _symbol_with_suffix(origin, suffix) if suffix else origin


def _qualified_symbol(symbol: SymbolRef) -> str:
    if not symbol.module:
        return symbol.name
    return f"{symbol.module}.{symbol.name}" if symbol.name else symbol.module


def _potential_base_references(tree: ast.Module) -> Iterator[ast.Name | ast.Attribute]:
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(bases=bases):
                expressions = bases
            case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value):
                expressions = [value]
            case _:
                continue
        for expression in expressions:
            reference = expression.value if isinstance(expression, ast.Subscript) else expression
            if isinstance(reference, ast.Name | ast.Attribute):
                yield reference


def _select_escape_uses(
    all_uses: tuple[_ClassValueUse, ...],
    by_root: Mapping[str, tuple[_ClassValueUse, ...]],
    roots: frozenset[str] | None,
) -> Iterable[_ClassValueUse]:
    if roots is None:
        return all_uses
    return (use for root in roots for use in by_root.get(root, ()))


@dataclass(frozen=True, slots=True)
class _CollectedEscapeUses:
    uses: _UnitEscapeUses
    type_providers: _TypeProviderFacts | None


def _collect_unit_escape_uses(tree: ast.Module, type_providers: _TypeProviderFacts | None) -> _CollectedEscapeUses:
    normal_by_root: dict[str, list[_ClassValueUse]] = {}
    opaque_only_by_root: dict[str, list[_ClassValueUse]] = {}
    all_normal: list[_ClassValueUse] = []
    all_opaque_only: list[_ClassValueUse] = []
    queue: deque[tuple[ast.AST, ast.AST | None, bool, bool]] = deque([(tree, None, False, False)])
    while queue:
        current, parent, in_type_normal, in_type_opaque = queue.popleft()
        if isinstance(current, ast.Subscript):
            if in_type_normal:
                if type_providers is None:
                    type_providers = _type_provider_facts(tree)
                in_type_normal = not type_providers.opaque and _proven_type_provider(
                    current.value, type_providers.imports
                )
            in_type_opaque = False
        _record_escape_use(
            current,
            parent,
            in_type_normal=in_type_normal,
            in_type_opaque=in_type_opaque,
            normal_by_root=normal_by_root,
            opaque_only_by_root=opaque_only_by_root,
            all_normal=all_normal,
            all_opaque_only=all_opaque_only,
        )
        _enqueue_escape_children(queue, current, in_type_normal=in_type_normal, in_type_opaque=in_type_opaque)
    return _CollectedEscapeUses(
        uses=_UnitEscapeUses(
            normal_by_root=MappingProxyType({k: tuple(v) for k, v in normal_by_root.items()}),
            opaque_only_by_root=MappingProxyType({k: tuple(v) for k, v in opaque_only_by_root.items()}),
            all_normal=tuple(all_normal),
            all_opaque_only=tuple(all_opaque_only),
        ),
        type_providers=type_providers,
    )


def _record_escape_use(
    current: ast.AST,
    parent: ast.AST | None,
    *,
    in_type_normal: bool,
    in_type_opaque: bool,
    normal_by_root: dict[str, list[_ClassValueUse]],
    opaque_only_by_root: dict[str, list[_ClassValueUse]],
    all_normal: list[_ClassValueUse],
    all_opaque_only: list[_ClassValueUse],
) -> None:
    if not (isinstance(current, _CLASS_VALUE_NODES) and isinstance(current.ctx, ast.Load)):
        return
    is_ctor = isinstance(parent, ast.Call) and parent.func is current
    normal_escapes = not (in_type_normal or is_ctor)
    opaque_escapes = not (in_type_opaque or is_ctor)
    if not (normal_escapes or opaque_escapes):
        return
    root_expr: ast.expr = current
    while isinstance(root_expr, ast.Attribute):
        root_expr = root_expr.value
    if not isinstance(root_expr, ast.Name):
        return
    use = _ClassValueUse(
        reference=current,
        type_or_constructor=False,
        namespace_value=not (isinstance(parent, ast.Attribute) and parent.value is current),
    )
    if normal_escapes:
        normal_by_root.setdefault(root_expr.id, []).append(use)
        all_normal.append(use)
    else:
        opaque_only_by_root.setdefault(root_expr.id, []).append(use)
        all_opaque_only.append(use)


def _enqueue_escape_children(
    queue: deque[tuple[ast.AST, ast.AST | None, bool, bool]],
    current: ast.AST,
    *,
    in_type_normal: bool,
    in_type_opaque: bool,
) -> None:
    if isinstance(current, _TYPE_CONTEXT_PARENTS):
        for child in children(current):
            next_normal = _child_type_context(parent=current, child=child, inherited=in_type_normal)
            next_opaque = (
                next_normal
                if in_type_normal == in_type_opaque
                else _child_type_context(parent=current, child=child, inherited=in_type_opaque)
            )
            queue.append((child, current, next_normal, next_opaque))
        return
    queue.extend((child, current, in_type_normal, in_type_opaque) for child in children(current))


def _runtime_class_value_uses(
    tree: ast.Module,
    *,
    roots: frozenset[str] | None = None,
    opaque_type_providers: bool = False,
    type_providers: _TypeProviderFacts | None = None,
    reference_contexts: tuple[type[ast.expr_context], ...] = (ast.Load,),
) -> Iterator[_ClassValueUse]:
    index = index_for(tree)
    contexts = _TypeContexts(
        tree, index, None if opaque_type_providers else type_providers, opaque=opaque_type_providers
    )
    for position, current in index.positioned(_CLASS_VALUE_NODES):
        if (
            not isinstance(current, _CLASS_VALUE_NODES)
            or not isinstance(current.ctx, reference_contexts)
            or not _reference_has_root(current, roots)
        ):
            continue
        parent = index.node_at(index.parent_position(position))
        yield _ClassValueUse(
            current,
            (isinstance(parent, ast.Call) and parent.func is current) or contexts.in_type(position),
            not (isinstance(parent, ast.Attribute) and parent.value is current),
        )


@final
class _TypeContexts:
    def __init__(
        self, tree: ast.Module, index: NodeIndex, type_providers: _TypeProviderFacts | None, *, opaque: bool
    ) -> None:
        self._tree = tree
        self._index = index
        self._type_providers = type_providers
        self._opaque = opaque
        self._known: dict[int, bool] = {0: False}

    def in_type(self, position: int) -> bool:
        path: list[int] = []
        while position not in self._known:
            path.append(position)
            position = self._index.parent_position(position)
        in_type = self._known[position]
        parent = self._index.node_at(position)
        for child_position in reversed(path):
            child = self._index.node_at(child_position)
            if isinstance(parent, _TYPE_CONTEXT_PARENTS):
                in_type = _child_type_context(parent=parent, child=child, inherited=in_type)
            if in_type and isinstance(child, ast.Subscript):
                in_type = self._proven(child)
            self._known[child_position] = in_type
            parent = child
        return in_type

    def _proven(self, subscript: ast.Subscript) -> bool:
        if self._opaque:
            return False
        if self._type_providers is None:
            self._type_providers = _type_provider_facts(self._tree)
        return not self._type_providers.opaque and _proven_type_provider(subscript.value, self._type_providers.imports)


def _reachable_namespaces(providers: set[str], reverse: Mapping[str, set[str]]) -> frozenset[str]:
    queue = deque(providers)
    while queue:
        current = queue.popleft()
        for namespace in reverse.get(current, ()):
            if namespace not in providers:
                providers.add(namespace)
                queue.append(namespace)
    return frozenset(providers)


def _type_provider_facts(tree: ast.Module, *, known_roots: frozenset[str] = frozenset()) -> _TypeProviderFacts:
    imports = ImportIndex.from_tree(tree)
    opaque = any(
        isinstance(statement, ast.ImportFrom) and any(alias.name == "*" for alias in statement.names)
        for statement in import_statements(tree)
    )
    return _TypeProviderFacts(imports, opaque or _type_provider_imports_escape(tree, imports, known_roots=known_roots))


def _type_provider_imports_escape(
    tree: ast.Module, imports: ImportIndex, *, known_roots: frozenset[str] = frozenset()
) -> bool:
    roots = _type_provider_roots(tree, imports) | known_roots
    if not roots:
        return False
    queue: deque[tuple[ast.AST, ast.AST | None]] = deque([(tree, None)])
    while queue:
        current, parent = queue.popleft()
        if (
            isinstance(current, _CLASS_VALUE_NODES)
            and _reference_has_root(current, roots)
            and (not isinstance(current.ctx, ast.Load) or not _safe_type_provider_reference(current, parent, imports))
        ):
            return True
        queue.extend((child, current) for child in children(current))
    return False


def _type_provider_roots(tree: ast.Module, imports: ImportIndex) -> frozenset[str]:
    roots = {
        name
        for name, binding in imports.bindings.items()
        if binding.module in _TYPE_PROVIDER_NAMESPACES
        and (binding.symbol is None or binding.symbol in _GENERIC_TYPE_PROVIDERS | _BUILTIN_TYPE_PROVIDERS)
    }
    roots.update(
        name
        for statement in import_statements(tree)
        for name, symbol in _statement_import_origins(statement, "").items()
        if _type_provider_origin(symbol)
    )
    return frozenset(roots)


def _type_provider_origin(symbol: SymbolRef) -> bool:
    return symbol.module in _TYPE_PROVIDER_NAMESPACES and (
        not symbol.name or symbol.name in _GENERIC_TYPE_PROVIDERS | _BUILTIN_TYPE_PROVIDERS
    )


def _safe_type_provider_reference(reference: ast.expr, parent: ast.AST | None, imports: ImportIndex) -> bool:
    if isinstance(reference, ast.Attribute) and reference.attr.startswith("__"):
        return False
    if imports.resolved_symbol(reference, sources=_GENERIC_TYPE_SOURCES) == "TYPE_CHECKING":
        return True
    match parent:
        case ast.Attribute(value=value) | ast.Subscript(value=value):
            return value is reference
        case ast.Call(func=function):
            return function is reference and (
                _proven_type_provider(reference, imports)
                or imports.resolved_symbol(reference, sources=_GENERIC_TYPE_SOURCES) in _TYPE_HELPER_CALLS
                or imports.resolved_symbol(reference, sources=frozenset({"builtins"})) in _BUILTIN_TYPE_PROVIDERS
            )
        case ast.ClassDef(bases=bases):
            return reference in bases
        case (
            ast.arg(annotation=annotation)
            | ast.AnnAssign(annotation=annotation)
            | ast.FunctionDef(returns=annotation)
            | ast.AsyncFunctionDef(returns=annotation)
        ):
            return annotation is reference
        case _:
            return False


def _proven_type_provider(provider: ast.expr, imports: ImportIndex) -> bool:
    if isinstance(provider, ast.Name) and provider.id in _BUILTIN_TYPE_PROVIDERS:
        return imports.builtin_is_unshadowed(provider.id)
    return imports.resolved_symbol(provider, sources=_GENERIC_TYPE_SOURCES) in _GENERIC_TYPE_PROVIDERS


_TREE_NAMES: WeakKeyDictionary[ast.Module, frozenset[str]] = WeakKeyDictionary()


def _tree_names(tree: ast.Module) -> frozenset[str]:
    names = _TREE_NAMES.get(tree)
    if names is None:
        names = _TREE_NAMES[tree] = frozenset(node.id for node in nodes(tree, ast.Name))
    return names


def _reference_has_root(reference: ast.Name | ast.Attribute, roots: frozenset[str] | None) -> bool:
    if roots is None:
        return True
    current: ast.expr = reference
    while isinstance(current, ast.Attribute):
        current = current.value
    return isinstance(current, ast.Name) and current.id in roots


def _child_type_context(*, parent: ast.AST, child: ast.AST, inherited: bool) -> bool:
    match parent:
        case ast.FunctionDef(returns=annotation) | ast.AsyncFunctionDef(returns=annotation):
            return annotation is child
        case ast.ClassDef(bases=bases):
            return child in bases
        case ast.Module() | ast.Lambda() | ast.Call():
            return False
        case ast.arg(annotation=annotation) | ast.AnnAssign(annotation=annotation):
            return inherited or annotation is child
        case _:
            return inherited


def _units(
    sources: Mapping[Path, str],
    roots: Sequence[Path] = (),
    *,
    captures: Mapping[Path, CapturedSource] | None = None,
    already_resolved: bool = False,
) -> dict[Path, SourceUnit]:
    pyproject_cache: dict[Path, bool] = {}
    init_cache: dict[Path, bool] = {}
    units: dict[Path, SourceUnit] = {}
    for path, source in sources.items():
        if not _is_index_candidate(source if source.isascii() else symbol_prefilter_source(source)):
            continue
        units[path] = SourceUnit.lazy(
            path=path,
            module=_module_name(
                path,
                roots,
                pyproject_cache=pyproject_cache,
                init_cache=init_cache,
                already_resolved=already_resolved,
            ),
            source=source,
            captured=None if captures is None else captures.get(path),
        )
    return units


def _scan_field_nominal_uses(
    units: Iterable[SourceUnit], name: str, candidates: frozenset[SymbolRef]
) -> frozenset[SymbolRef]:
    candidate_modules = frozenset(symbol.module for symbol in candidates)
    candidate_names = tuple({symbol.name for symbol in candidates})
    field_pattern = re.compile(rf"\b{re.escape(name)}\b") if name.isascii() else None
    field_bytes_pattern = re.compile(rf"\b{re.escape(name)}\b".encode("ascii")) if name.isascii() else None
    uses: set[SymbolRef] = set()
    for unit in units:
        if (
            not _nominal_field_unit_matches(
                unit, name, field_bytes_pattern, field_pattern, candidate_modules, candidate_names
            )
            or not _unit_imports_nominal(unit, candidates, candidate_modules)
            or (tree := unit.tree) is None
        ):
            continue
        for used_name, used in _named_uses(unit, tree):
            if used_name == name and used in candidates:
                uses.add(used)
    return frozenset(uses)


def _nominal_use_candidate(
    unit: SourceUnit,
    nominal_modules: frozenset[str],
    nominal_names: tuple[str, ...],
) -> bool:
    if (
        unit.module is None
        or is_test_path(unit.path)
        or is_test_support_path(unit.path)
        or "scripts" in unit.path.parts
    ):
        return False
    if unit.module in nominal_modules:
        return True
    return _unit_may_contain_any_token(unit, nominal_names)


def _nominal_field_unit_matches(  # ruff: ignore[too-many-positional-parameters] -- internal field prefilter helper.
    unit: SourceUnit,
    name: str,
    field_bytes_pattern: re.Pattern[bytes] | None,
    field_pattern: re.Pattern[str] | None,
    candidate_modules: frozenset[str],
    candidate_names: tuple[str, ...],
) -> bool:
    if not _nominal_use_candidate(unit, candidate_modules, candidate_names) or not _unit_may_contain_all_tokens(
        unit, (name,)
    ):
        return False
    if field_bytes_pattern is not None and field_pattern is not None:
        return _unit_may_match_regex(unit, field_bytes_pattern, field_pattern)
    return True


def _unit_imports_nominal(
    unit: SourceUnit,
    targets: AbstractSet[SymbolRef] | Mapping[SymbolRef, NominalType],
    target_modules: frozenset[str],
) -> bool:
    if unit.module in target_modules:
        return True
    if unit.tree is None:
        return False
    return any(
        imported in targets or (not imported.name and imported.module in target_modules)
        for imported in unit.imports.values()
    )


_NOMINAL_ANNOTATED_VALIDATORS = (
    "pattern",
    "AfterValidator",
    "BeforeValidator",
    "PlainValidator",
    "WrapValidator",
)


def _unit_may_declare_nominal(unit: SourceUnit) -> bool:
    if _unit_may_contain_all_tokens(unit, ("NewType",)):
        return True
    return _unit_may_contain_all_tokens(unit, ("Annotated",)) and _unit_may_contain_any_token(
        unit, _NOMINAL_ANNOTATED_VALIDATORS
    )


_SHADOW_CARRIER_RE = re.compile(
    r"\b(?:class|def)[ \t]+(?:str|int|float|bytes|bool|object|Any)\b"
    r"|\bimport\b[^\n]*\b(?:str|int|float|bytes|bool|object)\b"
    r"|^[ \t]*(?:str|int|float|bytes|bool|object|Any)[ \t]*=",
    re.MULTILINE,
)
_SHADOW_CARRIER_BYTES_RE = re.compile(
    rb"\b(?:class|def)[ \t]+(?:str|int|float|bytes|bool|object|Any)\b"
    rb"|\bimport\b[^\n]*\b(?:str|int|float|bytes|bool|object)\b"
    rb"|^[ \t]*(?:str|int|float|bytes|bool|object|Any)[ \t]*=",
    re.MULTILINE,
)
_SHADOW_DATETIME_BYTES_RE = re.compile(
    rb"\b(?:class|def)[ \t]+datetime\b|^[ \t]*datetime[ \t]*=",
    re.MULTILINE,
)
_STDLIB_DATETIME_IMPORT_LINE_RE = re.compile(rb"^[ \t]*(?:from[ \t]+datetime[ \t]+import\b|import[ \t]+datetime\b)")
_NON_STDLIB_DATETIME_IMPORT_RE = re.compile(
    rb"^[ \t]*from[ \t]+(?!datetime\b)[^\n]*\bimport\b[^\n]*\bdatetime\b",
    re.MULTILINE,
)


_SKIP_FIELD_ANN_PATTERN = (
    r"(?:"
    r"(?:str|int|float)(?:[ \t]*\|[ \t]*None)?[ \t]*(?:=.*|[,)]|$)"
    r"|None[ \t]*\|[ \t]*(?:str|int|float)[ \t]*(?:=.*|[,)]|$)"
    r"|Optional\[[ \t]*(?:str|int|float)[ \t]*\][ \t]*(?:=.*|[,)]|$)"
    r"|Annotated\[[ \t]*(?:str|int|float)[ \t]*,"
    r"|(?:Literal|list|dict|set|frozenset|tuple|Sequence|Mapping|MutableMapping|MutableSequence|Callable|Iterable|Iterator)\["
    r"|(?:bytes|bool|object|Any)(?:[ \t]*\|[ \t]*None)?[ \t]*(?:=.*|[,)]|$)"
    r"|None[ \t]*\|[ \t]*(?:bytes|bool|object|Any)[ \t]*(?:=.*|[,)]|$)"
    r"|Optional\[[ \t]*(?:bytes|bool|object|Any)[ \t]*\][ \t]*(?:=.*|[,)]|$)"
    r")"
)
_SKIP_FIELD_ANN_RE = re.compile(_SKIP_FIELD_ANN_PATTERN)
_SKIP_FIELD_ANN_BYTES_RE = re.compile(_SKIP_FIELD_ANN_PATTERN.encode("ascii"))
_STDLIB_DT_ANN_BYTES_RE = re.compile(
    rb"(?:datetime(?:[ \t]*\|[ \t]*None)?[ \t]*(?:=.*|[,)]|$)"
    rb"|None[ \t]*\|[ \t]*datetime[ \t]*(?:=.*|[,)]|$)"
    rb"|Optional\[[ \t]*datetime[ \t]*\][ \t]*(?:=.*|[,)]|$))"
)


def _has_field_decl_prefix(data: bytes | str, pos: int) -> bool:
    idx = pos - 1
    if isinstance(data, bytes):
        while idx >= 0 and data[idx] in {32, 9}:
            idx -= 1
        if idx < 0:
            return False
        ch = data[idx]
        return (ch in {10, 13} and idx < pos - 1) or ch in {58, 59}
    while idx >= 0 and data[idx] in {" ", "\t"}:
        idx -= 1
    if idx < 0:
        return False
    ch_str = data[idx]
    return (ch_str in {"\n", "\r"} and idx < pos - 1) or ch_str in {":", ";"}


class _ConsensusUnitVerdict(StrEnum):
    SKIP = "skip"
    BARE_ONLY = "bare_only"
    PARSE = "parse"


def _classify_consensus_text(
    text: str,
    name: str,
    field_pattern: re.Pattern[str],
) -> _ConsensusUnitVerdict:
    if name not in text:
        return _ConsensusUnitVerdict.SKIP
    matches = [match.group(1) for match in field_pattern.finditer(text) if _has_field_decl_prefix(text, match.start())]
    if not matches:
        return _ConsensusUnitVerdict.SKIP
    if not _may_shadow_field_carrier(text) and all(_SKIP_FIELD_ANN_RE.match(ann) is not None for ann in matches):
        return _ConsensusUnitVerdict.BARE_ONLY
    return _ConsensusUnitVerdict.PARSE


def _classify_consensus_unit_raw(
    unit: SourceUnit,
    field_bytes_pattern: re.Pattern[bytes] | None,
) -> _ConsensusUnitVerdict:
    if field_bytes_pattern is None or (raw := unit.raw_bytes_if_unloaded()) is None:
        return _ConsensusUnitVerdict.PARSE
    matches = [
        match.group(1) for match in field_bytes_pattern.finditer(raw) if _has_field_decl_prefix(raw, match.start())
    ]
    if not matches:
        return _ConsensusUnitVerdict.SKIP
    if _SHADOW_CARRIER_BYTES_RE.search(raw) is not None:
        return _ConsensusUnitVerdict.PARSE
    remaining = [ann for ann in matches if _SKIP_FIELD_ANN_BYTES_RE.match(ann) is None]
    if not remaining or (
        _unit_only_imports_stdlib_datetime(unit)
        and all(_STDLIB_DT_ANN_BYTES_RE.match(ann) is not None for ann in remaining)
    ):
        return _ConsensusUnitVerdict.BARE_ONLY
    return _ConsensusUnitVerdict.PARSE


def _unit_only_imports_stdlib_datetime(unit: SourceUnit) -> bool:
    if not _region_has_only_stdlib_datetime(unit.import_region_bytes()):
        return False
    raw = unit.raw_bytes_if_unloaded()
    return raw is not None and _SHADOW_DATETIME_BYTES_RE.search(raw) is None


def _region_has_only_stdlib_datetime(region: bytes) -> bool:
    return bool(region) and b"datetime" in region and region.isascii() and _stdlib_datetime_imports_only(region)


def _stdlib_datetime_imports_only(region: bytes) -> bool:
    return (
        not (b"*" in region and _STAR_IMPORT_BYTES_RE.search(region) is not None)
        and _STDLIB_DATETIME_IMPORT_LINE_RE.search(region) is not None
        and _NON_STDLIB_DATETIME_IMPORT_RE.search(region) is None
        and not (
            b"(" in region
            and any(
                b"datetime" in line and _STDLIB_DATETIME_IMPORT_LINE_RE.match(line) is None
                for line in region.splitlines()
            )
        )
    )


def _unit_may_directly_import_type_provider(unit: SourceUnit) -> bool:
    region = unit.import_region_bytes()
    if not region:
        return False
    if not region.isascii() or b"*" in region or _TYPE_PROVIDER_MODULE_IMPORT_BYTES_RE.search(region) is not None:
        return True
    return any(
        match.group(0).decode("ascii") in _TYPE_PROVIDER_DIRECT_SYMBOLS for match in _IDENT_BYTES_RE.finditer(region)
    )


def _may_shadow_field_carrier(text: str) -> bool:
    return _SHADOW_CARRIER_RE.search(text) is not None


def _declared_field(owner: ast.ClassDef, name: str) -> ast.AnnAssign | None:
    declaration: ast.AnnAssign | None = None
    for item in owner.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and item.target.id == name:
            declaration = item
    return declaration


def _is_index_candidate(source: str) -> bool:
    return (
        "import" in source
        or "raise" in source
        or "pytest_plugins" in source
        or "pytest_generate_tests" in source
        or "NewType" in source
        or "class" in source
        or "spec" in source
        or "." in source
        or any(name in source for name in ("setattr", "delattr", "vars"))
        or ("match" in source and "str" in source)
    )


def _cached_is_file(directory: Path, filename: str, cache: dict[Path, bool] | None) -> bool:
    if cache is None:
        return (directory / filename).is_file()
    if (hit := cache.get(directory)) is None:
        hit = cache[directory] = (directory / filename).is_file()
    return hit


def _module_name(
    path: Path,
    roots: Sequence[Path],
    *,
    pyproject_cache: dict[Path, bool] | None = None,
    init_cache: dict[Path, bool] | None = None,
    already_resolved: bool = False,
) -> str | None:
    resolved = path if already_resolved else path.resolve()
    root = next((candidate for candidate in roots if resolved == candidate or candidate in resolved.parents), None)
    if root is not None:
        try:
            if (
                project_module := _project_module_name(
                    resolved, root, pyproject_cache=pyproject_cache, init_cache=init_cache
                )
            ) is not None:
                return project_module
            package_dir = _outer_package_directory(resolved, root, init_cache=init_cache)
        except OSError:
            return None
        if package_dir is not None:
            relative = resolved.relative_to(package_dir)
            suffix = relative.parts[:-1] if relative.name == "__init__.py" else (*relative.parts[:-1], relative.stem)
            return ".".join((package_dir.name, *suffix))
    return _package_module_name(path, init_cache=init_cache)


def _project_module_name(
    resolved: Path,
    root: Path,
    *,
    pyproject_cache: dict[Path, bool] | None = None,
    init_cache: dict[Path, bool] | None = None,
) -> str | None:
    project = next(
        (ancestor for ancestor in resolved.parents if _cached_is_file(ancestor, "pyproject.toml", pyproject_cache)),
        None,
    )
    if project is None or not (project == root or root in project.parents):
        return None
    relative = resolved.relative_to(project)
    parts = relative.parts[1:] if relative.parts[0] == "src" else relative.parts
    if not parts:
        return None
    if (
        relative.parts[0] != "src"
        and _cached_is_file(project, "__init__.py", init_cache)
        and project.name.isidentifier()
    ):
        parts = (project.name, *parts)
    suffix = parts[:-1] if parts[-1] == "__init__.py" else (*parts[:-1], Path(parts[-1]).stem)
    return ".".join(suffix) or None


def _package_module_name(path: Path, *, init_cache: dict[Path, bool] | None = None) -> str | None:
    parts: list[str] = []
    parent = path.absolute().parent
    try:
        while parent != parent.parent and _cached_is_file(parent, "__init__.py", init_cache):
            parts.append(parent.name)
            parent = parent.parent
    except OSError:
        return None
    if not parts:
        if path.is_absolute():
            return None
        relative = [part for part in path.parts if part not in {".", ".."}]
        if not relative:
            return None
        if path.name == "__init__.py":
            return ".".join(relative[:-1]) or None
        return ".".join([*relative[:-1], path.stem])
    parts.reverse()
    if path.name != "__init__.py":
        parts.append(path.stem)
    return ".".join(parts)


def _project_roots(paths: Sequence[Path], *, facts: FirstPartyFacts | None = None) -> tuple[Path, ...]:
    candidates: set[Path] = set()
    for path in paths:
        try:
            root = project_root(path.resolve(), facts=facts)
        except OSError:
            continue
        if root is not None:
            candidates.add(root)
    roots: list[Path] = []
    for candidate in sorted(candidates):
        if any(candidate == root or root in candidate.parents for root in roots):
            continue
        roots.append(candidate)
        if len(roots) >= _MAX_ROOTS:
            break
    return tuple(roots)


def _imports(module: str | None, tree: ast.Module | None, *, is_package: bool) -> dict[str, SymbolRef]:
    if module is None or tree is None:
        return {}
    result: dict[str, SymbolRef] = {}
    package = module if is_package else module.rpartition(".")[0]
    for node in _module_import_statements(tree):
        _record_import(node, package, result)
    return result


def _module_import_statements(tree: ast.Module) -> tuple[ast.stmt, ...]:
    statements: list[ast.stmt] = list(tree.body)
    for statement in tree.body:
        if not isinstance(statement, ast.If) or not _is_type_checking_guard(statement.test):
            continue
        statements.extend(child for child in statement.body if isinstance(child, (ast.Import, ast.ImportFrom)))
    return tuple(statements)


def _is_type_checking_guard(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "TYPE_CHECKING") or (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in {"typing", "typing_extensions"}
        and node.attr == "TYPE_CHECKING"
    )


def _resolve(unit: SourceUnit, expression: ast.expr) -> SymbolRef | None:
    if unit.module is None:
        return None
    if isinstance(expression, ast.Name):
        return unit.imports.get(expression.id) or SymbolRef(unit.module, expression.id)
    if isinstance(expression, ast.Attribute) and isinstance(expression.value, ast.Name):
        root = unit.imports.get(expression.value.id)
        if root is not None and not root.name:
            return SymbolRef(root.module, expression.attr)
    return None


def _direct_base_symbol(unit: SourceUnit, expression: ast.expr) -> SymbolRef | None:
    resolved = _resolve(unit, expression)
    if resolved is not None or not isinstance(expression, ast.Name) or unit.tree is None:
        return resolved
    for statement in _module_import_statements(unit.tree):
        if not isinstance(statement, ast.ImportFrom) or statement.level or statement.module is None:
            continue
        for alias in statement.names:
            if (alias.asname or alias.name) == expression.id:
                return SymbolRef(statement.module, alias.name)
    return None


@dataclass(frozen=True, slots=True)
class NominalType:
    symbol: SymbolRef
    carrier: str
    validated: bool


@dataclass(frozen=True, slots=True)
class FieldConsensus:
    symbol: SymbolRef
    support: int
    total: int  # sarj-noqa: SARJ530 -- Counted votes prove a positive tally in the standalone analyzer.


@dataclass(frozen=True, slots=True)
class _UnitSymbols:
    classes: tuple[tuple[SymbolRef, ClassSummary], ...]
    nominals: tuple[NominalType, ...]


def _unit_symbols(unit: SourceUnit) -> _UnitSymbols | None:
    if unit.module is None or unit.tree is None:
        return None
    classes: list[tuple[SymbolRef, ClassSummary]] = []
    nominals: list[NominalType] = []
    for statement in unit.tree.body:
        if isinstance(statement, ast.ClassDef):
            symbol = SymbolRef(unit.module, statement.name)
            classes.append((symbol, _class_summary(unit, statement, symbol)))
        nominal = _new_type(statement, unit.module) or _validated_alias(statement, unit.module)
        if nominal is not None:
            nominals.append(nominal)
    if is_test_path(unit.path) or is_test_support_path(unit.path) or "scripts" in unit.path.parts:
        return _UnitSymbols(tuple(classes), ())
    return _UnitSymbols(tuple(classes), tuple(nominals))


@dataclass(frozen=True, slots=True)
class _NominalIndex:
    named: Mapping[str, frozenset[SymbolRef]]
    types: Mapping[SymbolRef, NominalType]

    @classmethod
    def collect(cls, collected: Sequence[_UnitSymbols]) -> Self:
        named: dict[str, set[SymbolRef]] = {}
        types: dict[SymbolRef, NominalType] = {}
        for symbols in collected:
            for nominal in symbols.nominals:
                named.setdefault(_field_key(nominal.symbol.name), set()).add(nominal.symbol)
                types[nominal.symbol] = nominal
        return cls(
            MappingProxyType({key: frozenset(value) for key, value in named.items()}),
            MappingProxyType(types),
        )

    def field_consensuses(
        self, project: ProjectIndexSet, units: Iterator[SourceUnit]
    ) -> Mapping[tuple[str, str], FieldConsensus]:
        carriers = {symbol: nominal.carrier for symbol, nominal in self.types.items()}
        carriers.update({SymbolRef("pydantic", name): carrier for name, carrier in _REFINEMENTS.items()})
        typed: defaultdict[str, Counter[SymbolRef]] = defaultdict(Counter)
        bare: Counter[tuple[str, str]] = Counter()
        for unit in units:
            if unit.tree is None:
                continue
            imports = ImportIndex.from_tree(unit.tree, module_scope_only=True)
            carriers.update(_refined_types(unit, imports))
            for name, annotation in _declared_field_votes(unit, project, imports):
                if isinstance(annotation, str):
                    bare[name, annotation] += 1
                else:
                    typed[name][annotation] += 1

        return MappingProxyType(_strong_field_consensuses(typed, bare, carriers))


def _counts_consensus_fields(unit: SourceUnit) -> bool:
    path = unit.path
    return (
        not {"scripts", "tools"}.intersection(path.parts)
        and not is_test_path(path)
        and not is_test_support_path(path)
        and not is_generated(path, unit.source)
    )


def _strong_field_consensuses(
    typed: Mapping[str, Counter[SymbolRef]], bare: Counter[tuple[str, str]], carriers: Mapping[SymbolRef, str]
) -> dict[tuple[str, str], FieldConsensus]:
    findings: dict[tuple[str, str], FieldConsensus] = {}
    for name, votes in typed.items():
        eligible = Counter({symbol: count for symbol, count in votes.items() if symbol in carriers})
        if not eligible:
            continue
        symbol, count = eligible.most_common(1)[0]
        carrier = carriers[symbol]
        untyped = bare[name, carrier]
        total = eligible.total()
        if (
            carrier in _FIELD_CARRIERS
            and untyped
            and count >= _MIN_FIELD_VOTES
            and count >= _FIELD_VOTE_RATIO * untyped
            and count >= _FIELD_VOTE_DOMINANCE * total
        ):
            findings[name, carrier] = FieldConsensus(symbol, count, total + untyped)
    return findings


def _declared_field_votes(
    unit: SourceUnit, project: ProjectIndexSet, imports: ImportIndex
) -> Iterator[tuple[str, str | SymbolRef]]:
    if unit.tree is None:
        return
    for owner in unit.tree.body:
        if not isinstance(owner, ast.ClassDef) or not _is_field_record(owner, unit, project, imports):
            continue
        fields = {
            field.target.id: field
            for field in owner.body
            if isinstance(field, ast.AnnAssign)
            and isinstance(field.target, ast.Name)
            and not field.target.id.startswith("_")
            and field.target.id != "model_config"
        }
        for name, declaration in fields.items():
            if (vote := field_vote(declaration, unit, imports)) is not None:
                yield name, vote


def _is_field_record(owner: ast.ClassDef, unit: SourceUnit, project: ProjectIndexSet, imports: ImportIndex) -> bool:
    if any(
        imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        in _DATACLASS_DECORATORS
        for decorator in owner.decorator_list
    ):
        return True
    return project.class_inherits_from(unit, owner.name, _RECORD_BASES)


def field_vote(field: ast.AnnAssign, unit: SourceUnit, imports: ImportIndex) -> str | SymbolRef | None:
    component = _field_component(field.annotation, imports)
    if (
        isinstance(component, ast.Name)
        and component.id in _FIELD_CARRIERS
        and imports.builtin_is_unshadowed(component.id)
    ):
        return None if _field_has_bound(field.value, imports) else component.id
    if not isinstance(component, ast.Name | ast.Attribute):
        return None
    symbol = _resolve(unit, component)
    root = component if isinstance(component, ast.Name) else component.value
    if isinstance(root, ast.Name) and root.id in unit.imports and root.id in imports.shadowed_names:
        return None
    if symbol is not None and symbol.module in {"pydantic", "pydantic.types"} and symbol.name in _REFINEMENTS:
        return SymbolRef("pydantic", symbol.name)
    return symbol


def _field_component(annotation: ast.expr, imports: ImportIndex) -> ast.expr | None:
    component = AnnotationSemantics.parse(annotation)
    annotated = False
    while component is not None:
        if (union := union_members(component, imports)) is not None:
            component = _single_present_member(union)
            continue
        if not isinstance(component, ast.Subscript):
            break
        wrapper = imports.resolved_symbol(component.value, sources=TYPING_SOURCES)
        if wrapper in {"NotRequired", "Required", "ReadOnly"}:
            component = component.slice
            continue
        if wrapper != "Annotated" or not isinstance(component.slice, ast.Tuple) or not component.slice.elts:
            return None
        annotated = True
        component = component.slice.elts[0]
    if annotated and isinstance(component, ast.Name) and component.id in _FIELD_CARRIERS:
        return None
    return component


def _single_present_member(members: Sequence[ast.expr]) -> ast.expr | None:
    present = [item for item in members if not _none_constant(item)]
    return present[0] if len(present) == 1 else None


def _field_has_bound(value: ast.expr | None, imports: ImportIndex) -> bool:
    return (
        isinstance(value, ast.Call)
        and imports.resolved_qualified_name(value.func) in _FIELD_PROVIDERS
        and any(keyword.arg is None or keyword.arg in _FIELD_BOUNDS for keyword in value.keywords)
    )


def _refined_types(unit: SourceUnit, imports: ImportIndex) -> Iterator[tuple[SymbolRef, str]]:
    if unit.tree is None or unit.module is None:
        return
    rebound = module_rebindings(unit.tree)
    for statement in unit.tree.body:
        match statement:
            case ast.ClassDef(name=name):
                carrier = _enum_carrier(statement, imports)
            case (
                ast.TypeAlias(name=ast.Name(id=name), type_params=[], value=value)
                | ast.Assign(targets=[ast.Name(id=name)], value=value)
            ):
                carrier = _refined_alias_carrier(value, imports)
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=ast.expr() as value) if (
                imports.resolves(annotation, sources=TYPING_SOURCES, symbol="TypeAlias")
            ):
                carrier = _refined_alias_carrier(value, imports)
            case _:
                continue
        if name not in rebound and carrier is not None:
            yield SymbolRef(unit.module, name), carrier


def _enum_carrier(owner: ast.ClassDef, imports: ImportIndex) -> str | None:
    native = {imports.resolved_symbol(base, sources=frozenset({"enum"})) for base in owner.bases}
    if "StrEnum" in native:
        return "str"
    if "IntEnum" in native:
        return "int"
    if "Enum" in native:
        return next(
            (
                base.id
                for base in owner.bases
                if isinstance(base, ast.Name) and base.id in _FIELD_CARRIERS and imports.builtin_is_unshadowed(base.id)
            ),
            None,
        )
    return None


def _refined_alias_carrier(value: ast.expr, imports: ImportIndex) -> str | None:
    if not isinstance(value, ast.Subscript):
        return None
    wrapper = imports.resolved_symbol(value.value, sources=TYPING_SOURCES)
    items = value.slice.elts if isinstance(value.slice, ast.Tuple) else [value.slice]
    if wrapper == "Literal":
        return _literal_carrier(items)
    if wrapper != "Annotated" or not items or not isinstance(base := items[0], ast.Name):
        return None
    if base.id not in _FIELD_CARRIERS or not imports.builtin_is_unshadowed(base.id):
        return None
    for metadata in items[1:]:
        if _field_has_bound(metadata, imports) or (
            isinstance(metadata, ast.Call)
            and imports.resolved_symbol(metadata.func, sources=frozenset({"annotated_types"}))
            in {"Gt", "Ge", "Lt", "Le", "Interval", "Len", "MinLen", "MaxLen"}
        ):
            return base.id
    return None


def _literal_carrier(items: Sequence[ast.expr]) -> str | None:
    carriers = {type(item.value).__name__ if isinstance(item, ast.Constant) else None for item in items}
    if len(carriers) != 1:
        return None
    carrier = carriers.pop()
    return carrier if carrier in _FIELD_CARRIERS else None


def _named_uses(unit: SourceUnit, tree: ast.Module) -> Iterator[tuple[str, SymbolRef]]:
    for node in walk_ast(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name, annotation = node.target.id, node.annotation
        elif isinstance(node, ast.arg) and node.annotation is not None:
            name, annotation = node.arg, node.annotation
        else:
            continue
        members = [member for member in bit_or_members(annotation) if not _none_constant(member)]
        if len(members) == 1 and isinstance(members[0], _CLASS_VALUE_NODES):
            symbol = ProjectIndexSet.resolve(unit, members[0])
            if symbol is not None:
                yield name, symbol


def _none_constant(node: ast.expr) -> bool:
    return (isinstance(node, ast.Constant) and node.value is None) or (isinstance(node, ast.Name) and node.id == "None")


def _shared_role(field_name: str, type_key: str) -> bool:
    suffix = field_name.split("_")[-_MIN_SHARED_ROLE_TOKENS:]
    return len(suffix) == _MIN_SHARED_ROLE_TOKENS and type_key.split("_")[-_MIN_SHARED_ROLE_TOKENS:] == suffix


def _validated_alias(statement: ast.stmt, module: str) -> NominalType | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value)
            | ast.TypeAlias(name=ast.Name(id=name), value=value, type_params=[])
        ):
            pass
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value) if (
            value is not None and _tail(annotation) == "TypeAlias"
        ):
            pass
        case _:
            return None
    match value:
        case ast.Subscript(value=origin, slice=ast.Tuple(elts=[base, *metadata])) if _tail(origin) == "Annotated":
            carrier = _tail(base)
        case _:
            return None
    if carrier not in _NOMINAL_CARRIERS or not any(_format_metadata(item) for item in metadata):
        return None
    return NominalType(SymbolRef(module, name), carrier, validated=True)


def _format_metadata(item: ast.expr) -> bool:
    return isinstance(item, ast.Call) and (
        _tail(item.func) in _FORMAT_VALIDATORS or any(keyword.arg == "pattern" for keyword in item.keywords)
    )


def _field_key(type_name: str) -> str:
    first = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", type_name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", first).lower()


def _new_type(statement: ast.stmt, module: str) -> NominalType | None:
    target: ast.Name | None = None
    value: ast.expr | None = None
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
        target, value = statement.targets[0], statement.value
    elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
        target, value = statement.target, statement.value
    if (
        target is None
        or not isinstance(value, ast.Call)
        or _tail(value.func) != "NewType"
        or len(value.args) < _NEW_TYPE_MIN_ARGS
    ):
        return None
    declared = value.args[0]
    carrier = value.args[1]
    if not (isinstance(declared, ast.Constant) and declared.value == target.id and _tail(carrier) in _NOMINAL_CARRIERS):
        return None
    return NominalType(SymbolRef(module, target.id), _tail(carrier), validated=False)


def _class_summary(unit: SourceUnit, statement: ast.ClassDef, symbol: SymbolRef) -> ClassSummary:
    fields = {
        item.target.id: item.annotation
        for item in statement.body
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
    }
    return ClassSummary(
        symbol=symbol,
        fields=MappingProxyType(fields),
        bases=tuple(
            resolved
            for base in statement.bases
            if (resolved := _resolve(unit, base.value if isinstance(base, ast.Subscript) else base)) is not None
        ),
        is_enum=any(_tail(base) in {"Enum", "IntEnum", "StrEnum"} for base in statement.bases),
    )


def _lazy_disk_loader(path: Path) -> Callable[[], LoadedSource | None]:
    def load() -> LoadedSource | None:
        try:
            return _load_project_source(path, source_inputs=None)
        except OSError, ValueError, SyntaxError:
            return None

    return load


def _lazy_captured_disk_loader(path: Path, *, source_inputs: PreparedSourceInputs) -> Callable[[], LoadedSource | None]:
    def load() -> LoadedSource | None:
        try:
            loaded = _load_project_source(path, source_inputs=source_inputs)
        except OSError, ValueError, SyntaxError:
            return None
        if loaded is None:
            return None
        if loaded.captured is not None and not source_inputs.sealed:
            text = loaded.source if loaded.source.isascii() else symbol_prefilter_source(loaded.source)
            if _is_index_candidate(text):
                source_inputs.remember(loaded.path, loaded.captured)
        return loaded

    return load


def _raw_bytes_if_unloaded(unit: SourceUnit) -> bytes | None:
    return unit.raw_bytes_if_unloaded()


def _unit_may_match_regex(unit: SourceUnit, bytes_pattern: re.Pattern[bytes], str_pattern: re.Pattern[str]) -> bool:
    if (loaded := unit.loaded_source_if_present()) is not None:
        text = loaded if loaded.isascii() else unit.prefilter_text
        return str_pattern.search(text) is not None
    raw = _raw_bytes_if_unloaded(unit)
    return bool(raw) and bytes_pattern.search(raw) is not None


def _unit_may_contain_all_tokens(unit: SourceUnit, tokens: tuple[str, ...]) -> bool:
    if not tokens:
        return True
    if (loaded := unit.loaded_source_if_present()) is not None:
        text = loaded if loaded.isascii() else unit.prefilter_text
        return all(token in text for token in tokens)
    raw = _raw_bytes_if_unloaded(unit)
    if not raw:
        return False
    return all(token.encode("utf-8") in raw for token in tokens)


def _unit_may_contain_any_token(unit: SourceUnit, tokens: tuple[str, ...]) -> bool:
    if not tokens:
        return False
    if (loaded := unit.loaded_source_if_present()) is not None:
        text = loaded if loaded.isascii() else unit.prefilter_text
        return any(token in text for token in tokens)
    raw = _raw_bytes_if_unloaded(unit)
    if not raw:
        return False
    return any(token.encode("utf-8") in raw for token in tokens)


_IMPORT_KEYWORD_BYTES_RE = re.compile(rb"\bimport\b")
_IDENT_BYTES_RE = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*")
_ALIASED_IDENT_BYTES_RE = re.compile(rb"\b([A-Za-z_][A-Za-z0-9_]*)\b(?:[ \t\r\n\\]|#[^\n]*)+\bas\b")
_SKIP_IMPORT_INDEX_TOKENS = frozenset({"import", "as"})
_BYTE_SPACE = ord(" ")
_BYTE_TAB = ord("\t")
_BYTE_BACKSLASH = ord("\\")
_BYTE_LF = ord("\n")
_BYTE_CR = ord("\r")
_BYTE_LPAREN = ord("(")
_BYTE_RPAREN = ord(")")
_BYTE_HASH = ord("#")


def _extract_import_region_bytes(raw: bytes) -> bytes:
    if b"import" not in raw:
        return b""
    chunks: list[bytes] = []
    length = len(raw)
    for match in _IMPORT_KEYWORD_BYTES_RE.finditer(raw):
        cursor = _skip_import_spacing(raw, match.end())
        end = (
            _scan_parenthesized_import(raw, cursor + 1)
            if cursor < length and raw[cursor] == _BYTE_LPAREN
            else _scan_line_import(raw, cursor)
        )
        chunks.append(raw[match.start() : end])
    return b"\n".join(chunks)


def _skip_import_spacing(raw: bytes, cursor: int) -> int:
    length = len(raw)
    while cursor < length:
        byte = raw[cursor]
        if byte in {_BYTE_SPACE, _BYTE_TAB}:
            cursor += 1
        elif byte == _BYTE_BACKSLASH and cursor + 1 < length and raw[cursor + 1] == _BYTE_LF:
            cursor += 2
        elif (
            byte == _BYTE_BACKSLASH
            and cursor + 2 < length
            and raw[cursor + 1] == _BYTE_CR
            and raw[cursor + 2] == _BYTE_LF
        ):
            cursor += 3
        else:
            break
    return cursor


def _scan_parenthesized_import(raw: bytes, cursor: int) -> int:
    length = len(raw)
    while cursor < length:
        byte = raw[cursor]
        if byte == _BYTE_RPAREN:
            return cursor + 1
        if byte == _BYTE_HASH:
            nl = raw.find(b"\n", cursor)
            if nl == -1:
                return length
            cursor = nl + 1
        else:
            cursor += 1
    return length


def _scan_line_import(raw: bytes, cursor: int) -> int:
    length = len(raw)
    while cursor < length:
        nl = raw.find(b"\n", cursor)
        if nl == -1:
            return length
        line_end = nl - 1 if nl > cursor and raw[nl - 1] == _BYTE_CR else nl
        cursor = nl + 1
        if line_end <= cursor - 2 or raw[line_end - 1] != _BYTE_BACKSLASH:
            return cursor
    return length


def _non_ascii_matching_units(
    non_ascii_units: Sequence[SourceUnit],
    new_tokens: AbstractSet[str],
    matched_units: Mapping[Path, SourceUnit],
) -> list[SourceUnit]:
    if not non_ascii_units or not new_tokens:
        return []
    encoded = tuple(token.encode("utf-8") for token in new_tokens)
    return [
        unit
        for unit in non_ascii_units
        if unit.path not in matched_units and any(tok in unit.import_region_bytes() for tok in encoded)
    ]


def _record_watched_links(
    module: str,
    linked_bindings: AbstractSet[str],
    watched_modules: set[str],
    watched_leaves: set[str],
) -> bool:
    grew = False
    for binding_name in linked_bindings:
        if binding_name and binding_name != "*" and binding_name not in watched_leaves:
            watched_leaves.add(binding_name)
            grew = True
    for prefix in _module_prefixes(module):
        if prefix in watched_modules:
            continue
        watched_modules.add(prefix)
        new_parts = [part for part in prefix.split(".") if part and part not in watched_leaves]
        if new_parts:
            watched_leaves.update(new_parts)
            grew = True
    return grew


def _alias_candidate_units(token_index: _ImportTokenIndex, frontier: AbstractSet[str]) -> tuple[SourceUnit, ...]:
    candidates: dict[Path, SourceUnit] = {
        unit.path: unit for token in frontier for unit in token_index.aliased_by_token.get(token, ())
    }
    if token_index.non_ascii_units:
        encoded = tuple(token.encode("utf-8") for token in frontier)
        for unit in token_index.non_ascii_units:
            region = unit.import_region_bytes()
            if b"as" in region and any(tok in region for tok in encoded):
                candidates[unit.path] = unit
    return tuple(candidates.values())


def _index_unit_import_region(
    unit: SourceUnit,
    by_token: dict[str, list[SourceUnit]],
    aliased_by_token: dict[str, list[SourceUnit]],
    star_units: list[SourceUnit],
    non_ascii_units: list[SourceUnit],
) -> None:
    region = unit.import_region_bytes()
    if not region:
        return
    if not region.isascii():
        non_ascii_units.append(unit)
        if b"*" in region and _STAR_IMPORT_BYTES_RE.search(region) is not None:
            star_units.append(unit)
        return
    seen_tokens: set[str] = set()
    for match in _IDENT_BYTES_RE.finditer(region):
        token = match.group(0).decode("ascii")
        if token not in _SKIP_IMPORT_INDEX_TOKENS and token not in seen_tokens:
            seen_tokens.add(token)
            by_token.setdefault(token, []).append(unit)
    if b"*" in region and _STAR_IMPORT_BYTES_RE.search(region) is not None:
        star_units.append(unit)
    if b"as" in region:
        seen_aliased: set[str] = set()
        for match in _ALIASED_IDENT_BYTES_RE.finditer(region):
            token = match.group(1).decode("ascii")
            if token not in seen_aliased:
                seen_aliased.add(token)
                aliased_by_token.setdefault(token, []).append(unit)


def _build_import_token_index(units: Sequence[SourceUnit]) -> _ImportTokenIndex:
    by_token: dict[str, list[SourceUnit]] = {}
    aliased_by_token: dict[str, list[SourceUnit]] = {}
    star_units: list[SourceUnit] = []
    non_ascii_units: list[SourceUnit] = []
    unit_order = {unit.path: idx for idx, unit in enumerate(units)}
    for unit in units:
        _index_unit_import_region(unit, by_token, aliased_by_token, star_units, non_ascii_units)
    return _ImportTokenIndex(
        by_token=MappingProxyType({k: tuple(v) for k, v in by_token.items()}),
        aliased_by_token=MappingProxyType({k: tuple(v) for k, v in aliased_by_token.items()}),
        star_units=tuple(star_units),
        non_ascii_units=tuple(non_ascii_units),
        unit_order=MappingProxyType(unit_order),
    )


def _extend_import_token_index(
    base: _ImportTokenIndex,
    extra_units: Sequence[SourceUnit],
    all_units: Sequence[SourceUnit],
) -> _ImportTokenIndex:
    by_token: dict[str, list[SourceUnit]] = {k: list(v) for k, v in base.by_token.items()}
    aliased_by_token: dict[str, list[SourceUnit]] = {k: list(v) for k, v in base.aliased_by_token.items()}
    star_units = list(base.star_units)
    non_ascii_units = list(base.non_ascii_units)
    for unit in extra_units:
        _index_unit_import_region(unit, by_token, aliased_by_token, star_units, non_ascii_units)
    unit_order = {unit.path: idx for idx, unit in enumerate(all_units)}
    return _ImportTokenIndex(
        by_token=MappingProxyType({k: tuple(v) for k, v in by_token.items()}),
        aliased_by_token=MappingProxyType({k: tuple(v) for k, v in aliased_by_token.items()}),
        star_units=tuple(star_units),
        non_ascii_units=tuple(non_ascii_units),
        unit_order=MappingProxyType(unit_order),
    )


def _unit_may_import_name_or_star(unit: SourceUnit, name: str) -> bool:
    region = unit.import_region_bytes()
    if not region:
        return False
    return b"*" in region or name.encode("utf-8") in region


_STAR_IMPORT_BYTES_RE = re.compile(rb"\bimport(?:[ \t]|\\\r?\n)+\*")


def _resolve_by_module(
    by_module: Mapping[str, Mapping[Path, SourceUnit]],
) -> dict[str, SourceUnit | _AmbiguousModuleSources]:
    resolved: dict[str, SourceUnit | _AmbiguousModuleSources] = {}
    for module, candidates in by_module.items():
        if len(candidates) == 1:
            resolved[module] = next(iter(candidates.values()))
            continue
        eligible = {
            candidate_path: candidate_unit
            for candidate_path, candidate_unit in candidates.items()
            if candidate_unit.loaded_source_if_present() is not None
            or _is_index_candidate(candidate_unit.prefilter_text)
        }
        if len(eligible) == 1:
            resolved[module] = next(iter(eligible.values()))
        elif eligible:
            resolved[module] = _AmbiguousModuleSources(tuple(eligible))
    return resolved


def _resolve_loaded_sources(
    loaded: Mapping[Path, str],
    *,
    associate_selected: Callable[[Path, Path], CapturedSource | None] | None,
) -> _LoadedSources:
    sources: dict[Path, str] = {}
    captures: dict[Path, CapturedSource] = {}
    aliases: dict[Path, Path] = {}
    for path, source in loaded.items():
        try:
            resolved = path.resolve()
        except OSError:
            continue
        sources[resolved] = source
        if associate_selected is not None:
            aliases[path] = resolved
            if (captured := associate_selected(path, resolved)) is not None:
                captures[resolved] = captured
    return _LoadedSources(sources=sources, captures=captures, aliases=aliases)


def _materialize_units(
    sources: Mapping[Path, str],
    roots: Sequence[Path],
    *,
    captures: Mapping[Path, CapturedSource],
    remember_capture: Callable[[Path, CapturedSource], None] | None,
) -> dict[Path, SourceUnit]:
    units = (
        _units(sources, roots, already_resolved=True)
        if remember_capture is None
        else _units(sources, roots, captures=captures, already_resolved=True)
    )
    if remember_capture is not None:
        for key, unit in units.items():
            if unit.captured is not None:
                remember_capture(key, unit.captured)
    return units


def _collect_import_aliases(tree: ast.Module, frontier: AbstractSet[str], known: set[str]) -> set[str]:
    added: set[str] = set()
    for statement in import_statements(tree):
        for alias in statement.names:
            if alias.asname is not None and alias.name.rpartition(".")[2] in frontier and alias.asname not in known:
                known.add(alias.asname)
                added.add(alias.asname)
    return added


def _record_scoped_namespace_link(  # ruff: ignore[too-many-positional-parameters] -- internal helper mirroring _link_namespace_value.
    module: str,
    target: SymbolRef,
    qualified: str,
    candidates: AbstractSet[SymbolRef],
    values: dict[str, set[SymbolRef]],
    links: dict[str, set[str]],
) -> None:
    for prefix in _module_prefixes(module):
        values.setdefault(prefix, set())
        if target in candidates:
            values[prefix].add(target)
        if qualified in values:
            links.setdefault(prefix, set()).add(qualified)


@dataclass(frozen=True, slots=True)
class _ModuleOrigin:
    name: str
    rel: tuple[str, ...] = ()
    init_pkg: bool = False

    def with_child(self, child_name: str) -> _ModuleOrigin:
        return _ModuleOrigin(self.name, (*self.rel, child_name), init_pkg=self.init_pkg)


@dataclass(frozen=True, slots=True)
class _WalkFrame:
    directory: Path
    pyproject: _ModuleOrigin | None = None
    outer: _ModuleOrigin | None = None
    is_root: bool = False

    def module_prefix(self) -> tuple[str, ...] | None:
        if self.pyproject is not None:
            if self.pyproject.rel and self.pyproject.rel[0] == "src":
                return self.pyproject.rel[1:]
            return (self.pyproject.name, *self.pyproject.rel) if self.pyproject.init_pkg else self.pyproject.rel
        if self.outer is not None:
            return (self.outer.name, *self.outer.rel)
        return None


@dataclass(frozen=True, slots=True)
class _ScannedDirectory:
    has_pyproject: bool
    has_init: bool
    py_files: tuple[os.DirEntry[str], ...]
    child_dirs: tuple[os.DirEntry[str], ...]


@final
class _DiscoveryState:
    __slots__ = ("file_count", "total_bytes")

    def __init__(self) -> None:
        self.file_count = 0
        self.total_bytes = 0

    def exhausted(self) -> bool:
        return self.file_count >= _MAX_FILES_PER_ROOT or self.total_bytes >= _MAX_SOURCE_CHARS_PER_ROOT

    def record(self, size: int) -> None:
        self.file_count += 1
        self.total_bytes += size


def _discover_root_units(
    root: Path,
    units: dict[Path, SourceUnit],
    *,
    already_loaded: AbstractSet[Path] = frozenset(),
    make_loader: Callable[[Path], Callable[[], LoadedSource | None]] = _lazy_disk_loader,
) -> None:
    try:
        resolved_root = root.resolve()
    except OSError:
        return
    init_cache: dict[Path, bool] = {}
    scanned_dirs = 0
    state = _DiscoveryState()
    stack: list[_WalkFrame] = [_WalkFrame(resolved_root, is_root=True)]
    while stack and not state.exhausted():
        scanned_dirs += 1
        if scanned_dirs > _MAX_DIRS_PER_ROOT:
            break
        frame = stack.pop()
        if (scanned := _scan_root_directory(frame.directory)) is None:
            continue
        frame = _updated_walk_frame(frame, has_pyproject=scanned.has_pyproject, has_init=scanned.has_init)
        _register_discovered_files(
            scanned.py_files,
            frame.module_prefix(),
            units,
            already_loaded=already_loaded,
            init_cache=init_cache,
            make_loader=make_loader,
            state=state,
        )
        stack.extend(
            _WalkFrame(
                Path(child.path),
                pyproject=None if frame.pyproject is None else frame.pyproject.with_child(child.name),
                outer=None if frame.outer is None else frame.outer.with_child(child.name),
            )
            for child in scanned.child_dirs
        )


def _scan_root_directory(directory: Path) -> _ScannedDirectory | None:
    try:
        with os.scandir(directory) as it:
            entries = list(it)
    except OSError:
        return None
    has_pyproject = False
    has_init = False
    child_dirs: list[os.DirEntry[str]] = []
    py_files: list[os.DirEntry[str]] = []
    for entry in entries:
        name = entry.name
        if name == "pyproject.toml":
            with suppress(OSError):
                has_pyproject = entry.is_file()
        elif name == "__init__.py":
            with suppress(OSError):
                if entry.is_file():
                    has_init = True
            py_files.append(entry)
        elif name.endswith(".py"):
            py_files.append(entry)
        elif not name.startswith(".") and name not in _SKIP_DIRS:
            with suppress(OSError):
                if entry.is_dir(follow_symlinks=False) and not (Path(entry.path) / ".git").exists():
                    child_dirs.append(entry)
    py_files.sort(key=lambda e: e.name)
    child_dirs.sort(key=lambda e: e.name, reverse=True)
    return _ScannedDirectory(has_pyproject, has_init, tuple(py_files), tuple(child_dirs))


def _updated_walk_frame(frame: _WalkFrame, *, has_pyproject: bool, has_init: bool) -> _WalkFrame:
    cur_name = frame.directory.name
    pyproject = (
        _ModuleOrigin(cur_name, init_pkg=has_init and cur_name.isidentifier()) if has_pyproject else frame.pyproject
    )
    outer = _ModuleOrigin(cur_name) if (not frame.is_root and frame.outer is None and has_init) else frame.outer
    return _WalkFrame(frame.directory, pyproject=pyproject, outer=outer, is_root=frame.is_root)


def _register_discovered_files(
    py_files: Sequence[os.DirEntry[str]],
    dir_prefix: tuple[str, ...] | None,
    units: dict[Path, SourceUnit],
    *,
    already_loaded: AbstractSet[Path],
    init_cache: dict[Path, bool],
    make_loader: Callable[[Path], Callable[[], LoadedSource | None]],
    state: _DiscoveryState,
) -> None:
    for entry in py_files:
        if state.exhausted():
            break
        if not _register_discovered_entry(
            entry,
            dir_prefix,
            units,
            already_loaded=already_loaded,
            init_cache=init_cache,
            make_loader=make_loader,
            state=state,
        ):
            break


def _register_discovered_entry(
    entry: os.DirEntry[str],
    dir_prefix: tuple[str, ...] | None,
    units: dict[Path, SourceUnit],
    *,
    already_loaded: AbstractSet[Path],
    init_cache: dict[Path, bool],
    make_loader: Callable[[Path], Callable[[], LoadedSource | None]],
    state: _DiscoveryState,
) -> bool:
    try:
        if not entry.is_file(follow_symlinks=False):
            return True
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return True
    if st.st_size > _MAX_FILE_BYTES:
        return True
    file_path = Path(entry.path)
    if file_path in units or file_path in already_loaded or st.st_size == 0:
        state.record(0)
        return True
    if dir_prefix is not None:
        stem = entry.name.removesuffix(".py")
        module = ".".join(dir_prefix if entry.name == "__init__.py" else (*dir_prefix, stem)) or None
    else:
        module = _package_module_name(file_path, init_cache=init_cache)
    if state.total_bytes + st.st_size > _MAX_SOURCE_CHARS_PER_ROOT:
        if (loaded := make_loader(file_path)()) is None:
            return True
        if state.total_bytes + len(loaded.source) > _MAX_SOURCE_CHARS_PER_ROOT:
            return False
        text = loaded.source if loaded.source.isascii() else symbol_prefilter_source(loaded.source)
        if _is_index_candidate(text):
            units[file_path] = SourceUnit.lazy(file_path, module, loaded.source, captured=loaded.captured)
        state.record(len(loaded.source))
        return True
    units[file_path] = SourceUnit.lazy_file(file_path, module, loader=make_loader(file_path))
    state.record(st.st_size)
    return True


def _load_root_sources(
    root: Path,
    sources: dict[Path, str],
    *,
    captures: dict[Path, CapturedSource] | None = None,
    source_inputs: PreparedSourceInputs | None = None,
) -> None:
    try:
        resolved_root = root.resolve()
    except OSError:
        return
    count = 0
    source_chars = 0
    for path in _python_files(root):
        if count >= _MAX_FILES_PER_ROOT or source_chars >= _MAX_SOURCE_CHARS_PER_ROOT:
            break
        if (resolved := _resolve_regular_file(path)) is None:
            continue
        if resolved in sources:
            count += 1
            continue
        try:
            resolved.relative_to(resolved_root)
            loaded_source = _load_project_source(resolved, source_inputs=source_inputs)
        except OSError, ValueError, SyntaxError:
            continue
        if loaded_source is None:
            continue
        if source_chars + len(loaded_source.source) > _MAX_SOURCE_CHARS_PER_ROOT:
            break
        sources.setdefault(loaded_source.path, loaded_source.source)
        _remember_candidate_capture(captures, loaded_source)
        source_chars += len(loaded_source.source)
        count += 1


def _resolve_regular_file(path: Path) -> Path | None:
    try:
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_FILE_BYTES:
            return None
        return path.resolve()
    except OSError:
        return None


def _remember_candidate_capture(captures: dict[Path, CapturedSource] | None, loaded_source: LoadedSource) -> None:
    if captures is None or loaded_source.captured is None:
        return
    text = loaded_source.source if loaded_source.source.isascii() else symbol_prefilter_source(loaded_source.source)
    if _is_index_candidate(text):
        captures.setdefault(loaded_source.path, loaded_source.captured)


def _load_project_source(path: Path, *, source_inputs: PreparedSourceInputs | None) -> LoadedSource | None:
    if source_inputs is None:
        return LoadedSource(path, read_python_source(path))
    snapshot = source_inputs.project_snapshot(path)
    if snapshot is None:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_FILE_BYTES + 1)
        if len(raw) > _MAX_FILE_BYTES:
            return None
        snapshot = SourceSnapshot(path, raw)
    return LoadedSource(path, decode_python_source(snapshot), CapturedSource.from_snapshot(snapshot))


def _python_files(root: Path) -> Iterator[Path]:
    for scanned, (directory, dir_names, file_names) in enumerate(os.walk(root), start=1):
        if scanned > _MAX_DIRS_PER_ROOT:
            return
        parent = Path(directory)
        dir_names[:] = [
            name
            for name in sorted(dir_names)
            if not name.startswith(".") and name not in _SKIP_DIRS and not (parent / name / ".git").exists()
        ]
        for name in sorted(file_names):
            if name.endswith(".py"):
                yield parent / name


def _unit_constructor_consumers(candidate: SourceUnit, tree: ast.Module) -> Iterator[tuple[SymbolRef, str]]:
    for owner in tree.body:
        if not isinstance(owner, ast.ClassDef):
            continue
        for symbol in _constructor_annotation_symbols(candidate, owner):
            yield symbol, owner.name


def _constructor_annotation_symbols(candidate: SourceUnit, owner: ast.ClassDef) -> Iterator[SymbolRef]:
    for initializer in _direct_functions(owner):
        if initializer.name != "__init__":
            continue
        parameters = (*initializer.args.posonlyargs, *initializer.args.args, *initializer.args.kwonlyargs)
        for parameter in parameters:
            if parameter.arg != "self":
                yield from _annotation_symbols(candidate, parameter.annotation)
        return


@dataclass(frozen=True, slots=True)
class _ConstructorOperation:
    root: str
    symbol: SymbolRef
    name: str


def _unit_constructor_operations(
    unit: SourceUnit, tree: ast.Module, owned_modules: frozenset[str]
) -> Iterator[tuple[SymbolRef, str]]:
    operations = [
        (method, operation)
        for owner in tree.body
        for method in _direct_functions(owner)
        for operation in _function_constructor_operations(unit, owner, method, owned_modules)
    ]
    if not operations or any(
        isinstance(item, ast.ImportFrom) and any(alias.name == "*" for alias in item.names) for item in walk_ast(tree)
    ):
        return
    rebound = _module_constructor_rebindings(tree)
    shadowed: dict[ast.stmt, frozenset[str]] = {}
    for method, operation in operations:
        if operation.root in rebound:
            continue
        if method not in shadowed:
            shadowed[method] = _bound_constructor_names(method)
        if operation.root not in shadowed[method]:
            yield operation.symbol, operation.name


def _module_constructor_rebindings(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    declarations: dict[str, int] = {}
    for statement in tree.body:
        for name in _module_constructor_declarations(statement):
            declarations[name] = declarations.get(name, 0) + 1
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            names.add(statement.name)
        elif not isinstance(statement, ast.ClassDef | ast.Import | ast.ImportFrom):
            names.update(_bound_constructor_names(statement))
    names.update(name for name, count in declarations.items() if count > 1)
    return frozenset(names)


def _module_constructor_declarations(statement: ast.stmt) -> frozenset[str]:
    if isinstance(statement, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        return frozenset({statement.name})
    return _bound_constructor_names(statement)


def _direct_functions(owner: ast.stmt) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...]:
    match owner:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return (owner,)
        case ast.ClassDef():
            return tuple(item for item in owner.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef))
        case _:
            pass
    return ()


def _function_constructor_operations(
    unit: SourceUnit,
    owner: ast.stmt,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    owned_modules: frozenset[str],
) -> Iterator[_ConstructorOperation]:
    self_symbol = SymbolRef(unit.module or "", owner.name) if isinstance(owner, ast.ClassDef) else None
    for statement in method.body:
        if isinstance(statement, ast.Expr | ast.Assign | ast.AnnAssign | ast.Return):
            operation = _direct_constructor_operation(unit, statement.value, owned_modules)
            if operation is not None and operation.symbol != self_symbol and operation.symbol.module in owned_modules:
                yield operation
        if isinstance(
            statement,
            ast.Return
            | ast.Raise
            | ast.If
            | ast.For
            | ast.AsyncFor
            | ast.While
            | ast.Try
            | ast.TryStar
            | ast.With
            | ast.AsyncWith
            | ast.Match,
        ):
            break


def _direct_constructor_operation(
    unit: SourceUnit, value: ast.expr | None, owned_modules: frozenset[str]
) -> _ConstructorOperation | None:
    if isinstance(value, ast.Await):
        value = value.value
    if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Attribute):
        return None
    if not isinstance(value.func.value, ast.Call):
        return None
    constructor = value.func.value.func
    root = constructor
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return None
    symbol = _owned_constructor_symbol(unit, constructor, owned_modules)
    return _ConstructorOperation(root.id, symbol, value.func.attr) if symbol is not None else None


def _owned_constructor_symbol(
    unit: SourceUnit, expression: ast.expr, owned_modules: frozenset[str]
) -> SymbolRef | None:
    if isinstance(expression, ast.Name):
        return _resolve(unit, expression)
    parts: list[str] = []
    current = expression
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name) or not parts:
        return None
    imported = unit.imports.get(current.id)
    if imported is None or imported.name:
        return None
    ordered = list(reversed(parts))
    module = ".".join((imported.module, *ordered[:-1]))
    if len(ordered) > 1 and not _explicit_constructor_module(unit, module):
        return None
    return SymbolRef(module, ordered[-1]) if module in owned_modules else None


def _explicit_constructor_module(unit: SourceUnit, module: str) -> bool:
    if unit.tree is None:
        return False
    return any(
        alias.name == module and alias.asname is None
        for statement in _module_import_statements(unit.tree)
        if isinstance(statement, ast.Import)
        for alias in statement.names
    )


def _bound_constructor_names(node: ast.AST) -> frozenset[str]:
    names: set[str] = set()
    for item in walk_ast(node):
        match item:
            case (
                ast.Name(id=name, ctx=(ast.Store() | ast.Del()))
                | ast.arg(arg=name)
                | ast.ClassDef(name=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ExceptHandler(name=str(name))
                | ast.MatchAs(name=str(name))
                | ast.MatchStar(name=str(name))
                | ast.MatchMapping(rest=str(name))
            ):
                names.add(name)
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                names.update(alias.asname or alias.name.split(".", 1)[0] for alias in aliases)
            case ast.Attribute(ctx=(ast.Store() | ast.Del())):
                root = item.value
                while isinstance(root, ast.Attribute):
                    root = root.value
                if isinstance(root, ast.Name):
                    names.add(root.id)
            case _:
                pass
    return frozenset(names)


def _class_typed_dependencies(unit: SourceUnit, owner: ast.ClassDef) -> Iterator[SymbolRef]:
    for statement in owner.body:
        if isinstance(statement, ast.AnnAssign):
            yield from _annotation_symbols(unit, statement.annotation)
        if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        parameters = (*statement.args.posonlyargs, *statement.args.args, *statement.args.kwonlyargs)
        for parameter in parameters:
            if parameter.arg not in {"self", "cls"}:
                yield from _annotation_symbols(unit, parameter.annotation)


def _mock_spec_targets(unit: SourceUnit, call: ast.Call) -> Iterator[SymbolRef]:
    if (mock_name := _mock_function_name(unit, call.func)) is None:
        return
    for keyword in call.keywords:
        if keyword.arg in {"spec", "spec_set"} and (target := _direct_base_symbol(unit, keyword.value)) is not None:
            yield target
    if mock_name == "create_autospec" and call.args and (target := _direct_base_symbol(unit, call.args[0])) is not None:
        yield target


_UNITTEST_MOCK = SymbolRef("unittest", "mock")


def _imports_unittest_mock(unit: SourceUnit) -> bool:
    if unit.tree is None:
        return False
    return any(
        symbol.module == "unittest.mock" or symbol == _UNITTEST_MOCK
        for symbols in (unit.imports.values(), _absolute_import_symbols(unit.tree).values())
        for symbol in symbols
    )


def _mock_function_name(unit: SourceUnit, function: ast.expr) -> str | None:
    if isinstance(function, ast.Name):
        return _imported_mock_name(unit, function.id)
    if not isinstance(function, ast.Attribute) or not isinstance(function.value, ast.Name):
        return None
    return _module_mock_name(unit, function.value.id, function.attr)


def _imported_mock_name(unit: SourceUnit, name: str) -> str | None:
    imported = _direct_import_symbol(unit, name)
    if imported is None or imported.module != "unittest.mock":
        return None
    return imported.name if imported.name in {"Mock", "MagicMock", "AsyncMock", "create_autospec"} else None


def _module_mock_name(unit: SourceUnit, module_name: str, method_name: str) -> str | None:
    imported = _direct_import_symbol(unit, module_name)
    if imported not in {SymbolRef("unittest", "mock"), SymbolRef("unittest.mock", "")}:
        return None
    return method_name if method_name in {"Mock", "MagicMock", "AsyncMock", "create_autospec"} else None


def _direct_import_symbol(unit: SourceUnit, name: str) -> SymbolRef | None:
    imported = unit.imports.get(name)
    if imported is not None or unit.tree is None:
        return imported
    return _absolute_import_symbols(unit.tree).get(name)


_ABSOLUTE_IMPORT_SYMBOLS: WeakKeyDictionary[ast.Module, Mapping[str, SymbolRef]] = WeakKeyDictionary()


def _absolute_import_symbols(tree: ast.Module) -> Mapping[str, SymbolRef]:
    if (symbols := _ABSOLUTE_IMPORT_SYMBOLS.get(tree)) is not None:
        return symbols
    first: dict[str, SymbolRef] = {}
    for statement in _module_import_statements(tree):
        match statement:
            case ast.ImportFrom() if statement.level == 0 and statement.module is not None:
                for alias in statement.names:
                    first.setdefault(alias.asname or alias.name, SymbolRef(statement.module, alias.name))
            case ast.Import():
                for alias in statement.names:
                    local = alias.asname or alias.name.partition(".")[0]
                    first.setdefault(local, SymbolRef(alias.name if alias.asname else alias.name.partition(".")[0], ""))
            case _:
                pass
    symbols = _ABSOLUTE_IMPORT_SYMBOLS[tree] = MappingProxyType(first)
    return symbols


def _annotation_symbols(unit: SourceUnit, annotation: ast.expr | None) -> Iterator[SymbolRef]:
    if annotation is None:
        return
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        with suppress(SyntaxError, UnicodeError, RecursionError):
            annotation = ast.parse(annotation.value, mode="eval").body
    for candidate in walk_ast(annotation):
        if isinstance(candidate, (ast.Name, ast.Attribute)) and (symbol := _resolve(unit, candidate)) is not None:
            yield symbol


def _record_import(node: ast.stmt, package: str, result: dict[str, SymbolRef]) -> None:
    if isinstance(node, ast.ImportFrom) and not any(alias.name == "*" for alias in node.names):
        if (target := _relative_module(package, node.level, node.module)) is None:
            return
        for alias in node.names:
            result[alias.asname or alias.name] = SymbolRef(target, alias.name)
    elif isinstance(node, ast.Import):
        for alias in node.names:
            local_name = alias.asname or alias.name.partition(".")[0]
            module = alias.name if alias.asname else local_name
            result[local_name] = SymbolRef(module, "")


def _relative_module(package: str, level: int, module: str | None) -> str | None:
    if level == 0:
        return module
    parts = package.split(".") if package else []
    if level > len(parts) + 1:
        return None
    base = parts[: len(parts) - level + 1]
    if module:
        base.extend(module.split("."))
    return ".".join(base) if base else None


def _outer_package_directory(resolved: Path, root: Path, *, init_cache: dict[Path, bool] | None = None) -> Path | None:
    package_dir: Path | None = None
    for ancestor in resolved.parents:
        if ancestor == root:
            break
        if _cached_is_file(ancestor, "__init__.py", init_cache):
            package_dir = ancestor
    return package_dir
