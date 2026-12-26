from typing import TYPE_CHECKING, final, override

from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_ADDRESS_PARTS = 2
_SUBSCRIPTION = "google_pubsub_subscription"
_EXPIRATION_POLICY = "expiration_policy"
_EMPTY_SESSION = TerraformSession({})


@final
class RequirePubsubSubscriptionExpirationPolicy(Rule):
    id = "require-pubsub-subscription-expiration-policy"
    code = "SARJ287"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Set an explicit expiration_policy on every Google Pub/Sub subscription.",
        rationale=(
            "Pub/Sub can delete a new subscription after 31 days of inactivity when no expiration policy is set. "
            "Terraform's prevent_destroy cannot stop service-side expiry. A quiet subscriber can lose its backlog."
        ),
        remediation=(
            'Set expiration_policy { ttl = "" } to keep the subscription, or specify an inactivity duration '
            'such as "2678400s" to choose 31 days explicitly.'
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks resource declarations in Terraform and Terraform JSON. Skips modules with override files.",
            "Accepts dynamic expiration_policy blocks without evaluating for_each. The provider validates ttl.",
            "Does not infer instance counts or the effective policy on existing subscriptions.",
        ),
        examples={
            "implicit-expiry": RuleExample(
                title="Omitting expiration_policy inherits Cloud Pub/Sub's 31-day inactivity deletion default",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": (
                        'resource "google_pubsub_subscription" "events" {\n'
                        '  name  = "events-sub"\n'
                        "  topic = google_pubsub_topic.events.name\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-never-expire": RuleExample(
                title='Setting expiration_policy { ttl = "" } disables inactivity deletion',
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        'resource "google_pubsub_subscription" "events" {\n'
                        '  name  = "events-sub"\n'
                        "  topic = google_pubsub_topic.events.name\n\n"
                        "  expiration_policy {\n"
                        '    ttl = ""\n'
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(
        self,
        *,
        session: TerraformSession = _EMPTY_SESSION,  # sarj-noqa: SARJ468 -- Registry callers construct rules without a session.
    ) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if is_terraform_override(path) or self.session.has_overrides(path):
            return []
        try:
            top = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                (
                    f"google_pubsub_subscription.{block.labels[1]} omits expiration_policy. Pub/Sub can delete a new "
                    'subscription after 31 days of inactivity. Set expiration_policy { ttl = "" } to keep it or '
                    "specify an explicit inactivity duration."
                ),
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] == _SUBSCRIPTION
            if not _declares_policy(block)
        ]


def _declares_policy(block: Block) -> bool:
    if block.child(_EXPIRATION_POLICY) is not None:
        return True
    return any(
        child.labels == (_EXPIRATION_POLICY,) or (not child.labels and child.child(_EXPIRATION_POLICY) is not None)
        for child in block.blocks
        if child.type == "dynamic"
    )
