import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_names import root_name, terminal_name
from sarj_python_lint.rules._binding_inventory import binding_names, mutated_namespace
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding, in_annotation_slot


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_WITH_ARGUMENTS: Final = {
    "assert_called": "assert_called_with",
    "assert_called_once": "assert_called_once_with",
    "assert_awaited": "assert_awaited_with",
    "assert_awaited_once": "assert_awaited_once_with",
}
_CALL_MOCKS: Final = frozenset({"unittest.mock.Mock", "unittest.mock.MagicMock"})
_CONFIGURATION: Final = frozenset(
    {"attach_mock", "configure_mock", "setattr", "patch", "object", "multiple", "dict", "setitem"}
)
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
_PATCH_CHECKS: Final = (
    _ARGUMENT_READS
    | _PARENT_READS
    | {"side_effect", "configure_mock", "attach_mock", "wraps"}
    | {"_mock_call_args", "_mock_call_args_list", "_mock_mock_calls", "_mock_side_effect", "_mock_wraps"}
    | {"_mock_await_args", "_mock_await_args_list"}
)
_PATCH_FACTORIES: Final = frozenset({"patch", "object", "AsyncMock", "MagicMock"})
_PATCH_NAMES: Final = _PATCH_CHECKS | _PATCH_FACTORIES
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


class _Assertion(NamedTuple):
    statement: ast.Expr | ast.Assert
    receiver: ast.expr
    check: str
    replacement: str


@final
class NoBareMockCallAssertion(Rule):
    id = "no-bare-mock-call-assertion"
    code = "SARJ811"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Assert the arguments of a mocked call, not only that the call happened.",
        rationale=(
            "`mock.assert_called_once()` passes whatever the code under test passed to the mock, so a call with the "
            "wrong recipient, id or payload goes unnoticed. The call's arguments are the behaviour the test observes. "
            "For a callee without parameters the `_with()` form still fails on an unexpected argument."
        ),
        remediation=(
            "Use `assert_called_once_with(...)` or `assert_awaited_once_with(...)` with the expected arguments "
            "(empty parentheses for a call without arguments), or compare `call_args` / `await_args` in the same test. "
            "For `assert mock.called`, use `assert_any_call(...)` to check an expected call anywhere in the history."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports argument-free `assert_called()`, `assert_called_once()`, `assert_awaited()` and "
                "`assert_awaited_once()` statements in test paths. The receiver is not proven to be a "
                "`unittest.mock` object; these method names are treated as its interface, except in a module that "
                "implements a function with one of these names (a hand-written recorder; a stub that only passes, raises or holds `...` does not count). The callee's signature is not "
                "read, so a call that takes no arguments is reported too. Statements expecting an `AssertionError` "
                "with `raises`, `assertRaises` or `assertRaisesRegex` and "
                "assertions inside a lambda are not reported."
            ),
            (
                "Stays silent when the same function reads the arguments of the same receiver expression through an "
                "`assert_*_with`, `assert_any_*`, `assert_has_*` call or `call_args`, `call_args_list`, `await_args`, "
                "`await_args_list` or `mock_calls`, or reads `mock_calls` / `method_calls` of a parent "
                "of the receiver. A check made through an alias of the mock, in a helper or in another function is "
                "not followed, a read before `reset_mock()` still counts, a nested function's parameter of the same "
                "name is not told apart."
            ),
            (
                "Also reports plain assertions comparing `call_count` on a local `unittest.mock.Mock` or "
                "`MagicMock`, or `await_count` on a local `AsyncMock`, to the integer literal 1 in either order. "
                "Requires one direct constructor assignment and one use as an argument to a simple call before "
                "the count. Skips reads of any listed argument or history attribute in the function, even on "
                "another receiver, and in a directly named local helper. Skips direct aliases, attachments, "
                "patches, side effects, wrappers and ambiguous configurations. Does not follow imported helpers, "
                "further calls or dynamic replacements."
            ),
            (
                "Also reports `assert handle.called` inside or after a single-manager `with unittest.mock.patch(...)` "
                "or `patch.object(...)` directly in the function body. Requires a literal target name, no options "
                "and no other uses of the handle. Skips decorated functions and classes, and conservatively skips "
                "a module with any argument/history access, callback setup or apparent patch factory replacement, "
                "even in an unrelated helper. Does not follow imported helpers or dynamic changes."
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
        for statement, receiver, check, replacement in _assertions(context):
            if (function := _outermost_function(statement, context)) is None or _expects_failure(statement, context):
                continue
            if isinstance(statement, ast.Expr):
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
                        f"`{check}` passes for any arguments of the call; assert them with "
                        f"`{replacement}(...)` or compare the recorded call in this test"
                    ),
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _may_hold_mock_assertions(context: PythonFileContext) -> bool:
    source = context.symbol_source
    return (
        ("assert_called" in source or "assert_awaited" in source or _may_hold_plain_assertions(source))
        and is_test_path(context.path)
        and not context.generated
    )


def _may_hold_plain_assertions(source: str) -> bool:
    return "unittest" in source and (
        ("Mock" in source and ("call_count" in source or "await_count" in source))
        or ("patch" in source and "called" in source)
    )


def _assertions(context: PythonFileContext) -> Iterator[_Assertion]:
    for statement in context.nodes(ast.Expr):
        match statement.value:
            case ast.Call(func=ast.Attribute(value=receiver, attr=attr), args=[], keywords=[]) if (
                attr in _WITH_ARGUMENTS
            ):
                yield _Assertion(statement, receiver, f"{attr}()", _WITH_ARGUMENTS[attr])
            case _:
                pass
    if _may_hold_plain_assertions(context.symbol_source):
        for assertion in context.nodes(ast.Assert):
            if (check := _plain_assertion(assertion, context)) is not None:
                yield check


def _plain_assertion(statement: ast.Assert, context: PythonFileContext) -> _Assertion | None:
    match statement.test:
        case ast.Attribute(value=ast.Name() as receiver, attr="called"):
            if _plain_patch_handle(statement, receiver, context):
                return _Assertion(statement, receiver, "called", "assert_any_call")
            return None
        case _:
            return _count_assertion(statement, context)


def _plain_patch_handle(statement: ast.Assert, receiver: ast.Name, context: PythonFileContext) -> bool:
    if (function := _outermost_function(statement, context)) is None:
        return False
    owner = context.parents.get(function)
    if function.decorator_list or (isinstance(owner, ast.ClassDef) and owner.decorator_list):
        return False
    for block in function.body:
        if not isinstance(block, ast.With) or len(block.items) != 1 or block.lineno >= statement.lineno:
            continue
        [item] = block.items
        if not isinstance(item.optional_vars, ast.Name) or item.optional_vars.id != receiver.id:
            continue
        return (
            (statement in function.body or statement in block.body)
            and _plain_patch(item.context_expr, context)
            and _only_handle_read(function, receiver, item.optional_vars)
            and not _ambiguous_patch_module(context)
        )
    return False


def _plain_patch(expression: ast.expr, context: PythonFileContext) -> bool:
    match expression:
        case ast.Call(func=func, args=[ast.Constant(value=str() as path)], keywords=[]):
            return "." in path and _factory_name(func, context) == "unittest.mock.patch"
        case ast.Call(func=func, args=[ast.Name() | ast.Attribute(), ast.Constant(value=str())], keywords=[]):
            return _factory_name(func, context) == "unittest.mock.patch.object"
        case _:
            return False


def _only_handle_read(function: _Function, receiver: ast.Name, binding: ast.Name) -> bool:
    return not any(
        receiver.id in binding_names(node) or (isinstance(node, ast.Name) and node.id == receiver.id)
        for node in walk_ast(function)
        if node is not binding and node is not receiver
    )


def _ambiguous_patch_module(context: PythonFileContext) -> bool:
    for node in context.nodes(ast.Attribute, ast.Constant, ast.keyword, ast.MatchClass):
        match node:
            case ast.Attribute(attr=name, ctx=ast.Store() | ast.Del()) if name in _PATCH_FACTORIES:
                return True
            case ast.Attribute(attr=name) if name in _PATCH_CHECKS:
                return True
            case ast.MatchClass(kwd_attrs=names) if not _PATCH_CHECKS.isdisjoint(names):
                return True
            case ast.keyword(arg=str() as name) if name in _PATCH_NAMES:
                return True
            case ast.Constant(value="unittest.mock"):
                return True
            case ast.Constant(value=str() as value) if not _PATCH_NAMES.isdisjoint(value.split(".")):
                return True
            case _:
                pass
    return False


def _count_assertion(statement: ast.Assert, context: PythonFileContext) -> _Assertion | None:
    match statement.test:
        case ast.Compare(left=left, ops=[ast.Eq()], comparators=[right]):
            count, literal = (right, left) if isinstance(left, ast.Constant) else (left, right)
        case _:
            return None
    if (
        not (isinstance(literal, ast.Constant) and type(literal.value) is int and literal.value == 1)
        or not isinstance(count, ast.Attribute)
        or count.attr not in {"call_count", "await_count"}
    ):
        return None
    receiver = count.value
    if not isinstance(receiver, ast.Name) or (constructor := _local_mock_candidate(receiver, context)) is None:
        return None
    factory = _factory_name(constructor.func, context)
    if count.attr == "call_count" and factory in _CALL_MOCKS:
        return _Assertion(statement, receiver, "call_count == 1", "assert_called_once_with")
    if count.attr == "await_count" and factory == "unittest.mock.AsyncMock":
        return _Assertion(statement, receiver, "await_count == 1", "assert_awaited_once_with")
    return None


def _local_mock_candidate(receiver: ast.Name, context: PythonFileContext) -> ast.Call | None:
    if (function := _outermost_function(receiver, context)) is None:
        return None
    for statement in function.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as call)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as call)
            ) if name == receiver.id and statement.lineno < receiver.lineno:
                if (
                    _plain_constructor(call)
                    and _mock_spelling(call.func, context)
                    and _single_use(function, receiver, context)
                ):
                    return call
                return None
            case _:
                pass
    return None


def _single_use(function: _Function, receiver: ast.Name, context: PythonFileContext) -> bool:
    bindings = 0
    use: ast.Name | None = None
    for node in walk_ast(function):
        if receiver.id in binding_names(node):
            bindings += 1
        if (
            not (isinstance(node, ast.Name) and node.id == receiver.id and isinstance(node.ctx, ast.Load))
            or node is receiver
        ):
            continue
        if use is not None or node.lineno >= receiver.lineno:
            return False
        use = node
    return bindings == 1 and use is not None and not _indirect_check(use, context) and not _reads_arguments(function)


def _factory_name(func: ast.expr, context: PythonFileContext) -> str | None:
    root = root_name(func)
    if root is None or root in context.imports.shadowed_names or context.has_wildcard_import:
        return None
    imports = [alias for alias in context.nodes(ast.alias) if root in binding_names(alias)]
    if len(imports) != 1:
        return None
    [binding] = imports
    statement = context.parents.get(binding)
    if not isinstance(statement, ast.Import | ast.ImportFrom) or (
        context.parents.get(statement) is not context.tree
        and context.parents.get(statement) is not _outermost_function(func, context)
    ):
        return None
    name = import_name_for_binding(func, binding, statement)
    if (
        not name
        or any(
            node.value == name and isinstance(context.parents.get(node), ast.Call)
            for node in context.nodes(ast.Constant)
        )
        or _unstable_import(root, context)
    ):
        return None
    return name


def _unstable_import(root: str, context: PythonFileContext) -> bool:
    nodes = context.nodes(ast.Name, ast.Attribute, ast.Import, ast.ImportFrom)
    if dynamic_namespace_access(nodes, context.imports, context.parents):
        return True
    for node in nodes:
        match node:
            case ast.Attribute() if mutated_namespace(node) == root:
                return True
            case ast.Name(id=name) if name == root:
                parent = context.parents.get(node)
                if not (
                    isinstance(parent, ast.Attribute)
                    or (isinstance(parent, ast.Call) and parent.func is node)
                    or in_annotation_slot(node, context.parents)
                ):
                    return True
            case _:
                pass
    return False


def _mock_spelling(func: ast.expr, context: PythonFileContext) -> bool:
    factories = {"Mock", "MagicMock", "AsyncMock"}
    if isinstance(func, ast.Attribute):
        return func.attr in factories
    return isinstance(func, ast.Name) and (
        func.id in factories
        or any(
            alias.asname == func.id and alias.name in factories
            for node in context.nodes(ast.ImportFrom)
            if node.module == "unittest.mock"
            for alias in node.names
        )
    )


def _plain_constructor(call: ast.Call) -> bool:
    return (
        len(call.args) <= 1
        and not any(isinstance(arg, ast.Starred) for arg in call.args)
        and all(keyword.arg in {"spec", "spec_set", "return_value", "name", "unsafe"} for keyword in call.keywords)
    )


def _indirect_check(read: ast.Name, context: PythonFileContext) -> bool:
    parent = context.parents.get(read)
    if isinstance(parent, ast.keyword):
        parent = context.parents.get(parent)
    if not isinstance(parent, ast.Call) or parent.func is read:
        return True
    target = terminal_name(parent.func)
    if (
        not target
        or target in _CONFIGURATION
        or root_name(parent.func) is None
        or any(alias.name in _CONFIGURATION and target in binding_names(alias) for alias in context.nodes(ast.alias))
    ):
        return True
    return any(
        function.name == target and (_reads_arguments(function) or _configures_callback(function))
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
    )


def _configures_callback(function: _Function) -> bool:
    return any(
        (isinstance(node, ast.Attribute) and node.attr in {"side_effect", "configure_mock"})
        or (isinstance(node, ast.Constant) and node.value == "side_effect")
        for node in walk_ast(function)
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


def _reads_arguments(function: _Function) -> bool:
    return any(
        isinstance(node, ast.Attribute)
        and (node.attr in _ARGUMENT_READS or node.attr == "method_calls")
        and isinstance(node.ctx, ast.Load)
        for node in walk_ast(function)
    )


def _parent_calls_read(receiver: ast.expr, function: _Function) -> bool:
    parents: set[str] = set()
    current = receiver
    while isinstance(current, ast.Attribute):
        current = current.value
        parents.add(ast.dump(current))
    return bool(parents) and any(
        isinstance(node, ast.Attribute)
        and node.attr in _PARENT_READS
        and isinstance(node.ctx, ast.Load)
        and ast.dump(node.value) in parents
        for node in walk_ast(function)
    )


def _expects_failure(statement: ast.Expr | ast.Assert, context: PythonFileContext) -> bool:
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
            return name in {"raises", "assertRaises", "assertRaisesRegex"}
        case _:
            return False
