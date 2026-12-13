from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._enum_resolver import ENUM_BASES, ClassResolver
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._enum_resolver import ResolvedClass


_EXAMPLE_TYPES = """\
from collections.abc import Mapping
from enum import StrEnum

class ClientCallStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"

class CallStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"

class BatchCall:
    status: ClientCallStatus
"""

_REJECT = (
    _EXAMPLE_TYPES
    + """

def batch_status(batch_call: BatchCall) -> CallStatus:
    return CallStatus(batch_call.status.value)
"""
)

_ACCEPT = (
    _EXAMPLE_TYPES
    + """

CALL_STATUS: Mapping[ClientCallStatus, CallStatus] = {
    ClientCallStatus.COMPLETED: CallStatus.COMPLETED,
    ClientCallStatus.FAILED: CallStatus.FAILED,
}

def batch_status(batch_call: BatchCall) -> CallStatus:
    return CALL_STATUS[batch_call.status]
"""
)


@final
class NoEnumValueBridge(ProjectRule):
    id = "no-enum-value-bridge"
    code = "SARJ784"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Convert between distinct enums with a shared type or a total mapping.",
        rationale=(
            "A value-based conversion couples two enum declarations. Adding a member can make the conversion "
            "raise ValueError at runtime while type checking still passes."
        ),
        remediation=(
            "Share one enum when both declarations are under your control. At a generated or third-party client "
            "boundary, convert once in its adapter with a total Mapping[SourceEnum, TargetEnum] (SARJ600)."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires one positional argument ending in `.value` and proof of two distinct standard enum subclasses.",
            (
                "Uses local declarations, indexed imports and re-exports, declared parameter and field types, "
                "local assignments, class patterns, and named enum members. Abstains on ambiguous types and unindexed clients."
            ),
            "Skips generated diagnostic sites. Generated declarations in the project index can prove either type.",
            (
                "Skips narrowing to a proper subset when both enum value sets can be read from literal declarations. "
                "In test functions, skips a conversion that is the right operand of a single `is` or `==` assertion."
            ),
        ),
        examples={
            "batch-call-status-by-value": RuleExample(
                title="A batch call status is converted by its value",
                outcome=ExampleOutcome.MATCH,
                files={"adapter.py": _REJECT},
                focus_path="adapter.py",
                expected_count=1,
                public=True,
            ),
            "batch-call-status-mapping": RuleExample(
                title="The adapter maps each client call status",
                outcome=ExampleOutcome.NO_MATCH,
                files={"adapter.py": _ACCEPT},
                focus_path="adapter.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or context.has_wildcard_import or context.dynamic_namespace:
            return []
        calls = [
            (call, owner) for call in context.nodes(ast.Call) if (owner := _value_argument_owner(call)) is not None
        ]
        if not calls:
            return []
        resolver = ClassResolver(context)
        return [finding for call, owner in calls if (finding := _finding(call, owner, resolver)) is not None]


def _value_argument_owner(call: ast.Call) -> ast.expr | None:
    match call:
        case ast.Call(args=[ast.Attribute(value=owner, attr="value")], keywords=[]):
            return owner
        case _:
            return None


def _finding(call: ast.Call, owner: ast.expr, resolver: ClassResolver) -> Diagnostic | None:
    target = resolver.runtime_reference(call.func, resolver.local, call.func)
    if target is None or not resolver.is_enum(target):
        return None
    source = resolver.value_type(owner)
    if (
        source is None
        or source == target
        or not resolver.is_enum(source)
        or _is_expected_operand(call, resolver.local)
        or _narrows_enum(source, target)
    ):
        return None
    source_name = source.node.name
    target_name = target.node.name
    if source_name == target_name:
        source_name = resolver.qualified_name(source)
        target_name = resolver.qualified_name(target)
    return Diagnostic(
        path=resolver.local.context.path,
        line=call.lineno,
        col=call.col_offset + 1,
        code=NoEnumValueBridge.code,
        severity=Severity.ERROR,
        message=(
            f"Converting '{source_name}' to '{target_name}' by value couples their members. "
            f"Share one enum or map every member once in the client adapter "
            f"with Mapping[{source_name}, {target_name}] (SARJ600)."
        ),
    )


def _is_expected_operand(call: ast.Call, facts: AnnotationOrigins) -> bool:
    context = facts.context
    if not is_test_path(context.path):
        return False
    comparison = context.parents.get(call)
    match comparison:
        case ast.Compare(ops=[ast.Eq() | ast.Is()], comparators=[expected]) if expected is call:
            parent = context.parents.get(comparison)
            scope = facts.provenance.scope(call)
            return (
                isinstance(parent, ast.Assert)
                and parent.test is comparison
                and isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
                and scope.name.startswith("test_")
            )
        case _:
            return False


def _narrows_enum(source: ResolvedClass, target: ResolvedClass) -> bool:
    target_values = _literal_enum_values(target)
    if not target_values:
        return False
    source_values = _literal_enum_values(source)
    return source_values is not None and target_values < source_values


def _literal_enum_values(model: ResolvedClass) -> frozenset[str | int] | None:
    base = _literal_enum_base(model)
    if base not in ENUM_BASES:
        return None
    values: set[str | int] = set()
    for statement in model.node.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=value)) if not name.startswith("_"):
                if (isinstance(value, str) and base != "enum.IntEnum") or (
                    isinstance(value, int) and base != "enum.StrEnum"
                ):
                    values.add(value)
                else:
                    return None
            case ast.Expr(value=ast.Constant(value=str())):
                continue
            case ast.FunctionDef(name=name, decorator_list=[decorator]) if (
                not name.startswith("_")
                and name not in {"name", "value"}
                and model.facts.builtin(decorator, "property", decorator)
            ):
                continue
            case _:
                return None
    return frozenset(values)


def _literal_enum_base(model: ResolvedClass) -> str | None:
    match model.node.bases:
        case [base]:
            return model.facts.qualified(base, base)
        case [mixin, base] if model.facts.qualified(base, base) == "enum.Enum":
            if model.facts.builtin(mixin, "str", mixin):
                return "enum.StrEnum"
            if model.facts.builtin(mixin, "int", mixin):
                return "enum.IntEnum"
        case _:
            return None
    return None
