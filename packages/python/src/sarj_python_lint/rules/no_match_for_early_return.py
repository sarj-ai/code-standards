import ast
import io
import tokenize
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import enclosing_scope
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._suite_flow import following_statements
from sarj_python_lint.rules.prefer_match_type_dispatch import body_terminates


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_BINARY_CASES: Final = 2
_BRANCHING: Final = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.TryStar,
    ast.With,
    ast.AsyncWith,
    ast.Match,
)
_STRING_STARTS: Final = frozenset({tokenize.FSTRING_START, tokenize.TSTRING_START})
_STRING_ENDS: Final = frozenset({tokenize.FSTRING_END, tokenize.TSTRING_END})
_PATH: Final = "orders.py"
_HEAD: Final = """\
from app.store import Failed, Order, load


def describe(order_id: int) -> str | Failed:
    order = load(order_id)
"""
_MATCHED: Final = f"""\
{_HEAD}    match order:
        case Failed():
            return order
        case Order():
            if order.paid:
                return f"{{order.name}}: paid"
            return f"{{order.name}}: {{order.total}}"
"""
_GUARDED: Final = f"""\
{_HEAD}    if isinstance(order, Failed):
        return order
    if order.paid:
        return f"{{order.name}}: paid"
    return f"{{order.name}}: {{order.total}}"
"""
_SHORT: Final = f"""\
{_HEAD}    match order:
        case Failed():
            return order
        case Order():
            return f"{{order.name}}: {{order.total}}"
"""


@final
class NoMatchForEarlyReturn(Rule):
    id = "no-match-for-early-return"
    code = "SARJ806"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Hand a failure back with a guard clause, not with a two-arm `match`.",
        rationale=(
            "When the first arm only returns the matched value, the `match` makes one decision: stop here or go on. "
            "It costs two more lines than a guard and pushes the rest of the function two levels to the right."
        ),
        remediation=(
            "Write `if isinstance(result, Failure): return result` and continue at the same level. Assign the subject "
            "to a name first when it is a call. Keep the `match` when values of a third type can reach it, because they "
            "skip both arms."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Reports a `match` with exactly two unguarded class arms without subpatterns, where the body of the first "
                "is one `return` of the subject or of its capture."
            ),
            (
                "Reports only when the second arm branches or goes on to the code after the `match`. When it is a few "
                "plain statements that end in `return` or `raise`, both forms read equally well."
            ),
            (
                "Silent when the second arm is a wildcard, `None`, a literal or a pattern that reads fields, when either "
                "arm lists several classes, and when the arm that returns the value comes second."
            ),
            (
                "Silent when the second arm always leaves the block and code still follows the `match`: that code handles "
                "a third type."
            ),
            (
                "Silent when the second arm and the code after it never read the value: a type checker then reports a class "
                "added to the union only while the `match` names both classes. A read that accepts any type, such as an "
                "argument declared `object`, hides that class too and is not recognized."
            ),
            (
                "The suggested edit is not applied automatically: whether the two classes cover every value is a "
                "question for the type checker, and a name captured by the first arm is gone afterwards. No edit is "
                "offered when the subject is not a plain name, the second arm binds a name, a comment stands before its "
                "body or on its only `pass`, or its body starts on the `case` line or with a function or class."
            ),
        ),
        examples={
            "failure-handed-back": RuleExample(
                title="The first arm only hands the failure back",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _MATCHED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "guard-clause": RuleExample(
                title="A guard clause returns early",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GUARDED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "short-arms": RuleExample(
                title="Two short arms read well as a match",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SHORT},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.suffix == ".pyi" or context.generated or context.tree is None:
            return []
        return [
            Diagnostic(
                path=context.path,
                line=statement.lineno,
                col=statement.col_offset + 1,
                code=self.code,
                message=(
                    f"This `match` only returns `{ast.unparse(stopping)}` early; use a guard clause, "
                    f"`if isinstance(..., {ast.unparse(stopping)}): return ...`, and continue at the same level"
                ),
                severity=Severity.WARNING,
                fixes=_build_fix(statement, stopping, context),
            )
            for statement in context.nodes(ast.Match)
            if (stopping := _early_return_class(statement)) is not None
            and not _has_fallback(statement, context)
            and _reads_value(statement, context)
        ]


def _early_return_class(statement: ast.Match) -> ast.expr | None:
    if len(statement.cases) != _BINARY_CASES or any(case.guard is not None for case in statement.cases):
        return None
    first, second = statement.cases
    stopping = _class_arm(first.pattern)
    going_on = _class_arm(second.pattern)
    if stopping is None or going_on is None or not _continues(second.body):
        return None
    names = {node.id for node in (statement.subject,) if isinstance(node, ast.Name)}
    if isinstance(first.pattern, ast.MatchAs) and first.pattern.name is not None:
        names.add(first.pattern.name)
    match first.body:
        case [ast.Return(value=ast.Name(id=returned))] if returned in names:
            return stopping.cls
        case _:
            return None


def _has_fallback(statement: ast.Match, context: PythonFileContext) -> bool:
    return body_terminates(statement.cases[-1].body) and bool(
        following_statements(statement, context.parents[statement])
    )


def _reads_value(statement: ast.Match, context: PythonFileContext) -> bool:
    going_on = statement.cases[-1]
    names = {node.id for node in (statement.subject,) if isinstance(node, ast.Name)}
    if isinstance(going_on.pattern, ast.MatchAs) and going_on.pattern.name is not None:
        names.add(going_on.pattern.name)
    function = enclosing_scope(context.parents, statement, (ast.FunctionDef, ast.AsyncFunctionDef))
    return function is None or any(
        isinstance(node, ast.Name)
        and node.id in names
        and isinstance(node.ctx, ast.Load)
        and node.lineno >= going_on.body[0].lineno
        for node in walk_ast(function)
    )


def _class_arm(pattern: ast.pattern) -> ast.MatchClass | None:
    inner = pattern.pattern if isinstance(pattern, ast.MatchAs) else pattern
    return inner if isinstance(inner, ast.MatchClass) and not inner.patterns and not inner.kwd_patterns else None


def _continues(body: Sequence[ast.stmt]) -> bool:
    return not isinstance(body[-1], ast.Return | ast.Raise) or any(
        isinstance(statement, _BRANCHING) for statement in body
    )


def _build_fix(statement: ast.Match, stopping: ast.expr, context: PythonFileContext) -> tuple[Fix, ...]:
    match statement:
        case ast.Match(
            subject=ast.Name(id=subject),
            cases=[first, ast.match_case(pattern=ast.MatchClass() as going_on, body=[body, *rest])],
            end_lineno=int() as end,
        ) if not isinstance(body, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            pass
        case _:
            return ()
    empty = isinstance(body, ast.Pass) and not rest
    uncommented = range(statement.lineno, end + 1 if empty else body.lineno)
    if body.lineno <= (going_on.end_lineno or body.lineno) or not comment_line_numbers(context.source).isdisjoint(
        uncommented
    ):
        return ()
    source = io.StringIO(context.source, newline="").readlines()
    if not source[end - 1].endswith("\n"):
        return ()
    margin = source[statement.lineno - 1][: statement.col_offset]
    indent = source[body.lineno - 1][: body.col_offset]
    inside_strings = frozenset(string_continuation_lines(context.source))
    kept: list[str] = []
    for number, line in enumerate(source[body.lineno - 1 : end], start=body.lineno):
        if number in inside_strings or not line.strip():
            kept.append(line)
        elif line.startswith(indent):
            kept.append(margin + line.removeprefix(indent))
        else:
            return ()
    if empty:
        kept.clear()
    step = _indentation(source[first.pattern.lineno - 1])
    guard = f"{margin}if isinstance({subject}, {ast.unparse(stopping)}):\n{step}return {subject}\n"
    return (
        Fix(
            "Return early with a guard clause",
            AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            (TextEdit(statement.lineno, 1, end + 1, 1, guard + "".join(kept)),),
        ),
    )


def _indentation(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def string_continuation_lines(source: str) -> Iterator[int]:
    opened: list[int] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in _STRING_STARTS:
            opened.append(token.start[0])
        elif token.type in _STRING_ENDS:
            yield from range(opened.pop() + 1, token.end[0] + 1)
        elif token.type == tokenize.STRING:
            yield from range(token.start[0] + 1, token.end[0] + 1)
