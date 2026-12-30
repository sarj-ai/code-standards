from pathlib import Path
import re
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import blocks, literal_string, literal_token, object_members, tokens
from sarj_iac_lint.rule_base import ExampleOutcome
from sarj_iac_lint.rules.no_container_run_as_non_root_override import NoContainerRunAsNonRootOverride
from sarj_iac_lint.rules.require_kubernetes_image_digest import RequireKubernetesImageDigest
from sarj_iac_lint.rules.require_namespace_reference import RequireNamespaceReference


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block
    from sarj_iac_lint.rule_base import Rule


_RUNTIME_RULES = (
    "require-kubernetes-job-deadline",
    "require-explicit-service-account-token-mount",
    "require-namespace-pod-security-level",
)


def _example(rule: type[Rule], example_id: str, tmp_path: Path) -> tuple[Block, ...]:
    example = rule.public_examples()[example_id]
    assert set(example.files) == {"main.tf"}
    main = tmp_path / example.focus_path
    main.write_text(example.focus_source)

    findings = analyze((rule.id, *_RUNTIME_RULES), [main])

    expected = [rule.code] if example.outcome is ExampleOutcome.MATCH else []
    assert [hit.code for hit in findings] == expected
    return blocks(example.focus_source)


def _child(block: Block, kind: str) -> Block:
    [child] = [b for b in block.blocks if b.type == kind]
    return child


def _value(block: Block, name: str) -> str:
    [value] = [a.value for a in block.attributes if a.name == name]
    return value


def _pod_spec(spec: Block) -> Block:
    pod = _child(_child(spec, "template"), "spec")
    assert literal_token(_value(pod, "automount_service_account_token")) == "false"
    return pod


@pytest.mark.parametrize(
    ("example_id", "image_pattern"),
    [("job-image-by-tag", r"[^@]+:[^@]+"), ("job-image-by-digest", r"[^@]+:[^@]+@sha256:[0-9a-f]{64}")],
)
def test_job_limits_run_time_and_omits_credentials(example_id: str, image_pattern: str, tmp_path: Path) -> None:
    [job] = _example(RequireKubernetesImageDigest, example_id, tmp_path)
    assert job.labels[0] == "kubernetes_job_v1"
    spec = _child(job, "spec")
    assert re.fullmatch(r"[1-9][0-9]*", _value(spec, "active_deadline_seconds").strip())
    pod = _pod_spec(spec)
    assert literal_string(_value(pod, "restart_policy")) == "Never"
    container = _child(pod, "container")
    assert tokens(_value(container, "command")) == ("[", '"psql"', ",", '"--version"', "]")
    image = literal_string(_value(container, "image"))
    assert re.fullmatch(image_pattern, image or "")


@pytest.mark.parametrize(
    ("example_id", "container_settings"),
    [("container-drops-pod-setting", ()), ("container-repeats-pod-setting", ("true",))],
)
def test_non_root_deployment_omits_credentials(
    example_id: str, container_settings: tuple[str, ...], tmp_path: Path
) -> None:
    [deployment] = _example(NoContainerRunAsNonRootOverride, example_id, tmp_path)
    assert deployment.labels[0] == "kubernetes_deployment_v1"
    pod = _pod_spec(_child(deployment, "spec"))
    assert literal_token(_value(_child(pod, "security_context"), "run_as_non_root")) == "true"
    context = _child(_child(pod, "container"), "security_context")
    assert literal_token(_value(context, "allow_privilege_escalation")) == "false"
    settings = tuple(literal_token(a.value) for a in context.attributes if a.name == "run_as_non_root")
    assert settings == container_settings


@pytest.mark.parametrize(
    ("example_id", "expected_namespace"),
    [
        ("repeated-namespace-name", "local.app_namespace"),
        ("referenced-namespace", "kubernetes_namespace_v1.app.metadata[0].name"),
    ],
)
def test_namespace_enforces_restricted_pod_security(example_id: str, expected_namespace: str, tmp_path: Path) -> None:
    namespace, service = _example(RequireNamespaceReference, example_id, tmp_path)
    assert namespace.labels == ("kubernetes_namespace_v1", "app")
    labels = object_members(tokens(_value(_child(namespace, "metadata"), "labels")))
    assert labels
    assert labels["pod-security.kubernetes.io/enforce"] == ('"restricted"',)
    assert _value(_child(service, "metadata"), "namespace") == expected_namespace
