from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import balanced_blocks, object_key_indices


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_ALLOWLIST_NAME = re.compile(r"allow|audience", re.IGNORECASE)
_SERVICE_ACCOUNT_DOMAIN = ".iam.gserviceaccount.com"
_CONSTRUCTED_EMAIL = re.compile(r"@[^\s\"@]*\$\{[^\s\"@]*\.iam\.gserviceaccount\.com")
_URL = re.compile(r"https?://")
_OPENERS = frozenset({"{", "[", "("})
_CLOSERS = frozenset({"}", "]", ")"})
_EXEMPT_ATTRIBUTES = frozenset({"custom_audiences"})
_EXEMPT_RESOURCES = frozenset({"google_iam_workload_identity_pool_provider", "google_iam_workforce_pool_provider"})


@dataclass(frozen=True, slots=True)
class _Entry:
    line: int
    col: int
    key: str
    literal: str


@final
class NoLiteralIdentityInAllowlist(Rule):
    id = "no-literal-identity-in-allowlist"
    code = "SARJ229"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="An identity or audience allowlist should reference the resource that owns it, not a hand-copied literal.",
        rationale=(
            "A service account email or token audience typed into an allowlist drifts when the account or service is "
            "renamed or recreated, and the caller then fails authentication with no plan-time signal."
        ),
        remediation=(
            "Reference the owning resource, for example the service account's `email` or the service's `uri`, so the "
            "allowlist changes with the resource."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only attributes, object keys and variable defaults whose name contains `allow` or `audience` are checked.",
            (
                "A service account email is reported when a string builds it by hand with an interpolated project before "
                "`.iam.gserviceaccount.com`; a fully literal address could name an account outside the repository and is "
                "not reported. An audience is reported when it is a plain http(s) URL string without interpolation."
            ),
            "Values reached through locals, module outputs or functions are not followed, and `.tfvars` files are not read.",
            (
                "Workload identity pool provider resources and a service's own `custom_audiences` are exempt, since "
                "they declare an audience rather than reference one."
            ),
        ),
        examples=(
            RuleExample(
                example_id="literal-email",
                title="An allowlist spells out a service account email",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'module "api" {\n  source          = "./api"\n'
                        '  allowed_callers = ["caller@${var.project}.iam.gserviceaccount.com"]\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="resource-reference",
                title="An allowlist references the service account",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'module "api" {\n  source          = "./api"\n'
                        "  allowed_callers = [google_service_account.caller.email]\n}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        lowered = source.lower()
        if path.suffix.lower() != ".tf" or ("allow" not in lowered and "audience" not in lowered):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for block in top:
            for entry in _literal_entries(block):
                kind = "service account email" if _SERVICE_ACCOUNT_DOMAIN in entry.literal else "audience URL"
                findings.append(
                    Diagnostic(
                        path,
                        entry.line,
                        entry.col,
                        self.code,
                        f"{entry.key} contains a hand-copied {kind}; reference the resource that owns it instead",
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings


def _literal_entries(block: Block) -> Iterator[_Entry]:
    if block.type == "resource" and block.labels[:1] and block.labels[0] in _EXEMPT_RESOURCES:
        return
    variable_default = block.type == "variable" and bool(block.labels) and _ALLOWLIST_NAME.search(block.labels[0])
    for attribute in block.attributes:
        if attribute.name in _EXEMPT_ATTRIBUTES:
            continue
        if variable_default and attribute.name == "default":
            yield from _flagged(tokens(attribute.value), block.labels[0], attribute.line, attribute.col)
        elif _ALLOWLIST_NAME.search(attribute.name):
            yield from _flagged(tokens(attribute.value), attribute.name, attribute.line, attribute.col)
        else:
            yield from _object_entries(tokens(attribute.value), attribute.line, attribute.col)
    for child in block.blocks:
        yield from _literal_entries(child)


def _object_entries(parts: tuple[str, ...], line: int, col: int) -> Iterator[_Entry]:
    for index in object_key_indices(parts):
        if parts[index].startswith('"${'):
            continue
        key = parts[index].strip('"')
        if _ALLOWLIST_NAME.search(key):
            yield from _flagged(_entry_value(parts, index + 2), key, line, col)


def _entry_value(parts: tuple[str, ...], start: int) -> tuple[str, ...]:
    depth = 0
    for index in range(start, len(parts)):
        part = parts[index]
        if part in _OPENERS:
            depth += 1
        elif part in _CLOSERS:
            if depth == 0:
                return parts[start:index]
            depth -= 1
        elif depth == 0 and index + 1 < len(parts) and parts[index + 1] == "=" and index > start:
            return parts[start:index]
    return parts[start:]


def _flagged(parts: tuple[str, ...], key: str, line: int, col: int) -> Iterator[_Entry]:
    for part in parts:
        if not part.startswith('"'):
            continue
        if _is_constructed_service_account(part):
            yield _Entry(line, col, key, part)
        elif (
            "audience" in key.lower()
            and "${" not in part
            and (value := literal_string(part)) is not None
            and _URL.match(value)
        ):
            yield _Entry(line, col, key, value)


def _is_constructed_service_account(part: str) -> bool:
    return bool(_CONSTRUCTED_EMAIL.search(part))
