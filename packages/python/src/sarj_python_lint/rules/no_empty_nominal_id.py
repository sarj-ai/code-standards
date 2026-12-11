from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH = "app/funding.py"
_BAD = (
    'from typing import NewType\n\nAccountId = NewType("AccountId", str)\n\n\n'
    "def destination(chosen: str | None) -> AccountId:\n"
    "    if chosen is None:\n"
    '        return AccountId("")\n'
    "    return AccountId(chosen)\n"
)
_GOOD = _BAD.replace("-> AccountId:", "-> AccountId | None:").replace('return AccountId("")', "return None")


@final
class NoEmptyNominalId(Rule):
    id = "no-empty-nominal-id"
    code = "SARJ706"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A nominal id must not be built from an empty string.",
        rationale=(
            "An empty string is never a valid id, but wrapping it in a NewType makes it type as one, so the "
            "missing value reaches lookups, requests and stored rows as if it were present."
        ),
        remediation="Return or pass `Id | None` and branch on None, or fail before the id is needed.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a call of a first-party `NewType` over `str` whose only argument is the `''` literal or an "
                "`or` expression ending in `''`. The constructor must resolve to its declaration in available "
                "first-party source."
            ),
            "Empty strings passed to an id-typed parameter or field without the constructor are not reported.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "empty-account-id": RuleExample(
                title="A missing account is returned as an empty account id",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "optional-account-id": RuleExample(
                title="A missing account is returned as None",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (tree := context.tree) is None or context.generated or is_test_path(context.path):
            return []
        bindings = _NominalBindings(context, tree)
        if not bindings.might_call_constructor():
            return []
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            match call:
                case ast.Call(args=[value], keywords=[]) if _empty(value):
                    pass
                case _:
                    continue
            brand = bindings.brand(call.func, call.func, runtime=True)
            if (
                brand is None
                or brand.carrier != "builtins.str"
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            name = brand.declaration.id
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    f"`{ast.unparse(call)}` builds an empty `{name}`; pass `{name} | None` and branch on None instead.",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _empty(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value="") | ast.BoolOp(op=ast.Or(), values=[*_, ast.Constant(value="")]):
            return True
        case _:
            return False
