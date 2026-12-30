from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import literal_string, literal_token


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block


_RESOLVED_BOOLEAN_TOKENS = frozenset({"true", "false", "null"})


def unresolved_deletion_guard(
    block: Block,
    protection_attributes: tuple[str, ...],
    *,
    policy: bool,
    default_protected: bool = False,
) -> bool:
    if _unresolved_lifecycle_guard(block):
        return True
    explicitly_disabled = False
    for name in protection_attributes:
        if (guard := block.attribute(name)) is None:
            continue
        if _is_unresolved_boolean_guard(guard.value) or (default_protected and literal_token(guard.value) == "null"):
            return True
        if _is_explicitly_disabled_boolean_guard(guard.value):
            explicitly_disabled = True
    return policy and _unresolved_policy_guard(
        block,
        default_protected=default_protected,
        explicitly_disabled=explicitly_disabled,
    )


def _unresolved_lifecycle_guard(block: Block) -> bool:
    lifecycle = block.child("lifecycle")
    guard = lifecycle.attribute("prevent_destroy") if lifecycle is not None else None
    return guard is not None and _is_unresolved_boolean_guard(guard.value)


def _unresolved_policy_guard(block: Block, *, default_protected: bool, explicitly_disabled: bool) -> bool:
    if (guard := block.attribute("deletion_policy")) is None:
        return False
    is_null = literal_token(guard.value) == "null"
    policy_value = literal_string(guard.value)
    return (not is_null and policy_value in {None, "ABANDON"}) or (
        default_protected and not explicitly_disabled and (is_null or policy_value not in {"PREVENT", "DELETE"})
    )


def _is_explicitly_disabled_boolean_guard(value: str) -> bool:
    return literal_token(value) == "false" or literal_string(value) == "false"


def _is_unresolved_boolean_guard(value: str) -> bool:
    return literal_token(value) not in _RESOLVED_BOOLEAN_TOKENS and literal_string(value) != "false"
