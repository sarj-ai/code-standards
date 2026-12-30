import ast
from dataclasses import dataclass
from types import MappingProxyType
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
from sarj_python_lint.rules._api_contract import call_argument
from sarj_python_lint.rules._ast_index import children, walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_values, dotted_name, unqualified_name
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Assertion = ast.Assert | ast.Expr

_EQUALITY_OPERANDS: Final = MappingProxyType(
    {
        "assertEqual": ("first", "second"),
        "assertListEqual": ("list1", "list2"),
        "assertDictEqual": ("d1", "d2"),
        "assertTupleEqual": ("tuple1", "tuple2"),
        "assertSetEqual": ("set1", "set2"),
        "assertCountEqual": ("first", "second"),
        "assertSequenceEqual": ("seq1", "seq2"),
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


@dataclass(frozen=True, slots=True)
class _CollectedTest:
    function: _Function
    has_self: bool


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
                "(and mirrored), and `self.assertTrue(...)` with those same length conditions. The assertion operands "
                "must be positional, though `msg` can be a keyword. These calls must be in a non-static test method "
                "with first parameter `self`. Classes must have a direct base ending in `TestCase` or "
                "a `Test*` name without a custom `__init__` or `__new__`. Classes nested in direct `*TestCase` "
                "subclasses are skipped, along with fixtures, properties and their same-name accessors, "
                "`__test__ = False` opt-outs and nested functions. Conditions joined with `and` / `or`, "
                "chained comparisons, larger lower bounds such as `len(x) > 1`, comparisons with empty literals "
                "(`assert x != []`, `self.assertNotEqual(x, [])`) and plain truthiness (`assert x`, `self.assertTrue(x)`) "
                "are not reported. The rule matches names without resolving import aliases, indirect inheritance, shadowed "
                "`len` or custom assertion methods."
            ),
            (
                "Stays silent when the same expression is read on a later line of the test function, which covers a "
                "non-empty guard in front of `all(...)`, a loop or an index. The rule can still flag a useful lower "
                "bound on an expression such as `len(found & expected) > 0`, or a guard after an element check. "
                "For `self.assert*`, a direct assignment `alias = guarded_name` before the guard and a read of `alias` "
                "after it also count. The rule does not follow reverse assignments, names sharing a source, lookup "
                "aliases, alias chains or assignments inside control flow. Even a second weak assertion silences the "
                "first. Stays silent too "
                "when an assertion anywhere in the test function says the same expression is empty (`assert not x`, "
                "`assert not len(x)`, `assert len(x) == 0`, `assert x == <empty>`, `self.assertFalse(x)`, "
                "`self.assertFalse(len(x))`, `self.assertEqual` / `self.assertListEqual` / `self.assertDictEqual` / "
                "`self.assertTupleEqual` / `self.assertSetEqual` / `self.assertSequenceEqual` / `self.assertCountEqual` "
                "against `0` or an empty literal, or `self.assertTrue(...)` of an empty check). These empty checks can "
                "use keyword operands. The size after a change can depend on timing. A before / after test whose result "
                "is fully known stays silent as well. Expressions containing a call are never matched across statements for "
                "plain `assert`. For `self.assert*` only, a name or attribute chain ending in `.get(<constant>)` is "
                "treated as a repeatable lookup, even if the method might return different values. Dynamic keys, "
                "defaults and chained calls do not qualify. A test function or "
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
                    f"`{ast.unparse(statement.test if isinstance(statement, ast.Assert) else statement.value)}` "
                    "passes for any contents; assert the exact contents or the exact length"
                ),
                severity=Severity.ERROR,
            )
            for test in _collected_tests(context.tree)
            for statement in _own_assertions(test.function)
            if (subject := _nonempty_assertion(statement, has_self=test.has_self)) is not None
            and not _explained(subject, statement, test)
        ]


def _collected_tests(
    scope: ast.Module | ast.ClassDef, overrides: Mapping[str, bool] | None = None
) -> Iterator[_CollectedTest]:
    enabled = _test_flags(scope, overrides)
    if not enabled.get("__test__", True):
        return
    for statement in scope.body:
        if (
            not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            or not enabled.get(f"{statement.name}.__test__", True)
            or _runs_for_many_inputs(statement)
        ):
            continue
        if isinstance(statement, ast.ClassDef):
            if _is_test_class(statement) and not _has_testcase_base(scope):
                yield from _collected_tests(statement, _class_overrides(enabled, statement.name))
        elif statement.name.startswith("test") and not _is_non_test_function(statement):
            yield _CollectedTest(function=statement, has_self=_has_self(scope, statement))


def _test_flags(scope: ast.Module | ast.ClassDef, overrides: Mapping[str, bool] | None) -> dict[str, bool]:
    enabled = {
        name: not isinstance(value, ast.Constant) or bool(value.value)
        for target, value in assigned_values(scope.body)
        if unqualified_name(target) == "__test__" and (name := dotted_name(target)) is not None
    }
    if overrides:
        enabled.update(overrides)
    return enabled


def _class_overrides(enabled: Mapping[str, bool], class_name: str) -> dict[str, bool]:
    prefix = f"{class_name}."
    return {name.removeprefix(prefix): flag for name, flag in enabled.items() if name.startswith(prefix)}


def _has_self(scope: ast.Module | ast.ClassDef, test: _Function) -> bool:
    return (
        isinstance(scope, ast.ClassDef)
        and _first_param(test) == "self"
        and not any(unqualified_name(decorator) == "staticmethod" for decorator in test.decorator_list)
    )


def _is_non_test_function(node: _Function) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        match target:
            case (
                ast.Name(id="fixture" | "property" | "cached_property")
                | ast.Attribute(attr="fixture" | "cached_property")
                | ast.Attribute(value=ast.Name(id="builtins"), attr="property")
            ):
                return True
            case ast.Attribute(value=ast.Name(id=name), attr="getter" | "setter" | "deleter") if name == node.name:
                return True
            case _:
                pass
    return False


def _has_testcase_base(node: ast.Module | ast.ClassDef) -> bool:
    return isinstance(node, ast.ClassDef) and any(unqualified_name(base).endswith("TestCase") for base in node.bases)


def _is_test_class(node: ast.ClassDef) -> bool:
    if _has_testcase_base(node):
        return True
    return node.name.startswith("Test") and not any(
        isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) and child.name in {"__init__", "__new__"}
        for child in node.body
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


def _nonempty_assertion(statement: _Assertion, *, has_self: bool) -> ast.expr | None:
    if isinstance(statement, ast.Assert):
        return _nonempty_subject(statement.test)
    if has_self and isinstance(statement.value, ast.Call):
        return _nonempty_unittest_subject(statement.value)
    return None


def _nonempty_unittest_subject(call: ast.Call) -> ast.expr | None:
    method = _self_assert_method(call)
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
            return _zero_len_pair(left, right)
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


def _explained(subject: ast.expr, statement: _Assertion, test: _CollectedTest) -> bool:
    if not _matchable_subject(subject, statement):
        return False
    wanted = ast.dump(subject)
    end = statement.end_lineno or statement.lineno
    aliases = _guard_aliases(subject, statement, test.function)
    return any(
        (isinstance(node, type(subject)) and node.lineno > end and ast.dump(node) == wanted)
        or (isinstance(node, ast.Name) and node.id in aliases and isinstance(node.ctx, ast.Load) and node.lineno > end)
        or (isinstance(node, ast.Assert) and _says_empty(node.test, wanted))
        or (
            test.has_self
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and _says_empty_unittest(node.value, wanted)
        )
        for node in walk_ast(test.function)
    )


def _guard_aliases(subject: ast.expr, statement: _Assertion, test: _Function) -> set[str]:
    aliases: set[str] = set()
    if not isinstance(subject, ast.Name) or isinstance(statement, ast.Assert):
        return aliases
    for target, value in assigned_values(test.body):
        if target.lineno >= statement.lineno:
            break
        if not isinstance(target, ast.Name):
            continue
        if target.id == subject.id:
            aliases.clear()
        elif isinstance(value, ast.Name) and value.id == subject.id:
            aliases.add(target.id)
        else:
            aliases.discard(target.id)
    return aliases


def _matchable_subject(subject: ast.expr, statement: _Assertion) -> bool:
    if not any(isinstance(node, ast.Call) for node in walk_ast(subject)):
        return True
    if isinstance(statement, ast.Assert):
        return False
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


def _says_empty_unittest(call: ast.Call, wanted: str) -> bool:
    method = _self_assert_method(call)
    if method == "assertFalse":
        operand = call_argument(call, 0, "expr")
        return operand is not None and (
            ast.dump(operand) == wanted
            or ((subject := _len_argument(operand)) is not None and ast.dump(subject) == wanted)
        )
    if method == "assertTrue":
        operand = call_argument(call, 0, "expr")
        return operand is not None and _says_empty(operand, wanted)
    if method is None or (names := _EQUALITY_OPERANDS.get(method)) is None:
        return False
    left = call_argument(call, 0, names[0])
    right = call_argument(call, 1, names[1])
    return (
        left is not None
        and right is not None
        and (subject := _zero_len_or_empty_pair(left, right)) is not None
        and ast.dump(subject) == wanted
    )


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


def _self_assert_method(call: ast.Call) -> str | None:
    match call.func:
        case ast.Attribute(value=ast.Name(id="self"), attr=method):
            return method
        case _:
            return None


def _first_param(test: _Function) -> str | None:
    params = (*test.args.posonlyargs, *test.args.args)
    return params[0].arg if params else None


def _positional_assert_args(call: ast.Call, expected: int) -> list[ast.expr] | None:
    extra_positional = len(call.args) - expected
    if (
        any(isinstance(arg, ast.Starred) for arg in call.args)
        or extra_positional not in {0, 1}
        or any(extra_positional != 0 or keyword.arg != "msg" for keyword in call.keywords)
    ):
        return None
    return call.args[:expected]


def _zero_len_pair(left: ast.expr, right: ast.expr) -> ast.expr | None:
    for candidate, other in ((left, right), (right, left)):
        if (subject := _len_argument(candidate)) is not None and _int_constant(other) == 0:
            return subject
    return None


def _zero_len_or_empty_pair(left: ast.expr, right: ast.expr) -> ast.expr | None:
    if (subject := _zero_len_pair(left, right)) is not None:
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
