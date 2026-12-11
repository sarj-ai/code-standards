from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, object_members, tokens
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


if TYPE_CHECKING:
    from pathlib import Path

_RESTARTABLE = frozenset({"Deployment", "StatefulSet", "DaemonSet"})
_PATH = ("spec", "template", "metadata", "annotations")


def _manifest(annotations: str, computed: str = "") -> str:
    return (
        'resource "kubernetes_manifest" "app" {\n'
        "  manifest = {\n"
        '    apiVersion = "apps/v1"\n'
        '    kind       = "Deployment"\n'
        '    metadata   = { name = "app", namespace = "app" }\n'
        "    spec = {\n"
        "      template = {\n"
        f'        metadata = {{ labels = {{ app = "app" }}{annotations} }}\n'
        "      }\n"
        "    }\n"
        "  }\n"
        f"{computed}"
        "}\n"
    )


@final
class RequireComputedPodTemplateAnnotations(Rule):
    id = "require-computed-pod-template-annotations"
    code = "SARJ233"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary=(
            "A kubernetes_manifest workload that sets pod-template annotations must list them in computed_fields."
        ),
        rationale=(
            "`kubectl rollout restart` adds `kubectl.kubernetes.io/restartedAt` to the pod template. When the "
            "manifest sets pod-template annotations and `computed_fields` does not cover them, every later apply "
            'fails with "Provider produced inconsistent result after apply" until the annotation is removed by hand.'
        ),
        remediation=(
            'Add `computed_fields = ["metadata.annotations", "metadata.labels", '
            '"spec.template.metadata.annotations"]`; setting the field replaces the provider defaults, so keep them.'
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only a `manifest` written as an object literal with a literal `kind` of Deployment, StatefulSet or "
                "DaemonSet is checked; a manifest from a local, `yamldecode` or `each.value` is not resolved."
            ),
            "A `computed_fields` value that is not a list literal is accepted.",
        ),
        examples={
            "annotations-not-computed": RuleExample(
                title="A Deployment manifest sets pod-template annotations without computed_fields",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _manifest(', annotations = { "checksum/config" = "abc" }')},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "annotations-computed": RuleExample(
                title="computed_fields covers the pod-template annotations",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": _manifest(
                        ', annotations = { "checksum/config" = "abc" }',
                        '  computed_fields = ["metadata.annotations", "metadata.labels", '
                        '"spec.template.metadata.annotations"]\n',
                    )
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "kubernetes_manifest" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for block in top:
            manifest = (
                block.attribute("manifest")
                if (block.type, *block.labels[:1]) == ("resource", "kubernetes_manifest")
                else None
            )
            members = object_members(tokens(manifest.value)) if manifest is not None else None
            kind = literal_string(" ".join(members.get("kind", ()))) if members is not None else None
            if manifest is None or members is None or kind not in _RESTARTABLE or not _has_path(members):
                continue
            computed = block.attribute("computed_fields")
            if computed is not None and not _omits_annotations(computed.value):
                continue
            findings.append(
                Diagnostic(
                    path,
                    manifest.line,
                    manifest.col,
                    self.code,
                    f"{kind} sets pod-template annotations but computed_fields does not list "
                    "spec.template.metadata.annotations, so a kubectl rollout restart fails every apply",
                )
            )
        return findings


def _has_path(members: dict[str, tuple[str, ...]]) -> bool:
    current: dict[str, tuple[str, ...]] | None = members
    for key in _PATH:
        if current is None or key not in current:
            return False
        if key == _PATH[-1]:
            return True
        current = object_members(current[key])
    return False


def _omits_annotations(value: str) -> bool:
    parts = tokens(value)
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return False
    listed = {literal_string(part) for part in parts[1:-1] if part != ","}
    target = ".".join(_PATH)
    return not any(item is not None and (target == item or target.startswith(f"{item}.")) for item in listed)
