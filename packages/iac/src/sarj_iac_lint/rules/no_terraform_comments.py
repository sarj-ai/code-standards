from __future__ import annotations

import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import comment_locations, physical_lines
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
from sarj_iac_lint.terraform import terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path


_SUMMARY_LIMIT = 80
_SUMMARY_DIRECTIVE = re.compile(
    r"\b(?:nosemgrep|noqa|nosec|nolint|nosonar|sarj-noqa)\b|\bkics-scan\s+ignore\b|"
    r"generated.*(?:do not edit|don't edit)|(?:do not edit|don't edit).*generated",
    re.IGNORECASE,
)
_SEMGREP_RULE = r"[\w-]+(?:\.[\w-]+)+"
_EXPLAINED_SEMGREP_DIRECTIVE = re.compile(
    rf"# nosemgrep: {_SEMGREP_RULE}(?:, {_SEMGREP_RULE})* -- (?P<reason>\w\S* [^#\r]+)"
)
_REASON_MARKER = re.compile(
    rf"{_SUMMARY_DIRECTIVE.pattern}|\b(?:checkov|kics|terrascan|tflint|tfsec|trivy|TODO|FIXME|XXX|HACK)\b",
    re.IGNORECASE,
)
_PROHIBITED = "Terraform comments are prohibited; use clear names, descriptions or the PR."
_UNEXPLAINED_DIRECTIVE = (
    f"{_PROHIBITED} A Semgrep directive may stay when it names its rule and says why: "
    "`# nosemgrep: <rule id> -- <reason>`."
)


@final
class NoTerraformComments(Rule):
    id = "no-terraform-comments"
    code = "SARJ216"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Express Terraform intent through names and descriptions, with optional concise module summaries.",
        rationale="Names and descriptions carry executable intent. An optional short entrypoint summary exposes module purpose without a separate catalog.",
        remediation="Use clear names and native descriptions. Opt into module_summaries for one short main.tf header. Write a Semgrep suppression as `# nosemgrep: <rule id> -- <reason>`. Retain required legal notices, provenance and other functional directives through reviewed exact-file manifest exclusions with an owner/reason; never delete a control to clear a style finding.",
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Inline means a trailing comment or a real HCL comment inside an executable expression. This established organization rule is stricter: it also bans standalone rationale, apart from the configured module summary. The separate cruft/restatement rules retain their narrower rationale-preserving contracts when this broader policy is not selected.",
            "A Semgrep directive is an instruction to another checker, not prose: a # comment that names each rule by its dotted ID and gives a reason of at least two words after ` -- ` is accepted. A directive without a rule or a reason, in another comment syntax or after other text is still reported, and so is one whose reason holds a second # comment, a task marker or another tool's suppression. Whether the rule exists and the directive suppresses anything is not checked.",
            "Required legal notices, generated provenance and other functional tool directives require a narrowly scoped existing manifest exclusion with an explicit owner/reason; never remove a directive to clear this rule. Comment-based self-suppression remains prohibited.",
            "Terraform JSON has no trailing-comment syntax. Real HCL comments inside JSON expression templates are reported at the owning attribute; literal defaults, block-body // properties, URLs and embedded shell/YAML remain data. Malformed JSON fails analysis.",
            "Core consumers may opt into [iac.no-terraform-comments] module_summaries = true. This permits one plain # summary of at most 80 characters on the first line of main.tf, followed by a blank line. Suppression and generated-file markers are excluded. Terraform validation still owns syntax; no Terraform values or outputs are added.",
            "At error level, takes precedence over the narrower comment-cruft and restated-comment rules when selected together for .tf source. Warning-stage adoption preserves existing errors.",
            "Applies to .tf and .tf.json source, including real comments in template interpolations; literal strings, heredoc script text and other HCL dialects are not executable comment tokens.",
            "One finding is emitted per comment token, including block comments and tool directives. This rule cannot suppress itself with another comment.",
            "This is an explicit team style policy, not a claim that explanatory comments are a correctness defect. Conditional safe fixes replace empty ordinary line comments and empty block comments on one physical line with spaces, preserving executable tokens and LF/CRLF boundaries. Nonempty comments, directives, template comments, multiline block comments, generated and malformed sources remain manual.",
        ),
        examples={
            "empty-line-comment": RuleExample(
                scenario="empty-line-comment",
                title="Remove an empty Terraform line comment",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": "#\nlocals { value = 1 }\n"},
                fixed_files={"main.tf": " \nlocals { value = 1 }\n"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "empty-line-comment-fixed": RuleExample(
                scenario="empty-line-comment",
                title="The executable Terraform remains unchanged",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": " \nlocals { value = 1 }\n"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "empty-inline-comment": RuleExample(
                scenario="empty-inline-comment",
                title="Keep operators separated when removing an empty block comment",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": "locals { value = 1/**/+2 }\n"},
                fixed_files={"main.tf": "locals { value = 1    +2 }\n"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "empty-inline-comment-fixed": RuleExample(
                scenario="empty-inline-comment",
                title="Whitespace preserves the original Terraform operators",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": "locals { value = 1    +2 }\n"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "commented-intent": RuleExample(
                title="A Terraform comment duplicates executable intent",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": '# Keep this bucket private.\nresource "example_bucket" "private" {}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "unexplained-semgrep-directive": RuleExample(
                scenario="semgrep-directive",
                title="A Semgrep directive without a reason",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": "locals {\n"
                    '  livekit_url = "ws://livekit:7880" # nosemgrep: javascript.lang.security.detect-insecure-websocket\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "explained-semgrep-directive": RuleExample(
                scenario="semgrep-directive",
                title="The directive names its rule and says why",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": "locals {\n"
                    '  livekit_url = "ws://livekit:7880" # nosemgrep: javascript.lang.security.detect-insecure-websocket -- The traffic stays in the cluster.\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "named-intent": RuleExample(
                title="A resource name and description express intent",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "example_bucket" "private" {\n  description = "Private application storage"\n}\n'
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, module_summaries: bool = False) -> None:
        self.module_summaries = module_summaries

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.name.endswith(".tf.json"):
            return _json_comments(path, source, self.code)
        if path.suffix.lower() != ".tf":
            return []
        summary = (1, 1) if self.module_summaries and _module_summary(path, source) else None
        lines = source.split("\n")
        return [
            Diagnostic(path, line, col, self.code, message, suppressible=False, severity=DefaultLevel.ERROR)
            for line, col in comment_locations(source)
            if (line, col) != summary and (message := _prohibition(lines[line - 1][col - 1 :])) is not None
        ]


def _prohibition(comment: str) -> str | None:
    directive = _EXPLAINED_SEMGREP_DIRECTIVE.fullmatch(comment.rstrip())
    if directive is not None and _REASON_MARKER.search(directive["reason"]) is None:
        return None
    return _UNEXPLAINED_DIRECTIVE if comment.startswith("# nosemgrep") else _PROHIBITED


def _json_comments(path: Path, source: str, code: str) -> list[Diagnostic]:
    return [
        Diagnostic(
            path,
            attribute.line,
            attribute.col,
            code,
            f"Terraform expression contains {len(locations)} prohibited HCL comment token(s); preserve literal JSON data and functional metadata when reviewing removal.",
            suppressible=False,
            severity=DefaultLevel.ERROR,
        )
        for block in terraform_blocks(path, source)
        for attribute in block.attributes
        if (locations := comment_locations(attribute.value))
    ]


def _module_summary(path: Path, source: str) -> bool:
    lines = physical_lines(source)
    if path.name != "main.tf" or lines[1:2] != [""] or not lines[0].startswith("# "):
        return False
    text = lines[0][2:]
    return (
        len(lines[0]) <= _SUMMARY_LIMIT
        and bool(text)
        and text[0].isalpha()
        and text == text.strip()
        and _SUMMARY_DIRECTIVE.search(text) is None
        and all(character not in "{}=:#" and character.isprintable() for character in text)
    )
