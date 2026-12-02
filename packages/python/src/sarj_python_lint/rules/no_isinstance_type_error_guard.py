from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._comments import owned_statement_lists
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._type_guard_symbols import unique_guard_function_names


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_BAD = "def port(value: object) -> int:\n    if not isinstance(value, int):\n        raise TypeError(value)\n    return value\n"
_GOOD = "def port(value: int) -> int:\n    return value\n"
_VALUE = "Raising TypeError after a runtime type check signals a type that admits illegal values; declare the accepted type instead."
_PARAMETER = "Parameter '{}' admits values this type check rejects with TypeError; narrow its annotation to the accepted type so callers are checked statically."


@final
class NoIsinstanceTypeErrorGuard(Rule):
    id = "no-isinstance-type-error-guard"
    code = "SARJ619"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare the accepted type instead of raising TypeError after an isinstance check.",
        rationale="A runtime type guard that raises TypeError means the signature admits values the code rejects; the contract is enforced by hand where type checkers cannot see it.",
        remediation="Narrow the parameter, attribute or return type so callers cannot pass the rejected value, parse untrusted input once at the boundary into a typed model, and end exhaustive type dispatch with assert_never.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports a builtin TypeError raised as the last statement of a type check's failure branch, where the check is isinstance, issubclass, a type() identity comparison or a uniquely named TypeGuard or TypeIs function in the same module: the body of a negated check, the else branch of a positive check or the statement after it, allowing one assignment between, or a wildcard case after class patterns.",
            "Generated sources are not reported.",
        ),
        examples=(
            RuleExample(
                example_id="runtime-type-guard",
                title="A parameter accepts a type the function rejects",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/ports.py", _BAD),),
                focus_path=PurePosixPath("app/ports.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="declared-type",
                title="The signature admits only the accepted type",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/ports.py", _GOOD),),
                focus_path=PurePosixPath("app/ports.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if (
            "TypeError" not in context.symbol_source
            or context.generated
            or tree is None
            or not context.imports.builtin_is_unshadowed("TypeError")
        ):
            return []
        probes = _probes(context)
        guards = {
            branch[-1]: statement
            for node in ast.walk(tree)
            for statements in owned_statement_lists(node)
            for index, statement in enumerate(statements)
            if (branch := _failure_branch(statement, _fallthrough(statements[index + 1 : index + 3]), probes))
            and _raises_type_error(branch[-1])
        }
        return sorted(
            (
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=_PARAMETER.format(parameter)
                    if (parameter := _guarded_parameter(guard, context, probes))
                    else _VALUE,
                )
                for statement, guard in guards.items()
                if not context.suppressions.is_suppressed(statement.lineno, self.code)
            ),
            key=lambda finding: (finding.line, finding.col),
        )


def _guarded_parameter(guard: ast.stmt, context: PythonFileContext, probes: frozenset[str]) -> str | None:
    function = context.parents.get(guard)
    while function is not None and not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        function = context.parents.get(function)
    if function is None:
        return None
    rebound = {node.id for node in ast.walk(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    parameters = {node.arg for node in ast.walk(function.args) if isinstance(node, ast.arg)} - rebound
    return min(_subjects(guard, probes) & parameters, default=None)


def _subjects(guard: ast.stmt, probes: frozenset[str]) -> set[str]:
    match guard:
        case ast.Match(subject=ast.Name(id=name)):
            return {name}
        case ast.If(test=test):
            return {subject for node in ast.walk(test) if (subject := _probed_name(node, probes))}
        case _:
            return set()


def _probed_name(node: ast.AST, probes: frozenset[str]) -> str | None:
    match node:
        case ast.Call(func=ast.Name(id=probe), args=[ast.Name(id=name), *_]) if probe in probes:
            return name
        case _:
            return None


def _probes(context: PythonFileContext) -> frozenset[str]:
    declared = "TypeGuard" in context.symbol_source or "TypeIs" in context.symbol_source
    unique = unique_guard_function_names(context) if declared else frozenset[str]()
    guards = {
        function.name
        for function in context.nodes(ast.FunctionDef)
        if function.name in unique
        and isinstance(function.returns, ast.Subscript)
        and context.module_imports.resolved_symbol(function.returns.value, sources=TYPING_SOURCES)
        in {"TypeGuard", "TypeIs"}
    }
    builtins = {name for name in ("isinstance", "issubclass", "type") if context.imports.builtin_is_unshadowed(name)}
    return frozenset(guards | builtins)


def _fallthrough(following: list[ast.stmt]) -> list[ast.stmt]:
    match following:
        case [ast.Assign(), ast.Raise()]:
            return following
        case _:
            return following[:1]


def _failure_branch(statement: ast.stmt, following: list[ast.stmt], probes: frozenset[str]) -> list[ast.stmt]:
    match statement:
        case ast.If(test=test, body=body, orelse=orelse):
            polarities = _probe_polarities(test, probes)
            if False in polarities:
                return body
            if True not in polarities:
                return []
            if not orelse:
                return following if isinstance(body[-1], ast.Return | ast.Raise | ast.Continue | ast.Break) else []
            while len(orelse) == 1 and isinstance(orelse[0], ast.If):
                orelse = orelse[0].orelse
            return orelse
        case ast.Match(cases=[*cases, ast.match_case(pattern=ast.MatchAs(pattern=None), guard=None, body=body)]) if any(
            isinstance(node, ast.MatchClass) for case in cases for node in ast.walk(case.pattern)
        ):
            return body
        case _:
            return []


def _probe_polarities(test: ast.expr, probes: frozenset[str]) -> set[bool]:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return {not polarity for polarity in _probe_polarities(operand, probes)}
        case ast.BoolOp(values=values):
            return set[bool]().union(*(_probe_polarities(value, probes) for value in values))
        case ast.Call(func=ast.Name(id=name)) if name in probes and name != "type":
            return {True}
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="type")), ops=[ast.Is() | ast.Eq() | ast.IsNot() | ast.NotEq() as op]
        ) if "type" in probes:
            return {isinstance(op, ast.Is | ast.Eq)}
        case _:
            return set()


def _raises_type_error(statement: ast.stmt) -> bool:
    match statement:
        case ast.Raise(exc=ast.Name(id="TypeError") | ast.Call(func=ast.Name(id="TypeError"))):
            return True
        case _:
            return False
