from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH = "app/transfer.py"
_CONTEXT = """from typing import NewType

from pydantic import BaseModel

SipAccountId = NewType("SipAccountId", int)


class TransferExecutionContext(BaseModel):
    sip_account_id: int | None


def account_for_transfer(ctx: TransferExecutionContext) -> SipAccountId | None:
    return SipAccountId(ctx.sip_account_id) if ctx.sip_account_id is not None else None
"""


@final
class NoOptionalNominalRewrap(ProjectRule):
    id = "no-optional-nominal-rewrap"
    code = "SARJ782"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Carry optional nominal IDs from their source instead of wrapping each use.",
        rationale="Carrying a raw ID through the code erases its domain and repeats the same conversion at each use.",
        remediation=(
            "Type the source field, parameter or local as `NominalId | None` and pass it through. "
            "Normalize absent values at the source when the old expression used a truth test."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The wrapped value must be a name or attribute chain and must match the test operand. "
                "Subscripts, call results and transformed arguments are skipped."
            ),
            (
                "The constructor must resolve to a supported NewType declaration in available first-party source. "
                "Unresolved or ambiguous constructors are skipped."
            ),
        ),
        examples=(
            RuleExample(
                example_id="optional-sip-account-rewrap",
                title="A transfer context carries an unbranded SIP account ID",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _CONTEXT),),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="optional-sip-account-pass-through",
                title="The transfer context carries the optional SIP account ID",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        _PATH,
                        _CONTEXT.replace("sip_account_id: int", "sip_account_id: SipAccountId").replace(
                            "SipAccountId(ctx.sip_account_id) if ctx.sip_account_id is not None else None",
                            "ctx.sip_account_id",
                        ),
                    ),
                ),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (tree := context.tree) is None or context.generated:
            return []
        bindings = _NominalBindings(context, tree)
        findings: list[Diagnostic] = []
        for expression in context.nodes(ast.IfExp):
            wrap = _matching_wrap(expression)
            if wrap is None or context.suppressions.is_suppressed(expression.lineno, self.code):
                continue
            constructor, value = wrap
            if (brand := bindings.brand(constructor, constructor, runtime=True)) is None:
                continue
            nominal = brand.declaration.id
            findings.append(
                Diagnostic(
                    context.path,
                    expression.lineno,
                    expression.col_offset + 1,
                    self.code,
                    f"Type the source of `{ast.unparse(value)}` as `{nominal} | None` and pass through the optional ID.",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _matching_wrap(expression: ast.IfExp) -> tuple[ast.expr, ast.expr] | None:
    match expression:
        case ast.IfExp(body=ast.Call(args=[value], keywords=[]) as call, orelse=ast.Constant(value=None)):
            tested = _none_guard_operand(expression.test, ast.IsNot)
            if tested is None:
                tested = expression.test
        case ast.IfExp(body=ast.Constant(value=None), orelse=ast.Call(args=[value], keywords=[]) as call):
            tested = _none_guard_operand(expression.test, ast.Is)
        case _:
            return None
    if _name_rooted(value) and tested is not None and ast.compare(value, tested):
        return call.func, value
    return None


def _none_guard_operand(test: ast.expr, operator: type[ast.Is | ast.IsNot]) -> ast.expr | None:
    match test:
        case ast.Compare(left=operand, ops=[comparison], comparators=[ast.Constant(value=None)]) if isinstance(
            comparison, operator
        ):
            return operand
        case _:
            return None


def _name_rooted(value: ast.expr) -> bool:
    while isinstance(value, ast.Attribute):
        value = value.value
    return isinstance(value, ast.Name)
