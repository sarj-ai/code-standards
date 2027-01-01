import ast
from typing import TYPE_CHECKING

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._fastapi import ScopedType, names_pydantic_model
from sarj_python_lint.rules._fastapi_parameter_fix import ParameterFixes


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import FastapiIndex, Route


def response_model_fix(
    context: PythonFileContext, function: ast.FunctionDef | ast.AsyncFunctionDef, route: Route
) -> tuple[Fix, ...]:
    model = function.returns
    if (
        not isinstance(model, ast.Name)
        or not _omits_the_model(route)
        or not _inspected_by_fastapi(function, context.fastapi)
        or not (fixes := ParameterFixes(context, function, (route,))).is_runtime_name(model)
        or not (names_pydantic_model(ScopedType(context.path, context.fastapi.tree, model)) or fixes.is_model(model))
    ):
        return ()
    keywords = route.decorator.keywords
    line, column = keywords[0].lineno, keywords[0].col_offset + 1
    return (
        Fix(
            "Declare the response model",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (TextEdit(line, column, line, column, f"response_model={model.id}, "),),
        ),
    )


def _omits_the_model(route: Route) -> bool:
    return bool(route.decorator.keywords) and "response_model" not in route.keywords


def _inspected_by_fastapi(function: ast.FunctionDef | ast.AsyncFunctionDef, index: FastapiIndex) -> bool:
    return {id(route.decorator) for route in index.routes(function)} == set(map(id, function.decorator_list))
