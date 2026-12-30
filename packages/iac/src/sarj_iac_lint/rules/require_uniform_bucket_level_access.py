from collections import Counter
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import call_arguments, literal_string, template_pieces, tokens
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
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_MAX_WRAPPERS = 16
_ADDRESS_PARTS = 2


@final
class RequireUniformBucketLevelAccess(Rule):
    id = "require-uniform-bucket-level-access"
    code = "SARJ289"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Require uniform bucket-level access on Cloud Storage buckets.",
        rationale=(
            "Omitting uniform_bucket_level_access leaves new buckets without an explicit requirement for IAM-only "
            "access. Object access control lists (ACLs) can grant access that a review of bucket IAM policies misses."
        ),
        remediation=(
            "Set uniform_bucket_level_access = true for new buckets. Enabling it disables ACLs. For existing "
            "buckets, first audit ACL use and migrate required access to IAM without widening its scope. "
            "Separate objects into different buckets if necessary. Retire ACL resources and clients that set "
            "ACLs, then review the plan and verify access. After 90 consecutive days, uniform access is permanent."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks google_storage_bucket declarations in .tf and .tf.json for omitted, null or false "
                "settings, including the legacy bucket_policy_only argument. It does not inspect deployed "
                "permissions, organization policies or whether the resource will be created."
            ),
            (
                "Follows simple module-local aliases, quoted single interpolations and boolean conversions. "
                "Skips heredocs, unresolved inputs (including variable defaults) and buckets redeclared in "
                "override files. In modules with overrides, skips non-ASCII bucket and local names because "
                "the parser can split those identifiers."
            ),
        ),
        examples={
            "implicit-access": RuleExample(
                title="A new bucket leaves the access model implicit",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": (
                        'resource "google_storage_bucket" "assets" {\n'
                        "  name            = var.bucket_name\n"
                        "  location        = var.region\n"
                        "  project         = var.project_id\n"
                        '  deletion_policy = "PREVENT"\n'
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "uniform-access": RuleExample(
                title="A new bucket uses uniform access",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        'resource "google_storage_bucket" "assets" {\n'
                        "  name                        = var.bucket_name\n"
                        "  location                    = var.region\n"
                        "  project                     = var.project_id\n"
                        '  deletion_policy             = "PREVENT"\n'
                        "  uniform_bucket_level_access = true\n"
                        "}\n"
                    )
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
        if is_terraform_override(path):
            return []
        try:
            top = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        buckets = [block for block in top if _is_bucket(block)]
        if not buckets:
            return []
        buckets, local_values = self._unambiguous_inputs(path, top, buckets)
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f"The configuration for {'.'.join(block.labels)} does not require uniform access. Before setting "
                "uniform_bucket_level_access = true, migrate any required ACL access to IAM without widening scope.",
                severity=DefaultLevel.WARNING,
            )
            for block in buckets
            if _lacks_uniform_access(block, local_values)
        ]

    def _unambiguous_inputs(
        self, path: Path, top: tuple[Block, ...], buckets: Sequence[Block]
    ) -> tuple[list[Block], dict[str, str]]:
        module = self.session.blocks(path) or top
        addresses = Counter(block.labels for block in module if _is_bucket(block))
        unique = [block for block in buckets if addresses[block.labels] == 1]
        local_values = local_collections(module)
        if not self.session.has_overrides(path):
            return unique, local_values
        return (
            [block for block in unique if block.labels[1].isascii()],
            {name: value for name, value in local_values.items() if name.isascii()},
        )


def _is_bucket(block: Block) -> bool:
    return (
        block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] == "google_storage_bucket"
    )


def _lacks_uniform_access(block: Block, local_values: Mapping[str, str]) -> bool:
    return all(
        _disabled(attribute.value, local_values)
        for attribute in block.attributes
        if attribute.name in {"uniform_bucket_level_access", "bucket_policy_only"}
    )


def _disabled(value: str, local_values: Mapping[str, str]) -> bool:
    parts = tokens(value)
    for _ in range(_MAX_WRAPPERS):
        if (resolved := resolve_local_tokens(parts, local_values)) is None:
            return False
        if resolved in {("false",), ("null",)} or (len(resolved) == 1 and literal_string(resolved[0]) == "false"):
            return True
        if (inner := _unwrap(resolved)) is None:
            return False
        parts = inner
    return False


def _unwrap(parts: tuple[str, ...]) -> tuple[str, ...] | None:
    match parts:
        case ("~", *_):
            return parts[1:]
        case (*_, "~"):
            return parts[:-1]
        case ("local", ".", name) | ("local.", name):
            return (f"local.{name}",)
        case (token,):
            match template_pieces(token):
                case ('"', expression, '"') if expression.startswith("${"):
                    return tokens(expression[2:-1])
                case _:
                    pass
        case ("tobool" | "tostring", *_):
            match call_arguments(parts):
                case (argument,):
                    return argument
                case _:
                    pass
        case _:
            pass
    return None
