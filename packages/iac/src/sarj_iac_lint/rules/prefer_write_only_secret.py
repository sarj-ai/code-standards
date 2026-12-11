from __future__ import annotations

import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import tokens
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
_GENERATED = re.compile(r"(?<![\w.])(?:random_password|random_bytes|tls_private_key)\.")
_VARIABLE = re.compile(r"(?<![\w.])var\.(\w+)")
_EMPTY_SESSION = TerraformSession({})


@final
class PreferWriteOnlySecret(Rule):
    id = "prefer-write-only-secret"
    code = "SARJ246"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Keep generated and stored secrets out of Terraform state with write-only arguments.",
        rationale=(
            "A secret version's secret_data and the result of a managed random_password, random_bytes or "
            "tls_private_key are saved in plain text in Terraform state, so every identity that can read the state "
            "bucket or a plan can read the secret."
        ),
        remediation=(
            "Write the value with secret_data_wo and secret_data_wo_version, and declare generators as ephemeral "
            '"random_password" (or ephemeral "tls_private_key") so the value never reaches state.'
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports secret_data on Secret Manager secret versions whose value or for_each reads a managed random_password, random_bytes or tls_private_key, or a variable declared sensitive in the same module directory, unless secret_data is in ignore_changes. Locals, data sources and other references are not followed.",
            "Reports every managed random_password, random_bytes and tls_private_key resource; ephemeral blocks are the strong form.",
            "secret_data copied from a service account key, an HMAC key secret or a Redis AUTH string gets a keyless-access message, since the provider keeps those in state anyway; database user passwords and Kubernetes Secret data are not reported.",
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
            if kind in _VERSIONS and data is not None and _stored(block, data.value, sensitive):
                source_key = _COMPUTED.search(data.value)
                findings.append(
                    Diagnostic(
                        path,
                        data.line,
                        data.col,
                        self.code,
                        f"{source_key.group(0)} is a provider-computed secret that stays in Terraform state; use "
                        "keyless access (workload identity, impersonation or IAM authentication) instead of storing it"
                        if source_key
                        else "secret_data saves the secret in Terraform state; write it with secret_data_wo and "
                        "secret_data_wo_version instead",
                        severity=DefaultLevel.WARNING,
                    )
                )
            elif kind in _GENERATORS:
                findings.append(
                    Diagnostic(
                        path,
                        block.line,
                        block.col,
                        self.code,
                        f'{kind}.{name} saves its result in Terraform state; declare it as ephemeral "{kind}" and '
                        "pass the result to a write-only argument such as secret_data_wo",
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings


def _stored(block: Block, value: str, sensitive: set[str]) -> bool:
    each = block.attribute("for_each")
    text = f"{value} {each.value if each is not None else ''}"
    secret = (
        _GENERATED.search(text) is not None
        or _COMPUTED.search(text) is not None
        or not sensitive.isdisjoint(_VARIABLE.findall(text))
    )
    lifecycle = block.child("lifecycle")
    ignored = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    return secret and (ignored is None or {"secret_data", "all"}.isdisjoint(tokens(ignored.value)))
