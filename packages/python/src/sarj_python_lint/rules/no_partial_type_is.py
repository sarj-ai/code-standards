from __future__ import annotations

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
from sarj_python_lint.rules._closed_helpers import executable_body
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._type_guard_symbols import (
    builtin_guard_symbol,
    guard_symbols_ambiguous,
    unique_guard_function_names,
)


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_PAIR_ARITY = 2
_MAX_INPUT_NODES = 256
_MAX_LITERAL_MEMBERS = 256
_TYPING_SYMBOLS = frozenset({"TypeGuard", "TypeIs", "Literal", "Union", "Optional"})
_SCALARS = frozenset({"int", "str", "bytes", "bool"})
_CONTAINERS = frozenset({"list", "dict", "set"})
_BUILTINS = _SCALARS | _CONTAINERS | {"object", "isinstance", "len"}
_BAD = (
    "from typing import TypeIs\n"
    "def is_positive(value: object) -> TypeIs[int]:\n"
    "    return isinstance(value, int) and value > 0\n"
)
_GOOD = "def is_positive(value: object) -> bool:\n    return isinstance(value, int) and value > 0\n"


@final
class NoPartialTypeIs(Rule):
    id = "no-partial-type-is"
    code = "SARJ512"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="TypeIs must not reject a value belonging to its declared target type.",
        rationale=(
            "TypeIs narrows both branches. A positive-int or non-empty-container filter can return false for a valid "
            "member of its target type, making callers incorrectly exclude that type in the false branch."
        ),
        remediation=(
            "Return bool for a value filter. Review both branches at each call site because bool does not narrow "
            "the argument. If callers need narrowing, check the type separately with isinstance or a TypeIs "
            "predicate that recognizes exactly the target values, then apply the value filter."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks undecorated, non-generic module functions with one parameter and one return, optionally after a docstring.",
            "Requires an import-proven TypeIs target and a concrete builtin member demonstrably rejected by a direct predicate or by a builtin isinstance check followed by one predicate.",
            "Targets are builtin int, str, bytes, bool and parameterized list, dict or set. Scalar comparisons use same-kind literals; length comparisons prove rejection of the valid empty member only. A conjunct not isinstance(parameter, bool) is reported for a builtin int target or a union with a builtin int member because it rejects True.",
            "Direct bool conversion rejects the valid falsey member. Unary not is checked only for scalar targets with an inhabited truthy member. Direct ordering or length comparisons require an exact matching builtin input annotation; equality comparisons use a concrete same-kind witness. Raw parameter returns are checked only when proven bool.",
            "Also checks bounded, import-proven string Literal targets with exact builtin str or object input: a bool constant or equality/inequality comparison must reject an actual declared literal. Single-literal total equality predicates remain valid.",
            "Input union analysis is iterative and bounded to 256 nodes. Constrained inputs, other target unions, aliases, subclasses, custom refinements, helper calls, decorated functions and complex predicates are not inferred. TypeGuard may intentionally be partial and is excluded.",
            "Visible shadowing, wildcard imports and namespace mutation abstain conservatively. There is no autofix because changing TypeIs affects both branches at callers.",
            "Repeated top-level function definition names are excluded because overloads can expose a more constrained public input than the implementation annotation.",
        ),
        examples={
            "positive-is-not-all-integers": RuleExample(
                title="Zero is still an integer in the false branch",
                outcome=ExampleOutcome.MATCH,
                files={"app/guards.py": _BAD},
                focus_path="app/guards.py",
                expected_count=1,
                public=True,
            ),
            "positive-value-filter": RuleExample(
                title="Return bool to filter for positive integers",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/guards.py": _GOOD},
                focus_path="app/guards.py",
                expected_count=0,
                public=True,
            ),
            "declared-literal-rejected": RuleExample(
                scenario="string-literal-domain",
                title="Every declared literal belongs to the TypeIs target",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/guards.py": "from typing import Literal, TypeIs\ndef is_selected(value: str) -> TypeIs[Literal['red', 'blue']]:\n    return value == 'red'\n"
                },
                focus_path="app/guards.py",
                expected_count=1,
                public=True,
            ),
            "total-literal-equality": RuleExample(
                scenario="string-literal-domain",
                title="Equality recognizes every member of a singleton target",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/guards.py": "from typing import Literal, TypeIs\ndef is_selected(value: str) -> TypeIs[Literal['red']]:\n    return value == 'red'\n"
                },
                focus_path="app/guards.py",
                expected_count=0,
                public=True,
            ),
            "truthiness-is-not-text-membership": RuleExample(
                scenario="truthiness-value-filter",
                title="Truthiness can accept integers and reject the empty string",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/guards.py": "from typing import TypeIs\ndef is_text(value: object) -> TypeIs[str]:\n    return bool(value)\n"
                },
                focus_path="app/guards.py",
                expected_count=1,
                public=True,
            ),
            "truthiness-bool-value-filter": RuleExample(
                scenario="truthiness-value-filter",
                title="A value filter can return an ordinary bool",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/guards.py": "def is_truthy(value: object) -> bool:\n    return bool(value)\n"},
                focus_path="app/guards.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or "TypeIs" not in context.symbol_source
            or guard_symbols_ambiguous(context, _BUILTINS, typing_symbols=_TYPING_SYMBOLS)
        ):
            return []
        findings: list[Diagnostic] = []
        unique_names = unique_guard_function_names(context)
        for node in context.tree.body:
            if not isinstance(node, ast.FunctionDef) or node.name not in unique_names:
                continue
            statement = _partial_return(node, context)
            if statement is None or context.suppressions.is_suppressed(statement.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    message="TypeIs rejects a valid target member, making false-branch narrowing unsound; use bool for a value filter, or validate accepted values and reserve TypeGuard for sound partial recognition.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _partial_return(function: ast.FunctionDef, context: PythonFileContext) -> ast.Return | None:
    match function, (*function.args.posonlyargs, *function.args.args):
        case ast.FunctionDef(
            decorator_list=[], type_params=[], args=ast.arguments(kwonlyargs=[], vararg=None, kwarg=None)
        ), (parameter,):
            pass
        case _:
            return None
    annotation = function.returns
    if not isinstance(annotation, ast.Subscript) or not context.module_imports.resolves(
        annotation.value, sources=TYPING_SOURCES, symbol="TypeIs"
    ):
        return None
    statement = _single_return(function)
    if statement is None:
        return None
    if (literals := _string_literal_domain(annotation.slice, context.module_imports)) is not None:
        return statement if _partial_literal_expression(statement.value, parameter, literals, context) else None
    match statement.value:
        case ast.BoolOp(op=ast.And(), values=values) if (
            _input_admits(parameter.annotation, "int", context.module_imports)
            and any(
                isinstance(value, ast.UnaryOp)
                and isinstance(value.op, ast.Not)
                and _checks_target(value.operand, parameter.arg, "bool", context.imports)
                for value in values
            )
            and any(
                builtin_guard_symbol(member, context.module_imports, _BUILTINS) == "int"
                for member in _union_members(annotation.slice, context.module_imports)
            )
        ):
            return statement
        case _:
            pass
    kind = _target_kind(annotation.slice, context.module_imports)
    if kind is None or not _input_admits(parameter.annotation, kind, context.module_imports):
        return None
    return statement if _partial_expression(statement.value, parameter, kind, context) else None


def _single_return(function: ast.FunctionDef) -> ast.Return | None:
    body = executable_body(function)
    return body[0] if len(body) == 1 and isinstance(body[0], ast.Return) else None


def _string_literal_domain(node: ast.expr, imports: ImportIndex) -> frozenset[str] | None:
    if not isinstance(node, ast.Subscript) or not imports.resolves(
        node.value, sources=TYPING_SOURCES, symbol="Literal"
    ):
        return None
    members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if len(members) > _MAX_LITERAL_MEMBERS or not all(
        isinstance(member, ast.Constant) and isinstance(member.value, str) for member in members
    ):
        return None
    return frozenset(
        member.value for member in members if isinstance(member, ast.Constant) and isinstance(member.value, str)
    )


def _partial_literal_expression(
    node: ast.expr | None, parameter: ast.arg, literals: frozenset[str], context: PythonFileContext
) -> bool:
    if builtin_guard_symbol(parameter.annotation, context.module_imports, _BUILTINS) not in {"str", "object"}:
        return False
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And) and len(node.values) == _PAIR_ARITY:
        check, predicate = node.values
        if not _checks_target(check, parameter.arg, "str", context.imports):
            return False
        node = predicate
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return not node.value and bool(literals)
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        return False
    op = node.ops[0]
    left, right = node.left, node.comparators[0]
    if isinstance(op, (ast.In, ast.NotIn)) and isinstance(left, ast.Name) and left.id == parameter.arg:
        if (members := _string_literal_container(right)) is None:
            return False
        return any((value in members) is isinstance(op, ast.NotIn) for value in literals)
    if not isinstance(op, (ast.Eq, ast.NotEq)):
        return False
    bound = _oriented_equality_literal(left, right, parameter.arg)
    return isinstance(bound, str) and any(_comparison(value, op, bound) is False for value in literals)


def _string_literal_container(node: ast.expr) -> frozenset[str] | None:
    match node:
        case ast.Set(elts=elts) | ast.Tuple(elts=elts) | ast.List(elts=elts):
            pass
        case _:
            return None
    if len(elts) > _MAX_LITERAL_MEMBERS or not all(
        isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in elts
    ):
        return None
    return frozenset(elt.value for elt in elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str))


def _oriented_equality_literal(left: ast.expr, right: ast.expr, parameter: str) -> int | str | bytes | bool | None:
    if isinstance(left, ast.Name) and left.id == parameter:
        return _literal(right)
    if isinstance(right, ast.Name) and right.id == parameter:
        return _literal(left)
    return None


def _partial_expression(node: ast.expr | None, parameter: ast.arg, kind: str, context: PythonFileContext) -> bool:
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And) and len(node.values) == _PAIR_ARITY:
        check, predicate = node.values
        return _checks_target(check, parameter.arg, kind, context.imports) and _rejects_member(
            predicate, parameter.arg, kind, context.imports
        )
    if _rejects_truthiness(node, parameter.arg, kind, context.imports):
        return not isinstance(node, ast.Name) or _target_kind(parameter.annotation, context.module_imports) == "bool"
    if not isinstance(node, ast.Compare):
        return False
    same_input = _target_kind(parameter.annotation, context.module_imports) == kind
    equality = (
        len(node.ops) == 1
        and isinstance(node.ops[0], (ast.Eq, ast.NotEq))
        and _oriented_equality_literal(node.left, node.comparators[0], parameter.arg) is not None
    )
    return (same_input or equality) and _rejects_member(node, parameter.arg, kind, context.imports)


def _target_kind(node: ast.expr | None, imports: ImportIndex) -> str | None:
    if isinstance(node, ast.Subscript):
        kind = builtin_guard_symbol(node.value, imports, _BUILTINS)
        return kind if kind in _CONTAINERS else None
    kind = builtin_guard_symbol(node, imports, _BUILTINS)
    return kind if kind in _SCALARS else None


def _input_admits(node: ast.expr | None, kind: str, imports: ImportIndex) -> bool:
    return any(
        builtin_guard_symbol(current, imports, _BUILTINS) == "object" or _target_kind(current, imports) == kind
        for current in _union_members(node, imports)
    )


def _union_members(node: ast.expr | None, imports: ImportIndex) -> Iterator[ast.expr]:
    pending = [node] if node is not None else []
    inspected = 0
    while pending and inspected < _MAX_INPUT_NODES:
        current = pending.pop()
        inspected += 1
        match current:
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                pending.extend((right, left))
            case ast.Subscript(value=value, slice=slice_node) if imports.resolves(
                value, sources=TYPING_SOURCES, symbol="Optional"
            ):
                pending.append(slice_node)
            case ast.Subscript(value=value, slice=slice_node) if imports.resolves(
                value, sources=TYPING_SOURCES, symbol="Union"
            ):
                members = slice_node.elts if isinstance(slice_node, ast.Tuple) else [slice_node]
                pending.extend(reversed(members))
            case _:
                yield current


def _checks_target(node: ast.expr, parameter: str, kind: str, imports: ImportIndex) -> bool:
    match node:
        case ast.Call(func=func, args=[ast.Name(id=name), target], keywords=[]):
            return (
                name == parameter
                and builtin_guard_symbol(func, imports, _BUILTINS) == "isinstance"
                and builtin_guard_symbol(target, imports, _BUILTINS) == kind
            )
        case _:
            return False


def _rejects_member(node: ast.expr, parameter: str, kind: str, imports: ImportIndex) -> bool:
    if _rejects_truthiness(node, parameter, kind, imports):
        return True
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        return False
    left, op, right = node.left, node.ops[0], node.comparators[0]
    if (bound := _literal(right)) is None:
        if (bound := _literal(left)) is None or (op := _flip_comparison(op)) is None:
            return False
        left = right
    match left:
        case ast.Call(func=func, args=[ast.Name(id=name)], keywords=[]) if (
            name == parameter
            and builtin_guard_symbol(func, imports, _BUILTINS) == "len"
            and kind in _CONTAINERS | {"str", "bytes"}
            and type(bound) is int
        ):
            return _comparison(0, op, bound) is False
        case _:
            pass
    if not isinstance(left, ast.Name) or left.id != parameter or type(bound).__name__ != kind:
        return False
    candidates = [bound]
    match bound:
        case bool():
            candidates.extend((True, False))
        case int():
            candidates.extend((bound - 1, bound + 1))
        case str():
            candidates.extend(("", bound + "x"))
        case bytes():
            candidates.extend((b"", bound + b"x"))
    return any(_comparison(value, op, bound) is False for value in candidates)


def _flip_comparison(op: ast.cmpop) -> ast.cmpop | None:
    match op:
        case ast.Eq() | ast.NotEq():
            return op
        case ast.Lt():
            return ast.Gt()
        case ast.LtE():
            return ast.GtE()
        case ast.Gt():
            return ast.Lt()
        case ast.GtE():
            return ast.LtE()
        case _:
            return None


def _rejects_truthiness(node: ast.expr | None, parameter: str, kind: str, imports: ImportIndex) -> bool:
    match node:
        case ast.Call(func=func, args=[ast.Name(id=name)], keywords=[]):
            return name == parameter and builtin_guard_symbol(func, imports, _BUILTINS) == "bool"
        case ast.Name(id=name):
            return name == parameter and kind == "bool"
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=name)):
            return name == parameter and kind in _SCALARS
        case _:
            return False


def _literal(node: ast.expr) -> int | str | bytes | bool | None:
    match node:
        case ast.Constant() if isinstance(node.value, (int, str, bytes, bool)):
            return node.value
        case ast.UnaryOp() if (
            isinstance(node.op, (ast.USub, ast.UAdd))
            and isinstance(node.operand, ast.Constant)
            and type(node.operand.value) is int
        ):
            return -node.operand.value if isinstance(node.op, ast.USub) else node.operand.value
        case _:
            pass
    return None


def _comparison(left: int | str | bytes, op: ast.cmpop, right: int | str | bytes) -> bool | None:
    match op:
        case ast.Eq():
            return left == right
        case ast.NotEq():
            return left != right
        case ast.Is() | ast.IsNot() | ast.In() | ast.NotIn():
            return None
        case _:
            pass
    match left, right:
        case int(), int():
            return _ordered_comparison(left, op, right)
        case str(), str():
            return _ordered_comparison(left, op, right)
        case bytes(), bytes():
            return _ordered_comparison(left, op, right)
        case _:
            return None


def _ordered_comparison[T: (int, str, bytes)](left: T, op: ast.cmpop, right: T) -> bool | None:
    match op:
        case ast.Gt():
            return left > right
        case ast.GtE():
            return left >= right
        case ast.Lt():
            return left < right
        case ast.LtE():
            return left <= right
        case _:
            return None
