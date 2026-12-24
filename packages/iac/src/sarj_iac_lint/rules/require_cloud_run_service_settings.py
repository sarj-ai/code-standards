import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import comma_parts, literal_token, tokens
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
from sarj_iac_lint.terraform import is_terraform_override


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_SERVICE = "google_cloud_run_v2_service"
_SETTINGS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "cpu_idle": ("template", "containers", "resources", "cpu_idle"),
        "max_instance_request_concurrency": ("template", "max_instance_request_concurrency"),
        "timeout": ("template", "timeout"),
    }
)
_NAME = re.compile(r"[a-z_]+")


@final
class RequireCloudRunServiceSettings(Rule):
    id = "require-cloud-run-service-settings"
    code = "SARJ272"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="State the billing mode, request concurrency and timeout of a Cloud Run service.",
        rationale=(
            "The Google provider computes `max_instance_request_concurrency` and `timeout` when they are unset, so a "
            "value changed outside Terraform never shows in a plan and environments drift apart. An unset `cpu_idle` "
            "beside `resources` allocates and bills CPU all the time, not only during requests."
        ),
        remediation=(
            "Read the values the live service runs with and write them down: `max_instance_request_concurrency` and "
            "`timeout` in `template`, `cpu_idle` in the container's `resources`. Change a value in a separate step."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks google_cloud_run_v2_service resources with a `template` block in .tf files; override files are skipped.",
            "`cpu_idle` is required only when a container has a `resources` block, and one container that sets it is enough.",
            "A setting that `ignore_changes` covers is not reported. An explicit null or 0 counts as unset; a variable that is null does not.",
        ),
        examples={
            "limits-only": RuleExample(
                title="Billing mode, concurrency and timeout are left to whatever was set before",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "google_cloud_run_v2_service" "api" {\n'
                    '  name     = "api"\n'
                    "  location = var.region\n\n"
                    "  template {\n"
                    "    containers {\n"
                    "      image = var.image\n\n"
                    "      resources {\n"
                    '        limits = { cpu = "1", memory = "512Mi" }\n'
                    "      }\n"
                    "    }\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "stated-settings": RuleExample(
                title="The source says how the service runs",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "google_cloud_run_v2_service" "api" {\n'
                    '  name     = "api"\n'
                    "  location = var.region\n\n"
                    "  template {\n"
                    "    max_instance_request_concurrency = 80\n"
                    '    timeout                          = "300s"\n\n'
                    "    containers {\n"
                    "      image = var.image\n\n"
                    "      resources {\n"
                    '        limits   = { cpu = "1", memory = "512Mi" }\n'
                    "        cpu_idle = true\n"
                    "      }\n"
                    "    }\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or is_terraform_override(path) or _SERVICE not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f"{'.'.join(block.labels)} does not state {', '.join(missing)}; write down what the live service runs "
                "with, because an unset concurrency or timeout hides live changes and an unset cpu_idle bills CPU between "
                "requests",
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource" and block.labels[:1] == (_SERVICE,) and (missing := _missing(block))
        ]


def _missing(service: Block) -> list[str]:
    if (template := service.child("template")) is None:
        return []
    stated = set(_stated(template, ("template",)))
    ignored = set(_ignored(service))
    return [
        name
        for name, setting in _SETTINGS.items()
        if setting not in stated
        and setting[:-1] in stated
        and not any(entry == ("all",) or setting[: len(entry)] == entry for entry in ignored)
    ]


def _stated(block: Block, prefix: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    yield prefix
    for attribute in block.attributes:
        if literal_token(attribute.value) not in {"null", "0"}:
            yield (*prefix, attribute.name)
    for child in block.blocks:
        if child.type != "dynamic":
            yield from _stated(child, (*prefix, child.type))
        elif (content := child.child("content")) is not None:
            yield from _stated(content, (*prefix, *child.labels))


def _ignored(service: Block) -> Iterator[tuple[str, ...]]:
    lifecycle = service.child("lifecycle")
    ignore = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    if ignore is None:
        return
    for entry in comma_parts(tokens(ignore.value.strip().removeprefix("[").removesuffix("]"))):
        if names := _NAME.findall(" ".join(entry)):
            yield tuple(names)
