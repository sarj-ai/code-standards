import ast
from collections import Counter
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import own_scope, walk as walk_ast
from sarj_python_lint.rules._closed_helpers import drops_result
from sarj_python_lint.rules._public_defaults import (
    CallerSearch,
    calls_in_own_module,
    public_functions,
    repository_callers,
    stable_functions,
)
from sarj_python_lint.rules._unread_results import awaited, returns_a_value


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._private_default_edits import Function


def unread_public_results(context: PythonFileContext) -> list[Function]:
    functions = [
        function
        for function in public_functions(context)
        if returns_a_value(function, context) and _has_a_result_of_its_own(function)
    ]
    own = calls_in_own_module(functions, context)
    candidates = [
        function
        for function in functions
        if function.name in own and all(drops_result(function, call, context.parents) for call in own[function.name])
    ]
    if not candidates:
        return []
    found = repository_callers(context.session).calls(context.path, candidates, own, search=CallerSearch.ONLY_DROPPED)
    return stable_functions([function for function in candidates if function.name in found], context)


def _has_a_result_of_its_own(function: Function) -> bool:
    return not all(
        map(_is_passive, (node for node in own_scope(function) if isinstance(node, ast.stmt)))
    ) and not _returns_what_its_work_gave(function)


def _is_passive(statement: ast.stmt) -> bool:
    match statement:
        case ast.Return() | ast.If() | ast.Expr(value=ast.Constant()) | ast.AnnAssign(target=ast.Name()):
            return True
        case ast.Assign(targets=targets, value=value):
            return not isinstance(value, ast.Await) and all(isinstance(target, ast.Name) for target in targets)
        case _:
            return False


def _returns_what_its_work_gave(function: Function) -> bool:
    results = [node.value for node in own_scope(function) if isinstance(node, ast.Return) and node.value is not None]
    names = {result.id for result in results if isinstance(result, ast.Name)}
    others = {ast.dump(result): result for result in results if not isinstance(result, ast.Name)}
    return (
        len(others) <= 1
        and not any(isinstance(node, ast.Name) for result in others.values() for node in walk_ast(result))
        and names <= _filled_by_calls(function)
    )


def _filled_by_calls(function: Function) -> set[str]:
    from_calls = Counter(
        name
        for node in own_scope(function)
        if isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(awaited(node.value), ast.Call)
        for name in _names_written(walk_ast(node))
    )
    written = Counter(_names_written(own_scope(function)))
    return {name for name, count in from_calls.items() if count == written[name]}


def _names_written(scope: Iterable[ast.AST]) -> Iterator[str]:
    return (node.id for node in scope if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store))
