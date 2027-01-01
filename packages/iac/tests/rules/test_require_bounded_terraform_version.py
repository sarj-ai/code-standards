from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_bounded_terraform_version import RequireBoundedTerraformVersion


@pytest.mark.parametrize(
    ("constraint", "backend", "expected"),
    [
        (">= 1.9", 'terraform {\n  backend "gcs" {}\n}\n', 1),
        (">= 1.9, > 1.10", "terraform {\n  cloud {}\n}\n", 1),
        (">= 1.9, < 2.0", 'terraform {\n  backend "gcs" {}\n}\n', 0),
        ("~> 1.16", 'terraform {\n  backend "gcs" {}\n}\n', 0),
        (">= 1.9", "", 0),
    ],
)
def test_reports_floor_only_constraints_in_roots(tmp_path: Path, constraint: str, backend: str, expected: int) -> None:
    (tmp_path / "versions.tf").write_text(f'terraform {{\n  required_version = "{constraint}"\n}}\n')
    (tmp_path / "backend.tf").write_text(backend)

    assert len(analyze([RequireBoundedTerraformVersion.id], [tmp_path / "versions.tf"])) == expected


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        (">= 5.0", 1),
        ("> 5.0", 1),
        (">= 5.0, > 5.1", 1),
        (">= 5.0, < 6.0", 0),
        ("~> 5.0", 0),
        ("= 5.24.0", 0),
        ("5.24.0", 0),
    ],
)
def test_reports_floor_only_required_providers(tmp_path: Path, version: str, expected: int) -> None:
    target = tmp_path / "versions.tf"
    target.write_text(
        "terraform {\n"
        "  required_providers {\n"
        "    google = {\n"
        '      source  = "hashicorp/google"\n'
        f'      version = "{version}"\n'
        "    }\n"
        "  }\n"
        "}\n"
    )

    assert len(analyze([RequireBoundedTerraformVersion.id], [target])) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('">= 3.9"', ["has no upper bound"]),
        ('(">= 3.9")', ["has no upper bound"]),
        ('"~> 3.7"', ["before 3.9.0"]),
        ('"~> 3.9"', []),
        ('"3.9.0"', []),
        ('">= 3.9, < 4.0"', []),
        ("var.random_version", []),
        ('">= ${var.random_version}"', []),
    ],
)
def test_checks_legacy_string_provider_constraints(tmp_path: Path, value: str, expected: list[str]) -> None:
    versions = f"terraform {{\n  required_providers {{\n    random = {value}\n  }}\n}}\n"

    messages = _messages(tmp_path, {"versions.tf": versions, "main.tf": _BYTES})

    assert [
        part for message in messages for part in ("has no upper bound", "before 3.9.0") if part in message
    ] == expected


def _versions(
    terraform: str, version: str, *, name: str = "random", source: str = '\n      source  = "hashicorp/random"'
) -> str:
    return (
        "terraform {\n"
        f'  required_version = "{terraform}"\n'
        "  required_providers {\n"
        f'    {name} = {{{source}\n      version = "{version}"\n    }}\n'
        "  }\n"
        "}\n"
    )


def _messages(tmp_path: Path, files: dict[str, str]) -> list[str]:
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return [
        diagnostic.message for diagnostic in analyze([RequireBoundedTerraformVersion.id], [tmp_path / "versions.tf"])
    ]


_BYTES = 'ephemeral "random_bytes" "key" {\n  length = 32\n}\n'


def test_reports_floors_below_features_used_in_sibling_files(tmp_path: Path) -> None:
    messages = _messages(
        tmp_path,
        {"versions.tf": _versions(">= 1.9", "~> 3.7"), "chat.tf": _BYTES, "sql.tf": _BYTES.replace("key", "other")},
    )

    assert messages == [
        (
            'required_version = ">= 1.9" admits Terraform releases before 1.10.0, which do not support ephemeral blocks; '
            'raise the floor, for example "~> 1.10"'
        ),
        (
            'required_providers.random version = "~> 3.7" admits hashicorp/random releases before 3.9.0, which do not '
            'support ephemeral "random_bytes"; raise the floor, for example "~> 3.9"'
        ),
    ]


@pytest.mark.parametrize(
    ("constraint", "expected"),
    [
        ("~> 3.7", 1),
        ("~> 3.7.0", 1),
        ("~> 3.6.0", 1),
        ("= 3.8.1", 1),
        ("> 3.8", 1),
        (">= 3.8, != 3.8.0, < 4.0", 1),
        (">= 3.7", 1),
        ("~> 3.9", 0),
        ("~> 3.9.0", 0),
        ("3.9.0", 0),
        (">= 3.8.0, < 3.8.1, != 3.8.0", 0),
        (">= 3.9, < 3.8", 0),
        ("~> 3", 0),
        ("~> 3.9.0-beta1", 0),
    ],
)
def test_compares_provider_constraint_intervals(tmp_path: Path, constraint: str, expected: int) -> None:
    messages = _messages(tmp_path, {"versions.tf": _versions("~> 1.16", constraint), "main.tf": _BYTES})

    assert len(messages) == expected


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"main.tf": 'ephemeral "random_password" "login" {\n  length = 32\n}\n'}, 0),
        ({"main.tf": 'resource "random_bytes" "key" {\n  length = 32\n}\n'}, 0),
        ({"main.tf": _BYTES.replace("{\n", "{\n  provider = random.fast\n")}, 1),
        ({"main.tf": _BYTES.replace("{\n", "{\n  provider = other\n")}, 0),
        ({"main.tf": _BYTES, "override.tf": ""}, 0),
    ],
)
def test_resolves_provider_of_ephemeral_blocks(tmp_path: Path, files: dict[str, str], expected: int) -> None:
    messages = _messages(tmp_path, {"versions.tf": _versions("~> 1.16", "~> 3.7"), **files})

    assert len(messages) == expected


@pytest.mark.parametrize(
    "source", ["", '\n      source  = "registry.terraform.io/hashicorp/random"', '\n      source  = "HashiCorp/Random"']
)
def test_normalizes_provider_sources(tmp_path: Path, source: str) -> None:
    messages = _messages(tmp_path, {"versions.tf": _versions("~> 1.16", "~> 3.8", source=source), "main.tf": _BYTES})

    assert len(messages) == 1


_SECRET_VERSION = (
    'resource "{kind}" "key" {{\n'
    "  secret                 = google_secret_manager_secret.key.id\n"
    "  secret_data_wo         = {value}\n"
    "  secret_data_wo_version = 1\n"
    "}}\n"
)
_SECRET = "google_secret_manager_secret_version"


@pytest.mark.parametrize(
    ("terraform", "kind", "value", "expected"),
    [
        ("~> 1.10", _SECRET, "var.key", 1),
        (">= 1.10.5, < 2.0", _SECRET, "var.key", 1),
        ("~> 1.11", _SECRET, "var.key", 0),
        ("~> 1.10", _SECRET, "null", 0),
        ("~> 1.10", _SECRET, "(null)", 0),
        ("~> 1.10", "google_secret_manager_regional_secret_version", "var.key", 0),
    ],
)
def test_reports_cli_floors_below_write_only_arguments(
    tmp_path: Path, terraform: str, kind: str, value: str, expected: int
) -> None:
    secret = _SECRET_VERSION.format(kind=kind, value=value)
    messages = _messages(tmp_path, {"versions.tf": _versions(terraform, "~> 3.9"), "secret.tf": secret})

    assert len(messages) == expected
    assert all("write-only arguments" in message for message in messages)


def test_reports_one_finding_for_a_root_floor_below_a_feature(tmp_path: Path) -> None:
    messages = _messages(
        tmp_path,
        {"versions.tf": _versions(">= 1.9", "~> 3.9"), "main.tf": _BYTES + 'terraform {\n  backend "gcs" {}\n}\n'},
    )

    assert len(messages) == 1
    assert "before 1.10.0" in messages[0]


def test_suppression_applies_to_feature_floors(tmp_path: Path) -> None:
    versions = _versions("~> 1.16", "~> 3.7").replace("random = {", "random = { # sarj-noqa: SARJ249 -- migration")

    assert _messages(tmp_path, {"versions.tf": versions, "main.tf": _BYTES}) == []


@pytest.mark.parametrize(
    ("kind", "fields", "expected"),
    [
        ("kubernetes_secret_v1", "data_wo = var.values", ["Terraform", "hashicorp/kubernetes"]),
        ("kubernetes_secret", "binary_data_wo = var.values", ["Terraform", "hashicorp/kubernetes"]),
        (
            "kubernetes_secret_v1",
            "data_wo = null\n  binary_data_wo = var.values",
            ["Terraform", "hashicorp/kubernetes"],
        ),
        ("kubernetes_secret_v1", "data_wo = null", ["hashicorp/kubernetes"]),
        ("kubernetes_secret_v1", "binary_data_wo = ((null))", ["hashicorp/kubernetes"]),
        ("kubernetes_secret_v1", "data_wo_revision = 1", ["hashicorp/kubernetes"]),
        ("kubernetes_secret_v1", "binary_data_wo_revision = 1", ["hashicorp/kubernetes"]),
        ("kubernetes_secret_v1", "data = var.values", []),
        ("kubernetes_secret_v1_data", "data_wo = var.values", []),
        ("kubernetes_secret_v1", "provider = other\n  data_wo = var.values", []),
    ],
)
def test_checks_write_only_secret_fields_in_sibling_files(
    tmp_path: Path, kind: str, fields: str, expected: list[str]
) -> None:
    versions = _versions("~> 1.10", "~> 2.23", name="kubernetes", source="")
    secret = f'resource "{kind}" "sample" {{\n  {fields}\n}}\n'

    messages = _messages(tmp_path, {"versions.tf": versions, "secret.tf": secret})

    assert [message.split(" admits ")[1].split()[0] for message in messages] == expected


def test_checks_aliased_kubernetes_provider_at_the_schema_boundary(tmp_path: Path) -> None:
    versions = _versions("~> 1.11", "~> 2.35", name="cluster", source='\n      source  = "hashicorp/kubernetes"')
    secret = 'resource "kubernetes_secret_v1" "sample" {\n  provider = cluster.west\n  data_wo = var.values\n}\n'
    (message,) = _messages(tmp_path, {"versions.tf": versions, "secret.tf": secret})
    assert "required_providers.cluster" in message
    assert "before 2.36.0" in message
    assert '"~> 2.36"' in message

    supported = versions.replace("2.35", "2.36")
    assert _messages(tmp_path, {"versions.tf": supported, "secret.tf": secret}) == []
