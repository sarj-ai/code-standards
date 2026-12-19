from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed local build commands generate the committed catalog.
import tempfile
import threading
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, ClassVar, Final, Protocol, TypeGuard

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    RootModel,
    StrictStr,
    StringConstraints,
    ValidationError,
)

from sarj_standards.libs.json_boundary import parse_json, parse_unique_json
from sarj_standards.libs.repository import rule_inventory_artifact
from sarj_standards.libs.rules import (
    AutofixPolicy,
    DefaultLevel,
    DocumentedRule,
    ExpectedOutcome,
    Language,
    MessageId,
    RuleCatalogDocument,
    RuleCategory,
    RuleEngine,
    RuleExample,
    RuleId,
    RuleSelector,
    RuleSpec,
    relative_path,
)
from sarj_standards.libs.rules.capabilities import TypeScriptRuleSpec
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping
from sarj_standards.schemas import RULE_CATALOG


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from pydantic import JsonValue


_CATALOG_PATH: Final = Path("packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json")
_TYPESCRIPT_PACKAGE: Final = Path("packages/typescript")
_NODE_PROJECTION: Final = (
    "import {publicDocumentation,rules} from './dist/catalog.js';"
    "process.stdout.write(JSON.stringify(publicDocumentation(rules)));"
)
_TYPESCRIPT_FIELDS: Final = frozenset(
    {
        "aliases",
        "autofix",
        "category",
        "code",
        "defaultLevel",
        "engine",
        "examples",
        "filePatterns",
        "languages",
        "limitations",
        "messageIds",
        "optionsSchema",
        "rationale",
        "references",
        "remediation",
        "ruleId",
        "since",
        "summary",
    }
)
_TYPESCRIPT_EXAMPLE_FIELDS: Final = frozenset(
    {"expectedCount", "files", "fixedFiles", "focusPath", "id", "outcome", "scenarioId", "title"}
)
_TYPESCRIPT_CAPABILITY_FIELDS: Final = frozenset({"requiresTypeInformation", "runtimeImports"})
_TYPESCRIPT_EXAMPLE_OPTIONAL_FIELDS: Final = frozenset({"ruleOptions", "installedDependencies"})
_TYPESCRIPT_FILE_FIELDS: Final = frozenset({"path", "source"})
_NPM_MODULE: Final = re.compile(r"(?:@[a-z0-9._-]+/[a-z0-9._-]+|[a-z0-9][a-z0-9._-]*)")
_EXACT_VERSION: Final = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
_MAX_NPM_NAME_LENGTH: Final = 214
_PROCESS_TIMEOUT: Final = timedelta(seconds=120)


class _RuntimeImports(RootModel[list[Annotated[str, StringConstraints(pattern=r"\S")]]]):
    model_config = ConfigDict(strict=True)


class _TypeScriptStringLists(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    languages: tuple[StrictStr, ...]
    aliases: tuple[StrictStr, ...]
    limitations: tuple[StrictStr, ...]
    file_patterns: tuple[StrictStr, ...] = Field(alias="filePatterns")
    message_ids: tuple[StrictStr, ...] = Field(alias="messageIds")
    references: tuple[StrictStr, ...]


@dataclass(frozen=True, slots=True)
class CatalogSyncResult:
    status: int
    message: str


@dataclass(frozen=True, slots=True)
class SelectorIndex:
    canonical: frozenset[str]
    canonical_by_selector: Mapping[str, str]
    aliases_by_canonical: Mapping[str, tuple[str, ...]]

    def resolve(self, selector: str) -> str:
        return self.canonical_by_selector.get(selector, selector)

    def equivalents(self, selector: str) -> tuple[str, ...]:
        canonical = self.resolve(selector)
        return (canonical, *self.aliases_by_canonical.get(canonical, ()))


@dataclass(frozen=True, slots=True)
class _SelectorMetadata:
    key: str
    engine: str
    aliases: tuple[str, ...]


def load(path: Path = RULE_CATALOG) -> dict[str, JsonValue]:
    try:
        payload = parse_unique_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        msg = f"cannot load shipped rule catalog {path}: {exc}"
        raise ValueError(msg) from exc
    if (
        not isinstance(payload, dict)
        or type(payload.get("schemaVersion")) is not int
        or payload.get("schemaVersion") != 1
        or not isinstance(payload.get("rules"), list)
    ):
        msg = "shipped rule catalog must contain schemaVersion 1 and a rules array"
        raise ValueError(msg)
    return payload


def _catalog_rules(value: JsonValue) -> list[JsonValue]:
    if isinstance(value, list):
        return value
    msg = "shipped rule catalog must contain a rules array"
    raise ValueError(msg)


_CATALOG_INDEX_CACHE_NAME: Final = "rule-catalog-index-v1.json"
_CATALOG_INDEX_CACHE_SCHEMA: Final = 1


@dataclass(frozen=True, slots=True)
class _CatalogStatKey:
    path: str
    device: int
    inode: int
    size: NonNegativeInt
    modified_ns: int

    def as_dict(self) -> dict[str, str | int]:
        return {
            "path": self.path,
            "device": self.device,
            "inode": self.inode,
            "size": self.size,
            "modifiedNs": self.modified_ns,
        }


@dataclass(frozen=True, slots=True)
class _CatalogDerivedCache:
    warnings: frozenset[RuleSelector]
    index: SelectorIndex


_DERIVED_CACHE_LOCK: Final = threading.Lock()
_WARNING_CACHE: Final[dict[_CatalogStatKey, frozenset[RuleSelector]]] = {}
_SELECTOR_INDEX_CACHE: Final[dict[_CatalogStatKey, SelectorIndex]] = {}


def _catalog_stat_key(path: Path) -> _CatalogStatKey | None:
    try:
        resolved = path.resolve(strict=True)
        status = resolved.stat()
    except OSError:
        return None
    if status.st_ino == 0:
        return None
    return _CatalogStatKey(
        path=str(resolved),
        device=status.st_dev,
        inode=status.st_ino,
        size=status.st_size,
        modified_ns=status.st_mtime_ns,
    )


def _is_shipped_catalog(stat_key: _CatalogStatKey) -> bool:
    try:
        return stat_key.path == str(RULE_CATALOG.resolve(strict=True))
    except OSError:
        return False


def _disk_cache_path() -> Path | None:
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()  # ruff: ignore[banned-api] -- honor standard user cache location for derived read-only catalog index.
    if xdg:
        return Path(xdg) / "sarj-standards" / _CATALOG_INDEX_CACHE_NAME
    try:
        return Path.home() / ".cache" / "sarj-standards" / _CATALOG_INDEX_CACHE_NAME
    except RuntimeError:
        return None


def _read_disk_cache(stat_key: _CatalogStatKey) -> _CatalogDerivedCache | None:
    if (cache_path := _disk_cache_path()) is None:
        return None
    try:
        payload = parse_json(cache_path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not _is_object(payload) or payload.get("schemaVersion") != _CATALOG_INDEX_CACHE_SCHEMA:
        return None
    if payload.get("stat") != stat_key.as_dict():
        return None
    warnings = _parse_cached_warnings(payload.get("warningSelectors"))
    aliases = _parse_cached_aliases(payload.get("aliasesByCanonical"))
    if warnings is None or aliases is None:
        return None
    return _CatalogDerivedCache(warnings=warnings, index=_build_selector_index(aliases))


def _parse_cached_warnings(raw_warnings: object) -> frozenset[RuleSelector] | None:
    if not _is_array(raw_warnings):
        return None
    parsed: list[RuleSelector] = []
    for item in raw_warnings:
        if not isinstance(item, str):
            return None
        try:
            parsed.append(RuleSelector.parse(item))
        except ValueError:
            return None
    return frozenset(parsed)


def _parse_cached_aliases(raw_aliases: object) -> dict[str, tuple[str, ...]] | None:
    if not _is_object(raw_aliases):
        return None
    aliases_by_canonical: dict[str, tuple[str, ...]] = {}
    for key, raw_list in raw_aliases.items():
        if not _is_array(raw_list) or not all(isinstance(entry, str) for entry in raw_list):
            return None
        aliases_by_canonical[key] = tuple(entry for entry in raw_list if isinstance(entry, str))
    return aliases_by_canonical


def _build_selector_index(aliases_by_canonical: dict[str, tuple[str, ...]]) -> SelectorIndex:
    canonical_by_selector: dict[str, str] = {}
    for key, historical in aliases_by_canonical.items():
        for selector in (key, *historical):
            canonical_by_selector[selector] = key
    return SelectorIndex(
        frozenset(aliases_by_canonical),
        MappingProxyType(canonical_by_selector),
        MappingProxyType(aliases_by_canonical),
    )


def _write_disk_cache(stat_key: _CatalogStatKey, derived: _CatalogDerivedCache) -> None:
    if (cache_path := _disk_cache_path()) is None:
        return
    document = {
        "schemaVersion": _CATALOG_INDEX_CACHE_SCHEMA,
        "stat": stat_key.as_dict(),
        "warningSelectors": sorted(str(selector) for selector in derived.warnings),
        "aliasesByCanonical": {
            key: list(aliases) for key, aliases in sorted(derived.index.aliases_by_canonical.items())
        },
    }
    serialized = json.dumps(document, separators=(",", ":"))
    tmp_path: Path | None = None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            prefix=".rule-catalog-index-",
            suffix=".tmp",
            dir=cache_path.parent,
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(serialized)
        tmp_path.replace(cache_path)
    except OSError:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _warnings_from_rules(rules: Sequence[JsonValue]) -> frozenset[RuleSelector]:
    return frozenset(
        RuleSelector.parse(_value_from_dict(value, "key"))
        for value in rules
        if isinstance(value, dict) and value.get("defaultLevel") == DefaultLevel.WARNING.value
    )


def _selector_index_from_rules(rules: Sequence[JsonValue]) -> SelectorIndex:
    canonical_by_selector: dict[str, str] = {}
    aliases_by_canonical: dict[str, tuple[str, ...]] = {}
    for value in rules:
        metadata = _selector_metadata(value)
        key = metadata.key
        engine = metadata.engine
        raw_aliases = metadata.aliases
        historical = _historical_selectors(key, engine, raw_aliases)
        if key in aliases_by_canonical:
            msg = f"shipped rule catalog repeats canonical selector {key!r}"
            raise ValueError(msg)
        if key in historical:
            msg = f"shipped rule catalog rule {key!r} aliases its canonical selector"
            raise ValueError(msg)
        for selector in (key, *historical):
            if canonical_by_selector.setdefault(selector, key) != key:
                msg = f"shipped rule catalog selector {selector!r} is ambiguous"
                raise ValueError(msg)
        aliases_by_canonical[key] = historical
    canonical = frozenset(aliases_by_canonical)
    return SelectorIndex(
        canonical,
        MappingProxyType(canonical_by_selector),
        MappingProxyType(aliases_by_canonical),
    )


def warning_selectors(path: Path = RULE_CATALOG) -> frozenset[RuleSelector]:
    stat_key = _catalog_stat_key(path)
    if stat_key is not None:
        with _DERIVED_CACHE_LOCK:
            cached = _WARNING_CACHE.get(stat_key)
        if cached is not None:
            return cached
        if _is_shipped_catalog(stat_key) and (disk := _read_disk_cache(stat_key)) is not None:
            with _DERIVED_CACHE_LOCK:
                _WARNING_CACHE[stat_key] = disk.warnings
                _SELECTOR_INDEX_CACHE[stat_key] = disk.index
            return disk.warnings
    rules = _catalog_rules(load(path)["rules"])
    warnings = _warnings_from_rules(rules)
    if stat_key is not None:
        with _DERIVED_CACHE_LOCK:
            _WARNING_CACHE[stat_key] = warnings
        if _is_shipped_catalog(stat_key):
            index = _selector_index_from_rules(rules)
            with _DERIVED_CACHE_LOCK:
                _SELECTOR_INDEX_CACHE[stat_key] = index
            _write_disk_cache(stat_key, _CatalogDerivedCache(warnings=warnings, index=index))
    return warnings


def selector_index(path: Path = RULE_CATALOG) -> SelectorIndex:
    stat_key = _catalog_stat_key(path)
    if stat_key is not None:
        with _DERIVED_CACHE_LOCK:
            cached = _SELECTOR_INDEX_CACHE.get(stat_key)
        if cached is not None:
            return cached
        if _is_shipped_catalog(stat_key) and (disk := _read_disk_cache(stat_key)) is not None:
            with _DERIVED_CACHE_LOCK:
                _WARNING_CACHE[stat_key] = disk.warnings
                _SELECTOR_INDEX_CACHE[stat_key] = disk.index
            return disk.index
    rules = _catalog_rules(load(path).get("rules"))
    index = _selector_index_from_rules(rules)
    if stat_key is not None:
        with _DERIVED_CACHE_LOCK:
            _SELECTOR_INDEX_CACHE[stat_key] = index
        if _is_shipped_catalog(stat_key):
            warnings = _warnings_from_rules(rules)
            with _DERIVED_CACHE_LOCK:
                _WARNING_CACHE[stat_key] = warnings
            _write_disk_cache(stat_key, _CatalogDerivedCache(warnings=warnings, index=index))
    return index


def _historical_selectors(key: str, engine: str, raw_aliases: tuple[str, ...]) -> tuple[str, ...]:
    historical = tuple(
        selector
        for alias in raw_aliases
        for selector in (
            f"{engine}:{alias}",
            *((f"oxlint:@sarj/{alias}",) if engine == RuleEngine.OXLINT and not alias.startswith("@") else ()),
        )
    )
    if len(historical) != len(set(historical)):
        msg = f"shipped rule catalog rule {key!r} has ambiguous aliases"
        raise ValueError(msg)
    return historical


def _selector_metadata(value: object) -> _SelectorMetadata:
    if not _is_object(value):
        msg = "shipped rule catalog rule must be an object"
        raise ValueError(msg)
    key = value.get("key")
    engine = value.get("engine")
    aliases = value.get("aliases")
    if not isinstance(key, str) or not isinstance(engine, str) or not _is_array(aliases):
        msg = "shipped rule catalog rule has invalid selector metadata"
        raise ValueError(msg)
    if key.count(":") != 1 or not key.startswith(f"{engine}:") or not key.removeprefix(f"{engine}:"):
        msg = "shipped rule catalog rule has invalid selector metadata"
        raise ValueError(msg)
    if any(not isinstance(alias, str) or not alias or ":" in alias for alias in aliases):
        msg = "shipped rule catalog rule has invalid selector metadata"
        raise ValueError(msg)
    raw_aliases = tuple(alias for alias in aliases if isinstance(alias, str))
    if len(raw_aliases) != len(set(raw_aliases)):
        msg = f"shipped rule catalog rule {key!r} repeats an alias"
        raise ValueError(msg)
    return _SelectorMetadata(key=key, engine=engine, aliases=raw_aliases)


class _StringEnum(Protocol):
    @property
    def value(self) -> str: ...


class _NativeExample(Protocol):
    @property
    def title(self) -> str: ...

    @property
    def outcome(self) -> _StringEnum: ...

    @property
    def files(self) -> Mapping[str, str]: ...

    @property
    def fixed_files(self) -> Mapping[str, str]: ...

    @property
    def focus_path(self) -> str: ...

    @property
    def expected_count(self) -> int: ...

    @property
    def public(self) -> bool: ...

    @property
    def scenario(self) -> str: ...


class _NativeSpec(Protocol):
    @property
    def rule_id(self) -> str: ...

    @property
    def code(self) -> str: ...

    @property
    def summary(self) -> str: ...

    @property
    def rationale(self) -> str: ...

    @property
    def remediation(self) -> str: ...

    @property
    def category(self) -> _StringEnum: ...

    @property
    def default_level(self) -> _StringEnum: ...

    @property
    def autofix(self) -> _StringEnum: ...

    @property
    def aliases(self) -> tuple[str, ...]: ...

    @property
    def limitations(self) -> tuple[str, ...]: ...

    @property
    def examples(self) -> Mapping[str, _NativeExample]: ...


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return is_object_mapping(value) and all(isinstance(key, str) for key in value)


def _is_array(value: object) -> TypeGuard[list[object]]:
    return is_object_list(value)


def native_spec(native: _NativeSpec, *, engine: RuleEngine, languages: frozenset[Language]) -> RuleSpec:
    return RuleSpec(
        engine=engine,
        rule_id=RuleId(native.rule_id),
        code=native.code,
        summary=native.summary,
        rationale=native.rationale,
        remediation=native.remediation,
        category=RuleCategory(native.category.value),
        default_level=DefaultLevel(native.default_level.value),
        languages=languages,
        autofix=AutofixPolicy(native.autofix.value),
        aliases=native.aliases,
        limitations=native.limitations,
        examples={example_id: _example(item) for example_id, item in native.examples.items()},
    )


def _example(native: _NativeExample) -> RuleExample:
    return RuleExample(
        title=native.title,
        outcome=ExpectedOutcome(native.outcome.value),
        files=native.files,
        fixed_files=native.fixed_files,
        focus_path=native.focus_path,
        expected_count=native.expected_count,
        public=native.public,
        scenario=native.scenario,
    )


def parse_typescript_projection(payload: object) -> tuple[RuleSpec, ...]:
    if not _is_array(payload):
        msg = "TypeScript public metadata projection must be an array"
        raise TypeError(msg)
    return tuple(_typescript_spec(item) for item in payload)


def _typescript_spec(value: object) -> RuleSpec:
    if not _is_object(value):
        msg = "TypeScript public metadata entry must be an object"
        raise TypeError(msg)
    if not _TYPESCRIPT_FIELDS.issubset(value) or frozenset(value) - _TYPESCRIPT_FIELDS - _TYPESCRIPT_CAPABILITY_FIELDS:
        msg = "TypeScript public metadata entry has unexpected or missing fields"
        raise ValueError(msg)
    if value["engine"] != RuleEngine.OXLINT.value or value["code"] is not None:
        msg = "TypeScript public metadata has invalid engine or code"
        raise ValueError(msg)
    examples = value.get("examples")
    if not _is_array(examples):
        msg = "TypeScript public metadata examples must be an array"
        raise TypeError(msg)
    options = value.get("optionsSchema")
    if options is not None and not _is_object(options):
        msg = "TypeScript public metadata optionsSchema must be an object or null"
        raise TypeError(msg)
    since = value.get("since")
    if since is not None and not isinstance(since, str):
        msg = "TypeScript public metadata since must be a string or null"
        raise TypeError(msg)
    requires_info = value.get("requiresTypeInformation")
    if requires_info is not None and not isinstance(requires_info, bool):
        msg = "TypeScript type-information requirement must be a bool or null"
        raise TypeError(msg)
    lists = _string_lists(value)
    return TypeScriptRuleSpec(
        engine=RuleEngine.OXLINT,
        rule_id=RuleId(_value_from_dict(value, "ruleId")),
        code=None,
        summary=_value_from_dict(value, "summary"),
        rationale=_value_from_dict(value, "rationale"),
        remediation=_value_from_dict(value, "remediation"),
        category=RuleCategory(_value_from_dict(value, "category")),
        default_level=DefaultLevel(_value_from_dict(value, "defaultLevel")),
        languages=frozenset(Language(item) for item in lists.languages),
        autofix=AutofixPolicy(_value_from_dict(value, "autofix")),
        aliases=lists.aliases,
        limitations=lists.limitations,
        file_patterns=lists.file_patterns,
        message_ids=tuple(MessageId(item) for item in lists.message_ids),
        options_schema=None if options is None else json.dumps(options, separators=(",", ":"), sort_keys=True),
        references=lists.references,
        since=since,
        requires_type_information=requires_info,
        runtime_imports=frozenset(_RuntimeImports.model_validate(value.get("runtimeImports", [])).root),
        examples=_unique({_value_from_dict(_object(item), "id"): _typescript_example(item)} for item in examples),
    )


def _value_from_dict(value: Mapping[str, object], name: str) -> str:
    item = value.get(name)
    if not isinstance(item, str) or not item:
        msg = f"TypeScript public metadata has invalid {name}"
        raise ValueError(msg)
    return item


def _string_lists(value: Mapping[str, object]) -> _TypeScriptStringLists:
    try:
        return _TypeScriptStringLists.model_validate(value)
    except ValidationError as exc:
        msg = f"TypeScript public metadata has invalid {exc.errors()[0]['loc'][0]}"
        raise ValueError(msg) from exc


def _object(value: object) -> dict[str, object]:
    if not _is_object(value):
        msg = "TypeScript public example must be an object"
        raise TypeError(msg)
    return value


def _unique[T](entries: Iterable[Mapping[str, T]]) -> dict[str, T]:
    items: dict[str, T] = {}
    for entry in entries:
        if repeated := entry.keys() & items.keys():
            msg = f"TypeScript public metadata repeats {', '.join(sorted(repeated))}"
            raise ValueError(msg)
        items.update(entry)
    return items


def _typescript_example(item: object) -> RuleExample:
    value = _object(item)
    if not _TYPESCRIPT_EXAMPLE_FIELDS.issubset(value) or not frozenset(value).issubset(
        _TYPESCRIPT_EXAMPLE_FIELDS | _TYPESCRIPT_EXAMPLE_OPTIONAL_FIELDS
    ):
        msg = "TypeScript public example has unexpected or missing fields"
        raise ValueError(msg)
    files = value.get("files")
    fixed_files = value.get("fixedFiles")
    if not _is_array(files) or not _is_array(fixed_files):
        msg = "TypeScript public example files must be arrays"
        raise TypeError(msg)
    rule_options = value.get("ruleOptions", [])
    dependencies = value.get("installedDependencies", [])
    if not _is_array(rule_options) or not _is_array(dependencies):
        msg = "TypeScript example options and dependencies must be arrays"
        raise TypeError(msg)
    focus_path = _value_from_dict(value, "focusPath")
    expected_count = value.get("expectedCount")
    if type(expected_count) is not int:
        msg = "TypeScript public example expectedCount must be an integer"
        raise TypeError(msg)
    return RuleExample(
        title=_value_from_dict(value, "title"),
        outcome=ExpectedOutcome(_value_from_dict(value, "outcome")),
        files=_unique(_typescript_file(item) for item in files),
        fixed_files=_unique(_typescript_file(item) for item in fixed_files),
        focus_path=focus_path,
        expected_count=expected_count,
        public=True,
        scenario=_value_from_dict(value, "scenarioId"),
        rule_options_json=json.dumps(rule_options, sort_keys=True, separators=(",", ":"))
        if "ruleOptions" in value
        else None,
        installed_dependencies=_unique(_typescript_dependency(item) for item in dependencies),
    )


def _typescript_dependency(value: object) -> dict[str, str]:
    if not _is_object(value) or frozenset(value) != frozenset({"module", "version"}):
        msg = "TypeScript example dependency must have exactly module and version"
        raise ValueError(msg)
    module = _value_from_dict(value, "module")
    version = _value_from_dict(value, "version")
    if (
        not _NPM_MODULE.fullmatch(module)
        or len(module) > _MAX_NPM_NAME_LENGTH
        or any(part in {".", ".."} for part in module.split("/"))
    ):
        msg = "example dependency must name a registry package"
        raise ValueError(msg)
    if not _EXACT_VERSION.fullmatch(version):
        msg = "example dependency must require an exact installed version"
        raise ValueError(msg)
    return {module: version}


def _typescript_file(value: object) -> dict[str, str]:
    if not _is_object(value):
        msg = "TypeScript public example file must be an object"
        raise TypeError(msg)
    if frozenset(value) != _TYPESCRIPT_FILE_FIELDS:
        msg = "TypeScript public example file has unexpected or missing fields"
        raise ValueError(msg)
    return {str(relative_path(_value_from_dict(value, "path"))): _value_from_dict(value, "source")}


def build(
    root: Path,
    *,
    typescript: tuple[RuleSpec, ...] | None = None,
    levels: Mapping[str, DefaultLevel] | None = None,
) -> RuleCatalogDocument:
    from sarj_standards.libs.linting import textlint  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.linting only when this selected operation executes.

    resolved = root.resolve()
    raw_rules = rule_inventory_artifact.build(resolved)["rules"]
    if not _is_array(raw_rules):
        msg = "rule inventory rules must be an array"
        raise TypeError(msg)
    locations: dict[tuple[str, str], tuple[PurePosixPath, PurePosixPath]] = {}
    for value in raw_rules:
        if not _is_object(value):
            msg = "rule inventory entry must be an object"
            raise TypeError(msg)
        family = _value_from_dict(value, "family")
        rule_id = _value_from_dict(value, "id")
        locations[family, rule_id] = (
            PurePosixPath(_value_from_dict(value, "source")),
            PurePosixPath(_value_from_dict(value, "test")),
        )

    specs = (
        *_python_specs(),
        *_sql_specs(),
        *_iac_specs(),
        *(meta.native_spec(rule_id) for rule_id, meta in textlint.REGISTRY.items()),
        *(_typescript_specs(resolved) if typescript is None else typescript),
    )
    engine_family = {
        RuleEngine.OXLINT: "typescript",
        RuleEngine.IAC: "iac",
        RuleEngine.PYTHON: "python",
        RuleEngine.SQL: "sql",
        RuleEngine.TEXT: "text",
    }
    documented: list[DocumentedRule] = []
    for authored in specs:
        spec = (
            replace(authored, default_level=levels[authored.key])
            if levels is not None and authored.key in levels
            else authored
        )
        family = engine_family[spec.engine]
        try:
            source, test = locations.pop((family, spec.rule_id))
        except KeyError as exc:
            msg = f"{spec.key} is documented but absent from the live inventory"
            raise ValueError(msg) from exc
        documented.append(
            DocumentedRule(
                spec=spec,
                source=source,
                test=test,
            )
        )
    if locations:
        missing = ", ".join(f"{family}:{rule_id}" for family, rule_id in sorted(locations))
        msg = f"live rules missing source-owned documentation: {missing}"
        raise ValueError(msg)
    return RuleCatalogDocument.from_rules(documented)


def _python_specs() -> tuple[RuleSpec, ...]:
    from sarj_python_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- load sarj_python_lint.rules only when this selected operation executes.

    specs: list[RuleSpec] = []
    for rule_id, rule in REGISTRY.items():
        native = rule.native_spec()
        if native is None:
            msg = f"python:{rule_id} is missing source-owned documentation"
            raise ValueError(msg)
        specs.append(native_spec(native, engine=RuleEngine.PYTHON, languages=frozenset({Language.PYTHON})))
    return tuple(specs)


def _sql_specs() -> tuple[RuleSpec, ...]:
    from sarj_sql_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- load sarj_sql_lint.rules only when this selected operation executes.

    specs: list[RuleSpec] = []
    for rule_id, rule in REGISTRY.items():
        native = rule.native_spec()
        if native is None:
            msg = f"sql:{rule_id} is missing source-owned documentation"
            raise ValueError(msg)
        specs.append(native_spec(native, engine=RuleEngine.SQL, languages=frozenset({Language.SQL})))
    return tuple(specs)


def _iac_specs() -> tuple[RuleSpec, ...]:
    from sarj_iac_lint.rules import REGISTRY  # ruff: ignore[import-outside-top-level] -- load sarj_iac_lint.rules only when this selected operation executes.

    specs: list[RuleSpec] = []
    for rule_id, rule in REGISTRY.items():
        native = rule.native_spec()
        if native is None:
            msg = f"iac:{rule_id} is missing source-owned documentation"
            raise ValueError(msg)
        specs.append(native_spec(native, engine=RuleEngine.IAC, languages=frozenset({Language.IAC})))
    return tuple(specs)


def build_typescript(root: Path) -> None:
    package = root / _TYPESCRIPT_PACKAGE
    npm = shutil.which("npm")
    if npm is None:
        msg = "cannot build the TypeScript rules: npm is not installed"
        raise RuntimeError(msg)
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- resolved executable and fixed argv.
        (npm, "run", "build", "--silent"),
        cwd=package,
        check=True,
        timeout=_PROCESS_TIMEOUT.total_seconds(),
    )


def _typescript_specs(root: Path) -> tuple[RuleSpec, ...]:
    return typescript_specs(root)


def typescript_specs(root: Path, *, already_built: bool = False) -> tuple[RuleSpec, ...]:
    if not already_built:
        build_typescript(root)
    node = shutil.which("node")
    if node is None:
        msg = "cannot generate the TypeScript rule catalog: node is not installed"
        raise RuntimeError(msg)
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- resolved executable and fixed projection.
        (node, "--input-type=module", "--eval", _NODE_PROJECTION),
        cwd=root / _TYPESCRIPT_PACKAGE,
        check=True,
        capture_output=True,
        text=True,
        timeout=_PROCESS_TIMEOUT.total_seconds(),
    )
    payload: object = parse_unique_json(completed.stdout)
    return parse_typescript_projection(payload)


def render(
    root: Path, *, typescript: tuple[RuleSpec, ...] | None = None, levels: Mapping[str, DefaultLevel] | None = None
) -> str:
    catalog = (
        build(root) if typescript is None and levels is None else build(root, typescript=typescript, levels=levels)
    )
    return json.dumps(catalog.as_public_dict(), ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"


def sync(
    root: Path,
    *,
    check: bool,
    typescript: tuple[RuleSpec, ...] | None = None,
    levels: Mapping[str, DefaultLevel] | None = None,
    writer: Callable[[Path, str], None] | None = None,
) -> CatalogSyncResult:
    from sarj_standards.libs.adoption import transaction  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    resolved = root.resolve()
    destination = resolved / _CATALOG_PATH
    expected = (
        render(resolved)
        if typescript is None and levels is None
        else render(resolved, typescript=typescript, levels=levels)
    )
    current = destination.read_text(encoding="utf-8") if destination.is_file() else ""
    if current == expected:
        return CatalogSyncResult(0, "ok: rule-catalog.v1.json matches source-owned metadata")
    if check:
        return CatalogSyncResult(1, "drift: rule-catalog.v1.json differs; run `code-standards maintain catalog sync`")
    if writer is None:
        transaction.atomic_write_text(resolved, destination, expected)
    else:
        writer(destination, expected)
    return CatalogSyncResult(0, "updated: rule-catalog.v1.json")
