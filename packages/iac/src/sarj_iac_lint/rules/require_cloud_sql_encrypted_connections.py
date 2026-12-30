from __future__ import annotations

from typing import TYPE_CHECKING, Literal, NamedTuple, final, override

from sarj_iac_lint._hcl import literal_string, literal_token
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_INSTANCE = "google_sql_database_instance"
_PERMISSIVE_SSL_MODE = "ALLOW_UNENCRYPTED_AND_ENCRYPTED"
_ENCRYPT = 'set ssl_mode = "ENCRYPTED_ONLY". First make sure that every client connects with TLS'


class _Finding(NamedTuple):
    line: int
    col: int
    message: str


@final
class RequireCloudSqlEncryptedConnections(Rule):
    id = "require-cloud-sql-encrypted-connections"
    code = "SARJ241"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary=(
            "Require Cloud SQL instances to reject unencrypted client connections and to keep public IPv4 off "
            "unless it is an explicit choice."
        ),
        rationale=(
            "Without ssl_mode, or with ALLOW_UNENCRYPTED_AND_ENCRYPTED, the instance accepts plaintext database "
            "sessions; a hard-coded ipv4_enabled = true gives every environment a public address with no "
            "per-environment opt-out."
        ),
        remediation=(
            'Set ssl_mode = "ENCRYPTED_ONLY" (or TRUSTED_CLIENT_CERTIFICATE_REQUIRED) in settings.ip_configuration '
            "and drive ipv4_enabled from a variable that defaults to false. Set ipv4_enabled in every ip_configuration block: "
            "the provider turns the public address on when it is missing. Check the clients first: the instance refuses "
            "new connections without TLS, and turning public IPv4 off releases the address."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only literal values are judged; ssl_mode or ipv4_enabled set from an expression is not reported.",
            "An ip_configuration without ipv4_enabled is not reported, although the provider then uses true.",
            "Variable defaults, tfvars, connector_enforcement, authorized networks and backups are not checked.",
            "A clone or replica that inherits its settings and declares no ip_configuration is still reported.",
        ),
        examples={
            "missing-ssl-mode": RuleExample(
                title="Instance accepts unencrypted connections",
                outcome=ExampleOutcome.MATCH,
                files={
                    "sql.tf": f'resource "{_INSTANCE}" "main" {{\n'
                    "  settings {\n"
                    "    ip_configuration {\n"
                    "      ipv4_enabled = false\n"
                    "    }\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="sql.tf",
                expected_count=1,
                public=True,
            ),
            "encrypted-only": RuleExample(
                title="Instance requires encrypted connections",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "sql.tf": f'resource "{_INSTANCE}" "main" {{\n'
                    "  settings {\n"
                    "    ip_configuration {\n"
                    '      ssl_mode     = "ENCRYPTED_ONLY"\n'
                    "      ipv4_enabled = var.public_ipv4_enabled\n"
                    "    }\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="sql.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _INSTANCE not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(path, found.line, found.col, self.code, found.message, severity=DefaultLevel.ERROR)
            for block in top
            if block.type == "resource" and block.labels[:1] == (_INSTANCE,)
            for found in _findings(block)
        ]


def _findings(instance: Block) -> Iterator[_Finding]:
    name = f'{_INSTANCE} "{instance.labels[-1]}"'
    configurations = [ip for settings in _bodies(instance, "settings") for ip in _bodies(settings, "ip_configuration")]
    if not configurations:
        yield _Finding(
            instance.line,
            instance.col,
            f"{name} has no settings.ip_configuration ssl_mode; {_ENCRYPT}, and set ipv4_enabled in the new block, because it defaults to true",
        )
    for configuration in configurations:
        ssl_mode = configuration.attribute("ssl_mode")
        if ssl_mode is None:
            yield _Finding(configuration.line, configuration.col, f"{name} has no ssl_mode; {_ENCRYPT}")
        elif literal_string(ssl_mode.value) == _PERMISSIVE_SSL_MODE:
            yield _Finding(ssl_mode.line, ssl_mode.col, f"{name} accepts unencrypted connections; {_ENCRYPT}")
        public = configuration.attribute("ipv4_enabled")
        if public is not None and literal_token(public.value) == "true":
            yield _Finding(
                public.line,
                public.col,
                f"{name} hard-codes a public IPv4 address; drive ipv4_enabled from a variable that defaults to false. First move the clients that use the address, or keep it true for them",
            )


type _NestedBlock = Literal["ip_configuration", "settings"]


def _bodies(block: Block, block_type: _NestedBlock) -> Iterator[Block]:
    for child in block.blocks:
        if child.type == block_type:
            yield child
        elif child.type == "dynamic" and child.labels == (block_type,):
            yield from (content for content in child.blocks if content.type == "content")
