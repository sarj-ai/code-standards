from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.shared_pod_labels import SharedPodLabels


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


def test_a_repeated_selector_is_an_error() -> None:
    [found] = SharedPodLabels().check(Path("main.tf"), _workload() + _service())
    assert found.severity is DefaultLevel.ERROR


def test_manifest_metadata_references_can_hide_different_namespaces() -> None:
    monitor = _MONITOR.replace("KIND", "PodMonitoring").replace('{ name = "api", namespace = "voice" }', "local.blue")
    other = monitor.replace('"monitor"', '"other"').replace("local.blue", "local.green")
    assert _lines(monitor + other) == []


def test_dynamic_metadata_can_hide_different_namespaces() -> None:
    service = """resource "kubernetes_service_v1" "blue" {
  dynamic "metadata" {
    for_each = var.blue
    content {
      name      = "api"
      namespace = metadata.value
    }
  }
  spec {
    selector = { app = "api" }
  }
}
"""
    other = service.replace("blue", "green")
    assert _lines(service + other) == []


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
        ("dynamic-key", _workload('{ "${each.key}" = "api" }') + _service('{ "${each.key}" = "api" }')),
        (
            "mixed-values",
            _workload('{ app = "api", tier = var.tier }') + _service('{ app = "api", tier = local.tier }'),
        ),
        ("namespace-per-instance", _workload(namespace="each.key") + _workload(namespace="each.key")),
        ("match-expressions", _workload() + _workload().replace("    }\n", "      match_expressions {}\n    }\n", 1)),
        (
            "manifest-expressions",
            _workload()
            + _MONITOR.replace("KIND", "PodMonitoring").replace('"api" } }', '"api" }, matchExpressions = var.x }'),
        ),
        (
            "monitored-namespace",
            _workload() + _MONITOR.replace("KIND", "PodMonitor").replace("endpoints =", "namespaceSelector ="),
        ),
        ("namespace-per-count", _workload(namespace="var.n[count.index]") + _workload(namespace="var.n[count.index]")),
        ("manifest-namespace", _workload() + _MONITOR.replace("KIND", "PodMonitoring").replace('"voice"', '"staging"')),
        ("data-source", _workload() + _service().replace("resource", "data", 1)),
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


def test_every_workload_is_read(subtests: pytest.Subtests) -> None:
    for kind in [
        "daemonset",
        "daemon_set_v1",
        "deployment",
        "replication_controller",
        "replication_controller_v1",
        "stateful_set",
        "stateful_set_v1",
    ]:
        with subtests.test(kind=kind):
            assert _lines(_service() + _workload().replace("deployment_v1", kind)) == [7]


def test_every_manifest_kind_is_read(subtests: pytest.Subtests) -> None:
    for kind in [
        "DaemonSet",
        "Deployment",
        "PodDisruptionBudget",
        "PodMonitor",
        "ReplicaSet",
        "ReplicationController",
        "StatefulSet",
    ]:
        with subtests.test(kind=kind):
            assert _lines(_service() + _MONITOR.replace("KIND", kind)) == [7]


def _reported(folder: Path, files: dict[str, str]) -> list[tuple[str, ...]]:
    for name, text in files.items():
        (folder / name).write_text(text)
    return [(found.path.name, str(found.line)) for found in analyze([SharedPodLabels.id], sorted(folder.iterdir()))]


def test_each_file_of_a_module_reports_its_own_copy_once(tmp_path: Path) -> None:
    files = {"lb.tf": _service(), "main.tf": _workload() + _service() + _service()}

    assert _reported(tmp_path, files) == [("lb.tf", "7"), ("main.tf", "8")]


def test_an_override_of_the_same_resource_is_not_a_copy(tmp_path: Path) -> None:
    assert _reported(tmp_path, {"main.tf": _workload(), "override.tf": _workload()}) == []
