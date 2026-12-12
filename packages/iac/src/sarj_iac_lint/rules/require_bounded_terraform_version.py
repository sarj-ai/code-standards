from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, object_members, strip_outer_parentheses, tokens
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
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_EMPTY_SESSION = TerraformSession({})


@final
class RequireBoundedTerraformVersion(Rule):
    id = "require-bounded-terraform-version"
    code = "SARJ249"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Bound root required_version and required_providers version constraints above as well as below.",
        rationale=(
            "A floor-only version constraint such as >= 1.9 or >= 5.0 accepts every future major release, so the "
            "Terraform binary or provider schema that plans and applies can drift silently beyond what the repository "
            "tested."
        ),
        remediation=(
            "Pin the series with a pessimistic constraint or explicit upper bound, for example required_version = "
            '"~> 1.16" and version = "~> 5.0" (or ">= 5.0, < 6.0").'
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "required_version is checked only in root modules: a module directory whose terraform block declares a backend or cloud block.",
            "required_providers version constraints are checked in every .tf module.",
            "A literal version constraint whose every part is >= or > is reported; ~>, =, exact versions and < upper bounds are accepted.",
        ),
        examples={
            "floor-only": RuleExample(
                title="A floor accepts every future release",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'terraform {\n  required_version = ">= 1.9"\n  backend "gcs" {}\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "pessimistic": RuleExample(
                title="A pessimistic constraint pins the series",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'terraform {\n  required_version = "~> 1.16"\n  backend "gcs" {}\n}\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "floor-only-provider": RuleExample(
                scenario="required-providers",
                title="A floor-only provider version accepts every future major release",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": (
                        "terraform {\n"
                        "  required_providers {\n"
                        '    google = {\n      source  = "hashicorp/google"\n      version = ">= 6.0"\n    }\n'
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "bounded-provider": RuleExample(
                scenario="required-providers",
                title="Bound provider versions with ~> or an upper < constraint",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        "terraform {\n"
                        "  required_providers {\n"
                        '    google = {\n      source  = "hashicorp/google"\n      version = "~> 6.0"\n    }\n'
                        "  }\n"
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
        if path.suffix.lower() != ".tf" or ("required_version" not in source and "required_providers" not in source):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        module = self.session.blocks(path) or top
        is_root = any(
            block.type == "terraform" and any(child.type in {"backend", "cloud"} for child in block.blocks)
            for block in module
        )
        findings: list[Diagnostic] = []
        if is_root:
            findings.extend(_unbounded_required_versions(path, top, self.code))
        findings.extend(_unbounded_required_providers(path, top, self.code))
        return sorted(findings, key=lambda diagnostic: (diagnostic.line, diagnostic.col))


def _is_floor_only(constraint: str) -> bool:
    parts = [stripped for part in constraint.split(",") if (stripped := part.strip())]
    return bool(parts) and all(part.startswith(">") for part in parts)


def _unbounded_required_versions(path: Path, top: tuple[Block, ...], code: str) -> Iterator[Diagnostic]:
    for block in top:
        if (
            block.type == "terraform"
            and (version := block.attribute("required_version")) is not None
            and (constraint := literal_string(version.value.strip())) is not None
            and _is_floor_only(constraint)
        ):
            yield Diagnostic(
                path,
                version.line,
                version.col,
                code,
                f'required_version = "{constraint}" has no upper bound; pin the series the repository uses, '
                'for example "~> 1.16"',
                severity=DefaultLevel.ERROR,
            )


def _unbounded_required_providers(path: Path, top: tuple[Block, ...], code: str) -> Iterator[Diagnostic]:
    for block in top:
        if block.type != "terraform":
            continue
        for child in block.blocks:
            if child.type != "required_providers":
                continue
            for attribute in child.attributes:
                constraint = _provider_version_constraint(attribute)
                if constraint is not None and _is_floor_only(constraint):
                    yield Diagnostic(
                        path,
                        attribute.line,
                        attribute.col,
                        code,
                        f'required_providers.{attribute.name} version = "{constraint}" has no upper bound; '
                        'pin with "~>" or add an upper bound such as "< N.0"',
                        severity=DefaultLevel.ERROR,
                    )


def _provider_version_constraint(attribute: Attribute) -> str | None:
    try:
        members = object_members(strip_outer_parentheses(tokens(attribute.value)))
    except ValueError:
        return None
    if members is None or "version" not in members:
        return None
    version_tokens = members["version"]
    return literal_string(version_tokens[0]) if len(version_tokens) == 1 else None
