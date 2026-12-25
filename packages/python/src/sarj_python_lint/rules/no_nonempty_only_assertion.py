import ast
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import children, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_PATH: Final = "tests/test_search.py"
_NONEMPTY: Final = """\
from app.search import search


def test_search_finds_the_matching_title() -> None:
    assert len(search("tea", titles=["Green tea", "Coffee"])) > 0
"""
_HEAD: Final = _NONEMPTY.removesuffix('    assert len(search("tea", titles=["Green tea", "Coffee"])) > 0\n')
_CONTENTS: Final = _HEAD + '    assert search("tea", titles=["Green tea", "Coffee"]) == ["Green tea"]\n'
_GUARD: Final = _HEAD + (
    '    found = search("tea", titles=["Green tea", "Coffee"])\n'
    "    assert len(found) > 0\n"
    '    assert all("tea" in title for title in found)\n'
)


@final
class NoNonemptyOnlyAssertion(Rule):
    id = "no-nonempty-only-assertion"
    code = "SARJ812"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Assert what a collection or text holds, not only that it is not empty.",
        rationale=(
            "`assert len(found) > 0` passes for one wrong element as well as for the right ones, so the test keeps "
            "passing when the code under test returns the wrong rows, too many of them or the wrong text. The test "
            "author chose the input, so the exact result is usually known too."
        ),
        remediation=(
            "Compare the whole value (`assert found == [...]`), or its exact length when the elements have no value "
            "equality. When the size depends on timing or sampling, keep the lower bound and assert a property of "
            "the elements in the same test."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an `assert` directly in a collected pytest test function whose whole condition is "
                "`len(x) > 0`, `len(x) >= 1`, `len(x) != 0`, their mirrored forms or bare `len(x)`. Assertions in "
                "helpers, fixtures, test doubles and nested functions, conditions joined with `and` / `or`, chained "
                "comparisons, larger lower bounds such as `len(x) > 1`, comparisons with an empty literal "
                "(`x != []`) and plain truthiness (`assert x`) are not reported. `len` is not proven to be the builtin."
            ),
            (
                "Stays silent when the same expression is read on a later line of the test function, which covers a "
                "non-empty guard in front of `all(...)`, a loop or an index; whether that later read checks anything "
                "is not judged, so a second weak assertion on the value also silences the first. Stays silent too "
                "when an assertion anywhere in the test function says the same expression is empty (`assert not x`, "
                "`len(x) == 0`): the test is about the change, and the size afterwards can depend on timing. A "
                "before / after test whose result is fully known stays silent as well. An expression that contains a call is never matched "
                "with another statement. A test function that itself carries a `<marker>.parametrize(...)` or "
                "`given(...)` decorator is not reported: there the lower bound can be all that the inputs share. "
                "A parametrized class, an alias of the decorator and a parametrized fixture are not recognised."
            ),
        ),
        examples={
            "nonempty-only": RuleExample(
                title="Only non-emptiness is checked",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _NONEMPTY},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "exact-contents": RuleExample(
                title="The contents are asserted",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _CONTENTS},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "guard-before-a-property-of-the-elements": RuleExample(
                title="The value is read again in the same test",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GUARD},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or "assert" not in context.symbol_source
            or not is_test_path(context.path)
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=statement.lineno,
                col=statement.col_offset + 1,
                code=self.code,
                message=(
                    f"`{ast.unparse(statement.test)}` passes for any contents; "
                    "assert the exact contents or the exact length"
                ),
                severity=Severity.WARNING,
            )
            for test in collected_tests(context.tree.body)
            if not _runs_for_many_inputs(test)
            for statement in _own_asserts(test)
            if (subject := _nonempty_subject(statement.test)) is not None and not _explained(subject, statement, test)
        ]


def _runs_for_many_inputs(test: _Function) -> bool:
    for decorator in test.decorator_list:
        match decorator:
            case ast.Call(func=ast.Name(id="given") | ast.Attribute(attr="given" | "parametrize")):
                return True
            case _:
                pass
    return False


def _own_asserts(node: ast.AST) -> Iterator[ast.Assert]:
    for child in children(node):
        match child:
            case ast.Assert():
                yield child
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                pass
            case ast.stmt() | ast.ExceptHandler() | ast.match_case():
                yield from _own_asserts(child)
            case _:
                pass


def _nonempty_subject(condition: ast.expr) -> ast.expr | None:
    match condition:
        case ast.Compare(left=left, ops=[operator], comparators=[right]):
            pass
        case _:
            return _len_argument(condition)
    if (subject := _len_argument(left)) is not None:
        bound, lower = right, (ast.Gt, ast.GtE)
    elif (subject := _len_argument(right)) is not None:
        bound, lower = left, (ast.Lt, ast.LtE)
    else:
        return None
    match bound:
        case ast.Constant(value=int(value)) if not isinstance(value, bool):
            pass
        case _:
            return None
    strict, inclusive = lower
    if (isinstance(operator, strict | ast.NotEq) and value == 0) or (isinstance(operator, inclusive) and value == 1):
        return subject
    return None


def _len_argument(expression: ast.expr) -> ast.expr | None:
    match expression:
        case ast.Call(func=ast.Name(id="len"), args=[argument], keywords=[]) if not isinstance(argument, ast.Starred):
            return argument
        case _:
            return None


def _explained(subject: ast.expr, statement: ast.Assert, test: _Function) -> bool:
    if any(isinstance(node, ast.Call) for node in walk_ast(subject)):
        return False
    wanted = ast.dump(subject)
    end = statement.end_lineno or statement.lineno
    return any(
        (isinstance(node, type(subject)) and node.lineno > end and ast.dump(node) == wanted)
        or (isinstance(node, ast.Assert) and _says_empty(node.test, wanted))
        for node in walk_ast(test)
    )


def _says_empty(condition: ast.expr, wanted: str) -> bool:
    match condition:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return ast.dump(operand) == wanted
        case ast.Compare(left=left, ops=[ast.Eq()], comparators=[ast.Constant(value=int(value))]):
            return (
                value == 0
                and not isinstance(value, bool)
                and (argument := _len_argument(left)) is not None
                and ast.dump(argument) == wanted
            )
        case _:
            return False
