from __future__ import annotations

from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import literal_string, tokens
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
from sarj_iac_lint.rules._literal_policy import balanced_blocks, grant_roles, local_collections


_JSONENCODE_PREFIX_TOKENS = 3


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_BASIC_PRIVILEGES = frozenset({"roles/owner", "roles/editor"})
_LABEL_COUNT = 2
_BINDINGS_DEPTH = 2
_SCOPES: Final[Mapping[str, str]] = {
    "google_project": "Project",
    "google_folder": "Folder",
    "google_organization": "Organization",
}
_GRANTS = frozenset(f"{scope}_iam_{kind}" for scope in _SCOPES for kind in ("member", "binding"))
_EACH_ROLE = frozenset({("each.value.role",), ("each.value", "[", '"role"', "]")})


@final
class NoProjectBasicPrivilege(Rule):
    id = "no-project-basic-privilege"
    code = "SARJ212"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Disallow proven project, folder and organization IAM Owner and Editor grants.",
        rationale="Owner and Editor grants confer broad mutable access across every service of the project, folder or organization.",
        remediation="Grant the specific predefined or custom roles required by the principal.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only project, folder and organization IAM member and binding resources and project IAM policy resources in .tf files are checked.",
            "Literal roles, literal for_each role sets, same-file unique local tuples/sets, jsonencode bindings and same-file google_iam_policy data are recognized.",
            "Scalar role values also follow same-file unique static local aliases and bounded literal join expressions; grouping and HCL string escapes preserve the value. Cycles, duplicate declarations, templates and unknown inputs remain opaque.",
            "For role sets, duplicate declarations, local aliases, dynamic values and comprehensions are excluded.",
            "For `role = local.roles[count.index]`, `count = length(local.roles)` must use the same local. It must resolve through unique same-file declarations to a tuple of literal strings.",
            "role = each.value.role follows for_each to a literal map of objects, directly or through one same-file local, also inside a conditional whose other arm is empty; only literal role attributes are read.",
            "Unknown expressions, inherited access and other roles are not guessed.",
        ),
        examples={
            example_id: RuleExample(
                title=title,
                outcome=outcome,
                files={"main.tf": source},
                focus_path="main.tf",
                expected_count=count,
                public=True,
            )
            for example_id, title, outcome, source, count in (
                (
                    "project-editor",
                    "Project Editor grants broad mutable access",
                    ExampleOutcome.MATCH,
                    (
                        'locals { grants = ["roles/editor", "roles/logging.logWriter"] }\n'
                        'resource "google_project_iam_member" "app" {\n'
                        "  for_each = toset(local.grants)\n  role = each.value\n}\n"
                    ),
                    1,
                ),
                (
                    "specific-role",
                    "A specific role stays scoped",
                    ExampleOutcome.NO_MATCH,
                    'resource "google_project_iam_member" "app" { role = "roles/logging.logWriter" }\n',
                    0,
                ),
            )
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf":
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        collections = local_collections(top)
        policies = {
            f"data.google_iam_policy.{block.labels[1]}.policy_data": _data_policy_roles(block, collections)
            for block in top
            if block.type == "data" and len(block.labels) == _LABEL_COUNT and block.labels[0] == "google_iam_policy"
        }
        findings: list[Diagnostic] = []
        for block in top:
            if block.type != "resource" or not block.labels:
                continue
            roles: frozenset[str] = frozenset()
            if block.labels[0] in _GRANTS:
                roles = grant_roles(block, collections) | _object_roles(block, collections)
            elif block.labels[0] == "google_project_iam_policy" and (attr := block.attribute("policy_data")):
                roles = policies.get(attr.value.strip(), _jsonencode_roles(attr.value))
            forbidden = sorted(roles & _BASIC_PRIVILEGES)
            if forbidden:
                findings.append(
                    Diagnostic(
                        path,
                        block.line,
                        block.col,
                        self.code,
                        f"{_SCOPES.get(block.labels[0].partition('_iam_')[0], 'Project')} IAM grants "
                        f"{', '.join(forbidden)}; use specific predefined or custom roles",
                    )
                )
        return findings


def _object_roles(block: Block, collections: Mapping[str, str]) -> frozenset[str]:
    role, each = block.attribute("role"), block.attribute("for_each")
    if role is None or each is None or tokens(role.value) not in _EACH_ROLE:
        return frozenset()
    parts = tokens(each.value)
    if len(parts) == 1 and parts[0].startswith("local."):
        parts = tokens(collections.get(parts[0].removeprefix("local."), ""))
    return frozenset(
        literal
        for index in range(len(parts) - 2)
        if parts[index] in {"role", '"role"'}
        and parts[index + 1] in {"=", ":"}
        and (literal := literal_string(parts[index + 2])) is not None
    )


def _data_policy_roles(block: Block, collections: Mapping[str, str]) -> frozenset[str]:
    return frozenset(
        role for binding in block.blocks if binding.type == "binding" for role in grant_roles(binding, collections)
    )


def _jsonencode_roles(value: str) -> frozenset[str]:
    parts = tokens(value)
    if parts[:_JSONENCODE_PREFIX_TOKENS] != ("jsonencode", "(", "{") or parts[-2:] != ("}", ")"):
        return frozenset()
    roles: set[str] = set()
    stack: list[str] = []
    bindings_depth: int | None = None
    for index, part in enumerate(parts[2:-1], start=2):
        if part in {"{", "[", "("}:
            stack.append(part)
        elif part in {"}", "]", ")"}:
            if not stack:
                return frozenset()
            stack.pop()
            if bindings_depth is not None and len(stack) < bindings_depth:
                bindings_depth = None
        if (
            part in {"bindings", '"bindings"'}
            and len(stack) == 1
            and parts[index + 1 : index + 2] in {("=",), (":",)}
            and parts[index + 2 : index + 3] == ("[",)
        ):
            bindings_depth = _BINDINGS_DEPTH
        role = _binding_literal_role(parts, index, stack, bindings_depth)
        if role is not None:
            roles.add(role)
    return frozenset(roles)


def _binding_literal_role(
    parts: tuple[str, ...], index: int, stack: list[str], bindings_depth: int | None
) -> str | None:
    if (
        parts[index] not in {"role", '"role"'}
        or bindings_depth != _BINDINGS_DEPTH
        or stack != ["{", "[", "{"]
        or parts[index + 1 : index + 2] not in {("=",), (":",)}
    ):
        return None
    return literal_string(parts[index + 2]) if _literal_ends(parts, index + 3) else None


def _literal_ends(parts: tuple[str, ...], index: int) -> bool:
    return parts[index : index + 1] in {(",",), ("}",)} or parts[index + 1 : index + 2] in {("=",), (":",)}
