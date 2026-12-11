from itertools import product
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_container_run_as_non_root_override import NoContainerRunAsNonRootOverride


def _workload(
    pod: str = "run_as_non_root = true",
    container: str = "allow_privilege_escalation = false",
    resource: str = "kubernetes_deployment_v1",
    kind: str = "container",
) -> str:
    return (
        f'resource "{resource}" "app" {{\n'
        "  spec {\n    template {\n      spec {\n"
        f"        security_context {{\n          {pod}\n        }}\n"
        f"        {kind} {{\n"
        '          name = "app"\n'
        f"          security_context {{\n            {container}\n          }}\n"
        "        }\n      }\n    }\n  }\n}\n"
    )


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoContainerRunAsNonRootOverride().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoContainerRunAsNonRootOverride, analyze)


@pytest.mark.parametrize(
    ("resource", "kind"),
    list(
        product(
            ["kubernetes_deployment_v1", "kubernetes_stateful_set_v1", "kubernetes_deployment"],
            ["container", "init_container"],
        )
    ),
)
def test_reports_container_that_omits_the_pod_setting(resource: str, kind: str) -> None:
    assert _lines(_workload(resource=resource, kind=kind)) == [10]


def test_reports_cron_job_pod_spec() -> None:
    source = (
        'resource "kubernetes_cron_job_v1" "sweep" {\n'
        "  spec {\n    job_template {\n      spec {\n        template {\n          spec {\n"
        "            security_context { run_as_non_root = true }\n"
        '            container {\n              name = "sweep"\n'
        "              security_context { read_only_root_filesystem = true }\n"
        "            }\n          }\n        }\n      }\n    }\n  }\n}\n"
    )
    assert _lines(source) == [10]


@pytest.mark.parametrize(
    ("pod", "container"),
    [
        pytest.param("run_as_non_root = true", "run_as_non_root = true", id="container-repeats"),
        pytest.param("run_as_non_root = true", "run_as_non_root = false", id="explicit-override"),
        pytest.param("run_as_non_root = false", "allow_privilege_escalation = false", id="pod-allows-root"),
        pytest.param("run_as_non_root = var.non_root", "allow_privilege_escalation = false", id="pod-unresolved"),
        pytest.param("run_as_user = 1000", "allow_privilege_escalation = false", id="pod-unset"),
    ],
)
def test_accepts_consistent_or_unknown_settings(pod: str, container: str) -> None:
    assert _lines(_workload(pod, container)) == []


def test_accepts_container_without_security_context() -> None:
    source = _workload().replace(
        "          security_context {\n            allow_privilege_escalation = false\n          }\n", ""
    )
    assert _lines(source) == []


def test_ignores_other_files_and_resources() -> None:
    assert _lines(_workload(), "main.tfvars") == []
    assert _lines(_workload(resource="google_container_node_pool")) == []
    assert _lines(_workload()[:-3]) == []
