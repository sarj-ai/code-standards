from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import balanced_blocks


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_VERSION_RESOURCE = "google_secret_manager_secret_version"


@final
class NoLiteralSecretVersion(Rule):
    id = "no-literal-secret-version"
    code = "SARJ230"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A secret version should not carry a literal value or point at a hand-typed secret.",
        rationale=(
            "A literal `secret_data` is committed to the repository and copied into Terraform state, and a literal "
            "`secret` path binds the version to a container this module does not manage, so the two drift apart."
        ),
        remediation=(
            "Create the container with a `google_secret_manager_secret` resource in the same module, point `secret` at "
            "it, and take the value from a sensitive variable or another resource instead of a literal."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only `google_secret_manager_secret_version` resources in .tf files are checked.",
            (
                "A non-empty string literal is reported for `secret_data`; values reached through variables, locals, "
                "functions or data sources are not inspected."
            ),
            (
                "A placeholder is accepted when `lifecycle { ignore_changes = [secret_data] }` leaves the real value to "
                "be rotated outside Terraform."
            ),
            "A `secret` given as a string literal is reported; a data source reference is accepted.",
        ),
        examples=(
            RuleExample(
                example_id="literal-value",
                title="A secret version holds a literal value",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'resource "google_secret_manager_secret_version" "token" {\n'
                        "  secret      = google_secret_manager_secret.token.id\n"
                        '  secret_data = "s3cr3t-value"\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="value-from-variable",
                title="A secret version takes its value from a sensitive variable",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'resource "google_secret_manager_secret_version" "token" {\n'
                        "  secret      = google_secret_manager_secret.token.id\n"
                        "  secret_data = var.token\n}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _VERSION_RESOURCE not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for block in top:
            if block.type != "resource" or block.labels[:1] != (_VERSION_RESOURCE,):
                continue
            data = block.attribute("secret_data")
            if data is not None and _is_nonempty_literal(data.value) and not _ignores_secret_data(block):
                findings.append(
                    Diagnostic(
                        path,
                        data.line,
                        data.col,
                        self.code,
                        "Secret version carries a literal secret_data; take the value from a sensitive variable or "
                        "another resource",
                        severity=DefaultLevel.WARNING,
                    )
                )
            container = block.attribute("secret")
            if container is not None and literal_string(container.value.strip()):
                findings.append(
                    Diagnostic(
                        path,
                        container.line,
                        container.col,
                        self.code,
                        "Secret version names its secret with a literal; reference a google_secret_manager_secret "
                        "resource in the same module",
                        severity=DefaultLevel.WARNING,
                    )
                )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _ignores_secret_data(block: Block) -> bool:
    lifecycle = block.child("lifecycle")
    ignored = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    return ignored is not None and not {"secret_data", "all"}.isdisjoint(tokens(ignored.value))


def _is_nonempty_literal(value: str) -> bool:
    text = value.strip()
    if text.startswith("<<"):
        return "${" not in text and "%{" not in text and bool(text.partition("\n")[2].rpartition("\n")[0].strip())
    literal = literal_string(text)
    return literal is not None and bool(literal)
