import json
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_unrestricted_global_internal_load_balancer import NoUnrestrictedGlobalInternalLoadBalancer


_INTERNAL = '"networking.gke.io/load-balancer-type" = "Internal"'
_GLOBAL = '"networking.gke.io/internal-load-balancer-allow-global-access" = "true"'
_DEPRECATED_INTERNAL = '"cloud.google.com/load-balancer-type" = "Internal"'


def _service(
    ranges: str = "",
    *,
    annotations: tuple[str, ...] = (_INTERNAL, _GLOBAL),
    kind: str = '"LoadBalancer"',
    resource: str = "kubernetes_service_v1",
) -> str:
    lines = "\n".join(f"      {annotation}" for annotation in annotations)
    return (
        f'resource "{resource}" "signal_ilb" {{\n'
        "  metadata {\n"
        '    name = "signal"\n'
        f"    annotations = {{\n{lines}\n    }}\n"
        "  }\n"
        "  spec {\n"
        f"    type = {kind}\n"
        f"{ranges}"
        "    port {\n      port = 7880\n    }\n"
        "  }\n"
        "}\n"
    )


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoUnrestrictedGlobalInternalLoadBalancer().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoUnrestrictedGlobalInternalLoadBalancer, analyze)


@pytest.mark.parametrize("resource", ["kubernetes_service_v1", "kubernetes_service"])
def test_reports_omitted_ranges_at_the_spec(resource: str) -> None:
    assert _lines(_service(resource=resource)) == [9]


def test_reports_the_deprecated_internal_type_annotation() -> None:
    assert _lines(_service(annotations=(_DEPRECATED_INTERNAL, _GLOBAL))) == [9]


@pytest.mark.parametrize(
    "ranges",
    [
        "[]",
        "null",
        "( [ ] )",
        '["0.0.0.0/0"]',
        '["::/0"]',
        '["0:0:0:0:0:0:0:0/0"]',
        '["10.2.0.0/0"]',
        '["10.2.0.0/24", "::/0"]',
        '[\n      "10.2.0.0/24", # services\n      "0.0.0.0/0",\n    ]',
    ],
)
def test_reports_unrestricted_ranges_at_the_attribute(ranges: str) -> None:
    assert _lines(_service(f"    load_balancer_source_ranges = {ranges}\n")) == [11]


@pytest.mark.parametrize(
    "ranges",
    [
        "var.source_cidrs",
        "sort(tolist(var.source_cidrs))",
        "[var.services_subnet_cidr]",
        '["10.2.0.0/24"]',
        '["10.2.0.0/24", "fd00:10::/64"]',
        '["not-a-cidr"]',
        "local.enabled ? [] : var.source_cidrs",
    ],
)
def test_accepts_restricted_or_unresolved_ranges(ranges: str) -> None:
    assert _lines(_service(f"    load_balancer_source_ranges = {ranges}\n")) == []


_GLOBAL_OFF = '"networking.gke.io/internal-load-balancer-allow-global-access" = "false"'
_GLOBAL_VAR = '"networking.gke.io/internal-load-balancer-allow-global-access" = var.global'
_LEGACY = '"service.beta.kubernetes.io/load-balancer-source-ranges" = "10.0.0.0/8"'


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_service(annotations=(_INTERNAL,)), id="regional-internal"),
        pytest.param(_service(annotations=(_GLOBAL,)), id="global-without-internal-type"),
        pytest.param(
            _service(annotations=(_INTERNAL.replace("Internal", "External"), _DEPRECATED_INTERNAL, _GLOBAL)),
            id="current-type-overrides-deprecated-type",
        ),
        pytest.param(_service(annotations=(_INTERNAL, _GLOBAL_OFF)), id="global-access-false"),
        pytest.param(_service(annotations=(_INTERNAL, _GLOBAL_VAR)), id="global-access-unresolved"),
        pytest.param(_service(annotations=(_INTERNAL, _GLOBAL, _LEGACY)), id="legacy-annotation-ranges"),
        pytest.param(_service(kind='"ClusterIP"'), id="cluster-ip"),
        pytest.param(_service(kind="var.service_type"), id="unresolved-type"),
        pytest.param(_service(resource="kubernetes_manifest"), id="manifest-resource"),
        pytest.param(
            _service().replace("  spec {", '  dynamic "spec" {').replace('    type = "LoadBalancer"', "    content {}"),
            id="dynamic-spec",
        ),
        pytest.param(f"# {_GLOBAL}\n" + _service(annotations=()), id="commented-annotation"),
        pytest.param(_service()[:-2], id="malformed"),
    ],
)
def test_ignores_services_outside_the_boundary(source: str) -> None:
    assert _lines(source) == []


def test_legacy_annotation_does_not_hide_a_zero_prefix_spec_range() -> None:
    legacy = '"service.beta.kubernetes.io/load-balancer-source-ranges" = "10.0.0.0/8"'
    source = _service('    load_balancer_source_ranges = ["0.0.0.0/0"]\n', annotations=(_INTERNAL, _GLOBAL, legacy))
    assert _lines(source) == [12]


@pytest.mark.parametrize(("ranges", "expected"), [([], 1), (["::/0"], 1), (["10.2.0.0/24"], 0)])
def test_checks_json_projection(ranges: list[str], expected: int) -> None:
    annotations = {
        "networking.gke.io/load-balancer-type": "Internal",
        "networking.gke.io/internal-load-balancer-allow-global-access": "true",
    }
    service = {
        "metadata": [{"name": "signal", "annotations": annotations}],
        "spec": [{"type": "LoadBalancer", "load_balancer_source_ranges": ranges}],
    }
    source = json.dumps({"resource": {"kubernetes_service_v1": {"signal_ilb": service}}}, indent=2)
    assert len(_lines(source, "main.tf.json")) == expected
