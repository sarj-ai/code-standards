from collections import defaultdict
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import blocks, literal_string, object_members, tokens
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
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_MANIFEST = "kubernetes_manifest"
_PER_INSTANCE = re.compile(r"\b(?:each|count)\.")
_TYPED = frozenset(
    {
        "kubernetes_daemon_set_v1",
        "kubernetes_daemonset",
        "kubernetes_deployment",
        "kubernetes_deployment_v1",
        "kubernetes_network_policy",
        "kubernetes_network_policy_v1",
        "kubernetes_pod_disruption_budget",
        "kubernetes_pod_disruption_budget_v1",
        "kubernetes_replication_controller",
        "kubernetes_replication_controller_v1",
        "kubernetes_service",
        "kubernetes_service_v1",
        "kubernetes_stateful_set",
        "kubernetes_stateful_set_v1",
    }
)
_KINDS = frozenset(
    {
        "DaemonSet",
        "Deployment",
        "NetworkPolicy",
        "PodDisruptionBudget",
        "PodMonitor",
        "PodMonitoring",
        "ReplicaSet",
        "ReplicationController",
        "Service",
        "StatefulSet",
    }
)


@dataclass(frozen=True, slots=True)
class _Pods:
    labels: frozenset[str]
    namespace: str
    cluster: str


@dataclass(frozen=True, slots=True)
class _Selector:
    pods: _Pods
    at: Attribute


def _deployment(labels: str) -> str:
    return (
        'resource "kubernetes_deployment_v1" "api" {\n  metadata {\n    name = "api"\n  }\n  spec {\n    selector {\n'
        f"      match_labels = {labels}\n    }}\n    template {{\n      metadata {{\n        labels = {labels}\n"
        "      }\n    }\n  }\n}\n\n"
    )


def _service(labels: str) -> str:
    return (
        'resource "kubernetes_service_v1" "api" {\n  metadata {\n    name = "api"\n  }\n  spec {\n'
        f"    selector = {labels}\n  }}\n}}\n"
    )


@final
class SharedPodLabels(Rule):
    id = "shared-pod-labels"
    code = "SARJ266"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Name the labels that select a group of pods once and read them everywhere.",
        rationale=(
            "A Service, disruption budget, network policy or monitor finds its pods by labels. When each writes the "
            "labels out again and one copy is changed or mistyped, validate, plan and apply still pass: the Service "
            "has no endpoints, the budget protects nothing and the policy covers no pod."
        ),
        remediation=(
            "Put the labels in a local, such as local.api_selector_labels, and use it in every selector and, "
            "when the module writes the pod template, there too. Add further labels with merge()."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only maps of plain strings are compared, and only when two or more resources of one module directory use the same map.",
            (
                "Resources count together when their namespace expression and provider alias are written the same way. A namespace "
                "that reads each or count is skipped, and so are selectors with match expressions and monitors with a "
                "namespaceSelector."
            ),
            (
                "Selectors in Deployments, stateful, daemon and replica sets, replication controllers, Services, disruption "
                "budgets, network policies and pod monitors are read, also inside kubernetes_manifest. Jobs, YAML text, Helm "
                "values, affinity terms and the peers of a network policy are not."
            ),
            "Each file reports a map once per namespace and provider alias, at its first selector or, for a manifest, at the manifest argument. .tf.json files are not reported.",
            "The rule requires a static metadata block or an inline manifest metadata object. Modules with an override file are skipped.",
        ),
        examples={
            "repeated-labels": RuleExample(
                title="The Service repeats the labels of the Deployment",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _deployment('{ app = "api" }') + _service('{ app = "api" }')},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "shared-labels": RuleExample(
                title="Both read the same local",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'locals {\n  api_selector_labels = { app = "api" }\n}\n\n'
                    + _deployment("local.api_selector_labels")
                    + _service("local.api_selector_labels")
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "elector" not in source or self.session.has_overrides(path):
            return []
        here = self.session.file_blocks(path) or blocks(source)
        users: defaultdict[_Pods, int] = defaultdict(int)
        for selector in _selectors(self.session.blocks(path) or here):
            users[selector.pods] += 1
        first: dict[_Pods, Attribute] = {}
        for selector in _selectors(here):
            if users[selector.pods] > 1:
                first.setdefault(selector.pods, selector.at)
        return [
            Diagnostic(
                path,
                at.line,
                at.col,
                self.code,
                f"{users[pods]} resources select the same pods by the literal labels {', '.join(sorted(pods.labels))}; "
                "name the labels once in a local and use it in every selector and in the pod template",
            )
            for pods, at in first.items()
        ]


def _selectors(top: Sequence[Block]) -> Iterator[_Selector]:
    for block in top:
        if block.type != "resource" or not block.labels:
            continue
        kind = block.labels[0]
        provider = block.attribute("provider")
        cluster = "" if provider is None else provider.value.strip()
        found = _manifest_selector(block, cluster) if kind == _MANIFEST else None
        if kind in _TYPED:
            found = _typed_selector(block, cluster)
        if found is not None and _PER_INSTANCE.search(found.pods.namespace) is None:
            yield found


def _typed_selector(block: Block, cluster: str) -> _Selector | None:
    if (spec := block.child("spec")) is None:
        return None
    selector = spec.child("selector") or spec.child("pod_selector")
    at = spec.attribute("selector") if selector is None else selector.attribute("match_labels")
    if (
        at is None
        or (selector is not None and selector.blocks)
        or (labels := _literal_labels(tokens(at.value))) is None
        or (metadata := block.child("metadata")) is None
    ):
        return None
    namespace = metadata.attribute("namespace")
    return _Selector(_Pods(labels, "" if namespace is None else "".join(tokens(namespace.value)), cluster), at)


def _manifest_selector(block: Block, cluster: str) -> _Selector | None:
    at = block.attribute("manifest")
    manifest = None if at is None else object_members(tokens(at.value))
    if at is None or manifest is None or literal_string("".join(manifest.get("kind", ()))) not in _KINDS:
        return None
    spec = object_members(manifest.get("spec", ())) or {}
    if "namespaceSelector" in spec:
        return None
    selector = spec.get("selector") or spec.get("podSelector") or ()
    match object_members(selector):
        case {"matchExpressions": _}:
            return None
        case {"matchLabels": labels}:
            selector = labels
        case _:
            pass
    if (pods := _literal_labels(selector)) is None:
        return None
    metadata = object_members(manifest.get("metadata", ()))
    if metadata is None:
        return None
    return _Selector(_Pods(pods, "".join(metadata.get("namespace", ())), cluster), at)


def _literal_labels(parts: tuple[str, ...]) -> frozenset[str] | None:
    labels: set[str] = set()
    for key, value in (object_members(parts) or {}).items():
        if (text := literal_string("".join(value))) is None or "${" in key or "%{" in key:
            return None
        labels.add(f'{key} = "{text}"')
    return frozenset(labels) or None
