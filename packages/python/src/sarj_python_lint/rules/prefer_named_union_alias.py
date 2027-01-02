import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._first_party import FirstPartyFacts
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MIN_UNION_ARMS: Final = 3
_MIN_REPEATS: Final = 3
_MIN_SHARED_FILES: Final = 2
_CANDIDATE_TOKENS: Final = ("|", "Union")
_TYPEVAR_TOKENS: Final = ("TypeVar", "ParamSpec", "TypeVarTuple")
_MULTI_UNION_BYTES_RE: Final = re.compile(rb"\|[\s\S]*\||\bUnion\b")
_MULTI_UNION_STR_RE: Final = re.compile(r"\|[\s\S]*\||\bUnion\b")
_TYPEVAR_FACTORIES: Final = frozenset(_TYPEVAR_TOKENS)
_UNEXTRACTABLE_TYPING_SYMBOLS: Final = frozenset({"typing.Self"})
_NONE_QUALIFIED_NAMES: Final = frozenset({"types.NoneType"})
_BUILTIN_TYPES: Final = frozenset(
    {
        "bool",
        "int",
        "float",
        "str",
        "bytes",
        "bytearray",
        "memoryview",
        "complex",
        "object",
        "list",
        "dict",
        "set",
        "frozenset",
        "tuple",
        "type",
        "slice",
        "range",
        "BaseException",
        "Exception",
    }
)
_CANONICAL_TYPING_MAP: Final[Mapping[str, str]] = {
    "typing.List": "builtins.list",
    "typing.Dict": "builtins.dict",
    "typing.Set": "builtins.set",
    "typing.FrozenSet": "builtins.frozenset",
    "typing.Tuple": "builtins.tuple",
    "typing.Type": "builtins.type",
    "typing.Sequence": "collections.abc.Sequence",
    "typing.MutableSequence": "collections.abc.MutableSequence",
    "typing.Mapping": "collections.abc.Mapping",
    "typing.MutableMapping": "collections.abc.MutableMapping",
    "typing.Iterable": "collections.abc.Iterable",
    "typing.Iterator": "collections.abc.Iterator",
    "typing.AsyncIterable": "collections.abc.AsyncIterable",
    "typing.AsyncIterator": "collections.abc.AsyncIterator",
    "typing.Awaitable": "collections.abc.Awaitable",
    "typing.Coroutine": "collections.abc.Coroutine",
    "typing.Callable": "collections.abc.Callable",
    "typing.Collection": "collections.abc.Collection",
    "typing.AbstractSet": "collections.abc.Set",
    "typing.MutableSet": "collections.abc.MutableSet",
}
_LOCAL_MESSAGE: Final = "Name this repeated union with a `type` alias and reuse it instead of writing it inline."
_SHARED_MESSAGE: Final = (
    "This union repeats across modules. Define one shared `type` alias and import it instead of writing it inline."
)
_EXISTING_ALIAS_MESSAGE: Final = "Reuse the existing union alias in this module instead of writing this union inline."

_SHARED_MODELS: Final = """\
class Done: ...


class Refused: ...


class NeedsInput: ...
"""
_LOCAL_BAD: Final = """\
class Done: ...


class Refused: ...


class NeedsInput: ...


def prepare_transfer() -> Done | Refused | NeedsInput: ...


def prepare_payment() -> Done | Refused | NeedsInput: ...


def prepare_refund() -> Done | Refused | NeedsInput: ...
"""
_LOCAL_GOOD: Final = """\
class Done: ...


class Refused: ...


class NeedsInput: ...


type PrepareOutcome = Done | Refused | NeedsInput


def prepare_transfer() -> PrepareOutcome: ...


def prepare_payment() -> PrepareOutcome: ...


def prepare_refund() -> PrepareOutcome: ...
"""
_CROSS_BASE: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/outcomes.py": _SHARED_MODELS,
}
_CROSS_MODULE_A: Final = """\
from app.outcomes import Done, NeedsInput, Refused


def prepare_transfer() -> Done | Refused | NeedsInput: ...
"""
_CROSS_MODULE_B: Final = """\
from app.outcomes import Done, NeedsInput, Refused


def prepare_payment() -> Done | Refused | NeedsInput: ...


def prepare_refund() -> Done | Refused | NeedsInput: ...
"""
_CROSS_SHARED_OUTCOMES: Final = _SHARED_MODELS + "\n\ntype PrepareOutcome = Done | Refused | NeedsInput\n"
_CROSS_GOOD_A: Final = """\
from app.outcomes import PrepareOutcome


def prepare_transfer() -> PrepareOutcome: ...
"""
_CROSS_GOOD_B: Final = """\
from app.outcomes import PrepareOutcome


def prepare_payment() -> PrepareOutcome: ...


def prepare_refund() -> PrepareOutcome: ...
"""


class _ImportBinding(NamedTuple):
    module: str
    symbol: str | None


class _CanonicalType(NamedTuple):
    key: str
    shareable: bool
    has_non_builtin: bool


class _ParsedUnion(NamedTuple):
    arms: tuple[str, ...]
    has_none: bool
    shareable: bool


class _AliasEntry(NamedTuple):
    name: str
    arms: tuple[str, ...]
    has_none: bool


class _GroupKey(NamedTuple):
    owner: Path
    arms: tuple[str, ...]


class _SitePosition(NamedTuple):
    line: int
    column: int


class _UnionOccurrence(NamedTuple):
    path: Path
    line: int
    column: int
    arms: tuple[str, ...]
    has_none: bool
    shareable: bool
    bypasses_alias: bool


class _UnionSite(NamedTuple):
    path: Path
    line: int
    column: int
    message: str


@dataclass(frozen=True, slots=True)
class _ModuleContext:
    path: Path
    module: str | None
    imports: Mapping[str, _ImportBinding]
    defined_names: frozenset[str]
    rebound_names: frozenset[str]
    typevar_names: frozenset[str]
    project_typevars: frozenset[str]
    has_star_import: bool


@dataclass(frozen=True, slots=True)
class _ScopeState:
    shadowed: frozenset[str]
    type_params: frozenset[str]


_EMPTY_SCOPE: Final = _ScopeState(frozenset(), frozenset())
_OCCURRENCES: WeakKeyDictionary[ProjectIndexSet, Mapping[Path, tuple[_UnionSite, ...]]] = WeakKeyDictionary()
_SEARCHES: WeakKeyDictionary[ProjectIndexSet, int] = WeakKeyDictionary()
_MOST_SEARCHES: Final = 4
_MOST_MODULES: Final = 20
_QUALIFIED_NAME: Final = re.compile(r"(?<![\w.])(?!builtins\.|collections\.abc\.|typing\.)(?:\w+\.)+(\w+)")


@final
class PreferNamedUnionAlias(ProjectRule):
    id = "prefer-named-union-alias"
    code = "SARJ891"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give a repeated multi-member type union one named type alias instead of writing it inline.",
        rationale=(
            "Repeating a three-or-more-member union across annotations adds visual noise and lets copies drift "
            "when a variant is added or removed."
        ),
        remediation=(
            "Define one `type` alias for the union (in the module for local repeats, or in a shared module of "
            "the same distribution for cross-module repeats) and reuse it in annotations."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks type annotation positions (function parameters, return types, and annotated assignments) in "
                "non-test, non-test-support, non-generated `.py` modules. Runtime bitwise-OR expressions such as "
                "`isinstance(...)` or `except` clauses, `.pyi` stubs, and `type`/`TypeAlias` definitions are skipped."
            ),
            (
                "Requires at least three distinct non-`None` union members (treating `types.NoneType` as `None`) with "
                "at least one non-builtin member. Builtin-only unions such as `bool | int | str` or "
                "`int | str | list[str]`, unions whose members are all `Literal[...]` (handled by "
                "`prefer-named-literal-alias`), and unions containing `typing.Self`, `Annotated` metadata, stringified "
                "forward references, local or imported `TypeVar`/`ParamSpec`/`TypeVarTuple`, PEP 695 type parameters, "
                "or locally shadowed names are skipped."
            ),
            (
                "Reports all inline sites when a union repeats at least three times in one module, at least three "
                "times across modules of the same Python distribution (when every member resolves to a shareable "
                "non-private symbol), or duplicates an unshadowed module-level union alias in the same module while "
                "preserving `None` presence."
            ),
        ),
        examples={
            "repeated-union": RuleExample(
                title="Three functions repeat the same three-member union",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": '[project]\nname = "example"\n', "app/service.py": _LOCAL_BAD},
                focus_path="app/service.py",
                expected_count=3,
                public=True,
            ),
            "named-union": RuleExample(
                title="Functions reuse one named type alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": '[project]\nname = "example"\n', "app/service.py": _LOCAL_GOOD},
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "cross-module-repeated-union": RuleExample(
                title="Two modules in a distribution repeat the same union",
                outcome=ExampleOutcome.MATCH,
                files={**_CROSS_BASE, "app/transfers.py": _CROSS_MODULE_A, "app/payments.py": _CROSS_MODULE_B},
                focus_path="app/payments.py",
                expected_count=2,
                scenario="cross-module",
                public=True,
            ),
            "cross-module-shared-union": RuleExample(
                title="Modules import one shared union alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "example"\n',
                    "app/outcomes.py": _CROSS_SHARED_OUTCOMES,
                    "app/transfers.py": _CROSS_GOOD_A,
                    "app/payments.py": _CROSS_GOOD_B,
                },
                focus_path="app/payments.py",
                expected_count=0,
                scenario="cross-module",
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or not _is_candidate_context(context):
            return []
        project = context.session.project
        if project is None or (unit := project.unit(context.path)) is None:
            locations = _single_file_locations(context.tree, context.path, module=None)
        else:
            locations = _locations_in(unit, context.tree, project, context.session.first_party)
        return [
            Diagnostic(context.path, item.line, item.column, self.code, item.message, severity=Severity.WARNING)
            for item in locations
            if not context.suppressions.is_suppressed(item.line, self.code)
        ]


def _is_candidate_context(context: PythonFileContext) -> bool:
    return (
        not context.generated
        and context.path.suffix != ".pyi"
        and not is_test_path(context.path)
        and not is_test_support_path(context.path)
        and _has_candidate_token(context.symbol_source)
    )


def _has_candidate_token(source: str) -> bool:
    return any(token in source for token in _CANDIDATE_TOKENS) and _MULTI_UNION_STR_RE.search(source) is not None


def _single_file_locations(tree: ast.Module, path: Path, *, module: str | None) -> tuple[_UnionSite, ...]:
    mod_ctx = _build_module_context(tree, path, module, project_typevars=frozenset())
    occurrences = _collect_annotation_unions(tree, mod_ctx, _collect_module_union_aliases(tree, mod_ctx))
    by_arms: dict[tuple[str, ...], list[_UnionOccurrence]] = defaultdict(list)
    for occ in occurrences:
        by_arms[occ.arms].append(occ)
    found: dict[_SitePosition, _UnionSite] = {}
    for items in by_arms.values():
        repeated = len(items) >= _MIN_REPEATS
        for item in items:
            if item.bypasses_alias:
                found[_SitePosition(item.line, item.column)] = _UnionSite(
                    item.path, item.line, item.column, _EXISTING_ALIAS_MESSAGE
                )
            elif repeated:
                found[_SitePosition(item.line, item.column)] = _UnionSite(
                    item.path, item.line, item.column, _LOCAL_MESSAGE
                )
    return tuple(sorted(found.values()))


def _locations_in(
    unit: SourceUnit, tree: ast.Module, project: ProjectIndexSet, facts: FirstPartyFacts
) -> tuple[_UnionSite, ...]:
    if (cached := _OCCURRENCES.get(project)) is not None:
        return cached.get(unit.path, ())
    own = _unions_of(tree, unit, project_typevars=frozenset())
    if not own:
        return ()
    searches = _SEARCHES[project] = _SEARCHES.get(project, 0) + 1
    if searches <= _MOST_SEARCHES:
        shared = {_ascii_names_to_share(item.arms) for item in own if item.shareable}
        similar = [item for item in project.source_units if item.path == unit.path or _may_name(item, shared, project)]
        if len(similar) <= _MOST_MODULES:
            names = frozenset[str]().union(*map(_names_in, (item.arms for item in own)))
            return _sites_in(project, facts, similar, typevar_names=names).get(unit.path, ())
    found = _OCCURRENCES[project] = _sites_in(project, facts, project.source_units, typevar_names=None)
    return found.get(unit.path, ())


def _ascii_names_to_share(arms: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(filter(str.isascii, _names_in(arm for arm in arms if "Literal" not in arm))))


def _names_in(arms: Iterable[str]) -> frozenset[str]:
    return frozenset(name[1] for arm in arms for name in _QUALIFIED_NAME.finditer(arm))


def _may_name(unit: SourceUnit, unions: Iterable[tuple[str, ...]], project: ProjectIndexSet) -> bool:
    return any(project.unit_may_contain_all(unit, names) for names in unions) and _candidate_unit(project, unit)


def _sites_in(
    project: ProjectIndexSet,
    facts: FirstPartyFacts,
    units: Iterable[SourceUnit],
    *,
    typevar_names: Collection[str] | None,
) -> Mapping[Path, tuple[_UnionSite, ...]]:
    indexed = _index_project_unions(project, facts, units, typevar_names)
    by_path_pos: dict[Path, dict[_SitePosition, _UnionSite]] = defaultdict(dict)
    _record_shared_group_sites(indexed.dist_groups, by_path_pos)
    _record_alias_bypass_sites(indexed.all_occurrences, by_path_pos)
    _record_local_group_sites(indexed.local_groups, by_path_pos)
    return {path: tuple(sorted(positions.values())) for path, positions in by_path_pos.items()}


class _IndexedProject(NamedTuple):
    local_groups: Mapping[_GroupKey, Sequence[_UnionOccurrence]]
    dist_groups: Mapping[_GroupKey, Sequence[_UnionOccurrence]]
    all_occurrences: Sequence[_UnionOccurrence]


def _index_project_unions(
    project: ProjectIndexSet,
    facts: FirstPartyFacts,
    units: Iterable[SourceUnit],
    typevar_names: Collection[str] | None,
) -> _IndexedProject:
    project_typevars = _collect_project_typevars(project, typevar_names)
    local_groups: dict[_GroupKey, list[_UnionOccurrence]] = defaultdict(list)
    dist_groups: dict[_GroupKey, list[_UnionOccurrence]] = defaultdict(list)
    all_occurrences: list[_UnionOccurrence] = []
    for unit in units:
        if not _candidate_unit(project, unit) or (tree := unit.tree_without_keeping_it()) is None:
            continue
        root = distribution_root(unit.path, facts=facts)
        for occ in _unions_of(tree, unit, project_typevars=project_typevars):
            all_occurrences.append(occ)
            local_groups[_GroupKey(unit.path, occ.arms)].append(occ)
            if occ.shareable and root is not None:
                dist_groups[_GroupKey(root, occ.arms)].append(occ)
    return _IndexedProject(local_groups, dist_groups, all_occurrences)


def _unions_of(tree: ast.Module, unit: SourceUnit, *, project_typevars: frozenset[str]) -> tuple[_UnionOccurrence, ...]:
    mod_ctx = _build_module_context(tree, unit.path, unit.module, project_typevars=project_typevars)
    return _collect_annotation_unions(tree, mod_ctx, _collect_module_union_aliases(tree, mod_ctx))


def _collect_project_typevars(project: ProjectIndexSet, names: Collection[str] | None) -> frozenset[str]:
    qualified: set[str] = set()
    for unit in project.source_units:
        if (
            not _is_typevar_candidate(project, unit)
            or not (names is None or _may_define_any(names, unit, project))
            or unit.module is None
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        statements = tuple(_module_scope_statements(tree.body))
        collected_imports = _collect_module_imports(statements, unit.module, is_package=unit.path.name == "__init__.py")
        definitions = _collect_module_definitions(statements, collected_imports.candidates)
        qualified.update(f"{unit.module}.{name}" for name in definitions.typevar_names)
    return frozenset(qualified)


def _may_define_any(names: Collection[str], unit: SourceUnit, project: ProjectIndexSet) -> bool:
    return any(not name.isascii() for name in names) or project.unit_may_contain_any(unit, tuple(names))


def _is_typevar_candidate(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        unit.module is not None
        and unit.path.suffix != ".pyi"
        and not is_test_path(unit.path)
        and project.unit_may_contain_any(unit, _TYPEVAR_TOKENS)
        and not project.is_generated_unit(unit)
    )


def _record_shared_group_sites(
    groups: Mapping[_GroupKey, Sequence[_UnionOccurrence]],
    by_path_pos: Mapping[Path, dict[_SitePosition, _UnionSite]],
) -> None:
    for items in groups.values():
        if len(items) < _MIN_REPEATS or len({item.path for item in items}) < _MIN_SHARED_FILES:
            continue
        for item in items:
            by_path_pos[item.path][_SitePosition(item.line, item.column)] = _UnionSite(
                item.path, item.line, item.column, _SHARED_MESSAGE
            )


def _record_alias_bypass_sites(
    occurrences: Sequence[_UnionOccurrence],
    by_path_pos: Mapping[Path, dict[_SitePosition, _UnionSite]],
) -> None:
    for item in occurrences:
        if not item.bypasses_alias:
            continue
        pos = _SitePosition(item.line, item.column)
        by_path_pos[item.path].setdefault(pos, _UnionSite(item.path, item.line, item.column, _EXISTING_ALIAS_MESSAGE))


def _record_local_group_sites(
    groups: Mapping[_GroupKey, Sequence[_UnionOccurrence]],
    by_path_pos: Mapping[Path, dict[_SitePosition, _UnionSite]],
) -> None:
    for items in groups.values():
        if len(items) < _MIN_REPEATS:
            continue
        for item in items:
            pos = _SitePosition(item.line, item.column)
            by_path_pos[item.path].setdefault(pos, _UnionSite(item.path, item.line, item.column, _LOCAL_MESSAGE))


def _candidate_unit(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        unit.path.suffix != ".pyi"
        and not is_test_path(unit.path)
        and not is_test_support_path(unit.path)
        and project.unit_may_contain_any(unit, _CANDIDATE_TOKENS)
        and project.unit_may_match_regex(unit, _MULTI_UNION_BYTES_RE, _MULTI_UNION_STR_RE)
        and not project.is_generated_unit(unit)
    )


def _matches_existing_alias(
    arms: tuple[str, ...],
    aliases: Sequence[_AliasEntry],
    scope: _ScopeState,
    *,
    site_has_none: bool,
) -> bool:
    for alias in aliases:
        if alias.arms != arms or (alias.has_none and not site_has_none):
            continue
        if alias.name not in scope.shadowed and alias.name not in scope.type_params:
            return True
    return False


def _build_module_context(
    tree: ast.Module, path: Path, module: str | None, *, project_typevars: frozenset[str]
) -> _ModuleContext:
    statements = tuple(_module_scope_statements(tree.body))
    collected_imports = _collect_module_imports(statements, module, is_package=path.name == "__init__.py")
    definitions = _collect_module_definitions(statements, collected_imports.candidates)
    multi_imports = {local for local, targets in collected_imports.candidates.items() if len(targets) > 1}
    import_def_conflict = definitions.defined_names & set(collected_imports.candidates)
    rebound = definitions.rebound_defs | multi_imports | import_def_conflict
    imports = {
        local: next(iter(targets))
        for local, targets in collected_imports.candidates.items()
        if len(targets) == 1 and local not in rebound
    }
    return _ModuleContext(
        path=path,
        module=module,
        imports=imports,
        defined_names=definitions.defined_names - rebound,
        rebound_names=frozenset(rebound),
        typevar_names=definitions.typevar_names,
        project_typevars=project_typevars,
        has_star_import=collected_imports.has_star_import,
    )


class _CollectedImports(NamedTuple):
    candidates: Mapping[str, frozenset[_ImportBinding]]
    has_star_import: bool


def _collect_module_imports(
    statements: Sequence[ast.stmt], module: str | None, *, is_package: bool
) -> _CollectedImports:
    candidates: dict[str, set[_ImportBinding]] = defaultdict(set)
    has_star_import = False
    for stmt in statements:
        match stmt:
            case ast.Import(names=aliases):
                _record_import_aliases(aliases, candidates)
            case ast.ImportFrom():
                if _record_import_from(stmt, module, is_package=is_package, candidates=candidates):
                    has_star_import = True
            case _:
                pass
    return _CollectedImports({k: frozenset(v) for k, v in candidates.items()}, has_star_import)


def _normalize_import_module(module: str) -> str:
    return "typing" if module == "typing_extensions" else module


def _record_import_aliases(aliases: Sequence[ast.alias], candidates: Mapping[str, set[_ImportBinding]]) -> None:
    for alias in aliases:
        local = alias.asname or alias.name.split(".", 1)[0]
        target_mod = alias.name if alias.asname else alias.name.split(".", 1)[0]
        candidates[local].add(_ImportBinding(_normalize_import_module(target_mod), None))


def _record_import_from(
    stmt: ast.ImportFrom,
    module: str | None,
    *,
    is_package: bool,
    candidates: Mapping[str, set[_ImportBinding]],
) -> bool:
    resolved_mod = _resolve_import_from_module(stmt, module, is_package=is_package)
    has_star = False
    for alias in stmt.names:
        if alias.name == "*":
            has_star = True
        elif resolved_mod is not None:
            candidates[alias.asname or alias.name].add(
                _ImportBinding(_normalize_import_module(resolved_mod), alias.name)
            )
    return has_star


class _CollectedDefinitions(NamedTuple):
    defined_names: frozenset[str]
    rebound_defs: frozenset[str]
    typevar_names: frozenset[str]


def _collect_module_definitions(
    statements: Sequence[ast.stmt], import_candidates: Mapping[str, frozenset[_ImportBinding]]
) -> _CollectedDefinitions:
    counts: Counter[str] = Counter()
    typevar_names: set[str] = set()
    for stmt in statements:
        match stmt:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                counts[name] += 1
            case ast.TypeAlias(name=ast.Name(id=name)):
                counts[name] += 1
            case ast.Assign(targets=targets, value=value):
                _record_assign_definitions(targets, value, import_candidates, counts, typevar_names)
            case ast.AnnAssign(target=target, value=value):
                for name in _target_names(target):
                    counts[name] += 1
                if isinstance(target, ast.Name) and value is not None and _is_typevar_call(value, import_candidates):
                    typevar_names.add(target.id)
            case ast.AugAssign(target=ast.Name(id=name)):
                counts[name] += 2
            case _:
                pass
    defined_names = frozenset(counts)
    rebound_defs = frozenset(name for name, count in counts.items() if count > 1)
    return _CollectedDefinitions(defined_names, rebound_defs, frozenset(typevar_names))


def _record_assign_definitions(
    targets: Sequence[ast.expr],
    value: ast.expr,
    import_candidates: Mapping[str, frozenset[_ImportBinding]],
    counts: Counter[str],
    typevar_names: set[str],
) -> None:
    is_single_tv = _is_typevar_call(value, import_candidates)
    for target in targets:
        for name in _target_names(target):
            counts[name] += 1
        match target, value:
            case ast.Name(id=name), _ if is_single_tv:
                typevar_names.add(name)
            case (
                (ast.Tuple(elts=lhs_elts) | ast.List(elts=lhs_elts)),
                (ast.Tuple(elts=rhs_elts) | ast.List(elts=rhs_elts)),
            ) if len(lhs_elts) == len(rhs_elts):
                for lhs, rhs in zip(lhs_elts, rhs_elts, strict=True):
                    if isinstance(lhs, ast.Name) and _is_typevar_call(rhs, import_candidates):
                        typevar_names.add(lhs.id)
            case _:
                pass


def _module_scope_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for stmt in body:
        yield stmt
        match stmt:
            case ast.If(body=inner, orelse=orelse):
                yield from _module_scope_statements(inner)
                yield from _module_scope_statements(orelse)
            case (
                ast.Try(body=inner, handlers=handlers, orelse=orelse, finalbody=finalbody)
                | ast.TryStar(body=inner, handlers=handlers, orelse=orelse, finalbody=finalbody)
            ):
                yield from _module_scope_statements(inner)
                for handler in handlers:
                    yield from _module_scope_statements(handler.body)
                yield from _module_scope_statements(orelse)
                yield from _module_scope_statements(finalbody)
            case _:
                pass


def _resolve_import_from_module(stmt: ast.ImportFrom, module: str | None, *, is_package: bool) -> str | None:
    if stmt.level == 0:
        return stmt.module
    if module is None:
        return None
    package_parts = module.split(".") if is_package else module.split(".")[:-1]
    ascend = stmt.level - 1
    if not package_parts or ascend >= len(package_parts):
        return None
    base_parts = package_parts[: len(package_parts) - ascend]
    if stmt.module:
        base_parts.extend(stmt.module.split("."))
    return ".".join(base_parts) if base_parts else None


def _is_typevar_call(value: ast.expr, import_candidates: Mapping[str, frozenset[_ImportBinding]]) -> bool:
    if not isinstance(value, ast.Call):
        return False
    match value.func:
        case ast.Name(id=name):
            targets = import_candidates.get(name)
            return bool(
                targets
                and len(targets) == 1
                and (binding := next(iter(targets))).module in TYPING_SOURCES
                and binding.symbol in _TYPEVAR_FACTORIES
            )
        case ast.Attribute(value=ast.Name(id=owner), attr=attr) if attr in _TYPEVAR_FACTORIES:
            targets = import_candidates.get(owner)
            return bool(
                targets
                and len(targets) == 1
                and (binding := next(iter(targets))).symbol is None
                and binding.module in TYPING_SOURCES
            )
        case _:
            return False


def _collect_module_union_aliases(tree: ast.Module, ctx: _ModuleContext) -> tuple[_AliasEntry, ...]:
    aliases: list[_AliasEntry] = []
    for stmt in tree.body:
        match stmt:
            case ast.TypeAlias(name=ast.Name(id=alias_name), value=alias_value, type_params=[]):
                name, value = alias_name, alias_value
            case ast.AnnAssign(target=ast.Name(id=alias_name), annotation=ann, value=ast.expr() as alias_value) if (
                _resolves_typing(ann, ctx, _EMPTY_SCOPE, "TypeAlias")
            ):
                name, value = alias_name, alias_value
            case ast.Assign(targets=[ast.Name(id=alias_name)], value=alias_value) if _is_union_expr(
                alias_value, ctx, _EMPTY_SCOPE
            ):
                name, value = alias_name, alias_value
            case _:
                continue
        if name in ctx.rebound_names:
            continue
        parsed = _extract_union(value, ctx, _EMPTY_SCOPE)
        if parsed is not None:
            aliases.append(_AliasEntry(name, parsed.arms, parsed.has_none))
    return tuple(aliases)


def _collect_annotation_unions(
    tree: ast.Module, ctx: _ModuleContext, aliases: Sequence[_AliasEntry]
) -> tuple[_UnionOccurrence, ...]:
    found: list[_UnionOccurrence] = []
    _walk_block(tree.body, ctx, _EMPTY_SCOPE, aliases=aliases, out=found, is_class_body=False)
    return tuple(found)


def _walk_block(
    statements: Sequence[ast.stmt],
    ctx: _ModuleContext,
    scope: _ScopeState,
    *,
    aliases: Sequence[_AliasEntry],
    out: list[_UnionOccurrence],
    is_class_body: bool,
) -> None:
    active_scope = (
        _ScopeState(scope.shadowed | _class_bound_names(statements), scope.type_params) if is_class_body else scope
    )
    for stmt in statements:
        match stmt:
            case ast.TypeAlias():
                continue
            case ast.AnnAssign(annotation=ann):
                if not _resolves_typing(ann, ctx, active_scope, "TypeAlias"):
                    _walk_annotation(ann, ctx, active_scope, aliases=aliases, out=out)
            case ast.ClassDef(body=body, type_params=cls_tparams):
                cls_scope = _ScopeState(
                    active_scope.shadowed, active_scope.type_params | _type_param_names(cls_tparams)
                )
                _walk_block(body, ctx, cls_scope, aliases=aliases, out=out, is_class_body=True)
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                _walk_function(stmt, ctx, sig_parent=active_scope, body_parent=scope, aliases=aliases, out=out)
            case _:
                for sub_body in _nested_statement_blocks(stmt):
                    _walk_block(sub_body, ctx, active_scope, aliases=aliases, out=out, is_class_body=is_class_body)


def _walk_function(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef,
    ctx: _ModuleContext,
    *,
    sig_parent: _ScopeState,
    body_parent: _ScopeState,
    aliases: Sequence[_AliasEntry],
    out: list[_UnionOccurrence],
) -> None:
    fn_tparams = sig_parent.type_params | _type_param_names(stmt.type_params)
    sig_scope = _ScopeState(sig_parent.shadowed, fn_tparams)
    for arg in _all_args(stmt.args):
        if arg.annotation is not None:
            _walk_annotation(arg.annotation, ctx, sig_scope, aliases=aliases, out=out)
    if stmt.returns is not None:
        _walk_annotation(stmt.returns, ctx, sig_scope, aliases=aliases, out=out)
    body_scope = _ScopeState(body_parent.shadowed | _function_bound_names(stmt.args, stmt.body), fn_tparams)
    _walk_block(stmt.body, ctx, body_scope, aliases=aliases, out=out, is_class_body=False)


def _nested_statement_blocks(stmt: ast.stmt) -> Iterator[Sequence[ast.stmt]]:
    match stmt:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            yield body
            yield orelse
        case ast.With(body=body) | ast.AsyncWith(body=body):
            yield body
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            yield body
            for handler in handlers:
                yield handler.body
            yield orelse
            yield finalbody
        case ast.Match(cases=cases):
            for case in cases:
                yield case.body
        case _:
            return


def _type_param_names(params: Sequence[ast.type_param]) -> frozenset[str]:
    return frozenset(
        param.name for param in params if isinstance(param, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
    )


def _all_args(args: ast.arguments) -> Iterator[ast.arg]:
    yield from args.posonlyargs
    yield from args.args
    if args.vararg is not None:
        yield args.vararg
    yield from args.kwonlyargs
    if args.kwarg is not None:
        yield args.kwarg


def _function_bound_names(args: ast.arguments, body: Sequence[ast.stmt]) -> frozenset[str]:
    names = {arg.arg for arg in _all_args(args)}
    names.update(_scope_local_names(body))
    return frozenset(names)


def _class_bound_names(statements: Sequence[ast.stmt]) -> frozenset[str]:
    return frozenset(_scope_local_names(statements))


def _scope_local_names(statements: Sequence[ast.stmt]) -> set[str]:
    names: set[str] = set()
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda)):
            continue
        match node:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                names.add(name)
                continue
            case ast.TypeAlias(name=ast.Name(id=name)):
                names.add(name)
                continue
            case ast.Name(id=name, ctx=ast.Store()):
                names.add(name)
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                for alias in aliases:
                    if alias.name != "*":
                        names.add(alias.asname or alias.name.split(".", 1)[0])
            case (
                ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
            ):
                names.add(name)
            case _:
                pass
        pending.extend(children(node))
    return names


def _target_names(target: ast.expr) -> Iterator[str]:
    match target:
        case ast.Name(id=name):
            yield name
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            for elt in elts:
                yield from _target_names(elt)
        case ast.Starred(value=inner):
            yield from _target_names(inner)
        case _:
            return


def _walk_annotation(
    node: ast.expr,
    ctx: _ModuleContext,
    scope: _ScopeState,
    *,
    aliases: Sequence[_AliasEntry],
    out: list[_UnionOccurrence],
) -> None:
    if _is_union_expr(node, ctx, scope):
        parsed = _extract_union(node, ctx, scope)
        if parsed is not None:
            bypasses = _matches_existing_alias(parsed.arms, aliases, scope, site_has_none=parsed.has_none)
            out.append(
                _UnionOccurrence(
                    ctx.path,
                    node.lineno,
                    node.col_offset + 1,
                    parsed.arms,
                    parsed.has_none,
                    parsed.shareable,
                    bypasses,
                )
            )
        for member in _flatten_union(node, ctx, scope):
            if not _is_none_arm(member, ctx, scope):
                _walk_annotation(member, ctx, scope, aliases=aliases, out=out)
        return
    if isinstance(node, ast.Subscript):
        if _resolves_typing(node.value, ctx, scope, "Annotated"):
            if isinstance(node.slice, ast.Tuple) and node.slice.elts:
                _walk_annotation(node.slice.elts[0], ctx, scope, aliases=aliases, out=out)
            return
        if _resolves_typing(node.value, ctx, scope, "Literal"):
            return
        _walk_subscript_args(node.slice, ctx, scope, aliases=aliases, out=out)


def _walk_subscript_args(
    node: ast.expr,
    ctx: _ModuleContext,
    scope: _ScopeState,
    *,
    aliases: Sequence[_AliasEntry],
    out: list[_UnionOccurrence],
) -> None:
    match node:
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            for elt in elts:
                _walk_subscript_args(elt, ctx, scope, aliases=aliases, out=out)
        case _:
            _walk_annotation(node, ctx, scope, aliases=aliases, out=out)


def _is_union_expr(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> bool:
    match node:
        case ast.BinOp(op=ast.BitOr()):
            return True
        case ast.Subscript(value=value):
            return _resolves_typing(value, ctx, scope, "Union") or _resolves_typing(value, ctx, scope, "Optional")
        case _:
            return False


def _is_none_arm(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> bool:
    match node:
        case ast.Constant(value=None):
            return True
        case ast.Name() | ast.Attribute():
            canon = _canonicalize_type(node, ctx, scope)
            return canon is not None and canon.key in _NONE_QUALIFIED_NAMES
        case _:
            return False


def _flatten_union(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> list[ast.expr]:
    members: list[ast.expr] = []
    pending: list[ast.expr] = [node]
    while pending:
        current = pending.pop()
        match current:
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                pending.extend((right, left))
            case ast.Subscript(value=value, slice=sl) if _resolves_typing(value, ctx, scope, "Union"):
                if isinstance(sl, ast.Tuple):
                    pending.extend(reversed(sl.elts))
                else:
                    pending.append(sl)
            case ast.Subscript(value=value, slice=sl) if _resolves_typing(value, ctx, scope, "Optional"):
                members.append(ast.Constant(value=None))
                pending.append(sl)
            case _:
                members.append(current)
    return members


def _extract_union(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> _ParsedUnion | None:
    raw_members = _flatten_union(node, ctx, scope)
    has_none = False
    canonical_arms: set[str] = set()
    all_shareable = True
    all_literal = True
    has_non_builtin = False
    for member in raw_members:
        if _is_none_arm(member, ctx, scope):
            has_none = True
            continue
        if not (isinstance(member, ast.Subscript) and _resolves_typing(member.value, ctx, scope, "Literal")):
            all_literal = False
        if (canon := _canonicalize_type(member, ctx, scope)) is None:
            return None
        canonical_arms.add(canon.key)
        all_shareable = all_shareable and canon.shareable
        has_non_builtin = has_non_builtin or canon.has_non_builtin
    if len(canonical_arms) < _MIN_UNION_ARMS or all_literal or not has_non_builtin:
        return None
    return _ParsedUnion(tuple(sorted(canonical_arms)), has_none, all_shareable)


def _canonicalize_type(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> _CanonicalType | None:
    if _is_union_expr(node, ctx, scope):
        return _canonicalize_nested_union(node, ctx, scope)
    match node:
        case ast.Constant(value=None):
            return _CanonicalType("builtins.None", shareable=True, has_non_builtin=False)
        case ast.Constant(value=value) if value is Ellipsis:
            return _CanonicalType("...", shareable=True, has_non_builtin=False)
        case ast.Name(id=name):
            return _canonicalize_name(name, ctx, scope)
        case ast.Attribute():
            return _canonicalize_attribute(node, ctx, scope)
        case ast.Subscript():
            return _canonicalize_subscript(node, ctx, scope)
        case _:
            return None


def _canonicalize_nested_union(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> _CanonicalType | None:
    arm_keys: set[str] = set()
    shareable = True
    has_non_builtin = False
    for member in _flatten_union(node, ctx, scope):
        if (canon := _canonicalize_type(member, ctx, scope)) is None:
            return None
        arm_keys.add(canon.key)
        shareable = shareable and canon.shareable
        has_non_builtin = has_non_builtin or canon.has_non_builtin
    return _CanonicalType(" | ".join(sorted(arm_keys)), shareable, has_non_builtin)


def _canonicalize_subscript(node: ast.Subscript, ctx: _ModuleContext, scope: _ScopeState) -> _CanonicalType | None:
    if _resolves_typing(node.value, ctx, scope, "Annotated"):
        return None
    if _resolves_typing(node.value, ctx, scope, "Literal"):
        return _canonicalize_literal(node.slice)
    if (base := _canonicalize_type(node.value, ctx, scope)) is None or (
        args := _canonicalize_subscript_slice(node.slice, ctx, scope)
    ) is None:
        return None
    return _CanonicalType(
        f"{base.key}[{args.key}]",
        base.shareable and args.shareable,
        base.has_non_builtin or args.has_non_builtin,
    )


def _is_non_builtin_qualified(qualified: str) -> bool:
    return not qualified.startswith("builtins.") and qualified != "typing.Any"


def _canonicalize_name(name: str, ctx: _ModuleContext, scope: _ScopeState) -> _CanonicalType | None:
    if name in scope.shadowed or name in scope.type_params or name in ctx.typevar_names or name in ctx.rebound_names:
        return None
    if (binding := ctx.imports.get(name)) is not None:
        if binding.symbol is None:
            return None
        qualified = _normalize_qualified(f"{binding.module}.{binding.symbol}")
        if qualified in _UNEXTRACTABLE_TYPING_SYMBOLS or qualified in ctx.project_typevars:
            return None
        shareable = not binding.symbol.startswith("_") and not any(
            part.startswith("_") for part in binding.module.split(".")
        )
        return _CanonicalType(qualified, shareable, _is_non_builtin_qualified(qualified))
    if name in ctx.defined_names:
        prefix = ctx.module if ctx.module is not None else f"<local:{ctx.path}>"
        shareable = (
            ctx.module is not None
            and not name.startswith("_")
            and not any(part.startswith("_") for part in ctx.module.split("."))
        )
        return _CanonicalType(f"{prefix}.{name}", shareable, has_non_builtin=True)
    if name in _BUILTIN_TYPES and not ctx.has_star_import:
        return _CanonicalType(f"builtins.{name}", shareable=True, has_non_builtin=False)
    return None


def _canonicalize_attribute(node: ast.Attribute, ctx: _ModuleContext, scope: _ScopeState) -> _CanonicalType | None:
    parts: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    root = current.id
    if root in scope.shadowed or root in scope.type_params or root in ctx.typevar_names or root in ctx.rebound_names:
        return None
    ordered = list(reversed(parts))
    if (binding := ctx.imports.get(root)) is not None:
        prefix = binding.module if binding.symbol is None else f"{binding.module}.{binding.symbol}"
        qualified = _normalize_qualified(".".join((prefix, *ordered)))
        if qualified in _UNEXTRACTABLE_TYPING_SYMBOLS or qualified in ctx.project_typevars:
            return None
        shareable = not any(part.startswith("_") for part in qualified.split("."))
        return _CanonicalType(qualified, shareable, _is_non_builtin_qualified(qualified))
    if root in ctx.defined_names:
        prefix = ctx.module if ctx.module is not None else f"<local:{ctx.path}>"
        qualified = ".".join((prefix, root, *ordered))
        shareable = (
            ctx.module is not None
            and not any(part.startswith("_") for part in ctx.module.split("."))
            and not any(part.startswith("_") for part in (root, *ordered))
        )
        return _CanonicalType(qualified, shareable, has_non_builtin=True)
    return None


def _canonicalize_subscript_slice(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> _CanonicalType | None:
    if isinstance(node, ast.Tuple):
        parts: list[str] = []
        shareable = True
        has_non_builtin = False
        for elt in node.elts:
            if (item := _canonicalize_subscript_item(elt, ctx, scope)) is None:
                return None
            parts.append(item.key)
            shareable = shareable and item.shareable
            has_non_builtin = has_non_builtin or item.has_non_builtin
        return _CanonicalType(", ".join(parts), shareable, has_non_builtin)
    return _canonicalize_subscript_item(node, ctx, scope)


def _canonicalize_subscript_item(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState) -> _CanonicalType | None:
    if isinstance(node, ast.List):
        parts: list[str] = []
        shareable = True
        has_non_builtin = False
        for elt in node.elts:
            if (canon := _canonicalize_type(elt, ctx, scope)) is None:
                return None
            parts.append(canon.key)
            shareable = shareable and canon.shareable
            has_non_builtin = has_non_builtin or canon.has_non_builtin
        return _CanonicalType("[" + ", ".join(parts) + "]", shareable, has_non_builtin)
    return _canonicalize_type(node, ctx, scope)


def _canonicalize_literal(node: ast.expr) -> _CanonicalType | None:
    elts = node.elts if isinstance(node, ast.Tuple) else [node]
    values: set[str] = set()
    for elt in elts:
        if (lit := _literal_atom_key(elt)) is None:
            return None
        values.add(lit)
    if not values:
        return None
    return _CanonicalType(f"typing.Literal[{', '.join(sorted(values))}]", shareable=True, has_non_builtin=False)


def _literal_atom_key(node: ast.expr) -> str | None:
    match node:
        case ast.Constant(value=value) if isinstance(value, (str, bytes, bool, int, type(None))):
            return f"{type(value).__name__}:{value!r}"
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as num)) if not isinstance(num, bool):
            return f"int:{-num!r}"
        case _:
            return None


def _normalize_qualified(qualified: str) -> str:
    if qualified.startswith("typing_extensions."):
        qualified = "typing." + qualified.removeprefix("typing_extensions.")
    return _CANONICAL_TYPING_MAP.get(qualified, qualified)


def _resolves_typing(node: ast.expr, ctx: _ModuleContext, scope: _ScopeState, symbol: str) -> bool:
    match node:
        case ast.Name(id=name) if name not in scope.shadowed and name not in scope.type_params:
            binding = ctx.imports.get(name)
            return binding is not None and binding.module in TYPING_SOURCES and binding.symbol == symbol
        case ast.Attribute(value=ast.Name(id=owner), attr=attr) if (
            attr == symbol and owner not in scope.shadowed and owner not in scope.type_params
        ):
            binding = ctx.imports.get(owner)
            return binding is not None and binding.symbol is None and binding.module in TYPING_SOURCES
        case _:
            return False
