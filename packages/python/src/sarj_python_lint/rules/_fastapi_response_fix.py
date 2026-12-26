import ast
from typing import TYPE_CHECKING

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._fastapi import ScopedType, names_pydantic_model
from sarj_python_lint.rules._fastapi_parameter_fix import ParameterFixes


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route


def response_model_fix(
    context: PythonFileContext, function: ast.FunctionDef | ast.AsyncFunctionDef, route: Route
) -> tuple[Fix, ...]:
    model = function.returns
    keywords = route.decorator.keywords
    if (
        not isinstance(model, ast.Name)
        or not keywords
        or "response_model" in route.keywords
        or not ParameterFixes(context, function, (route,)).is_runtime_name(model)
        or not names_pydantic_model(ScopedType(context.path, context.fastapi.tree, model))
    ):
        return ()
    line, column = keywords[0].lineno, keywords[0].col_offset + 1
    return (
        Fix(
            "Declare the response model",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (TextEdit(line, column, line, column, f"response_model={model.id}, "),),
        ),
    )
