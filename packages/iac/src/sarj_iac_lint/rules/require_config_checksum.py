from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import (
    blocks,
    group_at,
    literal_string,
    literal_token,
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
from sarj_iac_lint.rules._literal_policy import local_collections
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_MANIFEST = "kubernetes_manifest"
_ADDRESS_PARTS = 2
_WORKLOADS: Final[Mapping[str, str]] = {
    "kubernetes_daemon_set_v1": "DaemonSet",
    "kubernetes_daemonset": "DaemonSet",
    "kubernetes_deployment": "Deployment",
    "kubernetes_deployment_v1": "Deployment",
    "kubernetes_stateful_set": "StatefulSet",
    "kubernetes_stateful_set_v1": "StatefulSet",
}
_CONFIG_MAPS = frozenset({"kubernetes_config_map", "kubernetes_config_map_v1"})
_SECRETS = frozenset({"kubernetes_secret", "kubernetes_secret_v1"})
_REFERENCES: Final[Mapping[str, frozenset[str]]] = {
    "config_map": _CONFIG_MAPS,
    "config_map_key_ref": _CONFIG_MAPS,
    "config_map_ref": _CONFIG_MAPS,
    "configMap": _CONFIG_MAPS,
    "configMapKeyRef": _CONFIG_MAPS,
    "configMapRef": _CONFIG_MAPS,
    "secret": _SECRETS,
    "secretKeyRef": _SECRETS,
    "secretRef": _SECRETS,
    "secret_key_ref": _SECRETS,
    "secret_ref": _SECRETS,
}
_RESTARTERS = frozenset({"kubernetes_annotations", "null_resource", "terraform_data"})
_CONTENT = ("data", "data_wo", "binary_data", "binary_data_wo")
_RELOADED_SECRET_TYPES = frozenset({"kubernetes.io/tls", "kubernetes.io/service-account-token"})
_OWNER = re.compile(
    r"(?<![\w.-])(?P<address>kubernetes_(?:config_map|secret)(?:_v1)?\.[A-Za-z_][\w-]*)"
    r"(?P<index>\[[^\[\]]*\])?\.metadata\[0\]\.name\b"
)
_LOCAL = re.compile(r"(?<![\w.-])local\.([A-Za-z_][\w-]*)")
_TRAVERSAL = re.compile(r"(?<![\w.-])(?!(?:each|count|path|terraform)\.)[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*)+")
_FILE = re.compile(r'\b(?:file|templatefile)\(("[^"]*")')
_HASH = re.compile(r"\b(?:file)?(?:base64)?(?:md5|sha1|sha256|sha512)\(")
_VERSIONED_NAME = re.compile(r"\brandom_|\btimestamp\(|version|revision|digest|hash|sha\d*\b")
_CALLER_ANNOTATIONS = re.compile(r"(?<![\w.-])(?:var|each|module)\.[\w.-]*(?:annotation|checksum|hash|revision)")


@dataclass(frozen=True, slots=True)
class _Read:
    name: str
    declared_by: frozenset[str]
    at: Attribute


@dataclass(frozen=True, slots=True)
class _Owned:
    owner: Block
    instance: str
    at: Attribute


@dataclass(frozen=True, slots=True)
class _Workload:
    kind: str
    template: tuple[Attribute, ...]
    reads: tuple[_Read, ...]


def _example(annotations: str) -> str:
    return (
        'resource "kubernetes_config_map_v1" "proxy" {\n'
        '  metadata {\n    name = "proxy"\n  }\n'
        '  data = { "proxy.conf" = file("proxy.conf") }\n}\n\n'
        'resource "kubernetes_deployment_v1" "proxy" {\n'
        '  metadata {\n    name = "proxy"\n  }\n'
        "  spec {\n    template {\n"
        f'      metadata {{\n        labels = {{ app = "proxy" }}\n{annotations}      }}\n'
        "      spec {\n"
        '        volume {\n          name = "config"\n'
        "          config_map {\n            name = kubernetes_config_map_v1.proxy.metadata[0].name\n          }\n"
        "        }\n      }\n    }\n  }\n}\n"
    )


@final
class RequireConfigChecksum(Rule):
    id = "require-config-checksum"
    code = "SARJ293"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Restart a Deployment's Pods when a ConfigMap or Secret they read changes.",
        rationale=(
            "Kubernetes sets environment variables once, when a container starts, and most programs read their "
            "configuration file only then. Terraform updates the ConfigMap or Secret in place and reports success, "
            "but the Pod template is unchanged, so no Pod restarts. The old settings stay in use until an "
            "unrelated restart, which then applies the edit at an unexpected time."
        ),
        remediation=(
            "Add an annotation to the Pod template that changes with the content: "
            '"checksum/<name>" = sha256(jsonencode(<config map>.data)). Wrap the hash of a Secret in nonsensitive(), '
            "or use data_wo_revision when the Secret is written with data_wo. In a kubernetes_manifest also list "
            "spec.template.metadata.annotations in computed_fields. An immutable object whose name holds a hash of "
            "its content works too. Suppress the finding for a program that watches its file."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Read are typed Deployments, StatefulSets and DaemonSets, and a kubernetes_manifest with a literal kind and "
                "an object literal down to its Pod template. The ConfigMap or Secret must be a typed resource with content in "
                "the same module, named through its metadata[0].name or by a string that one object of that kind and namespace "
                "declares. ExternalSecrets, YAML files, Helm values and names read from a local are not compared."
            ),
            (
                "Any use of the object other than its name or namespace in the Pod template counts as a trigger, and so does a "
                "hash that shares a source with its content, replace_triggered_by, or a kubernetes_annotations, terraform_data or "
                "null_resource block that mentions it. A hash of one key is accepted for the whole object."
            ),
            (
                "Skipped are immutable objects, names that hold a hash, version or random value, ignored content, TLS and "
                "service account token Secrets, workloads with a Reloader annotation, and Pod annotations supplied by the "
                "caller. A program that rereads its mounted file, such as a dashboard server, is reported although it needs no restart."
            ),
            "Modules with an override file are skipped. .tf.json files are not reported.",
        ),
        examples={
            "config-edit-keeps-old-pods": RuleExample(
                title="Nothing in the Pod template changes with the ConfigMap",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "config-edit-restarts-pods": RuleExample(
                title="The Pod template holds a hash of the ConfigMap",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": _example(
                        "        annotations = {\n"
                        '          "checksum/proxy" = sha256(jsonencode(kubernetes_config_map_v1.proxy.data))\n        }\n'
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
        if path.suffix.lower() != ".tf" or "kubernetes_" not in source or self.session.has_overrides(path):
            return []
        here = self.session.file_blocks(path) or blocks(source)
        module_blocks = self.session.blocks(path) or here
        local_values = local_collections(tuple(module_blocks))
        owners = [block for block in module_blocks if _holds_changing_content(block, local_values)]
        return [
            Diagnostic(
                path,
                read.at.line,
                read.at.col,
                self.code,
                f"{workload.kind} reads {read.instance}, but an edit to it does not restart the Pods; add "
                f'"checksum/{read.owner.labels[1]}" = {_trigger(read.owner, read.instance)} to the Pod template annotations',
                severity=DefaultLevel.WARNING,
            )
            for block in here
            if (workload := _workload(block)) is not None and not _restarted_elsewhere(block, workload, local_values)
            for read in _owned(block, workload.reads, owners)
            if not _triggers(workload, read.owner, local_values)
            and not _mentioned_by_restarter(module_blocks, block, ".".join(read.owner.labels), local_values)
        ]


def _owned(workload: Block, reads: Sequence[_Read], owners: Sequence[Block]) -> Iterator[_Owned]:
    found: set[tuple[str, ...]] = set()
    for read in reads:
        match = _OWNER.search(read.name)
        candidates = [
            owner
            for owner in owners
            if owner.labels[0] in read.declared_by
            and (
                ".".join(owner.labels) == match["address"]
                if match is not None
                else _is_written_name(read.name, owner, workload)
            )
        ]
        if len(candidates) != 1 or candidates[0].labels in found:
            continue
        [owner] = candidates
        found.add(owner.labels)
        index = "" if owner.attribute("count") is None else "[0]"
        if match is not None:
            index = match["index"] or ""
        yield _Owned(owner, ".".join(owner.labels) + index, read.at)


def _is_written_name(written: str, owner: Block, workload: Block) -> bool:
    name, namespace = _metadata(owner, "name"), _metadata(owner, "namespace")
    return (
        literal_string(written) is not None
        and written == name
        and owner.attribute("for_each") is None
        and namespace == _metadata(workload, "namespace")
    )


def _metadata(block: Block, field: str) -> str | None:
    if block.labels[0] == _MANIFEST:
        manifest = block.attribute("manifest")
        members = None if manifest is None else object_members(tokens(manifest.value))
        metadata = object_members((members or {}).get("metadata", ())) or {}
        return _joined(" ".join(metadata[field])) if field in metadata else None
    typed = block.child("metadata")
    attribute = None if typed is None else typed.attribute(field)
    return None if attribute is None else _joined(attribute.value)


def _holds_changing_content(block: Block, local_values: Mapping[str, str]) -> bool:
    if not _is_resource(block) or block.labels[0] not in _CONFIG_MAPS | _SECRETS:
        return False
    metadata = block.child("metadata")
    name = None if metadata is None else metadata.attribute("name")
    immutable, kind = block.attribute("immutable"), block.attribute("type")
    lifecycle = block.child("lifecycle")
    ignored = None if lifecycle is None else lifecycle.attribute("ignore_changes")
    return (
        name is not None
        and block.attribute(*_CONTENT) is not None
        and (immutable is None or literal_token(immutable.value) == "false")
        and (kind is None or literal_string(kind.value.strip()) not in _RELOADED_SECRET_TYPES)
        and (ignored is None or not {"all", *_CONTENT} & {*tokens(ignored.value)})
        and _VERSIONED_NAME.search(written := _expanded(name.value, local_values)) is None
        and _HASH.search(written) is None
    )


def _trigger(owner: Block, instance: str) -> str:
    content = owner.attribute(*_CONTENT)
    field = "data" if content is None else content.name
    if field.endswith("_wo"):
        return f"tostring({instance}.{field}_revision)"
    checksum = f"sha256(jsonencode({instance}.{field}))"
    return f"nonsensitive({checksum})" if owner.labels[0] in _SECRETS else checksum


def _workload(block: Block) -> _Workload | None:
    if not _is_resource(block):
        return None
    if block.labels[0] == _MANIFEST:
        return _manifest_workload(block)
    if (kind := _WORKLOADS.get(block.labels[0])) is None:
        return None
    spec = block.child("spec")
    template = None if spec is None else spec.child("template")
    if template is None:
        return None
    return _Workload(kind, tuple(nested_attributes(template)), tuple(_block_reads(template)))


def _manifest_workload(block: Block) -> _Workload | None:
    attribute = block.attribute("manifest")
    members = None if attribute is None else object_members(tokens(attribute.value))
    kind = None if members is None else literal_string("".join(members.get("kind", ())))
    if attribute is None or members is None or kind is None or kind not in _WORKLOADS.values():
        return None
    spec = object_members(members.get("spec", ()))
    parts = () if spec is None else spec.get("template", ())
    if object_members(parts) is None:
        return None
    return _Workload(kind, tuple(_leaves(parts, attribute)), tuple(_manifest_reads(parts, attribute)))


def _leaves(parts: tuple[str, ...], manifest: Attribute) -> Iterator[Attribute]:
    for key, value in (object_members(parts) or {}).items():
        nested = object_members(value) if value[:1] == ("{",) else None
        if nested:
            yield from _leaves(value, manifest)
        else:
            yield replace(manifest, name=key, value=" ".join(value))


def _block_reads(block: Block) -> Iterator[_Read]:
    for child in block.blocks:
        declared_by = _REFERENCES.get(child.type)
        name = child.attribute("name", "secret_name")
        if declared_by is not None and name is not None:
            yield _Read(_joined(name.value), declared_by, name)
        yield from _block_reads(child)


def _manifest_reads(parts: tuple[str, ...], attribute: Attribute) -> Iterator[_Read]:
    for index, part in enumerate(parts[:-2]):
        declared_by = _REFERENCES.get(literal_string(part) or part)
        if declared_by is None or parts[index + 1] not in {"=", ":"}:
            continue
        members = object_members(group_at(parts, index + 2)) or {}
        yield _Read(_joined(" ".join(members.get("name", members.get("secretName", ())))), declared_by, attribute)


def _restarted_elsewhere(block: Block, workload: _Workload, local_values: Mapping[str, str]) -> bool:
    everything = " ".join(attribute.value for attribute in nested_attributes(block))
    if "reloader.stakater.com/" in _expanded(everything, local_values):
        return True
    annotations = [attribute.value for attribute in workload.template if attribute.name == "annotations"]
    return any(
        _CALLER_ANNOTATIONS.search(text := _expanded(value, local_values)) is not None
        or ("{" not in text and text != "null")
        for value in annotations
    )


def _triggers(workload: _Workload, owner: Block, local_values: Mapping[str, str]) -> bool:
    content = _sources(
        " ".join(attribute.value for attribute in owner.attributes if attribute.name in _CONTENT), local_values
    )
    used = re.compile(
        rf"(?<![\w.-]){re.escape('.'.join(owner.labels))}(?:\[[^\[\]]*\])?"
        r"(?![\w-])(?!(?:\[[^\[\]]*\])?\.(?:id\b|metadata\[0\]\.name(?:space)?\b))"
    )
    return any(
        used.search(text := _expanded(attribute.value, local_values)) is not None
        or (_HASH.search(text) is not None and not content.isdisjoint(_sources(attribute.value, local_values)))
        for attribute in workload.template
    )


def _mentioned_by_restarter(
    module_blocks: Sequence[Block], workload: Block, address: str, local_values: Mapping[str, str]
) -> bool:
    mention = re.compile(rf"(?<![\w.-]){re.escape(address)}(?![\w-])")
    lifecycle = workload.child("lifecycle")
    replaced = None if lifecycle is None else lifecycle.attribute("replace_triggered_by")
    values = [] if replaced is None else [replaced.value]
    values += [
        attribute.value
        for block in module_blocks
        if _is_resource(block) and block.labels[0] in _RESTARTERS
        for attribute in nested_attributes(block)
        if attribute.name != "depends_on"
    ]
    return any(mention.search(_expanded(value, local_values)) is not None for value in values)


def _sources(expression: str, local_values: Mapping[str, str]) -> frozenset[str]:
    text = _expanded(expression, local_values)
    locals_read = {f"local.{name}" for name in _local_names(expression, local_values)}
    return frozenset({*_TRAVERSAL.findall(text), *_FILE.findall(text), *locals_read})


def _expanded(expression: str, local_values: Mapping[str, str]) -> str:
    names = _local_names(expression, local_values)
    return " ".join((_joined(expression), *(_joined(local_values[name]) for name in names if name in local_values)))


def _local_names(expression: str, local_values: Mapping[str, str]) -> tuple[str, ...]:
    found: dict[str, None] = {}
    waiting = [expression]
    while waiting:
        names: list[str] = _LOCAL.findall(_joined(waiting.pop()))
        for name in names:
            if name not in found:
                found[name] = None
                waiting.append(local_values.get(name, ""))
    return tuple(found)


def _joined(expression: str) -> str:
    return re.sub(r"\s*([.\[\](])\s*", r"\1", " ".join(tokens(expression)))


def _is_resource(block: Block) -> bool:
    return block.type == "resource" and len(block.labels) == _ADDRESS_PARTS
