import ast
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import nodes
from sarj_python_lint.rules._ast_names import parameters_with_defaults
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import FastapiIndex


_MIN_COPIED: Final = 5
_MODELS_SINCE: Final = (0, 115)
_PROJECT: Final = '[project]\nname = "example"\nversion = "0.1"\ndependencies = ["fastapi>=0.115"]\n'


@final
class PreferQueryParameterModel(Rule):
    id = "prefer-query-parameter-model"
    code = "SARJ880"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Take a route's query parameters as one Pydantic model instead of copying them one by one.",
        rationale=(
            "A filter that is a route parameter, a keyword argument and a field of the store's input is written three "
            "times. Forget one copy of an optional filter and nothing fails: the API documents it, accepts it and "
            "returns unfiltered rows. Since FastAPI 0.115 a Pydantic model can hold all query parameters, with the "
            "same OpenAPI document and the same validation errors."
        ),
        remediation=(
            "Declare the parameters as fields of a Pydantic model, move the limits and descriptions from `Query()` to "
            "`Field()`, take `filters: Annotated[Filters, Query()]`, and pass the model on. Before FastAPI 0.157 the "
            "model must hold every query parameter of the route and of its dependencies: next to another query parameter, "
            "FastAPI looks for one parameter named `filters` and answers 422."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports a decorated FastAPI route when one call, or a dictionary inside its arguments, receives at least five of the route's `Query()` parameters unchanged: as `name=name`, as a positional argument or as `'name': name`.",
            "Only parameters with a visible `Query()` count: in the signature or in an alias of the same file. Parameters that FastAPI infers, imported aliases and routes added with add_api_route are not read.",
            "A parameter that the route assigns again, converts or renames on the way does not count.",
            "The nearest pyproject.toml must require FastAPI 0.115 or later. If it does not name FastAPI, the version in the nearest uv.lock counts.",
            "Tests, test support and generated files are not checked. There is no fix, because the new model needs a name and a place.",
        ),
        examples={
            "copied-filters": RuleExample(
                title="Each filter is written three times",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": (
                        "from typing import Annotated\n\n"
                        "from fastapi import APIRouter, Query\n\n"
                        "from store import OrderFilters, find_orders\n\n\n"
                        "router = APIRouter()\n\n\n"
                        '@router.get("/orders", status_code=200)\n'
                        "async def list_orders(\n"
                        "    status: Annotated[str | None, Query()] = None,\n"
                        "    country: Annotated[str | None, Query()] = None,\n"
                        "    customer: Annotated[str | None, Query()] = None,\n"
                        "    search: Annotated[str | None, Query(max_length=100)] = None,\n"
                        "    limit: Annotated[int, Query(ge=1, le=100)] = 50,\n"
                        ") -> list[str]:\n"
                        "    filters = OrderFilters(\n"
                        "        status=status, country=country, customer=customer, search=search, limit=limit\n"
                        "    )\n"
                        "    return await find_orders(filters)\n"
                    ),
                    "pyproject.toml": _PROJECT,
                },
                focus_path="api.py",
                expected_count=1,
                public=True,
            ),
            "query-model": RuleExample(
                title="One model is the query string and the filter",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": (
                        "from typing import Annotated\n\n"
                        "from fastapi import APIRouter, Query\n"
                        "from pydantic import BaseModel, Field\n\n"
                        "from store import find_orders\n\n\n"
                        "class OrderFilters(BaseModel):\n"
                        "    status: str | None = None\n"
                        "    country: str | None = None\n"
                        "    customer: str | None = None\n"
                        "    search: str | None = Field(default=None, max_length=100)\n"
                        "    limit: int = Field(default=50, ge=1, le=100)\n\n\n"
                        "router = APIRouter()\n\n\n"
                        '@router.get("/orders", status_code=200)\n'
                        "async def list_orders(filters: Annotated[OrderFilters, Query()]) -> list[str]:\n"
                        "    return await find_orders(filters)\n"
                    ),
                    "pyproject.toml": _PROJECT,
                },
                focus_path="api.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not all(name in context.symbol_source for name in ("fastapi", "Query"))
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        index = context.fastapi
        found = [
            (route, call)
            for route in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if len(names := _query_parameters(route, index)) >= _MIN_COPIED
            and index.routes(route)
            and (call := _copying_call(route, names)) is not None
            and not context.suppressions.is_suppressed(route.lineno, self.code)
        ]
        if not found or not context.session.python_target.installs_minimum(context.path, "fastapi", _MODELS_SINCE):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=route.lineno,
                col=route.col_offset + 1,
                code=self.code,
                message=(
                    f"`{route.name}` copies its query parameters one by one into `{ast.unparse(call.func)}(...)`. Declare "
                    "them as fields of one Pydantic model and take it as `Annotated[Model, Query()]`."
                ),
                severity=Severity.WARNING,
            )
            for route, call in found
        ]


def _query_parameters(route: ast.FunctionDef | ast.AsyncFunctionDef, index: FastapiIndex) -> frozenset[str]:
    return frozenset(
        parameter.arg
        for parameter, default in parameters_with_defaults(route.args)
        if (default is not None and _is_query(default, index))
        or (
            (parts := index.annotated_parts(parameter.annotation)) is not None
            and any(_is_query(item, index) for item in parts.metadata)
        )
    )


def _is_query(node: ast.expr, index: FastapiIndex) -> bool:
    marker = index.marker(node)
    return marker is not None and marker.name == "Query"


def _copying_call(route: ast.FunctionDef | ast.AsyncFunctionDef, names: AbstractSet[str]) -> ast.Call | None:
    unchanged = names - {name.id for name in nodes(route, ast.Name) if not isinstance(name.ctx, ast.Load)}
    return next(
        (
            call
            for statement in route.body
            for call in nodes(statement, ast.Call)
            if len(_copied(call) & unchanged) >= _MIN_COPIED
        ),
        None,
    )


def _copied(call: ast.Call) -> frozenset[str]:
    copied = {argument.id for argument in call.args if isinstance(argument, ast.Name)}
    for keyword in call.keywords:
        if isinstance(keyword.value, ast.Name) and keyword.value.id == keyword.arg:
            copied.add(keyword.value.id)
    for argument in (*call.args, *(keyword.value for keyword in call.keywords)):
        if isinstance(argument, ast.Dict):
            copied.update(
                value.id
                for key, value in zip(argument.keys, argument.values, strict=True)
                if isinstance(key, ast.Constant) and isinstance(value, ast.Name) and key.value == value.id
            )
    return frozenset(copied)
