from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import call_arguments, tokens, top_level_ternary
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
from sarj_iac_lint.rules._literal_policy import local_collections, resolve_local_tokens
from sarj_iac_lint.terraform import TerraformSession, is_terraform, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


_EMPTY_SESSION = TerraformSession({})
_ADDRESS_PARTS = 2
_MAX_EXPRESSIONS = 64
_MESSAGE = (
    "google_sql_user.password can save the password in Terraform state. Omit passwords for IAM users. "
    "For built-in users, preserve the current password when switching to password_wo and increment "
    "password_wo_version only for a coordinated rotation."
)


@final
class PreferWriteOnlySqlPassword(Rule):
    id = "prefer-write-only-sql-password"
    code = "SARJ282"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Keep Cloud SQL user passwords out of Terraform state.",
        rationale=(
            "Terraform records a Cloud SQL user's password in state even when the input is sensitive. "
            "Anyone with access to that state can read the password. Ignoring changes still allows "
            "Terraform to record the value at creation."
        ),
        remediation=(
            "Omit passwords for IAM users. For built-in users, use Terraform 1.11 or later and a Google provider "
            "that supports password_wo. Replace password with password_wo and set password_wo_version to an integer. "
            "The switch can write the password, so supply the current credential from a trusted ephemeral source "
            "or coordinate a reset with clients. Review the plan and the database's password reuse policy first. "
            "Managed generators and ordinary secret data sources can keep their own copies in state. "
            "Old state versions retain past values. Coordinate rotation with clients and increment "
            "password_wo_version when rotating."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks google_sql_user.password in .tf and .tf.json files. Override files are read separately.",
            (
                "Skips null and empty strings through simple local aliases, parentheses, sensitive, nonsensitive, "
                "tostring and conditional branches. The parser can miss unquoted non-ASCII resource labels."
            ),
            (
                "Warns when 64 distinct expressions have been visited and work remains, or when a value is unknown. "
                "An unevaluated expression such as one([]) can still produce null. The rule does not evaluate arbitrary "
                "functions, boolean logic, callers, resource counts or provider versions."
            ),
        ),
        examples={
            "sensitive-password": RuleExample(
                title="A sensitive input still reaches state through password",
                outcome=ExampleOutcome.MATCH,
                files={
                    "variables.tf": 'variable "instance" { type = string }\n\n'
                    'variable "db_password" {\n  type      = string\n  sensitive = true\n}\n',
                    "main.tf": 'resource "google_sql_user" "app" {\n  name     = "app"\n  instance = var.instance\n'
                    "  password = var.db_password\n}\n",
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "write-only-password": RuleExample(
                title="An ephemeral input supplies the write-only password",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "variables.tf": 'variable "instance" { type = string }\n\n'
                    'variable "db_password" {\n  type      = string\n  sensitive = true\n'
                    "  ephemeral = true\n}\n",
                    "main.tf": 'resource "google_sql_user" "app" {\n  name                = "app"\n'
                    "  instance            = var.instance\n  password_wo         = var.db_password\n"
                    "  password_wo_version = 1\n}\n",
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
        if not is_terraform(path):
            return []
        try:
            top = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        users = [
            block
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] == "google_sql_user"
        ]
        if not users:
            return []
        values = local_collections(self.session.blocks(path) or top)
        return [
            Diagnostic(path, password.line, password.col, self.code, _MESSAGE, severity=DefaultLevel.WARNING)
            for block in users
            if (password := block.attribute("password")) is not None and _can_supply_password(password.value, values)
        ]


def _can_supply_password(value: str, values: Mapping[str, str]) -> bool:
    pending = [tokens(value)]
    seen: set[tuple[str, ...]] = set()
    while pending:
        if len(seen) >= _MAX_EXPRESSIONS:
            return True
        parts = resolve_local_tokens(pending.pop(), values)
        if not parts:
            return True
        if parts in {("null",), ('""',)} or parts in seen:
            continue
        seen.add(parts)
        if choice := top_level_ternary(parts):
            condition = resolve_local_tokens(choice.condition, values)
            if condition != ("false",):
                pending.append(choice.then_branch)
            if condition != ("true",):
                pending.append(choice.else_branch)
        elif parts[0] in {"sensitive", "nonsensitive", "tostring"} and (args := call_arguments(parts)):
            pending.append(args[0])
        else:
            return True
    return False
