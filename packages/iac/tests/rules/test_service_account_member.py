from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.autofix import fix_source
from sarj_iac_lint.rules.service_account_member import ServiceAccountMember


_RULE = ServiceAccountMember.id


def _fix(source: str) -> str:
    return fix_source(Path("main.tf"), source, rule_ids=[_RULE])


@pytest.mark.parametrize(
    ("built", "member"),
    [
        ("google_service_account.api.email", "google_service_account.api.member"),
        ("google_service_account.api[0].email", "google_service_account.api[0].member"),
        ('google_service_account.api["db"].email', 'google_service_account.api["db"].member'),
        ("google_service_account.api[each.key].email", "google_service_account.api[each.key].member"),
        (" data.google_service_account.api.email ", "data.google_service_account.api.member"),
        ("resource.google_service_account.api.email", "resource.google_service_account.api.member"),
        (
            'google_service_account.api[split(",", each.key)[0]].email',
            'google_service_account.api[split(",", each.key)[0]].member',
        ),
        (
            'google_service_account.api[join("-", [\n    each.key,\n  ])].email',
            'google_service_account.api[join("-", [\n    each.key,\n  ])].member',
        ),
        (
            "google_service_account.api[local.a[local.b[0]]].email",
            "google_service_account.api[local.a[local.b[0]]].member",
        ),
        (
            'google_service_account.api["${each.key}-db"].email',
            'google_service_account.api["${each.key}-db"].member',
        ),
    ],
)
def test_fix_reads_the_member_attribute(built: str, member: str) -> None:
    source = 'locals {\n  é = "é"\n  members = ["group:ops@example.com", "serviceAccount:${%s}"] # keep\n}\n'

    fixed = _fix(source % built)

    assert fixed == source.replace('"serviceAccount:${%s}"', member)
    assert _fix(fixed) == fixed


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            'var.on ? "serviceAccount:${google_service_account.api.email}" : null',
            "var.on ? google_service_account.api.member : null",
        ),
        (
            '{ for r in var.roles : r => "serviceAccount:${google_service_account.api.email}" }',
            "{ for r in var.roles : r => google_service_account.api.member }",
        ),
        ('{ a = "serviceAccount:${google_service_account.api.email}" }', "{ a = google_service_account.api.member }"),
    ],
)
def test_fix_rewrites_values_inside_expressions(value: str, expected: str) -> None:
    assert _fix(f"locals {{\n  member = {value}\n}}\n") == f"locals {{\n  member = {expected}\n}}\n"


@pytest.mark.parametrize(
    "value",
    [
        '"serviceAccount:${var.email}"',
        '"serviceAccount:${module.api.service_account_email}"',
        '"serviceAccount:${each.value.email}"',
        '"serviceAccount:${google_project_service_identity.deploy.email}"',
        '"serviceAccount:${google_service_account.api.account_id}@p.iam.gserviceaccount.com"',
        '"serviceAccount:${google_service_account.api.email},allUsers"',
        '"serviceAccount:${google_service_account.api[0].email}${google_service_account.db[0].email}"',
        '"serviceAccount:${google_service_account.api[0].email == "" ? var.a : google_service_account.db[0].email}"',
        '"serviceAccount:${google_service_account.api["["].email == "" ? var.a : google_service_account.db["]"].email}"',
        '"serviceAccount:${google_service_account.api[*].email}"',
        '"serviceAccount:${module.google_service_account.api.email}"',
        '"serviceAccount:${google_service_account.api.metadata.email}"',
        '"deleted:serviceAccount:${google_service_account.api.email}"',
        '"principal://${google_service_account.api.email}"',
        '<<-EOT\n    "serviceAccount:${google_service_account.api.email}"\n  EOT',
        "google_service_account.api.member",
        '{ "serviceAccount:${google_service_account.api.email}" = 1 }',
        '{ "group:a@example.com" = 1, "serviceAccount:${google_service_account.api.email}" : 1 }',
    ],
)
def test_other_strings_are_untouched(tmp_path: Path, value: str) -> None:
    path = tmp_path / "main.tf"
    path.write_text(f"locals {{\n  member = {value}\n}}\n")

    assert analyze([_RULE], [path]) == []
    assert _fix(path.read_text()) == path.read_text()


def _loop(accounts: str, member: str, extra: str = "") -> str:
    return f'resource "google_project_iam_member" "x" {{\n  for_each = {accounts}\n  member = {member}\n{extra}}}\n'


def test_fix_loops_over_members(subtests: pytest.Subtests) -> None:
    for accounts, fixed in [
        ("{ a = google_service_account.a.email }", "{ a = google_service_account.a.member }"),
        ("{ api_email = google_service_account.a.email }", "{ api_email = google_service_account.a.member }"),
        ("{ email = google_service_account.email.email }", "{ email = google_service_account.email.member }"),
        (
            '{\n    a = google_service_account.a.email # keep\n    "b" : google_service_account.b["x"].email,\n  }',
            '{\n    a = google_service_account.a.member # keep\n    "b" : google_service_account.b["x"].member,\n  }',
        ),
        (
            '{ for r in local.roles : r => google_service_account.a[r].email if r != "x" }',
            '{ for r in local.roles : r => google_service_account.a[r].member if r != "x" }',
        ),
        (
            "{ a = resource.google_service_account.a.email }",
            "{ a = resource.google_service_account.a.member }",
        ),
        (
            '{ for r in local.roles : r => google_service_account.a[split(",", r)[0]].email }',
            '{ for r in local.roles : r => google_service_account.a[split(",", r)[0]].member }',
        ),
        (
            "merge({ for r in local.roles : r => google_service_account.a[r].email }, { b = google_service_account.b.email },)",
            "merge({ for r in local.roles : r => google_service_account.a[r].member }, { b = google_service_account.b.member },)",
        ),
    ]:
        with subtests.test(accounts=accounts, fixed=fixed):
            built = _loop(accounts, '"serviceAccount:${each.value}"')

            assert _fix(built) == _loop(fixed, "each.value")
            assert _fix(_fix(built)) == _fix(built)


@pytest.mark.parametrize(
    "accounts",
    [
        "google_service_account.a",
        "{ for r in local.roles : r => google_service_account.a[r] }",
        "{ a = google_service_account.a, b = data.google_service_account.b[0] }",
    ],
)
def test_fix_reads_the_member_of_looped_accounts(accounts: str) -> None:
    built = _loop(accounts, '"serviceAccount:${each.value.email}"', "  name = each.value.name\n")

    assert _fix(built) == built.replace('"serviceAccount:${each.value.email}"', "each.value.member")


@pytest.mark.parametrize(
    ("accounts", "member", "extra"),
    [
        ("{ a = google_service_account.a.email, b = var.email }", '"serviceAccount:${each.value}"', ""),
        ('{ a = google_service_account.a.email, b = "b@example.com" }', '"serviceAccount:${each.value}"', ""),
        ("{ a = google_project_service_identity.a.email }", '"serviceAccount:${each.value}"', ""),
        ("{ a = google_service_account.a.email }", '"serviceAccount:${each.value}"', "  title = each.value\n"),
        ("{ a = google_service_account.a.email }", '"serviceAccount:${each.value}"', '  title = "${each.value}"\n'),
        ("{ a = google_service_account.a.email }", '"serviceAccount:${each.key}"', ""),
        ("{ a = google_service_account.a.name }", '"serviceAccount:${each.value}"', ""),
        ("{ a = { email = google_service_account.a.email } }", '"serviceAccount:${each.value.email}"', ""),
        ("{ a = var.on ? google_service_account.a.email : null }", '"serviceAccount:${each.value}"', ""),
        ("{ (var.key) = google_service_account.a.email }", '"serviceAccount:${each.value}"', ""),
        (
            "{ for r in local.roles : r => google_service_account.a[r].email... }",
            '"serviceAccount:${each.value[0]}"',
            "",
        ),
        ("toset([google_service_account.a.email])", '"serviceAccount:${each.value}"', ""),
        ("local.accounts", '"serviceAccount:${each.value.email}"', ""),
        ("{}", '"serviceAccount:${each.value}"', ""),
        ("{}", '"serviceAccount:${each.value.email}"', ""),
        ("{ a = google_service_account.a.email }", '"serviceAccount:${each.value}"', "  title = each . value\n"),
        ("{ a = google_service_account.a.email }", '"serviceAccount:${each.value}"', '  title = "${each .value}"\n'),
        (
            "google_service_account.a",
            '"allUsers"',
            '  dynamic "b" {\n    for_each = var.people\n    iterator = each\n    content { m = "serviceAccount:${each.value.email}" }\n  }\n',
        ),
        (
            "{ for r in local.roles : google_service_account.a[r].email => google_service_account.a[r].email }",
            '"serviceAccount:${each.value}"',
            "",
        ),
        ("merge(local.accounts, { a = google_service_account.a })", '"serviceAccount:${each.value.email}"', ""),
    ],
)
def test_other_loops_are_untouched(tmp_path: Path, accounts: str, member: str, extra: str) -> None:
    path = tmp_path / "main.tf"
    path.write_text(_loop(accounts, member, extra))

    assert analyze([_RULE], [path]) == []
    assert _fix(path.read_text()) == path.read_text()


def test_only_terraform_files_are_checked() -> None:
    source = 'member = "serviceAccount:${google_service_account.api.email}"\n'

    assert ServiceAccountMember().check(Path("a.tfvars"), source) == []
