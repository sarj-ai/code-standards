from dataclasses import dataclass, field as dataclass_field
from enum import StrEnum
from functools import cache, lru_cache
from itertools import starmap
import json
from pathlib import Path, PurePosixPath
import re
import tomllib
from typing import TYPE_CHECKING, Annotated, ClassVar, Final, Literal, assert_never

from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

from sarj_standards._meta import CONFIGS_DIR, TYPESCRIPT_PEERS, __version__, distribution_version
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.result import Failure, Result, Success
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import JsonValue
    from sarj_python_lint.feature_flag_options import FeatureFlagOptions
    from sarj_python_lint.vendor_boundary_options import VendorBoundaryOptions
    from sarj_sql_lint.clickhouse_options import ClickHouseMigrationOptions


MANIFEST_NAME: Final = ".sarj-standards.toml"
MANIFEST_SCHEMA: Final = 4
LEGACY_MANIFEST_SCHEMA: Final = 3
Profile = Literal["standard", "application"]
PROFILES: Final[tuple[Profile, ...]] = ("standard", "application")
HookManager = Literal["pre-commit", "lefthook", "none"]
HOOK_MANAGERS: Final[tuple[HookManager, ...]] = ("pre-commit", "lefthook", "none")
CommitPolicyCi = Literal["workflow", "embedded"]
COMMIT_POLICY_CI_MODES: Final[tuple[CommitPolicyCi, ...]] = ("workflow", "embedded")

PEERS_JSON: Final = TYPESCRIPT_PEERS
_OXLINT_RULE_KEY: Final = re.compile(
    r'^\s+"(?P<rule>[^"@][^"]*)":\s*(?:"(?:off|warn|error)"|\[)',
    re.MULTILINE,
)
_SARJ_RULE_ENGINES: Final = frozenset({"python", "sql", "iac", "text"})
_RUNNER_LABEL: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_TOML_COLUMN_WIDTH: Final = 80


class _UpstreamRuleEngine(StrEnum):
    STYLELINT = "stylelint"
    CHECKOV = "checkov"
    KNIP = "knip"
    SHELLCHECK = "shellcheck"
    SHFMT = "shfmt"
    SQLFLUFF = "sqlfluff"
    OXLINT = "oxlint"
    ZIZMOR = "zizmor"


LINT_CONFIGS: Final = "code-standards"
_PYTHON_LINT: Final = "sarj-python-lint"
SIBLING_PACKAGES: Final = (_PYTHON_LINT, "sarj-sql-lint", "sarj-iac-lint")
REPO_STANDARDS_VERSION: Final = "8.31.1"
REPO_STANDARDS_ACTION_VERSION: Final = "8.31.1"
REPO_STANDARDS_REVISION: Final = "2dd9cc4957575364306b3cbd0d6316f6764c0dab"


def adopted_version() -> str:
    if __version__ != "0.0.0.dev0":
        return __version__
    source_project = CONFIGS_DIR.parents[2] / "pyproject.toml"
    if not source_project.is_file():
        return __version__
    try:
        parsed: object = tomllib.loads(source_project.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return __version__
    declared = text_field(table_field(as_table(parsed), "project"), "version")
    return __version__ if declared is None else declared


def typescript_age_gate_preapprovals() -> dict[str, str]:
    versions = table_field(_peers_document(), "ageGatePreapprovals")
    if not versions or any(not isinstance(value, str) or not value for value in versions.values()):
        msg = f"{PEERS_JSON.name} ageGatePreapprovals must map package names to exact versions"
        raise ValueError(msg)
    return {name: value for name, value in versions.items() if isinstance(value, str)}


PYTHON_CONFIGS: Final = ("ruff", "pyright")
PYTHON_ANALYZERS: Final = ("deptry",)
TYPESCRIPT_CONFIGS: Final = ("typescript",)
_TYPESCRIPT_CAPABILITY_SINCE: Final = Version("9.0.0")
_LEGACY_TYPESCRIPT_CAPABILITY: Final = "eslint"
SWIFT_CONFIGS: Final = ("swiftformat", "swiftlint")
KOTLIN_CONFIGS: Final = ("ktlint", "detekt")
MOBILE_CONFIGS: Final = ("mobile-security",)
SHARED_CONFIGS: Final = ("markdownlint", "shellcheck", "taplo", "yamllint")
DEFAULT_SHARED_CONFIGS: Final = ("shellcheck",)
EXTERNAL_ONLY_CONFIGS: Final = ("markdownlint", "taplo", "yamllint")
SECURITY_CONFIGS: Final = ("zizmor", "checkov")
_SCHEMA_THREE_CONFIGS: Final = (*PYTHON_CONFIGS, *TYPESCRIPT_CONFIGS, *SHARED_CONFIGS)
ALL_CONFIGS: Final = (
    *PYTHON_CONFIGS,
    *TYPESCRIPT_CONFIGS,
    *SWIFT_CONFIGS,
    *KOTLIN_CONFIGS,
    *MOBILE_CONFIGS,
    *SHARED_CONFIGS,
    *SECURITY_CONFIGS,
)
DEVOPS_ANALYZERS: Final = ("actionlint", "hadolint", "terraform", "tflint", "compose", "devops-schema", "shfmt")
QUALITY_ANALYZERS: Final = ("jscpd", "knip")
OPTIONAL_ANALYZERS: Final = (*QUALITY_ANALYZERS, "sqlfluff")
_QUALITY_ANALYZERS_SINCE: Final[Mapping[str, Version]] = {"jscpd": Version("8.43.0"), "knip": Version("8.47.0")}
_EMBEDDED_SQL_SINCE: Final = Version("8.190.0")
ALL_CAPABILITIES: Final = (*ALL_CONFIGS, *PYTHON_ANALYZERS, *DEVOPS_ANALYZERS, *OPTIONAL_ANALYZERS)
DEFAULT_DURABLE_ARTIFACTS: Final = (
    "**/README.md",
    "docs/**",
    "**/docs/**",
    "architecture/**",
    "**/adr/**",
    ".github/**",
    "**/AGENTS.md",
    "**/CLAUDE.md",
)


@dataclass(frozen=True)
class ExclusionOverride:
    paths: tuple[str, ...]
    rules: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class PreparedTarget:
    id: str
    source: str


class TerraformOutputContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    module: str
    output: str
    reason: str
    evidence: str

    @field_validator("module", "output", "reason", "evidence")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value.strip():
            message = "external output contract fields must be nonempty"
            raise ValueError(message)
        return value

    @field_validator("module", "evidence")
    @classmethod
    def canonical_path(cls, value: str) -> str:
        path = PurePosixPath(value)
        if (
            path.is_absolute()
            or path.as_posix() != value
            or ".." in path.parts
            or any(char in value for char in "*?[]\\")
        ):
            message = "external output contracts require exact canonical repository-relative paths"
            raise ValueError(message)
        return value

    @field_validator("evidence")
    @classmethod
    def evidence_file(cls, value: str) -> str:
        if value == ".":
            message = "external output evidence must name a tracked file"
            raise ValueError(message)
        return value

    def render(self) -> str:
        return (
            "\n[[iac.no-unused-module-outputs.external_outputs]]\n"
            f"module = {_toml_string(self.module)}\n"
            f"output = {_toml_string(self.output)}\n"
            f"reason = {_toml_string(self.reason)}\n"
            f"evidence = {_toml_string(self.evidence)}\n"
        )


class _TerraformOutputOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    external_outputs: list[TerraformOutputContract] = Field(default_factory=list)
    internal_modules: list[str] = Field(default_factory=list)

    @field_validator("internal_modules")
    @classmethod
    def closed_world_modules(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            message = "duplicate closed-world Terraform module contract"
            raise ValueError(message)
        for value in values:
            TerraformOutputContract.canonical_path(value.removesuffix("/**"))
            if value == "./**" or not value.strip():
                message = "closed-world Terraform module paths must be nonempty"
                raise ValueError(message)
        return values

    @field_validator("external_outputs")
    @classmethod
    def unique_contracts(cls, values: list[TerraformOutputContract]) -> list[TerraformOutputContract]:
        identities = [(value.module, value.output) for value in values]
        if len(identities) != len(set(identities)):
            message = "duplicate external output contract"
            raise ValueError(message)
        return values


class _IACOutputOptions(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, hide_input_in_errors=True)
    unused_module_outputs: _TerraformOutputOptions = Field(
        default_factory=_TerraformOutputOptions, alias="no-unused-module-outputs"
    )


class _OutputManifest(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, hide_input_in_errors=True)
    iac: _IACOutputOptions = Field(default_factory=_IACOutputOptions)


type _DestPath = Annotated[str, StringConstraints(min_length=1, strict=True)]
type _MobileDestKey = Literal["swift", "kotlin"]


class _Destinations(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="ignore")

    python: _DestPath = "."
    typescript: _DestPath = "."


class _MobileDestinations(_Destinations):
    swift: _DestPath = "."
    kotlin: _DestPath = "."


@dataclass(frozen=True)
class Manifest:
    version: str
    configs: tuple[str, ...]
    python_dest: str
    typescript_dest: str
    swift_dest: str = "."
    kotlin_dest: str = "."
    profile: Profile = "standard"
    verify_paths: tuple[str, ...] = (".",)
    hook_manager: HookManager = "pre-commit"
    disabled_capabilities: tuple[str, ...] = dataclass_field(default=OPTIONAL_ANALYZERS, compare=False)
    excluded_paths: tuple[str, ...] = ()
    excluded_rules: tuple[str, ...] = ()
    exclusion_overrides: tuple[ExclusionOverride, ...] = ()
    durable_artifacts: tuple[str, ...] = DEFAULT_DURABLE_ARTIFACTS
    text_excluded_paths: tuple[str, ...] = ()
    doctor_excluded_paths: tuple[str, ...] = ()
    diagnostic_baseline: str | None = None
    terraform_guard_contracts: str | None = None
    terraform_module_summaries: bool = False
    terraform_output_contracts: tuple[TerraformOutputContract, ...] = ()
    terraform_internal_modules: tuple[str, ...] = ()
    retained_feature_flags: FeatureFlagOptions | None = None
    vendor_sdk_boundaries: VendorBoundaryOptions | None = None
    clickhouse_single_statement_migration: ClickHouseMigrationOptions | None = None
    ci_bootstrap: tuple[str, ...] = ()
    prepared_targets: tuple[PreparedTarget, ...] = ()
    compose_version: str | None = None
    compose_projects: tuple[tuple[str, ...], ...] = ()
    ci_runner: str | None = None
    ci_commit_policy: CommitPolicyCi = "workflow"
    knip_application: bool = False

    @property
    def enabled_capabilities(self) -> tuple[str, ...]:
        analyzers = PYTHON_ANALYZERS if not set(self.configs).isdisjoint(PYTHON_CONFIGS) else ()
        quality = tuple(
            name
            for name in QUALITY_ANALYZERS
            if Version(self.version) >= _QUALITY_ANALYZERS_SINCE[name] and (name != "knip" or self.knip_application)
        )
        embedded = ("sqlfluff",) if analyzers and Version(self.version) >= _EMBEDDED_SQL_SINCE else ()
        enabled = (*self.configs, *analyzers, *DEVOPS_ANALYZERS, *quality, *embedded)
        return tuple(name for name in enabled if name not in self.disabled_capabilities)

    def render(self) -> str:
        enabled = set(self.enabled_capabilities)
        disabled = tuple(name for name in ALL_CAPABILITIES if name not in enabled)
        sections = [
            (
                "# Managed by `code-standards setup`; commit this file.\n"
                f'bundle = "{self.version}"\n'
                'rule_profile = "all"\n'
                f"schema = {MANIFEST_SCHEMA}\n"
                "\n"
                "[capabilities]\n"
                f"{_array_field('disable', disabled)}"
                "\n"
                "[artifacts]\n"
                f"{_array_field('durable', self.durable_artifacts)}"
                "\n"
                "[dest]\n"
                f"kotlin = {_toml_string(self.kotlin_dest)}\n"
                f"python = {_toml_string(self.python_dest)}\n"
                f"swift = {_toml_string(self.swift_dest)}\n"
                f"typescript = {_toml_string(self.typescript_dest)}\n"
                "\n"
                "[hooks]\n"
                f'manager = "{self.hook_manager}"\n'
            )
        ]
        if self.verify_paths != (".",):
            sections.append(f"\n[verify]\n{_array_field('paths', self.verify_paths)}")
        sections.extend(_exclusion_sections(self))
        if self.text_excluded_paths:
            sections.append(f"\n[text]\n{_array_field('exclude', self.text_excluded_paths)}")
        if self.doctor_excluded_paths:
            sections.append(f"\n[doctor]\n{_array_field('exclude', self.doctor_excluded_paths)}")
        sections.extend(self._iac_sections())
        if self.retained_feature_flags is not None:
            fields = self.retained_feature_flags.manifest_fields()
            sections.append("\n[python.no-retained-feature-flag]\n" + "".join(starmap(_array_field, fields.items())))
        if self.vendor_sdk_boundaries is not None:
            sections.append(_vendor_sdk_boundaries_section(self.vendor_sdk_boundaries))
        if self.clickhouse_single_statement_migration is not None:
            ch_fields = self.clickhouse_single_statement_migration.manifest_fields()
            sections.append(
                "\n[sql.clickhouse-single-statement-migration]\n" + "".join(starmap(_array_field, ch_fields.items()))
            )
        if self.diagnostic_baseline is not None:
            sections.append(f"\n[baseline]\ndiagnostics = {_toml_string(self.diagnostic_baseline)}\n")
        if self.ci_bootstrap or self.ci_runner is not None or self.ci_commit_policy != "workflow":
            ci_fields = _array_field("bootstrap", self.ci_bootstrap) if self.ci_bootstrap else ""
            if self.ci_commit_policy != "workflow":
                ci_fields += f"commit_policy = {_toml_string(self.ci_commit_policy)}\n"
            if self.ci_runner is not None:
                ci_fields += f"runner = {_toml_string(self.ci_runner)}\n"
            sections.append(f"\n[ci]\n{ci_fields}")
        sections.append(self._compose_section())
        if self.knip_application:
            sections.append("\n[knip]\napplication = true\n")
        sections.extend(
            f"\n[[devops.prepared_targets]]\nid = {_toml_string(target.id)}\nsource = {_toml_string(target.source)}\n"
            for target in self.prepared_targets
        )
        return "".join(sections)

    def _iac_sections(self) -> list[str]:
        sections: list[str] = []
        if self.terraform_guard_contracts is not None:
            sections.append(
                "\n[iac.no-terraform-guard-blocks]\ncontracts = " + _toml_string(self.terraform_guard_contracts) + "\n"
            )
        if self.terraform_module_summaries:
            sections.append("\n[iac.no-terraform-comments]\nmodule_summaries = true\n")
        if self.terraform_internal_modules:
            sections.append(
                "\n[iac.no-unused-module-outputs]\n" + _array_field("internal_modules", self.terraform_internal_modules)
            )
        sections.extend(contract.render() for contract in self.terraform_output_contracts)
        return sections

    def _compose_section(self) -> str:
        fields: list[str] = []
        if self.compose_version is not None:
            fields.append(f"compose_version = {_toml_string(self.compose_version)}\n")
        if self.compose_projects:
            projects = ", ".join(json.dumps(list(files), ensure_ascii=False) for files in self.compose_projects)
            fields.append(f"compose_projects = [{projects}]\n")
        return "\n[devops]\n" + "".join(fields) if fields else ""


def as_table(value: object) -> dict[str, object]:
    if not is_object_mapping(value):
        return {}
    return {key: item for key, item in value.items() if isinstance(key, str)}


def text_field(table: Mapping[str, object], key: str) -> str | None:
    value = table.get(key)
    return value if isinstance(value, str) else None


def list_field(table: Mapping[str, object], key: str) -> list[object]:
    value = table.get(key)
    return value if is_object_list(value) else []


def table_field(table: Mapping[str, object], key: str) -> dict[str, object]:
    return as_table(table.get(key))


def default_configs(
    *,
    has_python: bool,
    has_typescript: bool,
    has_swift: bool = False,
    has_kotlin: bool = False,
    has_mobile: bool = False,
    has_actions: bool = False,
    has_infrastructure: bool = False,
) -> tuple[str, ...]:
    selected: set[str] = set(DEFAULT_SHARED_CONFIGS)
    if has_actions:
        selected.add("zizmor")
    if has_infrastructure:
        selected.add("checkov")
    if has_python:
        selected.update(PYTHON_CONFIGS)
    if has_typescript:
        selected.update(TYPESCRIPT_CONFIGS)
    if has_swift:
        selected.update(SWIFT_CONFIGS)
    if has_mobile and has_kotlin:
        selected.update(KOTLIN_CONFIGS)
    if has_mobile and (has_swift or has_kotlin):
        selected.update(MOBILE_CONFIGS)
    order = (
        *PYTHON_CONFIGS,
        *TYPESCRIPT_CONFIGS,
        *SWIFT_CONFIGS,
        *KOTLIN_CONFIGS,
        *MOBILE_CONFIGS,
        *SHARED_CONFIGS,
        *SECURITY_CONFIGS,
    )
    return tuple(name for name in order if name in selected)


def manifest_path(root: Path) -> Path:
    return root / MANIFEST_NAME


def load(root: Path) -> Manifest | None:
    return _load_schema(root, MANIFEST_SCHEMA)


def _load_schema(
    root: Path,
    expected_schema: int,
    *,
    discard_removed: bool = False,
) -> Manifest | None:
    path = manifest_path(root)
    if not path.is_file():
        return None
    raw = path.read_bytes()
    resolved_root = root.resolve()
    loaded = _parse_manifest_cached(resolved_root, str(path), expected_schema, raw, discard_removed=discard_removed)
    _verify_manifest_paths(resolved_root, loaded)
    return loaded


@lru_cache(maxsize=16)
def _parse_manifest_cached(  # ruff: ignore[too-many-locals] - one validation boundary keeps manifest errors coherent.
    root: Path,
    path_label: str,
    expected_schema: int,
    raw: bytes,
    *,
    discard_removed: bool,
) -> Manifest:
    path = Path(path_label)
    try:
        parsed: object = tomllib.loads(raw.decode("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        msg = f"{path} is not valid TOML: {exc}"
        raise ValueError(msg) from exc

    data = as_table(parsed)
    _check_manifest_schema(data, path, expected_schema)
    declared = text_field(data, "bundle")
    if data.get("rule_profile", "all") != "all":
        msg = f"{path} `rule_profile` currently supports only: all"
        raise ValueError(msg)
    raw_profile = data.get("profile", "standard")
    capabilities_table = _manifest_table(data, "capabilities")
    disabled = _renamed_capabilities(
        _string_list(capabilities_table, "disable", label="manifest [capabilities].disable"), declared
    )
    supported_capabilities = ALL_CAPABILITIES if expected_schema == MANIFEST_SCHEMA else _SCHEMA_THREE_CONFIGS
    unknown_capabilities = sorted(set(disabled) - set(supported_capabilities))
    if unknown_capabilities:
        msg = f"manifest disables unknown capabilities: {', '.join(unknown_capabilities)}"
        raise ValueError(msg)
    if declared is None:
        msg = f"{path} must set a string `bundle` declaration"
        raise TypeError(msg)
    names = tuple(name for name in _bundle_configs(declared, path, expected_schema) if name not in disabled)
    if not isinstance(raw_profile, str) or raw_profile not in PROFILES:
        msg = f"{path} `profile` must be one of: {', '.join(PROFILES)}"
        raise ValueError(msg)
    profile: Profile = raw_profile

    match _destinations(_MobileDestinations, _manifest_table(data, "dest")):
        case Success(value=destinations):
            pass
        case Failure(error=invalid_key):
            msg = f"manifest [dest].{invalid_key} must be a non-empty string"
            raise TypeError(msg)
    verify_table = _manifest_table(data, "verify")
    hooks_table = _manifest_table(data, "hooks")
    exclude_table = _manifest_table(data, "exclude")
    artifacts_table = _manifest_table(data, "artifacts")
    text_table = _manifest_table(data, "text")
    doctor_table = _manifest_table(data, "doctor")
    baseline_table = _manifest_table(data, "baseline")
    ci_table = _manifest_table(data, "ci")
    raw_hook_manager = hooks_table.get("manager", "pre-commit")
    if not isinstance(raw_hook_manager, str) or raw_hook_manager not in HOOK_MANAGERS:
        msg = f"manifest [hooks].manager must be one of: {', '.join(HOOK_MANAGERS)}"
        raise ValueError(msg)
    hook_manager: HookManager = raw_hook_manager
    return Manifest(
        version=declared,
        configs=names,
        python_dest=destinations.python,
        typescript_dest=destinations.typescript,
        swift_dest=_contained_dest(root, "swift", destinations.swift),
        kotlin_dest=_contained_dest(root, "kotlin", destinations.kotlin),
        profile=profile,
        verify_paths=_verify_paths(root, verify_table),
        hook_manager=hook_manager,
        disabled_capabilities=disabled,
        excluded_paths=_path_patterns(root, exclude_table, "paths"),
        excluded_rules=_rule_selectors(
            exclude_table,
            "rules",
            discard_removed=discard_removed,
        ),
        exclusion_overrides=_exclusion_overrides(
            root,
            exclude_table,
            discard_removed=discard_removed,
        ),
        durable_artifacts=_string_list(
            artifacts_table,
            "durable",
            label="manifest [artifacts].durable",
            default=DEFAULT_DURABLE_ARTIFACTS,
        ),
        text_excluded_paths=_string_list(text_table, "exclude", label="manifest [text].exclude"),
        doctor_excluded_paths=_string_list(doctor_table, "exclude", label="manifest [doctor].exclude"),
        diagnostic_baseline=_relative_file(root, baseline_table, "diagnostics"),
        terraform_guard_contracts=terraform_guard_contract_option(data),
        terraform_module_summaries=_terraform_module_summaries(data),
        terraform_output_contracts=terraform_output_contracts(data),
        terraform_internal_modules=terraform_internal_modules(data),
        retained_feature_flags=_retained_feature_flags(data),
        vendor_sdk_boundaries=_vendor_sdk_boundaries(data),
        clickhouse_single_statement_migration=_clickhouse_single_statement_migration(data),
        ci_bootstrap=_ci_bootstrap(ci_table),
        prepared_targets=_prepared_targets(root, _manifest_table(data, "devops")),
        compose_version=_compose_version(_manifest_table(data, "devops")),
        compose_projects=_compose_projects(root, _manifest_table(data, "devops")),
        ci_runner=_ci_runner(ci_table),
        ci_commit_policy=_ci_commit_policy(ci_table),
        knip_application=_knip_application(_manifest_table(data, "knip")),
    )


def _verify_manifest_paths(root: Path, loaded: Manifest) -> None:
    _contained_dest(root, "swift", loaded.swift_dest)
    _contained_dest(root, "kotlin", loaded.kotlin_dest)
    for value in loaded.verify_paths:
        try:
            (root / value).resolve().relative_to(root)
        except ValueError as exc:
            msg = f"manifest [verify].paths entry escapes repository root: {value}"
            raise ValueError(msg) from exc
    if loaded.diagnostic_baseline is not None:
        try:
            (root / loaded.diagnostic_baseline).resolve().relative_to(root)
        except ValueError as exc:
            msg = f"manifest [baseline].diagnostics escapes repository root: {loaded.diagnostic_baseline}"
            raise ValueError(msg) from exc
    for files in loaded.compose_projects:
        for name in files:
            if not (root / name).resolve().is_relative_to(root):
                message = "Compose project files must be repository-relative paths"
                raise ValueError(message)
    for target in loaded.prepared_targets:
        if not (root / target.source).resolve().is_relative_to(root):
            msg = "prepared target source must stay beneath the repository root"
            raise ValueError(msg)


def _compose_projects(root: Path, table: Mapping[str, object]) -> tuple[tuple[str, ...], ...]:
    raw = table.get("compose_projects", [])
    if not is_object_list(raw):
        message = "manifest devops.compose_projects must be an array of ordered file arrays"
        raise ValueError(message)
    projects: list[tuple[str, ...]] = []
    for item in raw:
        if not is_object_list(item) or not item or any(not isinstance(name, str) or not name for name in item):
            message = "Compose projects require nonempty file paths in invocation order"
            raise ValueError(message)
        files = tuple(name for name in item if isinstance(name, str))
        for name in files:
            path = Path(name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in name
                or not (root / path).resolve().is_relative_to(root.resolve())
            ):
                message = "Compose project files must be repository-relative paths"
                raise ValueError(message)
        projects.append(files)
    return tuple(dict.fromkeys(projects))


def _compose_version(table: Mapping[str, object]) -> str | None:
    value = table.get("compose_version")  # sarj-noqa: SARJ589 -- SARJ528 needs the separate None guard.
    if value is None:
        return None
    if not isinstance(value, str) or re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", value) is None:
        message = "manifest [devops].compose_version must be an exact semantic version"
        raise ValueError(message)
    return value


def _prepared_targets(root: Path, table: Mapping[str, object]) -> tuple[PreparedTarget, ...]:
    if set(table) - {"prepared_targets", "compose_version", "compose_projects"}:
        msg = "manifest [devops] supports only prepared_targets, compose_version and compose_projects"
        raise ValueError(msg)
    raw = table.get("prepared_targets", [])
    if not is_object_list(raw):
        msg = "manifest devops.prepared_targets must be an array of tables"
        raise TypeError(msg)
    targets: list[PreparedTarget] = []
    for item in raw:
        target = as_table(item)
        identifier = text_field(target, "id")
        source = text_field(target, "source")
        if set(target) != {"id", "source"} or not identifier or not source:
            msg = "each prepared target requires only nonempty id and source"
            raise ValueError(msg)
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", identifier):
            msg = "prepared target IDs must be exact names without wildcards"
            raise ValueError(msg)
        path = Path(source)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in source
            or not (root / path).resolve().is_relative_to(root.resolve())
        ):
            msg = "prepared target source must stay beneath the repository root"
            raise ValueError(msg)
        if identifier in {target.id for target in targets}:
            msg = f"duplicate prepared target ID: {identifier}"
            raise ValueError(msg)
        targets.append(PreparedTarget(identifier, source))
    return tuple(targets)


def _bundle_configs(declared: str, path: Path, schema: int) -> tuple[str, ...]:
    try:
        version = Version(declared)
    except InvalidVersion as exc:
        msg = f"{path} `bundle` must be a valid PEP 440 version"
        raise ValueError(msg) from exc
    if schema != MANIFEST_SCHEMA or version < Version("7.8.0"):
        return _SCHEMA_THREE_CONFIGS
    if version < Version("8.13.0"):
        return tuple(name for name in ALL_CONFIGS if name not in SECURITY_CONFIGS)
    return ALL_CONFIGS


def _renamed_capabilities(names: tuple[str, ...], declared: str | None) -> tuple[str, ...]:
    try:
        renamed = declared is not None and Version(declared) < _TYPESCRIPT_CAPABILITY_SINCE
    except InvalidVersion:
        renamed = False
    if not renamed:
        return names
    return tuple(dict.fromkeys(_current_capability(name) for name in names))


def _current_capability[T](name: T) -> T | str:
    return TYPESCRIPT_CONFIGS[0] if name == _LEGACY_TYPESCRIPT_CAPABILITY else name


def uses_legacy_typescript_names(text: str) -> bool:
    data = as_table(tomllib.loads(text))
    exclude = table_field(data, "exclude")
    selectors = [
        *list_field(exclude, "rules"),
        *(rule for override in list_field(exclude, "overrides") for rule in list_field(as_table(override), "rules")),
    ]
    return _LEGACY_TYPESCRIPT_CAPABILITY in list_field(table_field(data, "capabilities"), "disable") or any(
        isinstance(selector, str) and selector.startswith(f"{_LEGACY_TYPESCRIPT_CAPABILITY}:") for selector in selectors
    )


def _check_manifest_schema(data: Mapping[str, object], path: Path, expected_schema: int) -> None:
    raw_schema = data.get("schema")
    if type(raw_schema) is not int or raw_schema != expected_schema:
        msg = f"{path} `schema` must equal {expected_schema}"
        raise ValueError(msg)
    legacy_fields = tuple(field for field in ("version", "configs", "gradual") if field in data)
    if legacy_fields:
        msg = f"{path} uses removed manifest fields: {', '.join(legacy_fields)}"
        raise ValueError(msg)


def _manifest_table(data: Mapping[str, object], key: str) -> dict[str, object]:
    value = data.get(key)  # sarj-noqa: SARJ589 -- SARJ528 needs the separate None guard.
    if value is None:
        return {}
    if not is_object_mapping(value):
        msg = f"manifest [{key}] must be a table"
        raise TypeError(msg)
    return as_table(value)


def load_for_setup(root: Path) -> Manifest | None:
    try:
        return _load_schema(root, MANIFEST_SCHEMA, discard_removed=True)
    except ValueError:
        if (schema_three := _load_schema_three_manifest(root)) is not None:
            return schema_three
        if (legacy := _load_schema_less_manifest(root)) is None:
            raise
        return legacy


def _load_schema_three_manifest(root: Path) -> Manifest | None:
    path = manifest_path(root)
    try:
        parsed: object = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return None
    if as_table(parsed).get("schema") != LEGACY_MANIFEST_SCHEMA:
        return None
    return _load_schema(root, LEGACY_MANIFEST_SCHEMA, discard_removed=True)


def _load_schema_less_manifest(  # ruff: ignore[too-many-locals] -- validate the complete legacy policy atomically.
    root: Path,
) -> Manifest | None:
    path = manifest_path(root)
    try:
        parsed: object = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return None
    data = as_table(parsed)
    if "schema" in data or "version" not in data or "configs" not in data:
        return None
    declared = text_field(data, "version")
    raw_configs = [_current_capability(item) for item in list_field(data, "configs")]
    if declared is None or not all(isinstance(item, str) and item in ALL_CONFIGS for item in raw_configs):
        return None
    try:
        Version(declared)
    except InvalidVersion:
        return None
    raw_profile = data.get("profile", "standard")
    if not isinstance(raw_profile, str) or raw_profile not in PROFILES:
        return None
    profile: Profile = raw_profile
    match _destinations(_Destinations, table_field(data, "dest")):
        case Success(value=destinations):
            python_dest, typescript_dest = destinations.python, destinations.typescript
        case Failure():
            return None
    gradual_table = table_field(data, "gradual")
    if "python_baseline" in gradual_table:
        _relative_file(root, gradual_table, "python_baseline")
        msg = (
            "cannot losslessly migrate legacy [gradual].python_baseline to the fingerprint-based "
            "[baseline].diagnostics format; preserve the legacy manifest and replace or retire its baseline "
            "before rerunning setup"
        )
        raise ValueError(msg)
    verify_table = table_field(data, "verify")
    hooks_table = table_field(data, "hooks")
    exclude_table = table_field(data, "exclude")
    raw_hook_manager = hooks_table.get("manager", "pre-commit")
    if not isinstance(raw_hook_manager, str) or raw_hook_manager not in HOOK_MANAGERS:
        msg = f"manifest [hooks].manager must be one of: {', '.join(HOOK_MANAGERS)}"
        raise ValueError(msg)
    hook_manager: HookManager = raw_hook_manager
    return Manifest(
        version=declared,
        configs=tuple(dict.fromkeys(item for item in raw_configs if isinstance(item, str))),
        python_dest=python_dest,
        typescript_dest=typescript_dest,
        profile=profile,
        verify_paths=_verify_paths(root, verify_table),
        hook_manager=hook_manager,
        excluded_paths=_path_patterns(root, exclude_table, "paths"),
        excluded_rules=_rule_selectors(exclude_table, "rules", discard_removed=True),
        exclusion_overrides=_exclusion_overrides(root, exclude_table, discard_removed=True),
        knip_application=_knip_application(_manifest_table(data, "knip")),
    )


def _knip_application(table: Mapping[str, object]) -> bool:
    if table.keys() - {"application"}:
        message = "manifest [knip] supports only the application declaration"
        raise ValueError(message)
    value = table.get("application", False)
    if not isinstance(value, bool):
        message = "manifest [knip].application must be a boolean"
        raise TypeError(message)
    return value


def _string_list(
    table: Mapping[str, object],
    key: str,
    *,
    label: str,
    default: tuple[str, ...] = (),
) -> tuple[str, ...]:
    if key not in table:
        return default
    values = table[key]
    if not is_object_list(values):
        msg = f"{label} must be a list of non-empty strings"
        raise TypeError(msg)
    if not all(type(value) is str and value for value in values):
        msg = f"{label} must contain only non-empty strings"
        raise TypeError(msg)
    return tuple(dict.fromkeys(value for value in values if isinstance(value, str)))


def _ci_bootstrap(table: Mapping[str, object]) -> tuple[str, ...]:
    commands = _string_list(table, "bootstrap", label="manifest [ci].bootstrap")
    if any(command != command.strip() or "\n" in command or "\r" in command for command in commands):
        msg = "manifest [ci].bootstrap commands must be trimmed single-line strings"
        raise ValueError(msg)
    return commands


def _ci_commit_policy(table: Mapping[str, object]) -> CommitPolicyCi:
    mode = table.get("commit_policy", "workflow")
    if not isinstance(mode, str) or mode not in COMMIT_POLICY_CI_MODES:
        msg = f"manifest [ci].commit_policy must be one of: {', '.join(COMMIT_POLICY_CI_MODES)}"
        raise ValueError(msg)
    return mode


def _ci_runner(table: Mapping[str, object]) -> str | None:
    if "runner" not in table:
        return None
    label = table["runner"]
    if not isinstance(label, str):
        msg = "manifest [ci].runner must be a string"
        raise TypeError(msg)
    if _RUNNER_LABEL.fullmatch(label) is None:
        msg = "manifest [ci].runner must be one GitHub Actions runner label, such as blacksmith-2vcpu-ubuntu-2404"
        raise ValueError(msg)
    return label


def _path_patterns(root: Path, table: Mapping[str, object], key: str) -> tuple[str, ...]:
    patterns = _string_list(table, key, label=f"manifest [exclude].{key}")
    return tuple(validate_excluded_path(root, pattern) for pattern in patterns)


def _rule_selectors(
    table: Mapping[str, object],
    key: str,
    *,
    discard_removed: bool,
) -> tuple[str, ...]:
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- avoid a manifest/rules import cycle.
        oxlint_ids,
    )

    selectors = _string_list(table, key, label=f"manifest [exclude].{key}")
    return tuple(
        dict.fromkeys(
            _validate_canonical_rule(canonical)
            for selector in selectors
            for canonical in oxlint_ids.canonical_selectors(selector)
            if not discard_removed or not _removed_rule_selector(canonical)
        )
    )


def validate_excluded_path(
    root: Path,  # ruff: ignore[unused-function-parameter] -- Preserve the public exclusion validator keyword.
    pattern: str,
) -> str:
    normalized = pattern.replace("\\", "/")
    if normalized.startswith(("/", "!")) or ".." in normalized.split("/"):
        msg = f"manifest exclusion pattern must be a repository-relative denylist pattern: {pattern}"
        raise ValueError(msg)
    if normalized in {".", "*", "**", "**/*"}:
        msg = f"manifest exclusion pattern is too broad: {pattern}"
        raise ValueError(msg)
    if normalized in {MANIFEST_NAME, f"**/{MANIFEST_NAME}"}:
        msg = "manifest exclusion cannot hide the Standards manifest"
        raise ValueError(msg)
    return normalized


def validate_excluded_rule(selector: str) -> str:
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- avoid a manifest/rules import cycle.
        oxlint_ids,
    )

    canonical = oxlint_ids.canonical_selectors(selector)
    if len(canonical) != 1:
        targets = ", ".join(canonical) or "no Oxlint rule"
        msg = f"{selector} now reports as {targets}; exclude the oxlint: selector instead"
        raise ValueError(msg)
    return _validate_canonical_rule(canonical[0])


def _validate_canonical_rule(selector: str) -> str:
    engine, separator, rule = selector.partition(":")
    if (
        not separator
        or engine not in {"ruff", "basedpyright", *_UpstreamRuleEngine, *_SARJ_RULE_ENGINES}
        or not rule
        or rule != rule.strip()
    ):
        msg = f"manifest rule exclusion must use a canonical engine:rule selector: {selector}"
        raise ValueError(msg)
    _validate_known_rule(engine, rule, selector)
    return selector


def _removed_rule_selector(selector: str) -> bool:
    from sarj_standards.libs.repository import (  # ruff: ignore[import-outside-top-level] -- avoid a manifest/ledger import cycle.
        ledger,
    )

    engine, separator, rule = selector.partition(":")
    if not separator or engine not in {*_SARJ_RULE_ENGINES, ledger.OXLINT}:
        return False
    kind = ledger.CODE if engine in _SARJ_RULE_ENGINES and re.fullmatch(r"SARJ[0-9]{3}", rule) else engine
    return (kind, rule) in _removed_rule_keys(ledger.load().retired)


@cache
def _removed_rule_keys(retired: tuple[object, ...]) -> frozenset[tuple[str, str]]:
    from sarj_standards.libs.repository import (  # ruff: ignore[import-outside-top-level] -- avoid a manifest/ledger import cycle.
        ledger,
    )

    return frozenset(
        (entry.kind, entry.id)
        for entry in retired
        if isinstance(entry, ledger.Retired) and entry.status is ledger.Status.REMOVED
    )


@cache
def _known_engine_rules(engine: str, rules: tuple[str, ...], codes: tuple[str, ...]) -> frozenset[str]:
    if engine == "python":
        from sarj_standards.libs.linting import (  # ruff: ignore[import-outside-top-level] -- avoid a manifest/policy import cycle.
            library_policy,
        )

        return frozenset((*rules, *codes, *(item.id for item in library_policy.CATALOG)))
    return frozenset((*rules, *codes))


@cache
def _known_sarj_oxlint_rules(rules: tuple[str, ...]) -> frozenset[str]:
    return frozenset(f"@sarj/{name}" for name in rules)


def _validate_known_rule(engine: str, rule: str, selector: str) -> None:
    from sarj_standards.libs.repository import (  # ruff: ignore[import-outside-top-level] -- avoid a manifest/ledger import cycle.
        ledger,
    )

    shipped = ledger.load()
    if engine in _SARJ_RULE_ENGINES:
        known = _known_engine_rules(engine, shipped.rules.get(engine, ()), shipped.codes.get(engine, ()))
        if rule not in known:
            msg = f"unknown Standards rule exclusion: {selector}"
            raise ValueError(msg)
        return
    try:
        upstream = _UpstreamRuleEngine(engine)
    except ValueError:
        return
    if upstream is not _UpstreamRuleEngine.OXLINT:
        _validate_source_tool_rule(upstream, rule, selector)
        return
    if rule.startswith("@sarj/"):
        known = _known_sarj_oxlint_rules(shipped.rules.get(ledger.OXLINT, ()))
    else:
        known = managed_oxlint_rules()
    if rule not in known:
        msg = f"unknown Standards rule exclusion: {selector}"
        raise ValueError(msg)


@cache
def managed_oxlint_rules() -> frozenset[str]:
    from sarj_standards.libs.rules import (  # ruff: ignore[import-outside-top-level] -- avoid a manifest/rules import cycle.
        oxlint_ids,
    )

    mapped = {target for targets in oxlint_ids.bundled().oxlint_ids.values() for target in targets}
    preset = (CONFIGS_DIR / "oxlint.strict.mts").read_text(encoding="utf-8")
    return frozenset({*mapped, *(match.group("rule") for match in _OXLINT_RULE_KEY.finditer(preset))})


def _validate_source_tool_rule(engine: _UpstreamRuleEngine, rule: str, selector: str) -> None:
    from sarj_standards.libs.linting import (  # ruff: ignore[import-outside-top-level] -- defer analyzer imports while adoption initializes.
        security_tools,
    )

    match engine:
        case _UpstreamRuleEngine.SHELLCHECK:
            valid = re.fullmatch(r"SC[0-9]{4}", rule) is not None
        case _UpstreamRuleEngine.SHFMT:
            valid = rule == "format"
        case _UpstreamRuleEngine.KNIP:
            valid = rule == "files"
        case _UpstreamRuleEngine.SQLFLUFF:
            from sarj_standards.libs.linting.sqlfluff_protocol import RULES  # ruff: ignore[import-outside-top-level] -- the opt-in adapter owns its upstream selectors.

            valid = rule in RULES
        case _UpstreamRuleEngine.STYLELINT:
            from sarj_standards.libs.linting.stylelint import RULES as STYLELINT_RULES  # ruff: ignore[import-outside-top-level] -- defer the CSS report adapter until its selector is used.

            valid = rule in STYLELINT_RULES or rule == "CssSyntaxError"
        case _UpstreamRuleEngine.CHECKOV:
            valid = rule in security_tools.CHECKOV_CHECKS
        case _UpstreamRuleEngine.OXLINT | _UpstreamRuleEngine.ZIZMOR:
            valid = rule in security_tools.ZIZMOR_RULES
        case _:
            assert_never(engine)
    if not valid:
        msg = f"unknown Standards rule exclusion: {selector}"
        raise ValueError(msg)


def _exclusion_overrides(
    root: Path,
    table: Mapping[str, object],
    *,
    discard_removed: bool,
) -> tuple[ExclusionOverride, ...]:
    values = list_field(table, "overrides")
    overrides: list[ExclusionOverride] = []
    for value in values:
        item = as_table(value)
        paths = _path_patterns(root, item, "paths")
        rules = _rule_selectors(item, "rules", discard_removed=discard_removed)
        reason = text_field(item, "reason")
        if not paths or not list_field(item, "rules") or reason is None or not reason.strip():
            msg = "each [[exclude.overrides]] entry must set non-empty paths, rules, and reason"
            raise ValueError(msg)
        if not rules:
            continue
        overrides.append(ExclusionOverride(paths, rules, reason))
    return tuple(overrides)


def _destinations[T: _Destinations](model: type[T], table: Mapping[str, object]) -> Result[T, str]:
    try:
        return Success(model.model_validate(table))
    except ValidationError as exc:
        return Failure(str(exc.errors()[0]["loc"][0]))


def _contained_dest(root: Path, key: _MobileDestKey, value: str) -> str:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        msg = f"manifest [dest].{key} must stay inside the repository root: {value}"
        raise ValueError(msg)
    try:
        (root / path).resolve().relative_to(root.resolve())
    except (OSError, ValueError) as exc:
        msg = f"manifest [dest].{key} escapes the repository root: {value}"
        raise ValueError(msg) from exc
    return value


def _verify_paths(root: Path, table: Mapping[str, object]) -> tuple[str, ...]:
    if "paths" not in table:
        return (".",)
    values = list_field(table, "paths")
    if not values or not all(isinstance(value, str) and value for value in values):
        msg = "manifest [verify].paths must be a non-empty list of non-empty strings"
        raise TypeError(msg)
    paths = tuple(value for value in values if isinstance(value, str))
    for value in paths:
        try:
            (root / value).resolve().relative_to(root.resolve())
        except ValueError as exc:
            msg = f"manifest [verify].paths entry escapes repository root: {value}"
            raise ValueError(msg) from exc
    return paths


def _relative_file(root: Path, table: Mapping[str, object], key: str) -> str | None:
    if key not in table:
        return None
    value = text_field(table, key)
    if value is None or not value.strip():
        msg = f"manifest [baseline].{key} must be a non-empty repository-relative path"
        raise TypeError(msg)
    normalized = value.replace("\\", "/")
    path = Path(normalized)
    if path.is_absolute() or ".." in path.parts or path.suffix != ".json":
        msg = f"manifest [baseline].{key} must be a repository-relative JSON path: {value}"
        raise ValueError(msg)
    try:
        (root / path).resolve().relative_to(root.resolve())
    except ValueError as exc:
        msg = f"manifest [baseline].{key} escapes repository root: {value}"
        raise ValueError(msg) from exc
    return path.as_posix()


def installed_versions() -> dict[str, str]:
    found = {LINT_CONFIGS: adopted_version()}
    for name in (*SIBLING_PACKAGES, "repo-standards"):
        installed = distribution_version(name)
        if installed is not None:
            found[name] = installed
    return found


def _peers_document() -> dict[str, JsonValue]:
    parsed = parse_json(PEERS_JSON.read_text(encoding="utf-8"))
    return parsed if isinstance(parsed, dict) else {}


def typescript_peers() -> dict[str, str]:
    return _pinned_peers(_peers_document())


def _pinned_peers(document: Mapping[str, object]) -> dict[str, str]:
    table = table_field(document, "peers")
    if not table:
        msg = f"{PEERS_JSON} must contain a `peers` object"
        raise TypeError(msg)
    return {name: pin for name, pin in table.items() if isinstance(pin, str)}


def typescript_installed_versions() -> tuple[str, ...]:
    document = _peers_document()
    platform = table_field(document, "platformPackages")
    installed: list[str] = []
    for name, pin in _pinned_peers(document).items():
        package, exact = name, pin
        if pin.startswith("npm:"):
            package, _, exact = pin.removeprefix("npm:").rpartition("@")
        binaries = [entry for entry in list_field(platform, name) if isinstance(entry, str)]
        installed.extend(f"{entry}@{exact}" for entry in (package, *binaries))
    return tuple(installed)


def typescript_overrides() -> dict[str, JsonValue]:
    overrides = _peers_document().get("npmOverrides")
    return dict(overrides) if isinstance(overrides, dict) else {}


def _vendor_sdk_boundaries_section(boundaries: VendorBoundaryOptions) -> str:
    vendor_lines = "".join(
        _array_field(_toml_string(vendor), paths) for vendor, paths in sorted(boundaries.vendors.items())
    )
    return f"\n[python.no-vendor-sdk-import-outside-adapter.vendors]\n{vendor_lines}"


def _exclusion_sections(manifest: Manifest) -> list[str]:
    sections: list[str] = []
    if manifest.excluded_paths or manifest.excluded_rules:
        paths = _array_field("paths", manifest.excluded_paths)
        rules = _array_field("rules", manifest.excluded_rules)
        sections.append(f"\n[exclude]\n{paths}{rules}")
    for override in manifest.exclusion_overrides:
        paths = _array_field("paths", override.paths)
        rules = _array_field("rules", override.rules)
        sections.append(f"\n[[exclude.overrides]]\n{paths}reason = {_toml_string(override.reason)}\n{rules}")
    return sections


def _array_field(key: str, values: tuple[str, ...]) -> str:
    rendered = tuple(_toml_string(value) for value in values)
    inline = f"{key} = [{', '.join(rendered)}]"
    if len(inline) <= _TOML_COLUMN_WIDTH:
        return f"{inline}\n"
    items = "".join(f"  {value},\n" for value in rendered)
    return f"{key} = [\n{items}]\n"


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def terraform_guard_contract_option(data: Mapping[str, object]) -> str | None:
    iac = _manifest_table(data, "iac")
    options = _manifest_table(iac, "no-terraform-guard-blocks")
    if not options:
        return None
    if set(options) != {"contracts"} or options["contracts"] != ".sarj-terraform-guards.json":
        message = "SARJ222 supports only its fixed immutable guard-contract manifest"
        raise ValueError(message)
    return ".sarj-terraform-guards.json"


def _terraform_module_summaries(data: Mapping[str, object]) -> bool:
    options = _manifest_table(_manifest_table(data, "iac"), "no-terraform-comments")
    if not options:
        return False
    match options:
        case {"module_summaries": bool() as value} if len(options) == 1:
            return value
        case _:
            message = "manifest [iac.no-terraform-comments] supports only boolean module_summaries"
            raise ValueError(message)


def _retained_feature_flags(data: Mapping[str, object]) -> FeatureFlagOptions | None:
    table = _manifest_table(_manifest_table(data, "python"), "no-retained-feature-flag")
    if not table:
        return None
    from sarj_python_lint.feature_flag_options import parse_feature_flag_options  # ruff: ignore[import-outside-top-level] -- manifests without these options do not load the Python engine.

    return parse_feature_flag_options(table)


def _vendor_sdk_boundaries(data: Mapping[str, object]) -> VendorBoundaryOptions | None:
    table = _manifest_table(_manifest_table(data, "python"), "no-vendor-sdk-import-outside-adapter")
    if not table:
        return None
    from sarj_python_lint.vendor_boundary_options import parse_vendor_boundary_options  # ruff: ignore[import-outside-top-level] -- manifests without these options do not load the Python engine.

    return parse_vendor_boundary_options(table)


def _clickhouse_single_statement_migration(data: Mapping[str, object]) -> ClickHouseMigrationOptions | None:
    table = _manifest_table(_manifest_table(data, "sql"), "clickhouse-single-statement-migration")
    if not table:
        return None
    from sarj_sql_lint.clickhouse_options import parse_clickhouse_migration_options  # ruff: ignore[import-outside-top-level] -- manifests without these options do not load the SQL engine.

    return parse_clickhouse_migration_options(table)


def terraform_output_contracts(data: Mapping[str, object]) -> tuple[TerraformOutputContract, ...]:
    return tuple(_OutputManifest.model_validate(data).iac.unused_module_outputs.external_outputs)


def terraform_internal_modules(data: Mapping[str, object]) -> tuple[str, ...]:
    return tuple(_OutputManifest.model_validate(data).iac.unused_module_outputs.internal_modules)
