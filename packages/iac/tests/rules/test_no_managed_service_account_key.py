from __future__ import annotations

from pathlib import Path

import pytest

from sarj_iac_lint.rules.no_managed_service_account_key import NoManagedServiceAccountKey


@pytest.mark.parametrize(
    ("source", "count"),
    [
        ('resource "google_service_account_key" "app" {}', 1),
        ('data "google_service_account_key" "app" {}', 0),
        ('resource "google_service_account" "app" {}', 0),
        ('# resource "google_service_account_key" "app" {}', 0),
        ('locals { text = "resource \\"google_service_account_key\\" \\"app\\" {}" }', 0),
        ('resource "google_service_account_key" "app" {', 0),
    ],
)
def test_managed_keys(source: str, count: int) -> None:
    assert len(NoManagedServiceAccountKey().check(Path("main.tf"), source)) == count


@pytest.mark.parametrize("label", [r"\u0067oogle_service_account_key", r"\U00000067oogle_service_account_key"])
def test_escaped_resource_type_keeps_security_semantics(label: str) -> None:
    source = f'resource "{label}" "app" {{}}'
    assert len(NoManagedServiceAccountKey().check(Path("main.tf"), source)) == 1


@pytest.mark.parametrize(
    ("path", "source", "count"),
    [
        ("main.tf.json", '{"resource": {"google_service_account_key": {"app": {}}}}', 1),
        ("main.tf.json", r'{"resource": {"\u0067oogle_service_account_key": {"app": {}}}}', 1),
        ("main.tf.json", '{"data": {"google_service_account_key": {"app": {}}}}', 0),
        ("main.tf.json", '{"resource": {"google_service_account": {"app": {}}}}', 0),
        ("main.tf.json", '{"locals": {"google_service_account_key": "app"}}', 0),
        ("main.tf.json", '{"resource": {"google_service_account_key":', 0),
        ("main.json", '{"resource": {"google_service_account_key": {"app": {}}}}', 0),
    ],
)
def test_terraform_json_managed_keys(path: str, source: str, count: int) -> None:
    assert len(NoManagedServiceAccountKey().check(Path(path), source)) == count
