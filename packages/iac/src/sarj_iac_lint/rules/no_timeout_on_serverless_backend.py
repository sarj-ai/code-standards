import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import literal_string, strip_outer_parentheses, tokens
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
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_NEG = "google_compute_region_network_endpoint_group"
_BACKENDS: Final = frozenset({"google_compute_backend_service", "google_compute_region_backend_service"})
_ADDRESS_PARTS = 2
_GROUP: Final[re.Pattern[str]] = re.compile(
    rf'(?P<address>{_NEG}\.[\w-]+)(?:\[(?:[0-9]+|each\.key|count\.index|"[\w.-]+")\])?\.(?:id|self_link)'
)


def _example(timeout: str) -> str:
    padding = "   " if timeout else ""
    return (
        f'resource "{_NEG}" "api" {{\n'
        '  name                  = "api-neg"\n'
        '  network_endpoint_type = "SERVERLESS"\n'
        '  region                = "us-central1"\n\n'
        '  cloud_run {\n    service = "api"\n  }\n}\n\n'
        'resource "google_compute_backend_service" "api" {\n'
        f'  name     {padding}= "api-backend"\n'
        f'  protocol {padding}= "HTTP"\n'
        f"{timeout}\n"
        f"  backend {{\n    group = {_NEG}.api.id\n  }}\n}}\n"
    )


@final
class NoTimeoutOnServerlessBackend(Rule):
    id = "no-timeout-on-serverless-backend"
    code = "SARJ290"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Omit custom timeouts from backend services that point to serverless network endpoint groups.",
        rationale=(
            "Google Cloud fixes the backend timeout for serverless network endpoint groups at 60 minutes. "
            "Terraform can validate and plan a change to timeout_sec that the Compute API rejects during apply."
        ),
        remediation=(
            "Remove timeout_sec from the backend service. If the application needs a different request deadline, "
            "review the client and the serving application's timeout settings separately."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks global and regional backend services with a direct backend.group reference to the id or self_link of a regional network endpoint group declared as SERVERLESS in the same module.",
            "Only positive whole seconds written as decimal digits are checked. The rule skips 30, which can match the existing provider value without changing the backend.",
            "Recognizes simple numeric and string indices, each.key and count.index. Skips dynamic blocks, indirect references and modules with override files.",
            "Does not evaluate instance counts, lifecycle settings or live state.",
        ),
        examples={
            "custom-timeout": RuleExample(
                title="The Compute API rejects the custom backend timeout",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example("  timeout_sec = 600\n")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "serverless-timeout": RuleExample(
                title="Let Google Cloud manage the serverless backend timeout",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _example("")},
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
        if "timeout_sec" not in source or is_terraform_override(path) or self.session.has_overrides(path):
            return []
        try:
            here = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        serverless = {
            ".".join(block.labels)
            for block in self.session.blocks(path) or here
            if block.type == "resource"
            and block.labels[:1] == (_NEG,)
            and (kind := block.attribute("network_endpoint_type")) is not None
            and literal_string(kind.value) == "SERVERLESS"
        }
        return [
            Diagnostic(
                path,
                timeout.line,
                timeout.col,
                self.code,
                "Google Cloud rejects custom timeouts on serverless backends. Remove timeout_sec from this backend service.",
                severity=DefaultLevel.WARNING,
            )
            for block in here
            if block.type == "resource"
            and len(block.labels) == _ADDRESS_PARTS
            and block.labels[0] in _BACKENDS
            and (timeout := block.attribute("timeout_sec")) is not None
            and _custom_timeout(timeout.value)
            and any(_group_address(child) in serverless for child in block.blocks if child.type == "backend")
        ]


def _custom_timeout(value: str) -> bool:
    seconds = literal_string(value) or "".join(strip_outer_parentheses(tokens(value)))
    return seconds.isascii() and seconds.isdigit() and seconds.lstrip("0") not in {"", "30"}


def _group_address(backend: Block) -> str | None:
    if (group := backend.attribute("group")) is None:
        return None
    match = _GROUP.fullmatch("".join(strip_outer_parentheses(tokens(group.value))))
    return match["address"] if match else None
