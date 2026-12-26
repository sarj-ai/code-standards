import ast
from collections import defaultdict
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import expression_root, root_name


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_PYTEST: Final = frozenset({"pytest", "pytest_asyncio"})


def is_inside(node: ast.AST, blocks: AbstractSet[ast.AST], context: PythonFileContext) -> bool:
    current = context.parents.get(node)
    while current is not None and current not in blocks:
        current = context.parents.get(current)
    return current is not None


def attempt_blocks(context: PythonFileContext) -> frozenset[ast.With | ast.AsyncWith]:
    return frozenset(_attempts(context))


def awaited_blocks(context: PythonFileContext) -> frozenset[ast.AST]:
    awaited: set[ast.AST] = {*context.nodes(ast.Lambda), *_attempts(context)}
    reads = _reads_by_name(context)
    pending = list(context.nodes(ast.FunctionDef, ast.AsyncFunctionDef))
    while passed_on := [function for function in pending if _is_passed_on(function, reads, awaited, context)]:
        awaited.update(passed_on)
        pending = [function for function in pending if function not in awaited]
    return frozenset(awaited)


def _attempts(context: PythonFileContext) -> Iterator[ast.With | ast.AsyncWith]:
    for loop in context.nodes(ast.For, ast.AsyncFor):
        names = {node.id for node in walk(loop.target) if isinstance(node, ast.Name)}
        for block in walk(loop):
            if isinstance(block, ast.With | ast.AsyncWith) and any(
                _manager_root(item.context_expr) in names for item in block.items
            ):
                yield block


def _manager_root(manager: ast.expr) -> str | None:
    while isinstance(manager, ast.Call):
        manager = manager.func
    return expression_root(manager)


def _reads_by_name(context: PythonFileContext) -> Mapping[str, Sequence[ast.expr]]:
    reads: defaultdict[str, list[ast.expr]] = defaultdict(list)
    for node in context.nodes(ast.Name, ast.Attribute):
        if isinstance(node.ctx, ast.Load):
            reads[node.id if isinstance(node, ast.Name) else node.attr].append(node)
    return reads


def _is_passed_on(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    reads: Mapping[str, Sequence[ast.expr]],
    awaited: AbstractSet[ast.AST],
    context: PythonFileContext,
) -> bool:
    owner = context.parents.get(function)
    decorators = [*function.decorator_list, *(owner.decorator_list if isinstance(owner, ast.ClassDef) else ())]
    return (
        function.name == "__call__"
        or not all(map(_is_a_pytest_mark, decorators))
        or any(
            not isinstance(call := context.parents.get(read), ast.Call)
            or call.func is not read
            or is_inside(read, awaited, context)
            for read in reads.get(function.name, ())
        )
    )


def _is_a_pytest_mark(decorator: ast.expr) -> bool:
    return root_name(decorator.func if isinstance(decorator, ast.Call) else decorator) in _PYTEST
