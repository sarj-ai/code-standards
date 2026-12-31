from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal, NamedTuple, final, override

from sarj_iac_lint._hcl import comma_parts, literal_string, literal_token, strip_outer_parentheses, tokens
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks, group_body
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_EMPTY_SESSION = TerraformSession({})
_INSTANCE = "google_sql_database_instance"
_IPV4_PATH = ("settings", "0", "ip_configuration", "0", "ipv4_enabled")
_ZERO_INDEX = re.compile(r"\[0+(?:\.0+)?(?:[eE][+-]?[0-9]+)?\]")
_PATH_SEGMENT = re.compile(r"[\w-]+")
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
            "sessions. The Google provider defaults ipv4_enabled to true when omitted or null. Hard-coding true "
            "also prevents individual environments from opting out of a public address."
        ),
        remediation=(
            "Before changing settings.ip_configuration, review the current ssl_mode and verify that every client "
            'uses TLS. For SQL Server, set ssl_mode = "ENCRYPTED_ONLY". Only MySQL and PostgreSQL support '
            "TRUSTED_CLIENT_CERTIFICATE_REQUIRED. Keep that mode wherever it already verifies client certificates. "
            "Otherwise use ENCRYPTED_ONLY. Set ipv4_enabled from a documented, non-nullable boolean input that "
            "defaults to false. "
            "Keep it true for clients that need the public address until you verify private connectivity and move "
            "those clients. Turning public IPv4 off releases the address."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks resource declarations regardless of instance count. Expressions for ssl_mode and ipv4_enabled "
                "are not evaluated."
            ),
            (
                "The implicit IPv4 check skips configurations with a TLS finding, modules with overrides and IPv4 "
                "settings covered by lifecycle.ignore_changes. Terraform ignores changes only on updates. The provider "
                "default still applies at creation."
            ),
            "For dynamic settings or ip_configuration it requires a nonempty tuple constructor in for_each.",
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

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _INSTANCE not in source:
            return []
        try:
            top = self.session.file_blocks(path) or balanced_blocks(source)
        except ValueError:
            return []
        check_default = not (is_terraform_override(path) or self.session.has_overrides(path))
        return [
            Diagnostic(path, found.line, found.col, self.code, found.message, severity=DefaultLevel.ERROR)
            for block in top
            if block.type == "resource" and block.labels[:1] == (_INSTANCE,)
            for found in _findings(block, check_default=check_default and not _ignores_ipv4(block))
        ]


def _ignores_ipv4(instance: Block) -> bool:
    lifecycle = instance.child("lifecycle")
    ignored = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    if ignored is None:
        return False
    parts = strip_outer_parentheses(tokens(ignored.value))
    if parts == ("all",):
        return True
    for entry in comma_parts(group_body(parts, "[", "]") or ()):
        traversal = "".join((literal_string(part) or part) if part.startswith('"') else part for part in entry)
        normalized = _ZERO_INDEX.sub("[0]", traversal)
        path = tuple(part[0] if part[0].strip("0") else "0" for part in _PATH_SEGMENT.finditer(normalized))
        if path and _IPV4_PATH[: len(path)] == path:
            return True
    return False


def _findings(instance: Block, *, check_default: bool) -> Iterator[_Finding]:
    name = f'{_INSTANCE} "{instance.labels[-1]}"'
    configurations = [
        (ip, settings_present and ip_present)
        for settings, settings_present in _bodies(instance, "settings")
        for ip, ip_present in _bodies(settings, "ip_configuration")
    ]
    if not configurations:
        yield _Finding(
            instance.line,
            instance.col,
            f"{name} has no settings.ip_configuration ssl_mode; {_ENCRYPT}, and set ipv4_enabled in the new block, because it defaults to true",
        )
    for configuration, present in configurations:
        tls = _tls_finding(configuration, name)
        if tls is not None:
            yield tls
        public = configuration.attribute("ipv4_enabled")
        value = literal_token(public.value) if public is not None else "null"
        if public is not None and value == "true":
            yield _Finding(
                public.line,
                public.col,
                f"{name} hard-codes a public IPv4 address; drive ipv4_enabled from a variable that defaults to false. First move the clients that use the address, or keep it true for them",
            )
        elif check_default and present and tls is None and value == "null":
            location = public or configuration
            yield _Finding(
                location.line,
                location.col,
                f"{name} leaves ipv4_enabled unset. The provider defaults to true. Set it from a variable and "
                "keep public IPv4 enabled for clients that need it until you verify private connectivity and move them",
            )


def _tls_finding(configuration: Block, name: str) -> _Finding | None:
    if (ssl_mode := configuration.attribute("ssl_mode")) is None:
        return _Finding(configuration.line, configuration.col, f"{name} has no ssl_mode; {_ENCRYPT}")
    if literal_string(ssl_mode.value) == _PERMISSIVE_SSL_MODE:
        return _Finding(ssl_mode.line, ssl_mode.col, f"{name} accepts unencrypted connections; {_ENCRYPT}")
    return None


type _NestedBlock = Literal["ip_configuration", "settings"]


def _bodies(block: Block, block_type: _NestedBlock) -> Iterator[tuple[Block, bool]]:
    for child in block.blocks:
        if child.type == block_type:
            yield child, True
        elif child.type == "dynamic" and child.labels == (block_type,):
            each = child.attribute("for_each")
            parts = strip_outer_parentheses(tokens(each.value)) if each is not None else ()
            body = group_body(parts, "[", "]")
            present = bool(body and body[0] != "for")
            yield from ((content, present) for content in child.blocks if content.type == "content")
