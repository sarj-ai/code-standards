from __future__ import annotations

import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import call_arguments, literal_string, object_members, strip_outer_parentheses, tokens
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
from sarj_iac_lint.rules._expressions import variables
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_VERSIONS = frozenset({"google_secret_manager_secret_version", "google_secret_manager_regional_secret_version"})
_GENERATORS = frozenset({"random_password", "random_bytes", "tls_private_key"})
_LABEL_COUNT = 2
_COMPUTED = re.compile(
    r"(?:google_service_account_key\.[\w-]+(?:\[[^]]*\])?\.private_key|google_redis_instance\.[\w-]+(?:\[[^]]*\])?\.auth_string"
    r"|google_storage_hmac_key\.[\w-]+(?:\[[^]]*\])?\.secret)(?![\w-])"
)
_RETAINED_SECRET = re.compile(
    r"(?P<service_token>cloudflare_zero_trust_access_service_token\.[\w-]+(?:\[0\])?\.client_secret)"
    r"|data\.cloudflare_zero_trust_tunnel_cloudflared_token\.[\w-]+(?:\[0\])?\.token"
)
_GENERATED = re.compile(r"(?<![\w.])(?:random_password|random_bytes|tls_private_key)\.")
_VARIABLE = re.compile(r"(?<![\w.])var\.(\w+)")
_EMPTY_SESSION = TerraformSession({})
_KEYLESS_ACCESS = "use keyless access (workload identity, impersonation or IAM authentication) instead of storing it"
_GENERATOR_MIGRATION = (
    "An ephemeral value from this generator changes each run. In Secret Manager, to keep a secret in use, "
    "review each plan. Stop if it removes or replaces the active version or any consumer cannot migrate safely. "
    "With the generator still managed, store the current value using secret_data_wo. Switch every other consumer "
    "to that exact version via a native secret reference or a supported ephemeral read. "
    "Only then make the generator ephemeral without changing secret_data_wo_version."
)
WRITE_ONLY_REMEDIATION = (
    "secret_data saves the secret in Terraform state; write it with secret_data_wo and secret_data_wo_version instead"
)
ITERATED_COMPUTED_PREFIX = "each.value can include a provider-computed secret that stays in Terraform state"


@final
class PreferWriteOnlySecret(Rule):
    id = "prefer-write-only-secret"
    code = "SARJ246"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Keep generated and stored secrets out of Terraform state with write-only arguments.",
        rationale=(
            "A secret version's secret_data and the result of a managed random_password, random_bytes or "
            "tls_private_key are saved in plain text in Terraform state, so every identity that can read the state "
            "bucket or a plan can read the secret."
        ),
        remediation=(
            "Write new secrets with an ephemeral generator, secret_data_wo and secret_data_wo_version. "
            f"{_GENERATOR_MIGRATION} "
            "If switching to secret_data_wo would replace a version, stage a separate version while retaining "
            "the active one. An unchanged counter cannot prevent replacement. "
            'Where supported, read the stored version through ephemeral "google_secret_manager_secret_version" '
            "and pass the value to a write-only argument such as password_wo."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports secret_data on Secret Manager secret versions whose value or for_each reads a managed random_password, random_bytes or tls_private_key, or a variable declared sensitive in the same module directory, unless secret_data is in ignore_changes. Locals, other data sources and other references are not followed.",
            "Reports every managed random_password, random_bytes and tls_private_key resource; ephemeral blocks are the strong form.",
            "secret_data copied from a service account key, an HMAC key secret or a Redis AUTH string gets a keyless-access message, since the provider keeps those in state anyway. For for_each, this covers direct each.value over inline objects with a provider-computed secret as a member value. Database user passwords and Kubernetes Secret data are not reported.",
            "secret_data that is a Cloudflare Access service token's client_secret or a Cloudflare tunnel token data source's token, or jsonencode of an inline object (or of merge whose last argument is one) with that value as a member value, gets a write-only message, since the token resource or data source keeps it in state too.",
        ),
        examples={
            "secret-data": RuleExample(
                title="A managed generator and secret_data copy the secret into state",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "random_password" "db" {\n  length = 32\n}\n'
                    'resource "google_secret_manager_secret_version" "db" {\n'
                    "  secret      = google_secret_manager_secret.db.id\n"
                    "  secret_data = random_password.db.result\n}\n"
                },
                focus_path="main.tf",
                expected_count=2,
                public=True,
            ),
            "write-only": RuleExample(
                title="A write-only argument keeps the secret out of state",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'ephemeral "random_password" "db" {\n  length = 32\n}\n'
                    'resource "google_secret_manager_secret_version" "db" {\n'
                    "  secret                 = google_secret_manager_secret.db.id\n"
                    "  secret_data_wo         = ephemeral.random_password.db.result\n"
                    "  secret_data_wo_version = 1\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf":
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        sensitive = {
            name
            for name, block in variables(self.session.blocks(path) or top).items()
            if (flag := block.attribute("sensitive")) is not None and flag.value.strip() == "true"
        }
        findings: list[Diagnostic] = []
        for block in top:
            if block.type != "resource" or len(block.labels) != _LABEL_COUNT:
                continue
            kind, name = block.labels
            data = block.attribute("secret_data")
            if kind in _VERSIONS and data is not None:
                message = _stored_message(block, data.value, sensitive)
                if message is not None:
                    findings.append(
                        Diagnostic(path, data.line, data.col, self.code, message, severity=DefaultLevel.ERROR)
                    )
            elif kind in _GENERATORS:
                findings.append(
                    Diagnostic(
                        path,
                        block.line,
                        block.col,
                        self.code,
                        f'{kind}.{name} saves its result in Terraform state; declare it as ephemeral "{kind}" and '
                        f"pass the result to a write-only argument such as secret_data_wo. {_GENERATOR_MIGRATION}",
                        severity=DefaultLevel.ERROR,
                    )
                )
        return findings


def _stored_message(block: Block, value: str, sensitive: set[str]) -> str | None:
    lifecycle = block.child("lifecycle")
    ignored = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    if ignored is not None and not {"secret_data", "all"}.isdisjoint(tokens(ignored.value)):
        return None
    if (direct := _COMPUTED.search(value)) is not None and literal_string(value) is None:
        return f"{direct[0]} is a provider-computed secret that stays in Terraform state; {_KEYLESS_ACCESS}"
    if (retained := _retained_secret(value)) is not None:
        holder = "its service token" if retained["service_token"] else "its data source"
        return (
            f"{retained[0]} is already kept in Terraform state by {holder}, and secret_data saves another copy; "
            "write it with secret_data_wo and secret_data_wo_version instead"
        )

    each = block.attribute("for_each")
    if each is not None and (source := _computed_each_value(value, each.value)) is not None:
        return f"{ITERATED_COMPUTED_PREFIX} ({source}); {_KEYLESS_ACCESS}"

    expressions = (value,) if each is None else (value, each.value)
    if any(_GENERATED.search(expr) or not sensitive.isdisjoint(_VARIABLE.findall(expr)) for expr in expressions):
        return WRITE_ONLY_REMEDIATION
    return None


def _computed_each_value(value: str, collection: str) -> str | None:
    if strip_outer_parentheses(tokens(value)) != ("each.value",):
        return None
    members = object_members(strip_outer_parentheses(tokens(collection)))
    if members is None:
        return None
    for member in members.values():
        reference = "".join(strip_outer_parentheses(member))
        if _COMPUTED.fullmatch(reference):
            return reference
    return None


def _retained_secret(value: str) -> re.Match[str] | None:
    parts = strip_outer_parentheses(tokens(value))
    references = ("".join(parts),)
    if parts[:1] == ("jsonencode",) and (encoded := call_arguments(parts)) is not None and len(encoded) == 1:
        encoded_value = strip_outer_parentheses(encoded[0])
        if encoded_value[:1] == ("merge",) and (merged := call_arguments(encoded_value)):
            encoded_value = strip_outer_parentheses(merged[-1])
        members = object_members(encoded_value) or {}
        references = tuple("".join(strip_outer_parentheses(member)) for member in members.values())
    return next((match for reference in references if (match := _RETAINED_SECRET.fullmatch(reference))), None)
