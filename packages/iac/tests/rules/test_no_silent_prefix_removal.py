from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_silent_prefix_removal import NoSilentPrefixRemoval


def _lines(tmp_path: Path, expression: str) -> list[int]:
    path = tmp_path / "main.tf"
    path.write_text(f"locals {{\n  value = {expression}\n}}\n")
    return [diagnostic.line for diagnostic in analyze([NoSilentPrefixRemoval.id], [path])]


def test_documented_examples() -> None:
    verify_native_rule(NoSilentPrefixRemoval, analyze)


@pytest.mark.parametrize(
    "expression",
    [
        'trimprefix(var.url, "https://")',
        'replace(local.release.bundle.uri, "gs://bucket", "/assets")',
        'replace(var.urls["a"], "http://", "")',
        'trimsuffix(trimprefix(var.url, "https://"), "/")',
        'trimprefix(one(module.logs[*].url), "https://${var.domain}/")',
        'trimprefix(one(module.logs[*].dataset), "projects/p/datasets/")',
        'trimprefix(\n    var.url, # the public address\n    "https://",\n  )',
        'trimprefix(module.logs["a"].dataset, "projects/p/datasets/")',
        'startswith(var.other, "https://") ? trimprefix(var.url, "https://") : var.url',
        'startswith(var.url, "http://") ? trimprefix(var.url, "https://") : var.url',
    ],
)
def test_reports_a_prefix_that_may_be_missing(tmp_path: Path, expression: str) -> None:
    assert _lines(tmp_path, expression) == [2]


@pytest.mark.parametrize(
    "expression",
    [
        'replace(var.name, "_", "-")',
        'replace(var.path, "/", "-")',
        'replace(var.url, "://", "-")',
        'replace(var.url, "http://", "https://")',
        'replace(local.document, "https://old.example.com", "https://new.example.com")',
        'replace(file("a.yaml"), "https://example.invalid", "")',
        'replace(provider_issuer.this.url, "https://", "")',
        'replace(module.logs.dataset, "projects/p/", "")',
        'trimprefix(trimprefix(var.url, "https://"), "http://")',
        'trimprefix(module.api.path, "/")',
        'replace(var.own ? provider_issuer.this[0].url : var.url, "https://", "")',
        '"${trimprefix(var.url, "https://")}."',
        'replace(var.host, ".", "https://")',
        'replace(var.url, "/^https:\\\\/\\\\//", "")',
        'trimprefix(var.secret_id, "langfuse-")',
        'trimprefix(var.dataset, "projects/p/datasets/")',
        'trimprefix(module.account.member, "serviceAccount:")',
        'trimsuffix(module.logs.url, "/")',
        "trimprefix(module.logs.dataset, var.prefix)",
        'startswith(var.url, "https://") ? trimprefix(var.url, "https://") : var.url',
        'regex("^https://(.+)$", var.url)[0]',
        '"replace(var.url, https://, )"',
        'var.url # replace(var.url, "https://", "")',
    ],
)
def test_allows_other_cuts(tmp_path: Path, expression: str) -> None:
    assert not _lines(tmp_path, expression)


def test_terraform_json_is_not_read(tmp_path: Path) -> None:
    path = tmp_path / "main.tf.json"
    path.write_text('{"locals": {"host": "${replace(var.url, \\"https://\\", \\"\\")}"}}')

    assert not analyze([NoSilentPrefixRemoval.id], [path])
