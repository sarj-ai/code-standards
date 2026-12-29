from __future__ import annotations

import ast
from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING, ClassVar, NamedTuple, override

from sarj_python_lint.rule_base import (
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
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex


class _Finding(NamedTuple):
    node: ast.Assert | ast.Call
    message: str


_FAIL = "fail"
_UNITTEST_ASSERT_METHODS = frozenset({"assertTrue", "assertFalse", "assertEqual", "assertEquals"})

_OPERAND_PREVIEW_CHARS = 40


class _ScalarMarker:
    __slots__ = ()


type _ScalarValue = bool | int | float | str | bytes | _ScalarMarker | None


_UNKNOWN = _ScalarMarker()
_DEFERRED_TRUTHY = _ScalarMarker()


class NoTautologicalExpect(Rule):
    id: str = "no-statically-truthy-assertion"
    code: str = "SARJ057"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="An assertion condition is statically truthy, including deferred expressions and test-local scalar setup.",
        rationale=(
            "A condition that stays truthy whenever evaluation succeeds cannot reject an incorrect result and often "
            "means the intended condition was wrapped in a container, deferred without execution, or placed in the message slot."
        ),
        remediation=(
            "Assert an explicit runtime-derived condition. If the test only requires an operation not to raise, "
            "evaluate it directly and retain any meaningful follow-up assertion. Consume generator values or call "
            "the lambda when their result is the contract; choose empty-input behavior explicitly."
        ),
        category=RuleCategory.TESTING,
        aliases=("no-tautological-expect",),
        limitations=(
            "Detection covers truthy scalar constants, definitely non-empty list/set/dict displays, and directly asserted or locally bound generator expressions and lambdas.",
            "Generator consumption, lambda invocation, comprehensions, and runtime iterator/callable values are not inferred; empty universal-quantification contracts remain valid.",
            "Test-local immutable scalar bindings and their aliases are tracked only through straight-line assignments; calls, control flow, mutable values, and global/nonlocal writes invalidate tracking.",
            "Locally created generator/lambda objects and aliases are tracked for truthiness only; their creation clears earlier setup facts, and comparisons, consumption, invocation, and runtime-created iterators/callables are not inferred.",
            "Pure Boolean conditions, compatible numeric/string/bytes ordering and chained comparisons over known scalar setup are evaluated; proven-true pure assertions retain bindings because their messages do not execute.",
            "In test modules (excluding conftest.py), unittest self.assertTrue checks statically truthy first arguments (including non-empty tuples, excluding string/bytes literals), and both self.assertTrue and self.assertFalse flag non-string literal second positional arguments unless msg= is passed; calls where self is shadowed or the class directly defines the method are excluded.",
            "In test modules (excluding conftest.py), self.assertEqual/self.assertEquals and assert == self-comparisons are checked only for pure name/attribute/subscript expressions (assert == excludes bare names, which Ruff owns), excluding is/!= checks and expressions with calls, awaits, walrus operators, yields, or comprehensions; custom __eq__ reflexivity tests, x == x not-NaN checks, and stateful property/__getitem__/slice reads are not distinguished statically.",
            "Ruff owns asserted strings and tuples on assert statements, literal comparisons and identity, bare-name assert self-comparisons, and other unittest literal assertions.",
            "Generated files, always-failing assertions, deliberate match-arm and try/except/else success markers paired with always-failing sibling branches (without jumping try/finally exits or assertion messages), and other runtime-value comparisons are excluded.",
        ),
        examples={
            "unconsumed-generator": RuleExample(
                scenario="deferred-condition",
                title="A generator object does not check the yielded conditions",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_service.py": "def test_values(rows):\n    checks = (row.is_valid for row in rows)\n    assert checks\n"
                },
                focus_path="tests/test_service.py",
                expected_count=1,
                public=True,
            ),
            "consumed-generator": RuleExample(
                scenario="deferred-condition",
                title="Consume the conditions when the contract requires every row to be valid",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_service.py": "def test_values(rows):\n    checks = (row.is_valid for row in rows)\n    assert all(checks)\n"
                },
                focus_path="tests/test_service.py",
                expected_count=0,
                public=True,
            ),
            "setup-only-oracle": RuleExample(
                scenario="setup-only",
                title="A test asserts only on its own fixed setup",
                outcome=ExampleOutcome.MATCH,
                files={"tests/test_service.py": "def test_service():\n    status = 'ok'\n    assert status == 'ok'\n"},
                focus_path="tests/test_service.py",
                expected_count=1,
                public=True,
            ),
            "produced-scalar-oracle": RuleExample(
                scenario="setup-only",
                title="Assert on a value returned by the application",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_service.py": "def test_service():\n    status = service_status()\n    assert status == 'ok'\n"
                },
                focus_path="tests/test_service.py",
                expected_count=0,
                public=True,
            ),
            "condition-in-message-slot": RuleExample(
                title="The intended condition became an assertion message",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_service.py": "def test_service(response):\n    assert True, response.status_code == 200\n"
                },
                focus_path="tests/test_service.py",
                expected_count=1,
                public=True,
            ),
            "runtime-value-assertion": RuleExample(
                title="Assertion checks runtime output",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_service.py": "def test_service(response):\n    assert response.status_code == 200\n"
                },
                focus_path="tests/test_service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        exempt = _exempt_nodes(tree, node_index=context.node_index)
        findings = _tautologies(tree, exempt, node_index=context.node_index)
        if is_test_path(path) and path.name != "conftest.py":
            findings.extend(_bound_tautologies(context))
            findings.extend(_self_comparison_tautologies(context))
            findings.extend(_unittest_tautologies(context, exempt))
        diags = [
            Diagnostic(
                path=path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                message=message,
                severity=Severity.ERROR,
            )
            for node, message in findings
        ]
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _bound_tautologies(context: PythonFileContext) -> list[_Finding]:
    found: list[_Finding] = []
    external_writes = context.nodes(ast.Global, ast.Nonlocal)
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if not function.name.startswith("test_"):
            continue
        if any(function.lineno <= node.lineno <= (function.end_lineno or function.lineno) for node in external_writes):
            continue
        found.extend(_function_bound_tautologies(function))
    return found


def _function_bound_tautologies(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[_Finding]:
    found: list[_Finding] = []
    bindings: dict[str, _ScalarValue] = {}
    for statement in function.body:
        if _record_scalar_assignment(statement, bindings):
            continue
        if isinstance(statement, ast.Assert) and bindings and _scalar_condition(statement.test, bindings) is True:
            references_setup = any(
                isinstance(node, ast.Name) and node.id in bindings for node in walk_ast(statement.test)
            )
            if references_setup:
                found.append(
                    _Finding(
                        statement,
                        _assertion_message(
                            "the condition follows only from unchanged test-local setup",
                            has_message=statement.msg is not None,
                        ),
                    )
                )
            continue
        bindings.clear()
    return found


def _record_scalar_assignment(statement: ast.stmt, bindings: dict[str, _ScalarValue]) -> bool:
    match statement:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value) | ast.AnnAssign(target=ast.Name(id=name), value=value)
        ) if value is not None:
            if isinstance(value, (ast.GeneratorExp, ast.Lambda)):
                bindings.clear()
                bindings[name] = _DEFERRED_TRUTHY
                return True
            scalar = _scalar_value(value, bindings)
            if scalar is not _UNKNOWN:
                bindings[name] = scalar
                return True
        case _:
            pass
    return False


def _scalar_value(node: ast.expr, bindings: Mapping[str, _ScalarValue]) -> _ScalarValue:
    match node:
        case ast.Name():
            return bindings.get(node.id, _UNKNOWN)
        case ast.Constant():
            value: object = node.value
            return value if value is None or isinstance(value, (bool, int, float, str, bytes)) else _UNKNOWN
        case _:
            pass
    if isinstance(node, ast.UnaryOp):
        value = _scalar_value(node.operand, bindings)
        if isinstance(node.op, ast.Not) and value is not _UNKNOWN:
            return not value
        if isinstance(value, (int, float)):
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.UAdd):
                return +value
    return _UNKNOWN


def _scalar_condition(node: ast.expr, bindings: Mapping[str, _ScalarValue]) -> bool | None:
    match node:
        case ast.BoolOp():
            values = [_scalar_condition(value, bindings) for value in node.values]
            if None in values:
                return None
            return all(values) if isinstance(node.op, ast.And) else any(values)
        case ast.UnaryOp() if isinstance(node.op, ast.Not):
            value = _scalar_condition(node.operand, bindings)
            return None if value is None else not value
        case ast.Compare():
            values = [_scalar_value(value, bindings) for value in (node.left, *node.comparators)]
            results = list(map(_scalar_relation, values[:-1], values[1:], node.ops, strict=True))
            return None if None in results else all(results)
        case _:
            pass
    value = _scalar_value(node, bindings)
    return None if value is _UNKNOWN else bool(value)


def _scalar_relation(left: object, right: object, op: ast.cmpop) -> bool | None:
    if left is _UNKNOWN or right is _UNKNOWN or left is _DEFERRED_TRUTHY or right is _DEFERRED_TRUTHY:
        return None
    match op:
        case ast.Eq():
            return left == right
        case ast.NotEq():
            return left != right
        case ast.Is() if left is None or right is None or isinstance(left, bool) or isinstance(right, bool):
            return left is right
        case ast.IsNot() if left is None or right is None or isinstance(left, bool) or isinstance(right, bool):
            return left is not right
        case _:
            pass
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return _ordered_relation(left, right, op)
    if isinstance(left, str) and isinstance(right, str):
        return _ordered_relation(left, right, op)
    if isinstance(left, bytes) and isinstance(right, bytes):
        return _ordered_relation(left, right, op)
    return None


def _ordered_relation[T: (int | float, str, bytes)](left: T, right: T, op: ast.cmpop) -> bool | None:
    match op:
        case ast.Lt():
            return left < right
        case ast.LtE():
            return left <= right
        case ast.Gt():
            return left > right
        case ast.GtE():
            return left >= right
        case _:
            return None


def _exempt_nodes(tree: ast.Module, *, node_index: NodeIndex | None) -> set[ast.AST]:
    exempt: set[ast.AST] = set()
    for node in walk_ast(tree, index=node_index):
        match node:
            case ast.Match():
                exempt.update(_match_arm_markers(node))
            case ast.Try() | ast.TryStar():
                exempt.update(_try_branch_markers(node))
            case _:
                pass
    return exempt


def _body_always_fails(body: Sequence[ast.stmt]) -> bool:
    return bool(body) and all(_always_fails(stmt) for stmt in body)


def _truthy_constant_marker(body: Sequence[ast.stmt]) -> ast.Assert | ast.Call | None:
    if len(body) != 1:
        return None
    match body[0]:
        case ast.Assert(test=test, msg=None) as statement if _is_non_string_truthy_constant(test):
            return statement
        case ast.Expr(value=ast.Call(args=[arg], keywords=[]) as call) if _unittest_method_name(
            call
        ) == "assertTrue" and _is_non_string_truthy_constant(arg):
            return call
        case _:
            return None


def _is_non_string_truthy_constant(node: ast.expr) -> bool:
    return _constant_truth(node) is True and not _ruff_owned_string(node)


def _match_arm_markers(node: ast.Match) -> set[ast.AST]:
    if not any(_body_always_fails(case.body) for case in node.cases):
        return set()
    return {marker for case in node.cases if (marker := _truthy_constant_marker(case.body)) is not None}


def _try_branch_markers(node: ast.Try | ast.TryStar) -> set[ast.AST]:
    if _block_can_jump(node.finalbody):
        return set()
    exempt: set[ast.AST] = set()
    if not _block_can_jump(node.body) and _body_always_fails(node.orelse):
        exempt.update(
            marker for handler in node.handlers if (marker := _truthy_constant_marker(handler.body)) is not None
        )
    if (
        node.handlers
        and all(_body_always_fails(handler.body) for handler in node.handlers)
        and (marker := _truthy_constant_marker(node.orelse)) is not None
    ):
        exempt.add(marker)
    return exempt


def _block_can_jump(statements: Sequence[ast.stmt]) -> bool:
    pending: list[tuple[Sequence[ast.stmt], bool]] = [(statements, False)]
    while pending:
        block, inside_loop = pending.pop()
        for statement in block:
            match statement:
                case ast.Return():
                    return True
                case ast.Break() | ast.Continue() if not inside_loop:
                    return True
                case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                    continue
                case ast.For() | ast.AsyncFor() | ast.While():
                    pending.extend(((statement.body, True), (statement.orelse, inside_loop)))
                case ast.If():
                    pending.extend(((statement.body, inside_loop), (statement.orelse, inside_loop)))
                case ast.With() | ast.AsyncWith():
                    pending.append((statement.body, inside_loop))
                case ast.Try() | ast.TryStar():
                    pending.extend((sub, inside_loop) for sub in _try_subblocks(statement))
                case ast.Match():
                    pending.extend((case.body, inside_loop) for case in statement.cases)
                case _:
                    pass
    return False


def _try_subblocks(node: ast.Try | ast.TryStar) -> tuple[Sequence[ast.stmt], ...]:
    return (node.body, *(handler.body for handler in node.handlers), node.orelse, node.finalbody)


def _always_fails(stmt: ast.stmt) -> bool:
    match stmt:
        case ast.Raise():
            return True
        case ast.Assert():
            return _is_always_falsy_literal(stmt.test)
        case _:
            pass
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) and _called_method(stmt.value) == _FAIL


def _tautologies(tree: ast.Module, exempt: AbstractSet[ast.AST], *, node_index: NodeIndex | None) -> list[_Finding]:
    found: list[_Finding] = []
    for node in walk_ast(tree, index=node_index):
        if not isinstance(node, ast.Assert) or node in exempt:
            continue
        reason = _fixed_truth_reason(node.test)
        if reason is not None:
            found.append(_Finding(node, _assertion_message(reason, has_message=node.msg is not None)))
    return found


def _self_comparison_tautologies(context: PythonFileContext) -> list[_Finding]:
    found: list[_Finding] = []
    for node in context.nodes(ast.Assert):
        match node.test:
            case ast.Compare(left=left, ops=[ast.Eq()], comparators=[right]):
                if not isinstance(left, ast.Name) and _is_pure_access_expr(left) and _same_expr(left, right):
                    found.append(_Finding(node, _self_comparison_message(left)))
            case _:
                pass
    return found


def _unittest_tautologies(context: PythonFileContext, exempt: AbstractSet[ast.AST]) -> list[_Finding]:
    found: list[_Finding] = []
    parents = context.parents
    for call in context.nodes(ast.Call):
        if call in exempt:
            continue
        method = _unittest_method_name(call)
        if method is None or not _in_instance_method(call, method, parents):
            continue
        finding = _unittest_call_finding(call, method)
        if finding is not None:
            found.append(finding)
    return found


def _unittest_method_name(call: ast.Call) -> str | None:
    match call.func:
        case ast.Attribute(value=ast.Name(id="self"), attr=name) if name in _UNITTEST_ASSERT_METHODS:
            return name
        case _:
            return None


def _in_instance_method(node: ast.AST, method: str, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current = parents.get(node)
    while current is not None:
        match current:
            case ast.ClassDef():
                return False
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() if _binds_self(current.args):
                if isinstance(current, ast.Lambda):
                    return False
                enclosing = parents.get(current)
                return (
                    isinstance(enclosing, ast.ClassDef)
                    and _has_self_receiver(current)
                    and not _class_defines_method(enclosing, method)
                )
            case _:
                pass
        current = parents.get(current)
    return False


def _binds_self(args: ast.arguments) -> bool:
    all_args = (*args.posonlyargs, *args.args, *args.kwonlyargs)
    if any(arg.arg == "self" for arg in all_args):
        return True
    return (args.vararg is not None and args.vararg.arg == "self") or (
        args.kwarg is not None and args.kwarg.arg == "self"
    )


def _has_self_receiver(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in function.decorator_list:
        if isinstance(decorator, ast.Name) and decorator.id in {"staticmethod", "classmethod"}:
            return False
    positional = (*function.args.posonlyargs, *function.args.args)
    return bool(positional) and positional[0].arg == "self"


def _class_defines_method(cls: ast.ClassDef, method: str) -> bool:
    return any(isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == method for stmt in cls.body)


def _unittest_call_finding(call: ast.Call, method: str) -> _Finding | None:
    if method in {"assertTrue", "assertFalse"}:
        return _unittest_bool_finding(call, method)
    return _unittest_equal_finding(call)


def _unittest_bool_finding(call: ast.Call, method: str) -> _Finding | None:
    if (parsed := _valid_unittest_unary_call(call)) is None:
        return None
    first, second, has_msg_kw = parsed
    if method == "assertTrue" and (reason := _unittest_truthy_reason(first)) is not None:
        return _Finding(call, _assertion_message(reason, has_message=False))
    if second is not None and not has_msg_kw and _is_non_message_literal(second):
        replacement = "self.assertEqual" if method == "assertTrue" else "self.assertNotEqual"
        return _Finding(
            call,
            f"`self.{method}(..., {_preview(second)})` passes a non-string literal in the failure-message slot "
            f"instead of comparing values. Use `{replacement}` (or pass `msg=...` if a message was intended).",
        )
    return None


def _unittest_equal_finding(call: ast.Call) -> _Finding | None:
    if (parsed := _valid_unittest_binary_call(call)) is None:
        return None
    first, second = parsed
    if _is_pure_access_expr(first) and _same_expr(first, second):
        return _Finding(call, _self_comparison_message(first))
    return None


def _valid_unittest_unary_call(call: ast.Call) -> tuple[ast.expr, ast.expr | None, bool] | None:
    if any(isinstance(arg, ast.Starred) for arg in call.args):
        return None
    match (call.args, call.keywords):
        case ([first], []):
            return (first, None, False)
        case ([first, second], []):
            return (first, second, False)
        case ([first], [ast.keyword(arg="msg", value=msg)]):
            return (first, msg, True)
        case _:
            return None


def _valid_unittest_binary_call(call: ast.Call) -> tuple[ast.expr, ast.expr] | None:
    if any(isinstance(arg, ast.Starred) for arg in call.args):
        return None
    match (call.args, call.keywords):
        case ([first, second], []) | ([first, second, _], []) | ([first, second], [ast.keyword(arg="msg")]):
            return (first, second)
        case _:
            return None


def _unittest_truthy_reason(expr: ast.expr) -> str | None:
    if (reason := _fixed_truth_reason(expr)) is not None:
        return reason
    if isinstance(expr, ast.Tuple) and any(not isinstance(elt, ast.Starred) for elt in expr.elts):
        return "a non-empty tuple display is truthy whatever it contains"
    return None


def _is_non_message_literal(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=value):
            return value is None or isinstance(value, (bool, int, float))
        case ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=ast.Constant(value=value)):
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        case ast.List() | ast.Tuple() | ast.Set() | ast.Dict():
            return _is_literal_value(node)
        case _:
            return False


def _is_literal_value(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=value):
            return value is None or isinstance(value, (bool, int, float, str, bytes))
        case ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=ast.Constant(value=value)):
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        case ast.List(elts=elts) | ast.Tuple(elts=elts) | ast.Set(elts=elts):
            return all(not isinstance(elt, ast.Starred) and _is_literal_value(elt) for elt in elts)
        case ast.Dict(keys=keys, values=values):
            return all(
                key is not None and _is_literal_value(key) and _is_literal_value(val)
                for key, val in zip(keys, values, strict=True)
            )
        case _:
            return False


def _is_pure_access_expr(node: ast.expr) -> bool:
    match node:
        case ast.Name():
            return True
        case ast.Attribute(value=value):
            return _is_pure_access_expr(value)
        case ast.Subscript(value=value, slice=slice_node):
            return _is_pure_access_expr(value) and _is_pure_subscript_key(slice_node)
        case _:
            return False


def _is_pure_subscript_key(node: ast.expr) -> bool:
    match node:
        case ast.Name() | ast.Constant():
            return True
        case ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=ast.Constant(value=value)):
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        case ast.Slice(lower=lower, upper=upper, step=step):
            return all(part is None or _is_pure_subscript_key(part) for part in (lower, upper, step))
        case ast.Tuple(elts=elts):
            return all(not isinstance(elt, ast.Starred) and _is_pure_subscript_key(elt) for elt in elts)
        case _:
            return False


def _same_expr(left: ast.expr, right: ast.expr) -> bool:
    return type(left) is type(right) and ast.dump(left) == ast.dump(right)


def _fixed_truth_reason(test: ast.expr) -> str | None:
    if _constant_truth(test) is True and not _ruff_owned_string(test):
        return f"`{_preview(test)}` is a constant truthy value"
    kind = _nonempty_container_kind(test)
    if kind is not None:
        return f"a non-empty {kind} display is truthy whatever it contains"
    match test:
        case ast.GeneratorExp():
            return "a generator expression creates a truthy iterator without checking its yielded values"
        case ast.Lambda():
            return "a lambda expression creates a truthy function without calling its body"
        case _:
            pass
    return None


def _ruff_owned_string(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))


def _constant_truth(node: ast.expr) -> bool | None:
    match node:
        case ast.Constant():
            return bool(node.value)
        case ast.UnaryOp():
            if isinstance(node.op, (ast.USub, ast.UAdd)):
                return _constant_truth(node.operand)
            if isinstance(node.op, ast.Not):
                operand_truth = _constant_truth(node.operand)
                return None if operand_truth is None else not operand_truth
        case _:
            pass
    return None


def _nonempty_container_kind(node: ast.expr) -> str | None:
    if isinstance(node, ast.Dict):
        return "dict" if any(key is not None for key in node.keys) else None
    if not isinstance(node, (ast.List, ast.Set)):
        return None
    return type(node).__name__.lower() if any(not isinstance(elt, ast.Starred) for elt in node.elts) else None


def _is_always_falsy_literal(node: ast.expr) -> bool:
    if _constant_truth(node) is False:
        return True
    match node:
        case ast.List() | ast.Tuple():
            return not node.elts
        case ast.Dict():
            return not node.keys
        case _:
            pass
    return False


def _called_method(node: ast.Call) -> str | None:
    match node.func:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name
        case _:
            return None


def _preview(node: ast.expr) -> str:
    text = " ".join(ast.unparse(node).split())
    if len(text) > _OPERAND_PREVIEW_CHARS:
        return f"{text[:_OPERAND_PREVIEW_CHARS]}…"
    return text


def _self_comparison_message(expr: ast.expr) -> str:
    return f"`{_preview(expr)}` is compared with itself; compare distinct values or assert an explicit postcondition."


def _assertion_message(reason: str, *, has_message: bool) -> str:
    hint = (
        " The message is never displayed; if it is the intended condition, move it before the comma."
        if has_message
        else " Assert an explicit postcondition, or evaluate the expression directly for a no-raise test."
    )
    return f"This assertion condition is always truthy if evaluation succeeds: {reason}.{hint}"
