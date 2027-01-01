from dataclasses import dataclass, replace
from functools import cached_property
import hashlib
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
from sarj_iac_lint.rules._literal_policy import NUMERIC_INDEX, group_body, local_collections
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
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
_VOLUME_SOURCES = frozenset({"configMap", "projected", "secret"})
_FIRST_START = re.compile(r'"/docker-entrypoint-initdb\.d(?:/[^"]*)?"')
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
_ALWAYS_NEW = re.compile(r"\b(?:timestamp|plantimestamp|uuid)\(")
_HELPER = re.compile(
    r"(?<![\w.-])(?:(?:terraform_data|null_resource|random_id|random_uuid|time_rotating|time_static)\."
    r"|data\.(?:archive_file|external|local_file)\.)"
)
_VERSION_FIELD = r"(?:version(?:_id|_number)?|etag|generation|\w*(?:md5|sha\d+|hash|checksum)\w*)(?![\w-])"
_VERSIONED_NAME = re.compile(
    r"\brandom_|\btimestamp\(|(?<![A-Za-z])(?:version|revision|digest|hash|sha\d*)(?![A-Za-z])"
)
_CALLER_TRIGGER = re.compile(
    r"(?<![\w.-])(?:var|each|module)\.[\w.-]*"
    r"(?:annotation|checksum|digest|hash|md5|restart|(?<![A-Za-z])sha\d*(?![A-Za-z])|config\w*(?:revision|version))[\w.-]*"
)
_CALLER_CHECKSUM = re.compile(
    r"(?<![\w.-])(?:var|each|module)\.[\w.-]*(?:checksum|config\w*(?:digest|hash|revision|version|_sha\d*(?![A-Za-z])))[\w.-]*"
)
_TRIGGERS = frozenset({"annotations", "labels", "replace_triggered_by"})
_RELOADER = re.compile(r'reloader\.stakater\.com/[\w./-]+"?\s*[=:](?!\s*"?false)')
_IGNORED_TEMPLATE = re.compile(
    r"all|manifest|object|spec(?:\[0\])?(?:\.template(?:\[0\](?:\.metadata(?:\[0\](?:\.annotations)?)?)?)?)?"
)
_ORIGIN = re.compile(r"data\.[\w-]+\.[\w-]+|(?!(?:data|each|local|module|var)\.)[a-z0-9]+_\w+\.[\w-]+")
_FIELD = re.compile(r"\.([\w-]+)")
_NAME = re.compile(r"[A-Za-z_][\w-]*")
_WHOLE_OBJECT = re.compile(r"\.metadata(?:\[0\](?:\.resource_version)?)?")
_HASH_CALL = re.compile(r"(?:file)?(?:base64)?(?:md5|sha1|sha256|sha512)")
_BOUND = re.compile(r"\bfor ([A-Za-z_][\w-]*)(?: , ([A-Za-z_][\w-]*))? in\b")
_LOOP_INDEX = re.compile(r"\[(?!(?:null|true|false)\])[A-Za-z_][\w-]*(?:\.(?:key|value)\b[^\]]*)?\]")
_LOOP_SCOPES = ("[each.", "[var.", "[local.", "[module.", "[data.")
_ANNOTATIONS_FIELD = "spec.template.metadata.annotations"
_MAX_KEY = 63
_KEY_DIGEST = 8
_KEPT_KEY = _MAX_KEY - _KEY_DIGEST - 1


@dataclass(frozen=True, slots=True)
class _Read:
    name: str
    declared_by: frozenset[str]
    at: Attribute
    optional: bool
    literal: bool


@dataclass(frozen=True, slots=True)
class _Mount:
    volume: str
    path: str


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


@dataclass(frozen=True, slots=True)
class _Loop:
    value: str
    collection: str


@dataclass(frozen=True)
class _Module:
    blocks: tuple[Block, ...]
    keeps_keys: bool = False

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
    def with_keys(self) -> _Module:
        return replace(self, keeps_keys=True)

    @cached_property
    def _texts(self) -> dict[str, str]:
        return {}

    @cached_property
    def _codes(self) -> dict[str, str]:
        return {}

    @cached_property
    def _hashed(self) -> dict[int, dict[str, frozenset[str]]]:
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
        found = {"": self._kept(expression)}
        waiting = [found[""]]
        while waiting:
            names: list[str] = _LOCAL.findall(_without_text(waiting.pop()))
            for name in names:
                if name not in found:
                    found[name] = self._kept(self.local_values.get(name, ""))
                    waiting.append(found[name])
        return tuple(found.values())

    def _kept(self, expression: str) -> str:
        return expression if self.keeps_keys else _values_only(expression)

    def sources(self, block: Block, expression: str) -> frozenset[str]:
        code = self.code(expression)
        found: set[str] = {*_TRAVERSAL.findall(code), *_FILE.findall(self.text(expression))}
        instances = block.attribute("for_each")
        if instances is not None and "each." in code:
            iterated = _joined(instances.value)
            found = {f"{iterated}:{source}" if source.startswith("each.") else source for source in found}
            found |= {*_TRAVERSAL.findall(self.code(instances.value))}
        bound = {match[group] for match in _BOUND.finditer(code) for group in (1, 2)}
        return _unbound(found, bound)

    def hashed(self, block: Block, expression: str) -> frozenset[str]:
        known = self._hashed.setdefault(id(block), {})
        if expression not in known:
            found: set[str] = set()
            for part in self.parts(expression):
                loops = tuple(_loops(part))
                sources = {source for value in _hashed_values(part, loops) for source in self.sources(block, value)}
                found |= _unbound(sources, {loop.value for loop in loops})
            known[expression] = frozenset(found)
        return known[expression]


def _example(annotations: str) -> str:
    return (
        'resource "kubernetes_config_map_v1" "proxy" {\n'
        '  metadata {\n    name = "proxy"\n  }\n'
        '  data = { "proxy.conf" = file("proxy.conf") }\n}\n\n'
        'resource "kubernetes_deployment_v1" "proxy" {\n'
        '  metadata {\n    name = "proxy"\n  }\n'
        "  spec {\n    template {\n"
        f'      metadata {{\n        labels = {{ app = "proxy" }}\n{annotations}      }}\n'
        "      spec {\n        automount_service_account_token = false\n"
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
            "For content in data_wo, use data_wo_revision and raise it with each edit. In a kubernetes_manifest also set "
            'computed_fields = ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"]. An immutable object whose name holds a hash of '
            "its content works too. Suppress the finding for a program that watches its file."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checked are typed Deployments, StatefulSets and DaemonSets, and a kubernetes_manifest with a literal kind and "
                "an object literal down to its Pod template. The ConfigMap or Secret must be a typed resource with content in "
                "the same module, named through its metadata[0].name or by a string that one object of that kind and namespace "
                "declares. ExternalSecrets, YAML files, jsonencode() manifests, Helm values and a name that is itself a local, "
                "variable or for_each value are not compared, and neither is an index that contains another index."
            ),
            (
                "Every content field needs a trigger in the Pod template: the field itself, a hash of a value or file that "
                "the content also uses, a version or hash attribute of the resource or data source it comes from, or all of its values "
                "unchanged. A hash or version that covers only part of the content is accepted. replace_triggered_by and "
                "kubernetes_annotations, terraform_data or null_resource blocks count in the same way, wherever they apply. "
                "A version counts in annotations, labels and those blocks, but not in an environment variable."
            ),
            (
                "Workloads are skipped when they use the OnDelete strategy, a Reloader annotation or timestamp(), when they "
                "ignore changes to their Pod annotations, and when a caller value anywhere in the Pod template is named like a "
                "configuration checksum. They are also skipped when their Pod annotations, labels or replace_triggered_by use a "
                "caller value named like a hash, or an attribute of terraform_data, null_resource, random_id, a time_ resource, "
                "or an archive_file, external or local_file data source. Whether that value follows the content is not checked."
            ),
            (
                "Objects are skipped when they are immutable, when their content is ignored, when their name holds a hash, a "
                "random value or a reference to a version, and when they are TLS or service account token Secrets."
            ),
            "A volume is skipped when it is mounted only at or below /docker-entrypoint-initdb.d: database images run those scripts once, on an empty data directory, so a restart does not apply an edit while the data is kept. A database without persistent storage is skipped too, although each new Pod runs them again.",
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
                path, read.at.line, read.at.col, self.code, _message(workload, read), severity=DefaultLevel.WARNING
            )
            for block in here
            if (workload := _workload(block, module)) is not None and not _restarts_anyway(workload, module)
            for read in _owned(workload, module.owners)
            if not all(_follows(workload, read, content, module) for content in _contents(read.owner))
        ]


def _message(workload: _Workload, read: _Owned) -> str:
    label = "secret" if read.owner.labels[0] in _SECRETS else "config-map"
    suffix = re.sub(r"[^\w.-]+", "", read.index) if read.index != "[0]" else ""
    key = f"{label}-{read.owner.labels[1]}-{suffix}".rstrip("_.-")
    if len(key) > _MAX_KEY:
        key = f"{key[:_KEPT_KEY]}-{hashlib.sha256(key.encode()).hexdigest()[:_KEY_DIGEST]}"
    contents = _contents(read.owner)
    advice = [
        f"; also set {content.name}_revision on it and raise it with each edit"
        for content in contents
        if _revision(read.owner, content) is None
    ]
    computed = workload.block.attribute("computed_fields")
    if workload.block.labels[0] == _MANIFEST and (computed is None or _ANNOTATIONS_FIELD not in computed.value):
        advice.append(
            f'; also set computed_fields = ["metadata.annotations", "metadata.labels", "{_ANNOTATIONS_FIELD}"]'
        )
    return (
        f"{workload.kind} reads {read.instance}, but an edit to it does not restart the Pods; add "
        f'"checksum/{key}" = {_trigger(read, contents)} to the Pod template annotations{"".join(advice)}'
    )


def _trigger(read: _Owned, contents: Sequence[Attribute]) -> str:
    every = not read.index and read.owner.attribute("for_each") is not None
    fields = [
        f"{'item' if every else read.instance}.{content.name}{'_revision' if content.name.endswith(_WRITE_ONLY) else ''}"
        for content in contents
    ]
    value = fields[0] if len(fields) == 1 else f"[{', '.join(fields)}]"
    stored = any(not content.name.endswith(_WRITE_ONLY) for content in contents)
    if len(fields) == 1 and not stored and not every and "[*]" not in read.instance:
        return f"tostring({value})"
    if every:
        value = f"{{ for key, item in {read.instance} : key => {value} }}"
    checksum = f"sha256(jsonencode({value}))"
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
    mounts = tuple(_block_mounts(template))
    return _Workload(block, kind, tuple(_template_attributes(template)), tuple(_block_reads(template, mounts)))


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
    sources = [tokens(part) for part in module.parts(_closing_heredocs(parts))]
    mounts = [mount for source in sources for mount in _manifest_mounts(source)]
    reads = [read for source in sources for read in _manifest_reads(_without_first_start(source, mounts), attribute)]
    return _Workload(block, kind, tuple(_leaves(parts, attribute)), tuple(reads))


def _leaves(parts: tuple[str, ...], manifest: Attribute) -> Iterator[Attribute]:
    for key, value in (object_members(parts) or {}).items():
        nested = object_members(value) if value[:1] == ("{",) and key not in _TRIGGERS else None
        if nested:
            yield from _leaves(value, manifest)
        else:
            yield replace(manifest, name=key, value=_closing_heredocs(value))


def _template_attributes(block: Block) -> Iterator[Attribute]:
    for attribute in block.attributes:
        if block.type != "dynamic" or attribute.name != "for_each" or _uses_values(block):
            yield attribute
    for child in block.blocks:
        yield from _template_attributes(child)


def _uses_values(dynamic: Block) -> bool:
    iterator = dynamic.attribute("iterator")
    name = _joined(iterator.value) if iterator is not None else "".join(dynamic.labels[:1])
    value = re.compile(rf"(?<![\w.-]){re.escape(name)}\.value(?![\w-])")
    return any(
        value.search(_without_text(attribute.value)) is not None
        for child in dynamic.blocks
        for attribute in nested_attributes(child)
    )


def _declared_type(block: Block) -> str:
    return "".join(block.labels[:1]) if block.type == "dynamic" else block.type


def _content(block: Block) -> Block | None:
    return block.child("content") if block.type == "dynamic" else block


def _block_mounts(block: Block) -> Iterator[_Mount]:
    for child in block.blocks:
        content = _content(child)
        if _declared_type(child) == "volume_mount" and content is not None:
            yield _Mount(_written_value(content, "name"), _written_value(content, "mount_path"))
        yield from _block_mounts(child)


def _written_value(block: Block, field: str) -> str:
    attribute = block.attribute(field)
    return "" if attribute is None else _joined(attribute.value)


def _manifest_mounts(parts: tuple[str, ...]) -> Iterator[_Mount]:
    for index, part in enumerate(parts):
        members = (object_members(group_at(parts, index)) or {}) if part == "{" else {}
        if "mountPath" in members:
            yield _Mount(_member(members, "name"), _member(members, "mountPath"))


def _member(members: Mapping[str, tuple[str, ...]], field: str) -> str:
    return _joined(_closing_heredocs(members.get(field, ())))


def _without_first_start(parts: tuple[str, ...], mounts: Sequence[_Mount]) -> tuple[str, ...]:
    kept: list[str] = []
    index = 0
    while index < len(parts):
        group = group_at(parts, index) if parts[index] == "{" else parts[index : index + 1]
        members = object_members(group) or {}
        if not _VOLUME_SOURCES.isdisjoint(members) and _runs_at_first_start(_member(members, "name"), mounts):
            index += len(group)
            continue
        kept.append(parts[index])
        index += 1
    return tuple(kept)


def _runs_at_first_start(volume: str, mounts: Sequence[_Mount]) -> bool:
    paths = [
        mount.path
        for mount in mounts
        if mount.volume == volume or literal_string(mount.volume) is None or literal_string(volume) is None
    ]
    return bool(paths) and all(_FIRST_START.fullmatch(path) is not None for path in paths)


def _block_reads(block: Block, mounts: Sequence[_Mount], *, optional: bool = False) -> Iterator[_Read]:
    for child in block.blocks:
        dynamic = child.type == "dynamic"
        kind, content = _declared_type(child), _content(child)
        if kind == "volume" and content is not None and _runs_at_first_start(_written_value(content, "name"), mounts):
            continue
        declared_by = _REFERENCES.get(kind)
        name = None if content is None else content.attribute("name", "secret_name")
        if declared_by is not None and name is not None:
            literal = literal_string(name.value) is not None
            yield _Read(_joined(name.value), declared_by, name, optional or dynamic, literal)
        yield from _block_reads(child, mounts, optional=optional or dynamic)


def _manifest_reads(parts: tuple[str, ...], attribute: Attribute) -> Iterator[_Read]:
    optional = not {"for", "?"}.isdisjoint(parts)
    for index, part in enumerate(parts[:-2]):
        declared_by = _REFERENCES.get(literal_string(part) or part)
        if declared_by is None or parts[index + 1] not in {"=", ":"}:
            continue
        members = object_members(group_at(parts, index + 2)) or {}
        name = _closing_heredocs(members.get("name", members.get("secretName", ())))
        yield _Read(_joined(name), declared_by, attribute, optional, literal_string(name) is not None)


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
            looped = _LOOP_INDEX.fullmatch(index) is not None and not index.startswith(_LOOP_SCOPES)
            if looped or read.optional or match[0] != written:
                index = "[*]" if owner.attribute("count") is not None else ""
            yield _Owned(owner, index, match["address"] + index, read.at)


def _written(read: _Read, workload: Block, owners: Sequence[Block]) -> Iterator[_Owned]:
    if not read.literal:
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
        index = "" if owner.attribute("count") is None else "[*]"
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
        _RELOADER.search(everything) is not None
        or '"OnDelete"' in everything
        or any(_IGNORED_TEMPLATE.fullmatch(ignored) is not None for ignored in _ignored(workload.block))
    ):
        return True
    return any(
        _ALWAYS_NEW.search(code := module.code(attribute.value)) is not None
        or _CALLER_CHECKSUM.search(code) is not None
        or (attribute.name in {*_TRIGGERS, "metadata"} and _follows_helper(code))
        or (attribute.name in {"annotations", "metadata"} and "{" not in code and code != "null")
        for attribute in (*workload.template, *_replacements(workload.block))
    )


def _follows_helper(code: str) -> bool:
    return _HELPER.search(code) is not None or any("image" not in match[0] for match in _CALLER_TRIGGER.finditer(code))


def _replacements(block: Block) -> tuple[Attribute, ...]:
    lifecycle, metadata = block.child("lifecycle"), block.child("metadata")
    replaced = None if lifecycle is None else lifecycle.attribute("replace_triggered_by")
    name = None if metadata is None else metadata.attribute("name")
    return tuple(attribute for attribute in (replaced, name) if attribute is not None)


def _follows(workload: _Workload, read: _Owned, content: Attribute, module: _Module) -> bool:
    revision = _revision(read.owner, content)
    written = (content,) if revision is None or revision is content else (content, revision)
    attributes = (*workload.template, *_replacements(workload.block), *module.restarters)
    return (
        any(
            _reads_content(module.text(attribute.value), read, content, versioned=revision is not None)
            for attribute in attributes
        )
        or _hashes_a_source(workload, read, written, module)
        or any(_repeats(attributes, _plain_values(attribute), module) for attribute in written)
    )


def _hashes_a_source(workload: _Workload, read: _Owned, written: Sequence[Attribute], module: _Module) -> bool:
    values = _sources(read.owner, written, module)
    everything = _sources(read.owner, written, module.with_keys)
    pod = (*workload.template, *_replacements(workload.block))
    versions = _versions(everything)
    return any(
        _overlap(everything, module.hashed(workload.block, attribute.value))
        or _overlap(everything - values, module.with_keys.hashed(workload.block, attribute.value))
        for attribute in (*pod, *module.restarters)
    ) or any(
        versions.search(module.code(attribute.value)) is not None
        for attribute in (*(attribute for attribute in pod if attribute.name in _TRIGGERS), *module.restarters)
    )


def _sources(owner: Block, written: Sequence[Attribute], module: _Module) -> frozenset[str]:
    return frozenset(source for attribute in written for source in module.sources(owner, attribute.value))


def _repeats(attributes: Sequence[Attribute], values: Sequence[str], module: _Module) -> bool:
    return bool(values) and all(
        any(_contains(module.text(attribute.value), value) for attribute in attributes) for value in values
    )


def _versions(sources: frozenset[str]) -> re.Pattern[str]:
    origins: set[str] = set()
    for source in sources:
        if (match := _ORIGIN.match(source)) is None:
            continue
        origins.add(re.escape(match[0]) + (r"(?:\.[\w-]+|\[[^\[\]]*\])?" if source == match[0] else ""))
        fields = source[match.end() :].split(".")[1:]
        origins |= {re.escape(".".join((match[0], *fields[:count]))) for count in range(1, len(fields))}
    return re.compile(rf"(?<![\w.-])(?:{'|'.join(sorted(origins)) or '(?!)'})\.{_VERSION_FIELD}")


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


def _plain_values(attribute: Attribute) -> tuple[str, ...]:
    parts = tokens(attribute.value)
    members = object_members(parts) if parts[:1] == ("{",) else None
    values = [_closing_heredocs(value) for value in members.values()] if members else [attribute.value]
    computed = all(_TRAVERSAL.search(code := _without_text(value)) is not None and '""' not in code for value in values)
    return tuple(_joined(value) for value in values) if computed else ()


def _contains(text: str, value: str) -> bool:
    return re.search(rf"(?<![\w.-]){re.escape(value)}(?![\w.\[-])", text) is not None


def _overlap(left: frozenset[str], right: frozenset[str]) -> bool:
    return any(a == b or a.startswith(f"{b}.") or b.startswith(f"{a}.") for a in left for b in right)


def _unbound(sources: Collection[str], names: Collection[str]) -> frozenset[str]:
    return frozenset(source for source in sources if source.split(".", 1)[0] not in names)


def _loops(expression: str) -> Iterator[_Loop]:
    for part in (expression, *template_expressions(expression)):
        parts = tokens(part)
        for index, word in enumerate(parts):
            if word != "for" or "in" not in parts[index : index + 5]:
                continue
            start = parts.index("in", index) + 1
            yield _Loop(parts[start - 2], _closing_heredocs(parts[start : _end(parts, start, ":")]))


def _hashed_values(expression: str, loops: Sequence[_Loop]) -> Iterator[str]:
    for call in _hash_calls(expression):
        yield call
        code = _without_text(call)
        for loop in loops:
            if re.search(rf"(?<![\w.-]){re.escape(loop.value)}(?![\w-])", code) is not None:
                yield loop.collection


def _hash_calls(expression: str) -> Iterator[str]:
    for part in (expression, *template_expressions(expression)):
        parts = tokens(part)
        for index, name in enumerate(parts):
            if _HASH_CALL.fullmatch(name) is not None and parts[index + 1 : index + 2] == ("(",):
                yield _closing_heredocs((name, *group_at(parts, index + 1)))


def _values_only(expression: str) -> str:
    if {"for", "keys", "length"}.isdisjoint(parts := tokens(expression)):
        return expression
    kept: list[str] = []
    index = 0
    while index < len(parts):
        kept.append(parts[index])
        index += 1
        if kept[-1] in {"keys", "length"} and parts[index : index + 1] == ("(",):
            kept[-1:] = ["[", "]"]
            index += len(group_at(parts, index))
        elif kept[-1] == "for" and parts[index + 1 : index + 2] == (",",) and parts[index + 3 : index + 4] == ("in",):
            colon = _end(parts, index + 4, ":")
            body = _without_text(_closing_heredocs(parts[colon : _end(parts, colon, "")]))
            if re.search(rf"(?<![\w.-]){re.escape(parts[index + 2])}(?![\w-])", body) is None:
                kept += [*parts[index : index + 4], "[", "]"]
                index = colon
    return _closing_heredocs(kept)


def _end(parts: Sequence[str], start: int, stop: str) -> int:
    depth = 0
    for index in range(start, len(parts)):
        if depth == 0 and (parts[index] == stop or parts[index] in {")", "]", "}"}):
            return index
        depth += (parts[index] in {"(", "[", "{"}) - (parts[index] in {")", "]", "}"})
    return len(parts)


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
    return NUMERIC_INDEX.sub(r"[\1]", re.sub(r"(?:(?<!\s)\s+)?([.\[\](])\s*", r"\1", " ".join(parts)))


def _is_resource(block: Block) -> bool:
    return block.type == "resource" and len(block.labels) == _ADDRESS_PARTS
