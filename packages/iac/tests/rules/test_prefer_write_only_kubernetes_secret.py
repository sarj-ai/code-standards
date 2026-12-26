from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, Rule
from sarj_iac_lint.rules.prefer_write_only_kubernetes_secret import PreferWriteOnlyKubernetesSecret


_MAIN = Path("main.tf")


@pytest.fixture
def kubernetes_secret_rule() -> Rule:
    return PreferWriteOnlyKubernetesSecret()


def _secret(arguments: str, kind: str = "kubernetes_secret_v1") -> str:
    return f'resource "{kind}" "app" {{\n  {arguments}\n}}\n'


def test_documented_examples() -> None:
    verify_native_rule(PreferWriteOnlyKubernetesSecret, analyze)


@pytest.mark.parametrize(
    ("kind", "argument"),
    [
        ("kubernetes_secret", "data"),
        ("kubernetes_secret", "binary_data"),
        ("kubernetes_secret_v1", "data"),
        ("kubernetes_secret_v1", "binary_data"),
    ],
)
def test_warns_at_the_argument_and_names_its_replacement(
    kubernetes_secret_rule: Rule, kind: str, argument: str
) -> None:
    (finding,) = kubernetes_secret_rule.check(_MAIN, _secret(f"{argument} = {{ TOKEN = var.token }}", kind))
    assert (finding.line, finding.col, finding.code) == (2, 3, "SARJ284")
    assert finding.severity is DefaultLevel.WARNING
    assert finding.message == (
        f"{argument} saves the Secret's values in Terraform state; write them with {argument}_wo and "
        f"{argument}_wo_revision from an ephemeral source. The old values stay in state, so replace them in the same change"
    )


def test_warns_whatever_the_expression_is(kubernetes_secret_rule: Rule, subtests: pytest.Subtests) -> None:
    for expression in [
        "local.values",
        "sensitive({ TOKEN = var.token })",
        "{ for name, value in var.values : name => value }",
        "merge({}, var.values)",
        '{ "config.yaml" = yamlencode({ password = var.password }) }',
    ]:
        with subtests.test(expression=expression):
            source = _secret(f"data = {expression}")
            assert [item.line for item in kubernetes_secret_rule.check(_MAIN, source)] == [2]


def test_reports_both_arguments_and_ignored_changes(kubernetes_secret_rule: Rule) -> None:
    source = _secret(
        "data = { A = var.a }\n  binary_data = { B = var.b }\n  lifecycle {\n    ignore_changes = [data]\n  }"
    )
    assert [item.line for item in kubernetes_secret_rule.check(_MAIN, source)] == [2, 3]


def test_accepts_secrets_without_stored_values(kubernetes_secret_rule: Rule, subtests: pytest.Subtests) -> None:
    for source in [
        _secret('type = "kubernetes.io/service-account-token"'),
        _secret("data_wo = { TOKEN = var.token }\n  data_wo_revision = 1"),
        _secret("binary_data_wo = { TOKEN = var.token }\n  binary_data_wo_revision = 1"),
        _secret("data = null"),
        _secret("data = {}"),
        _secret("# data = { TOKEN = var.token }"),
        _secret('metadata {\n    annotations = { data = "none" }\n  }'),
        _secret("data = { TOKEN = var.token }", "kubernetes_config_map_v1"),
        _secret("data = { TOKEN = var.token }").replace("resource", "data"),
        _secret("data = { TOKEN = var.token"),
        'resource "kubernetes_secret_v1" { data = { TOKEN = var.token } }',
        f"locals {{\n  example = <<EOT\n{_secret('data = { TOKEN = var.token }')}EOT\n}}\n",
    ]:
        with subtests.test(source=source):
            assert kubernetes_secret_rule.check(_MAIN, source) == []
    assert kubernetes_secret_rule.check(Path("main.tfvars"), _secret("data = { TOKEN = var.token }")) == []


def test_reads_terraform_json(kubernetes_secret_rule: Rule) -> None:
    source = """{
  "resource": {"kubernetes_secret_v1": {
    "stored": {"data": {"TOKEN": "${var.token}"}},
    "written": {"data_wo": {"TOKEN": "${var.token}"}, "data_wo_revision": 1},
    "absent": {"data": null}
  }}
}
"""
    assert [item.line for item in kubernetes_secret_rule.check(Path("main.tf.json"), source)] == [3]


def test_suppression_names_the_rule(tmp_path: Path) -> None:
    main = tmp_path / _MAIN
    main.write_text(
        _secret("data = var.first # sarj-noqa: SARJ284 -- public test key")
        + _secret("data = var.second # sarj-noqa: SARJ246 -- unrelated").replace("app", "other")
    )
    assert [item.line for item in analyze([PreferWriteOnlyKubernetesSecret.id], [main])] == [5]
