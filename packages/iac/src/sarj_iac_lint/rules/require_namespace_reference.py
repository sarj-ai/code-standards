from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import tokens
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
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_ADDRESS_PARTS = 2
_NAMESPACE_TYPES = frozenset({"kubernetes_namespace", "kubernetes_namespace_v1"})
_OBJECT_TYPES = ("helm_", "kubectl_", "kubernetes_")
_NAME_EXPRESSION = re.compile(r'(?:local|var)\.[A-Za-z_][\w-]*|"[^"\\$%]+"')
_METADATA = frozenset({("metadata", "="), ("metadata", ":")})
_VALUE_END = re.compile(r'[,}\w"]')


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
        autofix=AutofixPolicy.NONE,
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
                    "    labels = {\n"
                    '      "pod-security.kubernetes.io/enforce" = "restricted"\n'
                    "    }\n"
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
                    "    labels = {\n"
                    '      "pod-security.kubernetes.io/enforce" = "restricted"\n'
                    "    }\n"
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
        return [
            Diagnostic(
                path,
                attribute.line,
                attribute.col,
                self.code,
                f"namespace {attribute_value} repeats the name of a namespace declared in this module; use {namespace.reference} "
                "and drop any depends_on entry for that resource",
            )
            for block in top
            if block.type == "resource"
            and len(block.labels) == _ADDRESS_PARTS
            and block.labels[0].startswith(_OBJECT_TYPES)
            and block.labels[0] not in _NAMESPACE_TYPES
            for attribute, attribute_value in _namespace_values(block)
            if (namespace := namespaces.get(attribute_value)) is not None
            and namespace.address != ".".join(block.labels)
            and namespace.count in {None, _value(block, "count")}
            and namespace.cluster == _cluster(block)
        ]

    def _top_blocks(self, path: Path, source: str) -> tuple[Block, ...] | None:
        if (cached := self.session.file_blocks(path)) is not None:
            return cached
        try:
            return balanced_blocks(source)
        except ValueError:
            return None


def _namespaces(module_blocks: Sequence[Block]) -> Mapping[str, _Namespace]:
    resources = [block for block in module_blocks if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS]
    declared = _declarations(filter(_is_namespace, resources))
    created = _declarations(filter(_creates_namespace, resources))
    return {name: owners[0] for name, owners in (created | declared).items() if len(owners) == 1}


def _declarations(owners: Iterable[Block]) -> dict[str, list[_Namespace]]:
    found: dict[str, list[_Namespace]] = {}
    for block in owners:
        name = _declared_name(block)
        if (
            name is None
            or block.attribute("for_each") is not None
            or _NAME_EXPRESSION.fullmatch(expression := name.value.strip()) is None
        ):
            continue
        address = ".".join(block.labels)
        count = _value(block, "count")
        index = "" if count is None else "[0]"
        field = "metadata[0].name" if _is_namespace(block) else "namespace"
        found.setdefault(expression, []).append(
            _Namespace(address, f"{address}{index}.{field}", count, _cluster(block))
        )
    return found


def _is_namespace(block: Block) -> bool:
    return block.labels[0] in _NAMESPACE_TYPES


def _creates_namespace(block: Block) -> bool:
    return block.labels[0] == "helm_release" and _value(block, "create_namespace") == "true"


def _declared_name(block: Block) -> Attribute | None:
    if not _is_namespace(block):
        return block.attribute("namespace")
    metadata = block.child("metadata")
    return None if metadata is None else metadata.attribute("name")


def _value(block: Block, name: str) -> str | None:
    attribute = block.attribute(name)
    return None if attribute is None else attribute.value.strip()


def _cluster(block: Block) -> str:
    return (_value(block, "provider") or "").partition(".")[2]


def _namespace_values(block: Block) -> Iterator[tuple[Attribute, str]]:
    for attribute in block.attributes:
        if attribute.name == "namespace":
            yield attribute, attribute.value.strip()
        elif attribute.name != "depends_on":
            for value in _object_namespaces(tokens(attribute.value)):
                yield attribute, value
    metadata = block.child("metadata")
    if metadata is not None and (attribute := metadata.attribute("namespace")) is not None:
        yield attribute, attribute.value.strip()


def _object_namespaces(parts: Sequence[str]) -> Iterator[str]:
    in_metadata: list[bool] = []
    for index, part in enumerate(parts):
        if part in {"{", "[", "("}:
            in_metadata.append(part == "{" and tuple(parts[max(index - 2, 0) : index]) in _METADATA)
        elif part in {"}", "]", ")"}:
            in_metadata.pop()
        elif part == "namespace" and in_metadata and in_metadata[-1]:
            match parts[index + 1 : index + 4]:
                case ("=" | ":", value, after) if _VALUE_END.match(after):
                    yield value
                case _:
                    pass
