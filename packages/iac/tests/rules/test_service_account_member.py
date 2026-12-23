from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.autofix import fix_source
from sarj_iac_lint.rules.service_account_member import ServiceAccountMember


_RULE = ServiceAccountMember.id


def _fix(source: str) -> str:
    return fix_source(Path("main.tf"), source, rule_ids=[_RULE])


def test_documented_examples() -> None:
    verify_native_rule(ServiceAccountMember, analyze)


@pytest.mark.parametrize(
    ("built", "member"),
    [
        ("google_service_account.api.email", "google_service_account.api.member"),
        ("google_service_account.api[0].email", "google_service_account.api[0].member"),
        ('google_service_account.api["db"].email', 'google_service_account.api["db"].member'),
        ("google_service_account.api[each.key].email", "google_service_account.api[each.key].member"),
        (" data.google_service_account.api.email ", "data.google_service_account.api.member"),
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


def test_only_terraform_files_are_checked() -> None:
    source = 'member = "serviceAccount:${google_service_account.api.email}"\n'

    assert ServiceAccountMember().check(Path("a.tfvars"), source) == []
