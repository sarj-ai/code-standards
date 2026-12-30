from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_artifact_registry_cleanup_mode import RequireArtifactRegistryCleanupMode


_RULE = RequireArtifactRegistryCleanupMode()
_RESOURCE = 'resource "google_artifact_registry_repository" "images"'
_DELETE = 'cleanup_policies { action = "DELETE" }'
_KEEP = 'cleanup_policies { action = "KEEP" }'
_JSON_DELETE = (
    '{"resource":{"google_artifact_registry_repository":{"images":{\n"cleanup_policies":[{"action":"DELETE"}]}}}}'
)


def test_documented_examples() -> None:
    verify_native_rule(RequireArtifactRegistryCleanupMode, analyze)


@pytest.mark.parametrize(
    ("path", "source"),
    [
        (Path("main.tf"), f"{_RESOURCE} {{\n  lifecycle {{ prevent_destroy = true }}\n  {_DELETE}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  {_KEEP}\n  {_DELETE}\n  {_DELETE}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  cleanup_policy_dry_run = (null)\n  {_DELETE}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  # cleanup_policy_dry_run = true\n  {_DELETE}\n}}"),
        (Path("main.tf"), f'{_RESOURCE} {{\n  cleanup_policies {{ action = ("DELE\\u0054E") }}\n}}'),
        (Path("main.tf.json"), _JSON_DELETE),
        (Path("main.tf.json"), _JSON_DELETE.replace("\n", '\n"cleanup_policy_dry_run":null,')),
    ],
)
def test_warns_once_per_repository(path: Path, source: str) -> None:
    findings = _RULE.check(path, source)
    assert [(d.line, d.code, d.severity) for d in findings] == [(1, "SARJ291", DefaultLevel.WARNING)]
    assert "google_artifact_registry_repository.images" in findings[0].message
    assert "cleanup_policy_dry_run = true" in findings[0].message


def test_accepts_reviewed_modes_and_skips_unproven_deletion(subtests: pytest.Subtests) -> None:
    cases = [
        (Path("main.tf"), f"{_RESOURCE} {{\n  cleanup_policy_dry_run = false\n  {_DELETE}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  cleanup_policy_dry_run = !var.enforce\n  {_DELETE}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  {_KEEP}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  cleanup_policies {{ action = var.action }}\n}}"),
        (Path("main.tf"), f'{_RESOURCE} {{\n  cleanup_policies {{ id = "DELETE" }}\n}}'),
        (Path("main.tf"), f'{_RESOURCE} {{\n  labels = {{ action = "DELETE" }}\n}}'),
        (
            Path("main.tf"),
            (
                f'{_RESOURCE} {{\n  dynamic "cleanup_policies" {{\n'
                '    for_each = []\n    content { action = "DELETE" }\n  }\n}'
            ),
        ),
        (Path("main.tf.json"), _JSON_DELETE.replace("\n", '\n"cleanup_policy_dry_run":false,')),
        (Path("main.tf.json"), _JSON_DELETE.replace("DELETE", "KEEP")),
        (Path("main.tf"), f'data "google_artifact_registry_repository" "images" {{\n  {_DELETE}\n}}'),
        (Path("main.tf"), f'resource "other" "images" {{\n  {_DELETE}\n}}'),
        (Path("main.tf"), f"{_RESOURCE} {{\n  {_DELETE}\n"),
        (Path("main.tf.json"), _JSON_DELETE[:-1]),
        (Path("override.tf"), f"{_RESOURCE} {{\n  {_DELETE}\n}}"),
        (Path("README.md"), f"{_RESOURCE} {{\n  {_DELETE}\n}}"),
    ]
    for path, source in cases:
        with subtests.test(path=path, source=source):
            assert _RULE.check(path, source) == []


def test_accepts_mode_in_sibling_override(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(f"{_RESOURCE} {{\n  {_DELETE}\n}}")
    (tmp_path / "site_override.tf").write_text(f"{_RESOURCE} {{\n  cleanup_policy_dry_run = true\n}}")
    assert analyze([_RULE.id], [main]) == []


def test_suppression_is_scoped_to_one_repository(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(
        f"{_RESOURCE} {{ # sarj-noqa: SARJ291 -- Reviewed cleanup mode\n  {_DELETE}\n}}\n"
        f'resource "google_artifact_registry_repository" "other" {{\n  {_DELETE}\n}}'
    )
    assert [item.line for item in analyze([_RULE.id], [main])] == [4]
