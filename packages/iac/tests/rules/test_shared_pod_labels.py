from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.shared_pod_labels import SharedPodLabels
from sarj_iac_lint.terraform import TerraformSession


_LABELS = '{ app = "api" }'
_MONITOR = """resource "kubernetes_manifest" "monitor" {
  manifest = {
    apiVersion = "monitoring.googleapis.com/v1"
    kind       = "KIND"
    metadata   = { name = "api", namespace = "voice" }
    spec = {
      selector  = { matchLabels = { "app" = "api" } }
      endpoints = [{ port = 9090 }]
    }
  }
}
"""


def _resource(kind: str, spec: str, *, namespace: str = '"voice"', extra: str = "") -> str:
    return (
        f'resource "{kind}" "x" {{\n{extra}  metadata {{\n    name      = "x"\n    namespace = {namespace}\n  }}\n'
        f"  spec {{\n{spec}  }}\n}}\n"
    )


def _workload(labels: str = _LABELS, *, namespace: str = '"voice"', extra: str = "") -> str:
    spec = f"    selector {{\n      match_labels = {labels}\n    }}\n"
    return _resource("kubernetes_deployment_v1", spec, namespace=namespace, extra=extra)


def _service(labels: str = _LABELS) -> str:
    return _resource("kubernetes_service_v1", f"    selector = {labels}\n")


def _policy(body: str) -> str:
    return _resource("kubernetes_network_policy_v1", body)


def _lines(source: str) -> list[int]:
    return [diagnostic.line for diagnostic in SharedPodLabels().check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(SharedPodLabels, analyze)


@pytest.mark.parametrize(
    "other",
    [
        _service(),
        _service('{\n      "app" = "api"\n    }'),
        _resource("kubernetes_pod_disruption_budget_v1", f"    selector {{\n      match_labels = {_LABELS}\n    }}\n"),
        _policy(f"    pod_selector {{\n      match_labels = {_LABELS}\n    }}\n"),
        _MONITOR.replace("KIND", "PodMonitoring"),
        _MONITOR.replace("KIND", "Service").replace('{ matchLabels = { "app" = "api" } }', '{ app = "api" }'),
        _MONITOR.replace("KIND", "NetworkPolicy").replace("selector  =", "podSelector ="),
    ],
    ids=["service", "quoted-key", "budget", "network-policy", "pod-monitor", "service-manifest", "policy-manifest"],
)
def test_a_second_selector_with_the_same_labels_is_reported(other: str) -> None:
    assert _lines(_workload() + other) == [8]


def test_other_selectors_are_not_reported(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("one-selector", _workload()),
        ("other-pods", _workload() + _service('{ app = "worker" }')),
        ("shared-local", _workload("local.api") + _service("local.api")),
        ("template", _workload('{ app = "${var.name}" }') + _service('{ app = "${var.name}" }')),
        ("variable", _workload("{ app = var.name }") + _service("{ app = var.name }")),
        ("all-pods", _workload("{}") + _service("{}")),
        ("other-namespace", _workload() + _workload(namespace='"staging"')),
        ("other-cluster", _workload() + _workload(extra="  provider = kubernetes.data\n")),
        ("monitor-of-services", _workload() + _MONITOR.replace("KIND", "ServiceMonitor")),
        ("volume-manifest", _workload() + _MONITOR.replace("KIND", "PersistentVolumeClaim")),
        (
            "volume-claim",
            _workload()
            + _resource(
                "kubernetes_persistent_volume_claim_v1", f"    selector {{\n      match_labels = {_LABELS}\n    }}\n"
            ),
        ),
        (
            "network-policy-peer",
            _workload()
            + _policy(
                '    pod_selector {}\n    ingress {\n      from {\n        pod_selector {\n          match_labels = { app = "api" }\n'
                "        }\n      }\n    }\n"
            ),
        ),
    ]:
        with subtests.test(case):
            assert _lines(source) == []


def test_each_file_of_a_module_reports_its_own_copy_once() -> None:
    sources = {
        Path("app/main.tf"): _workload() + _service() + _service(),
        Path("app/lb.tf"): _service(),
        Path("other/main.tf"): _service(),
    }
    rule = SharedPodLabels(session=TerraformSession(sources))

    assert {str(path): [found.line for found in rule.check(path, source)] for path, source in sources.items()} == {
        "app/main.tf": [8],
        "app/lb.tf": [7],
        "other/main.tf": [],
    }
