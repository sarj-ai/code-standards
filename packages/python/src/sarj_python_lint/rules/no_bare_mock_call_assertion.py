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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_WITH_ARGUMENTS: Final = {
    "assert_called": "assert_called_with",
    "assert_called_once": "assert_called_once_with",
    "assert_awaited": "assert_awaited_with",
    "assert_awaited_once": "assert_awaited_once_with",
}
_ARGUMENT_READS: Final = frozenset(
    {
        "assert_called_with",
        "assert_called_once_with",
        "assert_awaited_with",
        "assert_awaited_once_with",
        "assert_any_call",
        "assert_any_await",
        "assert_has_calls",
        "assert_has_awaits",
        "call_args",
        "call_args_list",
        "await_args",
        "await_args_list",
        "mock_calls",
    }
)
_PARENT_READS: Final = frozenset({"mock_calls", "method_calls"})
_PATH: Final = "tests/test_mailer.py"
_BARE: Final = """\
from unittest.mock import Mock

from app.mailer import welcome


def test_welcome_sends_one_mail() -> None:
    send = Mock(spec_set=["__call__"])
    welcome("sara@example.com", send=send)
    send.assert_called_once()
"""
_WITH: Final = _BARE.replace("assert_called_once()", 'assert_called_once_with("sara@example.com", subject="Welcome")')
_CALL_ARGS: Final = _BARE + '    assert send.call_args.kwargs["subject"] == "Welcome"\n'


@final
class NoBareMockCallAssertion(Rule):
    id = "no-bare-mock-call-assertion"
    code = "SARJ811"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Assert the arguments of a mocked call, not only that the call happened.",
        rationale=(
            "`mock.assert_called_once()` passes whatever the code under test passed to the mock, so a call with the "
            "wrong recipient, id or payload goes unnoticed. The call's arguments are the behaviour the test observes. "
            "For a callee without parameters the `_with()` form still fails on an unexpected argument."
        ),
        remediation=(
            "Use `assert_called_once_with(...)` or `assert_awaited_once_with(...)` with the expected arguments "
            "(empty parentheses for a call without arguments), or compare `call_args` / `await_args` in the same test."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports argument-free `assert_called()`, `assert_called_once()`, `assert_awaited()` and "
                "`assert_awaited_once()` statements in test paths. The receiver is not proven to be a "
                "`unittest.mock` object; these method names are treated as its interface, except in a module that "
                "implements a function with one of these names (a hand-written recorder; a stub that only passes, raises or holds `...` does not count). The callee's signature is not "
                "read, so a call that takes no arguments is reported too. Statements under `raises(AssertionError)` or `assertRaises(AssertionError)` and "
                "assertions inside a lambda are not reported."
            ),
            (
                "Stays silent when the same function reads the arguments of the same receiver expression through an "
                "`assert_*_with`, `assert_any_*`, `assert_has_*` call or `call_args`, `call_args_list`, `await_args`, "
                "`await_args_list` or `mock_calls`, or reads `mock_calls` / `method_calls` of a parent "
                "of the receiver. A check made through an alias of the mock, in a helper or in another function is "
                "not followed, a read before `reset_mock()` still counts, a nested function's parameter of the same "
                "name is not told apart, and `call_count` comparisons are not reported."
            ),
        ),
        examples={
            "bare-assertion": RuleExample(
                title="Only the call count is checked",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BARE},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "asserted-arguments": RuleExample(
                title="The expected arguments are asserted",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _WITH},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "arguments-read-in-the-same-test": RuleExample(
                title="The recorded call is compared in the same test",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _CALL_ARGS},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or not _may_hold_mock_assertions(context) or _implements_a_recorder(context):
            return []
        checked: dict[_Function, frozenset[str]] = {}
        diagnostics: list[Diagnostic] = []
        for statement in context.nodes(ast.Expr):
            match statement.value:
                case ast.Call(func=ast.Attribute(value=receiver, attr=attr), args=[], keywords=[]) if (
                    attr in _WITH_ARGUMENTS
                ):
                    pass
                case _:
                    continue
            if (function := _outermost_function(statement, context)) is None or _expects_failure(statement, context):
                continue
            if function not in checked:
                checked[function] = _receivers_with_argument_reads(function)
            if ast.dump(receiver) in checked[function] or _parent_calls_read(receiver, function):
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    message=(
                        f"`{attr}()` passes for any arguments of the call; assert them with "
                        f"`{_WITH_ARGUMENTS[attr]}(...)` or compare the recorded call in this test"
                    ),
                    severity=Severity.WARNING,
                )
            )
        return diagnostics


def _may_hold_mock_assertions(context: PythonFileContext) -> bool:
    return (
        ("assert_called" in context.symbol_source or "assert_awaited" in context.symbol_source)
        and is_test_path(context.path)
        and not context.generated
    )


def _implements_a_recorder(context: PythonFileContext) -> bool:
    return any(
        function.name in _WITH_ARGUMENTS and not _is_stub(function)
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
    )


def _is_stub(function: _Function) -> bool:
    return all(
        isinstance(statement, ast.Pass | ast.Raise)
        or (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
        for statement in function.body
    )


def _outermost_function(node: ast.AST, context: PythonFileContext) -> _Function | None:
    outermost: _Function | None = None
    current = context.parents.get(node)
    while current is not None:
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            outermost = current
        current = context.parents.get(current)
    return outermost


def _receivers_with_argument_reads(function: _Function) -> frozenset[str]:
    return frozenset(
        ast.dump(node.value)
        for node in walk_ast(function)
        if isinstance(node, ast.Attribute) and node.attr in _ARGUMENT_READS and isinstance(node.ctx, ast.Load)
    )


def _parent_calls_read(receiver: ast.expr, function: _Function) -> bool:
    parents: set[str] = set()
    current = receiver
    while isinstance(current, ast.Attribute):
        current = current.value
        parents.add(ast.dump(current))
    return any(
        isinstance(node, ast.Attribute)
        and node.attr in _PARENT_READS
        and isinstance(node.ctx, ast.Load)
        and ast.dump(node.value) in parents
        for node in walk_ast(function)
    )


def _expects_failure(statement: ast.Expr, context: PythonFileContext) -> bool:
    current = context.parents.get(statement)
    while current is not None:
        if isinstance(current, ast.With | ast.AsyncWith) and any(
            _expects_assertion_error(item.context_expr) for item in current.items
        ):
            return True
        current = context.parents.get(current)
    return False


def _expects_assertion_error(expression: ast.expr) -> bool:
    match expression:
        case ast.Call(func=ast.Attribute(attr=name) | ast.Name(id=name), args=[ast.Name(id="AssertionError"), *_]):
            return name in {"raises", "assertRaises"}
        case _:
            return False
