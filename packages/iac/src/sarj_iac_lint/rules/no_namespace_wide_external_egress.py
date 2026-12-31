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
from sarj_iac_lint.rules._literal_policy import (
    NUMERIC_INDEX,
    group_body,
    local_collections,
    resolve_local_tokens,
    static_string,
)
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


type _Parts = tuple[str, ...]

_EMPTY_SESSION = TerraformSession({})
_MANIFEST = "kubernetes_manifest"
_ADDRESS_PARTS = 2
_RELEASE = "helm_release"
_DEFAULT_NAMESPACE = ('"default"',)
_EMPTY = frozenset({("null",), ("{", "}"), ("[", "]")})
_POLICIES = frozenset({"kubernetes_network_policy", "kubernetes_network_policy_v1"})
_NAMESPACES = frozenset({"kubernetes_namespace", "kubernetes_namespace_v1"})
_WORKLOAD_TYPE = re.compile(
    r"kubernetes_(?:cron_job|daemon_set|daemonset|deployment|job|pod|replication_controller|stateful_set)(?:_v1)?"
)
_WORKLOAD_KINDS = frozenset(
    {"CronJob", "DaemonSet", "Deployment", "Job", "Pod", "ReplicaSet", "ReplicationController", "StatefulSet"}
)
_OWNED_NAMESPACE = re.compile(
    r"(?P<address>(?P<type>[a-z]\w*)\.[A-Za-z_][\w-]*)(?P<index>\[[^\[\]]*\])?\.(?P<field>metadata\[0\]\.name|id|namespace)"
)
_INTERPOLATION = re.compile(r"\$\{\s*([\w.\[\]-]+)\s*\}")
_PER_INSTANCE = re.compile(r"(?<![\w.-])(?:count|each)\.")
_ITERATED = re.compile(r"[A-Za-z_][\w-]*\.value")
_ANYWHERE = "any address"
_DNS_PORTS = frozenset({"53", "dns", "dns-tcp"})
_LIST_FUNCTIONS = frozenset({"concat", "distinct", "flatten", "tolist"})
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
class _Workload:
    address: str
    instances: int


@dataclass(frozen=True, slots=True)
class _Module:
    resources: Mapping[str, Block]
    local_values: Mapping[str, str]

    def resolve(self, value: _Parts) -> _Parts:
        return resolve_local_tokens(value, self.local_values) or ()

    def members(self, value: _Parts) -> dict[str, _Parts] | None:
        return object_members(self.resolve(value))

    def manifest(self, block: Block) -> dict[str, _Parts]:
        value = block.attribute("manifest")
        return {} if value is None else self.members(tokens(value.value)) or {}

    def kind(self, block: Block) -> str | None:
        return static_string(self.manifest(block).get("kind", ()), self.local_values)

    def scope(self, block: Block) -> _Scope | None:
        if (namespace := self._declared(block)) is None:
            return None
        provider = block.attribute("provider")
        return _Scope(namespace, "" if provider is None else provider.value.strip())

    def _declared(self, block: Block, depth: int = 0) -> str | None:
        if block.labels[0] == _MANIFEST:
            metadata = self.members(self.manifest(block).get("metadata", ()))
            value = None if metadata is None else metadata.get("namespace", _DEFAULT_NAMESPACE)
        elif block.labels[0] == _RELEASE:
            value = _tokens_of(block, "namespace") or _DEFAULT_NAMESPACE
        else:
            metadata_block = block.child("metadata")
            value = None if metadata_block is None else _tokens_of(metadata_block, "namespace") or _DEFAULT_NAMESPACE
        return None if value is None else self._namespace(value, depth)

    def _namespace(self, value: _Parts, depth: int) -> str | None:
        parts = self.resolve(value)
        if not parts or depth > _MAX_DEPTH:
            return None
        if parts == ("null",):
            return "default"
        if (literal := static_string(parts, self.local_values)) is not None:
            return literal
        text = NUMERIC_INDEX.sub(r"[\1]", "".join(parts))
        if len(parts) == 1 and text.startswith('"'):
            text = _INTERPOLATION.sub(lambda match: self._namespace(tokens(match[1]), depth + 1) or match[0], text)
            return None if _PER_INSTANCE.search(text) else literal_string(text) or text
        if _PER_INSTANCE.search(text):
            return None
        owned = _OWNED_NAMESPACE.fullmatch(text)
        owner = None if owned is None else self.resources.get(owned["address"])
        if owned is None or owner is None or owner.attribute("for_each") is not None:
            return text
        if owned["type"] == _RELEASE and owned["field"] == "namespace":
            return self._declared(owner, depth + 1) or text
        metadata = owner.child("metadata")
        if owned["type"] not in _NAMESPACES or owned["field"] == "namespace" or metadata is None:
            return text
        return self._namespace(_tokens_of(metadata, "name"), depth + 1) or f"{owned['address']}{owned['index'] or ''}"

    def workloads(self) -> dict[_Scope, list[_Workload]]:
        found: dict[_Scope, list[_Workload]] = {}
        for address, block in self.resources.items():
            is_manifest = block.labels[0] == _MANIFEST
            if not (self.kind(block) in _WORKLOAD_KINDS if is_manifest else _WORKLOAD_TYPE.fullmatch(block.labels[0])):
                continue
            instances = self._instances(block)
            if instances and not self._on_host_network(block) and (scope := self.scope(block)) is not None:
                found.setdefault(scope, []).append(_Workload(address, instances))
        return found

    def _instances(self, block: Block) -> int:
        if self.resolve(_tokens_of(block, "count")) == ("0",):
            return 0
        each = self.resolve(_tokens_of(block, "for_each"))
        return 0 if each in _EMPTY else max(len(object_members(each) or _elements(each)), 1)

    def _on_host_network(self, block: Block) -> bool:
        for attribute in nested_attributes(block):
            parts = (attribute.name, "=", *tokens(attribute.value))
            for index, part in enumerate(parts):
                if part.strip('"') in {"host_network", "hostNetwork"} and self.resolve(
                    parts[index + 2 : index + 3]
                ) == ("true",):
                    return True
        return False

    def items(self, value: _Parts) -> Iterator[_Parts]:
        waiting = [value]
        seen: set[_Parts] = set()
        while waiting:
            parts = self.resolve(waiting.pop())
            if not parts or parts in seen:
                continue
            seen.add(parts)
            if parts[0] == "{":
                yield parts
            else:
                waiting.extend(reversed(_members(parts)))

    def children(self, block: Block, name: str) -> Iterator[Block]:
        for child in block.blocks:
            if child.type == name:
                yield child
            elif (
                child.type == "dynamic" and child.labels == (name,) and (content := child.child("content")) is not None
            ) and self.resolve(_tokens_of(child, "for_each")) not in _EMPTY:
                yield content

    def is_empty(self, value: _Parts) -> bool:
        return self.resolve(value) in _EMPTY

    def covers_egress(self, value: _Parts) -> bool:
        return '"Egress"' in self.resolve(value)

    def is_dns(self, port: Mapping[str, _Parts]) -> bool:
        first = self._port(port.get("port", ()))
        last = self._port(port.get("end_port") or port.get("endPort") or ()) or first
        return first in _DNS_PORTS and first == last

    def _port(self, value: _Parts) -> str:
        text = "".join(self.resolve(value))
        return literal_string(text) or text if text else ""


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
            "Add a policy whose pod selector names the pods that need the address, and move the rule there. Keep the "
            "namespace-wide policy with DNS: without it the other pods are not restricted at all. Policies add up, so the "
            "named pods keep DNS. Let the namespace-wide policy depend on the new one with depends_on, or the named pods "
            "can lose the connection during the apply. Give Job pods a label to select."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A policy is reported only when its own module declares two or more workloads in the same namespace, as "
                "typed resources or as kubernetes_manifest. A workload with a literal for_each counts once per entry, and "
                "any other for_each or count counts once. Pods from Helm releases, YAML files, operators and other modules "
                "are not seen. Workloads on the host network are left out, because no policy covers them."
            ),
            (
                "A rule counts when it has an IP block or no destination at all. Rules for port 53 only, and rules "
                "for pods or namespaces, are not reported. In a manifest, each egress entry must be an object in a list, a "
                "local, concat(), flatten(), distinct(), a conditional or a for expression."
            ),
            (
                "Only a selector without any term counts as empty. One that matches every pod in another way, such as "
                "DoesNotExist on an unused label, is not reported."
            ),
            (
                "Namespaces are compared through literals, whole locals and the namespace resource or release that declares "
                "them. A namespace that reads each or count is skipped, and so is one inside a local object."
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
        policies = [
            (block, rules)
            for block in filter(_is_resource, here)
            if (rules := tuple(_namespace_wide_rules(block, module)))
        ]
        workloads = module.workloads() if policies else {}
        return [
            Diagnostic(path, rule.line, rule.col, self.code, _message(rule, found), severity=DefaultLevel.WARNING)
            for block, rules in policies
            if (scope := module.scope(block)) is not None
            and (found := workloads.get(scope))
            and sum(workload.instances for workload in found) > 1
            for rule in rules
        ]


def _message(rule: _Rule, workloads: Sequence[_Workload]) -> str:
    return (
        f"every pod of the namespace may reach {_listed(tuple(dict.fromkeys(rule.addresses)))}, including "
        f"{_listed([workload.address for workload in workloads])}; move this egress to a policy whose pod selector names the pods that need it, and keep "
        "the namespace-wide policy for DNS"
    )


def _listed(names: Sequence[str]) -> str:
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    return ", ".join(names[:_SHOWN]) + more


def _is_resource(block: Block) -> bool:
    return block.type == "resource" and len(block.labels) == _ADDRESS_PARTS


def _tokens_of(block: Block, name: str) -> _Parts:
    attribute = block.attribute(name)
    return () if attribute is None else tokens(attribute.value)


def _namespace_wide_rules(block: Block, module: _Module) -> Iterator[_Rule]:
    if block.labels[0] in _POLICIES:
        yield from _typed_rules(block, module)
    elif block.labels[0] == _MANIFEST and module.kind(block) == "NetworkPolicy":
        yield from _manifest_rules(block, module)


def _typed_rules(block: Block, module: _Module) -> Iterator[_Rule]:
    spec = block.child("spec")
    if spec is None or not _typed_policy_is_namespace_wide(spec, module):
        return
    for rule in module.children(spec, "egress"):
        if addresses := _typed_addresses(rule, module):
            yield _Rule(addresses, rule.line, rule.col)


def _manifest_rules(block: Block, module: _Module) -> Iterator[_Rule]:
    at = block.attribute("manifest")
    spec = module.members(module.manifest(block).get("spec", ()))
    if at is None or spec is None or not _manifest_policy_is_namespace_wide(spec, module):
        return
    rules = (module.members(item) or {} for item in module.items(spec.get("egress", ())))
    if addresses := tuple(address for rule in rules for address in _manifest_addresses(rule, module)):
        yield _Rule(addresses, at.line, at.col)


def _typed_policy_is_namespace_wide(spec: Block, module: _Module) -> bool:
    selector = spec.child("pod_selector")
    return (
        selector is not None
        and not selector.blocks
        and all(module.is_empty(tokens(attribute.value)) for attribute in selector.attributes)
        and module.covers_egress(_tokens_of(spec, "policy_types"))
    )


def _manifest_policy_is_namespace_wide(spec: Mapping[str, _Parts], module: _Module) -> bool:
    selector = module.members(spec.get("podSelector", ()))
    return (
        selector is not None
        and all(map(module.is_empty, selector.values()))
        and ("policyTypes" not in spec or module.covers_egress(spec["policyTypes"]))
    )


def _typed_addresses(rule: Block, module: _Module) -> tuple[str, ...]:
    ports = list(_typed_ports(rule, module))
    if ports and all(map(module.is_dns, ports)):
        return ()
    if not any(peer.type == "to" or peer.labels == ("to",) for peer in rule.blocks):
        return (_ANYWHERE,)
    return tuple(
        _address(_tokens_of(ip_block, "cidr"))
        for peer in module.children(rule, "to")
        for ip_block in module.children(peer, "ip_block")
    )


def _typed_ports(rule: Block, module: _Module) -> Iterator[dict[str, _Parts]]:
    for child in rule.blocks:
        if child.type == "ports":
            yield {item.name: tokens(item.value) for item in child.attributes}
        elif child.type == "dynamic" and child.labels == ("ports",) and (content := child.child("content")) is not None:
            port = {item.name: tokens(item.value) for item in content.attributes}
            iterated = _elements(module.resolve(_tokens_of(child, "for_each")))
            if iterated and _ITERATED.fullmatch("".join(port.get("port", ()))):
                yield from ({**port, "port": element} for element in iterated)
            else:
                yield port


def _manifest_addresses(rule: Mapping[str, _Parts], module: _Module) -> tuple[str, ...]:
    ports = [module.members(port) or {} for port in module.items(rule.get("ports", ()))]
    if ports and all(map(module.is_dns, ports)):
        return ()
    if "to" not in rule or module.is_empty(rule["to"]):
        return (_ANYWHERE,)
    blocks_of_peers = ((module.members(peer) or {}).get("ipBlock") for peer in module.items(rule["to"]))
    return tuple(
        _address((module.members(ip_block) or {}).get("cidr", ()))
        for ip_block in blocks_of_peers
        if ip_block is not None
    )


def _address(cidr: _Parts) -> str:
    text = "".join(cidr)
    return "an IP block" if not text or _ITERATED.fullmatch(text) else text


def _elements(parts: _Parts) -> tuple[_Parts, ...]:
    if parts[:2] == ("toset", "("):
        parts = (call_arguments(parts) or ((),))[0]
    body = group_body(parts, "[", "]") or ()
    return () if body[:1] == ("for",) else comma_parts(body)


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
