import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import has_own_yield, own_scope
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._closed_helpers import dynamic_namespace
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._unread_results import call_result, private_functions, references_to, without_other_uses


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._private_default_edits import Function


_SEVERAL: Final = 2


def constant_results(context: PythonFileContext) -> Mapping[Function, str]:
    if is_test_path(context.path) or is_test_support_path(context.path):
        return {}
    constants = {
        function: constant
        for function in private_functions(context)
        if (constant := _constant_result(function)) is not None
    }
    if not constants or dynamic_namespace(context):
        return {}
    references = references_to(context, frozenset(function.name for function in constants))
    found = [function for function in constants if _is_read(function, references[function.name], context)]
    return {function: constants[function] for function in without_other_uses(found, context)}


def _constant_result(function: Function) -> str | None:
    returns = [node.value for node in own_scope(function) if isinstance(node, ast.Return)]
    if len(returns) < _SEVERAL or not _always_leaves(function.body) or has_own_yield(function):
        return None
    match list(set(map(_constant, returns))):
        case [str(constant)]:
            return constant
        case _:
            return None


def _constant(value: ast.expr | None) -> str | None:
    match value:
        case ast.Constant() | ast.UnaryOp(op=ast.USub(), operand=ast.Constant()) if not is_none(value):
            return ast.unparse(value)
        case _:
            return None


def _always_leaves(body: list[ast.stmt]) -> bool:
    pending = [body]
    while pending:
        match pending.pop():
            case [*_, ast.Return() | ast.Raise()]:
                pass
            case [*_, ast.If(body=then, orelse=otherwise)]:
                pending += [then, otherwise]
            case [*_, ast.Try(body=tried, handlers=handlers, orelse=otherwise)]:
                pending += [otherwise or tried, *(handler.body for handler in handlers)]
            case [*_, ast.Match(cases=[*cases, ast.match_case(pattern=ast.MatchAs(pattern=None), guard=None) as last])]:
                pending += [case.body for case in (*cases, last)]
            case _:
                return False
    return True


def _is_read(function: Function, references: Sequence[ast.expr], context: PythonFileContext) -> bool:
    inside = range(function.lineno, (function.end_lineno or function.lineno) + 1)
    results = {reference: call_result(reference, function, context) for reference in references}
    return None not in results.values() and any(
        reference.lineno not in inside and result is not None and not isinstance(context.parents.get(result), ast.Expr)
        for reference, result in results.items()
    )
