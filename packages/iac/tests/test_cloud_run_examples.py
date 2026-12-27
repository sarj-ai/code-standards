from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import blocks, comma_parts, tokens
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules._env_maps import env_loops, env_map_members
from sarj_iac_lint.rules._literal_policy import local_collections
from sarj_iac_lint.rules.env_values_as_map import EnvValuesAsMap
from sarj_iac_lint.rules.no_ignored_cloud_run_revision import NoIgnoredCloudRunRevision
from sarj_iac_lint.rules.no_plaintext_secret_env import NoPlaintextSecretEnv
from sarj_iac_lint.rules.no_reserved_serverless_env_name import NoReservedServerlessEnvName


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block
    from sarj_iac_lint.rule_base import Rule


def _service_example(rule: type[Rule], example_id: str, tmp_path: Path) -> Block:
    example = rule.public_examples()[example_id]
    assert set(example.files) == {"main.tf"}
    main = tmp_path / example.focus_path
    main.write_text(example.focus_source)

    findings = analyze(list(REGISTRY), [main])

    assert [hit.code for hit in findings] == [rule.code] * example.expected_count
    [service] = [b for b in blocks(example.focus_source) if b.type == "resource"]
    assert service.labels[0] == "google_cloud_run_v2_service"
    return service


def _value(block: Block, name: str) -> str:
    [value] = [a.value for a in block.attributes if a.name == name]
    return value


@pytest.mark.parametrize(
    ("rule", "example_id"),
    [
        (NoIgnoredCloudRunRevision, "ignored-revision"),
        (NoIgnoredCloudRunRevision, "generated-revision"),
        (NoReservedServerlessEnvName, "reserved-port"),
        (NoReservedServerlessEnvName, "application-setting"),
        (NoReservedServerlessEnvName, "reserved-port-in-map"),
        (NoReservedServerlessEnvName, "application-settings-in-map"),
        (NoPlaintextSecretEnv, "plain-api-key"),
        (NoPlaintextSecretEnv, "secret-reference"),
        (NoPlaintextSecretEnv, "plain-api-key-in-map"),
        (NoPlaintextSecretEnv, "secret-references-in-map"),
        (NoPlaintextSecretEnv, "metadata-does-not-exempt-secret"),
        (NoPlaintextSecretEnv, "public-metadata-composition"),
        (EnvValuesAsMap, "five-env-blocks"),
        (EnvValuesAsMap, "one-env-block"),
    ],
)
def test_service_examples_state_request_settings(rule: type[Rule], example_id: str, tmp_path: Path) -> None:
    service = _service_example(rule, example_id, tmp_path)
    assert (service.child("lifecycle") is not None) == (rule is NoIgnoredCloudRunRevision)
    assert _value(service, "name") == '"api"'
    assert _value(service, "location") == "var.region"
    [template] = [b for b in service.blocks if b.type == "template"]
    assert _value(template, "max_instance_request_concurrency") == "var.concurrency"
    assert _value(template, "timeout") == "var.timeout"
    [container] = [b for b in template.blocks if b.type == "containers"]
    assert _value(container, "image") == "var.image"


def test_generated_revision_ignores_only_deploy_owned_fields() -> None:
    example = NoIgnoredCloudRunRevision.public_examples()["generated-revision"]
    [service] = blocks(example.focus_source)
    [lifecycle] = [b for b in service.blocks if b.type == "lifecycle"]

    ignored = tokens(_value(lifecycle, "ignore_changes"))

    assert set(comma_parts(ignored[1:-1])) == {tokens("template[0].containers[0].image"), ("traffic",)}


def test_application_settings_use_each_map_key_and_value() -> None:
    example = NoReservedServerlessEnvName.public_examples()["application-settings-in-map"]
    top = blocks(example.focus_source)
    [service] = [b for b in top if b.type == "resource"]
    [loop] = env_loops(service)

    settings = env_map_members(tokens(loop.entries.value), local_collections(top))

    assert {setting.name for setting in settings} == {"LOG_LEVEL", "APP_PORT"}
    assert _value(loop.content, "value") == f"{loop.item}.value"
