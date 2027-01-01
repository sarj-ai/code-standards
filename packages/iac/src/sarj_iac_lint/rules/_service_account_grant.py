from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import (
    balanced_structure,
    comma_parts,
    literal_string,
    strip_outer_parentheses,
    tokens,
    top_level_ternary,
)
from sarj_iac_lint.rules._literal_policy import balanced_blocks, grant_roles, local_collections


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block


_GRANTS = frozenset({"google_project_iam_member", "google_project_iam_binding"})
_SERVICE_ACCOUNT_PREFIX = "serviceAccount:"
_ACCOUNT = re.compile(
    r"(?:(?:data|resource)\.)?google_service_account\.[A-Za-z_][\w-]*"
    r"(?:\[(?!\*\])(?P<index>.+)\])?(?:\.(?P<attribute>[\w-]+))?",
    re.DOTALL,
)
_MAX_COLLECTION_CONVERSIONS = 32
_EACH_ROLE = frozenset({"each.value", "each.key"})


@dataclass(frozen=True, slots=True)
class ServiceAccountGrant:
    block: Block
    roles: tuple[str, ...]


def service_account_attribute(expression: str) -> str | None:
    account = _ACCOUNT.fullmatch(expression)
    if account is None or not balanced_structure(account["index"] or ""):
        return None
    return account["attribute"] or ""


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
    role_attribute = block.attribute("role")
    iterated_role = role if role_attribute is not None and role_attribute.value.strip() in _EACH_ROLE else None
    return any(_condition_applies(child, iterated_role) for child in block.blocks)


def _condition_applies(child: Block, iterated_role: str | None) -> bool:
    match child.type, child.labels:
        case "condition", _:
            return True
        case "dynamic", ("condition",):
            return iterated_role is None or _dynamic_condition_applies(child, iterated_role)
        case _:
            return False


def _dynamic_condition_applies(block: Block, role: str) -> bool:
    each = block.attribute("for_each")
    parts = strip_outer_parentheses(tokens(each.value)) if each is not None else ()
    ternary = top_level_ternary(parts)
    if ternary is None or (compared_role := _compared_role(ternary.condition)) is None:
        return True
    matches = role == compared_role
    then_nonempty = _literal_tuple_nonempty(ternary.then_branch)
    else_nonempty = _literal_tuple_nonempty(ternary.else_branch)
    if compared_role and then_nonempty is not None and else_nonempty is not None:
        return then_nonempty if matches else else_nonempty
    return matches


def _compared_role(parts: tuple[str, ...]) -> str | None:
    parts = strip_outer_parentheses(parts)
    if "==" not in parts:
        return None
    equal = parts.index("==")
    match strip_outer_parentheses(parts[:equal]), strip_outer_parentheses(parts[equal + 1 :]):
        case ((left,), (right,)) if left in _EACH_ROLE:
            return literal_string(right) or ""
        case ((left,), (right,)) if right in _EACH_ROLE:
            return literal_string(left) or ""
        case _:
            return None


def _literal_tuple_nonempty(parts: tuple[str, ...]) -> bool | None:
    parts = strip_outer_parentheses(parts)
    if parts[:1] != ("[",) or parts[-1:] != ("]",):
        return None
    match comma_parts(parts[1:-1]):
        case ():
            return False
        case ((element,),) if (
            element in {"true", "false"}
            or (element.isascii() and element.isdecimal())
            or literal_string(element) is not None
        ):
            return True
        case _:
            return None


def _grants_service_account(block: Block) -> bool:
    if (attribute := block.attribute("member", "members")) is None:
        return False
    parts = strip_outer_parentheses(tokens(attribute.value))
    if attribute.name == "member":
        return _is_service_account(parts)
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
    return any(_is_service_account(element) for element in comma_parts(parts[1:-1]))


def _is_service_account(parts: tuple[str, ...]) -> bool:
    parts = strip_outer_parentheses(parts)
    if service_account_attribute("".join(parts)) == "member":
        return True
    if len(parts) != 1:
        return False
    raw = parts[0]
    value = literal_string(raw)
    if value is None and raw.startswith('"'):
        value = literal_string(f'{raw.split("${", 1)[0].split("%{", 1)[0]}"')
    return value is not None and value.startswith(_SERVICE_ACCOUNT_PREFIX)
