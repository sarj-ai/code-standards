from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_TRIVIAL = frozenset({-2, -1, 0, 1, 2})
_TIMING_CALLS = frozenset(
    {
        "asyncio.sleep",
        "asyncio.timeout",
        "asyncio.timeout_at",
        "asyncio.wait_for",
        "time.sleep",
        "anyio.sleep",
        "anyio.fail_after",
        "anyio.move_on_after",
        "trio.sleep",
        "trio.fail_after",
        "trio.move_on_after",
    }
)
_FACTOR_OPERATIONS = (ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.LShift, ast.RShift)
_UNIT_FACTORS = frozenset({60, 100, 1000, 1024, 3600, 86_400, 1_000_000, 1_000_000_000})
_UNIT_TOKENS = frozenset(
    {
        "ms",
        "millis",
        "milliseconds",
        "s",
        "sec",
        "seconds",
        "minutes",
        "hours",
        "days",
        "pct",
        "percent",
        "bytes",
        "kb",
        "mb",
        "gb",
        "kib",
        "mib",
        "gib",
    }
)
_VALUE_CONVERSIONS = frozenset({"abs", "float", "int", "max", "min", "round"})


@final
class NoMagicArithmetic(Rule):
    id = "no-magic-arithmetic"
    code = "SARJ570"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Name nontrivial numeric factors and operational limits.",
        rationale="Unnamed conversion factors, frame sizes and timing limits hide units and can drift across related operations.",
        remediation="Extract a meaningfully named constant or use validated configuration. Reuse an existing constant when it represents the same unit or limit.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Complements Ruff PLR2004, which owns comparisons. Reviews nontrivial numeric literals in runtime multiply/divide/modulo/power/shift operations, slices, builtin range calls and import-proven sleep/timeout calls.",
            "Named uppercase constant definitions, function and field defaults, trivial -2 through 2, ordinary positional indexes, round precision, tests and generated sources are excluded. Floats other than the trivial values remain review candidates.",
            "The rule does not infer an intended constant name, replace mathematically meaningful parameters automatically, or claim a correctness defect. Open scientific formulas can retain a reasoned local exception.",
            "Sequence repetition such as '=' * 80 and a standard unit factor in a multiply/divide whose operand, assignment target, keyword or returning function name ends with a unit token are excluded.",
            "Numeric spelling is independently owned by numeric-literal-separators; arithmetic review never changes a value.",
        ),
        examples={
            "undeclared-domain": RuleExample(
                title="The contract is implicit",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": "def normalize(sample):\n    return sample / 32768\n"},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "declared-domain": RuleExample(
                title="The contract is explicit",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "PCM16_SCALE = 32_768\ndef normalize(sample):\n    return sample / PCM16_SCALE\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "unit-unnamed": RuleExample(
                title="The converted unit is unnamed",
                scenario="unit-conversion",
                outcome=ExampleOutcome.MATCH,
                files={"app/timing.py": "def budget(delay: float) -> int:\n    return int(delay * 1000)\n"},
                focus_path="app/timing.py",
                expected_count=1,
                public=True,
            ),
            "unit-named": RuleExample(
                title="The converted unit is named at the use site",
                scenario="unit-conversion",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/timing.py": "def budget_ms(delay: float) -> int:\n    return int(delay * 1000)\n"},
                focus_path="app/timing.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        call_signal = any(
            symbol in context.symbol_source
            for symbol in ("range", "sleep", "timeout", "wait_for", "fail_after", "move_on_after")
        )
        facts = AnnotationOrigins(context) if call_signal else None
        return [
            Diagnostic(
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                "Name this numeric factor or operational limit with its meaning and units, or use validated configuration.",
                severity=Severity.ERROR,
            )
            for node in context.nodes(ast.Constant)
            if type(node.value) in {int, float} and node.value not in _TRIVIAL
            if _runtime(node, context) and not _named_constant(node, context)
            if _operation_literal(node, context, facts)
            and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _operation_literal(node: ast.expr, context: PythonFileContext, facts: AnnotationOrigins | None) -> bool:
    parent = context.parents.get(node)
    if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.USub | ast.UAdd):
        parent = context.parents.get(parent)
    match parent:
        case ast.BinOp(op=ast.Mult(), left=left, right=right) if _sequence(left) or _sequence(right):
            return False
        case ast.BinOp(op=ast.Mult() | ast.Div() | ast.FloorDiv(), left=left, right=right) if _unit_factor(node) and (
            _unit_operand(right if left is node else left) or _unit_use(parent, context)
        ):
            return False
        case ast.BinOp(op=operation) | ast.AugAssign(op=operation):
            return isinstance(operation, _FACTOR_OPERATIONS)
        case ast.Slice():
            return True
        case ast.Call(func=function) if facts is not None:
            return facts.builtin(function, "range", parent) or facts.qualified(function, parent) in _TIMING_CALLS
        case _:
            return False


def _unit_factor(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=int() | float() as value):
            return value in _UNIT_FACTORS
        case _:
            return False


def _sequence(operand: ast.expr) -> bool:
    match operand:
        case ast.JoinedStr() | ast.List() | ast.Tuple() | ast.Constant(value=str() | bytes()):
            return True
        case _:
            return False


def _unit_name(name: str) -> bool:
    return name.lower().rsplit("_", 1)[-1] in _UNIT_TOKENS


def _unit_operand(operand: ast.expr) -> bool:
    match operand:
        case ast.Call(func=ast.Attribute(attr="total_seconds"), args=[]):
            return True
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _unit_name(name)
        case _:
            return False


def _unit_use(expression: ast.expr, context: PythonFileContext) -> bool:
    current: ast.AST = expression
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.keyword(arg=str() as name):
                return _unit_name(name)
            case ast.Assign(targets=targets):
                return all(_unit_operand(target) for target in targets)
            case ast.AnnAssign(target=target) | ast.AugAssign(target=target):
                return _unit_operand(target)
            case ast.Return():
                return _unit_name(_function_name(parent, context))
            case ast.Call(func=ast.Name(id=name)) if name in _VALUE_CONVERSIONS:
                pass
            case ast.BinOp() | ast.UnaryOp() | ast.IfExp() | ast.ListComp() | ast.GeneratorExp():
                pass
            case _:
                return False
        current = parent
    return False


def _function_name(node: ast.AST, context: PythonFileContext) -> str:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
        current = context.parents.get(current)
    return "" if current is None else current.name


def _runtime(node: ast.AST, context: PythonFileContext) -> bool:
    current = node
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return current in parent.body
            case ast.Lambda():
                return current is parent.body
            case ast.ClassDef():
                return False
            case _:
                pass
        current = parent
    return False


def _named_constant(node: ast.AST, context: PythonFileContext) -> bool:
    current = context.parents.get(node)
    while current is not None:
        match current:
            case ast.Assign(targets=targets):
                return all(isinstance(target, ast.Name) and target.id.isupper() for target in targets)
            case ast.AnnAssign(target=target):
                return isinstance(target, ast.Name) and target.id.isupper()
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Module():
                return False
            case _:
                pass
        current = context.parents.get(current)
    return False
