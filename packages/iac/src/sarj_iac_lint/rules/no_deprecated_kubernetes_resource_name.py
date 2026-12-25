from types import MappingProxyType
from typing import TYPE_CHECKING, final, override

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
from sarj_iac_lint.rules._literal_policy import balanced_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


_SUFFIXED = (
    "api_service",
    "certificate_signing_request",
    "cluster_role",
    "cluster_role_binding",
    "config_map",
    "cron_job",
    "csi_driver",
    "default_service_account",
    "deployment",
    "endpoints",
    "ingress",
    "ingress_class",
    "job",
    "limit_range",
    "mutating_webhook_configuration",
    "namespace",
    "network_policy",
    "persistent_volume",
    "persistent_volume_claim",
    "pod",
    "pod_disruption_budget",
    "priority_class",
    "replication_controller",
    "resource_quota",
    "role",
    "role_binding",
    "secret",
    "service",
    "service_account",
    "stateful_set",
    "storage_class",
    "validating_webhook_configuration",
)
_RESOURCES: Mapping[str, str] = MappingProxyType(
    {f"kubernetes_{name}": f"kubernetes_{name}_v1" for name in _SUFFIXED}
    | {
        "kubernetes_daemonset": "kubernetes_daemon_set_v1",
        "kubernetes_horizontal_pod_autoscaler": "kubernetes_horizontal_pod_autoscaler_v2",
        "kubernetes_horizontal_pod_autoscaler_v2beta2": "kubernetes_horizontal_pod_autoscaler_v2",
    }
)
_DATA_SOURCES = frozenset(
    {
        "kubernetes_config_map",
        "kubernetes_ingress",
        "kubernetes_namespace",
        "kubernetes_persistent_volume_claim",
        "kubernetes_pod",
        "kubernetes_secret",
        "kubernetes_service",
        "kubernetes_service_account",
        "kubernetes_storage_class",
    }
)

_OLD = (
    'resource "kubernetes_service" "api" {\n'
    "  metadata {\n"
    '    name = "api"\n'
    "  }\n"
    "  spec {\n"
    '    selector = { app = "api" }\n'
    "  }\n"
    "}\n"
)


@final
class NoDeprecatedKubernetesResourceName(Rule):
    id = "no-deprecated-kubernetes-resource-name"
    code = "SARJ275"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Kubernetes resources and data sources use the provider's versioned names, such as kubernetes_service_v1.",
        rationale=(
            "The hashicorp/kubernetes provider deprecated the names without an API version in 3.0 and attaches a "
            "deprecation message to them; 4.0 gives new pod fields only to the versioned workload types. Each new "
            "block under an old name is one more object to move in state when the root adopts the versioned names."
        ),
        remediation=(
            "Write the versioned name in the message. For an object that is already in state, keep it there: add a "
            "`moved` block when the pinned provider's release notes support the move for that type (Terraform 1.8 or "
            "later), otherwise a `removed` block with `destroy = false` for the old address and an `import` block for "
            "the new one."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only the names that the provider's 3.0 and 3.5 release notes list as deprecated are reported.",
            "`kubernetes_pod_security_policy` is not reported: it has no successor in the provider.",
            (
                "`kubernetes_horizontal_pod_autoscaler_v1` is accepted, though the message names only "
                "`kubernetes_horizontal_pod_autoscaler_v2`."
            ),
            (
                "Some deprecated names manage a beta API, such as `kubernetes_cron_job` (batch/v1beta1), so their "
                "successors can need more than a rename."
            ),
            "The provider version is not read: a root pinned below 3.0 is reported although the names are not deprecated there yet.",
            "References to a deprecated address are not reported, only the top-level block that declares it.",
            "Terraform JSON files, and files whose braces do not balance, are not read.",
        ),
        examples={
            "unversioned-service": RuleExample(
                title="A Service uses the deprecated name",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _OLD},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "versioned-service": RuleExample(
                title="The Service names its API version",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _OLD.replace("kubernetes_service", "kubernetes_service_v1")},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "kubernetes_" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f"{block.labels[0]} is a deprecated provider name; write {_RESOURCES[block.labels[0]]} "
                "and keep an existing object in state",
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.labels
            and (
                (block.type == "resource" and block.labels[0] in _RESOURCES)
                or (block.type == "data" and block.labels[0] in _DATA_SOURCES)
            )
        ]
