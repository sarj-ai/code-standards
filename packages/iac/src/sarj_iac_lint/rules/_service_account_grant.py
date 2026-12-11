from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import comma_parts, literal_string, strip_outer_parentheses, tokens
from sarj_iac_lint.rules._literal_policy import balanced_blocks, grant_roles, local_collections


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block


_GRANTS = frozenset({"google_project_iam_member", "google_project_iam_binding"})
_SERVICE_ACCOUNT_PREFIX = "serviceAccount:"
_MAX_COLLECTION_CONVERSIONS = 32
_EACH_ROLE = frozenset({"each.value", "each.key"})


@dataclass(frozen=True, slots=True)
class ServiceAccountGrant:
    block: Block
    roles: tuple[str, ...]


def unconditioned_service_account_grants(source: str, denied_roles: frozenset[str]) -> list[ServiceAccountGrant]:
    try:
        top = balanced_blocks(source)
    except ValueError:
        return []
    collections = local_collections(top)
    grants: list[ServiceAccountGrant] = []
    for block in top:
        if block.type != "resource" or not block.labels or block.labels[0] not in _GRANTS:
            continue
        roles = tuple(
            sorted(role for role in grant_roles(block, collections) & denied_roles if not _conditioned(block, role))
        )
        if roles and _grants_service_account(block):
            grants.append(ServiceAccountGrant(block, roles))
    return grants


def _conditioned(block: Block, role: str) -> bool:
    return any(_condition_applies(child, role) for child in block.blocks)


def _condition_applies(child: Block, role: str) -> bool:
    match child.type, child.labels:
        case "condition", _:
            return True
        case "dynamic", ("condition",):
            return _dynamic_condition_role(child) in {None, role}
        case _:
            return False


def _dynamic_condition_role(block: Block) -> str | None:
    each = block.attribute("for_each")
    parts = strip_outer_parentheses(tokens(each.value)) if each is not None else ()
    if "?" not in parts:
        return None
    match strip_outer_parentheses(parts[: parts.index("?")]):
        case (left, "==", right) if left in _EACH_ROLE:
            return literal_string(right) or ""
        case (left, "==", right) if right in _EACH_ROLE:
            return literal_string(left) or ""
        case _:
            return None


def _grants_service_account(block: Block) -> bool:
    if (attribute := block.attribute("member", "members")) is None:
        return False
    parts = strip_outer_parentheses(tokens(attribute.value))
    if attribute.name == "member":
        return _service_account_literal(parts)
    conversions = 0
    while parts[:1] in {("toset",), ("tolist",)}:
        if conversions >= _MAX_COLLECTION_CONVERSIONS:
            return False
        conversions += 1
        arguments = strip_outer_parentheses(parts[1:])
        if arguments == parts[1:] or len(comma_parts(arguments)) != 1:
            return False
        parts = strip_outer_parentheses(arguments)
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return False
    return any(_service_account_literal(element) for element in comma_parts(parts[1:-1]))


def _service_account_literal(parts: tuple[str, ...]) -> bool:
    parts = strip_outer_parentheses(parts)
    if len(parts) != 1:
        return False
    raw = parts[0]
    value = literal_string(raw)
    if value is None and raw.startswith('"'):
        value = literal_string(f'{raw.split("${", 1)[0].split("%{", 1)[0]}"')
    return value is not None and value.startswith(_SERVICE_ACCOUNT_PREFIX)
