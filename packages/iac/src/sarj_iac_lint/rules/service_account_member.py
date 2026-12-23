from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import located_tokens, physical_lines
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


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Token

_BUILT_MEMBER = re.compile(
    r'"serviceAccount:\$\{\s*(?P<account>(?:data\.)?google_service_account\.[A-Za-z_][\w-]*(?:\[[^\[\]{}*]+\])?)\.email\s*\}"'
)


@dataclass(frozen=True, slots=True)
class _BuiltMember:
    token: Token
    replacement: str


def _grant(member: str) -> dict[str, str]:
    return {
        "main.tf": 'resource "google_storage_bucket_iam_member" "reader" {\n'
        "  bucket = google_storage_bucket.reports.name\n"
        '  role   = "roles/storage.objectViewer"\n'
        f"  member = {member}\n"
        "}\n"
    }


@final
class ServiceAccountMember(Rule):
    id = "service-account-member"
    code = "SARJ263"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Read a service account's IAM identity from its member attribute.",
        rationale=(
            "google_service_account exports `member`, which is `serviceAccount:` followed by the email and is known "
            "in a plan exactly when the email is. Building the same string by hand repeats a prefix that only the "
            "IAM API checks, at apply."
        ),
        remediation='Replace `"serviceAccount:${google_service_account.NAME.email}"` with `google_service_account.NAME.member`.',
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only google_service_account resources and data sources referenced directly in .tf files are checked.",
            "Emails from variables, locals, module outputs, each.value and other resource types are not reported.",
            "Strings inside heredocs, inside other templates or used as object keys are not reported.",
            "A mocked provider invents `member`, which IAM resources refuse; set it beside `email` in terraform tests.",
        ),
        examples={
            "built-member": RuleExample(
                title="The provider already exports this string",
                outcome=ExampleOutcome.MATCH,
                files=_grant('"serviceAccount:${google_service_account.reports.email}"'),
                fixed_files=_grant("google_service_account.reports.member"),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "variable-email": RuleExample(
                title="A plain email has no member attribute",
                outcome=ExampleOutcome.NO_MATCH,
                files=_grant('"serviceAccount:${var.reader_email}"'),
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf":
            return []
        return [
            Diagnostic(
                path,
                built.token.line,
                built.token.col,
                self.code,
                f"use {built.replacement} instead of building the same string from the email",
                severity=DefaultLevel.WARNING,
            )
            for built in _built_members(source)
        ]


def _built_members(source: str) -> Iterator[_BuiltMember]:
    if '"serviceAccount:${' not in source:
        return
    found = located_tokens(source)
    for index, token in enumerate(found):
        if (match := _BUILT_MEMBER.fullmatch(token.text)) is not None and not _is_object_key(found, index):
            yield _BuiltMember(token, f"{match['account']}.member")


def _is_object_key(found: Sequence[Token], index: int) -> bool:
    match found[index - 1 : index + 2]:
        case [before, _, after]:
            return after.text == "=" or (after.text == ":" and before.text != "?")
        case _:
            return False


def service_account_member_edits(source: str, diagnostics: Sequence[Diagnostic]) -> list[TextEdit]:
    allowed = {(diagnostic.line, diagnostic.col) for diagnostic in diagnostics}
    offsets = [0]
    for line in physical_lines(source, keepends=True):
        offsets.append(offsets[-1] + len(line))
    edits: list[TextEdit] = []
    for built in _built_members(source):
        token = built.token
        if (token.line, token.col) in allowed:
            start = offsets[token.line - 1] + token.col - 1
            edits.append(TextEdit(start, start + len(token.text), built.replacement))
    return edits
