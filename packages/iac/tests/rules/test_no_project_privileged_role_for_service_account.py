from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_project_privileged_role_for_service_account import (
    NoProjectPrivilegedRoleForServiceAccount,
)
from sarj_iac_lint.rules.no_project_secret_access_for_service_account import NoProjectSecretAccessForServiceAccount


_RUNTIME_MEMBER = '  member = "serviceAccount:${google_service_account.runtime.email}"\n'


def _count(source: str, path: str = "main.tf") -> int:
    return len(NoProjectPrivilegedRoleForServiceAccount().check(Path(path), source))


def test_documented_examples() -> None:
    verify_native_rule(NoProjectPrivilegedRoleForServiceAccount, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'locals { api_roles = toset(["roles/run.invoker", "roles/iam.serviceAccountTokenCreator"]) }\n'
            'resource "google_project_iam_member" "api" {\n  for_each = local.api_roles\n  role = each.value\n'
            f"{_RUNTIME_MEMBER}}}\n",
            id="token-creator-in-local-set",
        ),
        pytest.param(
            'locals { gpu_roles = toset(["roles/logging.logWriter", "roles/storage.objectAdmin"]) }\n'
            'resource "google_project_iam_member" "gpu" {\n  for_each = local.gpu_roles\n  role = each.value\n'
            f"{_RUNTIME_MEMBER}}}\n",
            id="object-admin-in-local-set",
        ),
        pytest.param(
            f'resource "google_project_iam_member" "a" {{\n  role = "roles/storage.objectAdmin"\n{_RUNTIME_MEMBER}}}\n',
            id="literal-object-admin",
        ),
        pytest.param(
            'resource "google_project_iam_binding" "a" {\n  role = "roles/iam.serviceAccountTokenCreator"\n'
            '  members = ["group:eng@example.com", "serviceAccount:${var.sa_email}"]\n}\n',
            id="binding-members",
        ),
    ],
)
def test_reports_unconditioned_project_grants_to_service_accounts(source: str) -> None:
    assert _count(source) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
            '  member = "group:eng@example.com"\n}\n',
            id="human-group",
        ),
        pytest.param(
            'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectViewer"\n'
            f"{_RUNTIME_MEMBER}}}\n",
            id="other-role",
        ),
        pytest.param(
            'resource "google_storage_bucket_iam_member" "a" {\n  bucket = "b"\n'
            f'  role = "roles/storage.objectAdmin"\n{_RUNTIME_MEMBER}}}\n',
            id="bucket-grant",
        ),
        pytest.param(
            'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
            f'{_RUNTIME_MEMBER}  condition {{\n    title = "app"\n'
            "    expression = \"resource.name.startsWith('projects/_/buckets/app/')\"\n  }\n}\n",
            id="static-condition",
        ),
        pytest.param(
            'locals { gpu_roles = toset(["roles/logging.logWriter", "roles/storage.objectAdmin"]) }\n'
            'resource "google_project_iam_member" "gpu" {\n  for_each = local.gpu_roles\n  role = each.value\n'
            f'{_RUNTIME_MEMBER}  dynamic "condition" {{\n'
            '    for_each = each.value == "roles/storage.objectAdmin" ? [1] : []\n'
            '    content {\n      title = "no state"\n'
            "      expression = \"!resource.name.startsWith('projects/_/buckets/state')\"\n    }\n  }\n}\n",
            id="dynamic-condition",
        ),
        pytest.param(
            f'resource "google_project_iam_member" "a" {{\n  role = var.role\n{_RUNTIME_MEMBER}}}\n',
            id="unknown-role",
        ),
    ],
)
def test_allows_scoped_or_unproven_grants(source: str) -> None:
    assert _count(source) == 0


def test_ignores_non_terraform_files() -> None:
    source = (
        'resource "google_project_iam_member" "a" { role = "roles/storage.objectAdmin" member = "serviceAccount:x" }'
    )
    assert _count(source, path="main.tfvars") == 0


def _role_set_grant(condition_for_each: str) -> str:
    return (
        'locals { gpu_roles = toset(["roles/secretmanager.secretAccessor", "roles/storage.objectAdmin"]) }\n'
        'resource "google_project_iam_member" "gpu" {\n  for_each = local.gpu_roles\n  role = each.value\n'
        f'{_RUNTIME_MEMBER}  dynamic "condition" {{\n    for_each = {condition_for_each}\n'
        '    content {\n      title = "c"\n      expression = local.exclusion\n    }\n  }\n}\n'
    )


@pytest.mark.parametrize(
    ("condition_for_each", "expected"),
    [
        pytest.param('each.value == "roles/secretmanager.secretAccessor" ? [1] : []', 1, id="other-role-condition"),
        pytest.param('"roles/storage.objectAdmin" == each.key ? [1] : []', 0, id="same-role-condition"),
        pytest.param('each.value == "roles/storage.objectAdmin" ? [] : [true]', 1, id="inverted-branches"),
        pytest.param(
            '(("roles/storage.objectAdmin") == (each.key)) ? ([]) : ([1,])',
            1,
            id="inverted-parenthesized-branches",
        ),
        pytest.param("each.value == local.conditioned_role ? [1] : []", 1, id="unproven-role-condition"),
        pytest.param("var.restrict ? [1] : []", 0, id="role-independent-condition"),
        pytest.param("[1]", 0, id="unconditional-dynamic"),
    ],
)
def test_dynamic_condition_exempts_only_the_role_it_covers(condition_for_each: str, expected: int) -> None:
    assert _count(_role_set_grant(condition_for_each)) == expected


def test_inverted_condition_covers_secret_accessor_in_mixed_binding() -> None:
    source = (
        _role_set_grant('each.value == "roles/storage.objectAdmin" ? [] : [true]')
        .replace("google_project_iam_member", "google_project_iam_binding")
        .replace(_RUNTIME_MEMBER, '  members = toset(["group:eng@example.com", "serviceAccount:${var.email}"])\n')
    )
    path = Path("main.tf")
    findings = NoProjectPrivilegedRoleForServiceAccount().check(path, source)
    assert [(finding.code, finding.line, finding.col) for finding in findings] == [("SARJ235", 2, 1)]
    assert NoProjectSecretAccessForServiceAccount().check(path, source) == []


def test_literal_role_does_not_determine_the_iterator_condition() -> None:
    source = _role_set_grant('each.value == "worker" ? [true] : []').replace(
        "  for_each = local.gpu_roles\n  role = each.value",
        '  for_each = toset(["worker"])\n  role = "roles/storage.objectAdmin"',
    )
    assert _count(source) == 0
