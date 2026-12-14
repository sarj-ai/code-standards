from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import assigned_values


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint.rules._imports import ImportIndex


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
_NON_UNIT_MARKS = frozenset({"benchmark", "lto", "lto_judge", "skip", "skipif", "xfail"})


def collected_tests(statements: Sequence[ast.stmt]) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    for statement in statements:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if statement.name.startswith("test"):
                yield statement
            case ast.ClassDef() if statement.name.startswith("Test"):
                yield from collected_tests(statement.body)
            case _:
                pass


_BENCHMARK = "benchmark"


def uses_benchmark_fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = node.args
    declared = any(arg.arg == _BENCHMARK for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs))
    return declared and any(isinstance(child, ast.Name) and child.id == _BENCHMARK for child in walk(node))


def has_benchmark_marker(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(_decorator_attr(dec) == _BENCHMARK for dec in node.decorator_list)


def _decorator_attr(dec: ast.expr) -> str | None:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if not isinstance(target, ast.Attribute):
        return None
    parent = target.value
    if isinstance(parent, ast.Attribute) and parent.attr == "mark":
        return target.attr
    return None


def _opts_out(statements: Sequence[ast.stmt]) -> bool:
    return any(
        isinstance(target, ast.Name)
        and target.id == "__test__"
        and (not isinstance(value, ast.Constant) or value.value is not True)
        for target, value in assigned_values(statements)
    )


def _scope_marks(statements: Sequence[ast.stmt], imports: ImportIndex) -> bool:
    for target, value in assigned_values(statements):
        if isinstance(target, ast.Name) and target.id == "pytestmark":
            marks = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
            if not _safe_marks(marks, imports):
                return False
    return True


def _disabled_tests(statements: Sequence[ast.stmt]) -> frozenset[str]:
    return frozenset(
        ast.unparse(target.value)
        for target, value in assigned_values(statements)
        if (
            isinstance(target, ast.Attribute)
            and target.attr == "__test__"
            and (not isinstance(value, ast.Constant) or value.value is not True)
        )
    )


def _safe_marks(decorators: Sequence[ast.expr], imports: ImportIndex) -> bool:
    for decorator in decorators:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        qualified = imports.resolved_qualified_name(target)
        if qualified is None or not qualified.startswith("pytest.mark."):
            return False
        if qualified.rsplit(".", 1)[-1] in _NON_UNIT_MARKS:
            return False
    return True


def collected_unit_tests(tree: ast.Module, imports: ImportIndex) -> Iterator[_Function]:
    if _opts_out(tree.body) or not _scope_marks(tree.body, imports):
        return
    disabled = _disabled_tests(tree.body)
    for statement in tree.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _test_function(statement, disabled, imports):
                yield statement
        elif isinstance(statement, ast.ClassDef) and statement.name not in disabled and _test_class(statement, imports):
            yield from _class_tests(statement, disabled, imports)


def _class_tests(node: ast.ClassDef, disabled: frozenset[str], imports: ImportIndex) -> Iterator[_Function]:
    class_disabled = _disabled_tests(node.body) | frozenset(
        name.removeprefix(f"{node.name}.") for name in disabled if name.startswith(f"{node.name}.")
    )
    for child in node.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and _test_function(
            child, class_disabled, imports
        ):
            yield child


def _test_function(node: _Function, disabled: frozenset[str], imports: ImportIndex) -> bool:
    return node.name.startswith("test_") and node.name not in disabled and _safe_marks(node.decorator_list, imports)


def _test_class(node: ast.ClassDef, imports: ImportIndex) -> bool:
    if not node.name.startswith("Test") or node.bases or node.keywords or _opts_out(node.body):
        return False
    if any(
        isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name in {"__init__", "__new__"}
        for child in node.body
    ):
        return False
    return _safe_marks(node.decorator_list, imports) and _scope_marks(node.body, imports)


def dunder_test_owner(node: ast.expr) -> str | None:
    if isinstance(node, ast.Attribute) and node.attr == "__test__" and isinstance(node.value, ast.Name):
        return node.value.id
    return None
