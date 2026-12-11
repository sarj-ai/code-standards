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
from sarj_iac_lint.rules._literal_policy import balanced_blocks


if TYPE_CHECKING:
    from pathlib import Path

_PROXY_TYPES = frozenset({"google_compute_target_https_proxy", "google_compute_region_target_https_proxy"})


@final
class RequireHttpsProxyTlsPolicy(Rule):
    id = "require-https-proxy-tls-policy"
    code = "SARJ242"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Attach an SSL policy with a modern minimum TLS version to every HTTPS load-balancer proxy.",
        rationale=(
            "An HTTPS proxy without ssl_policy uses the provider default policy, which still accepts TLS 1.0 and "
            "1.1 handshakes from clients."
        ),
        remediation=(
            'Declare a google_compute_ssl_policy with min_tls_version = "TLS_1_2" and set the proxy\'s '
            "ssl_policy to its id."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only the presence of ssl_policy is checked; the referenced policy's minimum TLS version is not resolved.",
            "Proxies created outside Terraform or through third-party modules are not seen.",
        ),
        examples={
            "default-policy": RuleExample(
                title="HTTPS proxy falls back to the default TLS policy",
                outcome=ExampleOutcome.MATCH,
                files={
                    "lb.tf": 'resource "google_compute_target_https_proxy" "api" {\n'
                    "  url_map = google_compute_url_map.api.id\n"
                    "}\n"
                },
                focus_path="lb.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-policy": RuleExample(
                title="HTTPS proxy uses an explicit TLS policy",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "lb.tf": 'resource "google_compute_target_https_proxy" "api" {\n'
                    "  url_map    = google_compute_url_map.api.id\n"
                    "  ssl_policy = google_compute_ssl_policy.modern.id\n"
                    "}\n"
                },
                focus_path="lb.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "target_https_proxy" not in source:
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
                f'{block.labels[0]} "{block.labels[-1]}" has no ssl_policy, so the default policy accepts TLS 1.0; '
                "attach an SSL policy with min_tls_version TLS_1_2",
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource"
            and block.labels[:1]
            and block.labels[0] in _PROXY_TYPES
            and block.attribute("ssl_policy") is None
        ]
