from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final, override

from sarj_iac_lint._hcl import (
    Token,
    call_arguments,
    comma_parts,
    literal_string,
    literal_token,
    located_tokens,
    object_members,
    strip_outer_parentheses,
    template_expressions,
    template_pieces,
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks, local_collections
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_EMPTY_SESSION = TerraformSession({})
_MAX_EXPRESSIONS = 64
_CONTAINERS = frozenset({"container", "init_container"})
_POD_CONTAINERS = frozenset({"containers", "initContainers"})
_PINNED = "postgres:18-alpine@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71"


def _job(image: str) -> str:
    return (
        'resource "kubernetes_job_v1" "client_version" {\n'
        '  metadata {\n    name = "client-version"\n  }\n'
        "  spec {\n    active_deadline_seconds = 300\n"
        "    template {\n      metadata {}\n      spec {\n"
        "        automount_service_account_token = false\n"
        '        restart_policy                  = "Never"\n'
        "        container {\n"
        '          name    = "client"\n'
        f"          image   = {image}\n"
        '          command = ["psql", "--version"]\n'
        "        }\n      }\n    }\n  }\n}\n"
    )


@final
class RequireKubernetesImageDigest(Rule):
    id = "require-kubernetes-image-digest"
    code = "SARJ259"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Pin Kubernetes container images by digest.",
        rationale=(
            "A registry can move a tag to different bytes, so nodes that pull at different times run different code "
            "from the same Terraform source, and a node that cached the old image keeps running it. A digest names "
            "exactly one image."
        ),
        remediation=(
            "Reference the image as name:tag@sha256:<digest>, keeping the tag for readers, and let the dependency "
            "updater move the digest."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `image` in typed `kubernetes_*` container and init_container blocks, and in containers and "
                "initContainers lists under a spec key in a `kubernetes_manifest` object. Manifest structure can "
                "use same-file locals. Helm, YAML and manifests built by functions are outside this check."
            ),
            (
                "Checks literal images and simple quoted templates using module locals and string variable defaults. "
                "An unpinned default warns even when a caller supplies a digest. Modules with override files, unknown "
                "inputs, functions, template directives and expressions exceeding 64 steps skip this resolution."
            ),
            (
                "Images managed by another system are skipped when `lifecycle` ignores image changes or "
                "`computed_fields` covers the image."
            ),
            (
                "Checks each `dynamic` container declaration once, even if Terraform creates no containers. "
                "Skips images that depend on iterators. Only empty literals (`[]`, `{}`) and their direct "
                "`toset`, `tolist` or `tomap` conversions are recognized as empty in `for_each`."
            ),
        ),
        examples={
            "job-image-by-tag": RuleExample(
                title="A Job runs an image by tag only",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _job('"postgres:18-alpine"')},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "job-image-by-digest": RuleExample(
                title="The Job keeps the tag and pins the digest",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _job(f'"{_PINNED}"')},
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
        if path.suffix.lower() != ".tf" or "kubernetes_" not in source or "image" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        resources = [
            block
            for block in top
            if block.type == "resource"
            and "".join(block.labels[:1]).startswith("kubernetes_")
            and not _ignores_image(block)
        ]
        if not resources:
            return []
        overridden = self.session.has_overrides(path) or is_terraform_override(path)
        values = {} if overridden else _module_values(self.session.blocks(path) or top)
        images = _unpinned_images(source, top, resources, values)
        return [
            Diagnostic(
                path,
                image.line,
                image.col,
                self.code,
                "Container image has no digest, so a moved tag changes what runs; pin it as name:tag@sha256:<digest>",
                severity=DefaultLevel.WARNING,
            )
            for image in sorted(images, key=lambda image: (image.line, image.col))
        ]


def _unpinned_images(
    source: str, top: tuple[Block, ...], resources: Sequence[Block], values: Mapping[str, str]
) -> set[Token]:
    images = {
        Token(image.name, image.line, image.col)
        for block in resources
        for image in _images(block)
        if _is_tag_only(image.value, values)
    }
    if manifests := [block for block in resources if block.labels[0] == "kubernetes_manifest"]:
        images.update(
            image.name for image in _manifest_images(source, top, manifests) if _is_tag_only(image.value, values)
        )
    return images


def _images(block: Block, parent: str = "", shadowed: frozenset[str] = frozenset()) -> Iterator[Attribute]:
    kind = block.type
    body = block
    if kind == "dynamic":
        entries = block.attribute("for_each")
        content = block.child("content")
        if len(block.labels) != 1 or entries is None or content is None or _empty_collection(entries.value):
            return
        kind = block.labels[0]
        body = content
        iterator = block.attribute("iterator")
        name = literal_token(iterator.value) if iterator is not None else kind
        if name in {"local", "var"}:
            shadowed |= {name}
    if kind in _CONTAINERS and parent == "spec":
        if (image := body.attribute("image")) is not None and not _uses_iterator(image.value, shadowed):
            yield image
        return
    for child in body.blocks:
        yield from _images(child, kind, shadowed)


def _empty_collection(expression: str) -> bool:
    parts = strip_outer_parentheses(tokens(expression))
    if parts and parts[0] in {"toset", "tolist", "tomap"}:
        arguments = call_arguments(parts)
        if arguments is None or len(arguments) != 1:
            return False
        parts = strip_outer_parentheses(arguments[0])
    return parts in {("[", "]"), ("{", "}")}


def _uses_iterator(value: str, shadowed: frozenset[str]) -> bool:
    return bool(shadowed) and any(
        token.partition(".")[0] in shadowed
        for expression in (value, *template_expressions(value))
        for token in tokens(expression)
    )


def _module_values(blocks: tuple[Block, ...]) -> dict[str, str]:
    values = {f"local.{name}": value for name, value in local_collections(blocks).items()}
    variables = [block for block in blocks if block.type == "variable" and len(block.labels) == 1]
    counts = Counter(block.labels for block in variables)
    for block in variables:
        default = block.attribute("default")
        if counts[block.labels] == 1 and default is not None and literal_string(default.value) is not None:
            values[f"var.{block.labels[0]}"] = default.value
    return values


def _is_tag_only(image: str, values: Mapping[str, str]) -> bool:
    pending = [image]
    has_text = False
    for _ in range(_MAX_EXPRESSIONS):
        parts = _image_parts(pending.pop(), values)
        if parts is None or len(pending) + len(parts.expressions) > _MAX_EXPRESSIONS:
            return False
        has_text = has_text or parts.nonempty
        pending.extend(parts.expressions)
        if not pending:
            return has_text
    return False


@dataclass(frozen=True, slots=True)
class _ImageParts:
    nonempty: bool
    expressions: tuple[str, ...]


def _image_parts(expression: str, values: Mapping[str, str]) -> _ImageParts | None:
    if (token := literal_token(expression)) is None:
        return None
    if (value := values.get(token)) is not None:
        return _ImageParts(nonempty=False, expressions=(value,))
    if (literal := literal_string(token)) is not None:
        return None if "@" in literal else _ImageParts(nonempty=bool(literal), expressions=())
    if not token.startswith('"') or "@" in token or "\\" in token:
        return None
    pieces = template_pieces(token)
    interpolations = pieces[1::2]
    if not interpolations or not all(piece.startswith("${") for piece in interpolations):
        return None
    return _ImageParts(
        nonempty=bool("".join(pieces[::2])[1:-1]), expressions=tuple(piece[2:-1] for piece in interpolations)
    )


@dataclass(frozen=True, slots=True)
class _Value:
    span: range
    locals_seen: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _Member:
    key: str
    name: Token
    value: range


@dataclass(frozen=True, slots=True)
class _Image:
    name: Token
    path: str
    value: str


@dataclass(frozen=True, slots=True)
class _ManifestSource:
    tokens: tuple[Token, ...]
    starts: Mapping[Token, int]
    local_values: Mapping[str, Attribute]

    @classmethod
    def parse(cls, source: str, top: tuple[Block, ...]) -> Self:
        located = located_tokens(source)
        unique = local_collections(top)
        local_values = {
            attribute.name: attribute
            for block in top
            if block.type == "locals" and not block.labels
            for attribute in block.attributes
            if attribute.name in unique
        }
        return cls(located, {token: index for index, token in enumerate(located)}, local_values)

    def words(self, span: range) -> tuple[str, ...]:
        return tuple(token.text for token in self.tokens[span.start : span.stop])

    def value(self, attribute: Attribute) -> range | None:
        name = self.starts.get(Token(attribute.name, attribute.line, attribute.col))
        parts = tokens(attribute.value)
        if name is None or self.words(span := range(name + 2, name + 2 + len(parts))) != parts:
            return None
        return span

    def resolve(self, value: _Value) -> _Value | None:
        while True:
            words = self.words(value.span)
            removed = (len(words) - len(strip_outer_parentheses(words))) // 2
            span = range(value.span.start + removed, value.span.stop - removed)
            reference = self.tokens[span.start].text if len(span) == 1 else ""
            if not reference.startswith("local."):
                return _Value(span, value.locals_seen)
            name = reference.removeprefix("local.")
            attribute = self.local_values.get(name)
            if name in value.locals_seen or attribute is None or (local := self.value(attribute)) is None:
                return None
            value = _Value(local, value.locals_seen | {name})

    def members(self, span: range) -> Iterator[_Member]:
        index = span.start + 1
        for key, value in (object_members(self.words(span)) or {}).items():
            while self.tokens[index].text == ",":
                index += 1
            yield _Member(key, self.tokens[index], range(index + 2, index + 2 + len(value)))
            index += 2 + len(value)

    def images(self, value: _Value, path: str, parent: str) -> Iterator[_Image]:
        if (resolved := self.resolve(value)) is None:
            return
        for member in self.members(resolved.span):
            child = _Value(member.value, resolved.locals_seen)
            member_path = f"{path}.{member.key}" if path else member.key
            if member.key in _POD_CONTAINERS and parent == "spec":
                yield from self.container_images(child, member_path)
            else:
                yield from self.images(child, member_path, member.key)

    def container_images(self, value: _Value, path: str) -> Iterator[_Image]:
        if (resolved := self.resolve(value)) is None:
            return
        words = self.words(resolved.span)
        if words[:1] != ("[",) or words[-1:] != ("]",):
            return
        index = resolved.span.start + 1
        for position, element in enumerate(comma_parts(words[1:-1])):
            container = self.resolve(_Value(range(index, index + len(element)), resolved.locals_seen))
            index += len(element) + 1
            for member in self.members(container.span) if container is not None else ():
                if member.key == "image":
                    yield _Image(member.name, f"{path}[{position}].image", " ".join(self.words(member.value)))


def _manifest_images(source: str, top: tuple[Block, ...], manifests: Sequence[Block]) -> Iterator[_Image]:
    manifest_source = _ManifestSource.parse(source, top)
    for block in manifests:
        manifest = block.attribute("manifest")
        fields = _computed_fields(block)
        span = manifest_source.value(manifest) if manifest is not None else None
        if span is None or fields is None:
            continue
        for image in manifest_source.images(_Value(span), "", ""):
            if not any(image.path == field or image.path.startswith((f"{field}.", f"{field}[")) for field in fields):
                yield image


def _computed_fields(block: Block) -> tuple[str, ...] | None:
    if (attribute := block.attribute("computed_fields")) is None:
        return ()
    parts = strip_outer_parentheses(tokens(attribute.value))
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return None
    fields = tuple(literal_string(" ".join(element)) for element in comma_parts(parts[1:-1]))
    return None if None in fields else tuple(field for field in fields if field is not None)


def _ignores_image(block: Block) -> bool:
    lifecycle = block.child("lifecycle")
    ignored = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    return ignored is not None and not {"image", "all"}.isdisjoint(tokens(ignored.value))
