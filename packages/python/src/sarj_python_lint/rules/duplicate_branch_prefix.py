import ast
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
from sarj_python_lint.rules._ast_names import dotted_name
from sarj_python_lint.rules._paths import is_generated_source


if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_BAD = """\
def notify(urgent, order):
    if urgent:
        receipt = make_receipt(order)
        page(receipt)
    else:
        receipt = make_receipt(order)
        email(receipt)
"""
_GOOD = """\
def notify(urgent, order):
    send_now = bool(urgent)
    receipt = make_receipt(order)
    if send_now:
        page(receipt)
    else:
        email(receipt)
"""


@final
class DuplicateBranchPrefix(Rule):
    id = "duplicate-branch-prefix"
    code = "SARJ825"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Every branch of an if statement starts with the same work.",
        rationale="A change to the shared setup in just one branch can leave the others out of sync.",
        remediation="Keep one copy of the shared work. Preserve evaluation order by recording the branch decision first if needed.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires a final else, structurally identical leading statements in every arm and some different work afterward.",
            "Looks for repeated computations, updates, calls with nonconstant arguments, compound statements or multiple steps. Skips generated files and complex conditions such as calls and assignments.",
            "Skips direct dependencies on tested values. Review type narrowing, comments, aliases and side effects before moving work across a condition.",
        ),
        examples={
            "repeated-receipt": RuleExample(
                title="Both branches build the same receipt",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": _BAD},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "shared-receipt": RuleExample(
                title="Choose the delivery mode before building the receipt once",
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
        if "else" not in context.source or context.generated or context.tree is None:
            return []
        if "DO NOT EDIT" in context.source and context.tree.body:
            header = context.source_lines[: context.tree.body[0].lineno - 1]
            if any("DO NOT EDIT" in line and is_generated_source(line) for line in header):
                return []
        branches = context.nodes(ast.If)
        continuations = {child for node in branches if (child := _continuation(node)) is not None}
        findings = [
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message="Every branch starts with the same work. Consider sharing it once, preserving the order of condition evaluation and side effects.",
            )
            for node in branches
            if node.orelse
            and node not in continuations
            and _repeats_setup(node)
            and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]
        return sorted(findings, key=lambda finding: finding.line)


def _continuation(node: ast.If) -> ast.If | None:
    if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If) and node.col_offset == node.orelse[0].col_offset:
        return node.orelse[0]
    return None


def _repeats_setup(node: ast.If) -> bool:
    conditions = [node.test]
    arms = [node.body]
    while (child := _continuation(node)) is not None:
        conditions.append(child.test)
        arms.append(child.body)
        node = child
    if not node.orelse:
        return False
    arms.append(node.orelse)
    prefix: list[ast.stmt] = []
    try:
        rest = arms[1:]
        for index, first in enumerate(arms[0]):
            if not all(index < len(arm) and ast.compare(first, arm[index]) for arm in rest):
                break
            prefix.append(first)
    except RecursionError:
        return False
    if not prefix or not any(not isinstance(stmt, ast.Pass) for arm in arms for stmt in arm[len(prefix) :]):
        return False
    return _substantial(prefix) and _independent(conditions, prefix)


def _substantial(prefix: Sequence[ast.stmt]) -> bool:
    match prefix:
        case [ast.Assign(value=value) | ast.AnnAssign(value=value)]:
            return value is not None and any(
                isinstance(part, ast.Call | ast.Await | ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp)
                for part in walk_ast(value)
            )
        case [ast.AugAssign(value=value)]:
            return not isinstance(value, ast.Constant)
        case [ast.Expr(value=ast.Call() as call) | ast.Expr(value=ast.Await(value=ast.Call() as call))]:
            return any(not isinstance(arg, ast.Constant) for arg in call.args) or any(
                not isinstance(keyword.value, ast.Constant) for keyword in call.keywords
            )
        case [ast.Expr()]:
            return False
        case _:
            return all(
                isinstance(
                    stmt,
                    ast.Assign
                    | ast.AnnAssign
                    | ast.AugAssign
                    | ast.Expr
                    | ast.If
                    | ast.For
                    | ast.AsyncFor
                    | ast.While
                    | ast.With
                    | ast.AsyncWith
                    | ast.Try
                    | ast.TryStar,
                )
                for stmt in prefix
            )


def _independent(conditions: Sequence[ast.expr], prefix: Sequence[ast.stmt]) -> bool:
    tested: set[str] = set()
    pending = list(conditions)
    while pending:
        condition = pending.pop()
        match condition:
            case ast.Name() | ast.Attribute():
                if not (name := dotted_name(condition)):
                    return False
                tested.add(name)
            case ast.BoolOp() | ast.UnaryOp() | ast.Compare() | ast.List() | ast.Tuple() | ast.Set():
                pending.extend(child for child in ast.iter_child_nodes(condition) if isinstance(child, ast.expr))
            case ast.Constant():
                continue
            case _:
                return False
    return bool(tested) and not any(_conflicts(part, tested) for stmt in prefix for part in walk_ast(stmt))


def _conflicts(part: ast.AST, tested: Collection[str]) -> bool:
    match part:
        case (
            ast.Lambda()
            | ast.FunctionDef()
            | ast.AsyncFunctionDef()
            | ast.ClassDef()
            | ast.TypeAlias()
            | ast.Import()
            | ast.ImportFrom()
        ):
            return True
        case ast.Name() | ast.Attribute():
            name = dotted_name(part)
            return name in tested or (
                name is not None
                and not isinstance(part.ctx, ast.Load)
                and any(value.startswith(f"{name}.") for value in tested)
            )
        case _:
            return False
