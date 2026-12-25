from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import object_members, tokens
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
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_ENFORCE = "pod-security.kubernetes.io/enforce"
_NAMESPACES = frozenset({"kubernetes_namespace", "kubernetes_namespace_v1"})

_LABELLED = (
    'resource "kubernetes_namespace_v1" "jobs" {\n'
    "  metadata {\n"
    '    name = "jobs"\n'
    "    labels = {\n"
    '      "pod-security.kubernetes.io/enforce" = "restricted"\n'
    "    }\n"
    "  }\n"
    "}\n"
)
_UNLABELLED = 'resource "kubernetes_namespace_v1" "jobs" {\n  metadata {\n    name = "jobs"\n  }\n}\n'


def _names_no_level(block: Block) -> bool:
    if (metadata := block.child("metadata")) is None:
        return False
    if (labels := metadata.attribute("labels")) is None:
        return True
    members = object_members(tokens(labels.value))
    return members is not None and _ENFORCE not in members


@final
class RequireNamespacePodSecurityLevel(Rule):
    id = "require-namespace-pod-security-level"
    code = "SARJ276"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A Kubernetes namespace names its Pod Security level in the pod-security.kubernetes.io/enforce label.",
        rationale=(
            "Pod Security Admission rejects a pod only by the level that its namespace's enforce label names. "
            "A namespace without the label gets the cluster's default, which is `privileged` unless the admission "
            "configuration says otherwise: a privileged container, a host path volume or the host network is then "
            "admitted in that namespace."
        ),
        remediation=(
            'Add `"pod-security.kubernetes.io/enforce" = "restricted"` to `metadata.labels`. Write `"baseline"` when '
            'a pod there cannot meet `restricted`, and `"privileged"` only for a namespace whose pods need host '
            "access, so that the choice can be read. Before the label reaches a namespace that already runs pods, "
            "compare their specifications with the level: the pods that run are only tested and reported as warnings, "
            "and a pod that is created later is rejected if it does not meet it."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The level is not judged: `privileged` is accepted like `restricted`.",
            (
                "Labels that are not one readable object literal, such as a `merge()` call, a local value, a "
                "conditional, `null` or a literal with a repeated or parenthesised key, are accepted unread."
            ),
            "A key that is written as a template is not resolved, so that namespace is reported.",
            "A label that a separate `kubernetes_labels` resource adds is not seen, so that namespace is reported.",
            "Namespaces declared through `kubernetes_manifest`, Helm charts or YAML files are not read.",
            "Terraform JSON files, and files whose braces do not balance, are not read.",
        ),
        examples={
            "unlabelled-namespace": RuleExample(
                title="A namespace has no enforce label",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _UNLABELLED},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "labelled-namespace": RuleExample(
                title="The namespace enforces the restricted level",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _LABELLED},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "kubernetes_namespace" not in source:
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
                f'{".".join(block.labels)} has no {_ENFORCE} label; add it to metadata.labels with "restricted", '
                'or "baseline" when a pod needs more. If pods already run there, first run '
                f"`kubectl label --dry-run=server --overwrite ns NAME {_ENFORCE}=restricted`, which warns about each "
                "running pod that breaks the level. Such a pod keeps running, but its replacement is rejected, so name "
                'a level that every pod meets: "privileged" for one that uses the host network',
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource"
            and block.labels[:1]
            and block.labels[0] in _NAMESPACES
            and _names_no_level(block)
        ]
