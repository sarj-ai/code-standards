from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, final, override

from sarj_rule_contracts import TextEdit

from sarj_iac_lint._hcl import blocks, call_arguments, located_tokens, object_members, physical_lines, tokens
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
    from collections.abc import Iterable, Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Token

_BUILT_MEMBER = re.compile(
    r'"serviceAccount:\$\{\s*(?P<account>(?:data\.)?google_service_account\.[A-Za-z_][\w-]*(?:\[[^\[\]{}*]+\])?)\.email\s*\}"'
)
_EACH_MEMBER = re.compile(r'"serviceAccount:\$\{\s*each\.value(?:\.email)?\s*\}"')
_EACH_NOT_KEY = re.compile(r"\beach\b(?!\s*\.\s*key\b)")
_ACCOUNT = re.compile(r"(?:data\.)?google_service_account\.[A-Za-z_][\w-]*?(?:\[[^\[\]]+\])?(?P<email>\.email)?")


@dataclass(frozen=True, slots=True)
class _BuiltMember:
    token: Token
    replacement: str
    emails: tuple[Token, ...] = ()


def _grant(member: str) -> dict[str, str]:
    return {
        "main.tf": 'resource "google_storage_bucket_iam_member" "reader" {\n'
        "  bucket = google_storage_bucket.reports.name\n"
        '  role   = "roles/storage.objectViewer"\n'
        f"  member = {member}\n"
        "}\n"
    }


def _loop(attribute: str, member: str) -> dict[str, str]:
    return {
        "main.tf": 'resource "google_project_iam_member" "logs" {\n'
        f"  for_each = {{ api = google_service_account.api.{attribute} }}\n"
        "  project  = var.project\n"
        '  role     = "roles/logging.logWriter"\n'
        f"  member   = {member}\n"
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
        remediation='In a loop, let for_each carry `member`. Elsewhere, replace `"serviceAccount:${google_service_account.NAME.email}"` with `google_service_account.NAME.member`.',
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only google_service_account resources and data sources referenced directly in .tf files are checked.",
            "Emails from variables, locals, module outputs and other resource types are not reported.",
            "In a loop, each.value is followed only when every entry of for_each is written out as a service account.",
            "Loops of modules and dynamic blocks, and an email read more than once in a resource, are not reported.",
            "Values that an override file reads from the same loop are not seen.",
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
            "looped-emails": RuleExample(
                title="A loop can carry the members instead of the emails",
                outcome=ExampleOutcome.MATCH,
                files=_loop("email", '"serviceAccount:${each.value}"'),
                fixed_files=_loop("member", "each.value"),
                focus_path="main.tf",
                expected_count=1,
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
                ("read .member instead of .email in for_each, and " if built.emails else "")
                + f"use {built.replacement} instead of building the same string from the email",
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
    for block in blocks(source):
        if block.type == "resource" and (loop := block.attribute("for_each")) is not None:
            yield from _looped_members(loop, [token for token in found if block.line <= token.line <= block.end_line])


def _looped_members(loop: Attribute, body: Sequence[Token]) -> Iterator[_BuiltMember]:
    if any(token.text == "iterator" for token in body):
        return
    value = tokens(loop.value)
    after_name = [token for token in body if (token.line, token.col) > (loop.line, loop.col)]
    emails = _email_tokens(after_name[: len(value) + 1])
    members = [token for index, token in enumerate(body) if _is_each_member(token) and not _is_object_key(body, index)]
    accounts = _accounts(value)
    if set(accounts) == {None} and not emails:
        yield from (_BuiltMember(token, "each.value.member") for token in members if ".email" in token.text)
    elif (
        set(accounts) == {".email"}
        and len(emails) == len(accounts)
        and len(members) == 1
        and ".email" not in members[0].text
        and sum(len(_EACH_NOT_KEY.findall(token.text)) for token in body) == 1
    ):
        yield _BuiltMember(members[0], "each.value", emails)


def _is_each_member(token: Token) -> bool:
    return _EACH_MEMBER.fullmatch(token.text) is not None


def _email_tokens(value: Sequence[Token]) -> tuple[Token, ...]:
    return tuple(
        token
        for before, token in pairwise(value)
        if token.text.endswith(".email") or (token.text == "email" and before.text in {"]", "."})
    )


def _accounts(value: tuple[str, ...]) -> list[str | None]:
    entries: Iterable[tuple[str, ...]]
    match value:
        case ("{", "for", *_):
            entries = _comprehension_results(value[2:-1])
        case ("{", *_):
            entries = (object_members(value) or {}).values()
        case ("merge", "(", *_):
            entries = call_arguments(value) or ()
        case _:
            account = _ACCOUNT.fullmatch("".join(value))
            return ["other"] if account is None else [account["email"]]
    return [account for entry in entries for account in _accounts(entry)] or ["other"]


def _comprehension_results(value: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    for index, pair in enumerate(pairwise(value)):
        if pair == ("=", ">"):
            result = value[index + 2 :]
            yield result[: result.index("if")] if "if" in result else result
            return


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
            for email in built.emails:
                end = offsets[email.line - 1] + email.col - 1 + len(email.text)
                edits.append(TextEdit(end - len("email"), end, "member"))
    return edits
