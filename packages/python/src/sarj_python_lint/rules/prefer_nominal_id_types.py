from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, replace
from itertools import chain
import re
from typing import TYPE_CHECKING, ClassVar, Literal, TypeGuard, final, override

from sarj_python_lint._source import symbol_prefilter_source
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSubject,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    is_suppressed,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import bit_or_members as _flatten_union
from sarj_python_lint.rules._ast_index import nodes, parent_map, walk as walk_ast
from sarj_python_lint.rules._binding_inventory import scope_binding_names
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._imports import ABC_SOURCES
from sarj_python_lint.rules._inherited_contract import inherited_contract
from sarj_python_lint.rules._nominal_project import NominalScope, NominalSource
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import field_vote


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._literal_domains import StringDomain
    from sarj_python_lint.rules._project_index import NominalType, ProjectIndexSet


_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_COLLECTION_SOURCES = frozenset({"collections.abc", "typing"})
_BUILTIN_SOURCES = frozenset({"builtins"})
_UUID_SOURCES = frozenset({"uuid"})
_SQLALCHEMY_SOURCES = frozenset({"sqlalchemy.orm"})
_PYDANTIC_SOURCES = frozenset({"pydantic", "pydantic.fields", "pydantic.v1", "pydantic.v1.fields"})
_PYDANTIC_VALIDATOR_SOURCES = _PYDANTIC_SOURCES | {"pydantic.types", "pydantic.functional_validators"}
_PYDANTIC_VALIDATORS = frozenset({"AfterValidator", "BeforeValidator", "PlainValidator", "StringConstraints"})
_FASTAPI_PARAMETER_SOURCES = frozenset({"fastapi", "fastapi.param_functions", "fastapi.params"})
_FASTAPI_PARAMETERS = frozenset({"Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security"})
_VALIDATED_CARRIERS = frozenset({"int", "str"})
_LANGUAGE_RECORDS = (
    "from enum import StrEnum\nfrom pydantic import BaseModel\n"
    "class Language(StrEnum):\n    EN = 'en'\n    ES = 'es'\n"
    "class Conversation(BaseModel):\n    language: Language\n"
    "class Voice(BaseModel):\n    language: Language\n"
    "class Transcript(BaseModel):\n    language: Language\n"
    "class Prompt(BaseModel):\n    language: Language\n"
    "class Profile(BaseModel):\n    language: Language\n"
)
_OPERATIONAL_IDS = frozenset(
    {
        "correlation_id",
        "correlation_ids",
        "operation_id",
        "operation_ids",
        "request_id",
        "request_ids",
        "span_id",
        "span_ids",
        "trace_id",
        "trace_ids",
        "unique_id",
        "unique_ids",
    }
)
_OPERATIONAL_PATH_PARTS = frozenset({"audit", "logger", "logging", "observability", "telemetry", "tracing"})
_OPERATIONAL_NAME_PARTS = frozenset({"context", "log", "logger", "logging", "telemetry", "trace", "tracing"})
_MIGRATION_PARTS = frozenset({"alembic", "migrations", "versions"})
_FORMER_SCHEMA_SUFFIXES = ("Config", "Credentials", "Settings")
_DATACLASS_SOURCES = frozenset({"dataclasses"})
_TYPED_DICT_BASES = frozenset({"typing.TypedDict", "typing_extensions.TypedDict"})
_TYPED_DICT_WRAPPERS = frozenset({"NotRequired", "ReadOnly", "Required"})
_NESTED_ROUTE_METHODS = frozenset({"get", "post", "put", "patch", "delete"})
_RETURN_ROLE_VERBS = frozenset(
    {"as", "build", "create", "find", "get", "load", "make", "parse", "read", "resolve", "to"}
)
_MIN_SWAPPABLE_ROLES = 2
_SECOND_ARGUMENT = 1
_PAIR_ARITY = 2
_MAX_ALIAS_DEPTH = 8
_SCOPE_CACHE_HISTORY = 7
_COLLECTION_WRAPPERS = frozenset(
    {
        "AbstractSet",
        "AsyncIterable",
        "AsyncIterator",
        "Collection",
        "FrozenSet",
        "Iterable",
        "Iterator",
        "List",
        "Sequence",
        "Set",
        "Tuple",
    }
)
_BUILTIN_COLLECTIONS = frozenset({"frozenset", "list", "set", "tuple"})


@dataclass(frozen=True, slots=True)
class _Carrier:
    shape: str
    raw: bool


@dataclass(frozen=True, slots=True)
class _IdRole:
    name: str
    annotation: ast.expr
    carrier: _Carrier


@dataclass(frozen=True, slots=True)
class _ValidatedDomain:
    name: str
    carrier: str


@dataclass(frozen=True, slots=True)
class _TypeFacts:
    raw_aliases: Mapping[str, str]
    nominal_aliases: Mapping[str, str]
    value_roles: Mapping[str, str] | None = None
    shadowed_names: frozenset[str] = frozenset()
    validated_roles: Mapping[str, _ValidatedDomain] | None = None
    string_roles: Mapping[str, Sequence[StringDomain]] | None = None


@final
class _LazyScopeSources(Mapping[str, NominalSource]):
    def __init__(self, scope: NominalScope, override: tuple[Path, NominalSource] | None = None) -> None:
        self._scope = scope
        self._override = override

    def __getitem__(self, key: str) -> NominalSource:
        if (source := self._scope.get(key)) is None:
            raise KeyError(key)
        if self._override is not None and source.path == self._override[0]:
            return self._override[1]
        return source

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and self._scope.get(key) is not None

    def __iter__(self) -> Iterator[str]:
        return iter(self._scope.sources)

    def __len__(self) -> int:
        return len(self._scope.sources)


@dataclass(frozen=True, slots=True)
class _RoleIdentifier:
    letters: str
    raw: re.Pattern[bytes] | None
    text: re.Pattern[str]


def _role_identifier(role: str) -> _RoleIdentifier | None:
    parts = [token for token in role.lower().split("_") if token]
    if not parts:
        return None
    pattern = "_*".join(re.escape(part) for part in parts)
    text_re = re.compile(rf"\b_*{pattern}_*\b", re.IGNORECASE)
    if not role.isascii():
        return _RoleIdentifier("", None, text_re)
    return _RoleIdentifier("".join(parts), re.compile(pattern.encode("ascii"), re.IGNORECASE), text_re)


def _source_matches_role_identifier(source: NominalSource, role: _RoleIdentifier) -> bool:
    return source.may_name(role.letters) and source.raw_matches_regex(role.raw, role.text)


_LAZY_ROLE_FULL_THRESHOLD = 64
_VALIDATED_HINT_TOKENS = ("pattern", *_PYDANTIC_VALIDATORS)


@dataclass(frozen=True, slots=True)
class _StringRoleCandidate:
    effective: NominalSource
    original: NominalSource
    is_valid: Callable[[NominalSource], bool] | None


@dataclass(frozen=True, slots=True)
class _ValidatedRoleCandidate:
    module: str
    effective: NominalSource
    original: NominalSource


@final
class _LazyStringRoles(Mapping[str, "tuple[StringDomain, ...]"]):
    def __init__(self, candidates: tuple[_StringRoleCandidate, ...]) -> None:
        self._candidates = candidates
        self._cache: dict[str, tuple[StringDomain, ...]] = {}
        self._full: Mapping[str, tuple[StringDomain, ...]] | None = None

    def _valid_sources(self) -> Iterator[NominalSource]:
        for candidate in self._candidates:
            if candidate.is_valid is None or candidate.is_valid(candidate.original):
                yield candidate.effective

    def _lookup(self, role: str) -> tuple[StringDomain, ...]:
        if self._full is not None:
            return self._full.get(role, ())
        if (cached := self._cache.get(role)) is not None:
            return cached
        if "_" not in role.strip("_"):
            self._cache[role] = ()
            return ()
        if len(self._cache) >= _LAZY_ROLE_FULL_THRESHOLD:
            self._full = _canonical_string_roles(self._valid_sources())
            return self._full.get(role, ())
        if (identifier := _role_identifier(role)) is None:
            self._cache[role] = ()
            return ()
        found: list[StringDomain] = []
        for candidate in self._candidates:
            source = candidate.effective
            if (
                not (source.raw_contains_any(("Literal",)) or source.raw_contains_all(("enum", "Enum")))
                or not _source_matches_role_identifier(source, identifier)
                or (candidate.is_valid is not None and not candidate.is_valid(candidate.original))
            ):
                continue
            found.extend(
                domain
                for domain in source.closed_string_domains
                if _canonical_role_name(domain.name.lstrip("_")) == role
            )
        frozen = tuple(found)
        self._cache[role] = frozen
        return frozen

    def __getitem__(self, key: str) -> tuple[StringDomain, ...]:
        found = self._lookup(key)
        if not found:
            raise KeyError(key)
        return found

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and bool(self._lookup(key))

    def __iter__(self) -> Iterator[str]:
        if self._full is None:
            self._full = _canonical_string_roles(self._valid_sources())
        return iter(self._full)

    def __len__(self) -> int:
        if self._full is None:
            self._full = _canonical_string_roles(self._valid_sources())
        return len(self._full)


@final
class _LazyValidatedRoles(Mapping[str, "_ValidatedDomain"]):
    def __init__(
        self,
        candidates: tuple[_ValidatedRoleCandidate, ...],
        scope: NominalScope,
        nominal_roles: Mapping[str, str],
    ) -> None:
        self._candidates = candidates
        self._scope = scope
        self._nominal_roles = nominal_roles
        self._cache: dict[str, _ValidatedDomain | None] = {}
        self._full: dict[str, _ValidatedDomain] | None = None

    def _valid_sources(self) -> Iterator[NominalSource]:
        for candidate in self._candidates:
            if self._scope.get(candidate.module) is candidate.original:
                yield candidate.effective

    def _lookup(self, role: str) -> _ValidatedDomain | None:
        if self._full is not None:
            return self._full.get(role)
        if role in self._cache:
            return self._cache[role]
        if "_" not in role.strip("_") or role in self._nominal_roles:
            self._cache[role] = None
            return None
        if len(self._cache) >= _LAZY_ROLE_FULL_THRESHOLD:
            self._full = _canonical_validated_roles_from_sources(self._valid_sources(), self._nominal_roles)
            return self._full.get(role)
        if (identifier := _role_identifier(role)) is None:
            self._cache[role] = None
            return None
        options: list[_ValidatedDomain | None] = []
        for candidate in self._candidates:
            source = candidate.effective
            if (
                not _source_matches_role_identifier(source, identifier)
                or self._scope.get(candidate.module) is not candidate.original
            ):
                continue
            for found_role, domain in _validated_declarations(source, self._nominal_roles):
                if found_role == role:
                    options.append(domain)
        result = options[0] if len(options) == 1 else None
        self._cache[role] = result
        return result

    def __getitem__(self, key: str) -> _ValidatedDomain:
        if (found := self._lookup(key)) is None:
            raise KeyError(key)
        return found

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and self._lookup(key) is not None

    def __iter__(self) -> Iterator[str]:
        if self._full is None:
            self._full = _canonical_validated_roles_from_sources(self._valid_sources(), self._nominal_roles)
        return iter(self._full)

    def __len__(self) -> int:
        if self._full is None:
            self._full = _canonical_validated_roles_from_sources(self._valid_sources(), self._nominal_roles)
        return len(self._full)


@dataclass(frozen=True, slots=True)
class _ScopeFacts:
    cache_key: object
    sources: Mapping[str, NominalSource]
    roles: Mapping[str, str]
    validated_roles: Mapping[str, _ValidatedDomain]
    string_roles: Mapping[str, Sequence[StringDomain]]


@dataclass(slots=True)
class _ScopeCache:
    facts: _ScopeFacts
    resolved: dict[tuple[str, str | None], _TypeFacts]


@dataclass(frozen=True, slots=True)
class _BoundaryOwnership:
    classes: Mapping[ast.ClassDef, set[tuple[str, str]]]
    original_classes: Mapping[ast.ClassDef, list[_IdRole]]
    constructors: Mapping[ast.FunctionDef | ast.AsyncFunctionDef, ast.ClassDef]
    original_constructor_roles: Mapping[ast.ClassDef, set[tuple[str, str]]]

    def redundant(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
        roles: Sequence[_IdRole],
        *,
        has_original: bool,
    ) -> bool:
        names = _role_keys(roles)
        if isinstance(node, ast.ClassDef):
            return not has_original and names <= self.original_constructor_roles.get(node, set())
        owner = self.constructors.get(node)
        if owner is None:
            return False
        original_names = _role_keys(self.original_classes.get(owner, []))
        if has_original and not original_names:
            return False
        return names <= (original_names or self.classes.get(owner, set()))


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Boundary = _Function | ast.ClassDef


@dataclass(frozen=True, slots=True)
class _AdditionalBoundary:
    node: _Boundary
    kind: Literal["TypedDict", "wire alias", "class with a settings-like name", "nested route", "Pydantic model"]
    wire_aliases: frozenset[str] = frozenset()

    def roles(self, imports: ImportIndex, facts: _TypeFacts) -> list[_IdRole]:
        if isinstance(self.node, ast.ClassDef):
            return _class_id_roles(
                self.node, imports, facts, include_wire_aliases=True, typed_dict=self.kind == "TypedDict"
            )
        return _boundary_roles(self.node, imports, facts)


@final
class PreferNominalIdTypes(ProjectRule):
    id: str = "prefer-nominal-id-types"
    code: str = "SARJ093"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Preserve established domain types and distinguish swappable identifier roles.",
        rationale=(
            "Two identifiers with the same primitive or container carrier can be exchanged without a type-checking error. "
            "Erasing an established domain ID has the same problem even when a boundary accepts one identifier. "
            "Nominal types make those role mistakes visible while leaving unlike carriers alone."
        ),
        remediation=(
            "Use `typing.NewType` as the low-runtime-cost default and propagate it from the raw edge through the domain "
            "boundary. Prefer a validated value object when construction must enforce runtime invariants. Preserve established Literal/Enum domains and optionality instead of widening them to primitive carriers."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Annotation imports under TYPE_CHECKING are included when the imported name has no conflicting binding.",
            "Local source-proven Literal, NewType and Enum domains propagate through direct calls and rejecting equality guards against a matching typed record field. A relationship and carrier proof are required; a variable name alone does not establish a domain. Raw-input factories returning an established domain retain their construction boundary. Scoped bindings preserve unrelated same-name values. Ambiguous, rebound and type-parameter-shadowed declarations abstain. Dynamic calls, external domain declarations and arbitrary attribute inference are not resolved by this local flow extension. No automatic annotation rewrite is safe, especially for optional values or shadowing names.",
            "A single primitive ID field on a direct Pydantic model is an error when an explicit pattern already demonstrates its own identifier domain. Reuse or introduce a nominal ID while retaining the pattern and wire representation; an ID-shaped name alone is insufficient.",
            "The rule checks functions, methods, constructors, and classes for at least two ID-shaped roles with the same proven carrier. Existing coverage remains an error.",
            "A single raw _id/_ids role in an explicitly declared ABC/Protocol contract is an error even when no matching nominal type has been declared (platform sample: 20/20). It does not claim two unlike carriers are swappable; operational IDs and external/inherited contracts still apply.",
            "Direct implementations of stable same-file abstract contracts also receive the raw-ID error, including overrides. Imported, ambiguous, decorated, mutated and multiple-inheritance bases remain excluded. A contract with an existing swappable-ID error owns that diagnostic instead of repeating its implementation as warnings.",
            "Imported first-party carriers and non-ID roles backed by a unique matching NewType in the owning distribution or a declared local dependency are errors. A single raw ID role also qualifies when that distribution already declares an unambiguous matching nominal type, including optional and collection forms. Ambiguous exports, conditional or relative imports, cycles, and unresolved ownership are skipped.",
            "An exact multi-token role with one import-proven validated Annotated alias in the distribution or a declared local dependency receives a warning when its boundary uses the bare carrier. Ambiguous aliases and FastAPI parameter declarations are excluded. Annotated metadata runs only where the framework applies it.",
            "An exact multi-token parameter or class field annotated with a bare string receives a warning when the owning distribution or a declared local dependency defines one matching StrEnum, str-mixed Enum or string Literal alias. Private declarations apply only in their own module. Duplicate declarations, wire-aliased fields, test code and defaults outside the known domain are excluded.",
            "Non-ID role discovery uses exact snake-case names and proven matching carriers; it does not infer brands from names alone. Dependency discovery respects declared workspace members and exclusions, and excludes optional and transitive dependencies.",
            "Rebound aliases, generic aliases, carrier names shadowed by type parameters, and mutated or escaped canonical provider namespaces are skipped conservatively across the file.",
            "Provider paths and wire models under adapters or integrations are excluded. First-party integration packages use the ordinary boundary checks.",
            "Files under audit, logging, observability, telemetry or tracing paths are checked only for record fields whose name has a project type. Generic IDs such as request_id stay exempt everywhere, because one name covers unrelated requests.",
            "Generated code, migrations, operational context, settings models, SQLAlchemy Mapped fields, ambiguous imports, and unlike carrier shapes are excluded.",
            "TypedDict fields, Pydantic model fields, fields with Pydantic wire aliases, non-settings Config, Credentials, and Settings boundaries, and proven nested FastAPI route parameters are errors for newly visible swappable raw ID roles (platform sample: 36/37), with fields that have matching validated domains left to the validated-domain diagnostic. A name suffix alone does not establish a settings contract.",
            "Functions and properties receive a warning when a raw return erases a unique matching nominal ID. Return roles match exactly, optionally after one leading verb, and plural roles require a collection carrier. Methods of classes that inherit a non-marker base keep the inherited return contract and are skipped.",
            "Canonical object, ABC, Protocol and Generic bases do not hide owned fields or methods. A new method on a subclass is also checked when its first-party ancestry resolves and no ancestor declares that member. Inherited method signatures, dunder methods on these subclasses, and unresolved or mutable base providers retain their existing exclusions.",
            "An owned parameter can also reuse a unique project NewType already used for the same ID role. The carrier and distribution visibility must match.",
            "Plural `*_ids` record fields and owned parameters receive a warning when a raw collection element carrier erases the unique project NewType for the matching singular `*_id` role. The element carrier and distribution visibility must match; validated aliases, test, script and tool code are excluded.",
            "An unbounded record field receives advisory type evidence when one importable refinement with the same carrier has at least five votes from fields with its exact name, twice the bare declarations and at least 80 percent of the typed votes. Test, script, adapter and settings records are excluded. Outside a validation boundary, the annotation documents the domain.",
            "Fields of Pydantic models, dataclasses, NamedTuples and TypedDicts are errors when their bare str, int or UUID annotation erases a project type for that field name: a NewType, or an Annotated alias with a validator or pattern, whose snake-case name equals the field name, or else the one such type that other fields and parameters of that exact name already use when both names end in the same two role tokens. Private nominal types only apply in their declaring module. The index spans every analyzed project module; test and script modules neither declare nor use project types, ambiguous names abstain, and settings models, test and script code and fields already reported for another reason are skipped. Scripts often mirror third-party payloads whose ids only share a name with a project type, such as an identity provider's connector_id. Length- or range-only aliases are refinements, not identities, and do not count.",
            "For these record fields, a type from another package of the repository is ignored when nothing links the two packages. Their manifests must be static and must not reach each other or a shared repository package through runtime, optional or group dependencies, and the owning package must not import the other one. The report stays if any pyproject.toml of the repository has neither a readable [project] table nor a uv workspace table, if a package has only a setuptools manifest, or if a Poetry or legacy development dependency table is on the way.",
            "A NewType over str leaves the JSON schema and accepted wire values unchanged, so models that mirror LLM structured output or an external payload still use the nominal type. A validating alias such as a normalizing phone-number type changes the input a field accepts; that is the intent, but it is a behaviour change, so there is no automatic rewrite.",
        ),
        examples={
            "consensus-field-type": RuleExample(
                scenario="same-name-field-evidence",
                title="A response erases the shared language type",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _LANGUAGE_RECORDS + "class Message(BaseModel):\n    language: str\n"},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "consensus-type-preserved": RuleExample(
                scenario="same-name-field-evidence",
                title="The response keeps the shared language type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _LANGUAGE_RECORDS + "class Message(BaseModel):\n    language: Language\n"},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "project-nominal-field": RuleExample(
                scenario="project-nominal-field",
                title="A message field erases the project's trunk identifier type",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/message.py": "from typing import NewType\nfrom pydantic import BaseModel\nSipTrunkId = NewType('SipTrunkId', str)\n"
                    "class RunOutboundTestMessage(BaseModel):\n    sip_trunk_id: str | None = None\n"
                },
                focus_path="app/message.py",
                expected_count=1,
                public=True,
            ),
            "project-nominal-field-typed": RuleExample(
                scenario="project-nominal-field",
                title="The message field keeps the trunk identifier type",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/message.py": "from typing import NewType\nfrom pydantic import BaseModel\nSipTrunkId = NewType('SipTrunkId', str)\n"
                    "class RunOutboundTestMessage(BaseModel):\n    sip_trunk_id: SipTrunkId | None = None\n"
                },
                focus_path="app/message.py",
                expected_count=0,
                public=True,
            ),
            "erased-domain-argument": RuleExample(
                scenario="domain-flow",
                title="A caller retains the established domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "from typing import Literal\nEnvironment = Literal['sandbox', 'live']\ndef save(environment: Environment) -> None: ...\ndef run(value: str) -> None:\n    save(value)\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "preserved-domain-argument": RuleExample(
                scenario="domain-flow",
                title="A typed caller preserves the closed domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "from typing import Literal\nEnvironment = Literal['sandbox', 'live']\ndef save(environment: Environment) -> None: ...\ndef run(value: Environment) -> None:\n    save(value)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "established-string-domain": RuleExample(
                scenario="canonical-role",
                title="A matching string role preserves its declared domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "from enum import StrEnum\n"
                    "class DeliveryMode(StrEnum):\n"
                    "    IMMEDIATE = 'immediate'\n"
                    "    SCHEDULED = 'scheduled'\n"
                    "def dispatch(delivery_mode: str | None) -> None: ...\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "preserved-string-domain": RuleExample(
                scenario="canonical-role",
                title="A typed parameter keeps the declared string domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "from typing import Literal\n"
                    "type DeliveryMode = Literal['immediate', 'scheduled']\n"
                    "def dispatch(delivery_mode: DeliveryMode | None) -> None: ...\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "owned-abstract-contract-id-roles": RuleExample(
                scenario="owned-contract",
                title="Abstract contracts declare their own nominal ID boundary",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/contracts.py": "from abc import ABC, abstractmethod\n"
                    "class FilePort(ABC):\n"
                    "    @abstractmethod\n"
                    "    def move(self, file_id: str, folder_id: str) -> None: ...\n"
                },
                focus_path="app/contracts.py",
                expected_count=1,
                public=True,
            ),
            "owned-abstract-contract-nominal-ids": RuleExample(
                scenario="owned-contract",
                title="Abstract contracts use distinct domain identifiers",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/contracts.py": "from abc import ABC, abstractmethod\n"
                    "from typing import NewType\n"
                    "FileId = NewType('FileId', str)\n"
                    "FolderId = NewType('FolderId', str)\n"
                    "class FilePort(ABC):\n"
                    "    @abstractmethod\n"
                    "    def move(self, file_id: FileId, folder_id: FolderId) -> None: ...\n"
                },
                focus_path="app/contracts.py",
                expected_count=0,
                public=True,
            ),
            "swappable-primitive-id-roles": RuleExample(
                title="Two domain ID roles share the same primitive carrier",
                outcome=ExampleOutcome.MATCH,
                files={"app/services/files.py": "def move(file_id: str, parent_folder_id: str) -> None: ...\n"},
                focus_path="app/services/files.py",
                expected_count=1,
                public=True,
            ),
            "nominal-id-roles": RuleExample(
                title="NewType makes the two domain roles distinct",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/services/files.py": "from typing import NewType\n\n"
                    "FileId = NewType('FileId', str)\n"
                    "FolderId = NewType('FolderId', str)\n\n"
                    "def move(file_id: FileId, parent_folder_id: FolderId) -> None: ...\n"
                },
                focus_path="app/services/files.py",
                expected_count=0,
                public=True,
            ),
            "established-single-id-erased": RuleExample(
                scenario="established-single-id",
                title="A single ID retains its established domain type",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/services/files.py": "from typing import NewType\nFileId = NewType('FileId', str)\n"
                    "def load(file_id: str) -> None: ...\n"
                },
                focus_path="app/services/files.py",
                expected_count=1,
                public=True,
            ),
            "established-single-id-preserved": RuleExample(
                scenario="established-single-id",
                title="The boundary uses the existing nominal ID",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/services/files.py": "from typing import NewType\nFileId = NewType('FileId', str)\n"
                    "def load(file_id: FileId) -> None: ...\n"
                },
                focus_path="app/services/files.py",
                expected_count=0,
                public=True,
            ),
            "native-canonical-factory": RuleExample(
                scenario="native-symbol-binding",
                title="A normalized canonical NewType proves domain roles",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "import typing\nRoomName = typing.ＮｅｗＴｙｐｅ('RoomName', str)\nCallId = typing.ＮｅｗＴｙｐｅ('CallId', str)\ndef record(room_name: str, call_id: str) -> None: ...\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=False,
            ),
            "native-factory-data": RuleExample(
                scenario="native-symbol-binding",
                title="Factory spelling in data does not prove identity",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "RoomName = 'ＮｅｗＴｙｐｅ'\ndef record(room_name: str, call_id: str) -> None: ...\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=False,
            ),
            "escaped-canonical-provider": RuleExample(
                scenario="provider-identity",
                title="An escaped factory namespace does not establish canonical domain roles",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "import typing\ndef replace(namespace):\n    namespace.NewType = lambda name, value: value\nreplace(typing)\nRoomName = typing.NewType('RoomName', str)\nCallId = typing.NewType('CallId', str)\ndef record(room_name: str, call_id: str) -> None: ...\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description: str = documentation.summary

    def __init__(self) -> None:
        self._scope_cache: list[_ScopeCache] = []

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or _is_foreign_path(context.path):
            return []
        tree = context.tree
        if tree is None or context.has_wildcard_import:
            return []

        imports = context.annotation_imports
        original_facts = _type_facts(tree, imports, node_index=context.node_index)
        contracts = DeclaredContracts(context)
        if _is_operational_path(context.path):
            return self._project_nominal_diagnostics(contracts, original_facts, ())
        boundaries = _boundary_nodes(tree, imports, original_facts)
        boundaries.extend(_owned_inheritance_methods(tree, contracts, imports, original_facts.shadowed_names))
        facts = (
            self._expanded_facts(context, tree, imports)
            if any(_can_expand(node, imports, original_facts) for node in boundaries)
            else original_facts
        )
        class_role_names = {
            node: _role_keys(_qualifying_roles(_boundary_roles(node, imports, facts), established=facts.value_roles))
            for node in tree.body
            if isinstance(node, ast.ClassDef)
        }
        constructor_owners = _constructor_owners(tree)
        original_class_roles = {
            node: _qualifying_roles(_boundary_roles(node, imports, original_facts)) for node in class_role_names
        }
        original_constructor_roles = {
            owner: _role_keys(roles)
            for constructor, owner in constructor_owners.items()
            if (roles := _qualifying_roles(_boundary_roles(constructor, imports, original_facts)))
        }

        ownership = _BoundaryOwnership(
            class_role_names, original_class_roles, constructor_owners, original_constructor_roles
        )
        diagnostics: list[Diagnostic] = []
        raw_contracts: list[Diagnostic] = []

        def collect_boundary_diagnostics() -> None:
            for node in boundaries:
                roles = _qualifying_roles(_boundary_roles(node, imports, facts), established=facts.value_roles)
                if not roles:
                    raw_contracts.extend(self._raw_contract_diagnostics(node, context, facts))
                    continue
                old_roles = _qualifying_roles(_boundary_roles(node, imports, original_facts))
                diagnostic_roles = old_roles or roles
                if (
                    ownership.redundant(node, diagnostic_roles, has_original=bool(old_roles))
                    or (first_raw := next((role for role in diagnostic_roles if role.carrier.raw), None)) is None
                    or is_suppressed(context.source_lines, first_raw.annotation.lineno, self.code)
                ):
                    continue
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=first_raw.annotation.lineno,
                        col=first_raw.annotation.col_offset + 1,
                        code=self.code,
                        message=_boundary_message(diagnostic_roles, established=bool(old_roles)),
                        severity=Severity.ERROR,
                    )
                )

        collect_boundary_diagnostics()
        proven = list(diagnostics)
        diagnostics.extend(raw_contracts)
        for model in tree.body:
            if isinstance(model, ast.ClassDef) and model not in boundaries:
                diagnostics.extend(self._raw_contract_diagnostics(model, context, facts))
        for method in _local_contract_implementations(context, original_facts):
            diagnostics.extend(self._raw_contract_diagnostics(method, context, facts, owned_contract=True))
        domain = self._domain_diagnostics(context, diagnostics)
        proven.extend(domain)
        diagnostics.extend(domain)
        diagnostics.extend(self._additional_diagnostics(context, tree, original_facts, facts, diagnostics))
        diagnostics = _superseded_by(diagnostics, self._project_nominal_diagnostics(contracts, original_facts, proven))
        diagnostics.extend(self._parameter_nominal_diagnostics(contracts, boundaries, facts, diagnostics))
        return sorted(diagnostics, key=lambda diagnostic: (diagnostic.line, diagnostic.col))

    def _parameter_nominal_diagnostics(
        self,
        contracts: DeclaredContracts,
        boundaries: Sequence[_Function | ast.ClassDef],
        facts: _TypeFacts,
        existing: Sequence[Diagnostic],
    ) -> list[Diagnostic]:
        context = contracts.context
        path = context.path
        if is_test_path(path) or is_test_support_path(path) or not {"scripts", "tools"}.isdisjoint(path.parts):
            return []
        occupied = {finding.line for finding in existing}
        return [
            diagnostic
            for boundary in boundaries
            if isinstance(boundary, ast.FunctionDef | ast.AsyncFunctionDef)
            for role in _boundary_roles(boundary, context.annotation_imports, facts)
            if (diagnostic := self._parameter_role_nominal_diagnostic(contracts, role, occupied)) is not None
        ]

    def _parameter_role_nominal_diagnostic(
        self, contracts: DeclaredContracts, role: _IdRole, occupied: AbstractSet[int]
    ) -> Diagnostic | None:
        line = role.annotation.lineno
        if not role.carrier.raw or line in occupied:
            return None
        match_info = _project_role_nominal(contracts.project, role.name, role.carrier.shape)
        if match_info is None:
            return None
        nominal = match_info.nominal
        context = contracts.context
        if (
            nominal.validated
            or not _nominal_visible_in_module(nominal, contracts)
            or context.suppressions.is_suppressed(line, self.code)
        ):
            return None
        scope = context.session.nominal_project.scope(
            context.path, context.session.first_party, project=contracts.project
        )
        if scope.get(nominal.symbol.module) is None:
            return None
        message = (
            f"`{role.name}` uses a collection of raw identifiers where the project uses `{nominal.symbol.name}`; "
            "preserve the nominal element type at this boundary."
            if match_info.plural
            else f"`{role.name}` uses a raw identifier where the project uses `{nominal.symbol.name}`; "
            "preserve the nominal type and its optionality at this boundary."
        )
        return Diagnostic(
            context.path,
            line,
            role.annotation.col_offset + 1,
            self.code,
            message,
            severity=Severity.WARNING,
        )

    def _project_nominal_diagnostics(
        self, contracts: DeclaredContracts, facts: _TypeFacts, existing: Sequence[Diagnostic]
    ) -> list[Diagnostic]:
        context = contracts.context
        if is_test_path(context.path) or is_test_support_path(context.path) or "scripts" in context.path.parts:
            return []
        occupied = {diagnostic.line for diagnostic in existing}
        return [
            diagnostic
            for node in context.nodes(ast.ClassDef)
            if _record_class(node, context, contracts)
            for diagnostic in self._declared_field_diagnostics(contracts, node, facts, occupied)
        ]

    def _declared_field_diagnostics(
        self, contracts: DeclaredContracts, node: ast.ClassDef, facts: _TypeFacts, occupied: AbstractSet[int]
    ) -> Iterator[Diagnostic]:
        context = contracts.context
        in_tools = "tools" in context.path.parts
        for name, field in _effective_fields(node).items():
            if (
                name.startswith("_")
                or name in _OPERATIONAL_IDS
                or field.lineno in occupied
                or context.suppressions.is_suppressed(field.lineno, self.code)
            ):
                continue
            if (
                diagnostic := self._declared_field_diagnostic(contracts, node, facts, name, field, in_tools=in_tools)
            ) is not None:
                yield diagnostic

    def _declared_field_diagnostic(
        self,
        contracts: DeclaredContracts,
        node: ast.ClassDef,
        facts: _TypeFacts,
        name: str,
        field: ast.AnnAssign,
        *,
        in_tools: bool,
    ) -> Diagnostic | None:
        context = contracts.context
        bare_primitive = _bare_primitive(field.annotation, context.annotation_imports, facts)
        may_plural = not in_tools and name.endswith("_ids")
        may_consensus = (
            not in_tools
            and contracts.unit is not None
            and isinstance(field_vote(field, contracts.unit, context.annotation_imports), str)
        )
        if bare_primitive is None and not may_plural and not may_consensus:
            return None
        nominal = contracts.project.nominal_for_field(name)
        if nominal is None:
            if may_plural and (plural := self._plural_nominal_field_warning(contracts, field, name, facts)) is not None:
                return plural
            return self._field_consensus_warning(contracts, node, field, name) if may_consensus else None
        if (
            _nominal_visible_in_module(nominal, contracts)
            and bare_primitive == nominal.carrier
            and not _declared_in_unrelated_package(nominal, contracts)
        ):
            return Diagnostic(
                context.path,
                field.annotation.lineno,
                field.annotation.col_offset + 1,
                self.code,
                _project_nominal_message(name, nominal),
                severity=Severity.ERROR,
            )
        return None

    def _plural_nominal_field_warning(
        self, contracts: DeclaredContracts, field: ast.AnnAssign, name: str, facts: _TypeFacts
    ) -> Diagnostic | None:
        context = contracts.context
        if not name.endswith("_ids") or "tools" in context.path.parts:
            return None
        project = contracts.project
        nominal = project.nominal_for_field(name[:-1])
        if nominal is None or nominal.validated or not _nominal_visible_in_module(nominal, contracts):
            return None
        scope = context.session.nominal_project.scope(context.path, context.session.first_party, project=project)
        if scope.get(nominal.symbol.module) is None:
            return None
        annotation = _typed_dict_annotation(field.annotation, context.annotation_imports)
        carrier = _carrier(annotation, context.annotation_imports, facts)
        if carrier is None or not carrier.raw or _collection_element_carrier(carrier.shape) != nominal.carrier:
            return None
        return Diagnostic(
            context.path,
            field.annotation.lineno,
            field.annotation.col_offset + 1,
            self.code,
            f"`{name}` uses a collection of raw identifiers where the project uses `{nominal.symbol.name}`; "
            "preserve the nominal element type at this boundary.",
            severity=Severity.WARNING,
        )

    def _field_consensus_warning(
        self, contracts: DeclaredContracts, owner: ast.ClassDef, field: ast.AnnAssign, name: str
    ) -> Diagnostic | None:
        context = contracts.context
        unit = contracts.unit
        if (
            unit is None
            or "tools" in context.path.parts
            or not isinstance(carrier := field_vote(field, unit, context.annotation_imports), str)
            or (consensus := contracts.project.consensus_for_field(name, carrier)) is None
        ):
            return None
        symbol = consensus.symbol
        if symbol.module == "pydantic":
            if symbol.name == "SecretStr" and contracts.inherits(DeclaredClass(unit, owner), _TYPED_DICT_BASES):
                return None
        elif symbol.module != unit.module:
            scope = context.session.nominal_project.scope(
                context.path, context.session.first_party, project=contracts.project
            )
            if symbol.name.startswith("_") or scope.get(symbol.module) is None:
                return None
        return Diagnostic(
            context.path,
            field.lineno,
            field.col_offset + 1,
            self.code,
            f"`{name}` uses `{symbol.name}` on {consensus.support} of {consensus.total} project fields with this name. "
            "Reuse that annotation where the value has the same domain. Outside Pydantic, a constraint documents the domain.",
            severity=Severity.WARNING,
            subject=DiagnosticSubject.FIELD_TYPE_CONSENSUS,
        )

    def _additional_diagnostics(
        self,
        context: PythonFileContext,
        tree: ast.Module,
        original_facts: _TypeFacts,
        facts: _TypeFacts,
        existing: list[Diagnostic],
    ) -> list[Diagnostic]:
        imports = context.annotation_imports
        nested_routes = _nested_routes(context)
        boundaries = _additional_class_boundaries(context, tree, original_facts)
        boundaries.extend(_AdditionalBoundary(node, "nested route") for node in nested_routes)
        returns = _named_returns(tree, nested_routes, imports, original_facts.shadowed_names)
        validated_slots = _validated_slots(context, tree, nested_routes, original_facts)
        if facts is original_facts and (
            returns
            or validated_slots
            or any(boundary.wire_aliases or _can_expand(boundary.node, imports, facts) for boundary in boundaries)
        ):
            facts = self._expanded_facts(context, tree, imports)

        diagnostics = self._additional_boundary_diagnostics(context, boundaries, facts, existing)
        diagnostics.extend(self._return_warnings(context, returns, facts))
        diagnostics.extend(self._canonical_role_diagnostics(context, validated_slots, facts, existing + diagnostics))
        return diagnostics

    def _additional_boundary_diagnostics(
        self,
        context: PythonFileContext,
        boundaries: Sequence[_AdditionalBoundary],
        facts: _TypeFacts,
        existing: Sequence[Diagnostic],
    ) -> list[Diagnostic]:
        imports = context.annotation_imports
        domains: Mapping[str, _ValidatedDomain] = facts.validated_roles if facts.validated_roles is not None else {}
        reported_lines = {diagnostic.line for diagnostic in existing}
        diagnostics: list[Diagnostic] = []
        for boundary in boundaries:
            roles = _qualifying_roles(boundary.roles(imports, facts), established=facts.value_roles)
            raw = next(
                (
                    role
                    for role in roles
                    if role.carrier.raw
                    and role.annotation.lineno not in reported_lines
                    and (boundary.kind != "wire alias" or role.name in boundary.wire_aliases)
                    and ((domain := domains.get(role.name)) is None or domain.carrier != role.carrier.shape)
                ),
                None,
            )
            if raw is not None and not context.suppressions.is_suppressed(raw.annotation.lineno, self.code):
                diagnostics.append(
                    Diagnostic(
                        context.path,
                        raw.annotation.lineno,
                        raw.annotation.col_offset + 1,
                        self.code,
                        f"This {boundary.kind} exposes raw identifiers. {_boundary_message(roles, established=True)}",
                        severity=Severity.ERROR,
                    )
                )

        return diagnostics

    def _return_warnings(
        self, context: PythonFileContext, returns: Sequence[tuple[_Function, str]], facts: _TypeFacts
    ) -> list[Diagnostic]:
        imports = context.annotation_imports
        diagnostics: list[Diagnostic] = []
        for function, name in returns:
            prefix, _, remainder = name.partition("_")
            role = _established_return_role(name, function.returns, imports, facts)
            if role is None and prefix in _RETURN_ROLE_VERBS:
                role = _established_return_role(remainder, function.returns, imports, facts)
            if role is None or context.suppressions.is_suppressed(role.annotation.lineno, self.code):
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    role.annotation.lineno,
                    role.annotation.col_offset + 1,
                    self.code,
                    f"`{function.name}` returns a raw carrier for the established `{role.name}` identifier. "
                    "Preserve the nominal ID in its return annotation.",
                    severity=Severity.WARNING,
                )
            )
        return diagnostics

    def _canonical_role_diagnostics(
        self,
        context: PythonFileContext,
        slots: Sequence[_IdRole],
        facts: _TypeFacts,
        existing: Sequence[Diagnostic],
    ) -> list[Diagnostic]:
        domains: Mapping[str, _ValidatedDomain] = facts.validated_roles if facts.validated_roles is not None else {}
        string_roles = facts.string_roles
        focus_path = context.path.resolve() if string_roles is not None else context.path
        occupied = {(finding.line, finding.col) for finding in existing}
        diagnostics: list[Diagnostic] = []
        for slot in slots:
            line, col = slot.annotation.lineno, slot.annotation.col_offset + 1
            if (line, col) in occupied or context.suppressions.is_suppressed(line, self.code):
                continue
            domain = domains.get(slot.name)
            if domain is not None and slot.carrier.shape == domain.carrier:
                message = (
                    f"`{slot.name}` has the validated domain `{domain.name}`. Use it on model fields, "
                    "and wrap a `NewType` if functions must not accept unvalidated values."
                )
            elif slot.carrier.shape == "str" and string_roles is not None:
                message = _closed_string_message(slot, string_roles.get(slot.name, []), focus_path, context)
                if message is None:
                    continue
            else:
                continue
            diagnostics.append(Diagnostic(context.path, line, col, self.code, message, severity=Severity.WARNING))
        return diagnostics

    def _domain_diagnostics(self, context: PythonFileContext, existing: Sequence[Diagnostic]) -> list[Diagnostic]:
        diagnostics: list[Diagnostic] = []
        path = context.path
        for argument, domains in context.domain_boundaries.required.items():
            if (
                len(domains) != 1
                or argument.annotation is None
                or context.suppressions.is_suppressed(argument.lineno, self.code)
            ):
                continue
            domain = next(iter(domains))
            if any(
                diagnostic.line == argument.annotation.lineno and diagnostic.code == self.code
                for diagnostic in existing
            ):
                continue
            diagnostics.append(
                Diagnostic(
                    path,
                    argument.annotation.lineno,
                    argument.annotation.col_offset + 1,
                    self.code,
                    f"`{argument.arg}` is compared with or passed to the established `{domain.name}` domain; preserve that type instead of erasing it to a primitive. Preserve optionality and rename shadowing value bindings if necessary.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics

    def _raw_contract_diagnostics(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
        context: PythonFileContext,
        facts: _TypeFacts,
        *,
        owned_contract: bool = False,
    ) -> list[Diagnostic]:
        explicit = owned_contract or _explicit_contract(node, context)
        raw_roles = [
            role
            for role in _boundary_roles(node, context.annotation_imports, facts)
            if role.carrier.raw
            and role.name.endswith(("_id", "_ids"))
            and (explicit or _pattern_identifier(node, role, context))
        ]
        return [
            Diagnostic(
                context.path,
                role.annotation.lineno,
                role.annotation.col_offset + 1,
                self.code,
                f"`{role.name}` crosses this owned boundary as a raw identifier; declare or reuse a nominal ID type and validate it at the input boundary.",
                severity=Severity.ERROR,
            )
            for role in raw_roles
            if not context.suppressions.is_suppressed(role.annotation.lineno, self.code)
        ]

    def _expanded_facts(self, context: PythonFileContext, tree: ast.Module, imports: ImportIndex) -> _TypeFacts:
        scope = (
            context.session.nominal_project.scope(
                context.path, context.session.first_party, project=context.session.project
            )
            if context.path.is_file()
            else None
        )
        if scope is not None and next(iter(scope.iter_entries()), None) is not None:
            resolved_path = context.path.resolve()
            override = _scope_override(scope, resolved_path, context.source, tree)
            cache_key: object = scope if override is None else (scope, resolved_path, context.source)
            entry = next((item for item in self._scope_cache if item.facts.cache_key == cache_key), None)
            if entry is None:
                resolved: dict[tuple[str, str | None], _TypeFacts] = {}
                sources: Mapping[str, NominalSource] = _LazyScopeSources(scope, override)
                entry = _ScopeCache(_lazy_scope_facts(cache_key, scope, override, sources, resolved), resolved)
                self._scope_cache = [*self._scope_cache[-_SCOPE_CACHE_HISTORY:], entry]
            cached = entry.facts
        else:
            local_sources: dict[str, NominalSource] = {"__local__": NominalSource(context.path, context.source, tree)}
            resolved = {}
            cached = _scope_facts(local_sources, local_sources.values(), resolved)
            entry = _ScopeCache(cached, resolved)
        seed = _imported_facts(
            imports, cached.sources, entry.resolved, (), tree, include_annotations=True, node_index=context.node_index
        )
        facts = _type_facts(tree, imports, seed, node_index=context.node_index)
        string_roles = None if is_test_path(context.path) or is_test_support_path(context.path) else cached.string_roles
        return replace(
            facts, value_roles=cached.roles, validated_roles=cached.validated_roles, string_roles=string_roles
        )


def _scope_override(
    scope: NominalScope, resolved_path: Path, source: str, tree: ast.Module
) -> tuple[Path, NominalSource] | None:
    if (current_module := scope.module_for(resolved_path)) is None:
        return None
    current = scope.get(current_module)
    if current is not None and current.path == resolved_path and current.text != source:
        return (resolved_path, NominalSource(resolved_path, source, tree))
    return None


def _declared_in_unrelated_package(nominal: NominalType, contracts: DeclaredContracts) -> bool:
    declaration = contracts.project.source_unit(nominal.symbol.module)
    return declaration is not None and contracts.context.session.nominal_project.proves_unrelated(
        contracts.context.path, declaration.path, contracts.context.session.first_party, contracts.project
    )


def _nominal_visible_in_module(nominal: NominalType, contracts: DeclaredContracts) -> bool:
    unit = contracts.unit
    return not nominal.symbol.name.startswith("_") or (unit is not None and unit.module == nominal.symbol.module)


def _explicit_contract(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, context: PythonFileContext) -> bool:
    owner = node if isinstance(node, ast.ClassDef) else context.parents.get(node)
    if not isinstance(owner, ast.ClassDef):
        return False
    if any(
        context.annotation_imports.resolved_symbol(base, sources=_TYPING_SOURCES) == "Protocol" for base in owner.bases
    ):
        return True
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and any(
        context.annotation_imports.resolves(decorator, sources=ABC_SOURCES, symbol="abstractmethod")
        for decorator in node.decorator_list
    )


def _local_contract_implementations(
    context: PythonFileContext, facts: _TypeFacts
) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    if context.tree is None:
        return []
    contracts = _local_abstract_methods(context, facts)
    if not contracts:
        return []
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for owner in context.tree.body:
        if (
            not isinstance(owner, ast.ClassDef)
            or owner.decorator_list
            or owner.keywords
            or owner.type_params
            or len(owner.bases) != 1
        ):
            continue
        base = owner.bases[0]
        if not isinstance(base, ast.Name):
            continue
        provenance = context.static_resource_provenance
        binding = provenance.binding(base.id, base)
        if not isinstance(binding, ast.ClassDef) or base.id in provenance.mutated | provenance.external_bindings:
            continue
        declared = contracts.get(binding, set())
        methods.extend(method for method in _boundary_methods(owner) if method.name in declared)
    return methods


def _local_abstract_methods(context: PythonFileContext, facts: _TypeFacts) -> dict[ast.ClassDef, set[str]]:
    if context.tree is None:
        return {}
    contracts: dict[ast.ClassDef, set[str]] = {}
    for owner in context.tree.body:
        if not isinstance(owner, ast.ClassDef) or not _has_only_marker_bases(
            owner, context.annotation_imports, facts.shadowed_names
        ):
            continue
        declared = {
            method.name
            for method in _boundary_methods(owner)
            if _explicit_contract(method, context)
            and not _qualifying_roles(_boundary_roles(method, context.annotation_imports, facts))
        }
        if declared:
            contracts[owner] = declared
    return contracts


def _is_excluded_path(path: Path) -> bool:
    return _is_foreign_path(path) or _is_operational_path(path)


def _is_foreign_path(path: Path) -> bool:
    return not _MIGRATION_PARTS.isdisjoint(part.lower() for part in path.parts) or _is_external_adapter_path(path)


def _is_operational_path(path: Path) -> bool:
    lowered = {part.lower() for part in path.parts}
    path_tokens = {token for part in path.parts for token in part.lower().removesuffix(".py").split("_")}
    return bool((lowered | path_tokens) & _OPERATIONAL_PATH_PARTS)


def _boundary_nodes(
    tree: ast.Module,
    imports: ImportIndex,
    facts: _TypeFacts,
) -> list[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef]:
    result: list[_Function | ast.ClassDef] = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and not _is_operational_function(node)
    ]
    for statement in _boundary_classes(tree):
        if inherited_contract(statement) and not _has_only_marker_bases(statement, imports, facts.shadowed_names):
            continue
        result.append(statement)
        result.extend(_boundary_methods(statement))
    return result


def _boundary_classes(tree: ast.Module) -> Iterator[ast.ClassDef]:
    return (
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and not (_name_parts(node.name) & _OPERATIONAL_NAME_PARTS)
        and not node.name.endswith(_FORMER_SCHEMA_SUFFIXES)
    )


def _owned_inheritance_methods(
    tree: ast.Module, contracts: DeclaredContracts, imports: ImportIndex, shadowed_names: frozenset[str]
) -> Iterator[_Function]:
    for node in _boundary_classes(tree):
        if inherited_contract(node) and not _has_only_marker_bases(node, imports, shadowed_names):
            yield from _owned_subclass_methods(node, contracts, imports, shadowed_names)


def _owned_subclass_methods(
    node: ast.ClassDef,
    contracts: DeclaredContracts,
    imports: ImportIndex,
    shadowed_names: frozenset[str],
) -> list[_Function]:
    methods = [
        method
        for method in _boundary_methods(node)
        if not (method.name.startswith("__") and method.name.endswith("__"))
    ]
    unit = contracts.unit
    if unit is None or not methods or node.keywords:
        return []
    ancestors = _resolved_ancestry(DeclaredClass(unit, node), contracts, imports, shadowed_names)
    if ancestors is None:
        return []
    inherited = {
        name
        for ancestor in ancestors
        for statement in ancestor.declaration.body
        for name in scope_binding_names(statement)
    }
    return [method for method in methods if method.name not in inherited]


def _resolved_ancestry(
    model: DeclaredClass, contracts: DeclaredContracts, imports: ImportIndex, shadowed_names: frozenset[str]
) -> list[DeclaredClass] | None:
    pending = [(model, imports, shadowed_names)]
    seen = {model.declaration}
    ancestors: list[DeclaredClass] = []
    while pending:
        owner, owner_imports, shadowed = pending.pop()
        if (parents := _resolved_parent_classes(owner, contracts, owner_imports, shadowed)) is None:
            return None
        for parent in parents:
            if parent.declaration in seen:
                continue
            seen.add(parent.declaration)
            ancestors.append(parent)
            parent_imports = contracts.semantics_for(parent.unit).imports
            pending.append((parent, parent_imports, parent_imports.shadowed_names))
    return ancestors


def _resolved_parent_classes(
    model: DeclaredClass, contracts: DeclaredContracts, imports: ImportIndex, shadowed_names: frozenset[str]
) -> list[DeclaredClass] | None:
    parents: list[DeclaredClass] = []
    for expression in model.declaration.bases:
        base = expression.value if isinstance(expression, ast.Subscript) else expression
        if _marker_base(base, imports, shadowed_names):
            continue
        if (parent := contracts.class_type(base, model.unit)) is None:
            return None
        parents.append(parent)
    return parents


def _additional_class_boundaries(
    context: PythonFileContext, tree: ast.Module, facts: _TypeFacts
) -> list[_AdditionalBoundary]:
    imports = context.annotation_imports
    boundaries: list[_AdditionalBoundary] = []
    contracts: DeclaredContracts | None = None
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or _name_parts(node.name) & _OPERATIONAL_NAME_PARTS:
            continue
        suffix = node.name.endswith(_FORMER_SCHEMA_SUFFIXES)
        fields = _effective_fields(node)
        if _has_only_marker_bases(node, imports, facts.shadowed_names):
            aliases = frozenset(name for name, field in fields.items() if _has_pydantic_wire_alias(field, imports))
            boundaries.extend(_marker_class_boundaries(node, suffix=suffix, aliases=aliases))
        elif fields:
            if contracts is None:
                contracts = DeclaredContracts(context)
            boundary = _framework_field_boundary(node, contracts, suffix=suffix)
            if boundary is not None:
                boundaries.append(boundary)
    return boundaries


def _marker_class_boundaries(node: ast.ClassDef, *, suffix: bool, aliases: frozenset[str]) -> list[_AdditionalBoundary]:
    if suffix:
        return [
            _AdditionalBoundary(node, "class with a settings-like name", aliases),
            *(_AdditionalBoundary(method, "class with a settings-like name") for method in _boundary_methods(node)),
        ]
    if aliases:
        return [_AdditionalBoundary(node, "wire alias", aliases)]
    return []


def _framework_field_boundary(
    node: ast.ClassDef, contracts: DeclaredContracts, *, suffix: bool
) -> _AdditionalBoundary | None:
    if contracts.unit is None:
        return None
    model = DeclaredClass(contracts.unit, node)
    if contracts.inherits(model, SETTINGS_BASES):
        return None
    if contracts.inherits(model, _TYPED_DICT_BASES):
        return _AdditionalBoundary(node, "TypedDict")
    if contracts.inherits(model, MODEL_BASES):
        return _AdditionalBoundary(node, "class with a settings-like name" if suffix else "Pydantic model")
    return None


def _superseded_by(existing: Sequence[Diagnostic], field_findings: Sequence[Diagnostic]) -> list[Diagnostic]:
    errors = {finding.line for finding in field_findings if finding.severity is Severity.ERROR}
    occupied = {finding.line for finding in existing}
    return [finding for finding in existing if finding.line not in errors] + [
        finding for finding in field_findings if finding.severity is Severity.ERROR or finding.line not in occupied
    ]


def _record_class(node: ast.ClassDef, context: PythonFileContext, contracts: DeclaredContracts) -> bool:
    imports = context.annotation_imports
    if any(
        imports.resolves(
            decorator.func if isinstance(decorator, ast.Call) else decorator,
            sources=_DATACLASS_SOURCES,
            symbol="dataclass",
        )
        for decorator in node.decorator_list
    ) or any(imports.resolves(base, sources=_TYPING_SOURCES, symbol="NamedTuple") for base in node.bases):
        return True
    if contracts.unit is None:
        return False
    model = DeclaredClass(contracts.unit, node)
    return not contracts.inherits(model, SETTINGS_BASES) and contracts.inherits(model, MODEL_BASES | _TYPED_DICT_BASES)


@dataclass(frozen=True, slots=True)
class _MatchedProjectNominal:
    nominal: NominalType
    plural: bool


def _project_role_nominal(project: ProjectIndexSet, name: str, carrier_shape: str) -> _MatchedProjectNominal | None:
    if name.endswith("_id"):
        nominal = project.nominal_for_field(name)
        return (
            _MatchedProjectNominal(nominal, plural=False)
            if nominal is not None and carrier_shape == nominal.carrier
            else None
        )
    if name.endswith("_ids"):
        nominal = project.nominal_for_field(name[:-1])
        element = _collection_element_carrier(carrier_shape)
        return (
            _MatchedProjectNominal(nominal, plural=True) if nominal is not None and element == nominal.carrier else None
        )
    return None


def _collection_element_carrier(shape: str) -> str | None:
    prefix, sep, rest = shape.partition("[")
    if not sep or not rest.endswith("]") or not prefix:
        return None
    element = rest[:-1]
    return None if "[" in element or not element else element


def _bare_primitive(annotation: ast.expr, imports: ImportIndex, facts: _TypeFacts) -> str | None:
    expression = _stringized_annotation(annotation) or annotation
    if isinstance(expression, ast.Subscript) and imports.resolves(
        expression.value, sources=_TYPING_SOURCES, symbol="Optional"
    ):
        expression = expression.slice
    members = [member for member in _flatten_union(expression) if not _is_none(member)]
    if len(members) != 1 or _expression_is_shadowed(members[0], facts.shadowed_names):
        return None
    member = members[0]
    if (
        isinstance(member, ast.Subscript)
        and imports.resolves(member.value, sources=_TYPING_SOURCES, symbol="Annotated")
        and isinstance(member.slice, ast.Tuple)
        and member.slice.elts
    ):
        member = member.slice.elts[0]
    return _primitive_carrier(member, imports)


def _project_nominal_message(name: str, nominal: NominalType) -> str:
    if nominal.validated:
        return (
            f"`{name}` has the project type `{nominal.symbol.name}`, which validates its values; annotate this field "
            "with it. Adopting it changes the input this field accepts, so check its producers."
        )
    return (
        f"`{name}` has the project nominal type `{nominal.symbol.name}`; annotate this field with it so another "
        f"`{nominal.carrier}` cannot take its place."
    )


def _effective_fields(node: ast.ClassDef) -> dict[str, ast.AnnAssign]:
    return {
        field.target.id: field
        for field in node.body
        if isinstance(field, ast.AnnAssign) and isinstance(field.target, ast.Name)
    }


def _nested_routes(context: PythonFileContext) -> list[_Function]:
    if "APIRouter" not in context.symbol_source and "FastAPI" not in context.symbol_source:
        return []
    return [
        node
        for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        if node.decorator_list
        and isinstance(context.parents.get(node), ast.FunctionDef | ast.AsyncFunctionDef)
        and not _is_operational_function(node)
        and any(route.method in _NESTED_ROUTE_METHODS for route in context.fastapi.routes(node))
    ]


def _named_returns(
    tree: ast.Module, nested_routes: Sequence[_Function], imports: ImportIndex, shadowed_names: frozenset[str]
) -> list[tuple[_Function, str]]:
    functions = list(nested_routes)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and not _is_operational_function(node):
            functions.append(node)
        elif (
            isinstance(node, ast.ClassDef)
            and not _name_parts(node.name) & _OPERATIONAL_NAME_PARTS
            and not (inherited_contract(node) and not _has_only_marker_bases(node, imports, shadowed_names))
        ):
            functions.extend(_boundary_methods(node))
    return [
        (function, name)
        for function in functions
        if function.returns is not None
        and (name := function.name.removeprefix("_")).endswith(("_id", "_ids"))
        and name not in _OPERATIONAL_IDS
    ]


def _validated_slots(
    context: PythonFileContext, tree: ast.Module, nested_routes: list[_Function], facts: _TypeFacts
) -> list[_IdRole]:
    imports = context.annotation_imports
    primitives = _TypeFacts({}, {}, shadowed_names=facts.shadowed_names)
    boundaries = _boundary_nodes(tree, imports, facts)
    boundaries.extend(nested_routes)
    return [
        role
        for node in boundaries
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        for argument in _parameters(node)
        if (role := _validated_slot(argument.arg, argument.annotation, imports, primitives)) is not None
    ] + _validated_field_slots(context, tree, primitives)


def _validated_field_slots(context: PythonFileContext, tree: ast.Module, primitives: _TypeFacts) -> list[_IdRole]:
    imports = context.annotation_imports
    slots: list[_IdRole] = []
    contracts: DeclaredContracts | None = None
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or _name_parts(node.name) & _OPERATIONAL_NAME_PARTS:
            continue
        fields = _validated_class_fields(node, imports, primitives)
        if not fields:
            continue
        if _has_only_marker_bases(node, imports, primitives.shadowed_names):
            slots.extend(fields)
            continue
        if contracts is None:
            contracts = DeclaredContracts(context)
        if _validated_model(node, contracts):
            slots.extend(fields)
    return slots


def _validated_class_fields(node: ast.ClassDef, imports: ImportIndex, primitives: _TypeFacts) -> list[_IdRole]:
    return [
        role
        for name, field in _effective_fields(node).items()
        if (role := _validated_slot(name, field.annotation, imports, primitives)) is not None
    ]


def _validated_model(node: ast.ClassDef, contracts: DeclaredContracts) -> bool:
    if contracts.unit is None:
        return False
    model = DeclaredClass(contracts.unit, node)
    return not contracts.inherits(model, SETTINGS_BASES) and contracts.inherits(model, MODEL_BASES | _TYPED_DICT_BASES)


def _validated_slot(
    name: str, annotation: ast.expr | None, imports: ImportIndex, primitives: _TypeFacts
) -> _IdRole | None:
    if annotation is None or "_" not in name.strip("_") or name in _OPERATIONAL_IDS:
        return None
    expression = _stringized_annotation(annotation) or annotation
    if any(
        imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Annotated")
        for node in walk_ast(expression)
        if isinstance(node, ast.Subscript)
    ):
        return None
    carrier = _carrier(expression, imports, primitives)
    if carrier is None or carrier.shape not in _VALIDATED_CARRIERS:
        return None
    return _IdRole(name, annotation, carrier)


def _has_only_marker_bases(node: ast.ClassDef, imports: ImportIndex, shadowed_names: frozenset[str]) -> bool:
    return all(
        _marker_base(expression.value if isinstance(expression, ast.Subscript) else expression, imports, shadowed_names)
        for expression in node.bases
    )


def _marker_base(base: ast.expr, imports: ImportIndex, shadowed_names: frozenset[str]) -> bool:
    if _expression_is_shadowed(base, shadowed_names):
        return False
    return (isinstance(base, ast.Name) and base.id == "object" and imports.builtin_is_unshadowed("object")) or (
        imports.resolves(base, sources=_BUILTIN_SOURCES, symbol="object")
        or imports.resolves(base, sources=ABC_SOURCES, symbol="ABC")
        or imports.resolved_symbol(base, sources=_TYPING_SOURCES) in {"Generic", "Protocol"}
    )


def _is_operational_function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return bool(_name_parts(node.name) & _OPERATIONAL_NAME_PARTS)


def _name_parts(name: str) -> set[str]:
    parts: list[str] = []
    current = ""
    for index, character in enumerate(name):
        if not character.isalnum():
            if current:
                parts.append(current.lower())
                current = ""
            continue
        starts_word = (
            character.isupper()
            and bool(current)
            and (name[index - 1].islower() or (index + 1 < len(name) and name[index + 1].islower()))
        )
        if starts_word:
            parts.append(current.lower())
            current = character
        else:
            current += character
    if current:
        parts.append(current.lower())
    return set(parts)


def _parameters(node: _Function) -> list[ast.arg]:
    arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    if node.args.vararg is not None:
        arguments.append(node.args.vararg)
    return arguments


def _boundary_roles(
    node: ast.AST,
    imports: ImportIndex,
    facts: _TypeFacts,
) -> list[_IdRole]:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return [
                role
                for argument in _parameters(node)
                if (role := _role(argument.arg, argument.annotation, imports, facts, allow_bare_id=True)) is not None
            ]
        case ast.ClassDef():
            return _class_id_roles(node, imports, facts)
        case _:
            pass
    return []


def _role(
    name: str,
    annotation: ast.expr | None,
    imports: ImportIndex,
    facts: _TypeFacts,
    *,
    allow_bare_id: bool,
) -> _IdRole | None:
    if annotation is None or name in _OPERATIONAL_IDS:
        return None
    is_id = name.endswith(("_id", "_ids")) or (allow_bare_id and name == "id")
    carrier = _carrier(annotation, imports, facts)
    if carrier is None:
        return None
    if not is_id and (facts.value_roles is None or facts.value_roles.get(name) != carrier.shape):
        return None
    return _IdRole(name=name, annotation=annotation, carrier=carrier)


def _qualifying_roles(roles: Sequence[_IdRole], *, established: Mapping[str, str] | None = None) -> list[_IdRole]:
    by_shape: dict[str, list[_IdRole]] = {}
    for role in roles:
        by_shape.setdefault(role.carrier.shape, []).append(role)
    qualifying_shapes = {
        shape
        for shape, same_shape in by_shape.items()
        if len({role.name for role in same_shape}) >= _MIN_SWAPPABLE_ROLES
        and any(role.carrier.raw for role in same_shape)
    }
    return [role for role in roles if role.carrier.shape in qualifying_shapes or _established_raw_id(role, established)]


def _established_raw_id(role: _IdRole, established: Mapping[str, str] | None) -> bool:
    if not role.carrier.raw or established is None or not role.name.endswith(("_id", "_ids")):
        return False
    if established.get(role.name) == role.carrier.shape:
        return True
    if not role.name.endswith("_ids"):
        return False
    shape = role.carrier.shape
    while "[" in shape and shape.endswith("]"):
        shape = shape.partition("[")[2][:-1]
    name = role.name.removesuffix("s")
    return established.get(name) == shape


def _established_return_role(
    name: str, annotation: ast.expr | None, imports: ImportIndex, facts: _TypeFacts
) -> _IdRole | None:
    role = _role(name, annotation, imports, facts, allow_bare_id=False)
    if (
        role is None
        or (name.endswith("_ids") and "[" not in role.carrier.shape)
        or not _established_raw_id(role, facts.value_roles)
    ):
        return None
    return role


def _role_keys(roles: Sequence[_IdRole]) -> set[tuple[str, str]]:
    return {(role.name, role.carrier.shape) for role in roles}


def _class_id_roles(
    node: ast.ClassDef,
    imports: ImportIndex,
    facts: _TypeFacts,
    *,
    include_wire_aliases: bool = False,
    typed_dict: bool = False,
) -> list[_IdRole]:
    roles: dict[str, _IdRole | None] = {}
    for statement in node.body:
        if not isinstance(statement, ast.AnnAssign) or not isinstance(statement.target, ast.Name):
            continue
        name = statement.target.id
        annotation = statement.annotation
        if typed_dict:
            annotation = _typed_dict_annotation(annotation, imports)
        role = (
            None
            if not include_wire_aliases and _has_pydantic_wire_alias(statement, imports)
            else _role(name, annotation, imports, facts, allow_bare_id=True)
        )
        if role is not None and annotation is not statement.annotation:
            role = replace(role, annotation=statement.annotation)
        previous = roles.get(name)
        if not include_wire_aliases and role is not None and previous is not None and role.carrier == previous.carrier:
            continue
        roles[name] = role
    return [role for role in roles.values() if role is not None]


def _typed_dict_annotation(annotation: ast.expr, imports: ImportIndex) -> ast.expr:
    annotation = _stringized_annotation(annotation) or annotation
    while (
        isinstance(annotation, ast.Subscript)
        and imports.resolved_symbol(annotation.value, sources=_TYPING_SOURCES) in _TYPED_DICT_WRAPPERS
    ):
        annotation = annotation.slice
    return annotation


def _has_pydantic_wire_alias(statement: ast.AnnAssign, imports: ImportIndex) -> bool:
    if _is_pydantic_wire_alias_call(statement.value, imports):
        return True
    annotation = _stringized_annotation(statement.annotation) or statement.annotation
    if not isinstance(annotation, ast.Subscript):
        return False
    if not imports.resolves(annotation.value, sources=_TYPING_SOURCES, symbol="Annotated"):
        return False
    if not isinstance(annotation.slice, ast.Tuple):
        return False
    return any(_is_pydantic_wire_alias_call(metadata, imports) for metadata in annotation.slice.elts[1:])


def _is_pydantic_wire_alias_call(value: ast.expr | None, imports: ImportIndex) -> bool:
    return (
        isinstance(value, ast.Call)
        and imports.resolves(value.func, sources=_PYDANTIC_SOURCES, symbol="Field")
        and any(keyword.arg in {"alias", "serialization_alias", "validation_alias"} for keyword in value.keywords)
    )


def _closed_string_message(
    slot: _IdRole, candidates: Sequence[StringDomain], focus_path: Path, context: PythonFileContext
) -> str | None:
    visible = [
        domain for domain in candidates if not domain.name.startswith("_") or domain.path in {context.path, focus_path}
    ]
    if len(visible) != 1 or visible[0].rebound:
        return None
    domain = visible[0]
    owner = context.parents.get(slot.annotation)
    if isinstance(owner, ast.AnnAssign) and _has_pydantic_wire_alias(owner, context.annotation_imports):
        return None
    default = _slot_default(owner, context)
    if (
        domain.members is not None
        and isinstance(default, ast.Constant)
        and isinstance(default.value, str)
        and default.value not in domain.members
    ):
        return None
    return (
        f"`{slot.name}` has the established string domain `{domain.name}`. "
        "Preserve that type and its optionality at this boundary."
    )


def _slot_default(owner: ast.AST | None, context: PythonFileContext) -> ast.expr | None:
    match owner:
        case ast.AnnAssign(value=ast.Call(func=func, args=arguments, keywords=keywords)) if (
            context.annotation_imports.resolves(func, sources=_PYDANTIC_SOURCES, symbol="Field")
        ):
            return arguments[0] if arguments else next((item.value for item in keywords if item.arg == "default"), None)
        case ast.AnnAssign(value=value):
            return value
        case ast.arg() if isinstance(params := context.parents.get(owner), ast.arguments):
            positional = [*params.posonlyargs, *params.args]
            first_default = len(positional) - len(params.defaults)
            defaults = chain(
                zip(positional[first_default:], params.defaults, strict=True),
                zip(params.kwonlyargs, params.kw_defaults, strict=True),
            )
            return next((default for parameter, default in defaults if parameter is owner), None)
        case _:
            return None


def _type_facts(
    tree: ast.Module,
    imports: ImportIndex,
    seed: _TypeFacts | None = None,
    *,
    node_index: NodeIndex | None,
) -> _TypeFacts:
    raw_aliases: dict[str, str] = dict(seed.raw_aliases) if seed is not None else {}
    nominal_aliases: dict[str, str] = dict(seed.nominal_aliases) if seed is not None else {}
    aliases: dict[str, ast.expr] = {}
    nominal_targets: set[str] = set()
    shadowed = _carrier_shadowed_names(tree, imports, node_index=node_index)

    _collect_type_aliases(tree, imports, aliases, nominal_targets, shadowed, node_index=node_index)
    for _round in range(len(aliases)):
        grew = False
        facts = _TypeFacts(raw_aliases, nominal_aliases, shadowed_names=shadowed)
        for name, value in aliases.items():
            if name in raw_aliases or name in nominal_aliases:
                continue
            carrier = _carrier(value, imports, facts)
            if carrier is None:
                continue
            destination = raw_aliases if carrier.raw and name not in nominal_targets else nominal_aliases
            destination[name] = carrier.shape
            grew = True
        if not grew:
            break
    return _TypeFacts(raw_aliases, nominal_aliases, shadowed_names=shadowed)


def _collect_type_aliases(
    tree: ast.Module,
    imports: ImportIndex,
    aliases: dict[str, ast.expr],
    nominal_targets: set[str],
    shadowed: frozenset[str],
    *,
    node_index: NodeIndex | None,
) -> None:
    bindings = _binding_counts(tree, node_index=node_index)
    for statement in tree.body:
        assignment = _alias_assignment(statement)
        if assignment is None or bindings[assignment.target] != 1:
            continue
        target = assignment.target
        value = assignment.value
        if isinstance(value, ast.Call) and _expression_is_shadowed(value.func, shadowed):
            continue
        if _is_new_type_call(value, imports):
            if (
                len(value.args) == _PAIR_ARITY
                and not value.keywords
                and isinstance(value.args[0], ast.Constant)
                and value.args[0].value == target
            ):
                aliases[target] = value.args[_SECOND_ARGUMENT]
                nominal_targets.add(target)
            continue
        aliases[target] = _type_alias_type_value(value, imports, target) or value


@dataclass(frozen=True, slots=True)
class _AliasAssignment:
    target: str
    value: ast.expr


def _alias_assignment(statement: ast.stmt) -> _AliasAssignment | None:
    if isinstance(statement, ast.TypeAlias):
        return None if statement.type_params else _AliasAssignment(target=statement.name.id, value=statement.value)
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
        return _AliasAssignment(target=statement.targets[0].id, value=statement.value)
    if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.value is not None:
        return _AliasAssignment(target=statement.target.id, value=statement.value)
    return None


def _is_new_type_call(value: ast.expr, imports: ImportIndex) -> TypeGuard[ast.Call]:
    return isinstance(value, ast.Call) and imports.resolves(value.func, sources=_TYPING_SOURCES, symbol="NewType")


def _type_alias_type_value(value: ast.expr, imports: ImportIndex, target: str) -> ast.expr | None:
    if not isinstance(value, ast.Call):
        return None
    if not imports.resolves(value.func, sources=_TYPING_SOURCES, symbol="TypeAliasType"):
        return None
    if len(value.args) > _PAIR_ARITY or any(isinstance(argument, ast.Starred) for argument in value.args):
        return None
    arguments: dict[str, ast.expr] = dict(zip(("name", "value"), value.args, strict=False))
    for keyword in value.keywords:
        if keyword.arg not in {"name", "value", "type_params"} or keyword.arg in arguments:
            return None
        arguments[keyword.arg] = keyword.value
    name = arguments.get("name")
    if not isinstance(name, ast.Constant) or name.value != target:
        return None
    parameters = arguments.get("type_params")
    if parameters is not None and (not isinstance(parameters, ast.Tuple) or parameters.elts):
        return None
    return arguments.get("value")


def _carrier(annotation: ast.expr, imports: ImportIndex, facts: _TypeFacts) -> _Carrier | None:
    if (parsed := _stringized_annotation(annotation)) is not None:
        return _carrier(parsed, imports, facts)
    if _expression_is_shadowed(annotation, facts.shadowed_names):
        return None
    if isinstance(annotation, (ast.Name, ast.Attribute)):
        name = ast.unparse(annotation)
        if name in facts.raw_aliases:
            return _Carrier(facts.raw_aliases[name], raw=True)
        if name in facts.nominal_aliases:
            return _Carrier(facts.nominal_aliases[name], raw=False)
    if primitive := _primitive_carrier(annotation, imports):
        return _Carrier(primitive, raw=True)
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return _union_carrier(_flatten_union(annotation), imports, facts)
    if not isinstance(annotation, ast.Subscript):
        return None

    return _subscript_carrier(annotation, imports, facts)


def _carrier_shadowed_names(tree: ast.Module, imports: ImportIndex, *, node_index: NodeIndex | None) -> frozenset[str]:
    shadowed = _escaped_provider_names(tree, imports, node_index=node_index)
    for node in nodes(tree, ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple, ast.Attribute, ast.Call, index=node_index):
        match node:
            case ast.TypeVar() | ast.ParamSpec() | ast.TypeVarTuple():
                shadowed.add(node.name)
            case ast.Attribute():
                shadowed.update(_attribute_provider_shadowed_names(node, imports))
            case ast.Call():
                shadowed.update(_call_provider_shadowed_names(node, imports))
    return frozenset(shadowed)


def _attribute_provider_shadowed_names(node: ast.Attribute, imports: ImportIndex) -> set[str]:
    if not isinstance(node.ctx, (ast.Store, ast.Del)) and node.attr not in {
        "__dict__",
        "__setattr__",
        "__delattr__",
        "__getattribute__",
    }:
        return set()
    shadowed = {ast.unparse(node).partition(".")[0]}
    if isinstance(node.value, ast.Name):
        shadowed.update(_mutated_builtin_names(node.value, node.attr, imports))
    return shadowed


def _call_provider_shadowed_names(node: ast.Call, imports: ImportIndex) -> set[str]:
    if not node.args or not _is_builtin_namespace_call(node, imports):
        return set()
    shadowed = {ast.unparse(node.args[0]).partition(".")[0]}
    member = (
        node.args[1].value
        if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)
        else None
    )
    shadowed.update(_mutated_builtin_names(node.args[0], member, imports))
    return shadowed


def _is_builtin_namespace_call(node: ast.Call, imports: ImportIndex) -> bool:
    return any(
        (isinstance(node.func, ast.Name) and node.func.id == symbol and imports.builtin_is_unshadowed(symbol))
        or imports.resolves(node.func, sources=_BUILTIN_SOURCES, symbol=symbol)
        for symbol in ("setattr", "delattr", "vars")
    )


def _escaped_provider_names(tree: ast.Module, imports: ImportIndex, *, node_index: NodeIndex | None) -> set[str]:
    providers = _TYPING_SOURCES | _BUILTIN_SOURCES | _UUID_SOURCES | ABC_SOURCES
    namespaces = {
        name: binding.module
        for name, binding in imports.bindings.items()
        if binding.module in providers and binding.symbol is None
    }
    if not namespaces:
        return set()
    parents = parent_map(tree, index=node_index)
    shadowed: set[str] = set()
    for node in nodes(tree, ast.Name, index=node_index):
        if not isinstance(node.ctx, ast.Load) or node.id not in namespaces:
            continue
        if _direct_provider_access(node, parents.get(node), imports):
            continue
        provider = namespaces[node.id]
        shadowed.update(name for name, binding in imports.bindings.items() if binding.module == provider)
        shadowed.update(_mutated_builtin_names(node, None, imports))
    return shadowed


def _direct_provider_access(node: ast.Name, parent: ast.AST | None, imports: ImportIndex) -> bool:
    if isinstance(parent, ast.Attribute) and parent.value is node:
        return True
    return (
        isinstance(parent, ast.Call)
        and bool(parent.args)
        and parent.args[0] is node
        and _is_builtin_namespace_call(parent, imports)
    )


def _mutated_builtin_names(node: ast.expr, member: str | None, imports: ImportIndex) -> set[str]:
    if not isinstance(node, ast.Name):
        return set()
    binding = imports.bindings.get(node.id)
    if binding is None or binding.module != "builtins" or binding.symbol is not None:
        return set()
    carriers = {"str", "int", "object"} | _BUILTIN_COLLECTIONS
    changed = carriers if member is None or member.startswith("__") else carriers & {member}
    if not changed:
        return set()
    return changed | {
        name
        for name, imported in imports.bindings.items()
        if imported.module == "builtins" and (imported.symbol is None or imported.symbol in changed)
    }


def _expression_is_shadowed(expression: ast.expr, names: frozenset[str]) -> bool:
    return bool(names) and any(isinstance(node, ast.Name) and node.id in names for node in walk_ast(expression))


def _primitive_carrier(annotation: ast.expr, imports: ImportIndex) -> str | None:
    if isinstance(annotation, ast.Name) and annotation.id in {"int", "str"}:
        if imports.builtin_is_unshadowed(annotation.id):
            return annotation.id
        return None
    for symbol in ("int", "str"):
        if imports.resolves(annotation, sources=_BUILTIN_SOURCES, symbol=symbol):
            return symbol
    if imports.resolves(annotation, sources=_UUID_SOURCES, symbol="UUID"):
        return "UUID"
    return None


def _subscript_carrier(annotation: ast.Subscript, imports: ImportIndex, facts: _TypeFacts) -> _Carrier | None:
    target = annotation.value
    if imports.resolves(target, sources=_SQLALCHEMY_SOURCES, symbol="Mapped"):
        return None
    if imports.resolves(target, sources=_TYPING_SOURCES, symbol="Annotated"):
        if not isinstance(annotation.slice, ast.Tuple) or not annotation.slice.elts:
            return None
        return _carrier(annotation.slice.elts[0], imports, facts)
    if imports.resolves(target, sources=_TYPING_SOURCES, symbol="Optional"):
        return _carrier(annotation.slice, imports, facts)
    if imports.resolves(target, sources=_TYPING_SOURCES, symbol="Union"):
        members = list(annotation.slice.elts) if isinstance(annotation.slice, ast.Tuple) else [annotation.slice]
        return _union_carrier(members, imports, facts)

    wrapper = _collection_wrapper(target, imports)
    if wrapper is None:
        return None
    element = _collection_element(annotation.slice, wrapper)
    if element is None:
        return None
    nested = _carrier(element, imports, facts)
    if nested is None:
        return None
    return _Carrier(f"{wrapper}[{nested.shape}]", raw=nested.raw)


def _collection_wrapper(target: ast.expr, imports: ImportIndex) -> str | None:
    if isinstance(target, ast.Name) and target.id in _BUILTIN_COLLECTIONS:
        return target.id if imports.builtin_is_unshadowed(target.id) else None
    for symbol in _BUILTIN_COLLECTIONS:
        if imports.resolves(target, sources=_BUILTIN_SOURCES, symbol=symbol):
            return symbol
    for symbol in _COLLECTION_WRAPPERS:
        if imports.resolves(target, sources=_COLLECTION_SOURCES, symbol=symbol):
            return symbol.lower()
    return None


def _collection_element(slice_node: ast.expr, wrapper: str) -> ast.expr | None:
    if wrapper != "tuple":
        return slice_node
    if not isinstance(slice_node, ast.Tuple) or len(slice_node.elts) != _PAIR_ARITY:
        return None
    element, marker = slice_node.elts
    if isinstance(marker, ast.Constant) and marker.value is Ellipsis:
        return element
    return None


def _union_carrier(members: Sequence[ast.expr], imports: ImportIndex, facts: _TypeFacts) -> _Carrier | None:
    carriers: list[_Carrier] = []
    for member in members:
        if _is_none(member):
            continue
        carrier = _carrier(member, imports, facts)
        if carrier is None:
            return None
        carriers.append(carrier)
    if not carriers:
        return None
    if len({carrier.shape for carrier in carriers}) != 1:
        return None
    return _Carrier(carriers[0].shape, raw=any(carrier.raw for carrier in carriers))


def _is_none(annotation: ast.expr) -> bool:
    return (isinstance(annotation, ast.Constant) and annotation.value is None) or (
        isinstance(annotation, ast.Name) and annotation.id == "None"
    )


def _stringized_annotation(annotation: ast.expr) -> ast.expr | None:
    if not isinstance(annotation, ast.Constant) or not isinstance(annotation.value, str):
        return None
    try:
        return ast.parse(annotation.value, mode="eval").body
    except SyntaxError, RecursionError, UnicodeError:
        return None


def _is_external_adapter_path(path: Path) -> bool:
    parts = {part.lower() for part in path.parts}
    return (
        "providers" in parts
        or ("adapters" in parts and ("models" in parts or path.name.lower() == "models.py"))
        or ("integrations" in parts and ("models" in parts or path.name.lower() == "models.py"))
    )


def _constructor_owners(tree: ast.Module) -> dict[ast.FunctionDef | ast.AsyncFunctionDef, ast.ClassDef]:
    return {
        member: node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        for member in node.body
        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name == "__init__"
    }


def _boundary_methods(statement: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        member
        for member in statement.body
        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and not _is_operational_function(member)
    ]


def _module_facts(
    module: str,
    sources: Mapping[str, NominalSource],
    resolved: dict[tuple[str, str | None], _TypeFacts],
    visiting: tuple[str, ...],
    requested: str | None,
) -> _TypeFacts:
    if module in visiting or len(visiting) >= _MAX_ALIAS_DEPTH or module not in sources:
        return _TypeFacts({}, {})
    key = (module, requested)
    if key in resolved:
        return resolved[key]
    local = resolved.get((module, None))
    if (
        local is not None
        and requested is not None
        and (requested in local.raw_aliases or requested in local.nominal_aliases)
    ):
        return local
    source = sources[module]
    if source.tree is None:
        return _TypeFacts({}, {})
    if requested is not None and any(
        isinstance(statement, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and statement.name == requested
        for statement in source.tree.body
    ):
        resolved[key] = _TypeFacts({}, {})
        return resolved[key]
    seed = _imported_facts(
        source.imports,
        sources,
        resolved,
        (*visiting, module),
        source.tree,
        requested=requested,
        node_index=source.node_index,
    )
    facts = _type_facts(source.tree, source.imports, seed, node_index=source.node_index)
    result = _unambiguous_exports(source.tree, source.imports, facts, node_index=source.node_index)
    resolved[key] = result
    return result


def _unambiguous_exports(
    tree: ast.Module, imports: ImportIndex, facts: _TypeFacts, *, node_index: NodeIndex | None
) -> _TypeFacts:
    assignments: dict[str, list[_AliasAssignment]] = {}
    for statement in tree.body:
        if (assignment := _alias_assignment(statement)) is not None:
            assignments.setdefault(assignment.target, []).append(assignment)
    bindings: Counter[str] = _binding_counts(tree, node_index=node_index) if assignments else Counter()
    unique = {name for name, values in assignments.items() if len(values) == 1 and bindings.get(name, 0) == 1}
    allowed = unique | set(imports.bindings)
    return _TypeFacts(
        {name: shape for name, shape in facts.raw_aliases.items() if name in allowed},
        {name: shape for name, shape in facts.nominal_aliases.items() if name in allowed},
    )


def _binding_counts(tree: ast.Module, *, node_index: NodeIndex | None = None) -> Counter[str]:
    bindings: Counter[str] = Counter()
    for node in nodes(
        tree,
        ast.Name,
        ast.arg,
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.ClassDef,
        ast.ExceptHandler,
        ast.MatchAs,
        ast.MatchStar,
        ast.MatchMapping,
        ast.TypeVar,
        ast.ParamSpec,
        ast.TypeVarTuple,
        ast.alias,
        index=node_index,
    ):
        match node:
            case (
                ast.Name(id=name, ctx=ast.Store() | ast.Del())
                | ast.arg(arg=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
                | ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
                | ast.TypeVar(name=name)
                | ast.ParamSpec(name=name)
                | ast.TypeVarTuple(name=name)
            ):
                bindings[name] += 1
            case ast.alias(name=name, asname=alias):
                bindings[alias or name.partition(".")[0]] += 1
            case _:
                continue
    return bindings


def _imported_facts(
    imports: ImportIndex,
    sources: Mapping[str, NominalSource],
    resolved: dict[tuple[str, str | None], _TypeFacts],
    visiting: tuple[str, ...],
    tree: ast.Module,
    *,
    requested: str | None = None,
    include_annotations: bool = False,
    node_index: NodeIndex | None,
) -> _TypeFacts:
    raw: dict[str, str] = {}
    nominal: dict[str, str] = {}
    needed = _needed_carrier_names(tree, imports, include_annotations=include_annotations, node_index=node_index)
    if requested is not None:
        needed.add(requested)
    mutated = {
        ast.unparse(node).partition(".")[0]
        for node in nodes(tree, ast.Attribute, index=node_index)
        if isinstance(node.ctx, (ast.Store, ast.Del))
    }
    for local, binding in imports.bindings.items():
        if local in mutated:
            continue
        for symbol, alias in _requested_imports(local, binding.symbol, needed).items():
            facts = _module_facts(binding.module, sources, resolved, visiting, symbol)
            if symbol in facts.raw_aliases:
                raw[alias] = facts.raw_aliases[symbol]
            if symbol in facts.nominal_aliases:
                nominal[alias] = facts.nominal_aliases[symbol]
    return _TypeFacts(raw, nominal)


def _requested_imports(local: str, symbol: str | None, needed: AbstractSet[str]) -> dict[str, str]:
    if symbol is not None:
        return {symbol: local} if local in needed else {}
    return {name.removeprefix(f"{local}."): name for name in needed if name.startswith(f"{local}.")}


def _needed_carrier_names(
    tree: ast.Module, imports: ImportIndex, *, include_annotations: bool, node_index: NodeIndex | None
) -> set[str]:
    expressions: list[ast.expr] = []
    for statement in tree.body:
        assignment = _alias_assignment(statement)
        if assignment is None:
            continue
        value = assignment.value
        if _is_new_type_call(value, imports) and len(value.args) >= _PAIR_ARITY:
            expressions.append(value.args[_SECOND_ARGUMENT])
        elif (alias_value := _type_alias_type_value(value, imports, assignment.target)) is not None:
            expressions.append(alias_value)
        elif not isinstance(value, ast.Call):
            expressions.append(value)
    if include_annotations:
        expressions.extend(_annotations(tree, node_index=node_index))
    names: set[str] = set()
    for expression in expressions:
        parsed = _stringized_annotation(expression) or expression
        names.update(ast.unparse(node) for node in walk_ast(parsed) if isinstance(node, (ast.Name, ast.Attribute)))
    return names


def _annotations(tree: ast.Module, *, node_index: NodeIndex | None = None) -> list[ast.expr]:
    return [
        node.annotation for node in nodes(tree, ast.arg, ast.AnnAssign, index=node_index) if node.annotation is not None
    ] + [
        node.returns
        for node in nodes(tree, ast.FunctionDef, ast.AsyncFunctionDef, index=node_index)
        if node.returns is not None and node.name.endswith(("_id", "_ids"))
    ]


def _can_expand(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, imports: ImportIndex, facts: _TypeFacts
) -> bool:
    if _qualifying_roles(_boundary_roles(node, imports, facts)):
        return False
    if any(role.carrier.raw and role.name.endswith(("_id", "_ids")) for role in _boundary_roles(node, imports, facts)):
        return True
    annotations = _boundary_annotations(node)
    carriers = [carrier for annotation in annotations if (carrier := _carrier(annotation, imports, facts)) is not None]
    if len(carriers) < len(annotations):
        return len(annotations) >= _MIN_SWAPPABLE_ROLES
    return any(
        carrier.raw and sum(other.shape == carrier.shape for other in carriers) >= _MIN_SWAPPABLE_ROLES
        for carrier in carriers
    )


def _boundary_annotations(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> list[ast.expr]:
    if isinstance(node, ast.ClassDef):
        annotations = [member.annotation for member in node.body if isinstance(member, ast.AnnAssign)]
    else:
        annotations = [argument.annotation for argument in _parameters(node) if argument.annotation is not None]
    return annotations


def _boundary_message(roles: Sequence[_IdRole], *, established: bool) -> str:
    names = list(dict.fromkeys(role.name for role in roles))
    if len(roles) == 1:
        return (
            f"{_quoted(names)} uses a raw carrier despite an established matching nominal identifier; "
            "reuse that domain type and propagate it through this boundary."
        )
    raw = {role.name for role in roles if role.carrier.raw}
    swappable = _quoted(name for name in names if name in raw)
    kind = "ID-shaped" if established else "domain"
    claim = (
        f"{swappable} uses a raw carrier"
        if len(raw) == 1
        else f"{swappable} are swappable {kind} roles with the same carrier"
    )
    if nominal := _quoted(name for name in names if name not in raw):
        claim += f" (a raw slot also accepts the nominal {nominal})"
    noun = "identifiers" if established else "types"
    return (
        f"{claim}; introduce or reuse `typing.NewType` or nominal value-object {noun} and propagate them "
        "through this boundary."
    )


def _quoted(names: Iterable[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def _lazy_scope_facts(
    cache_key: object,
    scope: NominalScope,
    override: tuple[Path, NominalSource] | None,
    sources: Mapping[str, NominalSource],
    resolved: dict[tuple[str, str | None], _TypeFacts],
) -> _ScopeFacts:
    nominal_sources: dict[str, NominalSource] = {}
    validated_candidates: list[_ValidatedRoleCandidate] = []
    string_candidates: dict[Path, _StringRoleCandidate] = {}
    for module, source, distribution in scope.iter_entries():
        effective = override[1] if override is not None and source.path == override[0] else source
        if not _is_excluded_or_test_like(effective.path):
            if effective.raw_contains_any(("NewType",)) and scope.get(module) is source:
                nominal_sources[module] = effective
            if _is_validated_role_candidate(effective):
                validated_candidates.append(_ValidatedRoleCandidate(module, effective, source))
        if (
            candidate := _build_string_role_candidate(effective, source, distribution.is_valid_declaration)
        ) is not None:
            string_candidates[effective.path] = candidate
    for module, source in nominal_sources.items():
        if _canonical_source(source):
            _module_facts(module, sources, resolved, (), None)
    return _ScopeFacts(
        cache_key,
        sources,
        (roles := _canonical_roles(nominal_sources, resolved)),
        _LazyValidatedRoles(tuple(validated_candidates), scope, roles),
        _LazyStringRoles(tuple(string_candidates.values())),
    )


def _is_validated_role_candidate(source: NominalSource) -> bool:
    return source.raw_contains_all(("Annotated", "pydantic")) and source.raw_contains_any(_VALIDATED_HINT_TOKENS)


def _build_string_role_candidate(
    effective: NominalSource,
    source: NominalSource,
    is_valid: Callable[[NominalSource], bool],
) -> _StringRoleCandidate | None:
    if (
        _is_excluded_path(effective.path)
        or is_test_path(effective.path)
        or is_test_support_path(effective.path)
        or not (effective.raw_contains_any(("Literal",)) or effective.raw_contains_all(("enum", "Enum")))
    ):
        return None
    return _StringRoleCandidate(effective, source, is_valid if effective is source else None)


def _is_excluded_or_test_like(path: Path) -> bool:
    return (
        _is_excluded_path(path)
        or is_test_path(path)
        or is_test_support_path(path)
        or not {"tests", "test", "fixtures", "fakes"}.isdisjoint(path.parts)
        or path.name.startswith("test_")
        or path.name.endswith("_test.py")
        or path.name == "conftest.py"
    )


def _scope_facts(
    sources: dict[str, NominalSource],
    declarations: Iterable[NominalSource],
    resolved: dict[tuple[str, str | None], _TypeFacts],
) -> _ScopeFacts:
    for module, source in sources.items():
        if _canonical_source(source):
            _module_facts(module, sources, resolved, (), None)
    return _ScopeFacts(
        sources,
        sources,
        (roles := _canonical_roles(sources, resolved)),
        _canonical_validated_roles_from_sources(sources.values(), roles),
        _LazyStringRoles(
            tuple(
                _StringRoleCandidate(source, source, None)
                for source in declarations
                if not _is_excluded_path(source.path)
                and not is_test_path(source.path)
                and not is_test_support_path(source.path)
            )
        ),
    )


def _canonical_source(source: NominalSource, *, symbol: str = "NewType") -> bool:
    if (
        _is_excluded_path(source.path)
        or not {"tests", "test", "fixtures", "fakes"}.isdisjoint(source.path.parts)
        or source.path.name.startswith("test_")
        or source.path.name.endswith("_test.py")
        or source.path.name == "conftest.py"
    ):
        return False
    text = source.text if source.text.isascii() else symbol_prefilter_source(source.text)
    return symbol in text and source.tree is not None


def _canonical_roles(
    sources: Mapping[str, NominalSource], resolved: Mapping[tuple[str, str | None], _TypeFacts]
) -> dict[str, str]:
    candidates: dict[str, list[str]] = {}
    for module, source in sources.items():
        if not _canonical_source(source) or source.tree is None:
            continue
        facts = resolved.get((module, None), _TypeFacts({}, {}))
        for statement in source.tree.body:
            assignment = _alias_assignment(statement)
            if assignment is None or not _is_new_type_call(assignment.value, source.imports):
                continue
            name = assignment.target
            value = assignment.value
            if (
                len(value.args) != _PAIR_ARITY
                or value.keywords
                or not isinstance(value.args[0], ast.Constant)
                or value.args[0].value != name
            ):
                continue
            if name not in facts.nominal_aliases:
                continue
            candidates.setdefault(_canonical_role_name(name), []).append(facts.nominal_aliases[name])
    return {name: shapes[0] for name, shapes in candidates.items() if len(shapes) == 1}


def _canonical_role_name(name: str) -> str:
    words = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", words).lower()


def _canonical_string_roles(sources: Iterable[NominalSource]) -> dict[str, tuple[StringDomain, ...]]:
    candidates: dict[str, list[StringDomain]] = {}
    for source in sources:
        if _is_excluded_path(source.path) or is_test_path(source.path) or is_test_support_path(source.path):
            continue
        for domain in source.closed_string_domains:
            role = _canonical_role_name(domain.name.lstrip("_"))
            if "_" in role.strip("_"):
                candidates.setdefault(role, []).append(domain)
    return {role: tuple(domains) for role, domains in candidates.items()}


def _canonical_validated_roles_from_sources(
    sources: Iterable[NominalSource], nominal_roles: Mapping[str, str]
) -> dict[str, _ValidatedDomain]:
    candidates: dict[str, list[_ValidatedDomain | None]] = {}
    for source in sources:
        for role, domain in _validated_declarations(source, nominal_roles):
            candidates.setdefault(role, []).append(domain)
    return {
        role: domain for role, options in candidates.items() if len(options) == 1 and (domain := options[0]) is not None
    }


def _validated_declarations(
    source: NominalSource, nominal_roles: Mapping[str, str]
) -> list[tuple[str, _ValidatedDomain | None]]:
    if not _has_validation_source(source) or source.tree is None:
        return []
    bindings = _binding_counts(source.tree, node_index=source.node_index)
    shadowed = _carrier_shadowed_names(source.tree, source.imports, node_index=source.node_index)
    declarations: list[tuple[str, _ValidatedDomain | None]] = []
    for statement in source.tree.body:
        assignment = _alias_assignment(statement)
        if assignment is None:
            continue
        name = assignment.target
        role = _canonical_role_name(name)
        if "_" not in role.strip("_") or role in nominal_roles:
            continue
        carrier = _validated_alias_carrier(assignment.value, source.imports, shadowed)
        if carrier is not None:
            domain = _ValidatedDomain(name, carrier) if bindings[name] == 1 else None
            declarations.append((role, domain))
    return declarations


def _has_validation_source(source: NominalSource) -> bool:
    text = symbol_prefilter_source(source.text)
    return (
        "Annotated" in text
        and "pydantic" in text
        and ("pattern" in text or any(validator in text for validator in _PYDANTIC_VALIDATORS))
        and _canonical_source(source, symbol="Annotated")
    )


def _validated_alias_carrier(value: ast.expr, imports: ImportIndex, shadowed: frozenset[str]) -> str | None:
    if (
        not isinstance(value, ast.Subscript)
        or not imports.resolves(value.value, sources=_TYPING_SOURCES, symbol="Annotated")
        or not isinstance(value.slice, ast.Tuple)
        or len(value.slice.elts) < _PAIR_ARITY
        or _expression_is_shadowed(value, shadowed)
    ):
        return None
    base, *metadata = value.slice.elts
    carrier = _primitive_carrier(base, imports)
    if carrier is None or carrier not in _VALIDATED_CARRIERS:
        return None
    if any(
        isinstance(item, ast.Call)
        and imports.resolved_symbol(item.func, sources=_FASTAPI_PARAMETER_SOURCES) in _FASTAPI_PARAMETERS
        for item in metadata
    ):
        return None
    return carrier if any(_validating_metadata(item, imports) for item in metadata) else None


def _validating_metadata(item: ast.expr, imports: ImportIndex) -> bool:
    if not isinstance(item, ast.Call):
        return False
    symbol = imports.resolved_symbol(item.func, sources=_PYDANTIC_VALIDATOR_SOURCES)
    return symbol in _PYDANTIC_VALIDATORS or (
        symbol == "Field" and any(keyword.arg == "pattern" and not _is_none(keyword.value) for keyword in item.keywords)
    )


def _pattern_identifier(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
    role: _IdRole,
    context: PythonFileContext,
) -> bool:
    if not isinstance(node, ast.ClassDef) or role.carrier.shape != "str":
        return False
    origins = AnnotationOrigins(context)
    if not any(
        origins.qualified(base, base) in {"pydantic.BaseModel", "pydantic.main.BaseModel"} for base in node.bases
    ):
        return False
    return any(
        isinstance(field, ast.AnnAssign)
        and isinstance(field.target, ast.Name)
        and field.target.id == role.name
        and isinstance(field.value, ast.Call)
        and origins.qualified(field.value.func, field.value) in {"pydantic.Field", "pydantic.fields.Field"}
        and any(
            keyword.arg == "pattern"
            and isinstance(keyword.value, ast.Constant)
            and isinstance(keyword.value.value, str)
            and bool(keyword.value.value)
            for keyword in field.value.keywords
        )
        for field in node.body
    )
