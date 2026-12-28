from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import blocks, tokens
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules.no_project_privileged_role_for_service_account import (
    NoProjectPrivilegedRoleForServiceAccount,
)
from sarj_iac_lint.rules.no_project_secret_access_for_service_account import NoProjectSecretAccessForServiceAccount


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block
    from sarj_iac_lint.rule_base import Rule


def _example(rule: type[Rule], example_id: str, tmp_path: Path, *, project: bool) -> tuple[Block, ...]:
    example = rule.public_examples()[example_id]
    assert set(example.files) == {"main.tf"}
    main = tmp_path / example.focus_path
    main.write_text(example.focus_source)

    findings = analyze(list(REGISTRY), [main])

    expected = [(rule.code, DefaultLevel.ERROR)] if project else []
    assert [(hit.code, hit.severity) for hit in findings] == expected
    return blocks(example.focus_source)


def _assert_attributes(block: Block, **expected: str) -> None:
    assert not block.blocks
    assert len(block.attributes) == len(expected)
    assert {a.name: tokens(a.value) for a in block.attributes} == {k: tokens(v) for k, v in expected.items()}


def test_project_secret_accessor(tmp_path: Path) -> None:
    [grant] = _example(NoProjectSecretAccessForServiceAccount, "project-secret-accessor", tmp_path, project=True)
    assert (grant.type, grant.labels[0]) == ("resource", "google_project_iam_member")
    _assert_attributes(
        grant,
        project="google_secret_manager_secret.api_key.project",
        role='"roles/secretmanager.secretAccessor"',
        member="google_service_account.api.member",
    )


def test_per_secret_accessor(tmp_path: Path) -> None:
    [grant] = _example(NoProjectSecretAccessForServiceAccount, "per-secret-accessor", tmp_path, project=False)
    assert (grant.type, grant.labels[0]) == ("resource", "google_secret_manager_secret_iam_member")
    _assert_attributes(
        grant,
        secret_id="google_secret_manager_secret.api_key.id",
        role='"roles/secretmanager.secretAccessor"',
        member="google_service_account.api.member",
    )


def test_project_token_creator(tmp_path: Path) -> None:
    local, grant = _example(NoProjectPrivilegedRoleForServiceAccount, "project-token-creator", tmp_path, project=True)
    assert local.type == "locals"
    _assert_attributes(local, runtime_roles='["roles/cloudsql.client", "roles/iam.serviceAccountTokenCreator"]')
    assert (grant.type, grant.labels[0]) == ("resource", "google_project_iam_member")
    _assert_attributes(
        grant,
        for_each="toset(local.runtime_roles)",
        project="google_service_account.runtime.project",
        role="each.value",
        member="google_service_account.runtime.member",
    )


def test_self_token_creator(tmp_path: Path) -> None:
    [grant] = _example(NoProjectPrivilegedRoleForServiceAccount, "self-token-creator", tmp_path, project=False)
    assert (grant.type, grant.labels[0]) == ("resource", "google_service_account_iam_member")
    _assert_attributes(
        grant,
        service_account_id="google_service_account.runtime.name",
        role='"roles/iam.serviceAccountTokenCreator"',
        member="google_service_account.runtime.member",
    )


def test_static_role_principal_examples(tmp_path: Path, subtests: pytest.Subtests) -> None:
    cases = (
        ("joined-project-secret-accessor", True, '"serviceAccount:worker@example.com"'),
        ("transformed-human-member", False, 'replace("serviceAccount:eng@example.com", "serviceAccount:", "group:")'),
    )
    for example_id, project_error, member in cases:
        with subtests.test(example_id=example_id):
            case_dir = tmp_path / example_id
            case_dir.mkdir()
            [grant] = _example(NoProjectSecretAccessForServiceAccount, example_id, case_dir, project=project_error)
            assert (grant.type, grant.labels[0]) == ("resource", "google_project_iam_member")
            _assert_attributes(
                grant,
                project="var.project",
                role='join("", ["roles/secret", "manager.secretAccessor"])',
                member=member,
            )


def test_all_public_iam_examples_are_covered() -> None:
    assert set(NoProjectSecretAccessForServiceAccount.public_examples()) == {
        "project-secret-accessor",
        "joined-project-secret-accessor",
        "transformed-human-member",
        "per-secret-accessor",
    }
    assert set(NoProjectPrivilegedRoleForServiceAccount.public_examples()) == {
        "project-token-creator",
        "self-token-creator",
    }
