from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import template_expressions, tokens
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
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_ADDRESS_PARTS = 2
_NAMESPACE_TYPES = frozenset({"kubernetes_namespace", "kubernetes_namespace_v1"})
_NAME_EXPRESSION = re.compile(r'(?:local|var)\.[A-Za-z_][\w-]*|"[^"\\$%]+"')
_OBJECT_NAMESPACE = re.compile(
    r"(?<![\w.])metadata\s*[=:]\s*\{[^{}]*?(?<![\w.])namespace\s*[=:]\s*"
    r'(?P<value>(?:local|var)\.[A-Za-z_][\w-]*|"[^"\\$%]+")(?![\w.\[(])'
)


@dataclass(frozen=True, slots=True)
class _Namespace:
    address: str
    expression: str


@final
class RequireNamespaceReference(Rule):
    id = "require-namespace-reference"
    code = "SARJ257"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Reference the namespace resource a Kubernetes object lives in instead of repeating its name.",
        rationale=(
            "Terraform orders creates only through references and depends_on. A Kubernetes object whose namespace "
            "repeats the same local, variable or string that names a namespace resource in the module has no edge to "
            "that resource, so a fresh apply can create the object first and fail with namespace not found, and a "
            "renamed namespace leaves the object pointing at the old name."
        ),
        remediation=(
            "Set namespace to <namespace resource>.metadata[0].name, or add the namespace resource to depends_on "
            "when the object must keep a literal."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only namespace resources in the same module directory with a single instance (no count or for_each) "
                "and a metadata name that is one local, one variable or one plain string literal are matched."
            ),
            "A namespace value matches only when it is exactly the same expression; derived names are not resolved.",
            (
                "Ordering through other resources in the same module counts: a reference or depends_on chain that "
                "reaches the namespace resource suppresses the finding. Chains through data sources or module "
                "calls are not followed."
            ),
            (
                "Only a top-level namespace argument, a metadata block namespace and a metadata object namespace "
                "are read; role-binding subject namespaces and other nested references do not need the namespace "
                "to exist."
            ),
            "Data sources and module calls are not checked.",
        ),
        examples={
            "repeated-namespace-name": RuleExample(
                title="The service repeats the namespace local and has no edge to the namespace",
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
        top = self._top_blocks(path, source)
        if top is None:
            return []
        module_blocks = self.session.blocks(path) or top
        namespaces = _namespaces(module_blocks)
        if not namespaces:
            return []
        resources = _resources(module_blocks)
        findings: list[Diagnostic] = []
        for block in top:
            if block.type != "resource" or (bool(block.labels) and block.labels[0] in _NAMESPACE_TYPES):
                continue
            finding = _unordered_namespace(block, namespaces, resources)
            if finding is None:
                continue
            attribute, namespace = finding
            findings.append(
                Diagnostic(
                    path,
                    attribute.line,
                    attribute.col,
                    self.code,
                    f"namespace {namespace.expression} repeats the name of {namespace.address}, but this resource "
                    f"has no reference to it, so Terraform can create it before the namespace; use "
                    f"{namespace.address}.metadata[0].name",
                    severity=DefaultLevel.WARNING,
                )
            )
        return findings

    def _top_blocks(self, path: Path, source: str) -> tuple[Block, ...] | None:
        if (cached := self.session.file_blocks(path)) is not None:
            return cached
        try:
            return balanced_blocks(source)
        except ValueError:
            return None


def _namespaces(module_blocks: Sequence[Block]) -> Mapping[str, _Namespace]:
    found: dict[str, _Namespace] = {}
    ambiguous: set[str] = set()
    for block in module_blocks:
        if block.type != "resource" or len(block.labels) != _ADDRESS_PARTS or block.labels[0] not in _NAMESPACE_TYPES:
            continue
        if block.attribute("count", "for_each") is not None:
            continue
        metadata = block.child("metadata")
        name = None if metadata is None else metadata.attribute("name")
        if name is None or _NAME_EXPRESSION.fullmatch(expression := name.value.strip()) is None:
            continue
        if expression in found:
            ambiguous.add(expression)
        found[expression] = _Namespace(f"{block.labels[0]}.{block.labels[1]}", expression)
    return {expression: namespace for expression, namespace in found.items() if expression not in ambiguous}


def _resources(module_blocks: Sequence[Block]) -> Mapping[str, Block]:
    return {
        f"{block.labels[0]}.{block.labels[1]}": block
        for block in module_blocks
        if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS
    }


def _unordered_namespace(
    block: Block, namespaces: Mapping[str, _Namespace], resources: Mapping[str, Block]
) -> tuple[Attribute, _Namespace] | None:
    for attribute, expression in _namespace_values(block):
        namespace = namespaces.get(expression)
        if namespace is not None and namespace.address not in _ordered_after(block, resources):
            return attribute, namespace
    return None


def _ordered_after(block: Block, resources: Mapping[str, Block]) -> set[str]:
    reached: set[str] = set()
    pending = [block]
    while pending:
        for address in _referenced_resources(pending.pop(), resources):
            if address not in reached:
                reached.add(address)
                pending.append(resources[address])
    return reached


def _referenced_resources(block: Block, resources: Mapping[str, Block]) -> Iterator[str]:
    for token in set(_lexemes(block)):
        parts = token.split(".")
        if len(parts) >= _ADDRESS_PARTS:
            address = f"{parts[0]}.{parts[1].split('[', 1)[0]}"
            if address in resources:
                yield address


def _namespace_values(block: Block) -> Iterator[tuple[Attribute, str]]:
    for attribute in block.attributes:
        if attribute.name == "namespace":
            yield attribute, attribute.value.strip()
        elif attribute.name != "depends_on":
            for match in _OBJECT_NAMESPACE.finditer(attribute.value):
                yield attribute, match.group("value")
    metadata = block.child("metadata")
    if metadata is not None and (attribute := metadata.attribute("namespace")) is not None:
        yield attribute, attribute.value.strip()


def _lexemes(block: Block) -> Iterator[str]:
    for attribute in block.attributes:
        yield from _value_lexemes(attribute.value)
    for child in block.blocks:
        yield from _lexemes(child)


def _value_lexemes(value: str) -> Iterator[str]:
    yield from tokens(value)
    for expression in template_expressions(value):
        yield from _value_lexemes(expression)
