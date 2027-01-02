from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- pinned local tools produce a committed projection.
import sys
import tempfile
from types import MappingProxyType
from typing import Annotated, ClassVar, Final, Literal, NewType

from pydantic import BaseModel, ConfigDict, Field, RootModel
import typer

from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.linting import duplicate_code, security_tools, stylelint
from sarj_standards.libs.linting.devops_tools import TOOLS
from sarj_standards.libs.linting.sqlfluff_protocol import SQLFLUFF_VERSION
from sarj_standards.libs.repository.rule_maintenance import SyncResult
from sarj_standards.libs.typed_containers import is_object_list


__run_by__ = "Makefile"

_CHECKOV_POLICIES: Final[Mapping[str, tuple[str, str]]] = MappingProxyType(
    {
        "CKV_GCP_114": (
            "Enforce public access prevention on Cloud Storage buckets",
            "gcp/GoogleStoragePublicAccessPrevention",
        ),
        "CKV_GCP_41": (
            "Avoid project-level Service Account User and Token Creator grants",
            "gcp/GoogleRoleServiceAccountUser",
        ),
        "CKV_GCP_95": ("Enable Redis authentication", "gcp/MemorystoreForRedisAuthEnabled"),
        "CKV_GCP_97": ("Encrypt Redis connections in transit", "gcp/MemorystoreForRedisInTransitEncryption"),
        "CKV_K8S_10": ("Declare container CPU requests", "k8s/CPURequests"),
        "CKV_K8S_12": ("Declare container memory requests", "k8s/MemoryRequests"),
        "CKV_K8S_13": ("Declare container memory limits", "k8s/MemoryLimits"),
        "CKV_K8S_155": (
            "Do not grant ClusterRoles write control over admission webhook configurations in YAML",
            "k8s/RbacControlWebhooks",
        ),
        "CKV_K8S_156": (
            "Do not grant ClusterRoles permission to approve CertificateSigningRequests in YAML",
            "k8s/RbacApproveCertificateSigningRequests",
        ),
        "CKV_K8S_158": (
            "Do not grant Roles or ClusterRoles the escalate verb in YAML",
            "k8s/RbacEscalateRoles",
        ),
        "CKV_K8S_16": ("Do not run privileged containers", "k8s/PrivilegedContainers"),
        "CKV_K8S_17": ("Do not share the host's process namespace", "k8s/ShareHostPID"),
        "CKV_K8S_18": ("Do not share the host's IPC namespace", "k8s/ShareHostIPC"),
        "CKV_K8S_19": ("Do not share the host network namespace in YAML", "k8s/SharedHostNetworkNamespace"),
        "CKV_K8S_20": ("Set allowPrivilegeEscalation to false on containers", "k8s/AllowPrivilegeEscalation"),
        "CKV_K8S_23": ("Require a non-root user for regular Linux containers in YAML", "k8s/RootContainers"),
        "CKV_K8S_25": ("Limit added Linux capabilities to NET_BIND_SERVICE in YAML", "k8s/AllowedCapabilities"),
        "CKV_K8S_26": ("Expose pods through a Service without reserving a host port", "k8s/HostPort"),
        "CKV_K8S_27": ("Do not mount the Docker socket", "k8s/DockerSocketVolume"),
        "CKV_K8S_30": ("Give containers a security context", "k8s/ContainerSecurityContext"),
        "CKV_K8S_31": ("Require a seccomp profile on Linux containers in YAML", "k8s/Seccomp"),
        "CKV_K8S_37": ("Drop all Linux capabilities", "k8s/MinimizeCapabilities"),
        "CKV_K8S_39": ("Do not add the SYS_ADMIN capability", "k8s/AllowedCapabilitiesSysAdmin"),
        "CKV_K8S_42": (
            "Bind roles to a dedicated ServiceAccount instead of the namespace's default ServiceAccount",
            "k8s/DefaultServiceAccountBinding",
        ),
        "CKV_K8S_43": ("Pin deployed container images by digest", "k8s/ImageDigest"),
        "CKV_K8S_49": (
            "List the API groups, resources and verbs a Role or ClusterRole needs without wildcards",
            "k8s/WildcardRoles",
        ),
    }
)
_DESTINATION: Final = Path("apps/docs/src/generated/third-party-rules.v1.json")
_NODE_PROJECTION: Final = Path("packages/typescript/scripts/project-oxlint-rules.ts")
_REACT_DOCTOR_PROJECTION: Final = Path("apps/docs/scripts/project-react-doctor-rules.ts")
_MOBILE_CONFIG_ROOT: Final = Path("packages/standards/src/sarj_standards/configs")
_RUFF_CONFIGS: Final = MappingProxyType(
    {
        "application": Path("packages/standards/src/sarj_standards/configs/ruff.strict.toml"),
        "standard": Path("packages/standards/src/sarj_standards/configs/ruff.strict.toml"),
    }
)
_RUFF_CONTEXTS: Final = (
    ("source-python", "Python source", "src/example.py"),
    ("test-python", "Python tests", "tests/test_example.py"),
    ("script-python", "Python scripts", "scripts/example.py"),
    ("main-python", "Python CLI entry point", "src/__main__.py"),
    ("cli-python", "Python CLI modules", "src/cli/example.py"),
)
_ENABLED_RULE_RE: Final = re.compile(r"^\s*[^()]+\s\(([^()]+)\),$")
_ENABLED_NAMED_RULE_RE: Final = re.compile(r"^\s*([a-z][a-z0-9-]+),$")
_DETEKT_RULE_SETS: Final = frozenset(
    {
        "comments",
        "complexity",
        "coroutines",
        "empty-blocks",
        "exceptions",
        "naming",
        "performance",
        "potential-bugs",
        "style",
    }
)

type TypeScriptBuild = Literal["required", "prepared"]
type ProfileName = Literal["application", "standard"]
type ProviderEngine = Literal[
    "checkov",
    "deptry",
    "detekt",
    "devops",
    "jscpd",
    "knip",
    "ktlint",
    "mobsfscan",
    "oxlint",
    "react-doctor",
    "ruff",
    "sqlfluff",
    "stylelint",
    "swiftformat",
    "swiftlint",
    "zizmor",
]
type ProjectionScope = Literal["complete", "config-explicit", "provider-only"]
RuleId = NewType("RuleId", str)
DisplayRuleId = NewType("DisplayRuleId", str)
ContextId = NewType("ContextId", str)


class _MobileToolVersions(RootModel[dict[str, str]]):
    pass


class _FrozenModel(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid",
        frozen=True,
        validate_by_name=True,
        validate_by_alias=True,
        strict=True,
    )


class _Context(_FrozenModel):
    id: ContextId
    label: str
    level: Literal["error", "warning"]


class _Profile(_FrozenModel):
    name: ProfileName
    contexts: tuple[_Context, ...]


class _Provider(_FrozenModel):
    id: str
    label: str
    engine: ProviderEngine
    package: str
    version: str
    homepage: str
    projection_scope: ProjectionScope = Field(
        default="complete",
        validation_alias="projectionScope",
        serialization_alias="projectionScope",
    )


class _Rule(_FrozenModel):
    key: str
    provider: str
    id: RuleId
    display_id: DisplayRuleId = Field(
        validation_alias="displayId",
        serialization_alias="displayId",
    )
    summary: str
    docs_url: str = Field(validation_alias="docsUrl", serialization_alias="docsUrl")
    family: str | None
    autofix: Literal["always", "available", "none", "sometimes"]
    has_suggestions: bool = Field(
        validation_alias="hasSuggestions",
        serialization_alias="hasSuggestions",
    )
    profiles: tuple[_Profile, ...]


class _OxlintProjection(_FrozenModel):
    providers: tuple[_Provider, ...]
    rules: tuple[_Rule, ...]


class _RuffMetadata(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True, strict=True)

    code: str | None
    name: str
    summary: str
    linter: str | None
    fix_availability: str


class _ReactDoctorProjection(_FrozenModel):
    rules: tuple[_Rule, ...]


class _Peers(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True, strict=True)

    peers: Mapping[str, str]


class _CatalogArtifact(_FrozenModel):
    schema_version: Literal[1] = Field(
        validation_alias="schemaVersion",
        serialization_alias="schemaVersion",
    )
    profiles: tuple[ProfileName, ProfileName]
    providers: tuple[_Provider, ...]
    rules: tuple[_Rule, ...]


class _RuffMetadataList(RootModel[tuple[_RuffMetadata, ...]]):
    pass


@dataclass(frozen=True, slots=True)
class _RuffProjection:
    provider: _Provider
    rules: tuple[_Rule, ...]


@dataclass(frozen=True, slots=True)
class _MobileProviderSpec:
    id: str
    label: str
    engine: ProviderEngine
    package: str
    homepage: str
    projection_scope: ProjectionScope


@dataclass(frozen=True, slots=True)
class _ToolProjection:
    providers: tuple[_Provider, ...]
    rules: tuple[_Rule, ...]


def parse_enabled_ruff_rules(settings: str) -> frozenset[str]:
    inside = False
    codes: set[str] = set()
    for line in settings.splitlines():
        if line == "linter.rules.enabled = [":
            inside = True
            continue
        if inside and line == "]":
            return frozenset(codes)
        match = (_ENABLED_RULE_RE.match(line) or _ENABLED_NAMED_RULE_RE.match(line)) if inside else None
        if match is not None:
            codes.add(match.group(1))
    msg = "Ruff settings omitted linter.rules.enabled"
    raise ValueError(msg)


def build(root: Path, *, typescript_build: TypeScriptBuild = "required") -> _CatalogArtifact:
    resolved = root.resolve()
    node = _required_tool("node")
    ruff = _required_tool("ruff")
    deptry = _required_tool("deptry")
    if typescript_build == "required":
        npm = _required_tool("npm")
        _run((npm, "run", "build", "--silent"), cwd=resolved / "packages/typescript")
    oxlint = _oxlint_projection(resolved, node)
    react_doctor = _react_doctor_projection(resolved, node)
    ruff_projection = _ruff_projection(resolved, ruff)
    deptry_projection = _deptry_projection(resolved, deptry)
    supplemental = (
        _mobile_projections(resolved),
        _security_projections(),
        _duplicate_code_projection(),
        _application_modules_projection(),
        _embedded_sql_projection(),
        _stylesheet_projection(resolved),
    )
    rules = (
        *oxlint.rules,
        *react_doctor.rules,
        *ruff_projection.rules,
        *deptry_projection.rules,
        *(rule for projection in supplemental for rule in projection.rules),
    )
    providers = (
        *oxlint.providers,
        _react_doctor_provider(resolved),
        ruff_projection.provider,
        deptry_projection.provider,
        *(provider for projection in supplemental for provider in projection.providers),
        *_devops_providers(),
    )
    included_providers = {rule.provider for rule in rules} | {
        provider.id for provider in providers if provider.projection_scope == "provider-only"
    }
    return _CatalogArtifact(
        schema_version=1,
        profiles=("application", "standard"),
        providers=tuple(
            sorted((provider for provider in providers if provider.id in included_providers), key=lambda item: item.id)
        ),
        rules=tuple(sorted(rules, key=lambda item: item.key)),
    )


def _devops_providers() -> tuple[_Provider, ...]:
    projects = (
        ("helm", "Helm", "https://helm.sh/docs/helm/helm_lint/"),
        ("kubeconform", "Kubeconform", "https://github.com/yannh/kubeconform"),
        ("kube-linter", "KubeLinter", "https://github.com/stackrox/kube-linter"),
        ("shfmt", "shfmt", "https://github.com/mvdan/sh"),
        ("shellcheck", "ShellCheck", "https://www.shellcheck.net/"),
        ("actionlint", "actionlint", "https://github.com/rhysd/actionlint"),
        ("hadolint", "Hadolint", "https://github.com/hadolint/hadolint"),
        ("terraform", "Terraform", "https://developer.hashicorp.com/terraform/cli/commands/validate"),
        ("tflint", "TFLint", "https://github.com/terraform-linters/tflint"),
    )
    return tuple(
        _Provider(
            id=name,
            label=label,
            engine="devops",
            package=name,
            version=TOOLS[name].version,
            homepage=homepage,
            projection_scope="provider-only",
        )
        for name, label, homepage in projects
    )


def _required_tool(name: str) -> str:
    executable = shutil.which(name)
    if executable is None:
        msg = f"cannot generate third-party catalog: {name} is not installed"
        raise RuntimeError(msg)
    return executable


def render(root: Path, *, typescript_build: TypeScriptBuild = "required") -> str:
    return render_catalog(build(root, typescript_build=typescript_build).model_dump(mode="json", by_alias=True))


def render_catalog(catalog: Mapping[str, object]) -> str:
    fields = ",\n".join(f"{_compact(name)}:{_one_entry_per_line(catalog[name])}" for name in sorted(catalog))
    return f"{{{fields}}}\n"


def _one_entry_per_line(value: object) -> str:
    if not is_object_list(value):
        return _compact(value)
    entries = ",\n".join(map(_compact, value))
    return f"[\n{entries}\n]"


def _compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def sync(root: Path, *, check: bool, typescript_build: TypeScriptBuild = "required") -> SyncResult:
    resolved = root.resolve()
    destination = resolved / _DESTINATION
    expected = render(resolved, typescript_build=typescript_build)
    current = destination.read_text(encoding="utf-8") if destination.is_file() else ""
    if current == expected:
        return SyncResult(0, "ok: third-party-rules.v1.json matches resolved tool policy")
    if check:
        return SyncResult(1, "drift: third-party-rules.v1.json differs; rerun with --sync")
    from sarj_standards.libs.adoption import transaction  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.

    transaction.atomic_write_text(resolved, destination, expected)
    return SyncResult(0, "updated: third-party-rules.v1.json")


def main() -> int:
    app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)

    @app.command(help="synchronize the generated third-party rule catalog")
    def run(
        *,
        root: Annotated[Path, typer.Option("--root")] = Path(),
        check: Annotated[bool, typer.Option("--check")] = False,
        synchronize: Annotated[bool, typer.Option("--sync")] = False,
        typescript_built: Annotated[
            bool, typer.Option("--typescript-built", help="reuse the TypeScript build completed by the caller")
        ] = False,
    ) -> None:
        if check == synchronize:
            msg = "choose exactly one of --check or --sync"
            raise typer.BadParameter(msg)
        typescript_build: TypeScriptBuild = "prepared" if typescript_built else "required"
        result = sync(root, check=check, typescript_build=typescript_build)
        sys.stdout.write(f"{result.message}\n")
        raise typer.Exit(result.status)

    app()
    return 0


def _run(argv: tuple[str, ...], *, cwd: Path) -> str:
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- resolved tools and fixed argv.
        argv,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return completed.stdout


def _oxlint_projection(root: Path, node: str) -> _OxlintProjection:
    output = _run((node, str(root / _NODE_PROJECTION)), cwd=root)
    return _OxlintProjection.model_validate_json(output)


def _react_doctor_projection(root: Path, node: str) -> _ReactDoctorProjection:
    output = _run((node, str(root / _REACT_DOCTOR_PROJECTION)), cwd=root)
    return _ReactDoctorProjection.model_validate_json(output)


def _deptry_projection(root: Path, executable: str) -> _RuffProjection:
    output = _run((executable, "--version"), cwd=root).strip()
    match = re.fullmatch(r"deptry (?P<version>[0-9][0-9A-Za-z.\-+]*)", output)
    if match is None:
        msg = f"cannot parse Deptry version: {output!r}"
        raise ValueError(msg)
    provider = _Provider(
        id="deptry",
        label="Deptry",
        engine="deptry",
        package="deptry",
        version=match.group("version"),
        homepage="https://deptry.com/",
    )
    summaries = {
        "DEP001": "Imported module is missing from declared dependencies.",
        "DEP002": "Declared dependency is unused by importable project code.",
        "DEP003": "Imported module is available only through a transitive dependency.",
    }
    contexts = tuple(
        _Context(id=ContextId(id_), label=label, level="warning")
        for id_, label, _path in _RUFF_CONTEXTS
        if id_ != "test-python"
    )
    profiles = tuple(_Profile(name=name, contexts=contexts) for name in ("application", "standard"))
    rules = tuple(
        _Rule(
            key=f"deptry:{code}",
            provider="deptry",
            id=RuleId(code),
            display_id=DisplayRuleId(code),
            summary=summary,
            docs_url=f"https://deptry.com/rules-violations/#{code.casefold()}",
            family="dependencies",
            autofix="none",
            has_suggestions=False,
            profiles=profiles,
        )
        for code, summary in summaries.items()
    )
    return _RuffProjection(provider, rules)


def _react_doctor_provider(root: Path) -> _Provider:
    peers = _Peers.model_validate_json(
        (root / "packages/standards/src/sarj_standards/configs/typescript.peers.json").read_text(encoding="utf-8")
    ).peers
    return _Provider(
        id="react-doctor",
        label="React Doctor",
        engine="react-doctor",
        package="oxlint-plugin-react-doctor",
        version=peers["oxlint-plugin-react-doctor"],
        homepage="https://react.doctor/",
    )


def _mobile_projections(root: Path) -> _ToolProjection:
    config_root = root / _MOBILE_CONFIG_ROOT
    versions = _MobileToolVersions.model_validate_json(
        (config_root / "mobile-tools.versions.json").read_text(encoding="utf-8"), strict=True
    ).root
    provider_specs = (
        _MobileProviderSpec("detekt", "Detekt", "detekt", "detekt", "https://detekt.dev/", "config-explicit"),
        _MobileProviderSpec(
            "ktlint", "ktlint", "ktlint", "ktlint", "https://ktlint.github.io/ktlint/", "config-explicit"
        ),
        _MobileProviderSpec(
            "mobsfscan", "mobsfscan", "mobsfscan", "mobsfscan", "https://github.com/MobSF/mobsfscan", "provider-only"
        ),
        _MobileProviderSpec(
            "swiftformat",
            "SwiftFormat",
            "swiftformat",
            "swiftformat",
            "https://github.com/nicklockwood/SwiftFormat",
            "provider-only",
        ),
        _MobileProviderSpec(
            "swiftlint", "SwiftLint", "swiftlint", "swiftlint", "https://realm.github.io/SwiftLint/", "config-explicit"
        ),
    )
    providers = tuple(
        _Provider(
            id=spec.id,
            label=spec.label,
            engine=spec.engine,
            package=spec.package,
            version=versions[spec.package],
            homepage=spec.homepage,
            projection_scope=spec.projection_scope,
        )
        for spec in provider_specs
    )
    swiftlint_ids = _yaml_list_values(config_root / "swiftlint.strict.yml", ("opt_in_rules", "analyzer_rules"))
    ktlint_ids = _enabled_ktlint_rules(config_root / "ktlint.strict.editorconfig")
    detekt_ids = _enabled_detekt_rules(config_root / "detekt.strict.yml")
    rules = (
        *(
            _mobile_rule(
                provider="swiftlint",
                rule_id=RuleId(rule_id),
                display_id=DisplayRuleId(rule_id),
                context_label="Swift source",
                context_id=ContextId("swift-source"),
            )
            for rule_id in swiftlint_ids
        ),
        *(
            _mobile_rule(
                provider="ktlint",
                rule_id=RuleId(rule_id),
                display_id=DisplayRuleId(rule_id),
                context_label="Kotlin source",
                context_id=ContextId("kotlin-source"),
            )
            for rule_id in ktlint_ids
        ),
        *(
            _mobile_rule(
                provider="detekt",
                rule_id=RuleId(rule_id),
                display_id=DisplayRuleId(rule_id),
                context_label="Kotlin source",
                context_id=ContextId("kotlin-source"),
            )
            for rule_id in detekt_ids
        ),
    )
    return _ToolProjection(providers, tuple(rules))


def _security_projections() -> _ToolProjection:
    providers = (
        _Provider(
            id="checkov",
            label="Checkov",
            engine="checkov",
            package="checkov",
            version=security_tools.VERSIONS["checkov"],
            homepage="https://www.checkov.io/",
            projection_scope="config-explicit",
        ),
        _Provider(
            id="zizmor",
            label="zizmor",
            engine="zizmor",
            package="zizmor",
            version=security_tools.VERSIONS["zizmor"],
            homepage="https://docs.zizmor.sh/",
            projection_scope="provider-only",
        ),
    )
    rules: list[_Rule] = []
    for code in sorted(security_tools.CHECKOV_CHECKS):
        summary, source = _CHECKOV_POLICIES[code]
        framework = "kubernetes" if code.startswith("CKV_K8S_") else "terraform"
        level = (
            "error"
            if code in security_tools.CHECKOV_ERROR_CHECKS | security_tools.LINUX_CONTAINER_CHECKS
            else "warning"
        )
        frameworks = (framework, "terraform") if code in {"CKV_K8S_42", "CKV_K8S_49"} else (framework,)
        contexts = tuple(_Context(id=ContextId(item), label=item.title(), level=level) for item in frameworks)
        if code in {"CKV_K8S_20", "CKV_K8S_37"}:
            contexts = (
                _Context(id=ContextId("kubernetes"), label="Kubernetes", level="error"),
                _Context(id=ContextId("terraform"), label="Terraform", level="warning"),
            )
        rules.append(
            _Rule(
                key=f"checkov:{code}",
                provider="checkov",
                id=RuleId(code),
                display_id=DisplayRuleId(code),
                summary=summary,
                docs_url=f"https://github.com/bridgecrewio/checkov/blob/{security_tools.VERSIONS['checkov']}/checkov/{framework}/checks/resource/{source}.py",
                family="security",
                autofix="none",
                has_suggestions=False,
                profiles=tuple(_Profile(name=name, contexts=contexts) for name in ("application", "standard")),
            )
        )
    return _ToolProjection(providers, tuple(rules))


def _duplicate_code_projection() -> _ToolProjection:
    provider = _Provider(
        id=duplicate_code.SOURCE,
        label="jscpd",
        engine="jscpd",
        package="jscpd",
        version=TOOLS[duplicate_code.SOURCE].version,
        homepage="https://github.com/kucherenko/jscpd",
    )
    context = _Context(id=ContextId("source"), label="Non-test source", level="warning")
    rule = _Rule(
        key=f"{duplicate_code.SOURCE}:{duplicate_code.RULE}",
        provider=duplicate_code.SOURCE,
        id=RuleId(duplicate_code.RULE),
        display_id=DisplayRuleId(duplicate_code.RULE),
        summary=f"Source block of at least {duplicate_code.MIN_TOKENS} tokens is repeated elsewhere in the repository.",
        docs_url="https://github.com/kucherenko/jscpd#readme",
        family="maintainability",
        autofix="none",
        has_suggestions=False,
        profiles=tuple(_Profile(name=name, contexts=(context,)) for name in ("application", "standard")),
    )
    return _ToolProjection((provider,), (rule,))


def _application_modules_projection() -> _ToolProjection:
    provider = _Provider(
        id="knip",
        label="Knip",
        engine="knip",
        package="knip",
        version=TOOLS["knip"].version,
        homepage="https://knip.dev/",
        projection_scope="config-explicit",
    )
    context = _Context(id=ContextId("application-source"), label="Declared application source", level="warning")
    rule = _Rule(
        key="knip:files",
        provider="knip",
        id=RuleId("files"),
        display_id=DisplayRuleId("files"),
        summary="Opt-in production-mode evidence that an authored module has no configured application entry-point owner.",
        docs_url="https://knip.dev/features/production-mode",
        family="maintainability",
        autofix="none",
        has_suggestions=False,
        profiles=tuple(_Profile(name=name, contexts=(context,)) for name in ("application", "standard")),
    )
    return _ToolProjection((provider,), (rule,))


class _StylesheetRuleOptions(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)

    severity: Literal["error", "warning"] | None = None


type _StylesheetRulePrimary = bool | int | str | list[str] | dict[str, list[str]]


class _StylesheetConfig(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)

    default_severity: Literal["error", "warning"] = Field(alias="defaultSeverity")
    rules: Mapping[str, _StylesheetRulePrimary | tuple[_StylesheetRulePrimary, _StylesheetRuleOptions]]

    def level(self, rule: str) -> Literal["error", "warning"]:
        definition = self.rules[rule]
        if isinstance(definition, tuple) and definition[1].severity is not None:
            return definition[1].severity
        return self.default_severity


def _stylesheet_projection(root: Path) -> _ToolProjection:
    config = _StylesheetConfig.model_validate_json(
        (root / _MOBILE_CONFIG_ROOT / "stylelint.strict.json").read_text(encoding="utf-8")
    )
    version = manifest.typescript_peers()["stylelint"]
    provider = _Provider(
        id="stylelint",
        label="Stylelint",
        engine="stylelint",
        package="stylelint",
        version=version,
        homepage="https://stylelint.io/",
        projection_scope="config-explicit",
    )
    custom = _Provider(
        id="sarj-css",
        label="Sarj CSS",
        engine="stylelint",
        package="@sarj/eslint-plugin",
        version=manifest.typescript_peers()["@sarj/eslint-plugin"],
        homepage="https://github.com/sarj-ai/code-standards",
        projection_scope="config-explicit",
    )
    rules = tuple(
        _Rule(
            key=f"{'sarj-css' if rule.startswith('@sarj/') else 'stylelint'}:{rule}",
            provider="sarj-css" if rule.startswith("@sarj/") else "stylelint",
            id=RuleId(rule),
            display_id=DisplayRuleId(rule),
            summary=summary,
            docs_url=(
                "https://github.com/sarj-ai/code-standards/tree/main/plugins/sarj-skills/skills/lint-rule-generator/references/modern-web-guidance.md"
                if rule.startswith("@sarj/")
                else f"https://stylelint.io/user-guide/rules/{rule}/"
            ),
            family="correctness",
            autofix=(
                "available"
                if rule
                in {
                    "@sarj/no-dead-vendor-property",
                    "@sarj/prefer-axis-shorthand",
                    "color-function-alias-notation",
                    "function-calc-no-unspaced-operator",
                    "media-feature-range-notation",
                    "property-no-vendor-prefix",
                }
                else "none"
            ),
            has_suggestions=False,
            profiles=tuple(
                _Profile(
                    name=name,
                    contexts=(
                        _Context(id=ContextId("source-css"), label="Selected CSS sources", level=config.level(rule)),
                    ),
                )
                for name in ("application", "standard")
            ),
        )
        for rule, summary in stylelint.RULES.items()
    )
    return _ToolProjection((provider, custom), rules)


def _embedded_sql_projection() -> _ToolProjection:
    provider = _Provider(
        id="sqlfluff",
        label="SQLFluff",
        engine="sqlfluff",
        package="sqlfluff",
        version=SQLFLUFF_VERSION,
        homepage="https://www.sqlfluff.com/",
        projection_scope="config-explicit",
    )
    context = _Context(id=ContextId("embedded-python-sql"), label="Proven static psycopg SQL", level="error")
    rules = tuple(
        _Rule(
            key=f"sqlfluff:{rule}",
            provider="sqlfluff",
            id=RuleId(rule),
            display_id=DisplayRuleId(rule),
            summary=summary,
            docs_url=f"https://docs.sqlfluff.com/en/{SQLFLUFF_VERSION}/reference/rules/{section}#{rule.lower()}",
            family="correctness",
            autofix="none",
            has_suggestions=False,
            profiles=tuple(_Profile(name=name, contexts=(context,)) for name in ("application", "standard")),
        )
        for rule, section, summary in (
            ("AL08", "aliasing", "Column aliases are unique within each SELECT clause."),
            ("AM07", "ambiguous", "Set expressions have matching known column counts."),
            ("AM08", "ambiguous", "Joins declare their condition or use an explicit CROSS JOIN."),
        )
    )
    return _ToolProjection((provider,), rules)


def _mobile_rule(
    *, provider: ProviderEngine, rule_id: RuleId, display_id: DisplayRuleId, context_label: str, context_id: ContextId
) -> _Rule:
    match provider:
        case "detekt":
            family, name = rule_id.split(":", maxsplit=1)
            docs_url = f"https://detekt.dev/docs/1.23.8/rules/{family}/#{name.lower()}"
        case "ktlint":
            docs_url = "https://ktlint.github.io/ktlint/2.0.0/rules/standard/"
        case _:
            docs_url = f"https://realm.github.io/SwiftLint/{rule_id}.html"
    context = _Context(id=context_id, label=context_label, level="error")
    return _Rule(
        key=f"{provider}:{rule_id}",
        provider=provider,
        id=rule_id,
        display_id=display_id,
        summary="Explicitly enabled by the canonical strict mobile configuration.",
        docs_url=docs_url,
        family=rule_id.split(":", maxsplit=1)[0] if ":" in rule_id else None,
        autofix="available" if provider == "ktlint" else "none",
        has_suggestions=False,
        profiles=tuple(_Profile(name=profile, contexts=(context,)) for profile in ("application", "standard")),
    )


def _yaml_list_values(path: Path, keys: tuple[str, ...]) -> tuple[str, ...]:
    selected: set[str] = set()
    wanted = frozenset(keys)
    active = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.partition("#")[0].rstrip()
        if line and not line.startswith(" "):
            active = line.removesuffix(":") in wanted
            continue
        if active and (match := re.match(r"^\s+-\s+([a-z0-9_]+)\s*$", line)) is not None:
            selected.add(match.group(1))
    return tuple(sorted(selected))


def _enabled_ktlint_rules(path: Path) -> tuple[str, ...]:
    enabled: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if (match := re.match(r"^ktlint_standard_([^= ]+)\s*=\s*enabled\s*$", line)) is not None:
            enabled.add(f"standard:{match.group(1)}")
    return tuple(sorted(enabled))


def _enabled_detekt_rules(path: Path) -> tuple[str, ...]:
    selected: set[str] = set()
    current_set: str | None = None
    set_active = False
    current_rule: str | None = None
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.partition("#")[0].rstrip()
        if (match := re.match(r"^([a-z][a-z-]+):\s*$", line)) is not None:
            current_set = match.group(1) if match.group(1) in _DETEKT_RULE_SETS else None
            set_active = False
            current_rule = None
        elif current_set is not None and (match := re.match(r"^  ([A-Z][A-Za-z0-9]+):\s*$", line)) is not None:
            current_rule = match.group(1)
        elif current_set is not None and current_rule is None and re.match(r"^  active:\s*true\s*$", line):
            set_active = True
        elif (
            current_set is not None
            and current_rule is not None
            and re.match(r"^    active:\s*true\s*$", line)
            and set_active
        ):
            selected.add(f"{current_set}:{current_rule}")
    return tuple(sorted(selected))


def _ruff_projection(root: Path, ruff: str) -> _RuffProjection:
    output = _run((ruff, "rule", "--all", "--output-format", "json"), cwd=root)
    metadata = parse_ruff_metadata(output)

    contexts_by_rule = _resolved_ruff_contexts(root, ruff)

    rules: list[_Rule] = []
    for code, profile_contexts in sorted(contexts_by_rule.items()):
        try:
            item = metadata[code]
        except KeyError as exc:
            msg = f"enabled Ruff rule {code} is absent from installed metadata"
            raise ValueError(msg) from exc
        if not item.name:
            msg = f"Ruff metadata for {code} lacks a rule name"
            raise ValueError(msg)
        if not item.summary:
            msg = f"Ruff metadata for {code} lacks a summary"
            raise ValueError(msg)
        if item.code is not None and not item.linter:
            msg = f"Ruff metadata for {code} lacks a linter family"
            raise ValueError(msg)
        if not item.fix_availability:
            msg = f"Ruff metadata for {code} lacks required public fields"
            raise ValueError(msg)
        rules.append(
            _Rule(
                key=f"ruff:{code}",
                provider="ruff",
                id=RuleId(code),
                display_id=DisplayRuleId(code),
                summary=item.summary,
                docs_url=f"https://docs.astral.sh/ruff/rules/{item.name}/",
                family=item.linter,
                autofix=_ruff_autofix(item.fix_availability),
                has_suggestions=False,
                profiles=tuple(
                    _Profile(name=_profile_name(profile), contexts=tuple(contexts))
                    for profile, contexts in sorted(profile_contexts.items())
                ),
            )
        )
    version = _run((ruff, "--version"), cwd=root).strip().removeprefix("ruff ")
    provider = _Provider(
        id="ruff",
        label="Ruff",
        engine="ruff",
        package="ruff",
        version=version,
        homepage="https://docs.astral.sh/ruff/",
    )
    return _RuffProjection(provider, tuple(rules))


def parse_ruff_metadata(output: str) -> dict[str, _RuffMetadata]:
    metadata_values = _RuffMetadataList.model_validate_json(output).root
    return {value.code or value.name: value for value in metadata_values}


def _resolved_ruff_contexts(root: Path, ruff: str) -> dict[str, dict[str, list[_Context]]]:
    contexts_by_rule: dict[str, dict[str, list[_Context]]] = {}
    with tempfile.TemporaryDirectory(prefix="sarj-third-party-") as temporary:
        temporary_root = Path(temporary)
        for _, _, relative in _RUFF_CONTEXTS:
            path = temporary_root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        for profile, relative_config in sorted(_RUFF_CONFIGS.items()):
            config = root / relative_config
            for context_id, context_label, relative in _RUFF_CONTEXTS:
                settings = _run(
                    (ruff, "check", "--show-settings", "--config", str(config), str(temporary_root / relative)),
                    cwd=root,
                )
                for code in parse_enabled_ruff_rules(settings):
                    contexts_by_rule.setdefault(code, {}).setdefault(profile, []).append(
                        _Context(id=ContextId(context_id), label=context_label, level="error")
                    )
    return contexts_by_rule


def _ruff_autofix(availability: str) -> Literal["always", "available", "none", "sometimes"]:
    normalized = availability.lower()
    match normalized:
        case "always" | "available" | "none" | "sometimes":
            return normalized
        case _:
            msg = f"unknown Ruff fix availability: {availability}"
            raise ValueError(msg)


def _profile_name(value: str) -> ProfileName:
    if value == "application":
        return "application"
    if value == "standard":
        return "standard"
    msg = f"unknown profile name: {value}"
    raise ValueError(msg)


if __name__ == "__main__":
    raise SystemExit(main())
