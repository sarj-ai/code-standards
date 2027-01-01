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
_GLOBAL = "google_compute"
_REGIONAL = "google_compute_region"


def _example(prefix: str, outcome: ExampleOutcome) -> str:
    proxy_region = "  region           = var.region\n" if prefix == _REGIONAL else ""
    proxy = (
        f'resource "{prefix}_target_https_proxy" "api" {{\n'
        '  name             = "api-proxy"\n'
        f"{proxy_region}"
        f"  url_map          = {prefix}_url_map.api.id\n"
        f"  ssl_certificates = [{prefix}_ssl_certificate.api.id]\n"
    )
    if outcome is ExampleOutcome.MATCH:
        return proxy + "}\n"
    policy_region = "  region          = var.region\n" if prefix == _REGIONAL else ""
    policy = (
        f'resource "{prefix}_ssl_policy" "modern" {{\n'
        '  name            = "api-tls"\n'
        f"{policy_region}"
        '  profile         = "MODERN"\n'
        '  min_tls_version = "TLS_1_2"\n'
        "}\n\n"
    )
    return policy + proxy + f"  ssl_policy       = {prefix}_ssl_policy.modern.id\n}}\n"


@final
class RequireHttpsProxyTlsPolicy(Rule):
    id = "require-https-proxy-tls-policy"
    code = "SARJ242"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Attach an SSL policy with a modern minimum TLS version to every HTTPS load-balancer proxy.",
        rationale=(
            "An HTTPS proxy without ssl_policy uses the provider default policy, which still accepts TLS 1.0 and "
            "1.1 handshakes from clients."
        ),
        remediation=(
            "For a global HTTPS proxy, use google_compute_ssl_policy. For a regional HTTPS proxy, use "
            "google_compute_region_ssl_policy in the same region as the proxy. "
            'Set min_tls_version = "TLS_1_2" on the policy and set the proxy\'s ssl_policy to the policy ID.'
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The rule checks only for the ssl_policy argument. It does not evaluate its value or verify the "
                "policy's scope, region or minimum TLS version."
            ),
            "Proxies created outside Terraform or through third-party modules are not seen.",
        ),
        examples={
            "default-policy": RuleExample(
                title="Global HTTPS proxy falls back to the default TLS policy",
                outcome=ExampleOutcome.MATCH,
                files={"lb.tf": _example(_GLOBAL, ExampleOutcome.MATCH)},
                focus_path="lb.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-policy": RuleExample(
                title="Attach a global SSL policy to the global HTTPS proxy",
                outcome=ExampleOutcome.NO_MATCH,
                files={"lb.tf": _example(_GLOBAL, ExampleOutcome.NO_MATCH)},
                focus_path="lb.tf",
                expected_count=0,
                public=True,
            ),
            "regional-default-policy": RuleExample(
                title="Regional HTTPS proxy falls back to the default TLS policy",
                scenario="regional",
                outcome=ExampleOutcome.MATCH,
                files={"lb.tf": _example(_REGIONAL, ExampleOutcome.MATCH)},
                focus_path="lb.tf",
                expected_count=1,
                public=True,
            ),
            "regional-explicit-policy": RuleExample(
                title="Attach an SSL policy in the same region as the HTTPS proxy",
                scenario="regional",
                outcome=ExampleOutcome.NO_MATCH,
                files={"lb.tf": _example(_REGIONAL, ExampleOutcome.NO_MATCH)},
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
                severity=DefaultLevel.ERROR,
            )
            for block in top
            if block.type == "resource"
            and block.labels[:1]
            and block.labels[0] in _PROXY_TYPES
            and block.attribute("ssl_policy") is None
        ]
