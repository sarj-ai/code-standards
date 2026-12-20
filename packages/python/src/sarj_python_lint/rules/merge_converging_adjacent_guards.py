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
from sarj_python_lint.rules._ast_index import object_list
from sarj_python_lint.rules._comments import owned_statement_lists
from sarj_python_lint.rules._suppression_comments import scan_comments


if TYPE_CHECKING:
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
            "The safe fix joins conditions in their original order, parenthesizing `and` operands. It requires a single exit statement in each guard, complete physical statement boundaries and only whitespace between guards. Multi-statement bodies and sources with visible warning, frame or dynamic namespace observation remain manual because relocating statements may change observable behavior. Every proposed autofix pass containing this rule must preserve the ordered compiler local, cell and free variables throughout the source and complete the next diagnostic pass without exceeding syntax or recursion limits. Otherwise only other rule fixes are considered for that pass. Wrapped headers require at most five Boolean terms, 100-column individual operand lines, and no immediately preceding comment. The multiline fallback keeps operands that originally shared a physical line together, checks the parsed replacement against the original operands, and skips multiline string literals, explicit continuations and expressions beyond the parser or comparison's recursion limits. It accepts bare exits, literal returns and returns of existing function parameters. Boolean returns are joined only when immediately followed by an assignment or expression statement, avoiding Ruff SIM103 and SIM110. Root assignment, conditional, lambda and yield expressions remain manual.",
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
        for node in ast.walk(tree):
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


def _run_starts(statements: list[ast.stmt], commented: set[int]) -> list[ast.stmt]:
    pairs = [_same_exit(first, second, commented) for first, second in itertools.pairwise(statements)]
    return [statements[index + 1] for index, same in enumerate(pairs) if same and not (index and pairs[index - 1])]


def _same_exit(first: ast.stmt, second: ast.stmt, commented: set[int]) -> bool:
    match first, second:
        case ast.If(body=[*_, ast.Return() | ast.Raise() | ast.Continue() | ast.Break()], orelse=[]), ast.If(orelse=[]):
            return (
                len(first.body) == len(second.body)
                and commented.isdisjoint(range(first.lineno, (second.end_lineno or second.lineno) + 1))
                and _same_body(first.body, second.body)
            )
        case _:
            return False


def _same_body(first: list[ast.stmt], second: list[ast.stmt]) -> bool:
    left, right = ast.Module(body=first, type_ignores=[]), ast.Module(body=second, type_ignores=[])
    try:
        return ast.dump(left) == ast.dump(right)
    except RecursionError:
        return _same_deep_structure(left, right)


def _same_deep_structure(first: ast.AST, second: ast.AST) -> bool:
    pending: list[tuple[object, ...]] = [(first, second)]
    while pending:
        left, right = pending.pop()
        if type(left) is not type(right):
            return False
        if isinstance(left, ast.AST) and isinstance(right, ast.AST):
            left_fields: dict[str, object] = dict(ast.iter_fields(left))
            right_fields: dict[str, object] = dict(ast.iter_fields(right))
            if tuple(left_fields) != tuple(right_fields):
                return False
            pending.extend(zip(left_fields.values(), right_fields.values(), strict=True))
        elif object_list(left) and object_list(right):
            if len(left) != len(right):
                return False
            pending.extend(zip(left, right, strict=True))
        elif repr(left) != repr(right):
            return False
    return True
