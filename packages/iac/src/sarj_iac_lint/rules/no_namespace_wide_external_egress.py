from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import (
    blocks,
    call_arguments,
    comma_parts,
    conditional_branches,
    group_at,
    literal_string,
    nested_attributes,
    object_members,
    strip_outer_parentheses,
    tokens,
)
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
from sarj_iac_lint.rules._literal_policy import group_body, local_collections, resolve_local_tokens, static_string
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


type _Parts = tuple[str, ...]

_EMPTY_SESSION = TerraformSession({})
_MANIFEST = "kubernetes_manifest"
_ADDRESS_PARTS = 2
_POLICIES = frozenset({"kubernetes_network_policy", "kubernetes_network_policy_v1"})
_NAMESPACES = frozenset({"kubernetes_namespace", "kubernetes_namespace_v1"})
_WORKLOAD_TYPE = re.compile(
    r"kubernetes_(?:cron_job|daemon_set|daemonset|deployment|job|pod|replication_controller|stateful_set)(?:_v1)?"
)
_WORKLOAD_KINDS = frozenset(
    {"CronJob", "DaemonSet", "Deployment", "Job", "Pod", "ReplicaSet", "ReplicationController", "StatefulSet"}
)
_HOST_NETWORK = re.compile(r"\bhost_?[nN]etwork\s*[=:]\s*true\b")
_OWNED_NAMESPACE = re.compile(
    r"(?P<address>(?P<type>[a-z]\w*)\.[A-Za-z_][\w-]*)(?P<index>\[[^\[\]]*\])?\.(?P<field>metadata\[0\]\.name|namespace)"
)
_PER_INSTANCE = re.compile(r"(?<![\w.-])(?:count|each)\.")
_DNS_PORTS = frozenset({"53", "dns", "dns-tcp"})
_LIST_FUNCTIONS = frozenset({"concat", "flatten", "tolist"})
_MAX_DEPTH = 16
_SHOWN = 3


@dataclass(frozen=True, slots=True)
class _Rule:
    addresses: tuple[str, ...]
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class _Scope:
    namespace: str
    cluster: str


@dataclass(frozen=True, slots=True)
class _Module:
    resources: Mapping[str, Block]
    local_values: Mapping[str, str]

    def scope(self, block: Block) -> _Scope | None:
        namespace = self._namespace(_namespace_value(block))
        if namespace is None:
            return None
        provider = block.attribute("provider")
        return _Scope(namespace, "" if provider is None else provider.value.strip())

    def _namespace(self, value: _Parts, depth: int = 0) -> str | None:
        if not value or depth > _MAX_DEPTH:
            return None
        if (literal := static_string(value, self.local_values)) is not None:
            return literal
        text = "".join(resolve_local_tokens(value, self.local_values) or value)
        if (owned := _OWNED_NAMESPACE.fullmatch(text)) is None:
            return None if _PER_INSTANCE.search(text) else text
        owner = self.resources.get(owned["address"])
        if owner is None or owner.attribute("for_each") is not None:
            return None if _PER_INSTANCE.search(text) else text
        by_name = owned["field"] != "namespace"
        if by_name != (owned["type"] in _NAMESPACES):
            return text
        return self._namespace(_metadata_value(owner, "name") if by_name else _namespace_value(owner), depth + 1)

    def items(self, value: _Parts) -> Iterator[_Parts]:
        waiting = [value]
        seen: set[_Parts] = set()
        while waiting:
            parts = resolve_local_tokens(waiting.pop(), self.local_values)
            if not parts or parts in seen:
                continue
            seen.add(parts)
            if parts[0] == "{":
                yield parts
            else:
                waiting.extend(reversed(_members(parts)))

    def is_absent(self, value: _Parts | None) -> bool:
        return value is None or resolve_local_tokens(value, self.local_values) in {("null",), ("[", "]")}


def _example(selector: str, internet: str = "") -> str:
    return (
        'resource "kubernetes_deployment_v1" "api" {\n  metadata {\n    name      = "api"\n    namespace = "shop"\n  }\n}\n\n'
        'resource "kubernetes_cron_job_v1" "cleanup" {\n'
        '  metadata {\n    name      = "cleanup"\n    namespace = "shop"\n  }\n}\n\n'
        f"{internet}"
        'resource "kubernetes_network_policy_v1" "defaults" {\n'
        '  metadata {\n    name      = "defaults"\n    namespace = "shop"\n  }\n'
        f'  spec {{\n    pod_selector {{}}\n    policy_types = ["Egress"]\n{selector}  }}\n}}\n'
    )


_DNS_RULE = (
    "    egress {\n      to {\n        namespace_selector {\n"
    '          match_labels = { "kubernetes.io/metadata.name" = "kube-system" }\n        }\n      }\n'
    '      ports {\n        protocol = "UDP"\n        port     = "53"\n      }\n    }\n'
)
_INTERNET_RULE = (
    '    egress {\n      to {\n        ip_block {\n          cidr = "0.0.0.0/0"\n        }\n      }\n'
    '      ports {\n        protocol = "TCP"\n        port     = "443"\n      }\n    }\n'
)


@final
class NoNamespaceWideExternalEgress(Rule):
    id = "no-namespace-wide-external-egress"
    code = "SARJ294"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Grant egress to IP addresses per workload, not to every pod of a namespace.",
        rationale=(
            "An empty pod selector covers every pod of the namespace, also those added later. An egress rule for the "
            "internet, a database address or the metadata server, written for one workload, then opens the same path "
            "from caches, proxies and one-off jobs that never use it. A break-in to any of them can send data out or "
            "fetch cloud credentials."
        ),
        remediation=(
            "First add a policy whose pod selector names the pods that need the address, and move the rule there. Then "
            "remove the rule from the namespace-wide policy, but keep that policy with DNS: without it the other pods "
            "are not restricted at all. Policies add up, so the named pods keep DNS. Give Job pods a label to select."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A policy is reported only when its own module declares two or more workloads in the same namespace, as "
                "typed resources or as kubernetes_manifest with a literal kind. Pods from Helm releases, YAML files, "
                "operators and other modules are not seen, and neither are workloads on the host network, which no "
                "policy covers."
            ),
            (
                "A rule counts when it has an IP block or no destination at all. Rules for DNS ports only, and rules "
                "for pods or namespaces, are not reported."
            ),
            (
                "Namespaces are compared through literals, locals and the namespace resource or release that declares "
                "them. A namespace that reads each or count is skipped."
            ),
            (
                "It is also reported when all workloads need the address today, or when only one of the workloads "
                "exists at a time: naming the pods still keeps the next workload out."
            ),
            "Modules with an override file are skipped. .tf.json files are not reported.",
        ),
        examples={
            "internet-for-every-pod": RuleExample(
                title="The cleanup job may reach the internet because the API needs it",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example(_DNS_RULE + _INTERNET_RULE)},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "internet-for-one-workload": RuleExample(
                title="Only the API may reach the internet; every pod keeps DNS",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": _example(
                        _DNS_RULE,
                        'resource "kubernetes_network_policy_v1" "api_to_internet" {\n'
                        '  metadata {\n    name      = "api-to-internet"\n    namespace = "shop"\n  }\n'
                        '  spec {\n    pod_selector {\n      match_labels = { app = "api" }\n    }\n'
                        f'    policy_types = ["Egress"]\n{_INTERNET_RULE}  }}\n}}\n\n',
                    )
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
        if path.suffix.lower() != ".tf" or "egress" not in source or self.session.has_overrides(path):
            return []
        here = self.session.file_blocks(path) or blocks(source)
        everything = tuple(self.session.blocks(path) or here)
        module = _Module(
            {".".join(block.labels): block for block in everything if _is_resource(block)},
            local_collections(everything),
        )
        found: list[Diagnostic] = []
        for block in filter(_is_resource, here):
            rules = tuple(_namespace_wide_rules(block, module))
            if not rules or (scope := module.scope(block)) is None:
                continue
            workloads = [
                address
                for address, other in module.resources.items()
                if _is_workload(other) and module.scope(other) == scope
            ]
            if len(workloads) > 1:
                found.append(
                    Diagnostic(
                        path,
                        rules[0].line,
                        rules[0].col,
                        self.code,
                        _message(rules, workloads),
                        severity=DefaultLevel.WARNING,
                    )
                )
        return found


def _message(rules: Sequence[_Rule], workloads: Sequence[str]) -> str:
    addresses = dict.fromkeys(address for rule in rules for address in rule.addresses)
    return (
        f"every pod of the namespace may reach {_listed(tuple(addresses))}, including {_listed(workloads)}; move this egress to a "
        "policy whose pod selector names the pods that need it, and keep the namespace-wide policy for DNS"
    )


def _listed(names: Sequence[str]) -> str:
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    return ", ".join(names[:_SHOWN]) + more


def _is_resource(block: Block) -> bool:
    return block.type == "resource" and len(block.labels) == _ADDRESS_PARTS


def _is_workload(block: Block) -> bool:
    if block.labels[0] == _MANIFEST:
        value = "".join(_manifest(block).get("kind", ()))
        return literal_string(value) in _WORKLOAD_KINDS and not _on_host_network(block)
    return _WORKLOAD_TYPE.fullmatch(block.labels[0]) is not None and not _on_host_network(block)


def _on_host_network(block: Block) -> bool:
    return any(
        _HOST_NETWORK.search(f"{attribute.name} = {attribute.value}") is not None
        for attribute in nested_attributes(block)
    )


def _manifest(block: Block) -> dict[str, _Parts]:
    manifest = block.attribute("manifest")
    return {} if manifest is None else object_members(strip_outer_parentheses(tokens(manifest.value))) or {}


def _namespace_value(block: Block) -> _Parts:
    if block.labels[0] == _MANIFEST:
        return (object_members(_manifest(block).get("metadata", ())) or {}).get("namespace", ())
    if (own := block.attribute("namespace")) is not None:
        return tokens(own.value)
    return _metadata_value(block, "namespace")


def _metadata_value(block: Block, name: str) -> _Parts:
    metadata = block.child("metadata")
    value = None if metadata is None else metadata.attribute(name)
    return () if value is None else tokens(value.value)


def _namespace_wide_rules(block: Block, module: _Module) -> Iterator[_Rule]:
    if block.labels[0] in _POLICIES:
        yield from _typed_rules(block, module)
    elif block.labels[0] == _MANIFEST:
        yield from _manifest_rules(block, module)


def _typed_rules(block: Block, module: _Module) -> Iterator[_Rule]:
    spec = block.child("spec")
    selector = None if spec is None else spec.child("pod_selector")
    if spec is None or selector is None or selector.blocks:
        return
    types = spec.attribute("policy_types")
    if types is None or not _covers_egress(tokens(types.value), module):
        return
    if any(not _selects_all(tokens(attribute.value), module) for attribute in selector.attributes):
        return
    for rule in _children(spec, "egress"):
        ports = [{item.name: tokens(item.value) for item in port.attributes} for port in _children(rule, "ports")]
        if ports and all(map(_is_dns, ports)):
            continue
        peers = tuple(_children(rule, "to"))
        cidrs = tuple(
            cidr.value.strip()
            for peer in peers
            for ip_block in _children(peer, "ip_block")
            if (cidr := ip_block.attribute("cidr")) is not None
        )
        if cidrs or not peers:
            yield _Rule(cidrs or ("any address",), rule.line, rule.col)


def _children(block: Block, name: str) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == name:
            yield child
        elif child.type == "dynamic" and child.labels == (name,) and (content := child.child("content")) is not None:
            yield content


def _manifest_rules(block: Block, module: _Module) -> Iterator[_Rule]:
    at = block.attribute("manifest")
    manifest = _manifest(block)
    spec = object_members(manifest.get("spec", ())) or {}
    if at is None or literal_string("".join(manifest.get("kind", ()))) != "NetworkPolicy" or "egress" not in spec:
        return
    selector = object_members(resolve_local_tokens(spec.get("podSelector", ()), module.local_values) or ())
    if selector is None or any(not _selects_all(value, module) for value in selector.values()):
        return
    if "policyTypes" in spec and not _covers_egress(spec["policyTypes"], module):
        return
    for item in module.items(spec["egress"]):
        if (rule := object_members(item)) is None:
            continue
        ports = [object_members(port) or {} for port in module.items(rule.get("ports", ()))]
        if ports and all(map(_is_dns, ports)):
            continue
        if module.is_absent(rule.get("to")):
            yield _Rule(("any address",), at.line, at.col)
            continue
        cidrs = tuple(
            " ".join((object_members(ip_block) or {}).get("cidr", ("an IP block",)))
            for peer in module.items(rule["to"])
            if (ip_block := (object_members(peer) or {}).get("ipBlock")) is not None
        )
        if cidrs:
            yield _Rule(cidrs, at.line, at.col)


def _covers_egress(value: _Parts, module: _Module) -> bool:
    return '"Egress"' in (resolve_local_tokens(value, module.local_values) or ())


def _selects_all(value: _Parts, module: _Module) -> bool:
    return resolve_local_tokens(value, module.local_values) in {("null",), ("{", "}"), ("[", "]")}


def _is_dns(port: Mapping[str, _Parts]) -> bool:
    text = "".join(port.get("port", ()))
    return (literal_string(text) or text) in _DNS_PORTS and port.keys().isdisjoint({"end_port", "endPort"})


def _members(parts: _Parts) -> tuple[_Parts, ...]:
    if branches := conditional_branches(parts):
        return branches
    if parts[0] in _LIST_FUNCTIONS:
        return call_arguments(parts) or ()
    body = group_body(parts, "[", "]") or ()
    return _comprehension(body) if body[:1] == ("for",) else comma_parts(body)


def _comprehension(body: _Parts) -> tuple[_Parts, ...]:
    depth = 0
    for index, part in enumerate(body):
        depth += (part in {"(", "[", "{"}) - (part in {")", "]", "}"})
        if part == ":" and depth == 0:
            return (group_at(body, index + 1),)
    return ()
