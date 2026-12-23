from collections import defaultdict
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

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
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_MANIFEST = "kubernetes_manifest"
_ADDRESS_PARTS = 2
_PER_INSTANCE = re.compile(r"\b(?:each|count)\.")
_CERT_MANAGER = "cert-manager.io"
_CLUSTER_SCOPED = frozenset({"ClusterIssuer", "ClusterSecretStore"})
_OWNERS: Final[Mapping[str, str]] = {
    "kubernetes_config_map": "ConfigMap",
    "kubernetes_config_map_v1": "ConfigMap",
    "kubernetes_deployment": "Deployment",
    "kubernetes_deployment_v1": "Deployment",
    "kubernetes_persistent_volume_claim": "PersistentVolumeClaim",
    "kubernetes_persistent_volume_claim_v1": "PersistentVolumeClaim",
    "kubernetes_secret": "Secret",
    "kubernetes_secret_v1": "Secret",
    "kubernetes_service_account": "ServiceAccount",
    "kubernetes_service_account_v1": "ServiceAccount",
    "kubernetes_stateful_set": "StatefulSet",
    "kubernetes_stateful_set_v1": "StatefulSet",
}
_MANIFEST_OWNERS = frozenset({*_OWNERS.values(), "Issuer", "SecretStore", *_CLUSTER_SCOPED})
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
        default_level=DefaultLevel.WARNING,
        summary="Read the name of a Secret, ConfigMap or other Kubernetes object from the resource that declares it.",
        rationale=(
            "A pod or an ExternalSecret that writes out the name of an object declared in the same module gives Terraform "
            "no dependency on it. Validate and plan accept a misspelt or outdated name, and the pod then waits "
            "for a Secret that never appears. A fresh apply can also create the reader first unless depends_on states the relation again."
        ),
        remediation=(
            "Read the name from the declaring resource: <resource>.metadata[0].name, or "
            "kubernetes_manifest.<name>.manifest.metadata.name for a manifest. Then delete that resource from depends_on."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only plain string names are compared, and only with an object of the same kind in the same module directory whose "
                "namespace expression and provider alias are written the same way. A name that two resources declare is skipped, and so "
                "are a namespace that reads each or count, metadata that is not a plain object and a reference with a namespace of its own."
            ),
            (
                "Read are environment and volume sources for Secrets, ConfigMaps and volume claims, service account names, scale "
                "targets, secret stores and issuers with a written kind. Role bindings, Ingress backends, Gateway routes, image pull "
                "secrets, a dynamic block that is itself the reference, YAML text, Helm values and module inputs are not."
            ),
            "A Secret counts as declared by a Secret, by an ExternalSecret that owns its target, or by a Certificate. The last two are skipped when their spec or target is not a plain object.",
            "A declaration with count is matched only by a resource with the same count expression. Those with for_each are skipped.",
            "Dependency cycles are not detected: an object that its declaring resource depends on must keep the written name.",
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
        if path.suffix.lower() != ".tf" or "kubernetes_" not in source or self.session.has_overrides(path):
            return []
        here = self.session.file_blocks(path) or blocks(source)
        owners = _owners(self.session.blocks(path) or here)
        if not owners:
            return []
        return [
            Diagnostic(
                path,
                reference.at.line,
                reference.at.col,
                self.code,
                f'{reference.field} writes out {reference.kind} "{reference.name}", which this module declares; '
                f"use {owner.reference} and drop any depends_on entry for that resource",
                severity=DefaultLevel.WARNING,
            )
            for block in here
            if _is_kubernetes(block)
            for reference in dict.fromkeys(_references(block))
            if (target := _target(block, reference)) is not None
            and (owner := owners.get(target)) is not None
            and owner.block.labels != block.labels
            and owner.count in {None, _text(block.attribute("count"))}
        ]


def _is_kubernetes(block: Block) -> bool:
    return (
        block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0].startswith("kubernetes_")
    )


def _text(attribute: Attribute | None) -> str | None:
    return None if attribute is None else "".join(tokens(attribute.value))


def _name(parts: Sequence[str]) -> str | None:
    return literal_string("".join(parts))


def _target(block: Block, reference: _Reference) -> _Object | None:
    return _object(block, reference.kind, reference.name)


def _object(block: Block, kind: str, name: str) -> _Object | None:
    namespace = "" if kind in _CLUSTER_SCOPED else _namespace(block)
    if namespace is None or _PER_INSTANCE.search(namespace) is not None:
        return None
    return _Object(kind, name, namespace, _text(block.attribute("provider")) or "")


def _namespace(block: Block) -> str | None:
    if block.labels[0] == _MANIFEST:
        metadata = object_members(_manifest(block).get("metadata", ()))
        return None if metadata is None else "".join(metadata.get("namespace", ()))
    typed = block.child("metadata")
    return "" if typed is None else _text(typed.attribute("namespace")) or ""


def _manifest(block: Block) -> Mapping[str, tuple[str, ...]]:
    attribute = block.attribute("manifest")
    return {} if attribute is None else _members(tokens(attribute.value))


def _members(parts: tuple[str, ...] | None) -> Mapping[str, tuple[str, ...]]:
    return object_members(parts or ()) or {}


def _owners(module_blocks: Sequence[Block]) -> Mapping[_Object, _Owner]:
    found: defaultdict[_Object, list[_Owner]] = defaultdict(list)
    for block in module_blocks:
        if not _is_kubernetes(block):
            continue
        declared = _manifest_owner(block) if block.labels[0] == _MANIFEST else _typed_owner(block)
        if declared is None:
            continue
        count = _text(block.attribute("count"))
        index = "" if count is None else "[0]"
        if (owned := _object(block, declared.kind, declared.name)) is not None:
            found[owned].append(_Owner(block, f"{'.'.join(block.labels)}{index}.{declared.field}", count))
    return {
        declared: owners[0]
        for declared, owners in found.items()
        if len(owners) == 1 and owners[0].block.attribute("for_each") is None
    }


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
    spec = object_members(manifest.get("spec", ("{", "}")))
    if spec is None and kind in {"Certificate", "ExternalSecret"}:
        return None
    spec = spec or {}
    if kind == "Certificate":
        kind, parts, field = "Secret", spec.get("secretName", ()), "manifest.spec.secretName"
    elif kind == "ExternalSecret":
        target = object_members(spec.get("target", ("{", "}")))
        if target is None or _name(target.get("creationPolicy", ('"Owner"',))) != "Owner":
            return None
        kind = "Secret"
        if "name" in target:
            parts, field = target["name"], "manifest.spec.target.name"
    name = _name(parts)
    return None if kind not in _MANIFEST_OWNERS or name is None else _Declaration(kind, name, field)


def _references(block: Block) -> Iterator[_Reference]:
    if block.labels[0] != _MANIFEST:
        yield from _block_references(block)
    elif (attribute := block.attribute("manifest")) is not None:
        yield from _manifest_references(attribute)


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
            and (name := literal_string(at.value.strip())) is not None
        ):
            yield _Reference(child.type, kind, name, at)
        account = child.attribute("service_account_name")
        if account is not None and (name := literal_string(account.value.strip())) is not None:
            yield _Reference(account.name, "ServiceAccount", name, account)
        yield from _block_references(child)


def _manifest_references(attribute: Attribute) -> Iterator[_Reference]:
    parts = tokens(attribute.value)
    for index, part in enumerate(parts[:-2]):
        if parts[index + 1] not in {"=", ":"}:
            continue
        key = literal_string(part) or part
        if key == "serviceAccountName":
            compared = parts[index + 3 : index + 4] in {("==",), ("!=",)}
            kind, name = "ServiceAccount", None if compared else literal_string(parts[index + 2])
        elif key in _MANIFEST_REFERENCES or key in _KIND_REFERENCES:
            members = _members(_group(parts, index + 2))
            kind, *fields = _MANIFEST_REFERENCES.get(key, (_name(members.get("kind", ())) or "", "name"))
            foreign = key == "issuerRef" and _name(members.get("group", (f'"{_CERT_MANAGER}"',))) != _CERT_MANAGER
            name = None if foreign or "namespace" in members else _referenced_name(members, fields)
        else:
            continue
        if name is not None:
            yield _Reference(key, kind, name, attribute)


def _referenced_name(members: Mapping[str, tuple[str, ...]], fields: Sequence[str]) -> str | None:
    return next((_name(members[field]) for field in fields if field in members), None)


def _group(parts: tuple[str, ...], start: int) -> tuple[str, ...]:
    depth = 0
    for end in range(start, len(parts)):
        depth += (parts[end] in _OPEN) - (parts[end] in _CLOSE)
        if depth <= 0:
            return parts[start : end + 1]
    return ()
