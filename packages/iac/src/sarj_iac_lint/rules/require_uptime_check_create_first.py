import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import blocks, nested_attributes, tokens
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
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_ADDRESS_PARTS = 2
_CHECK = "google_monitoring_uptime_check_config"
_ALERT = "google_monitoring_alert_policy"
_LOCAL: Final[re.Pattern[str]] = re.compile(r"(?<![\w.-])local\.[A-Za-z_][\w-]*")
_ID = r"\.\s*(?:uptime_check_id|id|name)\b"
_INDEX = r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]"
_HAS_ID: Final[re.Pattern[str]] = re.compile(_ID)
_READ: Final[re.Pattern[str]] = re.compile(
    rf"(?<![\w.-])(?P<address>{_CHECK}\.[A-Za-z_][\w-]*)(?:\s*{_INDEX})?(?:(?={_ID})|(?!\s*[.\[]|[\w-]))"
)


def _example(lifecycle: str) -> str:
    return (
        f'resource "{_CHECK}" "api" {{\n  display_name = "API"\n  timeout      = "10s"\n'
        '  http_check {\n    path = "/health"\n  }\n  monitored_resource {\n    type   = "uptime_url"\n'
        f"    labels = {{ host = var.api_host }}\n  }}\n{lifecycle}}}\n\n"
        f'resource "{_ALERT}" "api" {{\n  display_name = "API down"\n  combiner     = "OR"\n'
        '  conditions {\n    display_name = "Uptime check fails"\n    condition_threshold {\n'
        f'      filter          = "metric.labels.check_id = \\"${{{_CHECK}.api.uptime_check_id}}\\""\n'
        '      comparison      = "COMPARISON_GT"\n      threshold_value = 1\n      duration        = "300s"\n    }\n  }\n}\n'
    )


@final
class RequireUptimeCheckCreateFirst(Rule):
    id = "require-uptime-check-create-first"
    code = "SARJ277"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Set create_before_destroy on an uptime check that an alert policy reads.",
        rationale=(
            "Google refuses to delete an uptime check while an alert policy reads it. By default Terraform deletes the old "
            "check first and updates the alert afterwards. A new host, which replaces the check, or a check taken out of a "
            "loop then passes validate and plan and fails in the apply, after the rest of the release has started. "
            "With create_before_destroy the alert is updated first."
        ),
        remediation=(
            "Add lifecycle { create_before_destroy = true }, or let the alert match on resource.labels.host instead of the "
            "check's ID. To remove a check, apply either before the change that removes it: Terraform reads the setting of a "
            "removed check from its state, and a pipeline that skips the apply of an empty plan doesn't write it there."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only checks whose id, name or uptime_check_id is read in the conditions of an alert policy of the same module directory.",
            "Locals are followed as a whole: reading one key of a map counts as reading every key.",
            "An alert policy with a literal count = 0 doesn't count, nor one with create_before_destroy, which passes it on to the check.",
            "Not seen: an ID read through each.value, the iterator of a dynamic block or a local that holds the whole check.",
            "Terraform passes the setting on to every resource the check depends on, so look at what the host comes from first.",
            "A resource with a fixed name that gets the setting this way can no longer be replaced in one apply.",
            "Modules with an override file and .tf.json files are not checked.",
        ),
        examples={
            "replaced-check": RuleExample(
                title="A new host replaces the check while the alert still reads the old one",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "ordered-check": RuleExample(
                title="The alert moves to the new check before the old one is deleted",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _example("  lifecycle {\n    create_before_destroy = true\n  }\n")},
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
        if path.suffix.lower() != ".tf" or _CHECK not in source or self.session.has_overrides(path):
            return []
        here = self.session.file_blocks(path) or blocks(source)
        readers = _alerts_by_check(self.session.blocks(path) or here)
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f"Google refuses to delete this uptime check while {readers[address]} reads it, and Terraform deletes it "
                "before it updates the alert; add lifecycle { create_before_destroy = true }",
                severity=DefaultLevel.WARNING,
            )
            for block in here
            if _is_resource(block, _CHECK)
            and (address := ".".join(block.labels)) in readers
            and not _creates_first(block)
        ]


def _is_resource(block: Block, kind: str) -> bool:
    return block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] == kind


def _alerts_by_check(module: Sequence[Block]) -> Mapping[str, str]:
    local_values = {
        f"local.{attribute.name}": attribute.value
        for block in module
        if block.type == "locals"
        for attribute in block.attributes
    }
    return {
        address: ".".join(block.labels)
        for block in module
        if _is_resource(block, _ALERT) and _text(block.attribute("count")) != "0" and not _creates_first(block)
        for address in _reads(block, local_values)
    }


def _creates_first(block: Block) -> bool:
    lifecycle = block.child("lifecycle")
    return lifecycle is not None and _text(lifecycle.attribute("create_before_destroy")).strip('()"') == "true"


def _reads(block: Block, local_values: Mapping[str, str]) -> frozenset[str]:
    found: set[str] = set()
    seen: set[str] = set()
    pending = [
        attribute.value
        for condition in block.blocks
        if condition.type == "conditions" or condition.labels == ("conditions",)
        for attribute in nested_attributes(condition)
    ]
    while pending:
        value = " ".join(tokens(pending.pop()))
        if _HAS_ID.search(value) is not None:
            found.update(match["address"] for match in _READ.finditer(value))
        new = {match[0] for match in _LOCAL.finditer(value)} - seen
        seen |= new
        pending.extend(local_values[name] for name in new if name in local_values)
    return frozenset(found)


def _text(attribute: Attribute | None) -> str:
    return "" if attribute is None else "".join(tokens(attribute.value))
