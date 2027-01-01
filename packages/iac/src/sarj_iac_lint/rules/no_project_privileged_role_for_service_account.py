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


_PRIVILEGED_ROLES = frozenset(
    {
        "roles/iam.serviceAccountTokenCreator",
        "roles/storage.admin",
        "roles/storage.folderAdmin",
        "roles/storage.objectAdmin",
    }
)


@final
class NoProjectPrivilegedRoleForServiceAccount(Rule):
    id = "no-project-privileged-role-for-service-account"
    code = "SARJ235"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary=(
            "Grant service accounts token-creator or storage-admin roles on the resource they need, "
            "not on the whole project."
        ),
        rationale=(
            "A project-level `roles/iam.serviceAccountTokenCreator` grant lets the workload mint tokens for every "
            "service account in the project, and a project-level `roles/storage.objectAdmin` grant lets it rewrite "
            "every bucket, including Terraform state."
        ),
        remediation=(
            "Grant token creation with `google_service_account_iam_member` on the one service account, and object "
            "access with a bucket IAM member or an IAM `condition` limiting the buckets."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only google_project_iam_member and google_project_iam_binding resources in .tf files are checked.",
            "Roles can be static strings or literal for_each role sets through same-file locals. Members must directly declare `serviceAccount:` strings or templates, or read a service account's `member`.",
            "For `role = local.roles[count.index]`, `count = length(local.roles)` must use the same local. It must resolve through unique same-file declarations to a tuple of literal strings.",
            "A role projected from `merge([for k, roles in <literal map> : { for role in roles : <key> => { role = role } }]...)` is resolved only when the map holds literal string tuples, the comprehensions have no filters or grouping, and every rendered key is unique.",
            "For dynamic conditions comparing a literal role against the grant's role-set iterator, literal empty or singleton tuple branches determine which roles receive a condition. IAM condition expressions are outside the scope of this check.",
            "Human users and groups are not reported.",
        ),
        examples={
            example_id: RuleExample(
                title=title,
                outcome=outcome,
                files={"main.tf": source},
                focus_path="main.tf",
                expected_count=count,
                public=True,
            )
            for example_id, title, outcome, source, count in (
                (
                    "project-token-creator",
                    "A service account can impersonate every project service account",
                    ExampleOutcome.MATCH,
                    (
                        'locals { runtime_roles = ["roles/cloudsql.client", "roles/iam.serviceAccountTokenCreator"] }\n'
                        'resource "google_project_iam_member" "runtime" {\n'
                        "  for_each = toset(local.runtime_roles)\n"
                        "  project  = google_service_account.runtime.project\n"
                        "  role     = each.value\n"
                        "  member   = google_service_account.runtime.member\n"
                        "}\n"
                    ),
                    1,
                ),
                (
                    "self-token-creator",
                    "A service account signs only as itself",
                    ExampleOutcome.NO_MATCH,
                    (
                        'resource "google_service_account_iam_member" "runtime_self" {\n'
                        "  service_account_id = google_service_account.runtime.name\n"
                        '  role               = "roles/iam.serviceAccountTokenCreator"\n'
                        "  member             = google_service_account.runtime.member\n"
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
                f"Project IAM grants {', '.join(grant.roles)} to a service account without a condition; grant it on "
                "the service account or bucket it needs",
                severity=DefaultLevel.ERROR,
            )
            for grant in unconditioned_service_account_grants(source, _PRIVILEGED_ROLES)
        ]
