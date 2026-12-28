from __future__ import annotations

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
from sarj_iac_lint.rules._service_account_grant import unconditioned_service_account_grants


if TYPE_CHECKING:
    from pathlib import Path


_SECRET_ROLES = frozenset({"roles/secretmanager.secretAccessor", "roles/secretmanager.admin"})


@final
class NoProjectSecretAccessForServiceAccount(Rule):
    id = "no-project-secret-access-for-service-account"
    code = "SARJ213"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Grant service accounts Secret Manager access per secret, not on the project.",
        rationale=(
            "A project-level Secret Manager accessor grant lets the workload read every secret in the project, "
            "so removing one secret's environment variable from the service does not remove its access."
        ),
        remediation=(
            "Grant `roles/secretmanager.secretAccessor` with `google_secret_manager_secret_iam_member` on each "
            "secret the service account needs."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only google_project_iam_member and google_project_iam_binding resources in .tf files are checked.",
            "Roles can be static strings or literal for_each role sets through same-file locals and joins. Members must directly declare `serviceAccount:` strings or templates, or read a service account's `member`, individually or in a list, including up to 32 nested `toset` and `tolist` conversions.",
            "For `role = local.roles[count.index]`, `count = length(local.roles)` must use the same local. It must resolve through unique same-file declarations to a tuple of literal strings.",
            "For dynamic conditions comparing a literal role against the grant's role-set iterator, literal empty or singleton tuple branches determine which roles receive a condition. IAM condition expressions are outside the scope of this check.",
            "Human users and groups are not reported, and access inherited from folders or organizations is not inferred.",
        ),
        examples={
            example_id: RuleExample(
                title=title,
                outcome=outcome,
                files={"main.tf": source},
                focus_path="main.tf",
                expected_count=count,
                public=True,
                scenario=(
                    "static-role-principal"
                    if example_id in {"joined-project-secret-accessor", "transformed-human-member"}
                    else "primary"
                ),
            )
            for example_id, title, outcome, source, count in (
                (
                    "project-secret-accessor",
                    "A service account can read every project secret",
                    ExampleOutcome.MATCH,
                    (
                        'resource "google_project_iam_member" "api" {\n'
                        "  project = google_secret_manager_secret.api_key.project\n"
                        '  role    = "roles/secretmanager.secretAccessor"\n'
                        "  member  = google_service_account.api.member\n"
                        "}\n"
                    ),
                    1,
                ),
                (
                    "joined-project-secret-accessor",
                    "A static role expression still grants project-wide access",
                    ExampleOutcome.MATCH,
                    (
                        'resource "google_project_iam_member" "api" {\n'
                        "  project = var.project\n"
                        '  role    = join("", ["roles/secret", "manager.secretAccessor"])\n'
                        '  member  = "serviceAccount:worker@example.com"\n}\n'
                    ),
                    1,
                ),
                (
                    "transformed-human-member",
                    "A source string does not prove the resulting identity",
                    ExampleOutcome.NO_MATCH,
                    (
                        'resource "google_project_iam_member" "api" {\n'
                        "  project = var.project\n"
                        '  role    = join("", ["roles/secret", "manager.secretAccessor"])\n'
                        '  member  = replace("serviceAccount:eng@example.com", "serviceAccount:", "group:")\n}\n'
                    ),
                    0,
                ),
                (
                    "per-secret-accessor",
                    "A service account reads only the secret it needs",
                    ExampleOutcome.NO_MATCH,
                    (
                        'resource "google_secret_manager_secret_iam_member" "api" {\n'
                        "  secret_id = google_secret_manager_secret.api_key.id\n"
                        '  role      = "roles/secretmanager.secretAccessor"\n'
                        "  member    = google_service_account.api.member\n"
                        "}\n"
                    ),
                    0,
                ),
            )
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "role" not in source:
            return []
        return [
            Diagnostic(
                path,
                grant.block.line,
                grant.block.col,
                self.code,
                f"Project IAM grants {', '.join(grant.roles)} to a service account; grant it on each secret "
                "with google_secret_manager_secret_iam_member",
                severity=DefaultLevel.ERROR,
            )
            for grant in unconditioned_service_account_grants(source, _SECRET_ROLES)
        ]
