from dataclasses import dataclass, replace
from functools import cached_property
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import (
    blocks,
    comma_parts,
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
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import group_body, local_collections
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
_CONTENT = ("data", "binary_data", "data_wo", "binary_data_wo")
_WRITE_ONLY = "_wo"
_RELOADED_SECRET_TYPES = frozenset({"kubernetes.io/tls", "kubernetes.io/service-account-token"})
_OWNER = re.compile(
    r"(?<![\w.-])(?P<address>kubernetes_(?:config_map|secret)(?:_v1)?\.[A-Za-z_][\w-]*)"
    r"(?P<index>\[[^\[\]]*\])?\.metadata\[(?:0|\*)\]\.name\b"
)
_SINGLE_KEY = re.compile(r'\[(?:\d+|"[^"$]*")\]')
_LOCAL = re.compile(r"(?<![\w.-])local\.([A-Za-z_][\w-]*)")
_TRAVERSAL = re.compile(r"(?<![\w.-])(?!(?:count|path|terraform)\.)[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*)+")
_FILE = re.compile(r'\b(?:templatefile|file\w*)\(("[^"]*")')
_HASH = re.compile(r"\b(?:file)?(?:base64)?(?:md5|sha1|sha256|sha512)\(")
_ALWAYS_NEW = re.compile(
    r"\b(?:timestamp|plantimestamp|uuid)\(|(?<![\w.-])(?:terraform_data|null_resource|random_id|random_uuid|time_rotating|time_static)\."
    r"|(?<![\w.-])data\.(?:archive_file|external|local_file)\."
)
_VERSIONED_NAME = re.compile(
    r"\brandom_|\btimestamp\(|(?<![A-Za-z])(?:version|revision|digest|hash|sha\d*)(?![A-Za-z])"
)
_CALLER_TRIGGER = re.compile(
    r"(?<![\w.-])(?:var|each|module)\.[\w.-]*"
    r"(?:annotation|checksum|hash|(?<![A-Za-z])sha\d*(?![A-Za-z])|config\w*(?:revision|version))[\w.-]*"
)
_IGNORED_TEMPLATE = re.compile(
    r"all|manifest|object|spec(?:\[0\])?(?:\.template(?:\[0\](?:\.metadata(?:\[0\](?:\.annotations)?)?)?)?)?"
)
_FIELD = re.compile(r"\.([\w-]+)")
_NAME = re.compile(r"[A-Za-z_][\w-]*")
_WHOLE_OBJECT = re.compile(r"\.metadata(?:\[0\](?:\.(?:resource_version|generation))?)?")
_KEYS_ONLY = re.compile(r"\b(?:keys|length)\s*\([^(){}]*\)")
_OLD_INDEX = re.compile(r"([A-Za-z_][\w-]*|\])\.(\d+)\b")


@dataclass(frozen=True, slots=True)
class _Read:
    name: str
    declared_by: frozenset[str]
    at: Attribute


@dataclass(frozen=True, slots=True)
class _Owned:
    owner: Block
    index: str
    instance: str
    at: Attribute


@dataclass(frozen=True, slots=True)
class _Workload:
    block: Block
    kind: str
    template: tuple[Attribute, ...]
    reads: tuple[_Read, ...]


@dataclass(frozen=True)
class _Module:
    blocks: tuple[Block, ...]

    @cached_property
    def local_values(self) -> dict[str, str]:
        return local_collections(self.blocks)

    @cached_property
    def owners(self) -> tuple[Block, ...]:
        return tuple(block for block in self.blocks if _holds_changing_content(block, self))

    @cached_property
    def restarters(self) -> tuple[Attribute, ...]:
        return tuple(
            attribute
            for block in self.blocks
            if _is_resource(block) and block.labels[0] in _RESTARTERS
            for attribute in nested_attributes(block)
            if attribute.name != "depends_on"
        )

    @cached_property
    def _texts(self) -> dict[str, str]:
        return {}

    @cached_property
    def _codes(self) -> dict[str, str]:
        return {}

    def text(self, expression: str) -> str:
        if expression not in self._texts:
            self._texts[expression] = " ".join(_joined(part) for part in self.parts(expression))
        return self._texts[expression]

    def code(self, expression: str) -> str:
        if expression not in self._codes:
            self._codes[expression] = " ".join(_without_text(part) for part in self.parts(expression))
        return self._codes[expression]

    def parts(self, expression: str) -> tuple[str, ...]:
        found = {"": _KEYS_ONLY.sub("[]", expression)}
        waiting = [found[""]]
        while waiting:
            names: list[str] = _LOCAL.findall(_without_text(waiting.pop()))
            for name in names:
                if name not in found:
                    found[name] = _KEYS_ONLY.sub("[]", self.local_values.get(name, ""))
                    waiting.append(found[name])
        return tuple(found.values())

    def sources(self, block: Block, expression: str) -> frozenset[str]:
        code = self.code(expression)
        found: set[str] = {*_TRAVERSAL.findall(code), *_FILE.findall(self.text(expression))}
        instances = block.attribute("for_each")
        if instances is not None and "each." in code:
            iterated = _joined(instances.value)
            found = {f"{iterated}:{source}" if source.startswith("each.") else source for source in found}
            found |= {*_TRAVERSAL.findall(self.code(instances.value))}
        return frozenset(found)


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
            '"checksum/<name>" = sha256(jsonencode(<config map>.data)). Wrap the hash of a Secret in nonsensitive(). '
            "For content in data_wo, use data_wo_revision and raise it with each edit. In a kubernetes_manifest also list "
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
                "declares. ExternalSecrets, YAML files, jsonencode() manifests, Helm values and a name that is itself a local, "
                "variable or for_each value are not compared."
            ),
            (
                "Every content field needs a trigger in the Pod template: the field itself, a hash that shares a source or file "
                "with it, or all of its values unchanged. A hash of one key is accepted for the whole field. "
                "replace_triggered_by and kubernetes_annotations, terraform_data or null_resource blocks count in the same way."
            ),
            (
                "Workloads are skipped when they use the OnDelete strategy, a Reloader annotation, timestamp(), an attribute of "
                "terraform_data, null_resource, random_id or a time_ resource, Pod annotations from the caller, or a caller value named like a hash, and "
                "when they ignore changes to their Pod annotations. Objects are skipped when they are immutable, when their "
                "content is ignored, when their name holds a hash, a random value or a reference to a version, and when "
                "they are TLS or service account token Secrets."
            ),
            "A program that rereads its mounted file, such as a dashboard server, is reported although it needs no restart.",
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
        module = _Module(tuple(self.session.blocks(path) or here))
        return [
            Diagnostic(
                path, read.at.line, read.at.col, self.code, _message(workload.kind, read), severity=DefaultLevel.WARNING
            )
            for block in here
            if (workload := _workload(block, module)) is not None and not _restarts_anyway(workload, module)
            for read in _owned(workload, module.owners)
            if not all(_follows(workload, read, content, module) for content in _contents(read.owner))
        ]


def _message(kind: str, read: _Owned) -> str:
    label = "secret" if read.owner.labels[0] in _SECRETS else "config-map"
    key = re.sub(r"[^\w.-]+", "", read.index.replace("[0]", "").replace('["', "-"))
    contents = _contents(read.owner)
    unversioned = [f"{content.name}_revision" for content in contents if _revision(read.owner, content) is None]
    advice = "".join(f"; also set {field} on it and raise it with each edit" for field in unversioned)
    return (
        f"{kind} reads {read.instance}, but an edit to it does not restart the Pods; add "
        f'"checksum/{label}-{read.owner.labels[1]}{key}" = {_trigger(read, contents)} to the Pod template annotations{advice}'
    )


def _trigger(read: _Owned, contents: Sequence[Attribute]) -> str:
    fields = [
        f"{read.instance}.{content.name}{'_revision' if content.name.endswith(_WRITE_ONLY) else ''}"
        for content in contents
    ]
    if len(fields) == 1 and contents[0].name.endswith(_WRITE_ONLY) and "[*]" not in read.instance:
        return f"tostring({fields[0]})"
    checksum = f"sha256(jsonencode({fields[0] if len(fields) == 1 else f'[{", ".join(fields)}]'}))"
    stored = any(not content.name.endswith(_WRITE_ONLY) for content in contents)
    return f"nonsensitive({checksum})" if stored and read.owner.labels[0] in _SECRETS else checksum


def _contents(owner: Block) -> tuple[Attribute, ...]:
    return tuple(attribute for attribute in owner.attributes if attribute.name in _CONTENT)


def _revision(owner: Block, content: Attribute) -> Attribute | None:
    return owner.attribute(f"{content.name}_revision") if content.name.endswith(_WRITE_ONLY) else content


def _holds_changing_content(block: Block, module: _Module) -> bool:
    if not _is_resource(block) or block.labels[0] not in _CONFIG_MAPS | _SECRETS:
        return False
    metadata = block.child("metadata")
    name = None if metadata is None else metadata.attribute("name")
    immutable, kind = block.attribute("immutable"), block.attribute("type")
    return (
        bool(_contents(block))
        and (immutable is None or literal_token(immutable.value) == "false")
        and (kind is None or literal_string(kind.value.strip()) not in _RELOADED_SECRET_TYPES)
        and not {"all", *_CONTENT} & {*_ignored(block)}
        and _VERSIONED_NAME.search(written := "" if name is None else module.code(name.value)) is None
        and _HASH.search(written) is None
    )


def _ignored(block: Block) -> tuple[str, ...]:
    lifecycle = block.child("lifecycle")
    ignored = None if lifecycle is None else lifecycle.attribute("ignore_changes")
    if ignored is None:
        return ()
    parts = tokens(ignored.value)
    listed = group_body(parts, "[", "]")
    return tuple(_joined(_closing_heredocs(part)) for part in ([parts] if listed is None else comma_parts(listed)))


def _workload(block: Block, module: _Module) -> _Workload | None:
    if not _is_resource(block):
        return None
    if block.labels[0] == _MANIFEST:
        return _manifest_workload(block, module)
    if (kind := _WORKLOADS.get(block.labels[0])) is None:
        return None
    spec = block.child("spec")
    template = None if spec is None else spec.child("template")
    if template is None:
        return None
    return _Workload(block, kind, tuple(nested_attributes(template)), tuple(_block_reads(template)))


def _manifest_workload(block: Block, module: _Module) -> _Workload | None:
    attribute = block.attribute("manifest")
    members = None if attribute is None else object_members(tokens(attribute.value))
    kind = None if members is None else literal_string("".join(members.get("kind", ())))
    if attribute is None or members is None or kind is None or kind not in _WORKLOADS.values():
        return None
    spec = object_members(members.get("spec", ()))
    parts = () if spec is None else spec.get("template", ())
    if object_members(parts) is None:
        return None
    reads = [
        read for part in module.parts(_closing_heredocs(parts)) for read in _manifest_reads(tokens(part), attribute)
    ]
    return _Workload(block, kind, tuple(_leaves(parts, attribute)), tuple(reads))


def _leaves(parts: tuple[str, ...], manifest: Attribute) -> Iterator[Attribute]:
    for key, value in (object_members(parts) or {}).items():
        nested = object_members(value) if value[:1] == ("{",) else None
        if nested:
            yield from _leaves(value, manifest)
        else:
            yield replace(manifest, name=key, value=_closing_heredocs(value))


def _block_reads(block: Block) -> Iterator[_Read]:
    for child in block.blocks:
        content = child.child("content") if child.type == "dynamic" else child
        declared_by = _REFERENCES.get(child.labels[0] if child.type == "dynamic" and child.labels else child.type)
        name = None if content is None else content.attribute("name", "secret_name")
        if declared_by is not None and name is not None:
            yield _Read(_joined(name.value), declared_by, name)
        yield from _block_reads(child)


def _manifest_reads(parts: tuple[str, ...], attribute: Attribute) -> Iterator[_Read]:
    for index, part in enumerate(parts[:-2]):
        declared_by = _REFERENCES.get(literal_string(part) or part)
        if declared_by is None or parts[index + 1] not in {"=", ":"}:
            continue
        members = object_members(group_at(parts, index + 2)) or {}
        yield _Read(
            _joined(_closing_heredocs(members.get("name", members.get("secretName", ())))), declared_by, attribute
        )


def _owned(workload: _Workload, owners: Sequence[Block]) -> Iterator[_Owned]:
    found: set[str] = set()
    for read in workload.reads:
        for owned in (*_referenced(read, owners), *_written(read, workload.block, owners)):
            if owned.instance not in found:
                found.add(owned.instance)
                yield owned


def _referenced(read: _Read, owners: Sequence[Block]) -> Iterator[_Owned]:
    written = read.name.removeprefix('"${').removesuffix('}"').strip()
    for match in _OWNER.finditer(read.name):
        for owner in owners:
            if owner.labels[0] not in read.declared_by or ".".join(owner.labels) != match["address"]:
                continue
            index = match["index"] or ""
            if match[0] != written and owner.attribute("count") is not None:
                index = "[*]"
            yield _Owned(owner, index, match["address"] + index, read.at)


def _written(read: _Read, workload: Block, owners: Sequence[Block]) -> Iterator[_Owned]:
    if literal_string(read.name) is None:
        return
    named = [
        owner
        for owner in owners
        if owner.labels[0] in read.declared_by
        and owner.attribute("for_each") is None
        and _metadata(owner, "name") == read.name
        and _namespace(owner) == _namespace(workload)
    ]
    if len(named) == 1:
        [owner] = named
        index = "" if owner.attribute("count") is None else "[0]"
        yield _Owned(owner, index, ".".join(owner.labels) + index, read.at)


def _namespace(block: Block) -> str:
    return _metadata(block, "namespace") or '"default"'


def _metadata(block: Block, field: str) -> str | None:
    if block.labels[0] == _MANIFEST:
        manifest = block.attribute("manifest")
        members = None if manifest is None else object_members(tokens(manifest.value))
        metadata = object_members((members or {}).get("metadata", ())) or {}
        return _joined(_closing_heredocs(metadata[field])) if field in metadata else None
    typed = block.child("metadata")
    attribute = None if typed is None else typed.attribute(field)
    return None if attribute is None else _joined(attribute.value)


def _restarts_anyway(workload: _Workload, module: _Module) -> bool:
    everything = " ".join(module.text(attribute.value) for attribute in nested_attributes(workload.block))
    if (
        "reloader.stakater.com/" in everything
        or '"OnDelete"' in everything
        or any(_IGNORED_TEMPLATE.fullmatch(ignored) is not None for ignored in _ignored(workload.block))
    ):
        return True
    return any(
        _ALWAYS_NEW.search(code := module.code(attribute.value)) is not None
        or any("image" not in match[0] for match in _CALLER_TRIGGER.finditer(code))
        or (attribute.name in {"annotations", "metadata"} and "{" not in code and code != "null")
        for attribute in (*workload.template, *_replacements(workload.block))
    )


def _replacements(block: Block) -> tuple[Attribute, ...]:
    lifecycle, metadata = block.child("lifecycle"), block.child("metadata")
    replaced = None if lifecycle is None else lifecycle.attribute("replace_triggered_by")
    name = None if metadata is None else metadata.attribute("name")
    return tuple(attribute for attribute in (replaced, name) if attribute is not None)


def _follows(workload: _Workload, read: _Owned, content: Attribute, module: _Module) -> bool:
    revision = _revision(read.owner, content)
    sources = module.sources(read.owner, content.value)
    if revision is not None:
        sources |= module.sources(read.owner, revision.value)
    plain = [_plain_values(content), () if revision in {None, content} else _plain_values(revision)]
    attributes = (*workload.template, *_replacements(workload.block), *module.restarters)
    return any(
        _reads_content(text := module.text(attribute.value), read, content, versioned=revision is not None)
        or (_HASH.search(text) is not None and _overlap(sources, module.sources(workload.block, attribute.value)))
        for attribute in attributes
    ) or any(
        values
        and all(any(_contains(module.text(attribute.value), value) for attribute in attributes) for value in values)
        for values in plain
    )


def _reads_content(text: str, read: _Owned, content: Attribute, *, versioned: bool) -> bool:
    address = re.escape(".".join(read.owner.labels))
    for match in re.finditer(rf"(?<![\w.-]){address}(?![\w-])(\[[^\[\]]*\])?((?:\.[\w-]+|\[[^\[\]]*\])*)", text):
        index, rest = match[1] or "", match[2]
        if index != read.index and all(_SINGLE_KEY.fullmatch(key) is not None for key in (index, read.index)):
            continue
        field = _FIELD.match(rest)
        if field is None or _WHOLE_OBJECT.fullmatch(rest) is not None:
            return True
        expected = f"{content.name}_revision" if content.name.endswith(_WRITE_ONLY) else content.name
        if versioned and field[1] == expected:
            return True
    return False


def _plain_values(attribute: Attribute | None) -> tuple[str, ...]:
    if attribute is None:
        return ()
    parts = tokens(attribute.value)
    members = object_members(parts) if parts[:1] == ("{",) else None
    values = [_closing_heredocs(value) for value in members.values()] if members else [attribute.value]
    computed = all(_TRAVERSAL.search(code := _without_text(value)) is not None and '""' not in code for value in values)
    return tuple(_joined(value) for value in values) if computed else ()


def _contains(text: str, value: str) -> bool:
    return re.search(rf"(?<![\w.-]){re.escape(value)}(?![\w.\[-])", text) is not None


def _overlap(left: frozenset[str], right: frozenset[str]) -> bool:
    return any(a == b or a.startswith(f"{b}.") or b.startswith(f"{a}.") for a in left for b in right)


def _closing_heredocs(parts: Sequence[str]) -> str:
    return "".join(f"{part}\n" if part.startswith("<<") else f"{part} " for part in parts)


def _joined(expression: str) -> str:
    return _compact(tokens(expression))


def _without_text(expression: str) -> str:
    return " ".join(_code_tokens(part) for part in (expression, *template_expressions(expression)))


def _code_tokens(expression: str) -> str:
    parts = list(tokens(expression))
    for index in range(len(parts)):
        part = parts[index]
        if not part.startswith(('"', "<<")):
            continue
        key = (
            literal_string(part)
            if parts[index - 1 : index] == ["["] and parts[index + 1 : index + 2] == ["]"]
            else None
        )
        if key is not None and _NAME.fullmatch(key) is not None:
            parts[index - 1 : index + 2] = ["", f".{key}", ""]
        else:
            parts[index] = '""'
    return _compact(parts)


def _compact(parts: Sequence[str]) -> str:
    return _OLD_INDEX.sub(r"\1[\2]", re.sub(r"\s*([.\[\](])\s*", r"\1", " ".join(parts)))


def _is_resource(block: Block) -> bool:
    return block.type == "resource" and len(block.labels) == _ADDRESS_PARTS
