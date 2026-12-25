import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, object_members, tokens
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
_NAMESPACE_RESOURCE = re.compile(r"kubernetes_namespace(_v1)?\.")
_BUILT_IN = frozenset({"default", "kube-node-lease", "kube-public", "kube-system"})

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
_RELEASE = (
    'resource "helm_release" "operator" {\n'
    '  name             = "operator"\n'
    '  chart            = "operator"\n'
    '  namespace        = "operator"\n'
    "  create_namespace = true\n"
    "}\n"
)
_RELEASE_LABELS = (
    'resource "kubernetes_labels" "operator_namespace" {\n'
    '  api_version = "v1"\n'
    '  kind        = "Namespace"\n'
    "  metadata {\n"
    "    name = helm_release.operator.namespace\n"
    "  }\n"
    "  labels = {\n"
    '    "pod-security.kubernetes.io/enforce" = "restricted"\n'
    "  }\n"
    "}\n"
)


def _levelled_name(block: Block) -> str | None:
    kind, labels, metadata = block.attribute("kind"), block.attribute("labels"), block.child("metadata")
    if kind is None or labels is None or metadata is None or literal_string(kind.value) != "Namespace":
        return None
    name = metadata.attribute("name")
    return None if name is None or _lacks_level(labels.value) else name.value.strip()


def _finding(block: Block, levelled: frozenset[str]) -> str | None:
    address = ".".join(block.labels)
    if block.labels[0] in _NAMESPACES and _names_no_level(block):
        return (
            f'{address} has no {_ENFORCE} label; add it to metadata.labels with "restricted", '
            'or "baseline" when a pod needs more. If pods already run there, first run '
            f"`kubectl label --dry-run=server --overwrite ns NAME {_ENFORCE}=restricted`, which warns about each "
            "running pod that breaks the level. Such a pod keeps running, but its replacement is rejected, so name "
            'a level that every pod meets: "privileged" for one that uses the host network'
        )
    if block.labels[0] == "helm_release" and len(block.labels) > 1 and _creates_unlevelled_namespace(block, levelled):
        return (
            f"{address} creates its namespace without a {_ENFORCE} label; add a kubernetes_labels resource for "
            'kind "Namespace" in this file whose metadata.name reads the namespace of this release, with '
            '"restricted", or "baseline" when a pod needs more'
        )
    return None


def _names_no_level(block: Block) -> bool:
    if (metadata := block.child("metadata")) is None:
        return False
    if (labels := metadata.attribute("labels")) is None:
        return True
    return _lacks_level(labels.value)


def _creates_unlevelled_namespace(block: Block, levelled: frozenset[str]) -> bool:
    create, namespace = block.attribute("create_namespace"), block.attribute("namespace")
    if create is None or namespace is None or create.value.strip() != "true":
        return False
    name = namespace.value.strip()
    if _NAMESPACE_RESOURCE.match(name) is not None or literal_string(name) in _BUILT_IN:
        return False
    own = re.compile(rf"helm_release\.{re.escape(block.labels[1])}(\[[^\]]*\])?\.namespace")
    return not any(labelled == name or own.fullmatch(labelled) for labelled in levelled)


def _lacks_level(labels: str) -> bool:
    members = object_members(tokens(labels))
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
            "and a pod that is created later is rejected if it does not meet it. For a namespace that a "
            "`helm_release` creates with `create_namespace = true`, add a `kubernetes_labels` resource in the same "
            'file with `api_version = "v1"`, `kind = "Namespace"`, `metadata.name = helm_release.<name>.namespace` and '
            "the label; or "
            "declare the namespace as a `kubernetes_namespace_v1` resource and let the release reference it."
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
            (
                "For a `kubernetes_namespace` resource a label that a separate `kubernetes_labels` resource adds is "
                "not seen, so that namespace is reported."
            ),
            (
                "A `helm_release` is read only when `create_namespace` is the literal `true`. Its `kubernetes_labels` "
                "resource is found only in the same file, and only when its `metadata.name` is "
                "`helm_release.<name>.namespace`, with or without an index, or repeats the text of the release's "
                "`namespace`."
            ),
            (
                "A `helm_release` whose `namespace` starts with a reference to a `kubernetes_namespace` resource is "
                "accepted, and so is one without a `namespace` attribute or with the literal name of a namespace "
                "that every cluster has, such as `kube-system`."
            ),
            ("Namespaces declared through `kubernetes_manifest`, a chart's own templates or YAML files are not read."),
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
            "helm-created-namespace": RuleExample(
                title="A Helm release creates a namespace that gets no enforce label",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _RELEASE},
                scenario="helm-release",
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "helm-created-namespace-labelled": RuleExample(
                title="A kubernetes_labels resource gives the release's namespace its level",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _RELEASE + _RELEASE_LABELS},
                scenario="helm-release",
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or ("kubernetes_namespace" not in source and "create_namespace" not in source):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        resources = [block for block in top if block.type == "resource" and block.labels[:1]]
        levelled = frozenset(
            name for block in resources if block.labels[0] == "kubernetes_labels" and (name := _levelled_name(block))
        )
        return [
            Diagnostic(path, block.line, block.col, self.code, message, severity=DefaultLevel.WARNING)
            for block in resources
            if (message := _finding(block, levelled)) is not None
        ]
