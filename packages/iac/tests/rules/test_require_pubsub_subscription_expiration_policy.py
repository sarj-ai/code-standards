from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_pubsub_subscription_expiration_policy import (
    RequirePubsubSubscriptionExpirationPolicy,
)


_RESOURCE = 'resource "google_pubsub_subscription" "events"'
_RULE = RequirePubsubSubscriptionExpirationPolicy()


def test_documented_examples() -> None:
    verify_native_rule(RequirePubsubSubscriptionExpirationPolicy, analyze)


@pytest.mark.parametrize(
    ("path", "source", "line"),
    [
        (Path("main.tf"), f"{_RESOURCE} {{\n  lifecycle {{ prevent_destroy = true }}\n}}", 1),
        (Path("main.tf"), f'# expiration_policy {{ ttl = "" }}\n{_RESOURCE} {{}}', 2),
        (Path("main.tf"), f'{_RESOURCE} {{\n  dynamic "retry_policy" {{\n    content {{}}\n  }}\n}}', 1),
        (Path("main.tf"), f'{_RESOURCE} {{\n  labels = {{ expiration_policy = "keep" }}\n}}', 1),
        (Path("main.tf.json"), '{"resource": {"google_pubsub_subscription": {\n"events": {"name": "events"}}}}', 2),
        (
            Path("main.tf.json"),
            '{"resource": {"google_pubsub_subscription": {"events": {"expiration_policy": []}}}}',
            1,
        ),
        (
            Path("main.tf.json"),
            (
                '{"resource":{"google_pubsub_subscription":{"events":{"dynamic":'
                '[{"retry_policy":{"for_each":[1],"content":{}}}]}}}}'
            ),
            1,
        ),
    ],
)
def test_reports_omitted_policy(path: Path, source: str, line: int) -> None:
    findings = _RULE.check(path, source)
    assert [(d.line, d.code, d.severity) for d in findings] == [(line, "SARJ287", DefaultLevel.WARNING)]
    assert "google_pubsub_subscription.events" in findings[0].message
    assert 'expiration_policy { ttl = "" }' in findings[0].message


def test_leaves_ttl_validation_to_provider_and_skips_unrelated_blocks(subtests: pytest.Subtests) -> None:
    cases = [
        (Path("main.tf"), f'{_RESOURCE} {{\n  expiration_policy {{ ttl = "" }}\n}}'),
        (Path("main.tf"), f'{_RESOURCE} {{\n  expiration_policy {{ ttl = "2678400s" }}\n}}'),
        (Path("main.tf"), f"{_RESOURCE} {{\n  expiration_policy {{ ttl = var.duration }}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  expiration_policy {{}}\n}}"),
        (Path("main.tf"), f"{_RESOURCE} {{\n  expiration_policy {{ ttl = null }}\n}}"),
        (
            Path("main.tf"),
            (
                f'{_RESOURCE} {{\n  dynamic "expiration_policy" {{\n'
                "    for_each = var.policies\n    content { ttl = expiration_policy.value }\n  }\n}"
            ),
        ),
        (
            Path("main.tf.json"),
            '{"resource":{"google_pubsub_subscription":{"events":{"expiration_policy":{"ttl":""}}}}}',
        ),
        (
            Path("main.tf.json"),
            '{"resource":{"google_pubsub_subscription":{"events":{"expiration_policy":[{"ttl":"2678400s"}]}}}}',
        ),
        (
            Path("main.tf.json"),
            (
                '{"resource":{"google_pubsub_subscription":{"events":{"dynamic":'
                '{"expiration_policy":{"for_each":[1],"content":{"ttl":""}}}}}}}'
            ),
        ),
        (
            Path("main.tf.json"),
            (
                '{"resource":{"google_pubsub_subscription":{"events":{"dynamic":'
                '[{"expiration_policy":{"for_each":[1],"content":{"ttl":""}}}]}}}}'
            ),
        ),
        (Path("main.tf"), 'data "google_pubsub_subscription" "existing" {}'),
        (Path("main.tf"), 'resource "google_pubsub_topic" "events" {}'),
        (Path("main.tf"), f"{_RESOURCE} {{"),
        (Path("main.tf.json"), '{"resource":'),
        (Path("override.tf"), f"{_RESOURCE} {{}}"),
        (Path("README.md"), f"{_RESOURCE} {{}}"),
    ]
    for path, source in cases:
        with subtests.test(path=path, source=source):
            assert _RULE.check(path, source) == []


def test_policy_can_come_from_a_sibling_override(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(f"{_RESOURCE} {{}}")
    (tmp_path / "events_override.tf").write_text(f'{_RESOURCE} {{\n  expiration_policy {{ ttl = "" }}\n}}')
    assert analyze([_RULE.id], [main]) == []


def test_suppression_applies_only_to_sarj287(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(
        'resource "google_pubsub_subscription" "a" {} # sarj-noqa: SARJ287 -- managed externally\n'
        'resource "google_pubsub_subscription" "b" {} # sarj-noqa: SARJ283 -- unrelated\n'
    )
    assert [item.line for item in analyze([_RULE.id], [main])] == [2]
