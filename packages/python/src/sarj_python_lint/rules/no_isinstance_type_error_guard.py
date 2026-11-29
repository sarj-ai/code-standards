from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._comments import owned_statement_lists


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_BAD = "def port(value: object) -> int:\n    if not isinstance(value, int):\n        raise TypeError(value)\n    return value\n"
_GOOD = "def port(value: int) -> int:\n    return value\n"


@final
class NoIsinstanceTypeErrorGuard(Rule):
    id = "no-isinstance-type-error-guard"
    code = "SARJ619"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare the accepted type instead of raising TypeError after an isinstance check.",
        rationale="A runtime type guard that raises TypeError means the signature admits values the code rejects; the contract is enforced by hand where type checkers cannot see it.",
        remediation="Narrow the parameter, attribute or return type so callers cannot pass the rejected value, parse untrusted input once at the boundary into a typed model, and end exhaustive type dispatch with assert_never.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports a builtin TypeError raised as the last statement of an isinstance check's failure branch: the body of a negated check, the else branch or next statement of a positive check, or a wildcard case after class patterns.",
            "Generated sources are not reported.",
        ),
        examples=(
            RuleExample(
                example_id="runtime-type-guard",
                title="A parameter accepts a type the function rejects",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/ports.py", _BAD),),
                focus_path=PurePosixPath("app/ports.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="declared-type",
                title="The signature admits only the accepted type",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/ports.py", _GOOD),),
                focus_path=PurePosixPath("app/ports.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if (
            "TypeError" not in context.symbol_source
            or context.generated
            or tree is None
            or not all(
                context.imports.builtin_is_unshadowed(name) for name in ("isinstance", "issubclass", "TypeError")
            )
        ):
            return []
        raises = dict.fromkeys(
            branch[-1]
            for node in ast.walk(tree)
            for statements in owned_statement_lists(node)
            for index, statement in enumerate(statements)
            if (branch := _failure_branch(statement, statements[index + 1 : index + 2]))
            and _raises_type_error(branch[-1])
        )
        return sorted(
            (
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message="Raising TypeError after a runtime type check signals a type that admits illegal values; declare the accepted type instead.",
                )
                for statement in raises
                if not context.suppressions.is_suppressed(statement.lineno, self.code)
            ),
            key=lambda finding: (finding.line, finding.col),
        )


def _failure_branch(statement: ast.stmt, following: list[ast.stmt]) -> list[ast.stmt]:
    match statement:
        case ast.If(test=test, body=body, orelse=orelse):
            polarities = _probe_polarities(test)
            if False in polarities:
                return body
            if True not in polarities:
                return []
            if not orelse:
                return following if isinstance(body[-1], ast.Return | ast.Raise | ast.Continue | ast.Break) else []
            while len(orelse) == 1 and isinstance(orelse[0], ast.If):
                orelse = orelse[0].orelse
            return orelse
        case ast.Match(cases=[*cases, ast.match_case(pattern=ast.MatchAs(pattern=None), guard=None, body=body)]) if any(
            isinstance(node, ast.MatchClass) for case in cases for node in ast.walk(case.pattern)
        ):
            return body
        case _:
            return []


def _probe_polarities(test: ast.expr) -> set[bool]:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return {not polarity for polarity in _probe_polarities(operand)}
        case ast.BoolOp(values=values):
            return set[bool]().union(*map(_probe_polarities, values))
        case ast.Call(func=ast.Name(id="isinstance" | "issubclass")):
            return {True}
        case _:
            return set()


def _raises_type_error(statement: ast.stmt) -> bool:
    match statement:
        case ast.Raise(exc=ast.Name(id="TypeError") | ast.Call(func=ast.Name(id="TypeError"))):
            return True
        case _:
            return False
