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
from sarj_python_lint.rules._ast_names import assigned_values
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import dunder_test_owner, opts_out


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Assertion = ast.Assert | ast.Expr

_TYPED_EMPTY_EQUAL_METHODS: Final = frozenset(
    {
        "assertEqual",
        "assertListEqual",
        "assertDictEqual",
        "assertTupleEqual",
        "assertSetEqual",
        "assertCountEqual",
    }
)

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
    code = "SARJ813"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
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
                "Reports an `assert` directly in a collected test function or `Test*` / `*TestCase` test method whose "
                "whole condition is `len(x) > 0`, `len(x) >= 1`, `len(x) != 0`, their mirrored forms or bare `len(x)`. "
                "Also reports standalone `unittest` `self.assertGreater(len(x), 0)`, `self.assertGreaterEqual(len(x), "
                "1)`, `self.assertLess(0, len(x))`, `self.assertLessEqual(1, len(x))`, `self.assertNotEqual(len(x), 0)` "
                "(and mirrored), `self.assertTrue(...)` with those same length conditions, and `self.assertNotEqual` "
                'comparing a non-literal expression against an empty literal (`[]`, `()`, `{}`, `""`, `b""`, `set()`, '
                "`frozenset()`). Assertions in helpers, fixtures, properties, `__test__ = False` scopes/targets, test "
                "doubles and nested functions, conditions joined with `and` / `or`, chained comparisons, larger lower "
                "bounds such as `len(x) > 1`, plain `assert x != []` and plain truthiness (`assert x`, "
                "`self.assertTrue(x)`) are not reported. `len` is not proven to be the builtin, "
                "`self.assertNotEqual(x, <empty>)` does not prove `x` is a collection or text (so `__eq__` inequality "
                "tests against empty literals can match), and `TestCase` discovery only recognises `Test*` classes and "
                "direct `*TestCase` / `*.*TestCase` bases."
            ),
            (
                "Stays silent when the same expression is read on a later line of the test function, which covers a "
                "non-empty guard in front of `all(...)`, a loop or an index; whether that later read checks anything "
                "is not judged, so a second weak assertion on the value also silences the first. Stays silent too "
                "when an assertion anywhere in the test function says the same expression is empty (`assert not x`, "
                "`assert not len(x)`, `assert len(x) == 0`, `assert x == <empty>`, `self.assertFalse(x)`, "
                "`self.assertFalse(len(x))`, `self.assertEqual` / `self.assertListEqual` / `self.assertDictEqual` / "
                "`self.assertTupleEqual` / `self.assertSetEqual` / `self.assertSequenceEqual` / `self.assertCountEqual` "
                "against `0` or an empty literal, or `self.assertTrue(...)` of an empty check): the test is about the "
                "change, and the size afterwards can depend on timing. A before / after test whose result is fully "
                "known stays silent as well. An expression that contains a call is never matched with another "
                "statement, except a pure name or attribute chain ending in `.get(<constant>)`. A test function or "
                "test class that carries a `<marker>.parametrize(...)`, `given(...)`, or `*.given(...)` "
                "decorator is not reported: there the lower bound can be all that the inputs share. An alias of the "
                "decorator, a parametrized fixture, and unittest expansion decorators such as `parameterized.expand` "
                "or `ddt.data` are not recognised."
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
                    f"`{ast.unparse(assertion)}` passes for any contents; assert the exact contents or the exact length"
                ),
                severity=Severity.ERROR,
            )
            for test in _collected_tests(context.tree.body)
            for statement in _own_assertions(test)
            if (matched := _nonempty_assertion(statement, test)) is not None
            and not _explained(matched[0], statement, test)
            for assertion in (matched[1],)
        ]


def _collected_tests(statements: Sequence[ast.stmt]) -> Iterator[_Function]:
    if opts_out(statements):
        return
    disabled = {
        owner
        for target, value in assigned_values(statements)
        if (owner := dunder_test_owner(target)) is not None
        and (not isinstance(value, ast.Constant) or value.value is not True)
    }
    for statement in statements:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if (
                statement.name.startswith("test")
                and statement.name not in disabled
                and not _is_non_test_function(statement)
                and not _runs_for_many_inputs(statement)
            ):
                yield statement
            case ast.ClassDef() if (
                _is_test_class(statement) and statement.name not in disabled and not _runs_for_many_inputs(statement)
            ):
                yield from _collected_tests(statement.body)
            case _:
                pass


def _is_non_test_function(node: _Function) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        match target:
            case (
                ast.Name(id="fixture" | "property" | "cached_property")
                | ast.Attribute(attr="fixture" | "cached_property")
            ):
                return True
            case _:
                pass
    return False


def _is_test_class(node: ast.ClassDef) -> bool:
    return node.name.startswith("Test") or any(
        (isinstance(base, ast.Name) and base.id.endswith("TestCase"))
        or (isinstance(base, ast.Attribute) and base.attr.endswith("TestCase"))
        for base in node.bases
    )


def _runs_for_many_inputs(node: _Function | ast.ClassDef) -> bool:
    for decorator in node.decorator_list:
        match decorator:
            case ast.Call(func=ast.Name(id="given") | ast.Attribute(attr="given" | "parametrize")):
                return True
            case _:
                pass
    return False


def _own_assertions(node: ast.AST) -> Iterator[_Assertion]:
    for child in children(node):
        match child:
            case ast.Assert() | ast.Expr(value=ast.Call()):
                yield child
            case ast.Expr() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                pass
            case ast.stmt() | ast.ExceptHandler() | ast.match_case():
                yield from _own_assertions(child)
            case _:
                pass


def _nonempty_assertion(statement: _Assertion, test: _Function) -> tuple[ast.expr, ast.expr] | None:
    if isinstance(statement, ast.Assert):
        subject = _nonempty_subject(statement.test)
        return (subject, statement.test) if subject is not None else None
    if isinstance(statement.value, ast.Call):
        subject = _nonempty_unittest_subject(statement.value, test)
        return (subject, statement.value) if subject is not None else None
    return None


def _nonempty_unittest_subject(call: ast.Call, test: _Function) -> ast.expr | None:
    method = _self_assert_method(call, test)
    if method == "assertTrue":
        args = _positional_assert_args(call, 1)
        return _nonempty_subject(args[0]) if args is not None else None
    if (
        method not in {"assertGreater", "assertGreaterEqual", "assertLess", "assertLessEqual", "assertNotEqual"}
        or (pair := _positional_assert_args(call, 2)) is None
    ):
        return None
    left, right = pair
    match method:
        case "assertGreater":
            return _len_argument(left) if _int_constant(right) == 0 else None
        case "assertGreaterEqual":
            return _len_argument(left) if _int_constant(right) == 1 else None
        case "assertLess":
            return _len_argument(right) if _int_constant(left) == 0 else None
        case "assertLessEqual":
            return _len_argument(right) if _int_constant(left) == 1 else None
        case "assertNotEqual":
            return _zero_len_or_empty_pair(left, right)
        case _:
            return None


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
    if (value := _int_constant(bound)) is None:
        return None
    strict, inclusive = lower
    if (isinstance(operator, strict | ast.NotEq) and value == 0) or (isinstance(operator, inclusive) and value == 1):
        return subject
    return None


def _explained(subject: ast.expr, statement: _Assertion, test: _Function) -> bool:
    if not _matchable_subject(subject):
        return False
    wanted = ast.dump(subject)
    end = statement.end_lineno or statement.lineno
    return any(
        (isinstance(node, type(subject)) and node.lineno > end and ast.dump(node) == wanted)
        or (isinstance(node, ast.Assert) and _says_empty(node.test, wanted))
        or (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and _says_empty_unittest(node.value, test, wanted)
        )
        for node in walk_ast(test)
    )


def _matchable_subject(subject: ast.expr) -> bool:
    if not any(isinstance(node, ast.Call) for node in walk_ast(subject)):
        return True
    match subject:
        case ast.Call(
            func=ast.Attribute(value=receiver, attr="get"),
            args=[ast.Constant()],
            keywords=[],
        ):
            while isinstance(receiver, ast.Attribute):
                receiver = receiver.value
            return isinstance(receiver, ast.Name)
        case _:
            return False


def _says_empty_unittest(call: ast.Call, test: _Function, wanted: str) -> bool:
    match _self_assert_method(call, test):
        case "assertFalse":
            if (args := _positional_assert_args(call, 1)) is None:
                return False
            return ast.dump(args[0]) == wanted or (
                (subject := _len_argument(args[0])) is not None and ast.dump(subject) == wanted
            )
        case "assertTrue":
            args = _positional_assert_args(call, 1)
            return args is not None and _says_empty(args[0], wanted)
        case method if method in _TYPED_EMPTY_EQUAL_METHODS:
            pair = _positional_assert_args(call, 2)
            return (
                pair is not None
                and (subject := _zero_len_or_empty_pair(*pair)) is not None
                and ast.dump(subject) == wanted
            )
        case "assertSequenceEqual":
            pair = _positional_assert_args(call, 2, optional=("msg", "seq_type"))
            return (
                pair is not None
                and (subject := _zero_len_or_empty_pair(*pair)) is not None
                and ast.dump(subject) == wanted
            )
        case _:
            return False


def _says_empty(condition: ast.expr, wanted: str) -> bool:
    match condition:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return ast.dump(operand) == wanted or (
                (subject := _len_argument(operand)) is not None and ast.dump(subject) == wanted
            )
        case ast.Compare(left=left, ops=[ast.Eq()], comparators=[right]):
            return (subject := _zero_len_or_empty_pair(left, right)) is not None and ast.dump(subject) == wanted
        case _:
            return False


def _self_assert_method(call: ast.Call, test: _Function) -> str | None:
    match call.func:
        case ast.Attribute(value=ast.Name(id="self"), attr=method) if _first_param(test) == "self":
            return method
        case _:
            return None


def _first_param(test: _Function) -> str | None:
    params = (*test.args.posonlyargs, *test.args.args)
    return params[0].arg if params else None


def _positional_assert_args(
    call: ast.Call,
    expected: int,
    *,
    optional: tuple[str, ...] = ("msg",),
) -> list[ast.expr] | None:
    extra_positional = len(call.args) - expected
    if (
        any(isinstance(arg, ast.Starred) for arg in call.args)
        or not 0 <= extra_positional <= len(optional)
        or any(keyword.arg not in optional[extra_positional:] for keyword in call.keywords)
    ):
        return None
    return call.args[:expected]


def _zero_len_or_empty_pair(left: ast.expr, right: ast.expr) -> ast.expr | None:
    for candidate, other in ((left, right), (right, left)):
        if (subject := _len_argument(candidate)) is not None and _int_constant(other) == 0:
            return subject
    for candidate, other in ((left, right), (right, left)):
        if _is_empty_literal(other) and not _is_literal_expression(candidate):
            return candidate
    return None


def _len_argument(expression: ast.expr) -> ast.expr | None:
    match expression:
        case ast.Call(func=ast.Name(id="len"), args=[argument], keywords=[]) if not isinstance(argument, ast.Starred):
            return argument
        case _:
            return None


def _int_constant(expression: ast.expr) -> int | None:
    match expression:
        case ast.Constant(value=int(value)) if not isinstance(value, bool):
            return value
        case _:
            return None


def _is_literal_expression(expression: ast.expr) -> bool:
    return isinstance(expression, ast.Constant | ast.List | ast.Tuple | ast.Dict | ast.Set) or _is_empty_literal(
        expression
    )


def _is_empty_literal(expression: ast.expr) -> bool:
    match expression:
        case (
            ast.List(elts=[])
            | ast.Tuple(elts=[])
            | ast.Dict(keys=[], values=[])
            | ast.Constant(value="" | b"")
            | ast.Call(func=ast.Name(id="set" | "frozenset"), args=[], keywords=[])
        ):
            return True
        case _:
            return False
