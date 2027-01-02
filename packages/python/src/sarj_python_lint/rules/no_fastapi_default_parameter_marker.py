import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_ANNOTATED_SINCE: Final = (0, 95)
_DOCUMENTATION_EXAMPLE_DIR_NAMES: Final = frozenset({"docs_src"})
_FASTAPI_MARKER_MODULES: Final = frozenset({"fastapi", "fastapi.params", "fastapi.param_functions"})
_FASTAPI_SUBMODULES: Final = frozenset({"fastapi.params", "fastapi.param_functions"})
_FASTAPI_MARKERS: Final = frozenset(
    {"Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security"}
)
_PREFILTER_MARKERS: Final = ("Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security")
_PROJECT: Final = '[project]\nname = "example"\nversion = "0.1"\ndependencies = ["fastapi>=0.95"]\n'

_BAD_DEPENDENCY: Final = (
    "from fastapi import Depends\n\n\n"
    "def get_current_user() -> str:\n"
    '    return "alice"\n\n\n'
    "async def require_admin(user: str = Depends(get_current_user)) -> str:\n"
    "    return user\n"
)
_GOOD_DEPENDENCY: Final = (
    "from typing import Annotated\n\n"
    "from fastapi import Depends\n\n\n"
    "def get_current_user() -> str:\n"
    '    return "alice"\n\n\n'
    "async def require_admin(user: Annotated[str, Depends(get_current_user)]) -> str:\n"
    "    return user\n"
)
_BAD_ADD_API_ROUTE: Final = (
    "from fastapi import APIRouter, Form\n\n"
    "router = APIRouter()\n\n\n"
    "async def create_profile(enhance: bool = Form(default=False)) -> dict[str, bool]:\n"
    '    return {"enhance": enhance}\n\n\n'
    'router.add_api_route("/profiles", create_profile, methods=["POST"])\n'
)
_GOOD_ADD_API_ROUTE: Final = (
    "from typing import Annotated\n\n"
    "from fastapi import APIRouter, Form\n\n"
    "router = APIRouter()\n\n\n"
    "async def create_profile(enhance: Annotated[bool, Form()] = False) -> dict[str, bool]:\n"
    '    return {"enhance": enhance}\n\n\n'
    'router.add_api_route("/profiles", create_profile, methods=["POST"])\n'
)


@dataclass(frozen=True, slots=True)
class _DefaultedParameter:
    parameter: ast.arg
    default: ast.expr


@dataclass(frozen=True, slots=True)
class _MarkerDefaultHit:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    parameter: ast.arg
    default: ast.Call
    marker: str


@final
class NoFastapiDefaultParameterMarker(Rule):
    id = "no-fastapi-default-parameter-marker"
    code = "SARJ885"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Put FastAPI parameter and dependency markers inside Annotated instead of default argument values.",
        rationale=(
            "Since FastAPI 0.95, `Annotated[T, Depends(...)]` and `Annotated[T, Form()] = default` supersede putting "
            "FastAPI parameter or dependency markers in Python default values. A default marker such as "
            "`user: User = Depends(get_user)` or `enhance: bool = Form(default=False)` leaks a truthy "
            "`fastapi.params.*` sentinel object whenever the function is called directly in Python, hides missing "
            "arguments from type checkers, triggers `B008` suppressions, and cannot be shared as an `Annotated` "
            "alias. Visible decorated HTTP routes are already enforced by `SARJ094`, leaving FastAPI dependency "
            "functions, `add_api_route` handlers, WebSocket endpoints, and hidden routes uncovered."
        ),
        remediation=(
            "Move the FastAPI marker into `typing.Annotated` (for example `user: Annotated[User, Depends(get_user)]` "
            "or `enhance: Annotated[bool, Form()] = False`), drop any redundant `...` or `default=` inside the marker, "
            "and remove any `# noqa: B008` suppression that existed for the old default. Update direct Python callers "
            "if they relied on omitting the parameter."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports only import-proven calls to `Depends`, `Security`, `Query`, `Path`, `Header`, `Cookie`, "
                "`Body`, `Form`, or `File` from `fastapi`, `fastapi.params`, or `fastapi.param_functions` when used "
                "directly as a function or method parameter default. Modules with wildcard imports or shadowed "
                "non-top-level imports of the same symbol are skipped."
            ),
            (
                "Visible decorated HTTP routes are already checked by `SARJ094` (`fastapi-explicit-openapi-contract`) "
                "and are skipped here to avoid duplicate diagnostics. FastAPI dependency functions, `add_api_route` "
                "and `add_api_websocket_route` handlers, `@router.websocket` endpoints, hidden routes "
                "(`include_in_schema=False`), and class-based dependency `__init__` methods are checked."
            ),
            (
                "Applies only when the nearest `pyproject.toml` or `uv.lock` resolves FastAPI 0.95 or newer. Test "
                "files, test support files, `docs_src` examples, and generated files are excluded. No autofix is "
                "provided because removing a default marker changes the Python callable signature and parameter order."
            ),
        ),
        examples={
            "dependency-default-marker": RuleExample(
                title="FastAPI dependency uses Depends() as a Python default value",
                outcome=ExampleOutcome.MATCH,
                files={"deps.py": _BAD_DEPENDENCY, "pyproject.toml": _PROJECT},
                focus_path="deps.py",
                expected_count=1,
                public=True,
            ),
            "dependency-annotated-marker": RuleExample(
                title="FastAPI dependency declares Depends() inside Annotated",
                outcome=ExampleOutcome.NO_MATCH,
                files={"deps.py": _GOOD_DEPENDENCY, "pyproject.toml": _PROJECT},
                focus_path="deps.py",
                expected_count=0,
                public=True,
            ),
            "add-api-route-default-marker": RuleExample(
                title="add_api_route handler puts Form(default=...) in the default value",
                outcome=ExampleOutcome.MATCH,
                files={"routes.py": _BAD_ADD_API_ROUTE, "pyproject.toml": _PROJECT},
                focus_path="routes.py",
                expected_count=1,
                public=False,
            ),
            "add-api-route-annotated-marker": RuleExample(
                title="add_api_route handler declares Form() inside Annotated with a Python default",
                outcome=ExampleOutcome.NO_MATCH,
                files={"routes.py": _GOOD_ADD_API_ROUTE, "pyproject.toml": _PROJECT},
                focus_path="routes.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if _should_skip_file(context):
            return []
        ambiguous = ambiguous_import_names(context)
        candidates = _collect_marker_defaults(
            context.nodes(ast.FunctionDef, ast.AsyncFunctionDef), context.imports, ambiguous
        )
        if not candidates or not context.session.python_target.installs_minimum(
            context.path, "fastapi", _ANNOTATED_SINCE
        ):
            return []
        retained = _filter_visible_and_suppressed(candidates, context, self.code)
        return [
            Diagnostic(
                path=context.path,
                line=hit.parameter.lineno,
                col=hit.parameter.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=(
                    f"Move FastAPI `{hit.marker}(...)` for `{hit.parameter.arg}` from the default value "
                    "into `Annotated[...]`."
                ),
            )
            for hit in sorted(retained, key=lambda item: (item.parameter.lineno, item.parameter.col_offset))
        ]


def _should_skip_file(context: PythonFileContext) -> bool:
    path = context.path
    if (
        context.generated
        or is_test_path(path)
        or is_test_support_path(path)
        or any(part.lower() in _DOCUMENTATION_EXAMPLE_DIR_NAMES for part in path.parts)
    ):
        return True
    source = context.source
    return (
        "fastapi" not in source
        or not any(marker in source for marker in _PREFILTER_MARKERS)
        or context.tree is None
        or context.has_wildcard_import
    )


def _filter_visible_and_suppressed(
    candidates: Sequence[_MarkerDefaultHit],
    context: PythonFileContext,
    code: str,
) -> list[_MarkerDefaultHit]:
    index = context.fastapi
    visible_cache: dict[int, bool] = {}
    retained: list[_MarkerDefaultHit] = []
    for hit in candidates:
        fn_id = id(hit.function)
        is_visible_route = visible_cache.get(fn_id)
        if is_visible_route is None:
            is_visible_route = any(not route.is_hidden for route in index.routes(hit.function))
            visible_cache[fn_id] = is_visible_route
        if is_visible_route or _is_hit_suppressed(hit, context, code):
            continue
        retained.append(hit)
    return retained


def _is_hit_suppressed(hit: _MarkerDefaultHit, context: PythonFileContext, code: str) -> bool:
    end_line = hit.default.end_lineno or hit.default.lineno
    return any(context.suppressions.is_suppressed(line, code) for line in range(hit.parameter.lineno, end_line + 1))


def _collect_marker_defaults(
    functions: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    imports: ImportIndex,
    ambiguous: frozenset[str],
) -> list[_MarkerDefaultHit]:
    hits: list[_MarkerDefaultHit] = []
    for function in functions:
        for item in _iter_defaulted_parameters(function.args):
            if not isinstance(item.default, ast.Call):
                continue
            marker = _resolve_fastapi_marker(item.default.func, imports, ambiguous)
            if marker is not None:
                hits.append(
                    _MarkerDefaultHit(function=function, parameter=item.parameter, default=item.default, marker=marker)
                )
    return hits


def _iter_defaulted_parameters(arguments: ast.arguments) -> Iterator[_DefaultedParameter]:
    positional = (*arguments.posonlyargs, *arguments.args)
    if arguments.defaults:
        offset = len(positional) - len(arguments.defaults)
        for parameter, default in zip(positional[offset:], arguments.defaults, strict=True):
            yield _DefaultedParameter(parameter=parameter, default=default)
    for parameter, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
        if default is not None:
            yield _DefaultedParameter(parameter=parameter, default=default)


def _resolve_fastapi_marker(
    callee: ast.expr,
    imports: ImportIndex,
    ambiguous: frozenset[str],
) -> str | None:
    root = root_name(callee)
    if root is not None and root in ambiguous:
        return None
    symbol = imports.resolved_symbol(callee, sources=_FASTAPI_MARKER_MODULES)
    if symbol in _FASTAPI_MARKERS:
        return symbol
    if (
        isinstance(callee, ast.Attribute)
        and callee.attr in _FASTAPI_MARKERS
        and imports.resolved_qualified_name(callee.value) in _FASTAPI_SUBMODULES
    ):
        return callee.attr
    return None
