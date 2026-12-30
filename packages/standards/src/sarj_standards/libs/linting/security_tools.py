from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shlex
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, Literal
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, RootModel
import yaml

from sarj_standards.libs.diagnostics import Diagnostic, Location, Severity, SourceDocument
from sarj_standards.libs.linting.kubernetes_context import POD_SPEC_PATHS
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


SecurityTool = Literal["zizmor", "checkov"]
VERSIONS: Final[Mapping[SecurityTool, str]] = MappingProxyType({"zizmor": "1.33.1", "checkov": "3.4.16"})
TOOLS: Final[tuple[SecurityTool, ...]] = ("zizmor", "checkov")
TERRAFORM_CHECKS: Final = ("CKV_GCP_114", "CKV_GCP_41", "CKV_GCP_95", "CKV_GCP_97")
YAML_ONLY_CHECKS: Final = frozenset(
    {"CKV_K8S_19", "CKV_K8S_23", "CKV_K8S_25", "CKV_K8S_26", "CKV_K8S_155", "CKV_K8S_156", "CKV_K8S_158"}
)
CHECKOV_ERROR_CHECKS: Final = YAML_ONLY_CHECKS | frozenset(
    {"CKV_K8S_16", "CKV_K8S_17", "CKV_K8S_18", "CKV_K8S_27", "CKV_K8S_39", "CKV_K8S_42", "CKV_K8S_49"}
)
LINUX_CONTAINER_CHECKS: Final = frozenset({"CKV_K8S_20", "CKV_K8S_31", "CKV_K8S_37"})
_CHECKOV_HELP: Final = MappingProxyType(
    {
        "CKV_K8S_155": "Remove create, update, and patch access on admission webhook configurations, or restrict it to a dedicated cluster operator with a documented skip.",
        "CKV_K8S_156": "Remove certificatesigningrequests/approval or signers approve access so workloads cannot mint arbitrary client certificates.",
        "CKV_K8S_158": "Remove the escalate verb on roles and clusterroles and grant only the specific permissions the workload needs.",
        "CKV_K8S_19": "Remove hostNetwork or set it to false and route traffic through pod networking and a Service.",
        "CKV_K8S_20": "Set securityContext.allowPrivilegeEscalation to false on every Linux container, including init containers.",
        "CKV_K8S_23": "Set securityContext.runAsNonRoot to true on the pod or each container and remove root overrides.",
        "CKV_K8S_25": "Drop ALL capabilities and add back only NET_BIND_SERVICE if the container needs a low port.",
        "CKV_K8S_26": "Remove hostPort and route traffic to the pod through a Service.",
        "CKV_K8S_31": "Set securityContext.seccompProfile.type to RuntimeDefault on the pod or every Linux container and remove Unconfined overrides.",
        "CKV_K8S_37": "Set securityContext.capabilities.drop to [ALL] on every Linux container, including init containers.",
        "CKV_K8S_42": "Bind the role to a dedicated ServiceAccount and assign it to the pods that need it.",
    }
)
_POD_HARDENING_CHECKS: Final = LINUX_CONTAINER_CHECKS | {"CKV_K8S_30"}
_COMPLETE_POD_CHECKS: Final = _POD_HARDENING_CHECKS | {"CKV_K8S_10", "CKV_K8S_12", "CKV_K8S_13", "CKV_K8S_43"}
KUBERNETES_CHECKS: Final = tuple(sorted(CHECKOV_ERROR_CHECKS | _COMPLETE_POD_CHECKS))
CHECKOV_CHECKS: Final = frozenset((*TERRAFORM_CHECKS, *KUBERNETES_CHECKS))
ZIZMOR_RULES: Final = frozenset(
    {
        "adhoc-packages",
        "anonymous-definition",
        "archived-uses",
        "artipacked",
        "bot-conditions",
        "cache-poisoning",
        "concurrency-limits",
        "dangerous-triggers",
        "dependabot-cooldown",
        "dependabot-execution",
        "excessive-permissions",
        "forbidden-uses",
        "github-app",
        "github-env",
        "hardcoded-container-credentials",
        "impostor-commit",
        "insecure-commands",
        "insecure-url-scheme",
        "known-vulnerable-actions",
        "misfeature",
        "obfuscation",
        "overprovisioned-secrets",
        "ref-confusion",
        "ref-version-mismatch",
        "secrets-inherit",
        "secrets-outside-env",
        "self-hosted-runner",
        "self-repository",
        "stale-action-refs",
        "superfluous-actions",
        "template-injection",
        "typosquat-uses",
        "undocumented-permissions",
        "unpinned-images",
        "unpinned-tools",
        "unpinned-uses",
        "unredacted-secrets",
        "unsound-condition",
        "unsound-contains",
        "unsound-ternary",
        "use-trusted-publishing",
    }
)
ZIZMOR_ERROR_RULES: Final = frozenset(
    {"artipacked", "excessive-permissions", "github-app", "template-injection", "unpinned-uses"}
)
ZIZMOR_ONLINE_ONLY: Final = frozenset(
    {"impostor-commit", "known-vulnerable-actions", "ref-confusion", "ref-version-mismatch", "stale-action-refs"}
)
_MAX_SOURCE_BYTES: Final = 2 * 1024 * 1024
_PLACEHOLDER: Final = re.compile(r"\$\{|\{\{")
_KUBERNETES_OWNERSHIP: Final = tuple(
    re.compile(rf"(?:^\s*|[{{,]\s*)['\"]?{key}['\"]?\s*:".encode()) for key in ("apiVersion", "kind")
)
_CONTAINER_SPEC_PATHS: Final = MappingProxyType(
    {
        "Pod": ("spec",),
        "PodTemplate": ("template", "spec"),
        "CronJob": ("spec", "jobTemplate", "spec", "template", "spec"),
        **dict.fromkeys(
            (
                "Deployment",
                "DeploymentConfig",
                "DaemonSet",
                "Job",
                "ReplicaSet",
                "ReplicationController",
                "StatefulSet",
            ),
            ("spec", "template", "spec"),
        ),
    }
)


@dataclass(frozen=True, slots=True)
class _RbacOperation:
    api_groups: frozenset[str]
    resources: frozenset[str]
    verbs: frozenset[str]


@dataclass(frozen=True, slots=True)
class _RbacEscalationSpec:
    kinds: frozenset[str]
    operations: tuple[_RbacOperation, ...]


_RBAC_ESCALATION_CHECKS: Final[Mapping[str, _RbacEscalationSpec]] = MappingProxyType(
    {
        "CKV_K8S_155": _RbacEscalationSpec(
            frozenset({"ClusterRole"}),
            (
                _RbacOperation(
                    frozenset({"admissionregistration.k8s.io"}),
                    frozenset({"mutatingwebhookconfigurations", "validatingwebhookconfigurations"}),
                    frozenset({"create", "update", "patch"}),
                ),
            ),
        ),
        "CKV_K8S_156": _RbacEscalationSpec(
            frozenset({"ClusterRole"}),
            (
                _RbacOperation(
                    frozenset({"certificates.k8s.io"}),
                    frozenset({"certificatesigningrequests/approval"}),
                    frozenset({"update", "patch"}),
                ),
                _RbacOperation(
                    frozenset({"certificates.k8s.io"}),
                    frozenset({"signers"}),
                    frozenset({"approve"}),
                ),
            ),
        ),
        "CKV_K8S_158": _RbacEscalationSpec(
            frozenset({"Role", "ClusterRole"}),
            (
                _RbacOperation(
                    frozenset({"rbac.authorization.k8s.io"}),
                    frozenset({"roles", "clusterroles"}),
                    frozenset({"escalate"}),
                ),
            ),
        ),
    }
)


class _ProtocolModel(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", strict=True)


class _CheckResult(_ProtocolModel):
    result: Literal["FAILED"]


class _CheckovFinding(_ProtocolModel):
    check_id: str = Field(min_length=1)
    check_name: str = Field(min_length=1)
    check_result: _CheckResult
    file_path: str = Field(min_length=1)
    file_abs_path: str | None = None
    file_line_range: tuple[int, int]
    resource: str = Field(min_length=1)
    guideline: str | None = None


class _CheckovResults(_ProtocolModel):
    failed_checks: tuple[_CheckovFinding, ...]
    parsing_errors: tuple[str, ...]
    passed_checks: tuple[object, ...]  # sarj-noqa: SARJ528 -- Passed-check payloads stay unvalidated.
    skipped_checks: tuple[object, ...]  # sarj-noqa: SARJ528 -- Skipped-check payloads stay unvalidated.


class _CheckovSummary(_ProtocolModel):
    failed: NonNegativeInt
    checkov_version: str
    parsing_errors: int = Field(ge=0)


class _CheckovReport(_ProtocolModel):
    check_type: Literal["terraform", "kubernetes"]
    results: _CheckovResults
    summary: _CheckovSummary


class _CheckovEmptySummary(_ProtocolModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)

    passed: int = Field(ge=0, le=0)
    failed: int = Field(ge=0, le=0)
    skipped: int = Field(ge=0, le=0)
    parsing_errors: int = Field(ge=0, le=0)
    resource_count: int = Field(ge=0, le=0)
    checkov_version: str


class _SarifDriver(_ProtocolModel):
    name: Literal["zizmor"]
    version: str


class _SarifTool(_ProtocolModel):
    driver: _SarifDriver


class _SarifMessage(_ProtocolModel):
    text: str = Field(min_length=1)


class _SarifArtifact(_ProtocolModel):
    uri: str = Field(min_length=1)


class _SarifRegion(_ProtocolModel):
    start_line: int = Field(alias="startLine", ge=1)
    start_column: int = Field(default=1, alias="startColumn", ge=1)


class _SarifPhysical(_ProtocolModel):
    artifact: _SarifArtifact = Field(alias="artifactLocation")
    region: _SarifRegion


class _SarifLocation(_ProtocolModel):
    physical: _SarifPhysical = Field(alias="physicalLocation")


class _SarifResult(_ProtocolModel):
    rule_id: str = Field(alias="ruleId", min_length=1)
    message: _SarifMessage
    locations: tuple[_SarifLocation, ...] = Field(min_length=1)


class _SarifInvocation(_ProtocolModel):
    execution_successful: bool = Field(alias="executionSuccessful")


class _SarifRun(_ProtocolModel):
    tool: _SarifTool
    results: tuple[_SarifResult, ...]
    invocations: tuple[_SarifInvocation, ...] = ()


class _SarifReport(_ProtocolModel):
    version: Literal["2.1.0"]
    runs: tuple[_SarifRun, ...] = Field(min_length=1)


class _CheckovPayload(RootModel[_CheckovReport | tuple[_CheckovReport, ...] | _CheckovEmptySummary]):
    pass


@dataclass(frozen=True, slots=True)
class SecurityInputs:
    workflows: tuple[str, ...]
    terraform: tuple[str, ...]
    kubernetes: tuple[str, ...]


def command(name: SecurityTool, *, offline: bool = True) -> tuple[str, ...]:
    return (
        "uvx",
        "--no-config",
        "--isolated",
        *(("--offline",) if offline else ()),
        "--python",
        "3.12",
        "--from",
        f"{name}=={VERSIONS[name]}",
        name,
    )


def offline_probe(name: SecurityTool) -> tuple[str, ...]:
    return (*command(name)[:-1], "python", "-c", "pass")


def install_command(name: SecurityTool) -> str:
    return shlex.join((*command(name, offline=False), "--version"))


def select_inputs(
    files: Iterable[str],
    *,
    root: Path,
    capabilities: frozenset[str] | None = None,
    checkov_rule_ids: frozenset[str] | None = None,
) -> SecurityInputs:
    selected: dict[str, list[str]] = {"workflows": [], "terraform": [], "kubernetes": []}
    for raw_path in sorted(set(files)):
        path = Path(raw_path).resolve()
        relative = path.relative_to(root.resolve())
        if not path.is_file():
            continue
        ownership = _security_input_kind(path, relative, capabilities=capabilities, checkov_checks=checkov_rule_ids)
        if ownership is not None:
            selected[ownership].append(str(path))
    return SecurityInputs(tuple(selected["workflows"]), tuple(selected["terraform"]), tuple(selected["kubernetes"]))


def _security_input_kind(
    path: Path,
    relative: Path,
    *,
    capabilities: frozenset[str] | None,
    checkov_checks: frozenset[str] | None,
) -> Literal["workflows", "terraform", "kubernetes"] | None:
    checkov_enabled = capabilities is None or "checkov" in capabilities
    if path.name.endswith((".tf", ".tf.json")):
        return "terraform" if checkov_enabled else None
    if path.suffix.casefold() not in {".yaml", ".yml"}:
        return None
    if relative.parts[:2] == (".github", "workflows") or path.name in {"action.yml", "action.yaml"}:
        return "workflows" if capabilities is None or "zizmor" in capabilities else None
    if not checkov_enabled or (checkov_checks is not None and checkov_checks.isdisjoint(KUBERNETES_CHECKS)):
        return None
    if not _has_kubernetes_ownership(path):
        return None
    documents = _yaml_documents(_source(path))
    if any(
        is_object_mapping(document)
        and isinstance(document.get("apiVersion"), str)
        and isinstance(document.get("kind"), str)
        for document in documents
    ):
        return "kubernetes"
    return None


@dataclass(frozen=True, slots=True)
class _ZizmorSourceLocation:
    path: Path
    line: int
    column: int


def parse_zizmor(payload: str, *, root: Path) -> tuple[Diagnostic, ...]:
    report = _SarifReport.model_validate_json(payload)
    diagnostics: list[Diagnostic] = []
    for run in report.runs:
        if run.tool.driver.version != VERSIONS["zizmor"]:
            msg = "zizmor reported an unexpected version"
            raise ValueError(msg)
        if any(not invocation.execution_successful for invocation in run.invocations):
            msg = "zizmor reported an incomplete invocation"
            raise ValueError(msg)
        for finding in run.results:
            rule_id = finding.rule_id.removeprefix("zizmor/")
            if rule_id not in ZIZMOR_RULES:
                msg = "zizmor returned an audit outside the pinned registry"
                raise ValueError(msg)
            locations = tuple(_zizmor_location(location, root=root) for location in finding.locations)
            location = locations[0]
            diagnostics.append(
                _diagnostic(
                    "zizmor",
                    rule_id,
                    finding.message.text,
                    path=location.path,
                    root=root,
                    line=location.line,
                    column=location.column,
                    error=rule_id in ZIZMOR_ERROR_RULES,
                )
            )
    return tuple(diagnostics)


def _zizmor_location(location: _SarifLocation, *, root: Path) -> _ZizmorSourceLocation:
    physical = location.physical
    uri = urlparse(physical.artifact.uri)
    if uri.scheme not in {"", "file"} or uri.netloc:
        msg = "zizmor reported a nonlocal artifact"
        raise ValueError(msg)
    path = _contained_path(unquote(uri.path), root)
    document = SourceDocument.read(path)
    if document is None or document.point(line=physical.region.start_line, column=physical.region.start_column) is None:
        msg = "security analyzer reported a position outside readable source"
        raise ValueError(msg)
    return _ZizmorSourceLocation(path, physical.region.start_line, physical.region.start_column)


def parse_checkov(payload: str, *, root: Path) -> tuple[Diagnostic, ...]:
    diagnostics: list[Diagnostic] = []
    for report in _checkov_reports(payload):
        for finding in report.results.failed_checks:
            if finding.check_id not in CHECKOV_CHECKS:
                msg = "Checkov returned a check outside the managed selection"
                raise ValueError(msg)
            path = _checkov_path(finding, root)
            if finding.file_line_range[1] < finding.file_line_range[0]:
                msg = "Checkov returned a reversed line range"
                raise ValueError(msg)
            if report.check_type == "kubernetes" and _skip_kubernetes_finding(finding.check_id, path, finding.resource):
                continue
            diagnostics.append(
                _diagnostic(
                    "checkov",
                    finding.check_id,
                    finding.check_name,
                    path=path,
                    root=root,
                    line=finding.file_line_range[0],
                    column=1,
                    deferred_digest=report.check_type == "kubernetes"
                    and finding.check_id == "CKV_K8S_43"
                    and _has_image_placeholder(path, finding.resource),
                    error=finding.check_id in CHECKOV_ERROR_CHECKS
                    or (report.check_type == "kubernetes" and _linux_container_error(finding, path)),
                )
            )
    return tuple(diagnostics)


def _linux_container_error(finding: _CheckovFinding, path: Path) -> bool:
    if finding.check_id not in LINUX_CONTAINER_CHECKS:
        return False
    spec = _linux_spec(path, finding.resource)
    if finding.check_id == "CKV_K8S_31":
        return _has_seccomp_gap(spec)
    return any(_missing_container_protection(container, finding.check_id) for container in _containers(spec))


def _has_seccomp_gap(spec: Mapping[object, object]) -> bool:
    selector = spec.get("nodeSelector")
    if is_object_mapping(selector) and selector.get("kubernetes.io/os", "linux") != "linux":
        return False
    for container in _containers(spec):
        settings = _effective_security_context(spec.get("securityContext"), container)
        if settings is None:
            continue
        profile = settings.get("seccompProfile")
        if profile is None or (is_object_mapping(profile) and profile.get("type") == "Unconfined"):
            return True
    return False


def _linux_spec(path: Path, resource: str) -> Mapping[object, object]:
    documents = tuple(_named_resources(path, resource))
    if len(documents) != 1:
        return {}
    (document,) = documents
    api, kind = document.get("apiVersion"), document.get("kind")
    if not isinstance(api, str) or not isinstance(kind, str) or (api, kind) not in POD_SPEC_PATHS:
        return {}
    spec = _container_spec(document)
    return spec if _linux_workload(api, document.get("spec"), spec) else {}


def _linux_workload(api: str, workload: object, spec: Mapping[object, object]) -> bool:
    pod_os = spec.get("os")
    if pod_os is not None and (not is_object_mapping(pod_os) or pod_os.get("name") != "linux"):
        return False
    if api == "apps/v1":
        selector = workload.get("selector") if is_object_mapping(workload) else None
        return is_object_mapping(selector)
    if api == "batch/v1":
        policy = spec.get("restartPolicy")
        return isinstance(policy, str) and policy in {"Never", "OnFailure"}
    return True


def _missing_container_protection(container: Mapping[object, object], check: str) -> bool:
    if not isinstance(container.get("image"), str):
        return False
    context = container.get("securityContext")
    if not is_object_mapping(context):
        return context is None
    if check == "CKV_K8S_20":
        value = context.get("allowPrivilegeEscalation")
        return value is None or value is True
    capabilities = context.get("capabilities")
    if not is_object_mapping(capabilities):
        return capabilities is None
    dropped = capabilities.get("drop")
    return dropped is None or (
        is_object_list(dropped)
        and all(isinstance(name, str) and name != "ALL" and not _PLACEHOLDER.search(name) for name in dropped)
    )


def _checkov_path(finding: _CheckovFinding, root: Path) -> Path:
    raw = finding.file_abs_path if finding.file_abs_path is not None else finding.file_path.removeprefix("/")
    return _contained_path(raw, root)


def only_yaml_policy_failures(payload: str, *, root: Path) -> bool:
    reports = _checkov_reports(payload)
    return any(report.results.failed_checks for report in reports) and all(
        report.check_type == "kubernetes"
        and (finding.check_id in YAML_ONLY_CHECKS or _inherited_pod_settings(finding, root))
        for report in reports
        for finding in report.results.failed_checks
    )


def _inherited_pod_settings(finding: _CheckovFinding, root: Path) -> bool:
    if finding.check_id not in _COMPLETE_POD_CHECKS:
        return False
    path = _checkov_path(finding, root)
    first, last = finding.file_line_range
    if first < 1 or last > len(_source(path).splitlines()):
        return False
    documents = tuple(_named_resources(path, finding.resource))
    return bool(documents) and all(_is_container_patch(document) for document in documents)


def _is_container_patch(document: Mapping[object, object]) -> bool:
    api, kind = document.get("apiVersion"), document.get("kind")
    metadata = document.get("metadata")
    name = metadata.get("name") if is_object_mapping(metadata) else None
    if (
        not isinstance(api, str)
        or not isinstance(kind, str)
        or (api, kind) not in POD_SPEC_PATHS
        or not isinstance(name, str)
        or not name.strip()
    ):
        return False
    spec = document
    for key in POD_SPEC_PATHS[api, kind]:
        child = spec.get(key)
        if _has_merge_directive(spec) or not is_object_mapping(child):
            return False
        spec = child
    containers = tuple(_containers(spec))
    return (
        bool(containers)
        and not _has_merge_directive(spec)
        and all(is_object_list(spec[key]) for key in ("containers", "initContainers") if key in spec)
        and "securityContext" not in spec
        and all(_inherits_container_settings(container) for container in containers)
    )


def _has_merge_directive(node: Mapping[object, object]) -> bool:
    return "$patch" in node or "$retainKeys" in node


def _inherits_container_settings(container: Mapping[object, object]) -> bool:
    name = container.get("name")
    if (
        not isinstance(name, str)
        or not name.strip()
        or "image" in container
        or "resources" in container
        or _has_merge_directive(container)
    ):
        return False
    if "securityContext" not in container:
        return True
    context = container["securityContext"]
    return (
        is_object_mapping(context)
        and bool(context)
        and not _has_merge_directive(context)
        and not {"allowPrivilegeEscalation", "capabilities", "seccompProfile"}.intersection(context)
    )


def _checkov_reports(payload: str) -> tuple[_CheckovReport, ...]:
    parsed = _CheckovPayload.model_validate_json(payload).root
    match parsed:
        case _CheckovEmptySummary():
            if parsed.checkov_version != VERSIONS["checkov"]:
                msg = "Checkov reported an unexpected version"
                raise ValueError(msg)
            return ()
        case _CheckovReport():
            reports = (parsed,)
        case tuple():
            reports = parsed
    if not reports:
        msg = "Checkov returned no framework reports"
        raise ValueError(msg)
    for report in reports:
        if report.summary.checkov_version != VERSIONS["checkov"]:
            msg = "Checkov reported an unexpected version"
            raise ValueError(msg)
        if report.summary.failed != len(report.results.failed_checks):
            msg = "Checkov returned an inconsistent failure count"
            raise ValueError(msg)
        if report.results.parsing_errors or report.summary.parsing_errors:
            msg = "Checkov could not parse all selected inputs"
            raise ValueError(msg)
    return reports


type _SecurityTool = Literal["checkov", "zizmor"]


def _diagnostic(
    tool: _SecurityTool,
    rule: str,
    message: str,
    *,
    path: Path,
    root: Path,
    line: int,
    column: int,
    deferred_digest: bool = False,
    error: bool = False,
) -> Diagnostic:
    document = SourceDocument.read(path)
    position = None if document is None else document.point(line=line, column=column)
    if position is None:
        msg = "security analyzer reported a position outside readable source"
        raise ValueError(msg)
    return Diagnostic(
        rule,
        message.replace(str(root), "."),
        Severity.INFO if deferred_digest else Severity.ERROR if error else Severity.WARNING,
        tool,
        Location(path.relative_to(root.resolve()).as_posix(), position=position),
        rule_id=rule,
        help=_CHECKOV_HELP.get(rule) if tool == "checkov" else None,
        notes=("Image digest validation is deferred until this template is rendered; scan the rendered artifact.",)
        if deferred_digest
        else (),
    )


def _contained_path(raw_path: str, root: Path) -> Path:
    path = Path(raw_path)
    resolved = (path if path.is_absolute() else root / path).resolve()
    if not resolved.is_relative_to(root.resolve()):
        msg = "security analyzer reported a path outside the repository"
        raise ValueError(msg)
    return resolved


def _has_kubernetes_ownership(path: Path) -> bool:
    matched: set[int] = set()
    with path.open("rb") as source:
        for line in source:
            matched.update(index for index, pattern in enumerate(_KUBERNETES_OWNERSHIP) if pattern.search(line))
            if len(matched) == len(_KUBERNETES_OWNERSHIP):
                return True
    return False


def _source(path: Path) -> str:
    if path.stat().st_size > _MAX_SOURCE_BYTES:
        msg = "security source exceeds the 2 MiB size limit"
        raise ValueError(msg)
    return path.read_text(encoding="utf-8")


def _yaml_documents(
    text: str,
) -> tuple[  # sarj-noqa: SARJ528 -- SafeLoader returns native YAML scalars and containers.
    object, ...
]:
    try:
        return tuple(yaml.safe_load_all(text))
    except (
        yaml.YAMLError
    ) as exc:  # sarj-noqa: SARJ585 -- Template parsing must reject without publishing private YAML contents.
        msg = "cannot parse the source Kubernetes template"
        raise ValueError(msg) from exc


def _has_image_placeholder(path: Path, resource: str) -> bool:
    for document in _named_resources(path, resource):
        values = _container_images(document)
        return bool(values) and all(
            isinstance(image, str) and ("@" in image or _PLACEHOLDER.search(image) is not None) for image in values
        )
    return False


def _skip_kubernetes_finding(check: str, path: Path, resource: str) -> bool:
    if check == "CKV_K8S_19":
        return not any(spec.get("hostNetwork") is True for spec in _pod_specs(path, resource))
    if check == "CKV_K8S_23":
        return not _allows_root(path, resource)
    if check == "CKV_K8S_25":
        return not any(_adds_capability(container) for container in _linux_containers(path, resource))
    if check == "CKV_K8S_26":
        return not any(
            _reserves_port(container) for spec in _pod_specs(path, resource) for container in _containers(spec)
        )
    if (rbac_spec := _RBAC_ESCALATION_CHECKS.get(check)) is not None:
        return not _grants_rbac_escalation(rbac_spec, path, resource)
    return check in _COMPLETE_POD_CHECKS and _skip_complete_pod_check(check, path, resource)


def _skip_complete_pod_check(check: str, path: Path, resource: str) -> bool:
    documents = tuple(_named_resources(path, resource))
    return bool(documents) and all(
        all(image is None for image in _container_images(document))
        or (check in _POD_HARDENING_CHECKS and str(document.get("apiVersion")).startswith("run.googleapis.com/"))
        for document in documents
    )


def _allows_root(path: Path, resource: str) -> bool:
    spec = _linux_spec(path, resource)
    selector = spec.get("nodeSelector")
    if is_object_mapping(selector) and selector.get("kubernetes.io/os", "linux") != "linux":
        return False
    containers = spec.get("containers")
    return is_object_list(containers) and any(
        is_object_mapping(container) and _container_allows_root(spec.get("securityContext"), container)
        for container in containers
    )


def _container_allows_root(pod: object, container: Mapping[object, object]) -> bool:
    if (settings := _effective_security_context(pod, container)) is None:
        return False
    uid = settings.get("runAsUser")
    return settings.get("runAsNonRoot", False) is False and (uid is None or (type(uid) is int and uid == 0))


def _effective_security_context(pod: object, container: Mapping[object, object]) -> dict[object, object] | None:
    image = container.get("image")
    context = container.get("securityContext")
    if not isinstance(image, str) or not image.strip():
        return None
    settings: dict[object, object] = {}
    for layer in (pod, context):
        if layer is None:
            continue
        if not is_object_mapping(layer):
            return None
        settings.update({key: value for key, value in layer.items() if value is not None})
    return settings


def _named_resources(path: Path, resource: str) -> Iterable[dict[object, object]]:
    for document in _kubernetes_resources(_yaml_documents(_source(path))):
        metadata = document.get("metadata")
        if not is_object_mapping(metadata):
            continue
        if resource == f"{document.get('kind')}.{metadata.get('namespace', 'default')}.{metadata.get('name')}":
            yield document


def _kubernetes_resources(
    documents: Iterable[  # sarj-noqa: SARJ528 -- Filter resource structure without coercing native YAML values.
        object
    ],
) -> Iterable[  # sarj-noqa: SARJ528 -- Filter resource structure without coercing native YAML values.
    dict[object, object]
]:
    for document in documents:
        if not is_object_mapping(document):
            continue
        if document.get("kind") == "List":
            items = document.get("items")
            if is_object_list(items):
                yield from (item for item in items if is_object_mapping(item))
        else:
            yield document


def _pod_specs(path: Path, resource: str) -> Iterable[dict[object, object]]:
    for document in _named_resources(path, resource):
        api = document.get("apiVersion")
        kind = document.get("kind")
        if not isinstance(api, str) or not isinstance(kind, str) or (api, kind) not in POD_SPEC_PATHS:
            continue
        yield _container_spec(document)


def _linux_containers(path: Path, resource: str) -> Iterable[dict[object, object]]:
    for spec in _pod_specs(path, resource):
        pod_os = spec.get("os")
        if is_object_mapping(pod_os) and pod_os.get("name") == "windows":
            continue
        yield from _containers(spec)


def _adds_capability(container: Mapping[object, object]) -> bool:
    context = container.get("securityContext")
    capabilities = context.get("capabilities") if is_object_mapping(context) else None
    added = capabilities.get("add") if is_object_mapping(capabilities) else None
    return is_object_list(added) and any(
        isinstance(name, str) and name not in {"NET_BIND_SERVICE", "SYS_ADMIN"} and not _PLACEHOLDER.search(name)
        for name in added
    )


def _reserves_port(container: Mapping[object, object]) -> bool:
    ports = container.get("ports")
    if not is_object_list(ports):
        return False
    return any(is_object_mapping(port) and type(value := port.get("hostPort")) is int and value > 0 for port in ports)


def _grants_rbac_escalation(spec: _RbacEscalationSpec, path: Path, resource: str) -> bool:
    for document in _named_resources(path, resource):
        kind = document.get("kind")
        if (
            document.get("apiVersion") != "rbac.authorization.k8s.io/v1"
            or not isinstance(kind, str)
            or kind not in spec.kinds
        ):
            continue
        rules = document.get("rules")
        if not is_object_list(rules):
            continue
        rule_mappings = tuple(rule for rule in rules if is_object_mapping(rule))
        if all(any(_rbac_rule_allows(rule, operation) for rule in rule_mappings) for operation in spec.operations):
            return True
    return False


def _rbac_rule_allows(rule: Mapping[object, object], operation: _RbacOperation) -> bool:
    return (
        _rbac_list_matches(rule.get("apiGroups"), operation.api_groups)
        and _rbac_list_matches(rule.get("verbs"), operation.verbs)
        and _rbac_resources_match(rule.get("resources"), operation.resources)
    )


def _rbac_list_matches(values: object, targets: frozenset[str]) -> bool:
    return is_object_list(values) and any(
        isinstance(value, str) and (value == "*" or value in targets) for value in values
    )


def _rbac_resources_match(values: object, targets: frozenset[str]) -> bool:
    if not is_object_list(values):
        return False
    subresource_wildcards = frozenset(f"*/{target.split('/', 1)[1]}" for target in targets if "/" in target)
    return any(
        isinstance(value, str) and (value == "*" or value in targets or value in subresource_wildcards)
        for value in values
    )


def _container_images(document: dict[object, object]) -> tuple[str | None, ...]:
    return tuple(
        image if isinstance(image, str) else None
        for container in _containers(_container_spec(document))
        for image in (container.get("image"),)
    )


def _container_spec(document: dict[object, object]) -> dict[object, object]:
    kind = document.get("kind")
    if not isinstance(kind, str) or kind not in _CONTAINER_SPEC_PATHS:
        return {}
    spec: object = document
    for key in _CONTAINER_SPEC_PATHS[kind]:
        if not is_object_mapping(spec):
            return {}
        spec = spec.get(key)
    return spec if is_object_mapping(spec) else {}


def _containers(spec: Mapping[object, object]) -> Iterable[dict[object, object]]:
    for key in ("containers", "initContainers"):
        values = spec.get(key)
        if is_object_list(values):
            for container in values:
                yield container if is_object_mapping(container) else {}
