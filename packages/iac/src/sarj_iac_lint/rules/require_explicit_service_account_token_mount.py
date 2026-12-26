from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import call_arguments, object_members, strip_outer_parentheses, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import local_collections, resolve_local_tokens, static_string
from sarj_iac_lint.terraform import is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_ADDRESS_PARTS: Final = 2
_MAX_MERGE_DEPTH: Final = 8
_SERVICE_ACCOUNTS: Final = frozenset(
    {
        "kubernetes_service_account",
        "kubernetes_service_account_v1",
        "kubernetes_default_service_account",
        "kubernetes_default_service_account_v1",
    }
)
_WORKLOAD_POD_PATHS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "kubernetes_pod": ("spec",),
        "kubernetes_pod_v1": ("spec",),
        "kubernetes_deployment": ("spec", "template", "spec"),
        "kubernetes_deployment_v1": ("spec", "template", "spec"),
        "kubernetes_stateful_set": ("spec", "template", "spec"),
        "kubernetes_stateful_set_v1": ("spec", "template", "spec"),
        "kubernetes_daemonset": ("spec", "template", "spec"),
        "kubernetes_daemon_set_v1": ("spec", "template", "spec"),
        "kubernetes_job": ("spec", "template", "spec"),
        "kubernetes_job_v1": ("spec", "template", "spec"),
        "kubernetes_replication_controller": ("spec", "template", "spec"),
        "kubernetes_replication_controller_v1": ("spec", "template", "spec"),
        "kubernetes_cron_job": ("spec", "job_template", "spec", "template", "spec"),
        "kubernetes_cron_job_v1": ("spec", "job_template", "spec", "template", "spec"),
    }
)
_APPS_KINDS: Final = frozenset({"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet"})


@final
class RequireExplicitServiceAccountTokenMount(Rule):
    id = "require-explicit-service-account-token-mount"
    code = "SARJ288"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Set automount_service_account_token explicitly on Kubernetes ServiceAccounts and workloads.",
        rationale=(
            "Kubernetes mounts a ServiceAccount API token into every pod unless the pod spec or ServiceAccount opts "
            "out. In hashicorp/kubernetes, automount_service_account_token defaults to true on both ServiceAccounts "
            "and typed workload pod specs, so omitting it on a ServiceAccount writes automountServiceAccountToken: "
            "true and omitting it on a typed workload writes true on the pod spec, overriding a ServiceAccount that "
            "opted out. Setting automountServiceAccountToken explicitly in kubernetes_manifest workloads also keeps "
            "them from silently inheriting a ServiceAccount default."
        ),
        remediation=(
            "Set automount_service_account_token = false on ServiceAccounts and typed workload pod specs, or "
            "automountServiceAccountToken = false in kubernetes_manifest objects. Set it to true explicitly only "
            "on ServiceAccounts and workloads that call the Kubernetes API. Updating a ServiceAccount changes in "
            "place; changing a Deployment, StatefulSet, or DaemonSet pod spec rolls its pods; changing a Pod, Job, "
            "or ReplicationController replaces it; changing a CronJob applies to future runs."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks kubernetes_service_account(_v1), kubernetes_default_service_account(_v1), typed pod and "
                "workload resources (pod, deployment, stateful_set, job, cron_job, replication_controller in "
                "unversioned and _v1 forms, plus daemonset and daemon_set_v1), and kubernetes_manifest objects in "
                "Kubernetes API groups (v1, apps/*, batch/*, extensions/*) in .tf and .tf.json files."
            ),
            "Not checked: Helm chart values, YAML files, or kubernetes_manifest specs from yamldecode() or variables.",
            (
                "Any non-null expression (false, true, or a variable) counts as explicit. Does not verify whether a "
                "workload that sets true actually holds RBAC permissions."
            ),
            (
                "For kubernetes_manifest, resolves single-file local references and merge() of static objects; "
                "locals from other files or merges with dynamic expressions are skipped."
            ),
        ),
        examples={
            "omitted-service-account": RuleExample(
                title="ServiceAccount relies on the provider default of true",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "kubernetes_service_account_v1" "worker" {\n'
                    '  metadata {\n    name = "worker"\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-service-account": RuleExample(
                title="ServiceAccount opts out of token mounting",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "kubernetes_service_account_v1" "worker" {\n'
                    '  metadata {\n    name = "worker"\n  }\n'
                    "  automount_service_account_token = false\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "omitted-deployment": RuleExample(
                title="Deployment pod spec relies on the provider default of true",
                outcome=ExampleOutcome.MATCH,
                scenario="deployment",
                files={
                    "main.tf": 'resource "kubernetes_deployment_v1" "api" {\n'
                    '  metadata {\n    name = "api"\n  }\n'
                    "  spec {\n    template {\n      metadata {}\n"
                    '      spec {\n        service_account_name = "api"\n      }\n'
                    "    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-deployment": RuleExample(
                title="Deployment pod spec opts out of token mounting",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="deployment",
                files={
                    "main.tf": 'resource "kubernetes_deployment_v1" "api" {\n'
                    '  metadata {\n    name = "api"\n  }\n'
                    "  spec {\n    template {\n      metadata {}\n"
                    '      spec {\n        service_account_name            = "api"\n'
                    "        automount_service_account_token = false\n      }\n"
                    "    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if is_terraform_override(path) or _skippable(path, source):
            return []
        try:
            top = terraform_blocks(path, source)
        except ValueError:
            return []
        local_values = local_collections(top)
        return [
            Diagnostic(path, block.line, block.col, self.code, message, severity=DefaultLevel.WARNING)
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS
            if (message := _finding(block, local_values)) is not None
        ]


def _skippable(path: Path, source: str) -> bool:
    return (
        not path.name.endswith(".tf.json")
        and "kubernetes_" not in source
        and "\\u" not in source
        and "\\U" not in source
    )


def _finding(block: Block, local_values: Mapping[str, str]) -> str | None:
    rtype = block.labels[0]
    address = ".".join(block.labels)
    if rtype in _SERVICE_ACCOUNTS:
        return _typed_message(address, "automount_service_account_token") if _lacks_attribute(block) else None
    if (pod_path := _WORKLOAD_POD_PATHS.get(rtype)) is not None:
        pod_spec = _walk_children(block, pod_path)
        if pod_spec is None or not _lacks_attribute(pod_spec):
            return None
        return _typed_message(address, "automount_service_account_token")
    if rtype == "kubernetes_manifest" and _manifest_lacks_automount(block, local_values):
        return _typed_message(address, "automountServiceAccountToken")
    return None


def _typed_message(address: str, field: str) -> str:
    return (
        f"{address} omits {field}; set {field} = false unless it calls the Kubernetes API "
        f"(set {field} = true explicitly when API access is required)"
    )


def _lacks_attribute(block: Block) -> bool:
    attr = block.attribute("automount_service_account_token")
    return attr is None or strip_outer_parentheses(tokens(attr.value)) == ("null",)


def _walk_children(block: Block, path: tuple[str, ...]) -> Block | None:
    current: Block | None = block
    for segment in path:
        current = current.child(segment) if current is not None else None
    return current


def _manifest_lacks_automount(block: Block, local_values: Mapping[str, str]) -> bool:
    if (attribute := block.attribute("manifest")) is None or (
        manifest := _members(tokens(attribute.value), local_values)
    ) is None:
        return False
    api = static_string(manifest.get("apiVersion", ()), local_values) or ""
    kind = static_string(manifest.get("kind", ()), local_values) or ""
    if (path := _manifest_path(api, kind)) is None:
        return False
    target: dict[str, tuple[str, ...]] | None = manifest
    for segment in path:
        target = _members(target.get(segment, ()), local_values) if target is not None else None
    if target is None:
        return False
    value = target.get("automountServiceAccountToken")
    return value is None or strip_outer_parentheses(value) == ("null",)


def _manifest_path(api: str, kind: str) -> tuple[str, ...] | None:
    group = api.partition("/")[0] if "/" in api else ""
    match (group, kind):
        case ("", "ServiceAccount") if api == "v1":
            return ()
        case ("", "Pod") if api == "v1":
            return ("spec",)
        case ("", "ReplicationController") if api == "v1":
            return ("spec", "template", "spec")
        case ("apps" | "extensions", name) if name in _APPS_KINDS:
            return ("spec", "template", "spec")
        case ("batch", "Job"):
            return ("spec", "template", "spec")
        case ("batch", "CronJob"):
            return ("spec", "jobTemplate", "spec", "template", "spec")
        case _:
            return None


def _members(
    value: tuple[str, ...], local_values: Mapping[str, str], depth: int = 0
) -> dict[str, tuple[str, ...]] | None:
    if depth >= _MAX_MERGE_DEPTH or (resolved := resolve_local_tokens(value, local_values)) is None:
        return None
    if resolved[:1] == ("merge",):
        args = call_arguments(resolved)
        if not args:
            return None
        merged: dict[str, tuple[str, ...]] = {}
        for arg in args:
            if (part := _members(arg, local_values, depth + 1)) is None:
                return None
            merged.update(part)
        return merged
    return object_members(resolved)
