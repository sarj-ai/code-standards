from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from operator import itemgetter
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, ClassVar, Final, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, ValidationError

from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.release.process import (
    ProcessBinaryRunner,
    ProcessFailureError,
    ProcessInputRunner,
    ProcessRunner,
    run_binary_process,
    run_input_process,
    run_process,
)
from sarj_standards.libs.repository.immutable_git import ImmutableGit, git_argv
from sarj_standards.libs.repository.rule_dependencies import DependencyCache, ModuleFingerprint, RuleDependencies
from sarj_standards.libs.rules import DefaultLevel, RuleEngine, oxlint_ids


if TYPE_CHECKING:
    from pathlib import Path


SCHEMA_VERSION: Final = 1
_INVENTORY_PATH: Final = "packages/standards/src/sarj_standards/configs/rule-inventory.v1.json"
_CATALOG_PATH: Final = "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json"
_ENGINE_BY_FAMILY: Final = MappingProxyType(
    {
        "typescript": RuleEngine.OXLINT.value,
        "iac": "iac",
        "python": "python",
        "sql": "sql",
        "text": "text",
    }
)
_RELEASE_TARGET_BY_ENGINE: Final = MappingProxyType(
    {
        RuleEngine.OXLINT.value: "typescript",
        "iac": "iac",
        "python": "python",
        "sql": "sql",
        "text": "standards",
    }
)
_POLICY_FIELDS: Final = frozenset({"defaultLevel", "optionsSchema"})
_INVENTORY_ENTRY_FIELDS: Final = frozenset({"code", "family", "id", "source", "test"})
_GIT_SHA_LENGTH: Final = 40
_GITHUB_ANNOTATION_LIMIT: Final = 10

_ERROR_FIRST_APPROVALS: Final = frozenset(
    {
        "python:no-excessive-cognitive-complexity",
        "oxlint:no-excessive-cognitive-complexity",
        "oxlint:no-known-value-widening",
        "oxlint:no-broad-return-type",
        "oxlint:prefer-typed-reflection",
        "oxlint:no-conditional-empty-object-spread",
        "oxlint:no-reduce-accumulator-copy",
        "oxlint:no-redundant-cn-wrapper",
        "iac:no-managed-service-account-key",
        "iac:no-project-basic-privilege",
        "iac:no-hardcoded-deployment-location",
        "iac:no-unused-module-outputs",
        "text:cloudbuild-contract",
        "text:no-shell-comments",
        "python:no-interpreter-source-arguments",
        "python:prefer-typed-cli",
        "python:no-blanket-suppression",
        "sql:no-analytical-queries-in-transactional-db",
        "sql:new-table-inline-constraints",
        "sql:combine-alter-table",
        "sql:no-noop-migration-down",
        "sql:no-migration-comments",
        "python:no-async-client-in-constructor",
        "python:service-singleton-delegates-to-bulk",
        "python:no-dynamic-builtins",
        "python:no-shared-mutable-default",
        "python:no-sys-path-mutation",
        "python:no-nonlocal-statement",
        "python:no-app-import-per-test-case",
    }
)


type _RuleField = Annotated[str, StringConstraints(min_length=1, strict=True)]


class _RuleFields(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")


class _InventoryEntry(_RuleFields):
    family: _RuleField
    id: _RuleField
    code: _RuleField
    source: _RuleField
    test: _RuleField


class _CatalogIdentity(_RuleFields):
    key: _RuleField
    engine: _RuleField
    id: _RuleField


class _CatalogLevel(_RuleFields):
    default_level: _RuleField = Field(alias="defaultLevel")


class _CatalogBehavior(_RuleFields):
    file_patterns: JsonValue = Field(default=None, alias="filePatterns")
    languages: JsonValue = Field(default=None, alias="languages")
    message_ids: JsonValue = Field(default=None, alias="messageIds")
    status: JsonValue = Field(default=None, alias="status")
    options_schema: JsonValue = Field(default=None, alias="optionsSchema")


class RuleDescriptorV1(TypedDict):
    key: str
    engine: str
    family: str
    id: str
    code: str | None
    defaultLevel: DefaultLevel
    releaseTarget: str
    source: str
    test: str


type RuleLevel = Literal["error", "warning"]


class _RuleChangeIdentity(TypedDict):
    key: str
    releaseTarget: str


class AddedRuleV1(_RuleChangeIdentity):
    kind: Literal["added"]
    before: None
    after: RuleDescriptorV1


class RemovedRuleV1(_RuleChangeIdentity):
    kind: Literal["removed"]
    before: RuleDescriptorV1
    after: None


class ModifiedRuleV1(_RuleChangeIdentity):
    kind: Literal["implementation-changed", "policy-changed"]
    before: RuleDescriptorV1
    after: RuleDescriptorV1


type RuleChangeV1 = AddedRuleV1 | RemovedRuleV1 | ModifiedRuleV1


class RuleChangeSetV1(TypedDict):
    schemaVersion: int
    beforeSha: str
    afterSha: str
    changedSelectors: list[str]
    changeSetDigest: str
    changes: list[RuleChangeV1]


type ErrorLevelImpactReason = Literal[
    "promoted-to-error",
    "error-options-changed",
    "error-implementation-changed",
]


@dataclass(frozen=True, slots=True)
class ErrorLevelRuleImpact:
    key: str
    code: str | None
    source: str
    reasons: tuple[ErrorLevelImpactReason, ...]


@dataclass(frozen=True, slots=True)
class RuleComparison:
    change_set: RuleChangeSetV1
    error_level_impacts: tuple[ErrorLevelRuleImpact, ...]


class _RevisionRules(TypedDict):
    descriptors: dict[str, RuleDescriptorV1]
    catalog: dict[str, dict[str, JsonValue]]
    implementation_blobs: dict[str, tuple[ModuleFingerprint, ModuleFingerprint]]
    direct_source_blobs: dict[str, ModuleFingerprint]


def compare(
    root: Path,
    *,
    before: str,
    after: str,
    runner: ProcessRunner = run_process,
    binary_runner: ProcessBinaryRunner = run_binary_process,
    parser_runner: ProcessInputRunner = run_input_process,
) -> RuleChangeSetV1:
    return inspect(
        root,
        before=before,
        after=after,
        runner=runner,
        binary_runner=binary_runner,
        parser_runner=parser_runner,
    ).change_set


def inspect(
    root: Path,
    *,
    before: str,
    after: str,
    runner: ProcessRunner = run_process,
    binary_runner: ProcessBinaryRunner = run_binary_process,
    parser_runner: ProcessInputRunner = run_input_process,
) -> RuleComparison:
    resolved = root.resolve()
    before_sha = _resolve_revision(resolved, before, runner=runner)
    after_sha = _resolve_revision(resolved, after, runner=runner)
    pair = _load_revision_pair(
        resolved,
        before_sha=before_sha,
        after_sha=after_sha,
        binary_runner=binary_runner,
        parser_runner=parser_runner,
    )
    changes: list[RuleChangeV1] = []
    error_level_impacts: list[ErrorLevelRuleImpact] = []
    for key in sorted(pair.old["descriptors"].keys() | pair.new["descriptors"].keys()):
        old_descriptor = pair.old["descriptors"].get(key)
        new_descriptor = pair.new["descriptors"].get(key)
        if old_descriptor is None:
            if new_descriptor is None:
                msg = "a rule comparison key must have a before or after descriptor"
                raise ValueError(msg)
            changes.append(
                {
                    "kind": "added",
                    "key": key,
                    "releaseTarget": new_descriptor["releaseTarget"],
                    "before": None,
                    "after": new_descriptor,
                }
            )
            continue
        if new_descriptor is None:
            changes.append(
                {
                    "kind": "removed",
                    "key": key,
                    "releaseTarget": old_descriptor["releaseTarget"],
                    "before": old_descriptor,
                    "after": None,
                }
            )
            continue
        old_catalog = pair.old["catalog"][key]
        new_catalog = pair.new["catalog"][key]
        if any(old_catalog.get(field) != new_catalog.get(field) for field in _POLICY_FIELDS):
            changes.append(
                {
                    "kind": "policy-changed",
                    "key": key,
                    "releaseTarget": new_descriptor["releaseTarget"],
                    "before": old_descriptor,
                    "after": new_descriptor,
                }
            )
        if (
            _implementation_projection(old_catalog) != _implementation_projection(new_catalog)
            or pair.old["implementation_blobs"][key] != pair.new["implementation_blobs"][key]
        ):
            changes.append(
                {
                    "kind": "implementation-changed",
                    "key": key,
                    "releaseTarget": new_descriptor["releaseTarget"],
                    "before": old_descriptor,
                    "after": new_descriptor,
                }
            )
        impact = _error_level_impact(
            key=key,
            old_descriptor=old_descriptor,
            new_descriptor=new_descriptor,
            old_catalog=old_catalog,
            new_catalog=new_catalog,
            source_changed=pair.old["direct_source_blobs"][key] != pair.new["direct_source_blobs"][key],
        )
        if impact is not None:
            error_level_impacts.append(impact)
    changes.sort(key=itemgetter("key", "kind"))
    changed_selectors = sorted({change["key"] for change in changes})
    identity: dict[str, object] = {
        "schemaVersion": SCHEMA_VERSION,
        "beforeSha": before_sha,
        "afterSha": after_sha,
        "changedSelectors": changed_selectors,
        "changes": changes,
    }
    digest = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    return RuleComparison(
        change_set={
            "schemaVersion": SCHEMA_VERSION,
            "beforeSha": before_sha,
            "afterSha": after_sha,
            "changedSelectors": changed_selectors,
            "changeSetDigest": digest,
            "changes": changes,
        },
        error_level_impacts=tuple(error_level_impacts),
    )


def _error_level_impact(
    *,
    key: str,
    old_descriptor: RuleDescriptorV1,
    new_descriptor: RuleDescriptorV1,
    old_catalog: Mapping[str, JsonValue],
    new_catalog: Mapping[str, JsonValue],
    source_changed: bool,
) -> ErrorLevelRuleImpact | None:
    if new_descriptor["defaultLevel"] is not DefaultLevel.ERROR:
        return None
    old_behavior = _CatalogBehavior.model_validate(old_catalog)
    new_behavior = _CatalogBehavior.model_validate(new_catalog)
    reasons: list[ErrorLevelImpactReason] = []
    if old_descriptor["defaultLevel"] is not DefaultLevel.ERROR:
        reasons.append("promoted-to-error")
    if old_behavior.options_schema != new_behavior.options_schema:
        reasons.append("error-options-changed")
    old_surface = (old_behavior.file_patterns, old_behavior.languages, old_behavior.message_ids, old_behavior.status)
    new_surface = (new_behavior.file_patterns, new_behavior.languages, new_behavior.message_ids, new_behavior.status)
    if source_changed or old_surface != new_surface:
        reasons.append("error-implementation-changed")
    if not reasons:
        return None
    return ErrorLevelRuleImpact(
        key=key,
        code=new_descriptor["code"],
        source=new_descriptor["source"],
        reasons=tuple(reasons),
    )


def render_error_level_advisories(
    impacts: Sequence[ErrorLevelRuleImpact],
    *,
    github_actions: bool = False,
) -> str:
    if not impacts:
        return ""
    header = (
        "warning: existing error-level rule(s) changed; consumer rollouts preserve baselines, "
        "so widening can block upgrades"
    )
    lines = [header]
    for impact in impacts:
        label = f"{impact.key} ({impact.code})" if impact.code is not None else impact.key
        reason_text = ", ".join(impact.reasons)
        lines.append(
            f"warning: {label} [{reason_text}] ({impact.source}) - calibrate against consumers, "
            "pair consumer fixes before rollout, or add _FORMER_MESSAGES if message text changed"
        )
    if github_actions:
        lines.extend(_github_error_level_warning(impact) for impact in impacts[:_GITHUB_ANNOTATION_LIMIT])
        omitted = len(impacts) - _GITHUB_ANNOTATION_LIMIT
        if omitted > 0:
            lines.append(f"warning: {omitted} additional error-level rule annotation(s) omitted by GitHub limits")
    return "\n".join(lines)


def _github_error_level_warning(impact: ErrorLevelRuleImpact) -> str:
    label = f"{impact.key} ({impact.code})" if impact.code is not None else impact.key
    reason_text = ", ".join(impact.reasons)
    message = (
        f"{label} [{reason_text}]: consumer rollouts preserve baselines; calibrate against consumers, "
        "pair fixes before rollout, or record _FORMER_MESSAGES if message text changed."
    )
    return (
        f"::warning file={_escape_github_property(impact.source)},"
        f"title={_escape_github_property('Error-level rule changed')}::{_escape_github_message(message)}"
    )


def _escape_github_property(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A").replace(":", "%3A").replace(",", "%2C")


def _escape_github_message(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def added_rules_at_other_levels(comparison: RuleChangeSetV1, *, required: RuleLevel) -> list[str]:
    return [
        change["key"]
        for change in comparison["changes"]
        if change["kind"] == "added"
        and change["after"]["defaultLevel"] != required
        and not (
            required == "warning"
            and change["after"]["defaultLevel"] == "error"
            and change["key"] in _ERROR_FIRST_APPROVALS
        )
    ]


def _implementation_projection(rule: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    return {key: value for key, value in rule.items() if key not in _POLICY_FIELDS}


def _resolve_revision(root: Path, revision: str, *, runner: ProcessRunner) -> str:
    if not revision:
        msg = "rule comparison revisions must not be empty"
        raise ValueError(msg)
    result = runner(git_argv("rev-parse", "--verify", f"{revision}^{{commit}}"), cwd=root, capture_output=True)
    if result.returncode != 0:
        raise ProcessFailureError(git_argv("rev-parse", "--verify", f"{revision}^{{commit}}"), result.returncode)
    sha = result.stdout.strip()
    if len(sha) != _GIT_SHA_LENGTH or any(character not in "0123456789abcdef" for character in sha):
        msg = f"git did not resolve {revision!r} to a full lowercase commit SHA"
        raise ValueError(msg)
    return sha


@dataclass(frozen=True, slots=True)
class _RevisionPair:
    old: _RevisionRules
    new: _RevisionRules


def _load_revision_pair(
    root: Path,
    *,
    before_sha: str,
    after_sha: str,
    binary_runner: ProcessBinaryRunner,
    parser_runner: ProcessInputRunner,
) -> _RevisionPair:
    objects: dict[str, bytes] = {}
    cache = DependencyCache()
    old = _load_revision(
        ImmutableGit(root, before_sha, runner=binary_runner, objects=objects),
        parser_runner=parser_runner,
        cache=cache,
    )
    new = _load_revision(
        ImmutableGit(root, after_sha, runner=binary_runner, objects=objects),
        parser_runner=parser_runner,
        cache=cache,
    )
    return _RevisionPair(old=old, new=new)


def _load_revision(  # ruff: ignore[too-many-locals] -- validates and joins two generated wire artifacts.
    snapshot: ImmutableGit,
    *,
    parser_runner: ProcessInputRunner,
    cache: DependencyCache,
) -> _RevisionRules:
    inventory = _immutable_json(snapshot, _INVENTORY_PATH)
    catalog = _immutable_json(snapshot, _CATALOG_PATH)
    inventory_entries = _rules_array(inventory, label="rule inventory")
    catalog_entries = _rules_array(catalog, label="rule catalog")

    inventory_by_key = _inventory_by_key(inventory_entries)

    catalog_by_key: dict[str, dict[str, JsonValue]] = {}
    for index, raw in enumerate(catalog_entries, start=1):
        entry = _catalog_entry(_object(raw, label=f"rule catalog entry {index}"), index=index)
        key = _rule_fields(_CatalogIdentity, entry).key
        if key in catalog_by_key:
            msg = f"rule catalog repeats {key}"
            raise ValueError(msg)
        catalog_by_key[key] = entry

    if inventory_by_key.keys() != catalog_by_key.keys():
        missing_catalog = sorted(inventory_by_key.keys() - catalog_by_key.keys())
        missing_inventory = sorted(catalog_by_key.keys() - inventory_by_key.keys())
        msg = (
            "rule inventory/catalog disagreement"
            f"; missing catalog: {', '.join(missing_catalog) or '-'}"
            f"; missing inventory: {', '.join(missing_inventory) or '-'}"
        )
        raise ValueError(msg)

    dependencies = RuleDependencies(
        snapshot,
        frozenset(entry.source for entry in inventory_by_key.values()),
        parser_runner=parser_runner,
        owned_roots=frozenset(path for entry in inventory_by_key.values() for path in (entry.source, entry.test)),
        cache=cache,
    )
    descriptors: dict[str, RuleDescriptorV1] = {}
    implementation_blobs: dict[str, tuple[ModuleFingerprint, ModuleFingerprint]] = {}
    direct_source_blobs: dict[str, ModuleFingerprint] = {}
    for key in sorted(inventory_by_key):
        inventory_entry = inventory_by_key[key]
        catalog_entry = catalog_by_key[key]
        family = inventory_entry.family
        engine = _ENGINE_BY_FAMILY[family]
        catalog_code = catalog_entry.get("code")
        if catalog_code is not None and not isinstance(catalog_code, str):
            msg = f"rule catalog {key} has invalid code"
            raise TypeError(msg)
        inventory_code = inventory_entry.code
        if catalog_code is not None and inventory_code != catalog_code:
            msg = f"rule inventory/catalog disagreement for {key}: code differs"
            raise ValueError(msg)
        descriptors[key] = {
            "key": key,
            "engine": engine,
            "family": family,
            "id": inventory_entry.id,
            "code": catalog_code,
            "defaultLevel": _default_level(catalog_entry, key=key),
            "releaseTarget": _RELEASE_TARGET_BY_ENGINE[engine],
            "source": inventory_entry.source,
            "test": inventory_entry.test,
        }
        implementation_blobs[key] = (
            dependencies.fingerprint(descriptors[key]["source"]),
            dependencies.fingerprint(descriptors[key]["test"]),
        )
        direct_source_blobs[key] = dependencies.direct_source_fingerprint(descriptors[key]["source"])
    return {
        "descriptors": descriptors,
        "catalog": catalog_by_key,
        "implementation_blobs": implementation_blobs,
        "direct_source_blobs": direct_source_blobs,
    }


def _catalog_entry(entry: Mapping[str, JsonValue], *, index: int) -> dict[str, JsonValue]:
    identity = _rule_fields(_CatalogIdentity, entry)
    published_engine, rule_id = identity.engine, identity.id
    engine = RuleEngine.OXLINT.value if published_engine == oxlint_ids.LEGACY_SOURCE else published_engine
    if identity.key != f"{published_engine}:{rule_id}" or engine not in _RELEASE_TARGET_BY_ENGINE:
        msg = f"rule catalog entry {index} has inconsistent key/engine/id"
        raise ValueError(msg)
    return {**entry, "engine": engine, "key": f"{engine}:{rule_id}"}


def _inventory_by_key(inventory_entries: Sequence[JsonValue]) -> dict[str, _InventoryEntry]:
    inventory_by_key: dict[str, _InventoryEntry] = {}
    for index, raw in enumerate(inventory_entries, start=1):
        entry = _object(raw, label=f"rule inventory entry {index}")
        if frozenset(entry) != _INVENTORY_ENTRY_FIELDS:
            msg = f"rule inventory entry {index} has unexpected or missing fields"
            raise ValueError(msg)
        inventory_entry = _rule_fields(_InventoryEntry, entry)
        family = inventory_entry.family
        try:
            engine = _ENGINE_BY_FAMILY[family]
        except KeyError as exc:
            msg = f"rule inventory entry {index} has unknown family {family!r}"
            raise ValueError(msg) from exc
        key = f"{engine}:{inventory_entry.id}"
        if key in inventory_by_key:
            msg = f"rule inventory repeats {key}"
            raise ValueError(msg)
        inventory_by_key[key] = inventory_entry

    return inventory_by_key


def _immutable_json(snapshot: ImmutableGit, path: str) -> dict[str, JsonValue]:
    try:
        payload = parse_unique_json(snapshot.text(path))
    except (ValueError, RecursionError) as error:
        msg = f"{path} at {snapshot.sha} is not valid JSON"
        raise ValueError(msg) from error
    return _object(payload, label=path)


def _rules_array(document: Mapping[str, JsonValue], *, label: str) -> list[JsonValue]:
    if (
        type(document.get("schemaVersion")) is not int
        or document.get("schemaVersion") != 1
        or set(document) != {"schemaVersion", "rules"}
    ):
        msg = f"{label} must contain exactly schemaVersion 1 and rules"
        raise ValueError(msg)
    rules = document["rules"]
    if not isinstance(rules, list):
        msg = f"{label} rules must be an array"
        raise TypeError(msg)
    return rules


def _object(value: JsonValue, *, label: str) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        msg = f"{label} must be an object"
        raise TypeError(msg)
    return dict(value)


def _rule_fields[T: _RuleFields](model: type[T], value: Mapping[str, JsonValue]) -> T:
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        msg = f"rule field {exc.errors()[0]['loc'][0]} must be a non-empty string"
        raise TypeError(msg) from exc


def _default_level(value: Mapping[str, JsonValue], *, key: str) -> DefaultLevel:
    raw = _rule_fields(_CatalogLevel, value).default_level
    try:
        return DefaultLevel(raw)
    except ValueError as exc:
        msg = f"rule catalog {key} has invalid defaultLevel {raw!r}"
        raise ValueError(msg) from exc


def render_text(result: RuleChangeSetV1) -> str:
    lines = [f"rules {result['beforeSha']}..{result['afterSha']}"]
    lines.extend(f"{item['kind']}: {item['key']}" for item in result["changes"])
    if not result["changes"]:
        lines.append("no rule changes")
    return "\n".join(lines)
