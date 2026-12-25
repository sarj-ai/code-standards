from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import located_tokens, tokens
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
from sarj_iac_lint.rules.redundant_depends_on import join_dot_tokens
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block, Token


_EMPTY_SESSION = TerraformSession({})
ADDRESS_PARTS = 2
NAMESPACE_TYPES = frozenset({"kubernetes_namespace", "kubernetes_namespace_v1"})
OBJECT_TYPES = ("helm_", "kubectl_", "kubernetes_")
NAME_EXPRESSION = re.compile(r'(?:local|var)\.[A-Za-z_][\w-]*|"[^"\\$%]+"')
METADATA_KEYS = frozenset({("metadata", "="), ("metadata", ":")})
VALUE_END = re.compile(r'[,}\w"]')
_OBJECT_NS_WINDOW: Final = 3
_META_KEY_OFFSET: Final = 2
_NON_KEY_PREDECESSORS: Final = frozenset(
    {
        "?",
        ":",
        "=",
        "=>",
        "==",
        "!=",
        "<",
        "<=",
        ">",
        ">=",
        "&&",
        "||",
        "+",
        "-",
        "*",
        "/",
        "%",
        "!",
        ".",
        "...",
    }
)


@dataclass(frozen=True, slots=True)
class NamespaceTarget:
    attribute: Attribute
    token: Token


@dataclass(frozen=True, slots=True)
class _Namespace:
    address: str
    reference: str
    count: str | None
    cluster: str


@final
class RequireNamespaceReference(Rule):
    id = "require-namespace-reference"
    code = "SARJ257"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Reference the namespace resource a Kubernetes object lives in instead of repeating its name.",
        rationale=(
            "A Kubernetes object that repeats the local, variable or string that names a namespace resource states "
            "one fact twice. Renaming the namespace leaves the object pointing at the old name, and a fresh apply "
            "creates the object before its namespace unless depends_on repeats the relation a third time."
        ),
        remediation=(
            "Set namespace to <namespace resource>.metadata[0].name, or to helm_release.<name>.namespace when a release "
            "creates the namespace, and delete that resource from depends_on."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Only namespace resources in the same module directory, and Helm releases with create_namespace = true, "
                "whose namespace name is one local, one variable or one plain string literal are matched, and a "
                "namespace value only when it is exactly the same expression."
            ),
            (
                "A namespace resource with count is matched only by a resource with the same count expression, "
                "where index 0 always exists. Namespaces with for_each are skipped."
            ),
            "Only helm_, kubectl_ and kubernetes_ resources that use the same provider alias as the namespace are checked.",
            (
                "Only a top-level namespace argument, a metadata block namespace and a metadata object namespace "
                "are read; role-binding subject namespaces and other nested references do not need the namespace "
                "to exist. Metadata objects inside strings and heredocs are not read."
            ),
            (
                "Two namespace resources with the same name expression are both skipped, also on different provider aliases. "
                "So are two releases that create the same name. A namespace resource counts before a release."
            ),
            (
                "Dependency cycles are not detected: an object that its own namespace, or the release that creates it, depends on is reported, but "
                "must keep the repeated name."
            ),
            (
                "An object that a release waits for, such as a secret its pods read, cannot reference that release: declare "
                "the namespace as a resource and reference it from both."
            ),
            "Data sources and module calls are not checked.",
        ),
        examples={
            "repeated-namespace-name": RuleExample(
                title="The service repeats the namespace local and orders itself by hand",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "kubernetes_namespace_v1" "app" {\n'
                    "  metadata {\n"
                    "    name = local.app_namespace\n"
                    "  }\n"
                    "}\n"
                    "\n"
                    'resource "kubernetes_service_v1" "api" {\n'
                    "  metadata {\n"
                    '    name      = "api"\n'
                    "    namespace = local.app_namespace\n"
                    "  }\n"
                    "  depends_on = [kubernetes_namespace_v1.app]\n"
                    "}\n"
                },
                fixed_files={
                    "main.tf": 'resource "kubernetes_namespace_v1" "app" {\n'
                    "  metadata {\n"
                    "    name = local.app_namespace\n"
                    "  }\n"
                    "}\n"
                    "\n"
                    'resource "kubernetes_service_v1" "api" {\n'
                    "  metadata {\n"
                    '    name      = "api"\n'
                    "    namespace = kubernetes_namespace_v1.app.metadata[0].name\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "referenced-namespace": RuleExample(
                title="The service reads the name from the namespace resource",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "kubernetes_namespace_v1" "app" {\n'
                    "  metadata {\n"
                    "    name = local.app_namespace\n"
                    "  }\n"
                    "}\n"
                    "\n"
                    'resource "kubernetes_service_v1" "api" {\n'
                    "  metadata {\n"
                    '    name      = "api"\n'
                    "    namespace = kubernetes_namespace_v1.app.metadata[0].name\n"
                    "  }\n"
                    "}\n"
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
        if path.suffix.lower() != ".tf" or "namespace" not in source:
            return []
        if (top := self._top_blocks(path, source)) is None:
            return []
        module_blocks = self.session.blocks(path) or top
        namespaces = _namespaces(module_blocks)
        if not namespaces:
            return []
        file_tokens = located_tokens(source)
        return [
            Diagnostic(
                path,
                target.attribute.line,
                target.attribute.col,
                self.code,
                f"namespace {target.token.text} repeats the name of a namespace declared in this module; use {namespace.reference} "
                "and drop any depends_on entry for that resource",
            )
            for block in top
            if block.type == "resource"
            and len(block.labels) == ADDRESS_PARTS
            and block.labels[0].startswith(OBJECT_TYPES)
            and block.labels[0] not in NAMESPACE_TYPES
            for target in namespace_value_tokens(block, file_tokens)
            if (namespace := namespaces.get(target.token.text)) is not None
            and namespace.address != ".".join(block.labels)
            and namespace.count in {None, _value(block, "count")}
            and namespace.cluster == resource_cluster(block)
        ]

    def _top_blocks(self, path: Path, source: str) -> tuple[Block, ...] | None:
        if (cached := self.session.file_blocks(path)) is not None:
            return cached
        try:
            return balanced_blocks(source)
        except ValueError:
            return None


def _namespaces(module_blocks: Sequence[Block]) -> Mapping[str, _Namespace]:
    resources = [block for block in module_blocks if block.type == "resource" and len(block.labels) == ADDRESS_PARTS]
    declared = _declarations(filter(is_namespace_block, resources))
    created = _declarations(filter(creates_namespace_block, resources))
    return {name: owners[0] for name, owners in (created | declared).items() if len(owners) == 1}


def _declarations(owners: Iterable[Block]) -> dict[str, list[_Namespace]]:
    found: dict[str, list[_Namespace]] = {}
    for block in owners:
        name = declared_namespace_name(block)
        if (
            name is None
            or block.attribute("for_each") is not None
            or NAME_EXPRESSION.fullmatch(expression := name.value.strip()) is None
        ):
            continue
        address = ".".join(block.labels)
        count = _value(block, "count")
        index = "" if count is None else "[0]"
        field = "metadata[0].name" if is_namespace_block(block) else "namespace"
        found.setdefault(expression, []).append(
            _Namespace(address, f"{address}{index}.{field}", count, resource_cluster(block))
        )
    return found


def is_namespace_block(block: Block) -> bool:
    return block.labels[0] in NAMESPACE_TYPES


def creates_namespace_block(block: Block) -> bool:
    return block.labels[0] == "helm_release" and _value(block, "create_namespace") == "true"


def declared_namespace_name(block: Block) -> Attribute | None:
    if not is_namespace_block(block):
        return block.attribute("namespace")
    metadata = block.child("metadata")
    return None if metadata is None else metadata.attribute("name")


def _value(block: Block, name: str) -> str | None:
    attribute = block.attribute(name)
    return None if attribute is None else attribute.value.strip()


_DEFAULT_PROVIDER_NAMES: Final = frozenset({"kubernetes", "helm", "kubectl"})


class _ContainerKind(StrEnum):
    OBJECT = "object"
    METADATA = "metadata"
    OTHER = "other"


def resource_cluster(block: Block) -> str:
    raw = _value(block, "provider")
    if not raw:
        return ""
    parts = join_dot_tokens(tokens(raw))
    normalized = parts[0] if len(parts) == 1 else raw
    head, _, alias = normalized.partition(".")
    if head in _DEFAULT_PROVIDER_NAMES:
        return f"default:{alias}" if alias else ""
    return f"custom:{normalized}"


def namespace_value_tokens(block: Block, file_tokens: Sequence[Token]) -> Iterator[NamespaceTarget]:
    for attribute in block.attributes:
        if attribute.name == "namespace":
            if (tok := _direct_attribute_value_token(attribute, file_tokens)) is not None:
                yield NamespaceTarget(attribute, tok)
        elif attribute.name != "depends_on":
            for tok in _object_namespace_tokens(attribute, file_tokens):
                yield NamespaceTarget(attribute, tok)
    if (
        (metadata := block.child("metadata")) is not None
        and (attribute := metadata.attribute("namespace")) is not None
        and (tok := _direct_attribute_value_token(attribute, file_tokens)) is not None
    ):
        yield NamespaceTarget(attribute, tok)


def attribute_value_tokens(attribute: Attribute, file_tokens: Sequence[Token]) -> tuple[Token, ...]:
    expected_count = len(tokens(attribute.value))
    if expected_count == 0:
        return ()
    for index, tok in enumerate(file_tokens):
        if tok.line == attribute.line and tok.col == attribute.col and tok.text == attribute.name:
            if index + 1 >= len(file_tokens) or file_tokens[index + 1].text != "=":
                return ()
            return tuple(file_tokens[index + 2 : index + 2 + expected_count])
    return ()


def _direct_attribute_value_token(attribute: Attribute, file_tokens: Sequence[Token]) -> Token | None:
    value_tokens = attribute_value_tokens(attribute, file_tokens)
    if len(value_tokens) != 1 or value_tokens[0].text != attribute.value.strip():
        return None
    return value_tokens[0]


def _object_namespace_tokens(attribute: Attribute, file_tokens: Sequence[Token]) -> Iterator[Token]:
    parts = attribute_value_tokens(attribute, file_tokens)
    frames: list[_ContainerKind] = []
    ternary_depths: list[int] = []
    prev_was_ternary_colon = False
    for index, tok in enumerate(parts):
        was_ternary_colon = prev_was_ternary_colon
        prev_was_ternary_colon = False
        if tok.text in {"{", "[", "("}:
            frames.append(_opening_container_kind(parts, index, frames, was_ternary_colon=was_ternary_colon))
            ternary_depths.append(0)
        elif tok.text in {"}", "]", ")"}:
            if not frames:
                return
            frames.pop()
            ternary_depths.pop()
        elif tok.text == "?" and ternary_depths:
            ternary_depths[-1] += 1
        elif tok.text == ":" and not _is_double_colon(parts, index) and ternary_depths and ternary_depths[-1] > 0:
            ternary_depths[-1] -= 1
            prev_was_ternary_colon = True
        elif (
            tok.text == "namespace"
            and frames
            and frames[-1] == _ContainerKind.METADATA
            and ternary_depths[-1] == 0
            and _is_object_key_position(parts, index)
        ):
            window = parts[index + 1 : index + 4]
            if (
                len(window) == _OBJECT_NS_WINDOW
                and window[0].text in {"=", ":"}
                and not _is_double_colon(parts, index + 1)
                and VALUE_END.match(window[2].text) is not None
            ):
                yield window[1]


def _opening_container_kind(
    parts: Sequence[Token], index: int, frames: Sequence[_ContainerKind], *, was_ternary_colon: bool
) -> _ContainerKind:
    if parts[index].text != "{" or (index + 1 < len(parts) and parts[index + 1].text == "for"):
        return _ContainerKind.OTHER
    if not frames or frames[-1] != _ContainerKind.OBJECT:
        return _ContainerKind.OBJECT
    prev = tuple(item.text for item in parts[max(index - _META_KEY_OFFSET, 0) : index])
    is_meta_key = (
        not was_ternary_colon
        and index >= _META_KEY_OFFSET
        and not _is_double_colon(parts, index - 1)
        and _is_object_key_position(parts, index - _META_KEY_OFFSET)
    )
    return _ContainerKind.METADATA if prev in METADATA_KEYS and is_meta_key else _ContainerKind.OBJECT


def _is_object_key_position(parts: Sequence[Token], index: int) -> bool:
    if index <= 0:
        return False
    previous = parts[index - 1]
    if previous.text in {"{", ","}:
        return True
    if previous.line == parts[index].line:
        return False
    if previous.text == "*" and index >= _META_KEY_OFFSET and parts[index - _META_KEY_OFFSET].text.endswith("."):
        return True
    return previous.text not in _NON_KEY_PREDECESSORS


def _is_double_colon(parts: Sequence[Token], index: int) -> bool:
    if parts[index].text != ":":
        return False
    return (index > 0 and parts[index - 1].text == ":") or (index + 1 < len(parts) and parts[index + 1].text == ":")
