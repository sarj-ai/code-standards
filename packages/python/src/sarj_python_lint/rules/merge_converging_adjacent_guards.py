from __future__ import annotations

import ast
import itertools
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import owned_statement_lists
from sarj_python_lint.rules._suppression_comments import scan_comments


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_BAD = "def select(closed, messages):\n    if closed:\n        return None\n    if not messages:\n        return None\n    return messages[0]\n"
_GOOD = "def select(closed, messages):\n    if closed or not messages:\n        return None\n    return messages[0]\n"


@final
class MergeConvergingAdjacentGuards(Rule):
    id = "merge-converging-adjacent-guards"
    code = "SARJ615"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Adjacent if statements end in the same exit.",
        rationale="Back-to-back guards that run the same exiting body are one decision split across branches; each copy must be kept in sync without changing behavior.",
        remediation="Join the conditions with `or` in their original order under one guard.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only sibling if statements without else branches whose bodies are AST-identical and end in return, raise, continue or break are compared; elif chains belong to Ruff SIM114.",
            "Guards with comments anywhere in the run and generated sources are excluded.",
            "The safe fix joins the conditions in one line, or in a wrapped header with one operand per line, when they contain at most five Boolean terms combined. A wrapped header needs a first guard without an immediately preceding comment, and lines within 100 columns or the longer of the two headers. It leaves guards that Ruff would then fold (SIM102, SIM103, SIM110) or whose conditions it would merge (PLR1714, SIM101, PIE810), conditions that are assignment, conditional, lambda or yield expressions, and multi-line strings.",
        ),
        examples={
            "repeated-guard-exit": RuleExample(
                title="Adjacent guards return the same value",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": _BAD},
                focus_path="app/service.py",
                expected_count=1,
                fixed_files={"app/service.py": _GOOD},
                public=True,
            ),
            "one-guard": RuleExample(
                title="One guard owns the shared exit",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/service.py": _GOOD},
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if context.generated or tree is None:
            return []
        commented = {comment.line for comment in scan_comments(context.source)}
        findings: list[Diagnostic] = []
        for node in walk_ast(tree):
            for statements in owned_statement_lists(node):
                findings.extend(
                    Diagnostic(
                        path=context.path,
                        line=guard.lineno,
                        col=guard.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message="Adjacent if statements run the same exit; join their conditions with `or` under one guard.",
                    )
                    for guard in _run_starts(statements, commented)
                    if not context.suppressions.is_suppressed(guard.lineno, self.code)
                )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _run_starts(statements: Sequence[ast.stmt], commented: set[int]) -> list[ast.stmt]:
    pairs = [_same_exit(first, second, commented) for first, second in itertools.pairwise(statements)]
    return [statements[index + 1] for index, same in enumerate(pairs) if same and not (index and pairs[index - 1])]


def _same_exit(first: ast.stmt, second: ast.stmt, commented: set[int]) -> bool:
    match first, second:
        case ast.If(body=[*_, ast.Return() | ast.Raise() | ast.Continue() | ast.Break()], orelse=[]), ast.If(orelse=[]):
            return ast.dump(ast.Module(body=first.body, type_ignores=[])) == ast.dump(
                ast.Module(body=second.body, type_ignores=[])
            ) and commented.isdisjoint(range(first.lineno, (second.end_lineno or second.lineno) + 1))
        case _:
            return False
