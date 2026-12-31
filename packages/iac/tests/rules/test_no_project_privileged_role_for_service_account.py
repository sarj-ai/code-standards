from pathlib import Path

import pytest

from sarj_iac_lint.rules.no_project_privileged_role_for_service_account import (
    NoProjectPrivilegedRoleForServiceAccount,
)
from sarj_iac_lint.rules.no_project_secret_access_for_service_account import NoProjectSecretAccessForServiceAccount


_RUNTIME_MEMBER = '  member = "serviceAccount:${google_service_account.runtime.email}"\n'


def _count(source: str, path: str = "main.tf") -> int:
    return len(NoProjectPrivilegedRoleForServiceAccount().check(Path(path), source))


def test_reports_unconditioned_project_grants_to_service_accounts(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "token-creator-in-local-set",
            (
                'locals { api_roles = toset(["roles/run.invoker", "roles/iam.serviceAccountTokenCreator"]) }\n'
                'resource "google_project_iam_member" "api" {\n  for_each = local.api_roles\n  role = each.value\n'
                f"{_RUNTIME_MEMBER}}}\n"
            ),
        ),
        (
            "object-admin-in-local-set",
            (
                'locals { gpu_roles = toset(["roles/logging.logWriter", "roles/storage.objectAdmin"]) }\n'
                'resource "google_project_iam_member" "gpu" {\n  for_each = local.gpu_roles\n  role = each.value\n'
                f"{_RUNTIME_MEMBER}}}\n"
            ),
        ),
        (
            "literal-object-admin",
            f'resource "google_project_iam_member" "a" {{\n  role = "roles/storage.objectAdmin"\n{_RUNTIME_MEMBER}}}\n',
        ),
        (
            "storage-admin",
            f'resource "google_project_iam_member" "a" {{\n  role = "roles/storage.admin"\n{_RUNTIME_MEMBER}}}\n',
        ),
        (
            "folder-admin",
            f'resource "google_project_iam_member" "a" {{\n  role = "roles/storage.folderAdmin"\n{_RUNTIME_MEMBER}}}\n',
        ),
        (
            "member-attribute",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
                "  member = google_service_account.runtime.member\n}\n"
            ),
        ),
        (
            "resource-prefixed-member-attribute",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
                "  member = resource.google_service_account.runtime.member\n}\n"
            ),
        ),
        (
            "nested-index-member-attribute",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
                '  member = google_service_account.runtime[split(",", each.key)[0]].member\n}\n'
            ),
        ),
        (
            "binding-member-attribute",
            (
                'resource "google_project_iam_binding" "a" {\n  role = "roles/iam.serviceAccountTokenCreator"\n'
                '  members = ["group:eng@example.com", google_service_account.runtime["api"].member]\n}\n'
            ),
        ),
        (
            "binding-members",
            (
                'resource "google_project_iam_binding" "a" {\n  role = "roles/iam.serviceAccountTokenCreator"\n'
                '  members = ["group:eng@example.com", "serviceAccount:${var.sa_email}"]\n}\n'
            ),
        ),
    ]:
        with subtests.test(case):
            assert _count(source) == 1


def test_allows_scoped_or_unproven_grants(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "human-group",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
                '  member = "group:eng@example.com"\n}\n'
            ),
        ),
        (
            "other-role",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectViewer"\n'
                f"{_RUNTIME_MEMBER}}}\n"
            ),
        ),
        (
            "storage-admin-without-object-access",
            f'resource "google_project_iam_member" "a" {{\n  role = "roles/storage.hmacKeyAdmin"\n{_RUNTIME_MEMBER}}}\n',
        ),
        (
            "bucket-storage-admin",
            (
                'resource "google_storage_bucket_iam_member" "a" {\n  bucket = "b"\n'
                f'  role = "roles/storage.admin"\n{_RUNTIME_MEMBER}}}\n'
            ),
        ),
        (
            "conditioned-storage-admin",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.admin"\n'
                f"{_RUNTIME_MEMBER}  condition {{\n    expression = local.c\n  }}\n}}\n"
            ),
        ),
        (
            "other-account-attribute",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
                "  member = google_service_account.runtime.name\n}\n"
            ),
        ),
        (
            "bucket-grant",
            (
                'resource "google_storage_bucket_iam_member" "a" {\n  bucket = "b"\n'
                f'  role = "roles/storage.objectAdmin"\n{_RUNTIME_MEMBER}}}\n'
            ),
        ),
        (
            "static-condition",
            (
                'resource "google_project_iam_member" "a" {\n  role = "roles/storage.objectAdmin"\n'
                f'{_RUNTIME_MEMBER}  condition {{\n    title = "app"\n'
                "    expression = \"resource.name.startsWith('projects/_/buckets/app/')\"\n  }\n}\n"
            ),
        ),
        (
            "dynamic-condition",
            (
                'locals { gpu_roles = toset(["roles/logging.logWriter", "roles/storage.objectAdmin"]) }\n'
                'resource "google_project_iam_member" "gpu" {\n  for_each = local.gpu_roles\n  role = each.value\n'
                f'{_RUNTIME_MEMBER}  dynamic "condition" {{\n'
                '    for_each = each.value == "roles/storage.objectAdmin" ? [1] : []\n'
                '    content {\n      title = "no state"\n'
                "      expression = \"!resource.name.startsWith('projects/_/buckets/state')\"\n    }\n  }\n}\n"
            ),
        ),
        ("unknown-role", f'resource "google_project_iam_member" "a" {{\n  role = var.role\n{_RUNTIME_MEMBER}}}\n'),
    ]:
        with subtests.test(case):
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


def test_dynamic_condition_exempts_only_the_role_it_covers(subtests: pytest.Subtests) -> None:
    for case, condition_for_each, expected in [
        ("other-role-condition", 'each.value == "roles/secretmanager.secretAccessor" ? [1] : []', 1),
        ("same-role-condition", '"roles/storage.objectAdmin" == each.key ? [1] : []', 0),
        ("inverted-branches", 'each.value == "roles/storage.objectAdmin" ? [] : [true]', 1),
        ("inverted-parenthesized-branches", '(("roles/storage.objectAdmin") == (each.key)) ? ([]) : ([1,])', 1),
        ("unproven-role-condition", "each.value == local.conditioned_role ? [1] : []", 1),
        ("role-independent-condition", "var.restrict ? [1] : []", 0),
        ("unconditional-dynamic", "[1]", 0),
    ]:
        with subtests.test(case):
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


_BUILDER_ROLES = '["roles/logging.logWriter", "roles/storage.objectAdmin"]'
_DEPLOYER_ROLES = '["roles/clouddeploy.jobRunner", "roles/logging.logWriter"]'
_PROJECTION = '    for role in roles : "${account}/${role}" => { account = account, role = role }\n'
_ROLE_LINE = "  role   = each.value.role\n"
_PROJECTED_GRANT = (
    f"locals {{\n  stack_roles = {{\n    builder  = {_BUILDER_ROLES}\n    deployer = {_DEPLOYER_ROLES}\n  }}\n}}\n"
    'resource "google_project_iam_member" "stack" {\n'
    "  for_each = merge([for account, roles in local.stack_roles : {\n"
    f"{_PROJECTION}"
    "  }]...)\n"
    f"{_ROLE_LINE}"
    '  member = "serviceAccount:${google_service_account.stack[each.value.account].email}"\n'
    "}\n"
)
_CONDITION = '  condition {\n    title = "c"\n    expression = local.c\n  }\n'
_DYNAMIC_CONDITION = '  dynamic "condition" {\n    for_each = [1]\n    content {\n      title = "c"\n      expression = local.c\n    }\n  }\n'


def _projected(replacements: dict[str, str]) -> str:
    source = _PROJECTED_GRANT
    for old, new in replacements.items():
        assert old in source
        source = source.replace(old, new)
    return source


@pytest.mark.parametrize(
    ("replacements", "roles"),
    [
        pytest.param({}, "roles/storage.objectAdmin", id="mixed-safe-roles"),
        pytest.param(
            {"roles/storage.objectAdmin": "roles/iam.serviceAccountTokenCreator"},
            "roles/iam.serviceAccountTokenCreator",
            id="token-creator",
        ),
        pytest.param(
            {'"roles/clouddeploy.jobRunner"': '"roles/storage.objectAdmin", "roles/iam.serviceAccountTokenCreator"'},
            "roles/iam.serviceAccountTokenCreator, roles/storage.objectAdmin",
            id="repeated-across-accounts-and-both-roles",
        ),
        pytest.param(
            {
                "for account, roles in": "for sa, granted in",
                _PROJECTION: '    for r in granted : "${sa}-${r}" => { role = (r), account = sa }\n',
            },
            "roles/storage.objectAdmin",
            id="renamed-bindings",
        ),
        pytest.param(
            {
                "builder  =": '"builder" =',
                "local.stack_roles :": "local.alias :",
                "  }\n}\n": "  }\n  alias = local.stack_roles\n}\n",
            },
            "roles/storage.objectAdmin",
            id="quoted-keys-through-local-alias",
        ),
        pytest.param(
            {
                _BUILDER_ROLES: "local.builder_roles",
                "  }\n}\n": f"  }}\n  builder_roles = {_BUILDER_ROLES[:-1]},]\n}}\n",
            },
            "roles/storage.objectAdmin",
            id="tuple-from-local-with-trailing-comma",
        ),
        pytest.param({_DEPLOYER_ROLES: "[]"}, "roles/storage.objectAdmin", id="empty-account-tuple"),
    ],
)
def test_reports_roles_projected_from_nested_comprehensions(replacements: dict[str, str], roles: str) -> None:
    source = _projected(replacements)
    line = source.splitlines().index('resource "google_project_iam_member" "stack" {') + 1
    findings = NoProjectPrivilegedRoleForServiceAccount().check(Path("main.tf"), source)
    assert [(finding.line, finding.message.split(" grants ")[1].split(" to ")[0]) for finding in findings] == [
        (line, roles)
    ]


@pytest.mark.parametrize(
    "replacements",
    [
        pytest.param({"roles/storage.objectAdmin": "roles/compute.viewer"}, id="safe-roles"),
        pytest.param({"google_project_iam_member": "google_storage_bucket_iam_member"}, id="bucket-scope"),
        pytest.param({'"serviceAccount:${': '"group:eng@example.com${'}, id="human-principal"),
        pytest.param({_ROLE_LINE: _ROLE_LINE + _CONDITION}, id="static-condition"),
        pytest.param({_ROLE_LINE: _ROLE_LINE + _DYNAMIC_CONDITION}, id="dynamic-condition"),
        pytest.param(
            {
                "roles/storage.objectAdmin": "roles/compute.viewer",
                "role = role }": 'role = role, note = "roles/storage.objectAdmin" }',
            },
            id="decoy-metadata",
        ),
        pytest.param({"each.value.role": "each.value.account"}, id="different-projected-field"),
        pytest.param({"account = account, role = role": "account = role, role = account"}, id="swapped-fields"),
        pytest.param({'"${account}/${role}"': "account"}, id="duplicate-inner-keys"),
        pytest.param(
            {'"${account}/${role}"': "role", "roles/clouddeploy.jobRunner": "roles/storage.objectAdmin"},
            id="merge-overwrite",
        ),
        pytest.param({'"${account}/${role}"': '"${account}/${var.suffix}"'}, id="dynamic-key"),
        pytest.param({'"${account}/${role}"': '"${account}\\\\${role}"'}, id="escaped-key"),
        pytest.param({"local.stack_roles :": "var.stack_roles :"}, id="unknown-collection"),
        pytest.param({_BUILDER_ROLES: '["roles/storage.objectAdmin", var.role]'}, id="unknown-element"),
        pytest.param({"role = role }": "role = role } if role != var.skip"}, id="inner-filter"),
        pytest.param({"  }]...)": '  } if account != "builder"]...)'}, id="outer-filter"),
        pytest.param({"role = role }": "role = role }..."}, id="grouping"),
        pytest.param({"for role in roles": "for role in local.other"}, id="other-inner-collection"),
        pytest.param(
            {"for role in roles": "for roles in roles", "role = role": "role = roles"}, id="shadowed-iterator"
        ),
        pytest.param({"for account, roles": "for account, roles, extra"}, id="malformed-iterators"),
        pytest.param({"  }]...)": "  }])"}, id="missing-spread"),
        pytest.param({"merge([": "flatten(["}, id="other-function"),
        pytest.param(
            {f"    builder  = {_BUILDER_ROLES}\n    deployer = {_DEPLOYER_ROLES}\n": ""}, id="empty-collection"
        ),
    ],
)
def test_declines_unproven_or_scoped_projections(replacements: dict[str, str]) -> None:
    assert _count(_projected(replacements)) == 0


def test_projected_secret_access_reuses_the_shared_grant_resolver() -> None:
    source = _projected({"roles/storage.objectAdmin": "roles/secretmanager.secretAccessor"})
    assert _count(source) == 0
    assert len(NoProjectSecretAccessForServiceAccount().check(Path("main.tf"), source)) == 1
