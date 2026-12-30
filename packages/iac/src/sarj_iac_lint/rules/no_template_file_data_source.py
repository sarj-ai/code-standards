from typing import TYPE_CHECKING, final, override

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
from sarj_iac_lint.terraform import TerraformSession, is_terraform, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_ADDRESS_PARTS = 2


@final
class NoTemplateFileDataSource(Rule):
    id = "no-template-file-data-source"
    code = "SARJ285"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Use the built-in templatefile() function instead of the template_file data source.",
        rationale=(
            'The data "template_file" data source requires the archived hashicorp/template provider, which has been '
            "unmaintained since 2020 and has no darwin_arm64 binary for Apple Silicon machines. It also restricts "
            "template variables to strings. Terraform's built-in templatefile() function replaces it with no extra "
            "provider."
        ),
        remediation=(
            'Replace data "template_file" with the built-in templatefile(path, vars) function for template files on '
            "disk, or templatestring(template, vars) (Terraform 1.9+) or an inline template string when rendering a "
            "dynamic template string not read from disk. Remove the hashicorp/template entry from required_providers "
            "once no other template_* resources or data sources remain. Pass lists, maps, booleans, and other "
            "non-string values directly to templatefile() or templatestring(), which accept arbitrary value types "
            'unlike data "template_file". Review the plan to confirm rendered outputs remain unchanged.'
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks top-level data blocks and data blocks scoped inside top-level check blocks of type template_file in .tf and .tf.json files. Override files are read separately.",
            "Does not report hashicorp/template entries in required_providers or other hashicorp/template data sources such as template_cloudinit_config.",
            "Does not evaluate count or for_each; a template_file declaration with zero active instances is still reported. The parser can miss unquoted non-ASCII block labels.",
        ),
        examples={
            "template-file-data-source": RuleExample(
                title="template_file requires the archived hashicorp/template provider",
                outcome=ExampleOutcome.MATCH,
                files={
                    "variables.tf": 'variable "service_name" {\n  type = string\n}\n',
                    "main.tf": (
                        'data "template_file" "init" {\n'
                        '  template = file("${path.module}/init.sh.tftpl")\n\n'
                        "  vars = {\n"
                        "    service = var.service_name\n"
                        "  }\n"
                        "}\n\n"
                        "locals {\n"
                        "  init_script = data.template_file.init.rendered\n"
                        "}\n"
                    ),
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "templatefile-function": RuleExample(
                title="templatefile() renders the template with no external provider",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "variables.tf": 'variable "service_name" {\n  type = string\n}\n',
                    "main.tf": (
                        "locals {\n"
                        '  init_script = templatefile("${path.module}/init.sh.tftpl", {\n'
                        "    service = var.service_name\n"
                        "  })\n"
                        "}\n"
                    ),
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
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                _message(block.labels[1]),
                severity=DefaultLevel.ERROR,
            )
            for block in _candidate_data_blocks(top)
            if len(block.labels) == _ADDRESS_PARTS and block.labels[0] == "template_file"
        ]


def _candidate_data_blocks(top: Sequence[Block]) -> Iterator[Block]:
    for block in top:
        if block.type == "data":
            yield block
        elif block.type == "check":
            yield from (child for child in block.blocks if child.type == "data")


def _message(name: str) -> str:
    return (
        f"data.template_file.{name} requires the archived hashicorp/template provider; "
        "use the built-in templatefile() or templatestring() function instead"
    )
