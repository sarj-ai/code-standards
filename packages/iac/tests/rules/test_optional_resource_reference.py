from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.optional_resource_reference import OptionalResourceReference


_BUCKET = 'resource "google_storage_bucket" "logs" {\n  count = var.enabled ? 1 : 0\n}\n'


def _messages(tmp_path: Path, resource: str, value: str) -> list[str]:
    (tmp_path / "main.tf").write_text(resource)
    (tmp_path / "outputs.tf").write_text(f'output "bucket" {{\n  value = {value}\n}}\n')
    return [diagnostic.message for diagnostic in analyze([OptionalResourceReference.id], sorted(tmp_path.iterdir()))]


def test_documented_examples() -> None:
    verify_native_rule(OptionalResourceReference, analyze)


@pytest.mark.parametrize(
    "value",
    [
        "try(google_storage_bucket.logs[0].name, null)",
        "{ bucket = try(google_storage_bucket.logs[0].name, null) }",
    ],
    ids=["try", "try-in-object"],
)
def test_reports_index_reads_of_an_optional_resource(tmp_path: Path, value: str) -> None:
    messages = _messages(tmp_path, _BUCKET, value)

    assert [message.rsplit(" ", 1)[1] for message in messages] == ["one(google_storage_bucket.logs[*].name)"]


def test_reports_an_optional_module(tmp_path: Path) -> None:
    module = 'module "release" {\n  source = "./release"\n  count  = length(var.apps) == 0 ? 0 : 1\n}\n'

    assert len(_messages(tmp_path, module, "try(module.release[0].configuration, null)")) == 1


@pytest.mark.parametrize(
    "value",
    [
        'try(google_storage_bucket.logs[0].name, "")',
        "try(google_storage_bucket.logs[0].name, var.bucket, null)",
        "try(google_storage_bucket.logs[0].website[0].main_page_suffix, null)",
        "try(google_storage_bucket.logs[0].output.name, null)",
        "var.enabled ? google_storage_bucket.logs[0].name : null",
        "google_storage_bucket.logs[0].name",
        "one(google_storage_bucket.logs[*].name)",
    ],
    ids=["fallback-text", "two-fallbacks", "nested-index", "nested-attribute", "conditional", "required", "one"],
)
def test_keeps_reads_that_one_does_not_replace(tmp_path: Path, value: str) -> None:
    assert _messages(tmp_path, _BUCKET, value) == []


@pytest.mark.parametrize("count", ["  count = 3\n", "  count = var.replicas\n", "  for_each = var.names\n", ""])
def test_keeps_resources_that_can_have_other_instances(tmp_path: Path, count: str) -> None:
    resource = f'resource "google_storage_bucket" "logs" {{\n{count}}}\n'

    assert _messages(tmp_path, resource, "try(google_storage_bucket.logs[0].name, null)") == []


def test_keeps_directories_whose_override_can_change_the_count(tmp_path: Path) -> None:
    (tmp_path / "main_override.tf").write_text('resource "google_storage_bucket" "logs" {\n  count = 3\n}\n')

    assert _messages(tmp_path, _BUCKET, "try(google_storage_bucket.logs[0].name, null)") == []
