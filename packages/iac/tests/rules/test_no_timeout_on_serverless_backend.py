from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import document, literal_string, tokens
from sarj_iac_lint.rule_base import DefaultLevel, Rule
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules.no_timeout_on_serverless_backend import NoTimeoutOnServerlessBackend


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block


_MAIN = Path("main.tf")
_NEG = 'resource "google_compute_region_network_endpoint_group" "app" {\n  network_endpoint_type = "SERVERLESS"\n}\n'
_ADDRESS = "google_compute_region_network_endpoint_group.app"


@pytest.fixture
def timeout_rule() -> Rule:
    return NoTimeoutOnServerlessBackend()


def _service(timeout: str = "600", group: str = f"{_ADDRESS}.id", kind: str = "google_compute_backend_service") -> str:
    return f'resource "{kind}" "web" {{\n  timeout_sec = {timeout}\n  backend {{ group = {group} }}\n}}\n'


def test_documented_examples() -> None:
    verify_native_rule(NoTimeoutOnServerlessBackend, analyze)


def test_public_examples_only_differ_by_the_reported_timeout(tmp_path: Path) -> None:
    examples = NoTimeoutOnServerlessBackend.public_examples()
    assert set(examples) == {"custom-timeout", "serverless-timeout"}
    assert all(set(example.files) == {"main.tf"} for example in examples.values())
    rejected = examples["custom-timeout"].focus_source
    accepted = examples["serverless-timeout"].focus_source
    main = tmp_path / "main.tf"
    main.write_text(rejected)
    (finding,) = analyze(list(REGISTRY), [main])
    assert (finding.code, finding.severity) == ("SARJ290", DefaultLevel.ERROR)
    lines = rejected.splitlines()
    timeout = lines.pop(finding.line - 1)
    assert timeout.split() == ["timeout_sec", "=", "600"]
    assert lines == accepted.splitlines()

    main.write_text(accepted)
    assert analyze(list(REGISTRY), [main]) == []


def _assert_named_resource(block: Block, kind: str, **settings: str) -> None:
    assert (block.type, block.labels[0]) == ("resource", kind)
    attributes = {a.name: a.value for a in block.attributes}
    assert len(attributes) == len(block.attributes)
    name = attributes.pop("name", "")
    assert (literal_string(name) or "").strip()
    assert {k: tokens(v) for k, v in attributes.items()} == {k: tokens(v) for k, v in settings.items()}


def _child_value(block: Block, kind: str, field: str) -> str:
    [child] = block.blocks
    assert (child.type, child.labels, child.blocks) == (kind, (), ())
    [attribute] = child.attributes
    assert attribute.name == field
    return attribute.value


def test_public_example_connects_the_backend_to_one_cloud_run_group() -> None:
    example = NoTimeoutOnServerlessBackend.public_examples()["serverless-timeout"]
    root = document(example.focus_source)
    assert not root.attributes
    group, service = root.blocks
    _assert_named_resource(
        group, "google_compute_region_network_endpoint_group", network_endpoint_type='"SERVERLESS"', region="var.region"
    )
    _assert_named_resource(
        service, "google_compute_backend_service", protocol='"HTTP"', load_balancing_scheme='"EXTERNAL_MANAGED"'
    )
    assert (literal_string(_child_value(group, "cloud_run", "service")) or "").strip()
    reference = _child_value(service, "backend", "group")
    assert tokens(reference) == tokens(".".join((*group.labels, "id")))


@pytest.mark.parametrize(
    "suffix",
    [".id", ".self_link", "[0].id", "[each.key].id", "[count.index].self_link", '["us-east1"].id'],
)
def test_reports_direct_and_indexed_references(timeout_rule: Rule, suffix: str) -> None:
    source = _NEG + _service("600 # budget", f"({_ADDRESS}{suffix})")
    (finding,) = timeout_rule.check(_MAIN, source)
    assert (finding.line, finding.col, finding.code) == (5, 3, "SARJ290")
    assert finding.severity is DefaultLevel.ERROR
    assert "timeout_sec" in finding.message


def test_reports_only_once_for_multiple_groups(timeout_rule: Rule) -> None:
    both = _NEG + _NEG.replace('"app"', '"other"')
    service = _service().replace(
        "  backend", "  backend { group = google_compute_region_network_endpoint_group.other.id }\n  backend"
    )
    assert len(timeout_rule.check(_MAIN, both + service)) == 1


def test_counted_group_without_an_unindexed_reference(timeout_rule: Rule) -> None:
    counted = _NEG.replace("  network", "  count = var.enabled ? 1 : 0\n  network")
    source = counted + _service("600 # includes response time", f"{_ADDRESS}[0].id")
    assert [item.line for item in timeout_rule.check(_MAIN, source)] == [6]


def test_regional_service_resolves_only_same_module(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(_service('"90"', kind="google_compute_region_backend_service"))
    other = tmp_path / "other"
    other.mkdir()
    group = other / "group.tf"
    group.write_text(_NEG)
    rules = [NoTimeoutOnServerlessBackend.id]
    assert analyze(rules, [main, group]) == []
    group = group.rename(tmp_path / "group.tf")
    assert [item.line for item in analyze(rules, [main, group])] == [2]


def test_suppression_and_overrides(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    group = tmp_path / "group.tf"
    group.write_text(_NEG)
    rules = [NoTimeoutOnServerlessBackend.id]
    main.write_text(_service("90 # sarj-noqa: SARJ290 -- migrated separately"))
    assert analyze(rules, [main, group]) == []
    main.write_text(_service())
    override = tmp_path / "backend_override.tf"
    override.write_text("")
    assert analyze(rules, [main, group, override]) == []


def test_terraform_json(timeout_rule: Rule) -> None:
    source = """{
      "resource": {
        "google_compute_region_network_endpoint_group": {"app": {"network_endpoint_type": "SERVERLESS"}},
        "google_compute_backend_service": {"web": {
          "timeout_sec": 60,
          "backend": [{"group": "${google_compute_region_network_endpoint_group.app.id}"}]
        }}
      }
    }"""
    assert [item.line for item in timeout_rule.check(Path("main.tf.json"), source)] == [5]


def test_leaves_defaults_and_expressions_alone(timeout_rule: Rule, subtests: pytest.Subtests) -> None:
    for value in ["30", "(30)", '"30"', "30 # default", "null", "0", "var.timeout", "30 + 5", "var.fast ? 30 : 60"]:
        with subtests.test(value=value):
            assert timeout_rule.check(_MAIN, _NEG + _service(value)) == []


def test_requires_a_direct_reference_to_the_serverless_group(timeout_rule: Rule, subtests: pytest.Subtests) -> None:
    for group in [
        "var.group",
        "google_compute_instance_group.app.self_link",
        "google_compute_region_network_endpoint_group.other.id",
        f"data.{_ADDRESS}.id",
        f"{_ADDRESS}.name",
        f"var.enabled ? {_ADDRESS}.id : var.group",
        f'"{_ADDRESS}.id"',
        f"lookup(local.groups, {_ADDRESS}.id)",
    ]:
        with subtests.test(group=group):
            assert timeout_rule.check(_MAIN, _NEG + _service(group=group)) == []


def test_near_misses(timeout_rule: Rule, subtests: pytest.Subtests) -> None:
    for reason, source in [
        ("nonserverless", _NEG.replace("SERVERLESS", "PRIVATE_SERVICE_CONNECT") + _service()),
        ("unknown-type", _NEG.replace('"SERVERLESS"', "var.type") + _service()),
        ("data-source", _NEG.replace("resource", "data") + _service()),
        ("health-check", _NEG + _service(kind="google_compute_health_check")),
        ("dynamic-backend", _NEG + _service().replace("backend {", 'dynamic "backend" {')),
        ("unbalanced", _NEG + _service()[:-2]),
    ]:
        with subtests.test(reason=reason):
            assert timeout_rule.check(_MAIN, source) == []
