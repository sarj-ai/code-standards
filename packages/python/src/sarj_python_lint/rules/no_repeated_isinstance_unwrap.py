from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import bit_or_members


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MIN_UNWRAPS = 5
_MIN_FUNCTIONS = 2

_REJECT = """\
from datetime import datetime

from sarj.plt.internal_client.models import Call, CallDetail, CallStatus, RetryKind
from sarj.plt.internal_client.types import UNSET, Unset

def _require_retry(root: CallDetail, child: Call):
    return CanaryRetryFailure(
        expected_target=root.phone_number if isinstance(root.phone_number, str) else None,
        actual_target=child.phone_number if isinstance(child.phone_number, str) else None,
        actual_kind=child.retry_kind if isinstance(child.retry_kind, RetryKind) else None,
        attempt_number=child.retry_attempt_number if isinstance(child.retry_attempt_number, int) else None,
        status=child.status if isinstance(child.status, CallStatus) else None,
        scheduled_at=child.scheduled_at if isinstance(child.scheduled_at, datetime) else None,
    )

def cancel_evidence(detail: CallDetail):
    return CanaryCallMutationFailure(
        actual_status=detail.status if isinstance(detail.status, CallStatus) else None,
    )
"""

_ADAPTER = """\
from dataclasses import dataclass
from datetime import datetime

from sarj.plt.internal_client.models import Call, CallDetail, CallStatus, RetryKind

def _optional[T](value: object, expected: type[T]) -> T | None:
    return value if isinstance(value, expected) else None

@dataclass(frozen=True)
class CanaryCall:
    phone_number: str | None
    retry_kind: RetryKind | None
    retry_attempt_number: int | None
    status: CallStatus | None
    scheduled_at: datetime | None

    @classmethod
    def from_client(cls, call: Call | CallDetail) -> CanaryCall:
        return cls(
            phone_number=_optional(call.phone_number, str),
            retry_kind=_optional(call.retry_kind, RetryKind),
            retry_attempt_number=_optional(call.retry_attempt_number, int),
            status=_optional(call.status, CallStatus),
            scheduled_at=_optional(call.scheduled_at, datetime),
        )
"""

_ACCEPT = """\
from call_adapter import CanaryCall

def _require_retry(root: CanaryCall, child: CanaryCall):
    return CanaryRetryFailure(
        expected_target=root.phone_number,
        actual_target=child.phone_number,
        actual_kind=child.retry_kind,
        attempt_number=child.retry_attempt_number,
        status=child.status,
        scheduled_at=child.scheduled_at,
    )

def cancel_evidence(detail: CanaryCall):
    return CanaryCallMutationFailure(actual_status=detail.status)
"""


@dataclass(frozen=True, slots=True)
class _Unwrap:
    expression: ast.IfExp
    receiver: ast.Name


@final
class NoRepeatedIsinstanceUnwrap(Rule):
    id = "no-repeated-isinstance-unwrap"
    code = "SARJ786"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Normalize generated-client fields in an adapter before repeated use.",
        rationale=(
            "Repeated type-to-None checks spread the generated client's sentinel policy across consumers. "
            "A shared adapter gives the rest of the application a domain type with consistent optional fields."
        ),
        remediation=(
            "Map the SDK record to a domain record at the generated-client boundary. Reuse the normalized fields "
            "in consumers and preserve any distinctions between missing, null, and unexpected values they rely on."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Requires at least five nested attribute unwraps across two function bodies. Reports the first eligible "
                "expression in each affected function. Direct return and assignment values are left to SARJ080."
            ),
            (
                "An absolute import of UNSET and Unset from a package's types module and a receiver parameter annotated "
                "with a model from its models namespace identify the client at module level. Local receiver types "
                "are not inferred, so mixed client and first-party code can produce false positives."
            ),
            "Uses bare, unshadowed isinstance, a literal None fallback, and identical direct attributes on simple names.",
        ),
        examples=(
            RuleExample(
                example_id="telephony-retry-client-fields",
                title="Retry and cancellation evidence repeatedly unwrap SDK fields",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("canary.py", _REJECT),),
                focus_path=PurePosixPath("canary.py"),
                expected_count=2,
                public=True,
            ),
            RuleExample(
                example_id="telephony-client-adapter",
                title="Evidence uses normalized records from the client adapter",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("canary.py", _ACCEPT), ExampleFile.python("call_adapter.py", _ADAPTER)),
                focus_path=PurePosixPath("canary.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "Unset" not in context.source or "isinstance" not in context.source or context.generated:
            return []
        tree = context.tree
        if tree is None or not (packages := _client_packages(tree)) or context.has_wildcard_import:
            return []
        facts = AnnotationOrigins(context)
        groups = _candidate_groups(facts)
        if (
            len(groups) < _MIN_FUNCTIONS
            or sum(map(len, groups.values())) < _MIN_UNWRAPS
            or not any(_client_parameter(site.receiver, facts, packages) for sites in groups.values() for site in sites)
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=sites[0].expression.lineno,
                col=sites[0].expression.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=(
                    "Repeated generated-client field unwraps spread sentinel handling across functions. "
                    "Convert the SDK record once in its adapter and use the normalized domain fields here."
                ),
            )
            for sites in groups.values()
        ]


def _client_packages(tree: ast.Module) -> set[str]:
    imports: defaultdict[str, set[str]] = defaultdict(set)
    for statement in tree.body:
        match statement:
            case ast.ImportFrom(level=0, module=str() as module, names=aliases) if module.endswith(".types"):
                imports[module.removesuffix(".types")].update(alias.name for alias in aliases)
            case _:
                continue
    return {package for package, names in imports.items() if {"UNSET", "Unset"} <= names}


def _candidate_groups(
    facts: AnnotationOrigins,
) -> dict[ast.FunctionDef | ast.AsyncFunctionDef, list[_Unwrap]]:
    context = facts.context
    groups: defaultdict[ast.FunctionDef | ast.AsyncFunctionDef, list[_Unwrap]] = defaultdict(list)
    expressions = sorted(context.nodes(ast.IfExp), key=lambda node: (node.lineno, node.col_offset))
    for expression in expressions:
        receiver = _unwrap_receiver(expression, facts)
        if receiver is None or isinstance(context.parents.get(expression), ast.Return | ast.Assign | ast.AnnAssign):
            continue
        if (owner := _function_body_owner(expression, context)) is not None:
            groups[owner].append(_Unwrap(expression, receiver))
    return groups


def _function_body_owner(node: ast.AST, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    while (parent := context.parents.get(node)) is not None:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return parent if node in parent.body else None
            case ast.Lambda() | ast.ClassDef():
                return None
            case _:
                node = parent
    return None


def _unwrap_receiver(expression: ast.IfExp, facts: AnnotationOrigins) -> ast.Name | None:
    match expression:
        case ast.IfExp(
            test=ast.Call(
                func=ast.Name(id="isinstance") as predicate,
                args=[ast.Attribute(value=ast.Name() as receiver, attr=field), _],
                keywords=[],
            ),
            body=ast.Attribute(value=ast.Name(id=body_name), attr=body_field),
            orelse=ast.Constant(value=None),
        ) if receiver.id == body_name and field == body_field and facts.builtin(predicate, "isinstance", predicate):
            return receiver
        case _:
            return None


def _client_parameter(receiver: ast.Name, facts: AnnotationOrigins, packages: set[str]) -> bool:
    parameter = facts.binding(receiver.id, receiver)
    if not isinstance(parameter, ast.arg) or parameter.annotation is None:
        return False
    if (resolved := facts.resolve_annotation(parameter.annotation)) is None:
        return False
    names = [facts.qualified(member, resolved.at) for member in bit_or_members(resolved.expression)]
    return any(name.startswith(f"{package}.models.") for name in names if name is not None for package in packages)
