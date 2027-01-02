import ast
from collections import defaultdict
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
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef
from sarj_python_lint.rules._qualified_names import may_define_any, names_in


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._first_party import FirstPartyFacts


_MIN_REPEATS: Final = 3
_MIN_SHARED_FILES: Final = 2
_MIN_ANNOTATED_ARGS: Final = 2
_MIN_SARJ891_UNION_ARMS: Final = 3
_CANDIDATE_TOKENS: Final = ("Field", "StringConstraints")
_TYPEVAR_TOKENS: Final = ("TypeVar", "ParamSpec", "TypeVarTuple")
_TYPEVAR_FACTORIES: Final = frozenset(_TYPEVAR_TOKENS)
_CONSTRAINT_PROVIDERS: Final = frozenset(
    {
        "pydantic.Field",
        "pydantic.fields.Field",
        "pydantic.StringConstraints",
        "pydantic.types.StringConstraints",
    }
)
_FIELD_PROVIDERS: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_CONSTRAINT_KWARGS: Final = frozenset(
    {
        "gt",
        "ge",
        "lt",
        "le",
        "multiple_of",
        "allow_inf_nan",
        "min_length",
        "max_length",
        "pattern",
        "strict",
        "strip_whitespace",
        "to_lower",
        "to_upper",
        "max_digits",
        "decimal_places",
        "coerce_numbers_to_str",
    }
)
_METADATA_KWARGS: Final = frozenset(
    {
        "default",
        "default_factory",
        "alias",
        "alias_priority",
        "validation_alias",
        "serialization_alias",
        "title",
        "description",
        "examples",
        "exclude",
        "exclude_if",
        "deprecated",
        "repr",
        "frozen",
        "init",
        "init_var",
        "kw_only",
        "json_schema_extra",
        "validate_default",
        "fail_fast",
    }
)
_TIMEDELTA_KWARGS: Final = frozenset({"days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks"})
_SKIP_JSON_SCHEMA: Final = frozenset({"pydantic.SkipJsonSchema", "pydantic.json_schema.SkipJsonSchema"})
_CLASS_METADATA_WRAPPERS: Final = frozenset({"ClassVar", "Final"})
_INITVAR_QUALIFIED: Final = frozenset({"dataclasses.InitVar"})
_NONE_QUALIFIED_NAMES: Final = frozenset({"types.NoneType"})
_UNEXTRACTABLE_TYPING_SYMBOLS: Final = frozenset({"typing.Self"})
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
_GENERIC_SCALAR_QUALIFIED: Final = frozenset(
    {
        "builtins.bool",
        "builtins.int",
        "builtins.float",
        "builtins.str",
        "builtins.bytes",
        "builtins.bytearray",
        "builtins.memoryview",
        "builtins.complex",
        "builtins.object",
        "builtins.type",
        "builtins.slice",
        "builtins.range",
        "builtins.BaseException",
        "builtins.Exception",
        "decimal.Decimal",
        "pydantic.PositiveInt",
        "pydantic.NonNegativeInt",
        "pydantic.NegativeInt",
        "pydantic.NonPositiveInt",
        "pydantic.PositiveFloat",
        "pydantic.NonNegativeFloat",
        "pydantic.NegativeFloat",
        "pydantic.NonPositiveFloat",
        "pydantic.FiniteFloat",
        "pydantic.StrictStr",
        "pydantic.StrictInt",
        "pydantic.StrictFloat",
        "pydantic.StrictBool",
        "pydantic.StrictBytes",
    }
)
_SARJ614_FORBIDDEN_LAX_SCALARS: Final = frozenset(
    {
        "builtins.bool",
        "builtins.int",
        "builtins.float",
        "builtins.str",
        "builtins.bytes",
        "builtins.bytearray",
        "builtins.memoryview",
        "builtins.complex",
        "decimal.Decimal",
        "pydantic.PositiveInt",
        "pydantic.NonNegativeInt",
        "pydantic.NegativeInt",
        "pydantic.NonPositiveInt",
        "pydantic.PositiveFloat",
        "pydantic.NonNegativeFloat",
        "pydantic.NegativeFloat",
        "pydantic.NonPositiveFloat",
        "pydantic.FiniteFloat",
        "pydantic.StrictStr",
        "pydantic.StrictInt",
        "pydantic.StrictFloat",
        "pydantic.StrictBool",
        "pydantic.StrictBytes",
    }
)
_CONTAINER_QUALIFIED: Final = frozenset(
    {
        "builtins.list",
        "builtins.tuple",
        "builtins.set",
        "builtins.frozenset",
        "builtins.dict",
        "collections.abc.Sequence",
        "collections.abc.MutableSequence",
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
        "collections.abc.Set",
        "collections.abc.MutableSet",
        "collections.abc.Iterable",
        "collections.abc.Collection",
    }
)
_CANONICAL_SYMBOL_MAP: Final[Mapping[str, str]] = {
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
    "typing.Collection": "collections.abc.Collection",
    "typing.AbstractSet": "collections.abc.Set",
    "typing.MutableSet": "collections.abc.MutableSet",
    "types.NoneType": "builtins.NoneType",
    "pydantic.types.PositiveInt": "pydantic.PositiveInt",
    "pydantic.types.NonNegativeInt": "pydantic.NonNegativeInt",
    "pydantic.types.NegativeInt": "pydantic.NegativeInt",
    "pydantic.types.NonPositiveInt": "pydantic.NonPositiveInt",
    "pydantic.types.PositiveFloat": "pydantic.PositiveFloat",
    "pydantic.types.NonNegativeFloat": "pydantic.NonNegativeFloat",
    "pydantic.types.NegativeFloat": "pydantic.NegativeFloat",
    "pydantic.types.NonPositiveFloat": "pydantic.NonPositiveFloat",
    "pydantic.types.FiniteFloat": "pydantic.FiniteFloat",
    "pydantic.types.StrictStr": "pydantic.StrictStr",
    "pydantic.types.StrictInt": "pydantic.StrictInt",
    "pydantic.types.StrictFloat": "pydantic.StrictFloat",
    "pydantic.types.StrictBool": "pydantic.StrictBool",
    "pydantic.types.StrictBytes": "pydantic.StrictBytes",
    "pydantic.types.SecretStr": "pydantic.SecretStr",
    "pydantic.types.SecretBytes": "pydantic.SecretBytes",
}
_EXACT_FLOAT_INT_LIMIT: Final = 1 << 53

_LOCAL_MESSAGE: Final = (
    "Name this repeated constrained field type with an `Annotated` alias and reuse it instead of repeating "
    "the constraints inline."
)
_SHARED_MESSAGE: Final = (
    "This constrained field type repeats across modules. Define one shared `Annotated` alias and import it "
    "instead of repeating the constraints inline."
)
_EXISTING_ALIAS_MESSAGE: Final = (
    "Reuse the existing constrained type alias in this module instead of repeating these field constraints inline."
)

_LOCAL_BAD: Final = """\
from pydantic import BaseModel, Field

MAX_KEY_LEN = 256


class UploadRequest(BaseModel):
    storage_path: str = Field(min_length=1, max_length=MAX_KEY_LEN)


class ConfirmUpload(BaseModel):
    file_key: str = Field(min_length=1, max_length=MAX_KEY_LEN)


class DiscardUpload(BaseModel):
    file_key: str = Field(min_length=1, max_length=MAX_KEY_LEN)
"""
_LOCAL_GOOD: Final = """\
from typing import Annotated

from pydantic import BaseModel, Field

MAX_KEY_LEN = 256
StoragePath = Annotated[str, Field(min_length=1, max_length=MAX_KEY_LEN)]


class UploadRequest(BaseModel):
    storage_path: StoragePath


class ConfirmUpload(BaseModel):
    file_key: StoragePath


class DiscardUpload(BaseModel):
    file_key: StoragePath
"""
_CROSS_ENUM: Final = """\
from enum import StrEnum


class Language(StrEnum):
    EN = "en"
    AR = "ar"
"""
_CROSS_ENUM_SHARED: Final = """\
from enum import StrEnum
from typing import Annotated

from pydantic import Field


class Language(StrEnum):
    EN = "en"
    AR = "ar"


CoercedLanguage = Annotated[Language, Field(strict=False)]
"""
_CROSS_MODULE_A: Final = """\
from pydantic import BaseModel, Field

from app.domain import Language


class VoiceJob(BaseModel, strict=True):
    language: Language = Field(strict=False)
"""
_CROSS_MODULE_B: Final = """\
from pydantic import BaseModel, Field

from app.domain import Language


class CallSummary(BaseModel, strict=True):
    source_language: Language = Field(strict=False)
    target_language: Language | None = Field(default=None, strict=False)
"""
_CROSS_GOOD_A: Final = """\
from pydantic import BaseModel

from app.domain import CoercedLanguage


class VoiceJob(BaseModel, strict=True):
    language: CoercedLanguage
"""
_CROSS_GOOD_B: Final = """\
from pydantic import BaseModel

from app.domain import CoercedLanguage


class CallSummary(BaseModel, strict=True):
    source_language: CoercedLanguage
    target_language: CoercedLanguage | None = None
"""


class _ConstraintImportBinding(NamedTuple):
    module: str
    symbol: str | None


class _ConstraintEntry(NamedTuple):
    name: str
    value: str


_SARJ645_CONSTRAINTS: Final = (_ConstraintEntry("min_length", "int:1"),)
_LAX_ONLY_CONSTRAINTS: Final = (_ConstraintEntry("strict", "bool:False"),)


class _CanonicalType(NamedTuple):
    key: str
    shareable: bool
    is_domain: bool


class _CanonicalValue(NamedTuple):
    key: str
    is_named_const: bool
    shareable: bool


class _ParsedConstraints(NamedTuple):
    items: tuple[_ConstraintEntry, ...]
    has_named_const: bool
    has_shareable_named_const: bool
    shareable: bool


class _ConstraintKey(NamedTuple):
    base_key: str
    constraints: tuple[_ConstraintEntry, ...]


class _AliasEntry(NamedTuple):
    name: str
    lineno: int
    key: _ConstraintKey
    has_none: bool


class _GroupKey(NamedTuple):
    owner: Path
    key: _ConstraintKey


class _ConstraintSitePosition(NamedTuple):
    line: int
    column: int


class _ParsedConstraintInfo(NamedTuple):
    key: _ConstraintKey
    shareable: bool
    domain_specific: bool
    has_none: bool


class _FieldOccurrence(NamedTuple):
    path: Path
    line: int
    column: int
    key: _ConstraintKey
    shareable: bool
    domain_specific: bool
    bypasses_alias: bool


class _FieldSite(NamedTuple):
    path: Path
    line: int
    column: int
    message: str


@dataclass(frozen=True, slots=True)
class _SingleFileHandle:
    project: ProjectIndexSet
    unit: SourceUnit


@dataclass(frozen=True, slots=True)
class _CollectedImports:
    imports: Mapping[str, _ConstraintImportBinding]
    conflicts: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ModuleDefinitions:
    counts: Mapping[str, int]
    deleted: frozenset[str]


@dataclass(frozen=True, slots=True)
class _UnwrappedOptional:
    node: ast.expr | None
    has_none: bool


@dataclass(frozen=True, slots=True)
class _QualifiedImport:
    qualified: str
    shareable: bool


@dataclass(frozen=True, slots=True)
class _ModuleContext:
    path: Path
    module: str | None
    imports: Mapping[str, _ConstraintImportBinding]
    defined_names: frozenset[str]
    rebound_names: frozenset[str]
    typevar_names: frozenset[str]
    project_typevars: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ClassScope:
    shadowed: frozenset[str]
    type_params: frozenset[str]


@dataclass(slots=True)
class _ConstraintAccumulator:
    merged: dict[str, str]
    has_named: bool = False
    has_shareable_named: bool = False
    shareable: bool = True

    def add(self, parsed: _ParsedConstraints) -> bool:
        for entry in parsed.items:
            if entry.name in self.merged and self.merged[entry.name] != entry.value:
                return False
            self.merged[entry.name] = entry.value
        self.has_named = self.has_named or parsed.has_named_const
        self.has_shareable_named = self.has_shareable_named or parsed.has_shareable_named_const
        self.shareable = self.shareable and parsed.shareable
        return True

    def sorted_entries(self) -> tuple[_ConstraintEntry, ...]:
        return tuple(_ConstraintEntry(name, value) for name, value in sorted(self.merged.items()))


_OCCURRENCES: WeakKeyDictionary[ProjectIndexSet, Mapping[Path, tuple[_FieldSite, ...]]] = WeakKeyDictionary()
_SEARCHES: WeakKeyDictionary[ProjectIndexSet, int] = WeakKeyDictionary()
_MOST_SEARCHES: Final = 4
_MOST_MODULES: Final = 20
_CONSTANT_NAME: Final = re.compile(r"const:(?:\w+\.)+(\w+)")


@final
class PreferNamedFieldConstraintAlias(ProjectRule):
    id = "prefer-named-field-constraint-alias"
    code = "SARJ893"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give a repeated constrained Pydantic field type one named Annotated alias instead of repeating constraints inline.",
        rationale=(
            "Repeating the same base type and Pydantic Field or StringConstraints bounds across models adds "
            "ceremony without semantic distinction and lets validation rules drift when bounds or strictness change."
        ),
        remediation=(
            "Define one `Annotated[T, Field(...)]` alias (in the module for local repeats, or in a shared module "
            "of the same distribution for cross-module repeats) and reuse it across model fields, keeping field-only "
            "metadata such as `default`, `alias`, or `description` on the field."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks fields on top-level source-proven Pydantic `BaseModel` and `BaseSettings` subclasses in "
                "non-test, non-test-support, non-generated `.py` modules. `.pyi` stubs, private attributes (`_*`), "
                "`model_config`, `ClassVar`/`Final`/`InitVar` declarations, and module-level alias definitions are skipped."
            ),
            (
                "Matches constraints from import-proven `pydantic.Field` and `pydantic.StringConstraints` in either "
                "the field default or `Annotated[...]` (including directly inside container type arguments), "
                "normalizing top-level `| None` / `Optional` / `SkipJsonSchema[None]` while preserving `None` inside "
                "nested containers, and ignoring top-level field metadata such as `default`, `alias`, and `description`."
            ),
            (
                "Excludes bare `str` with only `min_length=1` (covered by `prefer-shared-nonempty-str`), "
                "`Field(strict=False)` on primitive numeric/string scalars (covered by `no-pydantic-validation-opt-out`), "
                "multi-member domain unions with three or more arms (covered by `prefer-named-union-alias`), "
                "`Field(discriminator=...)`, dynamic or starred constraint arguments, `Annotated` entries with "
                "non-constraint metadata (such as validators or serializers), element-level metadata inside container "
                "`Annotated` nodes, `typing.Self`, `TypeVar`/`ParamSpec`/`TypeVarTuple`, PEP 695 type parameters, "
                "stringified forward references, and shadowed or rebound names."
            ),
            (
                "Reports all inline sites when a constrained type repeats at least three times in one module, at "
                "least three times across modules of the same Python distribution when the base type is a shareable "
                "domain type or a constraint uses a shareable named constant, or bypasses an earlier unshadowed "
                "same-module constraint-only alias for a domain type or named-constant constraint without weakening "
                "nullability."
            ),
        ),
        examples={
            "repeated-field-constraint": RuleExample(
                title="Three models repeat the same constrained field type",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": '[project]\nname = "example"\n', "app/models.py": _LOCAL_BAD},
                focus_path="app/models.py",
                expected_count=3,
                public=True,
            ),
            "named-field-constraint": RuleExample(
                title="Models reuse one named Annotated constraint alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": '[project]\nname = "example"\n', "app/models.py": _LOCAL_GOOD},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "cross-module-repeated-constraint": RuleExample(
                title="Two modules in a distribution repeat a constrained domain type",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "example"\n',
                    "app/domain.py": _CROSS_ENUM,
                    "app/jobs.py": _CROSS_MODULE_A,
                    "app/summaries.py": _CROSS_MODULE_B,
                },
                focus_path="app/summaries.py",
                expected_count=2,
                scenario="cross-module",
                public=True,
            ),
            "cross-module-shared-constraint": RuleExample(
                title="Modules import one shared constrained domain alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "example"\n',
                    "app/domain.py": _CROSS_ENUM_SHARED,
                    "app/jobs.py": _CROSS_GOOD_A,
                    "app/summaries.py": _CROSS_GOOD_B,
                },
                focus_path="app/summaries.py",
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
        if project is None or (unit := project.unit(context.path)) is None or unit.module is None:
            handle = _single_file_handle(context)
            locations = _single_file_locations(handle.project, handle.unit, context.tree)
        else:
            locations = _locations_in(unit, context.tree, project, context.session.first_party)
        return [
            Diagnostic(context.path, item.line, item.column, self.code, item.message, severity=Severity.WARNING)
            for item in locations
            if not context.suppressions.is_suppressed(item.line, self.code)
        ]


def _single_file_handle(context: PythonFileContext) -> _SingleFileHandle:
    single_project = ProjectIndexSet.single(context.path, context.source)
    unit = SourceUnit(
        context.path,
        "__snippet__",
        context.source,
        context.tree,
        {
            name: SymbolRef(target.module, target.symbol or "")
            for name, target in context.module_imports.bindings.items()
        },
    )
    return _SingleFileHandle(project=single_project.with_unit(unit), unit=unit)


def _is_candidate_context(context: PythonFileContext) -> bool:
    return (
        not context.generated
        and context.path.suffix != ".pyi"
        and not is_test_path(context.path)
        and not is_test_support_path(context.path)
        and any(token in context.symbol_source for token in _CANDIDATE_TOKENS)
    )


def _single_file_locations(project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module) -> tuple[_FieldSite, ...]:
    mod_ctx = _build_module_context(tree, unit.path, module=None, project_typevars=frozenset())
    aliases = _collect_module_constraint_aliases(tree, mod_ctx)
    occurrences = _collect_module_occurrences(project, unit, tree, mod_ctx, aliases)
    by_key: dict[_ConstraintKey, list[_FieldOccurrence]] = defaultdict(list)
    for occ in occurrences:
        by_key[occ.key].append(occ)
    found: dict[_ConstraintSitePosition, _FieldSite] = {}
    for items in by_key.values():
        repeated = len(items) >= _MIN_REPEATS
        for item in items:
            if item.bypasses_alias:
                found[_ConstraintSitePosition(item.line, item.column)] = _FieldSite(
                    item.path, item.line, item.column, _EXISTING_ALIAS_MESSAGE
                )
            elif repeated:
                found[_ConstraintSitePosition(item.line, item.column)] = _FieldSite(
                    item.path, item.line, item.column, _LOCAL_MESSAGE
                )
    return tuple(sorted(found.values()))


def _locations_in(
    unit: SourceUnit, tree: ast.Module, project: ProjectIndexSet, facts: FirstPartyFacts
) -> tuple[_FieldSite, ...]:
    if (cached := _OCCURRENCES.get(project)) is not None:
        return cached.get(unit.path, ())
    own = _occurrences_of(tree, unit, project, project_typevars=frozenset())
    if not own:
        return ()
    searches = _SEARCHES[project] = _SEARCHES.get(project, 0) + 1
    if searches <= _MOST_SEARCHES:
        similar = [unit, *_other_units_with(own, unit, project)]
        if len(similar) <= _MOST_MODULES:
            names = names_in(item.key.base_key for item in own)
            return _sites_in(project, facts, similar, typevar_names=names).get(unit.path, ())
    found = _OCCURRENCES[project] = _sites_in(project, facts, project.source_units, typevar_names=None)
    return found.get(unit.path, ())


def _other_units_with(
    own: Iterable[_FieldOccurrence], unit: SourceUnit, project: ProjectIndexSet
) -> Iterator[SourceUnit]:
    keys = {_words_to_share(item.key) for item in own if item.shareable and item.domain_specific}
    for other in project.source_units:
        if (
            other.path != unit.path
            and any(project.unit_may_contain_all(other, words) for words in keys)
            and _candidate_unit(project, other)
        ):
            yield other


def _words_to_share(key: _ConstraintKey) -> tuple[str, ...]:
    words = {entry.name for entry in key.constraints} | names_in((key.base_key,))
    for entry in key.constraints:
        if not entry.value.startswith(("str:", "bytes:")):
            words.update(name[1] for name in _CONSTANT_NAME.finditer(entry.value))
    return tuple(sorted(filter(str.isascii, words)))


def _sites_in(
    project: ProjectIndexSet,
    facts: FirstPartyFacts,
    units: Iterable[SourceUnit],
    *,
    typevar_names: Collection[str] | None,
) -> Mapping[Path, tuple[_FieldSite, ...]]:
    indexed = _index_project(project, facts, units, typevar_names)
    by_path_pos: dict[Path, dict[_ConstraintSitePosition, _FieldSite]] = defaultdict(dict)
    _record_local_group_sites(indexed.local_groups, by_path_pos)
    _record_shared_group_sites(indexed.dist_groups, by_path_pos)
    _record_alias_bypass_sites(indexed.all_occurrences, by_path_pos)
    return {path: tuple(sorted(positions.values())) for path, positions in by_path_pos.items()}


class _IndexedProject(NamedTuple):
    local_groups: Mapping[_GroupKey, Sequence[_FieldOccurrence]]
    dist_groups: Mapping[_GroupKey, Sequence[_FieldOccurrence]]
    all_occurrences: Sequence[_FieldOccurrence]


def _index_project(
    project: ProjectIndexSet,
    facts: FirstPartyFacts,
    units: Iterable[SourceUnit],
    typevar_names: Collection[str] | None,
) -> _IndexedProject:
    project_typevars = _collect_project_typevars(project, typevar_names)
    local_groups: dict[_GroupKey, list[_FieldOccurrence]] = defaultdict(list)
    dist_groups: dict[_GroupKey, list[_FieldOccurrence]] = defaultdict(list)
    all_occurrences: list[_FieldOccurrence] = []
    for unit in units:
        if not _candidate_unit(project, unit) or (tree := unit.tree_without_keeping_it()) is None:
            continue
        root = distribution_root(unit.path, facts=facts)
        for occ in _occurrences_of(tree, unit, project, project_typevars=project_typevars):
            all_occurrences.append(occ)
            local_groups[_GroupKey(unit.path, occ.key)].append(occ)
            if occ.shareable and occ.domain_specific and root is not None:
                dist_groups[_GroupKey(root, occ.key)].append(occ)
    return _IndexedProject(local_groups, dist_groups, all_occurrences)


def _occurrences_of(
    tree: ast.Module, unit: SourceUnit, project: ProjectIndexSet, *, project_typevars: frozenset[str]
) -> tuple[_FieldOccurrence, ...]:
    mod_ctx = _build_module_context(tree, unit.path, unit.module, project_typevars=project_typevars)
    return _collect_module_occurrences(project, unit, tree, mod_ctx, _collect_module_constraint_aliases(tree, mod_ctx))


def _record_local_group_sites(
    local_groups: Mapping[_GroupKey, Sequence[_FieldOccurrence]],
    by_path_pos: Mapping[Path, dict[_ConstraintSitePosition, _FieldSite]],
) -> None:
    for items in local_groups.values():
        if len(items) < _MIN_REPEATS:
            continue
        for item in items:
            by_path_pos[item.path][_ConstraintSitePosition(item.line, item.column)] = _FieldSite(
                item.path, item.line, item.column, _LOCAL_MESSAGE
            )


def _record_shared_group_sites(
    dist_groups: Mapping[_GroupKey, Sequence[_FieldOccurrence]],
    by_path_pos: Mapping[Path, dict[_ConstraintSitePosition, _FieldSite]],
) -> None:
    for items in dist_groups.values():
        if len(items) < _MIN_REPEATS or len({item.path for item in items}) < _MIN_SHARED_FILES:
            continue
        for item in items:
            by_path_pos[item.path][_ConstraintSitePosition(item.line, item.column)] = _FieldSite(
                item.path, item.line, item.column, _SHARED_MESSAGE
            )


def _record_alias_bypass_sites(
    occurrences: Sequence[_FieldOccurrence],
    by_path_pos: Mapping[Path, dict[_ConstraintSitePosition, _FieldSite]],
) -> None:
    for item in occurrences:
        if item.bypasses_alias:
            by_path_pos[item.path][_ConstraintSitePosition(item.line, item.column)] = _FieldSite(
                item.path, item.line, item.column, _EXISTING_ALIAS_MESSAGE
            )


def _candidate_unit(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        unit.path.suffix != ".pyi"
        and not is_test_path(unit.path)
        and not is_test_support_path(unit.path)
        and project.unit_may_contain_any(unit, _CANDIDATE_TOKENS)
        and not project.is_generated_unit(unit)
    )


def _collect_project_typevars(project: ProjectIndexSet, names: Collection[str] | None) -> frozenset[str]:
    found: set[str] = set()
    for unit in project.source_units:
        if (
            not _is_typevar_candidate(project, unit)
            or not (names is None or may_define_any(names, unit, project))
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        collected = _collect_module_imports(tree, unit.module, is_package=unit.path.name == "__init__.py")
        found.update(f"{unit.module}.{name}" for name in _collect_module_typevars(tree, collected.imports))
    return frozenset(found)


def _is_typevar_candidate(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        unit.module is not None
        and unit.path.suffix != ".pyi"
        and not is_test_path(unit.path)
        and not is_test_support_path(unit.path)
        and project.unit_may_contain_any(unit, _TYPEVAR_TOKENS)
        and not project.is_generated_unit(unit)
    )


def _build_module_context(
    tree: ast.Module, path: Path, module: str | None, *, project_typevars: frozenset[str]
) -> _ModuleContext:
    collected = _collect_module_imports(tree, module, is_package=path.name == "__init__.py")
    defs = _collect_module_definitions(tree)
    rebound = set(collected.conflicts) | defs.deleted
    for name, count in defs.counts.items():
        if count > 1 or name in collected.imports:
            rebound.add(name)
    clean_imports = {name: binding for name, binding in collected.imports.items() if name not in rebound}
    clean_defined = frozenset(name for name in defs.counts if name not in rebound)
    typevar_names = _collect_module_typevars(tree, clean_imports)
    return _ModuleContext(
        path=path,
        module=module,
        imports=clean_imports,
        defined_names=clean_defined,
        rebound_names=frozenset(rebound),
        typevar_names=typevar_names,
        project_typevars=project_typevars,
    )


def _collect_module_imports(tree: ast.Module, module: str | None, *, is_package: bool) -> _CollectedImports:
    candidates: dict[str, set[_ConstraintImportBinding]] = defaultdict(set)
    unresolved: set[str] = set()
    for stmt in _iter_compound_statements(tree.body):
        _record_import_statement(stmt, module, is_package=is_package, candidates=candidates, unresolved=unresolved)
    imports: dict[str, _ConstraintImportBinding] = {}
    conflicts: set[str] = set(unresolved)
    for local, bindings in candidates.items():
        if local in unresolved or len(bindings) != 1:
            conflicts.add(local)
            continue
        imports[local] = next(iter(bindings))
    return _CollectedImports(imports=imports, conflicts=frozenset(conflicts))


def _record_import_statement(
    stmt: ast.stmt,
    module: str | None,
    *,
    is_package: bool,
    candidates: Mapping[str, set[_ConstraintImportBinding]],
    unresolved: set[str],
) -> None:
    match stmt:
        case ast.Import(names=names):
            for alias in names:
                local = alias.asname or alias.name.split(".", 1)[0]
                bound = alias.name if alias.asname else local
                candidates[local].add(_normalize_import_binding(_ConstraintImportBinding(bound, None)))
        case ast.ImportFrom(module=target, level=level, names=names):
            resolved = _resolve_from_module(target, level, module, is_package=is_package)
            for alias in names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                if resolved is None:
                    unresolved.add(local)
                else:
                    candidates[local].add(_normalize_import_binding(_ConstraintImportBinding(resolved, alias.name)))
        case _:
            pass


def _normalize_import_binding(binding: _ConstraintImportBinding) -> _ConstraintImportBinding:
    if binding.module == "typing_extensions":
        return _ConstraintImportBinding("typing", binding.symbol)
    return binding


def _iter_compound_statements(statements: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for stmt in statements:
        yield stmt
        match stmt:
            case (
                ast.If(body=body, orelse=orelse)
                | ast.For(body=body, orelse=orelse)
                | ast.AsyncFor(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                yield from _iter_compound_statements(body)
                yield from _iter_compound_statements(orelse)
            case ast.With(body=body) | ast.AsyncWith(body=body):
                yield from _iter_compound_statements(body)
            case (
                ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            ):
                yield from _iter_compound_statements(body)
                for handler in handlers:
                    yield from _iter_compound_statements(handler.body)
                yield from _iter_compound_statements(orelse)
                yield from _iter_compound_statements(finalbody)
            case ast.Match(cases=cases):
                for case in cases:
                    yield from _iter_compound_statements(case.body)
            case _:
                pass


def _resolve_from_module(target: str | None, level: int, current_module: str | None, *, is_package: bool) -> str | None:
    if level == 0:
        return target
    if current_module is None:
        return None
    parts = current_module.split(".")
    package_parts = parts if is_package else parts[:-1]
    ascend = level - 1
    if ascend > len(package_parts):
        return None
    prefix = package_parts[: len(package_parts) - ascend]
    if target:
        return ".".join((*prefix, target))
    return ".".join(prefix) if prefix else None


def _collect_module_definitions(tree: ast.Module) -> _ModuleDefinitions:
    counts: dict[str, int] = defaultdict(int)
    deleted: set[str] = set()
    for stmt in _iter_compound_statements(tree.body):
        match stmt:
            case ast.Import() | ast.ImportFrom():
                continue
            case ast.Delete(targets=targets):
                for target in targets:
                    deleted.update(_target_names(target))
            case _:
                for name in _non_import_statement_bound_names(stmt):
                    counts[name] += 1
    return _ModuleDefinitions(counts=counts, deleted=frozenset(deleted))


def _non_import_statement_bound_names(stmt: ast.stmt) -> Iterator[str]:
    match stmt:
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            yield name
        case ast.TypeAlias(name=ast.Name(id=name)):
            yield name
        case ast.Assign(targets=targets):
            for target in targets:
                yield from _target_names(target)
        case (
            ast.AnnAssign(target=target)
            | ast.AugAssign(target=target)
            | ast.For(target=target)
            | ast.AsyncFor(target=target)
        ):
            yield from _target_names(target)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    yield from _target_names(item.optional_vars)
        case ast.Try(handlers=handlers) | ast.TryStar(handlers=handlers):
            for handler in handlers:
                if handler.name is not None:
                    yield handler.name
        case ast.Match(cases=cases):
            for case in cases:
                yield from _pattern_names(case.pattern)
        case _:
            pass
    if not isinstance(stmt, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        yield from _named_expr_targets(stmt)


def _named_expr_targets(node: ast.AST) -> Iterator[str]:
    for child in children(node):
        if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            continue
        if isinstance(child, ast.NamedExpr):
            yield child.target.id
        yield from _named_expr_targets(child)


def _pattern_names(pattern: ast.pattern) -> Iterator[str]:
    match pattern:
        case ast.MatchAs(name=name, pattern=inner):
            if name is not None:
                yield name
            if inner is not None:
                yield from _pattern_names(inner)
        case ast.MatchStar(name=name) if name is not None:
            yield name
        case ast.MatchSequence(patterns=patterns) | ast.MatchOr(patterns=patterns):
            for item in patterns:
                yield from _pattern_names(item)
        case ast.MatchMapping(patterns=patterns, rest=rest):
            for item in patterns:
                yield from _pattern_names(item)
            if rest is not None:
                yield rest
        case ast.MatchClass(patterns=patterns, kwd_patterns=kwd_patterns):
            for item in (*patterns, *kwd_patterns):
                yield from _pattern_names(item)
        case _:
            pass


def _target_names(target: ast.expr) -> Iterator[str]:
    match target:
        case ast.Name(id=name):
            yield name
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            for elt in elts:
                yield from _target_names(elt)
        case ast.Starred(value=value):
            yield from _target_names(value)
        case _:
            pass


def _collect_module_typevars(tree: ast.Module, imports: Mapping[str, _ConstraintImportBinding]) -> frozenset[str]:
    found: set[str] = set()
    for stmt in _iter_compound_statements(tree.body):
        match stmt:
            case ast.Assign(targets=targets, value=value):
                for target in targets:
                    _collect_typevar_pairs(target, value, imports, found)
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value) if _is_typevar_call(value, imports):
                found.add(name)
            case _:
                pass
    return frozenset(found)


def _collect_typevar_pairs(
    target: ast.expr, value: ast.expr, imports: Mapping[str, _ConstraintImportBinding], found: set[str]
) -> None:
    match (target, value):
        case (ast.Name(id=name), _):
            if _is_typevar_call(value, imports):
                found.add(name)
        case (ast.Tuple(elts=t_elts) | ast.List(elts=t_elts), ast.Tuple(elts=v_elts) | ast.List(elts=v_elts)) if len(
            t_elts
        ) == len(v_elts):
            for t_elt, v_elt in zip(t_elts, v_elts, strict=True):
                _collect_typevar_pairs(t_elt, v_elt, imports, found)
        case _:
            pass


def _is_typevar_call(expr: ast.expr, imports: Mapping[str, _ConstraintImportBinding]) -> bool:
    if not isinstance(expr, ast.Call) or (qualified := _resolve_qualified_expr(expr.func, imports)) is None:
        return False
    source, _, symbol = qualified.rpartition(".")
    return source in TYPING_SOURCES and symbol in _TYPEVAR_FACTORIES


def _resolve_qualified_expr(expr: ast.expr, imports: Mapping[str, _ConstraintImportBinding]) -> str | None:
    if (parts := _dotted_parts(expr)) is None or (binding := imports.get(parts[0])) is None:
        return None
    if binding.symbol is None:
        return ".".join((binding.module, *parts[1:]))
    return ".".join((binding.module, binding.symbol, *parts[1:]))


def _dotted_parts(expr: ast.expr) -> tuple[str, ...] | None:
    parts: list[str] = []
    current: ast.expr = expr
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    parts.reverse()
    return tuple(parts)


def _is_public_module(module: str | None) -> bool:
    if module is None:
        return False
    return not any(segment.startswith("_") for segment in module.split("."))


def _collect_module_constraint_aliases(tree: ast.Module, mod_ctx: _ModuleContext) -> tuple[_AliasEntry, ...]:
    empty_scope = _ClassScope(frozenset(), frozenset())
    found: list[_AliasEntry] = []
    for stmt in tree.body:
        target_name: str | None = None
        value: ast.expr | None = None
        match stmt:
            case ast.TypeAlias(name=ast.Name(id=name), type_params=[], value=expr):
                target_name, value = name, expr
            case ast.AnnAssign(target=ast.Name(id=name), annotation=ann, value=ast.expr() as expr) if _is_typing_symbol(
                ann, "TypeAlias", mod_ctx, empty_scope
            ):
                target_name, value = name, expr
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Subscript() as expr) if _is_typing_symbol(
                expr.value, "Annotated", mod_ctx, empty_scope
            ):
                target_name, value = name, expr
            case _:
                continue
        if target_name in mod_ctx.rebound_names:
            continue
        parsed = _parse_annotated_constraint(value, mod_ctx, empty_scope, extra_constraints=None, reject_metadata=True)
        if parsed is not None and parsed.domain_specific:
            found.append(_AliasEntry(name=target_name, lineno=stmt.lineno, key=parsed.key, has_none=parsed.has_none))
    return tuple(found)


def _collect_module_occurrences(
    project: ProjectIndexSet,
    unit: SourceUnit,
    tree: ast.Module,
    mod_ctx: _ModuleContext,
    aliases: Sequence[_AliasEntry],
) -> tuple[_FieldOccurrence, ...]:
    occurrences: list[_FieldOccurrence] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef) and project.class_inherits_from(
            unit, stmt.name, MODEL_BASES | SETTINGS_BASES
        ):
            occurrences.extend(_collect_class_occurrences(stmt, mod_ctx, aliases))
    return tuple(occurrences)


def _collect_class_occurrences(
    cls: ast.ClassDef, mod_ctx: _ModuleContext, aliases: Sequence[_AliasEntry]
) -> list[_FieldOccurrence]:
    type_params = frozenset(
        tp.name for tp in cls.type_params if isinstance(tp, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple)
    )
    occurrences: list[_FieldOccurrence] = []
    shadowed: set[str] = set()
    for member in _iter_class_members(cls.body):
        match member:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                shadowed.add(name)
            case ast.AnnAssign(target=ast.Name(id=field_name)):
                if not field_name.startswith("_") and field_name != "model_config":
                    scope = _ClassScope(frozenset(shadowed), type_params)
                    occurrences.extend(_extract_field_occurrences(member, mod_ctx, scope, aliases))
                shadowed.add(field_name)
            case _:
                shadowed.update(_statement_bound_names(member))
    return occurrences


def _statement_bound_names(stmt: ast.stmt) -> Iterator[str]:
    match stmt:
        case ast.Import(names=names):
            for alias in names:
                yield alias.asname or alias.name.split(".", 1)[0]
        case ast.ImportFrom(names=names):
            for alias in names:
                if alias.name != "*":
                    yield alias.asname or alias.name
        case _:
            yield from _non_import_statement_bound_names(stmt)


def _iter_class_members(statements: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for stmt in statements:
        match stmt:
            case ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.AnnAssign():
                yield stmt
            case (
                ast.If(body=body, orelse=orelse)
                | ast.For(body=body, orelse=orelse)
                | ast.AsyncFor(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                yield from _iter_class_members(body)
                yield from _iter_class_members(orelse)
            case ast.With(body=body) | ast.AsyncWith(body=body):
                yield from _iter_class_members(body)
            case (
                ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            ):
                yield from _iter_class_members(body)
                for handler in handlers:
                    yield from _iter_class_members(handler.body)
                yield from _iter_class_members(orelse)
                yield from _iter_class_members(finalbody)
            case _:
                yield stmt


def _extract_field_occurrences(
    field: ast.AnnAssign,
    mod_ctx: _ModuleContext,
    scope: _ClassScope,
    aliases: Sequence[_AliasEntry],
) -> list[_FieldOccurrence]:
    if (
        _is_non_field_annotation(field.annotation, mod_ctx, scope)
        or (rhs_parsed := _extract_rhs_field_constraints(field.value, mod_ctx, scope)) is None
    ):
        return []
    found: list[_FieldOccurrence] = []
    seen_positions: set[_ConstraintSitePosition] = set()
    unwrapped = _unwrap_optional_node(field.annotation, mod_ctx, scope)
    if isinstance(unwrapped.node, ast.Subscript) and _is_annotated_subscript(unwrapped.node, mod_ctx, scope):
        _extract_top_annotated_occurrence(
            field, unwrapped, rhs_parsed, found, seen_positions, mod_ctx=mod_ctx, aliases=aliases, scope=scope
        )
        return found
    if rhs_parsed.items and unwrapped.node is not None:
        _extract_rhs_occurrence(
            field, unwrapped, rhs_parsed, found, seen_positions, mod_ctx=mod_ctx, aliases=aliases, scope=scope
        )
    _collect_nested_annotated_occurrences(
        field.annotation, found, seen_positions, mod_ctx=mod_ctx, aliases=aliases, scope=scope
    )
    return found


def _extract_top_annotated_occurrence(
    field: ast.AnnAssign,
    unwrapped: _UnwrappedOptional,
    rhs_parsed: _ParsedConstraints,
    found: list[_FieldOccurrence],
    seen_positions: set[_ConstraintSitePosition],
    *,
    mod_ctx: _ModuleContext,
    aliases: Sequence[_AliasEntry],
    scope: _ClassScope,
) -> None:
    if not isinstance(unwrapped.node, ast.Subscript):
        return
    parsed = _parse_annotated_constraint(
        unwrapped.node, mod_ctx, scope, extra_constraints=rhs_parsed, reject_metadata=False
    )
    if parsed is not None:
        combined = _ParsedConstraintInfo(
            key=parsed.key,
            shareable=parsed.shareable,
            domain_specific=parsed.domain_specific,
            has_none=unwrapped.has_none or parsed.has_none,
        )
        _append_occurrence(
            found,
            seen_positions,
            _ConstraintSitePosition(field.lineno, field.col_offset + 1),
            combined,
            mod_ctx=mod_ctx,
            aliases=aliases,
            scope=scope,
        )
        return
    if isinstance(unwrapped.node.slice, ast.Tuple) and unwrapped.node.slice.elts:
        _collect_nested_annotated_occurrences(
            unwrapped.node.slice.elts[0], found, seen_positions, mod_ctx=mod_ctx, aliases=aliases, scope=scope
        )


def _extract_rhs_occurrence(
    field: ast.AnnAssign,
    unwrapped: _UnwrappedOptional,
    rhs_parsed: _ParsedConstraints,
    found: list[_FieldOccurrence],
    seen_positions: set[_ConstraintSitePosition],
    *,
    mod_ctx: _ModuleContext,
    aliases: Sequence[_AliasEntry],
    scope: _ClassScope,
) -> None:
    if unwrapped.node is None:
        return
    base_type = _canonicalize_type(unwrapped.node, mod_ctx, scope, strip_none=True)
    if base_type is None or _is_excluded_key(base_type, rhs_parsed.items, unwrapped.node, mod_ctx, scope):
        return
    shareable = base_type.shareable and rhs_parsed.shareable
    domain_specific = base_type.is_domain or rhs_parsed.has_named_const
    shareable_domain = shareable and (base_type.is_domain or rhs_parsed.has_shareable_named_const)
    _append_occurrence(
        found,
        seen_positions,
        _ConstraintSitePosition(field.lineno, field.col_offset + 1),
        _ParsedConstraintInfo(
            key=_ConstraintKey(base_type.key, rhs_parsed.items),
            shareable=shareable_domain,
            domain_specific=domain_specific,
            has_none=unwrapped.has_none,
        ),
        mod_ctx=mod_ctx,
        aliases=aliases,
        scope=scope,
    )


def _collect_nested_annotated_occurrences(
    expr: ast.expr,
    found: list[_FieldOccurrence],
    seen_positions: set[_ConstraintSitePosition],
    *,
    mod_ctx: _ModuleContext,
    aliases: Sequence[_AliasEntry],
    scope: _ClassScope,
) -> None:
    for inner in _iter_nested_annotated_nodes(expr, mod_ctx, scope):
        parsed = _parse_annotated_constraint(inner, mod_ctx, scope, extra_constraints=None, reject_metadata=True)
        if parsed is not None:
            _append_occurrence(
                found,
                seen_positions,
                _ConstraintSitePosition(inner.lineno, inner.col_offset + 1),
                parsed,
                mod_ctx=mod_ctx,
                aliases=aliases,
                scope=scope,
            )


def _append_occurrence(
    found: list[_FieldOccurrence],
    seen_positions: set[_ConstraintSitePosition],
    pos: _ConstraintSitePosition,
    info: _ParsedConstraintInfo,
    *,
    mod_ctx: _ModuleContext,
    aliases: Sequence[_AliasEntry],
    scope: _ClassScope,
) -> None:
    if pos in seen_positions:
        return
    seen_positions.add(pos)
    bypasses_alias = info.domain_specific and any(
        alias.key == info.key
        and alias.lineno < pos.line
        and (not alias.has_none or info.has_none)
        and alias.name not in scope.shadowed
        and alias.name not in scope.type_params
        for alias in aliases
    )
    found.append(
        _FieldOccurrence(
            path=mod_ctx.path,
            line=pos.line,
            column=pos.column,
            key=info.key,
            shareable=info.shareable,
            domain_specific=info.domain_specific,
            bypasses_alias=bypasses_alias,
        )
    )


def _is_non_field_annotation(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> bool:
    current: ast.expr = expr
    while True:
        if _is_non_field_symbol(current, mod_ctx, scope):
            return True
        if not isinstance(current, ast.Subscript):
            return False
        if _is_non_field_symbol(current.value, mod_ctx, scope):
            return True
        if not _is_annotated_subscript(current, mod_ctx, scope):
            return False
        current = (
            current.slice.elts[0] if isinstance(current.slice, ast.Tuple) and current.slice.elts else current.slice
        )


def _is_non_field_symbol(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> bool:
    if any(_is_typing_symbol(expr, name, mod_ctx, scope) for name in _CLASS_METADATA_WRAPPERS):
        return True
    return _resolve_expr_in_scope(expr, mod_ctx, scope) in _INITVAR_QUALIFIED


def _extract_rhs_field_constraints(
    value: ast.expr | None, mod_ctx: _ModuleContext, scope: _ClassScope
) -> _ParsedConstraints | None:
    if not isinstance(value, ast.Call):
        return _ParsedConstraints(items=(), has_named_const=False, has_shareable_named_const=False, shareable=True)
    qualified = _resolve_expr_in_scope(value.func, mod_ctx, scope)
    if qualified not in _FIELD_PROVIDERS:
        return _ParsedConstraints(items=(), has_named_const=False, has_shareable_named_const=False, shareable=True)
    return _parse_constraint_call(value, qualified, mod_ctx, scope, allow_empty=True, reject_metadata=False)


def _parse_annotated_constraint(
    expr: ast.expr,
    mod_ctx: _ModuleContext,
    scope: _ClassScope,
    *,
    extra_constraints: _ParsedConstraints | None,
    reject_metadata: bool,
) -> _ParsedConstraintInfo | None:
    if (
        not isinstance(expr, ast.Subscript)
        or not _is_annotated_subscript(expr, mod_ctx, scope)
        or not isinstance(expr.slice, ast.Tuple)
        or len(expr.slice.elts) < _MIN_ANNOTATED_ARGS
    ):
        return None
    inner = _unwrap_optional_node(expr.slice.elts[0], mod_ctx, scope)
    if inner.node is None:
        return None
    acc = _accumulate_metadata_constraints(
        expr.slice.elts[1:], extra_constraints, mod_ctx, scope, reject_metadata=reject_metadata
    )
    if (
        acc is None
        or not acc.merged
        or (base_type := _canonicalize_type(inner.node, mod_ctx, scope, strip_none=True)) is None
    ):
        return None
    sorted_items = acc.sorted_entries()
    if _is_excluded_key(base_type, sorted_items, inner.node, mod_ctx, scope):
        return None
    domain_specific = base_type.is_domain or acc.has_named
    shareable_domain = base_type.shareable and acc.shareable and (base_type.is_domain or acc.has_shareable_named)
    return _ParsedConstraintInfo(
        key=_ConstraintKey(base_type.key, sorted_items),
        shareable=shareable_domain,
        domain_specific=domain_specific,
        has_none=inner.has_none,
    )


def _accumulate_metadata_constraints(
    metas: Sequence[ast.expr],
    extra_constraints: _ParsedConstraints | None,
    mod_ctx: _ModuleContext,
    scope: _ClassScope,
    *,
    reject_metadata: bool,
) -> _ConstraintAccumulator | None:
    acc = _ConstraintAccumulator(merged={})
    for meta in metas:
        parsed = _parse_meta_item(meta, mod_ctx, scope, reject_metadata=reject_metadata)
        if parsed is None or not acc.add(parsed):
            return None
    if extra_constraints is not None and extra_constraints.items and not acc.add(extra_constraints):
        return None
    return acc


def _parse_meta_item(
    meta: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope, *, reject_metadata: bool
) -> _ParsedConstraints | None:
    if not isinstance(meta, ast.Call):
        return None
    qualified = _resolve_expr_in_scope(meta.func, mod_ctx, scope)
    if qualified not in _CONSTRAINT_PROVIDERS:
        return None
    allow_empty = not reject_metadata and qualified in _FIELD_PROVIDERS
    return _parse_constraint_call(
        meta, qualified, mod_ctx, scope, allow_empty=allow_empty, reject_metadata=reject_metadata
    )


def _parse_constraint_call(
    call: ast.Call,
    qualified_provider: str,
    mod_ctx: _ModuleContext,
    scope: _ClassScope,
    *,
    allow_empty: bool,
    reject_metadata: bool,
) -> _ParsedConstraints | None:
    if not _has_valid_positional_args(call.args, qualified_provider, reject_metadata=reject_metadata):
        return None
    items: list[_ConstraintEntry] = []
    has_named = False
    has_shareable_named = False
    all_shareable = True
    for kw in call.keywords:
        if kw.arg is None:
            return None
        if kw.arg in _METADATA_KWARGS:
            if reject_metadata:
                return None
            continue
        if (parsed_val := _parse_constraint_keyword(kw.arg, kw.value, mod_ctx, scope)) is None:
            return None
        items.append(_ConstraintEntry(kw.arg, parsed_val.key))
        has_named = has_named or parsed_val.is_named_const
        has_shareable_named = has_shareable_named or (parsed_val.is_named_const and parsed_val.shareable)
        all_shareable = all_shareable and parsed_val.shareable
    if not items and not allow_empty:
        return None
    return _ParsedConstraints(
        items=tuple(sorted(items)),
        has_named_const=has_named,
        has_shareable_named_const=has_shareable_named,
        shareable=all_shareable,
    )


def _has_valid_positional_args(args: Sequence[ast.expr], qualified_provider: str, *, reject_metadata: bool) -> bool:
    if any(isinstance(arg, ast.Starred) for arg in args):
        return False
    max_pos = 0 if reject_metadata or qualified_provider not in _FIELD_PROVIDERS else 1
    return len(args) <= max_pos


def _parse_constraint_keyword(
    name: str, value: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope
) -> _CanonicalValue | None:
    if name not in _CONSTRAINT_KWARGS:
        return None
    return _canonicalize_value(value, mod_ctx, scope)


def _canonicalize_value(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> _CanonicalValue | None:
    match expr:
        case ast.Constant(value=bool() as flag):
            return _CanonicalValue(key=f"bool:{flag}", is_named_const=False, shareable=True)
        case ast.Constant(value=int() as number):
            return _CanonicalValue(key=f"int:{number}", is_named_const=False, shareable=True)
        case ast.Constant(value=float() as number):
            return _CanonicalValue(key=_canonical_float_key(number), is_named_const=False, shareable=True)
        case ast.Constant(value=str() as text):
            return _CanonicalValue(key=f"str:{text!r}", is_named_const=False, shareable=True)
        case ast.Constant(value=bytes() as raw):
            return _CanonicalValue(key=f"bytes:{raw!r}", is_named_const=False, shareable=True)
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as number)) if not isinstance(
            number, bool
        ):
            neg = -number
            key = f"int:{neg}" if isinstance(neg, int) else _canonical_float_key(neg)
            return _CanonicalValue(key=key, is_named_const=False, shareable=True)
        case ast.UnaryOp(op=ast.UAdd(), operand=ast.Constant(value=int() | float() as number)) if not isinstance(
            number, bool
        ):
            key = f"int:{number}" if isinstance(number, int) else _canonical_float_key(number)
            return _CanonicalValue(key=key, is_named_const=False, shareable=True)
        case ast.UnaryOp(op=ast.USub(), operand=ast.Name() | ast.Attribute() as operand):
            if (inner := _canonicalize_named_const(operand, mod_ctx, scope)) is None:
                return None
            return _CanonicalValue(key=f"-{inner.key}", is_named_const=True, shareable=inner.shareable)
        case ast.Call():
            return _canonicalize_timedelta_call(expr, mod_ctx, scope)
        case ast.Name() | ast.Attribute():
            return _canonicalize_named_const(expr, mod_ctx, scope)
        case _:
            return None


def _canonical_float_key(number: float) -> str:
    if number.is_integer() and abs(number) <= _EXACT_FLOAT_INT_LIMIT:
        return f"int:{int(number)}"
    return f"float:{number!r}"


def _canonicalize_timedelta_call(call: ast.Call, mod_ctx: _ModuleContext, scope: _ClassScope) -> _CanonicalValue | None:
    if _resolve_expr_in_scope(call.func, mod_ctx, scope) != "datetime.timedelta" or any(
        isinstance(arg, ast.Starred) for arg in call.args
    ):
        return None
    pos_keys: list[str] = []
    has_const = False
    all_shareable = True
    for arg in call.args:
        if (val := _canonicalize_value(arg, mod_ctx, scope)) is None:
            return None
        pos_keys.append(val.key)
        has_const = has_const or val.is_named_const
        all_shareable = all_shareable and val.shareable
    kw_keys: list[str] = []
    for kw in call.keywords:
        if (
            kw.arg is None
            or kw.arg not in _TIMEDELTA_KWARGS
            or (val := _canonicalize_value(kw.value, mod_ctx, scope)) is None
        ):
            return None
        kw_keys.append(f"{kw.arg}={val.key}")
        has_const = has_const or val.is_named_const
        all_shareable = all_shareable and val.shareable
    kw_keys.sort()
    args_str = ",".join((*pos_keys, *kw_keys))
    return _CanonicalValue(key=f"timedelta({args_str})", is_named_const=has_const, shareable=all_shareable)


def _canonicalize_named_const(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> _CanonicalValue | None:
    if (parts := _dotted_parts(expr)) is None:
        return None
    root = parts[0]
    if root in scope.shadowed or root in scope.type_params or root in mod_ctx.rebound_names:
        return None
    if (binding := mod_ctx.imports.get(root)) is not None:
        resolved = _qualify_imported_parts(binding, parts[1:])
        return _CanonicalValue(key=f"const:{resolved.qualified}", is_named_const=True, shareable=resolved.shareable)
    if root in mod_ctx.defined_names:
        prefix = mod_ctx.module or "<local>"
        qualified = ".".join((prefix, *parts))
        shareable = _is_public_module(mod_ctx.module) and not any(segment.startswith("_") for segment in parts)
        return _CanonicalValue(key=f"const:{qualified}", is_named_const=True, shareable=shareable)
    return None


def _qualify_imported_parts(binding: _ConstraintImportBinding, tail: tuple[str, ...]) -> _QualifiedImport:
    tail_public = not any(segment.startswith("_") for segment in tail)
    if binding.symbol is None:
        qualified = ".".join((binding.module, *tail))
        return _QualifiedImport(qualified=qualified, shareable=_is_public_module(binding.module) and tail_public)
    qualified = ".".join((binding.module, binding.symbol, *tail))
    return _QualifiedImport(
        qualified=qualified,
        shareable=_is_public_module(binding.module) and not binding.symbol.startswith("_") and tail_public,
    )


def _is_excluded_key(
    base_type: _CanonicalType,
    constraints: tuple[_ConstraintEntry, ...],
    base_expr: ast.expr,
    mod_ctx: _ModuleContext,
    scope: _ClassScope,
) -> bool:
    if (base_type.key == "builtins.str" and constraints == _SARJ645_CONSTRAINTS) or (
        constraints == _LAX_ONLY_CONSTRAINTS and base_type.key in _SARJ614_FORBIDDEN_LAX_SCALARS
    ):
        return True
    non_none_arms = [
        arm for arm in _flatten_top_level_union(base_expr, mod_ctx, scope) if not _is_none_arm(arm, mod_ctx, scope)
    ]
    return len(non_none_arms) >= _MIN_SARJ891_UNION_ARMS and base_type.is_domain


def _iter_nested_annotated_nodes(
    expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope
) -> Iterator[ast.Subscript]:
    for child in children(expr):
        if isinstance(child, ast.Subscript) and _is_annotated_subscript(child, mod_ctx, scope):
            yield child
            continue
        if isinstance(child, ast.expr):
            yield from _iter_nested_annotated_nodes(child, mod_ctx, scope)


def _is_annotated_subscript(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> bool:
    return isinstance(expr, ast.Subscript) and _is_typing_symbol(expr.value, "Annotated", mod_ctx, scope)


def _is_typing_symbol(expr: ast.expr, symbol: str, mod_ctx: _ModuleContext, scope: _ClassScope) -> bool:
    if (qualified := _resolve_expr_in_scope(expr, mod_ctx, scope)) is None:
        return False
    source, _, name = qualified.rpartition(".")
    return source in TYPING_SOURCES and name == symbol


def _resolve_expr_in_scope(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> str | None:
    parts = _dotted_parts(expr)
    if (
        parts is None
        or parts[0] in scope.shadowed
        or parts[0] in scope.type_params
        or parts[0] in mod_ctx.rebound_names
    ):
        return None
    return _resolve_qualified_expr(expr, mod_ctx.imports)


def _unwrap_optional_node(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> _UnwrappedOptional:
    arms = _flatten_top_level_union(expr, mod_ctx, scope)
    non_none: list[ast.expr] = []
    has_none = False
    for arm in arms:
        if _is_none_arm(arm, mod_ctx, scope):
            has_none = True
        else:
            non_none.append(arm)
    if len(non_none) == 1:
        return _UnwrappedOptional(node=non_none[0], has_none=has_none)
    if not non_none:
        return _UnwrappedOptional(node=None, has_none=has_none)
    return _UnwrappedOptional(node=expr, has_none=has_none)


def _flatten_top_level_union(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> list[ast.expr]:
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        return [
            *_flatten_top_level_union(expr.left, mod_ctx, scope),
            *_flatten_top_level_union(expr.right, mod_ctx, scope),
        ]
    if isinstance(expr, ast.Subscript):
        if _is_typing_symbol(expr.value, "Optional", mod_ctx, scope):
            return [*_flatten_top_level_union(expr.slice, mod_ctx, scope), ast.Constant(value=None)]
        if _is_typing_symbol(expr.value, "Union", mod_ctx, scope):
            elts = expr.slice.elts if isinstance(expr.slice, ast.Tuple) else [expr.slice]
            result: list[ast.expr] = []
            for elt in elts:
                result.extend(_flatten_top_level_union(elt, mod_ctx, scope))
            return result
    return [expr]


def _is_none_arm(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> bool:
    if (isinstance(expr, ast.Constant) and expr.value is None) or _resolve_expr_in_scope(
        expr, mod_ctx, scope
    ) in _NONE_QUALIFIED_NAMES:
        return True
    if isinstance(expr, ast.Subscript) and _resolve_expr_in_scope(expr.value, mod_ctx, scope) in _SKIP_JSON_SCHEMA:
        return _is_none_arm(expr.slice, mod_ctx, scope)
    return False


def _canonicalize_type(
    expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope, *, strip_none: bool
) -> _CanonicalType | None:
    match expr:
        case ast.BinOp(op=ast.BitOr()):
            return _canonicalize_union_arms(
                _flatten_top_level_union(expr, mod_ctx, scope), mod_ctx, scope, strip_none=strip_none
            )
        case ast.Subscript():
            return _canonicalize_subscript_type(expr, mod_ctx, scope, strip_none=strip_none)
        case ast.Constant(value=None):
            return _CanonicalType(key="builtins.NoneType", shareable=True, is_domain=False)
        case ast.Name() | ast.Attribute():
            return _canonicalize_symbol_type(expr, mod_ctx, scope)
        case _:
            return None


def _canonicalize_subscript_type(
    expr: ast.Subscript, mod_ctx: _ModuleContext, scope: _ClassScope, *, strip_none: bool
) -> _CanonicalType | None:
    if _is_typing_symbol(expr.value, "Optional", mod_ctx, scope) or _is_typing_symbol(
        expr.value, "Union", mod_ctx, scope
    ):
        return _canonicalize_union_arms(
            _flatten_top_level_union(expr, mod_ctx, scope), mod_ctx, scope, strip_none=strip_none
        )
    if (
        _is_typing_symbol(expr.value, "Annotated", mod_ctx, scope)
        or (origin := _canonicalize_type(expr.value, mod_ctx, scope, strip_none=False)) is None
    ):
        return None
    raw_args = expr.slice.elts if isinstance(expr.slice, ast.Tuple) else [expr.slice]
    arg_keys: list[str] = []
    shareable = origin.shareable
    is_domain = origin.is_domain
    for arg in raw_args:
        if isinstance(arg, ast.Constant) and arg.value is Ellipsis:
            arg_keys.append("...")
            continue
        if (parsed_arg := _canonicalize_type(arg, mod_ctx, scope, strip_none=False)) is None:
            return None
        arg_keys.append(parsed_arg.key)
        shareable = shareable and parsed_arg.shareable
        is_domain = is_domain or parsed_arg.is_domain
    return _CanonicalType(key=f"{origin.key}[{','.join(arg_keys)}]", shareable=shareable, is_domain=is_domain)


def _canonicalize_union_arms(
    raw_arms: Sequence[ast.expr], mod_ctx: _ModuleContext, scope: _ClassScope, *, strip_none: bool
) -> _CanonicalType | None:
    keys: set[str] = set()
    shareable = True
    is_domain = False
    for arm in raw_arms:
        if _is_none_arm(arm, mod_ctx, scope):
            if not strip_none:
                keys.add("builtins.NoneType")
            continue
        if (parsed := _canonicalize_type(arm, mod_ctx, scope, strip_none=False)) is None:
            return None
        keys.add(parsed.key)
        shareable = shareable and parsed.shareable
        is_domain = is_domain or parsed.is_domain
    if not keys:
        return None
    return _CanonicalType(key="|".join(sorted(keys)), shareable=shareable, is_domain=is_domain)


def _canonicalize_symbol_type(expr: ast.expr, mod_ctx: _ModuleContext, scope: _ClassScope) -> _CanonicalType | None:
    if (parts := _dotted_parts(expr)) is None:
        return None
    root = parts[0]
    if _is_unresolvable_root(root, mod_ctx, scope):
        return None
    if (binding := mod_ctx.imports.get(root)) is not None:
        return _canonicalize_imported_type(binding, parts[1:], mod_ctx)
    if root in mod_ctx.defined_names:
        return _canonicalize_local_type(parts, mod_ctx)
    if len(parts) == 1 and root in _BUILTIN_TYPES:
        canonical = f"builtins.{root}"
        is_domain = canonical not in _GENERIC_SCALAR_QUALIFIED and canonical not in _CONTAINER_QUALIFIED
        return _CanonicalType(key=canonical, shareable=True, is_domain=is_domain)
    return None


def _is_unresolvable_root(root: str, mod_ctx: _ModuleContext, scope: _ClassScope) -> bool:
    return (
        root in scope.shadowed
        or root in scope.type_params
        or root in mod_ctx.typevar_names
        or root in mod_ctx.rebound_names
    )


def _canonicalize_imported_type(
    binding: _ConstraintImportBinding, tail: tuple[str, ...], mod_ctx: _ModuleContext
) -> _CanonicalType | None:
    resolved = _qualify_imported_parts(binding, tail)
    canonical = _canonicalize_qualified_name(resolved.qualified)
    if canonical in _UNEXTRACTABLE_TYPING_SYMBOLS or canonical in mod_ctx.project_typevars:
        return None
    is_domain = (
        canonical != "builtins.NoneType"
        and canonical not in _GENERIC_SCALAR_QUALIFIED
        and canonical not in _CONTAINER_QUALIFIED
    )
    return _CanonicalType(key=canonical, shareable=resolved.shareable, is_domain=is_domain)


def _canonicalize_local_type(parts: tuple[str, ...], mod_ctx: _ModuleContext) -> _CanonicalType | None:
    prefix = mod_ctx.module or "<local>"
    qualified = ".".join((prefix, *parts))
    if qualified in mod_ctx.project_typevars:
        return None
    shareable = _is_public_module(mod_ctx.module) and not any(segment.startswith("_") for segment in parts)
    return _CanonicalType(key=qualified, shareable=shareable, is_domain=True)


def _canonicalize_qualified_name(name: str) -> str:
    if name.startswith("typing_extensions."):
        name = "typing." + name.removeprefix("typing_extensions.")
    return _CANONICAL_SYMBOL_MAP.get(name, name)
