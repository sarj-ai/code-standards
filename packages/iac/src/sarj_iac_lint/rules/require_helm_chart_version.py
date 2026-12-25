from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_token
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

    from sarj_iac_lint._hcl import Block


def _release(version: str = "") -> str:
    return (
        'resource "helm_release" "livekit" {\n'
        '  name       = "livekit-server"\n'
        '  repository = "https://helm.livekit.io"\n'
        '  chart      = "livekit-server"\n'
        f"{version}"
        "}\n"
    )


@final
class RequireHelmChartVersion(Rule):
    id = "require-helm-chart-version"
    code = "SARJ234"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="A helm_release that installs from a chart repository must pin the chart version.",
        rationale=(
            "Without `version`, the Helm provider installs the newest chart in the repository, so the next apply after "
            "an upstream release upgrades the workload without a reviewed change."
        ),
        remediation="Set `version` to the exact chart version the release was reviewed with.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only `helm_release` resources with a `repository` attribute or an `oci://` chart are checked; a local "
                "chart path or archive URL pins its own bytes, and an `oci://` chart that ends in a tag or digest names "
                "its version."
            ),
            (
                "A `repository` or `version` that is the literal `null` or an empty string counts as unset; any other "
                "expression counts as set, so a version range is accepted."
            ),
            (
                "Only a `chart` written as one string that starts with `oci://` is read, and its text after the last "
                "`/` decides whether it carries a tag or digest; a chart built by a variable, function or conditional "
                "is not checked."
            ),
        ),
        examples={
            "unpinned-chart": RuleExample(
                title="A release installs from a repository without a version",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _release()},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "pinned-chart": RuleExample(
                title="The release pins the chart version",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _release('  version    = "1.9.0"\n')},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "helm_release" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                "helm_release installs from a chart repository without a version; pin the reviewed chart version",
                severity=DefaultLevel.ERROR,
            )
            for block in top
            if (block.type, *block.labels[:1]) == ("resource", "helm_release") and _unpinned(block)
        ]


def _unpinned(block: Block) -> bool:
    repository = block.attribute("repository")
    chart = block.attribute("chart")
    version = block.attribute("version")
    return (
        (repository is not None and literal_token(repository.value) not in _UNSET)
        or (chart is not None and _untagged_registry_chart(literal_token(chart.value) or ""))
    ) and (version is None or literal_token(version.value) in _UNSET)


def _untagged_registry_chart(chart: str) -> bool:
    return chart.startswith('"oci://') and not {":", "@"} & set(chart.rpartition("/")[2])


_UNSET = frozenset({"null", '""'})
