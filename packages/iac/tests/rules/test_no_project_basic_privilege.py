from __future__ import annotations

from pathlib import Path

import pytest

from sarj_iac_lint.rule_base import Rule
from sarj_iac_lint.rules.no_project_basic_privilege import NoProjectBasicPrivilege
from sarj_iac_lint.rules.no_project_privileged_role_for_service_account import NoProjectPrivilegedRoleForServiceAccount
from sarj_iac_lint.rules.no_project_secret_access_for_service_account import NoProjectSecretAccessForServiceAccount


_PROJECTED_ROLES = (
    'merge([for sa, roles in local.grants : { for role in roles : "${sa}/${role}" => { role = role } }]...)'
)


@pytest.mark.parametrize(
    ("role", "count"),
    [
        ('"roles/owner"', 1),
        ('"roles/editor"', 1),
        ('"roles/viewer"', 0),
        ('"roles/storage.admin"', 0),
        ("var.role", 0),
        ('"${var.role}"', 0),
    ],
)
def test_literal_roles(role: str, count: int) -> None:
    source = f'resource "google_project_iam_binding" "app" {{ role = {role} }}'
    assert len(NoProjectBasicPrivilege().check(Path("main.tf"), source)) == count


@pytest.mark.parametrize(
    ("source", "count"),
    [
        ('resource "google_folder_iam_member" "app" { role = "roles/editor" }', 1),
        ('resource "google_organization_iam_binding" "app" { role = "roles/owner" }', 1),
        ('resource "google_storage_bucket_iam_member" "app" { role = "roles/owner" }', 0),
        (
            (
                'locals { grants = { a = { role = "roles/owner", member = "group:x" } } }\n'
                'resource "google_organization_iam_member" "app" {\n  for_each = local.grants\n  role = each.value.role\n}'
            ),
            1,
        ),
        (
            (
                'resource "google_project_iam_member" "app" {\n  for_each = var.on ? { a = { role = "roles/editor" } } : {}\n'
                '  role = each.value["role"]\n}'
            ),
            1,
        ),
        (
            (
                'locals { grants = { a = { role = "roles/viewer" } } }\n'
                'resource "google_project_iam_member" "app" {\n  for_each = local.grants\n  role = each.value.role\n}'
            ),
            0,
        ),
        (
            'resource "google_project_iam_member" "app" { role = each.value\nfor_each = toset(["roles/editor", "roles/viewer"]) }',
            1,
        ),
        (
            'resource "google_project_iam_member" "app" { role = each.key\nfor_each = toset([var.role, "roles/editor"]) }',
            0,
        ),
        (
            'resource "google_project_iam_policy" "app" { policy_data = jsonencode({bindings = [{role = "roles/editor", members = []}]}) }',
            1,
        ),
        ('resource "google_project_iam_policy" "app" { policy_data = jsonencode({members = ["roles/editor"]}) }', 0),
        (
            'resource "google_project_iam_policy" "app" { policy_data = jsonencode({metadata = {role = "roles/editor"}}) }',
            0,
        ),
        (
            'resource "google_project_iam_policy" "app" { policy_data = jsonencode({bindings = [{role = var.role}]}) }',
            0,
        ),
        (
            'data "google_iam_policy" "app" { binding { role = "roles/owner" } }\nresource "google_project_iam_policy" "app" { policy_data = data.google_iam_policy.app.policy_data }',
            1,
        ),
        ('data "google_iam_policy" "app" { binding { role = "roles/owner" } }', 0),
        ('resource "google_project_iam_policy" "app" { policy_data = data.google_iam_policy.unknown.policy_data }', 0),
        ('resource "google_project_iam_member" "app" { role = "roles/editor"', 0),
    ],
)
def test_policy_shapes(source: str, count: int) -> None:
    assert len(NoProjectBasicPrivilege().check(Path("main.tf"), source)) == count


def test_findings_are_deterministic() -> None:
    source = '\nresource "google_project_iam_member" "app" { role = "roles/editor" }'
    findings = NoProjectBasicPrivilege().check(Path("main.tf"), source)
    assert [(finding.line, finding.col, finding.code) for finding in findings] == [(2, 1, "SARJ212")]
    assert findings == NoProjectBasicPrivilege().check(Path("main.tf"), source)


@pytest.mark.parametrize(
    ("declarations", "collection", "role", "count"),
    [
        ('locals { grants = ["roles/editor", "roles/viewer"] }', "toset(local.grants)", "each.value", 1),
        ('locals { grants = ["roles/owner"] }', "toset(local.grants)", "each.key", 1),
        ('locals { grants = toset(["roles/editor"]) }', "local.grants", "each.value", 1),
        ('locals { grants = toset(["roles/owner"]) }', "local.grants", "each.key", 1),
        ('locals { grants = toset(["roles/editor"]) }', "toset(local.grants)", "each.value", 1),
        ('locals { grants = ["roles/owner", "roles/editor", "roles/owner"] }', "toset(local.grants)", "each.value", 1),
        ('locals { grants = ["roles/viewer", "roles/logging.logWriter"] }', "toset(local.grants)", "each.value", 0),
        ("locals { grants = [] }", "toset(local.grants)", "each.value", 0),
        ('locals { grants = ["roles/editor", var.role] }', "toset(local.grants)", "each.value", 0),
        ('locals { grants = ["roles/${var.role}"] }', "toset(local.grants)", "each.value", 0),
        ("locals { grants = var.roles }", "toset(local.grants)", "each.value", 0),
        ("locals { grants = module.access.roles }", "toset(local.grants)", "each.value", 0),
        ('locals { grants = ["roles/editor"] }', "toset(local.unknown)", "each.value", 0),
        ('locals { grants = ["roles/editor"] }', "toset(var.grants)", "each.value", 0),
        ('locals { grants = ["roles/editor"] }', "local.grants", "each.value", 0),
        ('locals { grants = { app = "roles/editor" } }', "local.grants", "each.value", 0),
        ("locals { grants = [for role in var.roles : role] }", "toset(local.grants)", "each.value", 0),
        ('locals { grants = concat(["roles/editor"], var.roles) }', "toset(local.grants)", "each.value", 0),
        ('locals { grants = ["roles/editor"] }', "toset(local.grants)", "var.role", 0),
        ('locals { grants = ["roles/editor"] }', "toset(local.grants)", "each.value.role", 0),
        ('locals { grants = { app = ["roles/editor"] } }', _PROJECTED_ROLES, "each.value.role", 1),
        ('locals { grants = { app = ["roles/viewer"] } }', _PROJECTED_ROLES, "each.value.role", 0),
        (
            'locals { grants = ["roles/editor"] }\nlocals { grants = ["roles/viewer"] }',
            "toset(local.grants)",
            "each.value",
            0,
        ),
        ('locals { grants = ["roles/editor"]\ngrants = ["roles/viewer"] }', "toset(local.grants)", "each.value", 0),
        ('locals { grants = ["roles/editor"]\nalias = local.grants }', "toset(local.alias)", "each.value", 0),
        ('module "child" { locals { grants = ["roles/editor"] } }', "toset(local.grants)", "each.value", 0),
    ],
)
def test_same_file_literal_local_role_sets(declarations: str, collection: str, role: str, count: int) -> None:
    source = (
        f"{declarations}\n"
        'resource "google_project_iam_member" "app" {\n'
        f"  for_each = {collection}\n  role = {role}\n"
        "}\n"
    )
    findings = NoProjectBasicPrivilege().check(Path("main.tf"), source)
    assert len(findings) == count
    if findings:
        assert findings[0].code == "SARJ212"
        assert findings[0].line == len(declarations.splitlines()) + 1


def test_literal_locals_do_not_cross_files_or_leak_between_invocations() -> None:
    rule = NoProjectBasicPrivilege()
    resource = 'resource "google_project_iam_binding" "app" {\nfor_each = toset(local.grants)\nrole = each.value\n}'
    assert rule.check(Path("locals.tf"), 'locals { grants = ["roles/editor"] }') == []
    assert rule.check(Path("main.tf"), resource) == []
    assert len(rule.check(Path("main.tf"), f'locals {{ grants = ["roles/editor"] }}\n{resource}')) == 1
    assert rule.check(Path("main.tf"), resource) == []


def test_role_comparison_is_not_a_literal_grant() -> None:
    source = 'resource "google_project_iam_policy" "app" { policy_data = jsonencode({bindings = [{role = "roles/editor" == var.role ? "roles/viewer" : "roles/viewer"}]}) }'
    assert NoProjectBasicPrivilege().check(Path("main.tf"), source) == []


def test_jsonencode_colon_object_form_is_a_grant() -> None:
    source = 'resource "google_project_iam_policy" "app" { policy_data = jsonencode({"bindings": [{"role": "roles/editor"}]}) }'
    assert len(NoProjectBasicPrivilege().check(Path("main.tf"), source)) == 1


@pytest.mark.parametrize(
    ("source", "expected", "path"),
    [
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/owner"\n}\n', 1, "main.tf", id="owner"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/editor"\n}\n', 1, "main.tf", id="editor"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = ("roles/editor")\n}\n', 1, "main.tf", id="grouped"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = ((("roles/owner")))\n}\n', 1, "main.tf", id="nested"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/\\U00000065ditor"\n}\n',
            1,
            "main.tf",
            id="long-escape",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/\\u0065ditor"\n}\n',
            1,
            "main.tf",
            id="short-escape",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = (("roles/\\U0000006fwner"))\n}\n',
            1,
            "main.tf",
            id="grouped-long-escape",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = (("roles/\\u0065ditor"))\n}\n',
            1,
            "main.tf",
            id="grouped-short-escape",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/viewer"\n}\n', 0, "main.tf", id="viewer"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = (("roles/viewer"))\n}\n',
            0,
            "main.tf",
            id="grouped-viewer",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/logging.logWriter"\n}\n',
            0,
            "main.tf",
            id="specific",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = (("roles/storage.admin"))\n}\n',
            0,
            "main.tf",
            id="grouped-specific",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = var.role\n}\n', 0, "main.tf", id="dynamic"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = ((var.role))\n}\n',
            0,
            "main.tf",
            id="grouped-dynamic",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/${var.role}"\n}\n',
            0,
            "main.tf",
            id="template",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/$${var.role}"\n}\n',
            0,
            "main.tf",
            id="literal-template",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/%%{editor}"\n}\n',
            0,
            "main.tf",
            id="literal-directive",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/%{if true}editor%{endif}"\n}\n',
            0,
            "main.tf",
            id="directive",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/editor" == "roles/editor"\n}\n',
            0,
            "main.tf",
            id="comparison",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = true ? "roles/editor" : "roles/viewer"\n}\n',
            0,
            "main.tf",
            id="conditional",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = ((true ? "roles/editor" : "roles/viewer"))\n}\n',
            0,
            "main.tf",
            id="grouped-conditional",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles\\/editor"\n}\n',
            0,
            "main.tf",
            id="slash-escaped",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/\\qditor"\n}\n',
            0,
            "main.tf",
            id="invalid-escape",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/\\uD800editor"\n}\n',
            0,
            "main.tf",
            id="surrogate",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/\\U00110000editor"\n}\n',
            0,
            "main.tf",
            id="outside-unicode",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n  role = "roles/\\\\U00000065ditor"\n}\n',
            0,
            "main.tf",
            id="escaped-backslash",
        ),
        pytest.param(
            'resource "google_folder_iam_member" "app" {\n  role = (("roles/\\U00000065ditor"))\n}\n',
            1,
            "main.tf",
            id="nonproject-google_folder_iam_member",
        ),
        pytest.param(
            'resource "google_organization_iam_binding" "app" {\n  role = (("roles/\\U00000065ditor"))\n}\n',
            1,
            "main.tf",
            id="nonproject-google_organization_iam_binding",
        ),
        pytest.param('data "google_project_iam_member" "app" { role = "roles/editor" }', 0, "main.tf", id="data-only"),
        pytest.param(
            '# resource "google_project_iam_member" "app" { role = "roles/editor" }', 0, "main.tf", id="comment-only"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" { role = (("roles/editor"))', 0, "main.tf", id="malformed-block"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" { role = each.value\nfor_each = toset(["roles/\\U00000065ditor", "roles/viewer"]) }',
            1,
            "main.tf",
            id="for-each-long-escape",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" { role = each.value\nfor_each = toset([var.role, "roles/editor"]) }',
            0,
            "main.tf",
            id="for-each-dynamic",
        ),
        pytest.param(
            'resource "google_project_iam_policy" "app" { policy_data = jsonencode({bindings = [{role = "roles/\\U00000065ditor", members = []}]}) }',
            1,
            "main.tf",
            id="policy-long-escape",
        ),
        pytest.param(
            'resource "google_project_iam_policy" "app" { policy_data = jsonencode({bindings = [{role = "roles/editor" == var.role ? "roles/viewer" : "roles/viewer"}]}) }',
            0,
            "main.tf",
            id="policy-comparison",
        ),
        pytest.param(
            'data "google_iam_policy" "app" { binding { role = (("roles/\\U00000065ditor")) } }\nresource "google_project_iam_policy" "app" { policy_data = data.google_iam_policy.app.policy_data }',
            1,
            "main.tf",
            id="data-policy-grouped",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" { role = "roles/editor" }', 0, "main.tf.json", id="wrong-suffix"
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n role = "roles/editor",\n}\n',
            0,
            "main.tf",
            id="malformed-block-comma",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n role = ("roles/editor",)\n}\n',
            0,
            "main.tf",
            id="malformed-group-comma",
        ),
        pytest.param(
            'resource "google_project_iam_member" "app" {\n role = ("roles/editor"),\n}\n',
            0,
            "main.tf",
            id="malformed-group-outer-comma",
        ),
    ],
)
def test_proven_literal_roles_preserve_hcl_semantics(source: str, expected: int, path: str) -> None:
    rule = NoProjectBasicPrivilege()
    findings = rule.check(Path(path), source)
    assert len(findings) == expected
    assert all(finding.code == "SARJ212" for finding in findings)
    assert len({(finding.line, finding.col, finding.code) for finding in findings}) == len(findings)
    assert rule.check(Path(path), source) == findings


@pytest.mark.parametrize(
    ("locals_source", "role", "expected"),
    [
        ('locals { role = "roles/editor" }', "local.role", 1),
        ('locals { first = "roles/owner"\nsecond = local.first }', "local.second", 1),
        ("", 'join("", ["roles/", "owner"])', 1),
        ('locals { name = "editor" }', 'join("/", ["roles", local.name])', 1),
        ("", '("roles/editor")', 1),
        ("", '(("roles/owner"))', 1),
        ('locals { role = "roles/editor" }', "(local.role)", 1),
        ("", '(join("", ["roles/", "owner"]))', 1),
        ('locals { role = "roles/viewer" }', "local.role", 0),
        ("locals { role = var.role }", "local.role", 0),
        ("locals { role = local.other\nother = local.role }", "local.role", 0),
        ('locals { role = "roles/editor" }\nlocals { role = "roles/viewer" }', "local.role", 0),
        ("", 'join("", ["roles/", var.role])', 0),
        ("", 'join("", ["roles/owner"], var.extra)', 0),
    ],
)
def test_proven_static_role_values(locals_source: str, role: str, expected: int) -> None:
    source = f'{locals_source}\nresource "google_project_iam_member" "app" {{\n  role = {role}\n}}\n'
    findings = NoProjectBasicPrivilege().check(Path("main.tf"), source)
    assert len(findings) == expected


def test_role_alias_in_an_unrelated_attribute_is_not_a_grant() -> None:
    source = 'locals { role = "roles/owner" }\nresource "google_project_iam_member" "app" {\n  role = "roles/viewer"\n  member = local.role\n}'
    assert NoProjectBasicPrivilege().check(Path("main.tf"), source) == []


def test_static_role_expression_depth_is_bounded() -> None:
    depth = 40
    opening = 'join("", [' * depth
    closing = "])" * depth
    role = f'{opening}"roles/editor"{closing}'
    source = f'resource "google_project_iam_member" "app" {{\nrole = {role}\n}}'
    assert NoProjectBasicPrivilege().check(Path("main.tf"), source) == []


_ROLES = '["roles/viewer", "roles/editor"]'
_COUNT = "count = length(local.roles)"
_INDEXED = "local.roles[count.index]"


@pytest.fixture
def basic_privilege_rule() -> Rule:
    return NoProjectBasicPrivilege()


def test_count_must_cover_the_indexed_role_tuple(basic_privilege_rule: Rule, subtests: pytest.Subtests) -> None:
    for roles, count, role, expected in [
        (_ROLES, _COUNT, _INDEXED, 1),
        ('[("roles/viewer"), (("roles/editor")),]', _COUNT, _INDEXED, 1),
        (_ROLES, _COUNT, "local.roles[count /* instance */ .index]", 1),
        (_ROLES, "count = length(local . roles)", "local. roles[count. index]", 1),
        (_ROLES, _COUNT, "local . ro les[count.index]", 0),
        (_ROLES, _COUNT, "local.roles[count.in dex]", 0),
        (_ROLES, _COUNT, "local.roles[local.index]", 0),
        ('[("roles/editor"), (var.role)]', _COUNT, _INDEXED, 0),
        ('[("roles/editor",)]', _COUNT, _INDEXED, 0),
        (f"local.alias\nalias = ({_ROLES})", "count = (length((local.roles)))", "((local.roles)[(count.index)])", 1),
        ('["roles/viewer"]', _COUNT, _INDEXED, 0),
        ("[]", _COUNT, _INDEXED, 0),
        ('["roles/editor", var.role]', _COUNT, _INDEXED, 0),
        ('["roles/editor", "roles/${var.role}"]', _COUNT, _INDEXED, 0),
        ('["roles/editor",,]', _COUNT, _INDEXED, 0),
        (f"toset({_ROLES})", _COUNT, _INDEXED, 0),
        ("local.roles", _COUNT, _INDEXED, 0),
        (f"{_ROLES}\nroles = []", _COUNT, _INDEXED, 0),
        (f'{_ROLES}\nother = ["roles/viewer"]', "count = length(local.other)", _INDEXED, 0),
        (f'{_ROLES}\nother = ["roles/viewer", "roles/viewer"]', _COUNT, "local.other[count.index]", 0),
        (_ROLES, "", _INDEXED, 0),
        (_ROLES, "count = 1", _INDEXED, 0),
        (_ROLES, "count = length(local.roles) - 1", _INDEXED, 0),
        (_ROLES, "count = length(local.roles, 1)", _INDEXED, 0),
        (_ROLES, "count = sum(local.roles)", _INDEXED, 0),
        (_ROLES, f"{_COUNT}\ncount = 0", _INDEXED, 0),
        (_ROLES, f"{_COUNT}\nfor_each = {{}}", _INDEXED, 0),
        (_ROLES, _COUNT, f"{_INDEXED}\nrole = var.role", 0),
        (_ROLES, _COUNT, "local.roles", 0),
        (_ROLES, _COUNT, "local.roles[0]", 0),
        (_ROLES, _COUNT, "local.roles[count.index % 1]", 0),
        (_ROLES, _COUNT, f'{_INDEXED} == "roles/editor" ? "roles/viewer" : "roles/viewer"', 0),
        (_ROLES, f"count = length({_ROLES})", f"({_ROLES})[count.index]", 0),
    ]:
        with subtests.test(roles=roles, count=count, role=role):
            source = (
                f"locals {{\n  roles = {roles}\n}}\n"
                'resource "google_project_iam_member" "reader" {\n'
                f"  {count}\n  role = {role}\n"
                '  member = "group:readers@example.com"\n}'
            )
            assert len(basic_privilege_rule.check(Path("main.tf"), source)) == expected


def test_count_is_not_an_iterator_on_nested_policy_bindings(basic_privilege_rule: Rule) -> None:
    source = (
        f"locals {{ roles = {_ROLES} }}\n"
        'data "google_iam_policy" "policy" {\n'
        f"  binding {{\n    {_COUNT}\n    role = {_INDEXED}\n  }}\n}}\n"
        'resource "google_project_iam_policy" "app" { policy_data = data.google_iam_policy.policy.policy_data }'
    )
    assert basic_privilege_rule.check(Path("main.tf"), source) == []


@pytest.mark.parametrize(
    ("member", "condition", "expected"),
    [
        ("serviceAccount:app@example.com", "", ["SARJ213", "SARJ235"]),
        ("group:app@example.com", "", []),
        ("serviceAccount:app@example.com", 'condition { expression = "false" }', []),
    ],
)
def test_counted_bindings_preserve_service_account_checks(member: str, condition: str, expected: list[str]) -> None:
    source = (
        'locals { roles = ["roles/storage.objectAdmin", "roles/secretmanager.secretAccessor"] }\n'
        'resource "google_project_iam_binding" "app" {\n'
        f'  {_COUNT}\n  role = {_INDEXED}\n  members = ["{member}"]\n  {condition}\n}}'
    )
    rules = (NoProjectSecretAccessForServiceAccount(), NoProjectPrivilegedRoleForServiceAccount())
    assert [finding.code for rule in rules for finding in rule.check(Path("main.tf"), source)] == expected
