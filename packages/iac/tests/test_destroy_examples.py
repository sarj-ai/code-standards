from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import document, tokens
from sarj_iac_lint.rule_base import DefaultLevel, ExampleOutcome
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules.require_artifact_registry_cleanup_mode import RequireArtifactRegistryCleanupMode
from sarj_iac_lint.rules.require_prevent_destroy import RequirePreventDestroyOnIrreplaceable


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block
    from sarj_iac_lint.rule_base import Rule


@dataclass(frozen=True, slots=True)
class _ExpectedFinding:
    code: str
    severity: DefaultLevel


def _example(
    rule: type[Rule],
    example_id: str,
    tmp_path: Path,
    *,
    filename: str,
    expected: tuple[_ExpectedFinding, ...],
) -> tuple[Block, ...]:
    example = rule.public_examples()[example_id]
    assert set(example.files) == {filename}
    assert example.focus_path == filename
    assert example.expected_count == len(expected)
    assert example.outcome is (ExampleOutcome.MATCH if expected else ExampleOutcome.NO_MATCH)
    case_dir = tmp_path / example_id
    case_dir.mkdir()
    main = case_dir / example.focus_path
    main.write_text(example.focus_source)

    findings = analyze(list(REGISTRY), [main])

    assert tuple(_ExpectedFinding(hit.code, hit.severity) for hit in findings) == expected
    parsed = document(example.focus_source)
    assert not parsed.attributes
    return parsed.blocks


def _assert_attributes(block: Block, expected: dict[str, str], *, child_types: tuple[str, ...] = ()) -> None:
    assert tuple(child.type for child in block.blocks) == child_types
    assert len(block.attributes) == len(expected)
    assert {a.name: tokens(a.value) for a in block.attributes} == {k: tokens(v) for k, v in expected.items()}


def test_artifact_registry_cleanup_mode_examples(tmp_path: Path, subtests: pytest.Subtests) -> None:
    base_attrs = {
        "repository_id": '"images"',
        "location": "var.region",
        "format": '"DOCKER"',
        "deletion_policy": '"PREVENT"',
    }
    cases = (
        ("implicit-mode", (_ExpectedFinding("SARJ291", DefaultLevel.WARNING),), base_attrs),
        ("preview-deletions", (), {**base_attrs, "cleanup_policy_dry_run": "true"}),
    )
    for example_id, expected, attrs in cases:
        with subtests.test(example_id=example_id):
            [repo] = _example(
                RequireArtifactRegistryCleanupMode, example_id, tmp_path, filename="main.tf", expected=expected
            )
            assert (repo.type, repo.labels) == ("resource", ("google_artifact_registry_repository", "images"))
            _assert_attributes(repo, attrs, child_types=("cleanup_policies",))
            [policy] = repo.blocks
            assert policy.labels == ()
            _assert_attributes(policy, {"id": '"old-untagged"', "action": '"DELETE"'}, child_types=("condition",))
            [condition] = policy.blocks
            assert condition.labels == ()
            _assert_attributes(condition, {"tag_state": '"UNTAGGED"', "older_than": '"2592000s"'})


def test_prevent_destroy_examples(tmp_path: Path, subtests: pytest.Subtests) -> None:
    bucket = {"name": '"records"', "location": "var.region", "uniform_bucket_level_access": "true"}
    key = {"name": '"recordings"', "key_ring": "google_kms_key_ring.recordings.id"}
    error = (_ExpectedFinding("SARJ203", DefaultLevel.ERROR),)
    cases = (
        ("unguarded-bucket", "storage.tf", ("google_storage_bucket", "records"), error, bucket),
        (
            "protected-bucket",
            "storage.tf",
            ("google_storage_bucket", "records"),
            (),
            {**bucket, "deletion_policy": '"PREVENT"'},
        ),
        (
            "destructive-unguarded-bucket",
            "storage.tf",
            ("google_storage_bucket", "records"),
            error,
            {**bucket, "force_destroy": "true"},
        ),
        (
            "destructive-provider-guarded-bucket",
            "storage.tf",
            ("google_storage_bucket", "records"),
            (),
            {**bucket, "force_destroy": "true", "deletion_policy": '"PREVENT"'},
        ),
        ("unguarded-kms-key", "kms.tf", ("google_kms_crypto_key", "recordings"), error, key),
        (
            "protected-kms-key",
            "kms.tf",
            ("google_kms_crypto_key", "recordings"),
            (),
            {**key, "deletion_policy": '"PREVENT"'},
        ),
    )
    for example_id, filename, labels, expected, attrs in cases:
        with subtests.test(example_id=example_id):
            [resource] = _example(
                RequirePreventDestroyOnIrreplaceable, example_id, tmp_path, filename=filename, expected=expected
            )
            assert (resource.type, resource.labels) == ("resource", labels)
            _assert_attributes(resource, attrs)


def test_all_public_destroy_examples_are_covered() -> None:
    assert set(RequireArtifactRegistryCleanupMode.public_examples()) == {
        "implicit-mode",
        "preview-deletions",
    }
    assert set(RequirePreventDestroyOnIrreplaceable.public_examples()) == {
        "unguarded-bucket",
        "protected-bucket",
        "unguarded-kms-key",
        "protected-kms-key",
        "destructive-unguarded-bucket",
        "destructive-provider-guarded-bucket",
    }
