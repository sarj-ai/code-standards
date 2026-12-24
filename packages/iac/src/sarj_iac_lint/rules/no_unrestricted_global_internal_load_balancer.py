from ipaddress import ip_network
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import comma_parts, literal_string, object_members, strip_outer_parentheses, tokens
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
from sarj_iac_lint.terraform import terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_SERVICES = frozenset({"kubernetes_service", "kubernetes_service_v1"})
_GLOBAL_ACCESS = "networking.gke.io/internal-load-balancer-allow-global-access"
_GLOBAL_INTERNAL = (
    ("networking.gke.io/load-balancer-type", "cloud.google.com/load-balancer-type", "Internal"),
    (_GLOBAL_ACCESS, _GLOBAL_ACCESS, "true"),
)
_LEGACY_RANGES = "service.beta.kubernetes.io/load-balancer-source-ranges"


def _service(ranges: str) -> str:
    return (
        'resource "kubernetes_service_v1" "ingest" {\n'
        "  metadata {\n"
        '    name = "ingest"\n'
        "    annotations = {\n"
        '      "networking.gke.io/load-balancer-type"                         = "Internal"\n'
        '      "networking.gke.io/internal-load-balancer-allow-global-access" = "true"\n'
        "    }\n"
        "  }\n"
        "  spec {\n"
        '    type = "LoadBalancer"\n'
        f"{ranges}"
        "    port {\n      port = 3000\n    }\n"
        "  }\n"
        "}\n"
    )


@final
class NoUnrestrictedGlobalInternalLoadBalancer(Rule):
    id = "no-unrestricted-global-internal-load-balancer"
    code = "SARJ258"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A global-access internal LoadBalancer Service must restrict load_balancer_source_ranges.",
        rationale=(
            "When a Service has no source ranges, GKE creates the internal load balancer's firewall rule for "
            "`0.0.0.0/0` (and `::/0` for IPv6). With global access, any region of the VPC and of every peered "
            "or connected network can reach the port. Omitting `load_balancer_source_ranges` or setting it to "
            "`[]`, `null` or a zero-prefix network all produce this, and the provider stores an empty list "
            "without a plan diff."
        ),
        remediation="Set `load_balancer_source_ranges` to the CIDRs of the Service's callers.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only typed `kubernetes_service` and `kubernetes_service_v1` resources whose type and GKE "
                "annotations are literals are checked; `kubernetes_manifest`, YAML and Helm Services are not."
            ),
            "Range expressions other than literal lists and `null` are not resolved.",
            "A Service with the legacy source-range annotation is skipped when its spec has no ranges.",
        ),
        examples={
            "omitted-ranges": RuleExample(
                title="A global-access internal LoadBalancer omits its source ranges",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _service("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "caller-ranges": RuleExample(
                title="The Service admits only its callers' ranges",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _service("    load_balancer_source_ranges = var.ingest_source_cidrs\n")},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _GLOBAL_ACCESS not in source:
            return []
        try:
            blocks = terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                location.line,
                location.col,
                self.code,
                "Global-access internal LoadBalancer Service admits every source; set load_balancer_source_ranges "
                "to its callers' CIDRs",
                severity=DefaultLevel.WARNING,
            )
            for block in blocks
            if block.type == "resource" and block.labels[:1] and block.labels[0] in _SERVICES
            for location in _unrestricted(block)
        ]


def _unrestricted(block: Block) -> tuple[Block | Attribute, ...]:
    metadata, spec = block.child("metadata"), block.child("spec")
    annotations = metadata.attribute("annotations") if metadata is not None else None
    members = object_members(tokens(annotations.value)) if annotations is not None else None
    kind = spec.attribute("type") if spec is not None else None
    if (
        spec is None
        or kind is None
        or members is None
        or literal_string(kind.value) != "LoadBalancer"
        or any(
            literal_string(" ".join(members.get(key, members.get(deprecated, ())))) != value
            for key, deprecated, value in _GLOBAL_INTERNAL
        )
    ):
        return ()
    ranges = spec.attribute("load_balancer_source_ranges")
    parts = strip_outer_parentheses(tokens(ranges.value)) if ranges is not None else ()
    if ranges is None or parts in {("null",), ("[", "]")}:
        return () if _LEGACY_RANGES in members else (spec if ranges is None else ranges,)
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return ()
    return (ranges,) if any(_any_source(" ".join(item)) for item in comma_parts(parts[1:-1])) else ()


def _any_source(item: str) -> bool:
    cidr = literal_string(item)
    try:
        return cidr is not None and ip_network(cidr, strict=False).prefixlen == 0
    except ValueError:
        return False
