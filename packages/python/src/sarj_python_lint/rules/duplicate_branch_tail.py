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
    from collections.abc import Iterator, Sequence

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext


_MIN_ARM_LENGTH = 2
_MIN_STEPS = 2

_BAD = """\
def save_balance(existing, amount):
    if existing:
        record = load(existing)
        record.balance = amount
        record.save()
    else:
        record = create()
        record.balance = amount
        record.save()
"""
_GOOD = """\
def save_balance(existing, amount):
    if existing:
        record = load(existing)
    else:
        record = create()
    record.balance = amount
    record.save()
"""


@final
class DuplicateBranchTail(Rule):
    id = "duplicate-branch-tail"
    code = "SARJ824"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Every branch of an if statement repeats the same final steps.",
        rationale="Changing a repeated operation in one branch can leave the other branches out of sync.",
        remediation="Keep the conditions and branch-specific work in order. Move the shared steps just after the whole conditional if they still type-check there.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires an explicit else and different work before the common ending. Compares syntax trees across all arms, including every elif.",
            "Looks for at least two repeated operations, including those inside a shared compound statement. A single final call also qualifies if it has a nonconstant argument or is a method call with no arguments. This includes awaited calls. Skips a lone final call already made earlier in an arm, such as logging after each write. The rule does not infer side effects.",
            "Skips common narrowing patterns and generated files. Review branch-specific types, bindings and comments before combining the steps.",
        ),
        examples={
            "repeated-save": RuleExample(
                title="Both branches set the balance and save",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": _BAD},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "shared-save": RuleExample(
                title="Set the balance and save once after choosing the record",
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
        findings: list[Diagnostic] = []
        branches = context.nodes(ast.If)
        continuations = {branch for node in branches if (branch := _elif(node)) is not None}
        for node in branches:
            if node in continuations or not node.orelse or len(node.body) < _MIN_ARM_LENGTH:
                continue
            if _repeats_tail(node) and not context.suppressions.is_suppressed(node.lineno, self.code):
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=node.lineno,
                        col=node.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message="Every branch repeats the same final work. Keep the conditions in order and consider moving that work after the entire conditional if it still type-checks there.",
                    )
                )
        return sorted(findings, key=lambda finding: finding.line)


def _elif(node: ast.If) -> ast.If | None:
    match node.orelse:
        case [ast.If() as branch] if branch.col_offset == node.col_offset:
            return branch
        case _:
            return None


def _repeats_tail(node: ast.If) -> bool:
    tests = [node.test]
    arms = [node.body]
    while (branch := _elif(node)) is not None:
        tests.append(branch.test)
        arms.append(branch.body)
        node = branch
    if len(node.orelse) < _MIN_ARM_LENGTH:
        return False
    arms.append(node.orelse)
    try:
        size = _shared_length(arms[0], arms[1:])
        if not size or not all(_has_prefix(arm[:-size]) for arm in arms):
            return False
        repeated_call = (
            size == 1
            and isinstance(arms[0][-1], ast.Expr)
            and any(ast.compare(stmt, arm[-1]) for arm in arms for stmt in arm[:-1])
        )
        return not repeated_call and _shareable(arms[0][-size:], tests)
    except RecursionError:
        return False


def _shared_length(first: Sequence[ast.stmt], others: Sequence[Sequence[ast.stmt]]) -> NonNegativeInt:
    limit = min(map(len, (first, *others)))
    for offset in range(1, limit + 1):
        if not all(ast.compare(first[-offset], other[-offset]) for other in others):
            return offset - 1
    return limit


def _has_prefix(prefix: Sequence[ast.stmt]) -> bool:
    return any(not isinstance(stmt, ast.Pass) for stmt in prefix) and not any(
        isinstance(stmt, ast.Return | ast.Raise | ast.Continue | ast.Break) for stmt in prefix
    )


def _shareable(tail: Sequence[ast.stmt], tests: Sequence[ast.expr]) -> bool:
    narrowed = {name for test in tests for name in _narrowed_names(test)}
    steps = 0
    for statement in tail:
        for node in walk_ast(statement):
            match node:
                case ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.TypeAlias():
                    return False
                case ast.Name() | ast.Attribute() if dotted_name(node) in narrowed:
                    return False
                case (
                    ast.Assign()
                    | ast.AugAssign()
                    | ast.Assert()
                    | ast.Return(value=ast.expr())
                    | ast.Raise(exc=ast.expr())
                    | ast.Expr(value=ast.Call() | ast.Await() | ast.Yield() | ast.YieldFrom())
                ):
                    steps += 1
                case _:
                    pass
    return steps >= _MIN_STEPS or (len(tail) == 1 and _final_call(tail[0]))


def _final_call(statement: ast.stmt) -> bool:
    match statement:
        case ast.Expr(value=ast.Call() as call) | ast.Expr(value=ast.Await(value=ast.Call() as call)):
            if not call.args and not call.keywords:
                return isinstance(call.func, ast.Attribute)
            return any(not isinstance(arg, ast.Constant) for arg in call.args) or any(
                not isinstance(keyword.value, ast.Constant) for keyword in call.keywords
            )
        case _:
            return False


def _narrowed_names(test: ast.expr) -> Iterator[str]:
    match test:
        case ast.BoolOp(values=values):
            for value in values:
                yield from _narrowed_names(value)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            yield from _narrowed_names(operand)
        case ast.Compare(ops=ops) if all(isinstance(op, ast.Lt | ast.LtE | ast.Gt | ast.GtE) for op in ops):
            return
        case ast.Call() | ast.Compare() | ast.Subscript():
            yield from (node.id for node in walk_ast(test) if isinstance(node, ast.Name))
        case ast.Name() | ast.Attribute():
            if name := dotted_name(test):
                yield name
        case _:
            return
