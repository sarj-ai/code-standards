from __future__ import annotations

import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string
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
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_POLICY_RESOURCES = frozenset(
    {
        "google_compute_security_policy",
        "google_compute_security_policy_rule",
        "google_compute_region_security_policy",
        "google_compute_region_security_policy_rule",
    }
)
_MATCHES_RE = re.compile(r"""\.matches\(\s*(?:'(?P<single>(?:[^'\\]|\\.)*)'|"(?P<double>(?:[^"\\]|\\.)*)")\s*\)""")
_CEL_ESCAPE_RE = re.compile(r"\\(.)")
_NAMED_GROUP_PREFIXES = ("?P<", "?<")
_EXAMPLE = (
    'resource "google_compute_security_policy" "edge" {\n'
    '  name = "edge"\n\n'
    "  rule {\n"
    '    action   = "deny(403)"\n'
    "    priority = 1000\n\n"
    "    match {\n"
    "      expr {\n"
    "        expression = \"request.path.matches('^/api/(%s)/')\"\n"
    "      }\n"
    "    }\n"
    "  }\n"
    "}\n"
)


@final
class NoCloudArmorCaptureGroup(Rule):
    id = "no-cloud-armor-capture-group"
    code = "SARJ238"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Use non-capturing groups in Cloud Armor matches() patterns.",
        rationale=(
            "Cloud Armor rejects a rule whose matches() pattern contains a capturing group with Error 400 when the "
            "rule is created or updated. terraform validate and the provider accept the expression, so the defect "
            "first fails the apply in an environment."
        ),
        remediation="Write each group as (?:...) instead of (...) or a named (?P<name>...) group.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks expr.expression in Google security policy resources and their rule resources in native and JSON Terraform files.",
            "Reads quoted matches() arguments; patterns built by concatenation or Terraform interpolation are not inspected.",
        ),
        examples={
            "capturing-group": RuleExample(
                title="The API rejects the capturing group at apply",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _EXAMPLE % "traces|observations"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "non-capturing-group": RuleExample(
                title="A non-capturing group applies",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _EXAMPLE % "?:traces|observations"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if "matches" not in source or "security_policy" not in source:
            return []
        try:
            blocks = terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                expression.line,
                expression.col,
                self.code,
                f"Cloud Armor rejects the capturing group in matches('{pattern}') at apply; write the group as (?:...).",
                severity=DefaultLevel.WARNING,
            )
            for block in blocks
            if block.type == "resource" and block.labels[:1] and block.labels[0] in _POLICY_RESOURCES
            for expression in _expressions(block)
            for pattern in _patterns(expression.value)
            if _has_capture_group(pattern)
        ]


def _expressions(block: Block) -> Iterator[Attribute]:
    for child in block.blocks:
        if child.type == "expr" and (expression := child.attribute("expression")) is not None:
            yield expression
        yield from _expressions(child)


def _patterns(value: str) -> Iterator[str]:
    text = value.strip()
    if text.startswith("<<"):
        cel = text.partition("\n")[2].rpartition("\n")[0]
    else:
        decoded = literal_string(text)
        cel = decoded if decoded is not None else text.strip('"').replace('\\"', '"').replace("\\\\", "\\")
    for match in _MATCHES_RE.finditer(cel):
        raw = match.group("single") if match.group("single") is not None else match.group("double")
        yield _CEL_ESCAPE_RE.sub(r"\1", raw)


def _has_capture_group(pattern: str) -> bool:
    index = 0
    in_class = False
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            index += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
            if pattern[index + 1 : index + 2] == "]":
                index += 1
        elif char == "(":
            following = pattern[index + 1 :]
            if not following.startswith("?") or following.startswith(_NAMED_GROUP_PREFIXES):
                return True
        index += 1
    return False
