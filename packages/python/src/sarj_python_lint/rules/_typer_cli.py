import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._test_composition import call_arguments


if TYPE_CHECKING:
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._test_composition import Function


_MAX_APP_ALIAS_DEPTH = 32


def registered_typer_commands(facts: AnnotationOrigins) -> set[Function]:
    commands: set[Function] = set()
    for call in facts.context.nodes(ast.Call):
        if (
            facts.qualified(call.func, call) != "typer.run"
            or (arguments := call_arguments(call, ("function",))) is None
        ):
            continue
        callback = arguments.get("function")
        if not isinstance(callback, ast.Name):
            continue
        function = facts.provenance.binding(callback.id, call)
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            commands.add(function)
    for function in facts.context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if any(_command_decorator(decorator, facts) for decorator in function.decorator_list):
            commands.add(function)
    return commands


def is_typer_app(node: ast.expr, facts: AnnotationOrigins, *, seen: frozenset[ast.AST] = frozenset()) -> bool:
    if len(seen) >= _MAX_APP_ALIAS_DEPTH:
        return False
    if isinstance(node, ast.Call):
        return facts.qualified(node.func, node) == "typer.Typer"
    if not isinstance(node, ast.Name) or node.id in facts.provenance.mutated | facts.provenance.external_bindings:
        return False
    binding = facts.provenance.binding(node.id, node)
    if not isinstance(binding, ast.Name) or binding in seen:
        return False
    value = facts.provenance.assignment_value(binding, node)
    return value is not None and is_typer_app(value, facts, seen=seen | {binding})


def _command_decorator(node: ast.expr, facts: AnnotationOrigins) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"command", "callback"}
        and is_typer_app(node.func.value, facts)
    )
