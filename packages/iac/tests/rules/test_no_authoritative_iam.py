from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_authoritative_iam import NoAuthoritativeIam


def test_documented_examples() -> None:
    verify_native_rule(NoAuthoritativeIam, analyze)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("google_storage_bucket_iam_binding", 1),
        ("google_project_iam_policy", 1),
        ("google_project_iam_member", 0),
        ("google_project_iam_custom_role", 0),
        ("google_iam_policy", 0),
    ],
)
def test_reports_authoritative_iam_resources(tmp_path: Path, kind: str, expected: int) -> None:
    path = tmp_path / "main.tf"
    path.write_text(f'resource "{kind}" "x" {{\n  role = "roles/viewer"\n}}\n')

    assert len(analyze([NoAuthoritativeIam.id], [path])) == expected
