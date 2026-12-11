from __future__ import annotations

from typing import TYPE_CHECKING, final, override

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
from sarj_iac_lint.terraform import is_terraform, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute


_SCHEME_RESOURCES = frozenset({"google_compute_backend_service", "google_compute_global_forwarding_rule"})
_RESOURCE_LABEL_COUNT = 2


@final
class RequireLoadBalancingScheme(Rule):
    id = "require-load-balancing-scheme"
    code = "SARJ236"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Set load_balancing_scheme on global backend services and forwarding rules.",
        rationale=(
            "The Google provider changed the default load_balancing_scheme of google_compute_backend_service and "
            "google_compute_global_forwarding_rule from EXTERNAL (classic Application Load Balancer) to "
            "EXTERNAL_MANAGED in version 8. An unset scheme picks the load balancer generation from the provider "
            "pin, so a provider upgrade plans a load balancer migration that no source line asked for."
        ),
        remediation=(
            'Set load_balancing_scheme to the scheme the live load balancer uses (for example "EXTERNAL" or '
            '"EXTERNAL_MANAGED") before changing the provider major version.'
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks google_compute_backend_service and google_compute_global_forwarding_rule resources in native and JSON Terraform files.",
            "An explicit null counts as unset. Override files are skipped.",
        ),
        examples={
            "unset-scheme": RuleExample(
                title="The scheme follows the provider pin",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "google_compute_backend_service" "api" {\n'
                    '  name     = "api"\n'
                    '  protocol = "HTTPS"\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-scheme": RuleExample(
                title="The scheme is part of the source",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "google_compute_backend_service" "api" {\n'
                    '  name                  = "api"\n'
                    '  protocol              = "HTTPS"\n'
                    '  load_balancing_scheme = "EXTERNAL_MANAGED"\n'
                    "}\n"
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
        if not is_terraform(path) or is_terraform_override(path) or "google_compute_" not in source:
            return []
        try:
            blocks = terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f"{block.labels[0]}.{block.labels[1]} leaves load_balancing_scheme to the provider default, which "
                "changed from EXTERNAL to EXTERNAL_MANAGED in google provider 8. Set the scheme the live load balancer uses.",
                severity=DefaultLevel.WARNING,
            )
            for block in blocks
            if block.type == "resource"
            and len(block.labels) == _RESOURCE_LABEL_COUNT
            and block.labels[0] in _SCHEME_RESOURCES
            and _unset(block.attribute("load_balancing_scheme"))
        ]


def _unset(attribute: Attribute | None) -> bool:
    return attribute is None or attribute.value.strip() == "null"
