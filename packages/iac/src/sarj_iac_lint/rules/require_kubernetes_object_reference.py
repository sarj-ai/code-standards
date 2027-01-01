from collections import defaultdict
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import (
    blocks,
    group_at,
    literal_string,
    literal_token,
    nested_attributes,
    object_members,
    template_expressions,
    tokens,
)
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import local_collections, resolve_local_tokens
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_MANIFEST = "kubernetes_manifest"
_ADDRESS_PARTS = 2
_INPUT_NAMESPACE = re.compile(r"var\.[\w-]+")
_DEPENDENCY = re.compile(r"(?<![\w.-])(?:resource\.)?((?:(?:data|ephemeral)\.)?[\w-]+\.[\w-]+)(?![\w-])")
_PER_INSTANCE = re.compile(r"\b(?:each|count)\.")
_CERT_MANAGER = "cert-manager.io"
_GATEWAY_API = "gateway.networking.k8s.io"
_API_GROUPS: Final[Mapping[str, str]] = {"Gateway": _GATEWAY_API, "GatewayClass": _GATEWAY_API, "Service": ""}
_SERVICE_ACCOUNTS = frozenset(
    {
        "kubernetes_default_service_account",
        "kubernetes_default_service_account_v1",
        "kubernetes_service_account",
        "kubernetes_service_account_v1",
    }
)
_READY_AFTER_READER = frozenset({"Certificate", "PersistentVolumeClaim"})
_ISSUERS = frozenset({"ClusterIssuer", "Issuer"})
_CLUSTER_SCOPED = frozenset({"ClusterIssuer", "ClusterSecretStore", "GatewayClass"})
_OWNERS: Final[Mapping[str, str]] = {
    "kubernetes_config_map": "ConfigMap",
    "kubernetes_config_map_v1": "ConfigMap",
    "kubernetes_deployment": "Deployment",
    "kubernetes_deployment_v1": "Deployment",
    "kubernetes_persistent_volume_claim": "PersistentVolumeClaim",
    "kubernetes_persistent_volume_claim_v1": "PersistentVolumeClaim",
    "kubernetes_secret": "Secret",
    "kubernetes_secret_v1": "Secret",
    "kubernetes_service": "Service",
    "kubernetes_service_account": "ServiceAccount",
    "kubernetes_service_account_v1": "ServiceAccount",
    "kubernetes_service_v1": "Service",
    "kubernetes_stateful_set": "StatefulSet",
    "kubernetes_stateful_set_v1": "StatefulSet",
}
_MANIFEST_OWNERS = frozenset({*_OWNERS.values(), "Gateway", "Issuer", "SecretStore", *_CLUSTER_SCOPED})
_REFERENCES: Final[Mapping[str, tuple[str, ...]]] = {
    "config_map": ("ConfigMap", "name"),
    "config_map_key_ref": ("ConfigMap", "name"),
    "config_map_ref": ("ConfigMap", "name"),
    "persistent_volume_claim": ("PersistentVolumeClaim", "claim_name"),
    "secret": ("Secret", "secret_name", "name"),
    "secret_key_ref": ("Secret", "name"),
    "secret_ref": ("Secret", "name"),
}
_MANIFEST_REFERENCES: Final[Mapping[str, tuple[str, ...]]] = {
    "configMap": ("ConfigMap", "name"),
    "configMapKeyRef": ("ConfigMap", "name"),
    "configMapRef": ("ConfigMap", "name"),
    "persistentVolumeClaim": ("PersistentVolumeClaim", "claimName"),
    "secret": ("Secret", "secretName", "name"),
    "secretKeyRef": ("Secret", "name"),
    "secretRef": ("Secret", "name"),
}
_KIND_REFERENCES = frozenset({"issuerRef", "scaleTargetRef", "scale_target_ref", "secretStoreRef"})
_NAME_FIELDS: Final[Mapping[str, str]] = {"gatewayClassName": "GatewayClass", "serviceAccountName": "ServiceAccount"}
_GATEWAY_DEFAULT_KINDS: Final[Mapping[str, str]] = {
    "backendRefs": "Service",
    "certificateRefs": "Secret",
    "parentRefs": "Gateway",
    "targetRef": "",
    "targetRefs": "",
}
_IDENTITY_MEMBER = re.compile(
    r'"serviceAccount:[^"]+\.svc\.id\.goog\[(?P<namespace>[^/\[\]]+|\$\{.+\})/(?P<name>[^/\[\]${}]+)\]"', re.DOTALL
)
_NAMESPACE_NAME = re.compile(r"kubernetes_namespace(?:_v1)?\.[\w-]+(?:\[0\])?\.metadata\[0\]\.name")
_RELEASE_NAMESPACE = re.compile(r"helm_release\.[\w-]+(?:\[0\])?\.namespace")
_ONE_TEMPLATE = re.compile(r'"\$\{(?P<expression>[^{}]+)\}"')
_MAX_NAMESPACE_STEPS = 4
_OPEN = frozenset("{[(")
_CLOSE = frozenset("}])")


@dataclass(frozen=True, slots=True)
class _Object:
    kind: str
    name: str
    namespace: str
    cluster: str


@dataclass(frozen=True, slots=True)
class _Owner:
    block: Block
    reference: str
    count: str | None


@dataclass(frozen=True, slots=True)
class _Declaration:
    kind: str
    name: str
    field: str


@dataclass(frozen=True, slots=True)
class _Reference:
    field: str
    kind: str
    name: str
    at: Attribute
    namespace: str | None = None


def _store_and_secret(name: str, tail: str) -> str:
    return (
        'resource "kubernetes_manifest" "store" {\n  manifest = {\n    apiVersion = "external-secrets.io/v1"\n'
        '    kind       = "ClusterSecretStore"\n    metadata   = { name = "gcp-secrets" }\n  }\n}\n\n'
        'resource "kubernetes_manifest" "api" {\n  manifest = {\n    apiVersion = "external-secrets.io/v1"\n'
        '    kind       = "ExternalSecret"\n    metadata   = { name = "api", namespace = "voice" }\n    spec = {\n'
        f'      secretStoreRef = {{ kind = "ClusterSecretStore", name = {name} }}\n    }}\n  }}\n{tail}}}\n'
    )


@final
class RequireKubernetesObjectReference(Rule):
    id = "require-kubernetes-object-reference"
    code = "SARJ267"
    documentation = RuleDocumentation(
        summary="Read the name of a Secret, ConfigMap or other Kubernetes object from the resource that declares it.",
        rationale=(
            "A pod or an ExternalSecret that writes out the name of an object declared in the same module gives Terraform "
            "no dependency on it. Validate and plan accept a misspelt or outdated name, and the pod then waits "
            "for a Secret that never appears. A fresh apply can also create the reader first unless depends_on states the relation again."
        ),
        remediation=(
            "Read the name from the declaring resource: <resource>.metadata[0].name, or "
            "kubernetes_manifest.<name>.manifest.metadata.name for a manifest. A workload identity member takes both metadata[0].namespace and metadata[0].name of the account, not its id: the id is unknown until the account exists. Then delete that resource from depends_on."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only plain string names are compared, and only with an object of the same kind in the same module directory whose "
                "provider alias and namespace match. Namespace expressions must match exactly unless a local resolves to a string literal or a direct input variable. "
                "A name that two resources declare is skipped, and so "
                "are a namespace that reads each or count and metadata that is not a plain object. A reference with a namespace of its own is "
                "compared by that namespace in Gateway API fields and skipped elsewhere."
            ),
            (
                "Read are environment and volume sources for Secrets, ConfigMaps and volume claims, service account names, scale "
                "targets, secret stores and issuers with a written kind, and in manifests gatewayClassName, parentRefs, backendRefs, "
                "certificateRefs, targetRef and targetRefs. Role bindings, Ingress backends, image pull secrets, parametersRef, a dynamic block "
                "that is itself the reference, YAML text, Helm values and module inputs are not."
            ),
            "A Secret counts as declared by a Secret, by an ExternalSecret that owns its target, or by a Certificate. The last two are skipped when their spec or target is not a plain object.",
            "In a google_ resource, a member that spells out namespace/name in svc.id.goog[...] is compared with service accounts declared as typed resources; the namespace is followed through locals, namespace resources and Helm releases. The project of the identity pool is not compared. A members list, a name read from a local and an account declared as a manifest are not.",
            "A declaration with count is matched only by a resource with the same count expression. Those with for_each are skipped.",
            "A typed volume claim counts only with wait_until_bound = false. By default Terraform waits until the claim is bound, and a claim whose storage class waits for its first Pod would then block the workload that reads its name. A claim or Certificate declared as a manifest is skipped when it has wait or wait_for, for the same reason: a certificate can need the Gateway that reads its Secret.",
            "The secret block of a service account is not read: Kubernetes deletes a token Secret whose account does not exist.",
            "A reference with optional = true is skipped, because its reader may start before the object exists.",
            "References back to the reader are skipped, including paths through locals, resources, data sources, ephemeral resources and module calls in this directory. Two reports can close a cycle together: an issuer that reads its Gateway, a Certificate and that Gateway. Fix one and run the check again. A loop variable that shadows an address can hide a safe suggestion. A module call counts as one step, whatever its outputs read. Dependencies through provider configurations and variable validations are not followed. The parentRefs of an issuer's HTTP solver are skipped, because the Gateway usually waits for its certificate.",
            "Modules with an override file are skipped. .tf.json files are not reported.",
        ),
        examples={
            "repeated-store-name": RuleExample(
                title="The ExternalSecret writes the name of the store and orders itself by hand",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _store_and_secret('"gcp-secrets"', "  depends_on = [kubernetes_manifest.store]\n")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "referenced-store": RuleExample(
                title="The ExternalSecret reads the name from the store",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _store_and_secret("kubernetes_manifest.store.manifest.metadata.name", "")},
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
        may_refer = "kubernetes_" in source or "svc.id.goog[" in source
        if path.suffix.lower() != ".tf" or not may_refer or self.session.has_overrides(path):
            return []
        here = self.session.file_blocks(path) or blocks(source)
        module_blocks = self.session.blocks(path) or here
        return [*self._written_names(path, here, module_blocks), *self._written_identities(path, here, module_blocks)]

    def _written_identities(
        self, path: Path, here: Sequence[Block], module_blocks: Sequence[Block]
    ) -> Iterator[Diagnostic]:
        for block in here:
            member = block.attribute("member")
            if member is None or not _is_resource(block, "google_"):
                continue
            written = _IDENTITY_MEMBER.fullmatch(member.value.strip())
            if written is None or (account := _account(module_blocks, block, written)) is None:
                continue
            yield Diagnostic(
                path,
                member.line,
                member.col,
                self.code,
                f'member writes out ServiceAccount "{written["name"]}", which this module declares; '
                f"use ${{{account}.metadata[0].namespace}}/${{{account}.metadata[0].name}} in the brackets and drop any depends_on entry for that resource",
            )

    def _written_names(self, path: Path, here: Sequence[Block], module_blocks: Sequence[Block]) -> list[Diagnostic]:
        local_values = local_collections(tuple(module_blocks))
        if not (owners := _owners(module_blocks, local_values)):
            return []
        return [
            Diagnostic(
                path,
                reference.at.line,
                reference.at.col,
                self.code,
                f'{reference.field} writes out {reference.kind} "{reference.name}", which this module declares; '
                f"use {owner.reference} and drop any depends_on entry for that resource",
            )
            for block in here
            if _is_kubernetes(block)
            for reference in dict.fromkeys(_references(block))
            if (target := _object(block, reference.kind, reference.name, local_values, reference.namespace)) is not None
            and (owner := owners.get(target)) is not None
            and owner.block.labels != block.labels
            and owner.count in {None, _text(block.attribute("count"))}
            and not _reads(owner.block, block, module_blocks)
        ]


def _account(module_blocks: Sequence[Block], reader: Block, written: re.Match[str]) -> str | None:
    namespace = _resolved(module_blocks, f'"{written["namespace"]}"')
    found = [
        block
        for block in module_blocks
        if _is_kubernetes(block)
        and _OWNERS.get(block.labels[0]) == "ServiceAccount"
        and (declared := _typed_owner(block)) is not None
        and declared.name == written["name"]
        and _resolved(module_blocks, _namespace(block) or "") == namespace
    ]
    if len(found) != 1 or found[0].attribute("for_each") is not None or _PER_INSTANCE.search(namespace) is not None:
        return None
    count = _text(found[0].attribute("count"))
    if count not in {None, _text(reader.attribute("count"))} or _reads(found[0], reader, module_blocks):
        return None
    return ".".join(found[0].labels) + ("" if count is None else "[0]")


def _resolved(module_blocks: Sequence[Block], expression: str) -> str:
    for _ in range(_MAX_NAMESPACE_STEPS):
        text = expression.strip()
        if (template := _ONE_TEMPLATE.fullmatch(text)) is not None:
            text = template["expression"].strip()
        if (declared := _declared_namespace(module_blocks, text)) is None:
            return text
        expression = declared
    return expression


def _declared_namespace(module_blocks: Sequence[Block], text: str) -> str | None:
    if text.startswith("local."):
        values = [
            value
            for block in module_blocks
            if block.type == "locals" and (value := _text(block.attribute(text.removeprefix("local.")))) is not None
        ]
        return values[0] if values else None
    if _NAMESPACE_NAME.fullmatch(text) is None and _RELEASE_NAMESPACE.fullmatch(text) is None:
        return None
    address = text.replace("[0]", "").split(".")[:_ADDRESS_PARTS]
    block = next((block for block in module_blocks if block.type == "resource" and [*block.labels] == address), None)
    if block is None:
        return None
    if block.labels[0] == "helm_release":
        return _text(block.attribute("namespace"))
    metadata = block.child("metadata")
    return None if metadata is None else _text(metadata.attribute("name"))


def _is_kubernetes(block: Block) -> bool:
    return _is_resource(block, "kubernetes_")


def _is_resource(block: Block, prefix: str) -> bool:
    return block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0].startswith(prefix)


def _text(attribute: Attribute | None) -> str | None:
    return None if attribute is None else "".join(tokens(attribute.value))


def _name(parts: Sequence[str]) -> str | None:
    return literal_string("".join(parts))


def _reads(owner: Block, reader: Block, module_blocks: Sequence[Block]) -> bool:
    target = ".".join(reader.labels)
    remaining = {
        ("" if block.type == "resource" else f"{block.type}.") + ".".join(block.labels): _block_dependencies(block)
        for block in module_blocks
        if block.type in {"resource", "data", "ephemeral", "module"}
    }
    remaining.update(
        {f"local.{name}": _dependencies(value) for name, value in local_collections(tuple(module_blocks)).items()}
    )
    pending = list(_block_dependencies(owner))
    while pending:
        address = pending.pop()
        if address == target:
            return True
        if (dependencies := remaining.pop(address, None)) is not None:
            pending.extend(dependencies)
    return False


def _block_dependencies(block: Block) -> Iterator[str]:
    for attribute in nested_attributes(block):
        yield from _dependencies(attribute.value, attribute.name)


def _dependencies(value: str, field: str = "") -> Iterator[str]:
    for expression in (value, *template_expressions(value)):
        for match in _DEPENDENCY.finditer(_traversals(expression, field)):
            yield match[1]


def _traversals(expression: str, field: str) -> str:
    text = " ".join(token for token in tokens(expression) if field == "depends_on" or not token.startswith(('"', "<<")))
    return re.sub(r"\s*\.\s*", ".", text)


def _object(
    block: Block, kind: str, name: str, local_values: Mapping[str, str], foreign: str | None = None
) -> _Object | None:
    namespace = "" if kind in _CLUSTER_SCOPED else foreign or _namespace(block)
    if namespace is None or _PER_INSTANCE.search(namespace) is not None:
        return None
    if namespace.startswith("local."):
        resolved = resolve_local_tokens((namespace,), local_values)
        if (
            resolved
            and len(resolved) == 1
            and (literal_string(resolved[0]) is not None or _INPUT_NAMESPACE.fullmatch(resolved[0]))
        ):
            namespace = resolved[0]
    return _Object(kind, name, namespace, _text(block.attribute("provider")) or "")


def _namespace(block: Block) -> str | None:
    if block.labels[0] == _MANIFEST:
        metadata = _static_keys(_manifest(block).get("metadata", ()))
        return None if metadata is None else "".join(metadata.get("namespace", ()))
    typed = block.child("metadata")
    return None if typed is None else _text(typed.attribute("namespace")) or ""


def _manifest(block: Block) -> Mapping[str, tuple[str, ...]]:
    attribute = block.attribute("manifest")
    return {} if attribute is None else _members(tokens(attribute.value))


def _members(parts: tuple[str, ...] | None) -> Mapping[str, tuple[str, ...]]:
    return _static_keys(parts or ()) or {}


def _static_keys(parts: tuple[str, ...]) -> Mapping[str, tuple[str, ...]] | None:
    members = object_members(parts)
    return None if members is None or any(key.startswith('"') for key in members) else members


def _owners(module_blocks: Sequence[Block], local_values: Mapping[str, str]) -> Mapping[_Object, _Owner]:
    found: defaultdict[_Object, list[_Owner]] = defaultdict(list)
    for block in module_blocks:
        if not _is_kubernetes(block):
            continue
        declared = _manifest_owner(block) if block.labels[0] == _MANIFEST else _typed_owner(block)
        if declared is None:
            continue
        count = _text(block.attribute("count"))
        index = "" if count is None else "[0]"
        if (owned := _object(block, declared.kind, declared.name, local_values)) is not None:
            found[owned].append(_Owner(block, f"{'.'.join(block.labels)}{index}.{declared.field}", count))
    return {
        declared: owners[0]
        for declared, owners in found.items()
        if len(owners) == 1
        and owners[0].block.attribute("for_each") is None
        and not _waits_for_its_reader(declared.kind, owners[0].block)
    }


def _waits_for_its_reader(kind: str, owner: Block) -> bool:
    if owner.labels[0] == _MANIFEST:
        waits_here = owner.child("wait") is not None or owner.attribute("wait_for") is not None
        return waits_here and _name(_manifest(owner).get("kind", ())) in _READY_AFTER_READER
    if kind != "PersistentVolumeClaim":
        return False
    waits = owner.attribute("wait_until_bound")
    return waits is None or literal_token(waits.value) != "false"


def _typed_owner(block: Block) -> _Declaration | None:
    kind = _OWNERS.get(block.labels[0])
    metadata = block.child("metadata")
    attribute = None if metadata is None else metadata.attribute("name")
    name = None if attribute is None else literal_string(attribute.value.strip())
    return None if kind is None or name is None else _Declaration(kind, name, "metadata[0].name")


def _manifest_owner(block: Block) -> _Declaration | None:
    manifest = _manifest(block)
    kind = _name(manifest.get("kind", ()))
    parts, field = _members(manifest.get("metadata")).get("name", ()), "manifest.metadata.name"
    spec = _static_keys(manifest.get("spec", ("{", "}")))
    if spec is None and kind in {"Certificate", "ExternalSecret"}:
        return None
    spec = spec or {}
    if kind == "Certificate":
        kind, parts, field = "Secret", spec.get("secretName", ()), "manifest.spec.secretName"
    elif kind == "ExternalSecret":
        target = _static_keys(spec.get("target", ("{", "}")))
        if target is None or _name(target.get("creationPolicy", ('"Owner"',))) != "Owner":
            return None
        kind = "Secret"
        if "name" in target:
            parts, field = target["name"], "manifest.spec.target.name"
    name = _name(parts)
    if not _in_expected_group(kind, {"apiVersion": manifest.get("apiVersion", ('""',))}):
        return None
    return None if kind not in _MANIFEST_OWNERS or name is None else _Declaration(kind, name, field)


def _references(block: Block) -> Iterator[_Reference]:
    if block.labels[0] != _MANIFEST:
        yield from (found for found in _block_references(block) if not _lists_token(block, found))
    elif (attribute := block.attribute("manifest")) is not None:
        yield from _manifest_references(attribute)


def _lists_token(block: Block, reference: _Reference) -> bool:
    return block.labels[0] in _SERVICE_ACCOUNTS and reference.field == "secret"


def _block_references(block: Block) -> Iterator[_Reference]:
    for child in block.blocks:
        kind, *fields = _REFERENCES.get(child.type, ("", "name"))
        if child.type in _KIND_REFERENCES and (attribute := child.attribute("kind")) is not None:
            kind = literal_string(attribute.value.strip()) or ""
        at = child.attribute(*fields)
        if (
            kind
            and at is not None
            and child.attribute("namespace") is None
            and not _is_true(child.attribute("optional"))
            and (name := literal_string(at.value.strip())) is not None
        ):
            yield _Reference(child.type, kind, name, at)
        account = child.attribute("service_account_name")
        if account is not None and (name := literal_string(account.value.strip())) is not None:
            yield _Reference(account.name, "ServiceAccount", name, account)
        yield from _block_references(child)


def _is_true(attribute: Attribute | None) -> bool:
    return attribute is not None and literal_token(attribute.value) == "true"


def _manifest_references(attribute: Attribute) -> Iterator[_Reference]:
    parts = tokens(attribute.value)
    for index, part in enumerate(parts[:-2]):
        if parts[index + 1] not in {"=", ":"}:
            continue
        key = literal_string(part) or part
        if (named := _NAME_FIELDS.get(key)) is not None:
            compared = parts[index + 3 : index + 4] in {("==",), ("!=",)}
            if not compared and (name := literal_string(parts[index + 2])) is not None:
                yield _Reference(key, named, name, attribute)
        elif (default := _GATEWAY_DEFAULT_KINDS.get(key)) is not None:
            if key == "parentRefs" and _name(_members(parts).get("kind", ())) in {None, *_ISSUERS}:
                continue
            yield from _gateway_references(key, default, group_at(parts, index + 2), attribute)
        elif key in _MANIFEST_REFERENCES or key in _KIND_REFERENCES:
            yield from _object_reference(key, _members(group_at(parts, index + 2)), attribute)


def _object_reference(key: str, members: Mapping[str, tuple[str, ...]], attribute: Attribute) -> Iterator[_Reference]:
    kind, *fields = _MANIFEST_REFERENCES.get(key, (_name(members.get("kind", ())) or "", "name"))
    foreign = key == "issuerRef" and _name(members.get("group", (f'"{_CERT_MANAGER}"',))) != _CERT_MANAGER
    skipped = foreign or "namespace" in members or members.get("optional") == ("true",)
    if not skipped and (name := _referenced_name(members, fields)) is not None:
        yield _Reference(key, kind, name, attribute)


def _gateway_references(key: str, default: str, value: tuple[str, ...], attribute: Attribute) -> Iterator[_Reference]:
    for start in _object_starts(value):
        members = _members(group_at(value, start))
        kind = _name(members["kind"]) if "kind" in members else default
        name = _name(members.get("name", ()))
        foreign = not _in_expected_group(kind, members)
        if kind and name is not None and not foreign:
            yield _Reference(key, kind, name, attribute, "".join(members.get("namespace", ())) or None)


def _in_expected_group(kind: str | None, members: Mapping[str, tuple[str, ...]]) -> bool:
    if (expected := _API_GROUPS.get(kind or "")) is None:
        return True
    if (group := members.get("group")) is not None:
        return _name(group) == expected
    if (version := members.get("apiVersion")) is None:
        return True
    prefix, separator, _ = (_name(version) or "?/").partition("/")
    return (prefix if separator else "") == expected


def _object_starts(value: tuple[str, ...]) -> tuple[int, ...]:
    if value[:1] != ("[",):
        return (0,) if value[:1] == ("{",) else ()
    depth, starts = 0, list[int]()
    for index, part in enumerate(value):
        if part == "{" and depth == 1:
            starts.append(index)
        depth += (part in _OPEN) - (part in _CLOSE)
    return tuple(starts)


def _referenced_name(members: Mapping[str, tuple[str, ...]], fields: Sequence[str]) -> str | None:
    return next((_name(members[field]) for field in fields if field in members), None)
