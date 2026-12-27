from __future__ import annotations

import ast
from enum import Enum, auto
from itertools import chain
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules._resource_provenance import builtin_namespace_untouched


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_CALL_ASSERTIONS: Final = frozenset(
    {"assert_called", "assert_called_once", "assert_called_with", "assert_called_once_with"}
)
_AWAIT_ASSERTIONS: Final = frozenset(
    {
        "assert_awaited",
        "assert_awaited_once",
        "assert_awaited_with",
        "assert_awaited_once_with",
        "assert_any_await",
        "assert_has_awaits",
    }
)
_AWAIT_STATE: Final = frozenset({"await_count", "await_args", "await_args_list"})
_CALL_STATE: Final = frozenset({"called", "call_count"})
_CONSTRUCTOR_KEYWORDS: Final = frozenset({"return_value", "side_effect", "name", "wraps", "unsafe", "spec", "spec_set"})
_MUTATORS: Final = frozenset({"reset_mock", "configure_mock", "attach_mock", "mock_add_spec"})
_IMMEDIATE_CHILD_PARTS: Final = 2
_MOCK_ATTRIBUTES: Final = (
    _MUTATORS
    | _AWAIT_STATE
    | frozenset(
        {
            "return_value",
            "side_effect",
            "called",
            "call_count",
            "call_args",
            "call_args_list",
            "mock_calls",
            "method_calls",
        }
    )
)
type _TestFunction = ast.FunctionDef | ast.AsyncFunctionDef
type _Reference = tuple[str, ...]


class _Evidence(Enum):
    POSITIVE = auto()
    INSUFFICIENT = auto()
    UNRESOLVED = auto()


@final
class AsyncMockCallWithoutAwaitAssertion(Rule):
    id = "async-mock-call-without-await-assertion"
    code = "SARJ456"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Pair positive AsyncMock call assertions with evidence that the mock was awaited.",
        rationale=(
            "Calling an AsyncMock records a call before its coroutine is awaited. A positive call assertion can "
            "therefore pass when production code silently drops the coroutine. Await assertions cover that gap, "
            "while call assertions still detect extra calls whose coroutines were never awaited."
        ),
        remediation=(
            "Keep the call assertion and add an appropriate assert_awaited assertion. For a test that deliberately "
            "checks scheduling before execution, use an exact SARJ456 suppression explaining that contract."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Autofix only adds a matching assert_awaited_once[_with] after the original call assertion in an argument-free, undecorated module async test whose exact body creates a fresh unconfigured canonical AsyncMock, awaits it once, and asserts its single call. With-arguments forms require identical primitive literals. Ambiguous imports, mocks, metadata/frame capabilities, fixtures, helpers, configuration, comments, and other statements remain for review; existing call assertions are retained.",
            "Direct statements and statements in if/elif/else branches in collected test functions and methods are inspected; fixtures, helpers, other nested blocks, and generated files are excluded.",
            "Requires a fresh local unittest.mock.AsyncMock constructor with unshadowed imports; aliases, reassignment, reset, and ambiguous configuration are excluded.",
            "Visible provider replacement, escape or unresolved lexical ownership retains WARNING; only the closed canonical AsyncMock provider proof blocks.",
            "Only the mock itself and unchanged immediate children of unspecced, unwrapped mocks are inferred; spec children, return values, and deeper chains are excluded.",
            "Positive call evidence includes direct assertion methods and literal numeric or boolean call-state checks.",
            "Direct equality assertions on the constructed mock's call_args.args or a subscript of it also count. These checks skip mocks with a nested await assertion or await state read outside an assert condition, where the test may verify execution indirectly.",
            "Await evidence excludes provably vacuous checks, including non-None count/list state, zero or nonnegative numeric bounds, and empty expected await sequences; unresolved expectations are accepted without inferring their values.",
            "Length comparisons over await_args_list use count semantics only for an unshadowed builtin len without visible builtin namespace access; custom length functions remain unresolved.",
            "Conjunctions need one accepted await branch; disjunctions need accepted evidence for the same mock in every branch. Argument equality and assertion strength are not compared.",
            "Compound negation and custom expression semantics remain unresolved; no variable values or fixture graphs are inferred.",
            "Custom assertion helpers and intentional scheduling contracts may require a reasoned local suppression.",
        ),
        examples={
            "vacuous-await-length": RuleExample(
                scenario="await-length-evidence",
                title="An empty await history still has nonnegative length",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    await deliver(send)\n    send.assert_called_once()\n    assert len(send.await_args_list) >= 0\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=1,
                public=True,
            ),
            "positive-await-length": RuleExample(
                scenario="await-length-evidence",
                title="A positive await-history length distinguishes a dropped coroutine",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    await deliver(send)\n    send.assert_called_once()\n    assert len(send.await_args_list) == 1\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=0,
                public=True,
            ),
            "spaced-positive-called-state": RuleExample(
                scenario="called-attribute-spacing",
                title="A spaced positive call state still needs await evidence",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    pending = send()\n    pending.close()\n    assert send. called\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=1,
                public=True,
            ),
            "spaced-called-with-await-evidence": RuleExample(
                scenario="called-attribute-spacing",
                title="Await evidence covers the same spaced call state",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    await send()\n    assert send. called\n    send.assert_awaited_once()\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=0,
                public=True,
            ),
            "call-only-async-mock": RuleExample(
                title="A call assertion does not prove awaiting",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\n\nasync def test_delivery():\n    send = AsyncMock()\n    await deliver(send)\n    send.assert_called_once_with('item')\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=1,
                public=True,
            ),
            "call-and-await-async-mock": RuleExample(
                title="Call and await assertions protect different contracts",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\n\nasync def test_delivery():\n    send = AsyncMock()\n    await deliver(send)\n    send.assert_called_once_with('item')\n    send.assert_awaited_once_with('item')\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=0,
                public=True,
            ),
            "vacuous-await-count": RuleExample(
                scenario="await-expectation-boundaries",
                title="A nonnegative await count does not prove execution",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\n\nasync def test_delivery():\n    send = AsyncMock()\n    await deliver(send)\n    assert send.call_count == 1\n    assert send.await_count >= 0\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=1,
                public=True,
            ),
            "dynamic-expected-awaits": RuleExample(
                scenario="await-expectation-boundaries",
                title="Unresolved await expectations retain their acceptance",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\n\nasync def test_delivery(expected):\n    send = AsyncMock()\n    await deliver(send)\n    send.assert_called_once()\n    send.assert_has_awaits(expected)\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix": RuleExample(
                title="An exact awaited call retains both call and await evidence",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    await send()\n    send.assert_called_once()\n"
                },
                fixed_files={
                    "tests/test_delivery.py": "from unittest.mock import AsyncMock\nasync def test_delivery():\n    send = AsyncMock()\n    await send()\n    send.assert_called_once()\n    send.assert_awaited_once()\n"
                },
                focus_path="tests/test_delivery.py",
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        signals = context.symbol_source
        if (
            path.suffix != ".py"
            or "AsyncMock" not in signals
            or not any(token in signals for token in ("called", "call_count", "call_args"))
            or not (path.stem.startswith("test_") or path.stem.endswith("_test"))
            or context.generated
        ):
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.module_imports
        builtin_len = builtin_namespace_untouched(context)
        writes = {
            _reference(node) for node in context.nodes(ast.Attribute) if isinstance(node.ctx, (ast.Store, ast.Del))
        }
        return [
            finding
            for test in collected_tests(tree.body)
            if not _is_pytest_fixture(test, imports)
            for finding in _test_diagnostics(test, context, imports, writes, self.code, builtin_len=builtin_len)
        ]


def _test_diagnostics(
    test: _TestFunction,
    context: PythonFileContext,
    imports: ImportIndex,
    writes: set[_Reference],
    code: str,
    *,
    builtin_len: bool,
) -> list[Diagnostic]:
    calls = tuple(_uncovered_calls(_test_imports(imports, test), test, writes, builtin_len=builtin_len))
    if not calls:
        return []
    severity = Severity.ERROR if _mock_provider_proven(test, context) else Severity.WARNING
    message = "AsyncMock call assertions do not prove awaiting; keep this assertion and add an await assertion"
    if severity is Severity.WARNING:
        message = (
            "Verify the mock provider is asynchronous before adding an await assertion; "
            "keep the call assertion and preserve intentional scheduling or synchronous replacement contracts."
        )
    return [
        Diagnostic(
            path=context.path,
            line=call.lineno,
            col=call.col_offset + 1,
            code=code,
            severity=severity,
            message=message,
        )
        for call in calls
        if not context.suppressions.is_suppressed(call.lineno, code)
    ]


def _mock_provider_proven(test: _TestFunction, context: PythonFileContext) -> bool:
    provenance = context.static_resource_provenance
    constructors = [
        node
        for node in walk_ast(test)
        if isinstance(node, ast.Call)
        and context.imports.resolved_qualified_name(node.func) == "unittest.mock.AsyncMock"
    ]
    return bool(constructors) and all(
        provenance.imported(node.func, "unittest.mock.AsyncMock") for node in constructors
    )


def _is_pytest_fixture(test: _TestFunction, imports: ImportIndex) -> bool:
    return any(
        imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        == "pytest.fixture"
        for decorator in test.decorator_list
    )


def _test_imports(module: ImportIndex, test: _TestFunction) -> ImportIndex:
    local = ImportIndex.from_tree(ast.Module(body=[test, *test.body], type_ignores=[]))
    bindings = {name: target for name, target in module.bindings.items() if name not in local.shadowed_names}
    bindings.update(local.bindings)
    return ImportIndex(MappingProxyType(bindings), module.shadowed_names | local.shadowed_names)


def _uncovered_calls(
    imports: ImportIndex, test: _TestFunction, writes: set[_Reference], *, builtin_len: bool
) -> Iterator[ast.Call | ast.Attribute]:
    bindings = _mock_bindings(imports, test.body, writes)
    if not bindings:
        return
    nodes = tuple(walk_ast(test))
    builtin_len = builtin_len and imports.builtin_is_unshadowed("len")
    covered = _await_oracles(test.body, builtin_len=builtin_len)
    branch_covered = covered | _await_oracles(
        [node for node in nodes if isinstance(node, ast.stmt)],
        builtin_len=builtin_len,
    )
    reported: set[_Reference] = set()
    for oracles in (
        chain.from_iterable(_call_oracles(statement) for statement in test.body),
        chain.from_iterable(_call_oracles(statement) for statement in _branch_statements(test.body)),
        ((_reference(call.value), call) for call in _positional_oracles(test, nodes)),
    ):
        for reference, oracle in oracles:
            if not reference or reference in covered or reference in reported:
                continue
            binding = bindings.get(reference[0])
            if binding is None or not _unchanged_async_reference(reference, nodes, *binding):
                continue
            reported.add(reference)
            yield oracle
        covered = branch_covered


def _unchanged_async_reference(
    reference: _Reference, nodes: tuple[ast.AST, ...], target: ast.Name, constructor: ast.Call
) -> bool:
    return _is_async_reference(reference, constructor) and not any(
        _invalidates_reference(node, reference, target) for node in nodes
    )


def _branch_statements(statements: list[ast.stmt]) -> Iterator[ast.stmt]:
    pending: list[ast.stmt] = [statement for statement in statements if isinstance(statement, ast.If)]
    while pending:
        statement = pending.pop(0)
        match statement:
            case ast.If(body=body, orelse=orelse):
                pending.extend((*body, *orelse))
            case _:
                yield statement


def _call_oracles(statement: ast.stmt) -> Iterator[tuple[_Reference, ast.Call | ast.Attribute]]:
    match statement:
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=receiver, attr=method)) as call) if (
            method in _CALL_ASSERTIONS
        ):
            yield _reference(receiver), call
        case ast.Assert(test=condition):
            for reference in sorted(_asserted_states(condition, _CALL_STATE)):
                oracle = next(
                    node
                    for node in walk_ast(condition)
                    if isinstance(node, ast.Attribute)
                    and node.attr in _CALL_STATE
                    and _reference(node.value) == reference
                )
                yield reference, oracle
        case _:
            pass


def _positional_oracles(test: _TestFunction, nodes: tuple[ast.AST, ...]) -> Iterator[ast.Attribute]:
    excluded: set[str] | None = None
    for statement in chain(test.body, _branch_statements(test.body)):
        match statement:
            case ast.Assert(test=ast.Compare(left=left, ops=[ast.Eq()], comparators=[right])):
                operands = (left, right)
            case _:
                continue
        for operand in operands:
            match operand.value if isinstance(operand, ast.Subscript) else operand:
                case ast.Attribute(value=ast.Attribute(value=ast.Name(id=name), attr="call_args") as call, attr="args"):
                    if excluded is None:
                        excluded = _positional_exclusions(nodes)
                    if name not in excluded:
                        yield call
                case _:
                    pass


def _positional_exclusions(nodes: tuple[ast.AST, ...]) -> set[str]:
    asserted = {child for node in nodes if isinstance(node, ast.Assert) for child in walk_ast(node.test)}
    return {
        node.value.id
        for node in nodes
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and (
            (node.attr in {"call_args", "_mock_call_args"} and isinstance(node.ctx, (ast.Store, ast.Del)))
            or (node.attr in _AWAIT_STATE and node not in asserted)
        )
    } | _indirect_mock_uses(nodes)


def _indirect_mock_uses(nodes: tuple[ast.AST, ...]) -> set[str]:
    vacuous = {
        node.func
        for node in nodes
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "assert_has_awaits"
        and _calls_evidence(node) is _Evidence.INSUFFICIENT
    }
    excluded: set[str] = set()
    for node in nodes:
        match node:
            case ast.withitem(context_expr=context, optional_vars=ast.expr()):
                excluded.update(child.id for child in walk_ast(context) if isinstance(child, ast.Name))
            case ast.Call(func=ast.Attribute(attr="setattr" | "delattr"), args=[ast.Name(id=name), *_]):
                excluded.add(name)
            case ast.Attribute(value=ast.Name(id=name), attr=method) if (
                method in _AWAIT_ASSERTIONS and node not in vacuous
            ):
                excluded.add(name)
            case _:
                pass
    return excluded


def _mock_bindings(
    imports: ImportIndex, statements: list[ast.stmt], writes: set[_Reference]
) -> dict[str, tuple[ast.Name, ast.Call]]:
    bindings: dict[str, tuple[ast.Name, ast.Call]] = {}
    for statement in statements:
        match statement:
            case (
                ast.Assign(targets=[ast.Name() as target], value=ast.Call() as call)
                | ast.AnnAssign(target=ast.Name() as target, value=ast.Call() as call)
            ):
                if _is_async_constructor(call.func, imports, writes) and all(
                    keyword.arg in _CONSTRUCTOR_KEYWORDS for keyword in call.keywords
                ):
                    bindings[target.id] = (target, call)
            case _:
                pass
    return bindings


def _is_async_constructor(node: ast.expr, imports: ImportIndex, writes: set[_Reference]) -> bool:
    reference = _reference(node)
    if any(reference[:length] in writes for length in range(1, len(reference) + 1)):
        return False
    return imports.resolved_qualified_name(node) == "unittest.mock.AsyncMock" or (
        isinstance(node, ast.Attribute)
        and node.attr == "AsyncMock"
        and imports.resolved_qualified_name(node.value) == "unittest.mock"
    )


def _reference(node: ast.AST) -> _Reference:
    match node:
        case ast.Name(id=name):
            return (name,)
        case ast.Attribute(value=parent, attr=attribute):
            prefix = _reference(parent)
            return (*prefix, attribute) if prefix else ()
        case _:
            return ()


def _is_async_reference(reference: _Reference, constructor: ast.Call) -> bool:
    if len(reference) == 1:
        return True
    return (
        len(reference) == _IMMEDIATE_CHILD_PARTS
        and not constructor.args
        and not any(keyword.arg in {"spec", "spec_set", "wraps"} for keyword in constructor.keywords)
        and reference[1] not in _MOCK_ATTRIBUTES
        and not reference[1].startswith(("_", "assert"))
    )


def _await_oracles(statements: list[ast.stmt], *, builtin_len: bool) -> set[_Reference]:
    covered: set[_Reference] = set()
    for statement in statements:
        match statement:
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=receiver, attr=method)) as call) if (
                method in _AWAIT_ASSERTIONS
            ):
                if method != "assert_has_awaits" or _calls_evidence(call) is not _Evidence.INSUFFICIENT:
                    covered.add(_reference(receiver))
            case ast.Assert(test=condition):
                covered.update(_asserted_states(condition, _AWAIT_STATE, builtin_len=builtin_len))
            case _:
                pass
    return covered


def _calls_evidence(call: ast.Call) -> _Evidence:
    if call.args:
        return _sequence_evidence(call.args[0])
    for keyword in call.keywords:
        if keyword.arg == "calls":
            return _sequence_evidence(keyword.value)
    return _Evidence.UNRESOLVED


def _sequence_evidence(node: ast.expr) -> _Evidence:
    if isinstance(node, (ast.List, ast.Tuple)):
        if not node.elts:
            return _Evidence.INSUFFICIENT
        if any(not isinstance(item, ast.Starred) for item in node.elts):
            return _Evidence.POSITIVE
    return _Evidence.UNRESOLVED


def _asserted_states(condition: ast.expr, states: frozenset[str], *, builtin_len: bool = False) -> set[_Reference]:
    match condition:
        case ast.UnaryOp(op=ast.Not(), operand=ast.UnaryOp(op=ast.Not(), operand=operand)):
            return _asserted_states(operand, states, builtin_len=builtin_len)
        case ast.UnaryOp(op=ast.Not(), operand=ast.Compare(left=left, ops=[operator], comparators=[right])):
            inverse = _negated_operator(operator)
            return (
                _comparison_states(left, inverse, right, states, builtin_len=builtin_len)
                if inverse is not None
                else set()
            )
        case ast.UnaryOp(op=ast.Not(), operand=ast.Attribute(attr=attribute)) if attribute in states:
            return set()
        case ast.BoolOp(op=operator, values=values):
            branches = [_asserted_states(value, states, builtin_len=builtin_len) for value in values]
            return (
                branches[0].union(*branches[1:])
                if isinstance(operator, ast.And)
                else branches[0].intersection(*branches[1:])
            )
        case ast.Attribute(value=receiver, attr=attribute) if attribute in states:
            return {_reference(receiver)}
        case ast.Compare(left=left, ops=operators, comparators=rights):
            result: set[_Reference] = set()
            for first, operator, second in zip((left, *rights[:-1]), operators, rights, strict=True):
                result.update(_comparison_states(first, operator, second, states, builtin_len=builtin_len))
            return result
        case _:
            return _unresolved_await_states(condition, states)


def _negated_operator(operator: ast.cmpop) -> ast.cmpop | None:
    inverse: dict[type[ast.cmpop], type[ast.cmpop]] = {
        ast.Eq: ast.NotEq,
        ast.NotEq: ast.Eq,
        ast.Is: ast.IsNot,
        ast.IsNot: ast.Is,
        ast.Lt: ast.GtE,
        ast.LtE: ast.Gt,
        ast.Gt: ast.LtE,
        ast.GtE: ast.Lt,
    }
    factory = inverse.get(type(operator))
    return factory() if factory is not None else None


def _comparison_states(
    left: ast.expr, operator: ast.cmpop, right: ast.expr, states: frozenset[str], *, builtin_len: bool
) -> set[_Reference]:
    result: set[_Reference] = set()
    for node, comparison, expected in ((left, operator, right), (right, _reversed_operator(operator), left)):
        state = _state_operand(node, states, builtin_len=builtin_len)
        if state is not None:
            evidence = _state_evidence(
                "await_count" if isinstance(node, ast.Call) else state.attr, comparison, expected
            )
            if evidence is _Evidence.POSITIVE or (states == _AWAIT_STATE and evidence is _Evidence.UNRESOLVED):
                result.add(_reference(state.value))
        else:
            result.update(_unresolved_await_states(node, states))
    return result


def _state_operand(node: ast.expr, states: frozenset[str], *, builtin_len: bool) -> ast.Attribute | None:
    if isinstance(node, ast.Attribute) and node.attr in states:
        return node
    if builtin_len and states == _AWAIT_STATE:
        match node:
            case ast.Call(
                func=ast.Name(id="len"), args=[ast.Attribute(attr="await_args_list") as argument], keywords=[]
            ):
                return argument
            case _:
                pass
    return None


def _reversed_operator(operator: ast.cmpop) -> ast.cmpop:
    match operator:
        case ast.Lt():
            return ast.Gt()
        case ast.LtE():
            return ast.GtE()
        case ast.Gt():
            return ast.Lt()
        case ast.GtE():
            return ast.LtE()
        case _:
            return operator


def _unresolved_await_states(node: ast.expr, states: frozenset[str]) -> set[_Reference]:
    if states != _AWAIT_STATE:
        return set()
    return {
        _reference(child.value) for child in walk_ast(node) if isinstance(child, ast.Attribute) and child.attr in states
    }


def _state_evidence(attribute: str, operator: ast.cmpop, expected: ast.expr) -> _Evidence:
    positive: bool
    if attribute in {"call_count", "await_count"} and (value := _literal_number(expected)) is not None:
        positive = _proves_positive_count(operator, value)
    elif (
        attribute in {"call_count", "await_count", "await_args_list"}
        and isinstance(expected, ast.Constant)
        and expected.value is None
    ):
        return _Evidence.INSUFFICIENT
    elif attribute == "called" and isinstance(expected, ast.Constant) and isinstance(expected.value, bool):
        positive = (isinstance(operator, (ast.Eq, ast.Is)) and expected.value) or (
            isinstance(operator, (ast.NotEq, ast.IsNot)) and not expected.value
        )
    elif attribute == "await_args" and isinstance(expected, ast.Constant) and expected.value is None:
        positive = isinstance(operator, (ast.NotEq, ast.IsNot))
    elif attribute == "await_args_list" and isinstance(operator, (ast.Eq, ast.NotEq)):
        sequence = _sequence_evidence(expected)
        if sequence is _Evidence.UNRESOLVED:
            return sequence
        positive = (isinstance(operator, ast.Eq) and sequence is _Evidence.POSITIVE) or (
            isinstance(operator, ast.NotEq) and isinstance(expected, ast.List) and sequence is _Evidence.INSUFFICIENT
        )
    else:
        return _Evidence.UNRESOLVED
    return _Evidence.POSITIVE if positive else _Evidence.INSUFFICIENT


def _literal_number(node: ast.expr) -> int | float | None:
    match node:
        case ast.Constant() if isinstance(node.value, (int, float)):
            return node.value
        case ast.UnaryOp() if isinstance(node.operand, ast.Constant):
            value = node.operand.value
            if isinstance(value, (int, float)):
                if isinstance(node.op, ast.USub):
                    return -value
                if isinstance(node.op, ast.UAdd):
                    return +value
        case _:
            pass
    return None


def _proves_positive_count(operator: ast.cmpop, value: float) -> bool:
    match operator:
        case ast.Eq() | ast.GtE():
            return value > 0
        case ast.NotEq():
            return value == 0
        case ast.Gt():
            return value >= 0
        case _:
            return False


def _invalidates_reference(node: ast.AST, reference: _Reference, binding: ast.Name) -> bool:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return node is not binding and name == reference[0]
        case (
            ast.arg(arg=name)
            | ast.FunctionDef(name=name)
            | ast.AsyncFunctionDef(name=name)
            | ast.ClassDef(name=name)
            | ast.ExceptHandler(name=str() as name)
            | ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
        ):
            return name == reference[0]
        case ast.alias(name=imported, asname=alias):
            return (alias or imported.partition(".")[0]) == reference[0]
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return reference[0] in names
        case ast.Attribute(ctx=ast.Store() | ast.Del()):
            changed = _reference(node)
            return bool(changed) and (
                reference[: len(changed)] == changed
                or (
                    changed[:-1] == reference
                    and (changed[-1].startswith("assert") or changed[-1] in _CALL_STATE | _AWAIT_STATE)
                )
            )
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if method in _MUTATORS:
            changed = _reference(receiver)
            return bool(changed) and reference[: len(changed)] == changed
        case ast.Call(func=ast.Name(id="setattr" | "delattr"), args=[receiver, *_]):
            return _reference(receiver)[:1] == reference[:1]
        case ast.Assign(value=value) | ast.AnnAssign(value=value) if value is not None:
            return reference[0] in _alias_roots(value)
        case _:
            return False


def _alias_roots(node: ast.expr) -> Iterator[str]:
    match node:
        case ast.Name() | ast.Attribute():
            if reference := _reference(node):
                yield reference[0]
        case ast.Tuple(elts=elements) | ast.List(elts=elements) | ast.Set(elts=elements):
            for element in elements:
                yield from _alias_roots(element)
        case ast.Dict(keys=keys, values=values):
            for element in (*keys, *values):
                if element is not None:
                    yield from _alias_roots(element)
        case _:
            pass
