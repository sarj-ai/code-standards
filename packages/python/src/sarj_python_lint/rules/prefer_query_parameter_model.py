import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import children, nodes
from sarj_python_lint.rules._ast_names import parameters_with_defaults
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import FastapiIndex


type _MarkerKind = Literal["Query", "Form"]


@dataclass(frozen=True, slots=True)
class _MarkerSpec:
    marker: _MarkerKind
    label: str


_MIN_COPIED: Final = 5
_ENDPOINT_ARG_COUNT: Final = 2
_MODELS_SINCE: Final = (0, 115)
_MARKER_SPECS: Final[tuple[_MarkerSpec, ...]] = (
    _MarkerSpec(marker="Query", label="query"),
    _MarkerSpec(marker="Form", label="form"),
)
_UNSET: Final = object()
_PROJECT: Final = '[project]\nname = "example"\nversion = "0.1"\ndependencies = ["fastapi>=0.115"]\n'


class _MatchedRoute(NamedTuple):
    route: ast.FunctionDef | ast.AsyncFunctionDef
    marker: _MarkerKind
    label: str
    call: ast.Call
    registration_calls: tuple[ast.Call, ...]


class _RouteLookup(NamedTuple):
    routes: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...]
    registrations: Mapping[int, tuple[ast.Call, ...]]


@final
class _RouteCollector:
    def __init__(self, index: FastapiIndex) -> None:
        self._index = index
        self._decorated: dict[int, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self._registered: dict[int, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self._registrations: dict[int, list[ast.Call]] = {}

    def collect(self, tree: ast.Module) -> _RouteLookup:
        self._walk_lexical_scope(tree.body, (), (), None)
        combined = {**self._decorated, **self._registered}
        ordered = tuple(sorted(combined.values(), key=lambda fn: (fn.lineno, fn.col_offset)))
        frozen_registrations = {fn_id: tuple(calls) for fn_id, calls in self._registrations.items()}
        return _RouteLookup(routes=ordered, registrations=frozen_registrations)

    def _walk_lexical_scope(
        self,
        body: Sequence[ast.stmt],
        params: tuple[str, ...],
        lexical_envs: tuple[Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None], ...],
        enclosing_class: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None] | None,
    ) -> None:
        child_envs = (*lexical_envs, _direct_scope_bindings(body, params))
        for stmt in body:
            self._visit_statement(stmt, child_envs, enclosing_class)

    def _walk_class_scope(
        self,
        body: Sequence[ast.stmt],
        lexical_envs: tuple[Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None], ...],
    ) -> None:
        child_class = _direct_scope_bindings(body, ())
        for stmt in body:
            self._visit_statement(stmt, lexical_envs, child_class)

    def _visit_statement(
        self,
        stmt: ast.stmt,
        lexical_envs: tuple[Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None], ...],
        enclosing_class: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None] | None,
    ) -> None:
        match stmt:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if self._index.routes(stmt):
                    self._decorated[id(stmt)] = stmt
                self._walk_lexical_scope(stmt.body, _parameter_names(stmt.args), lexical_envs, enclosing_class)
            case ast.ClassDef():
                self._walk_class_scope(stmt.body, lexical_envs)
            case _:
                self._scan_add_api_route_calls(stmt, lexical_envs, enclosing_class)
                for child in _nested_statements(stmt):
                    self._visit_statement(child, lexical_envs, enclosing_class)

    def _scan_add_api_route_calls(
        self,
        stmt: ast.stmt,
        lexical_envs: tuple[Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None], ...],
        enclosing_class: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None] | None,
    ) -> None:
        pending: list[ast.AST] = [stmt]
        while pending:
            current = pending.pop()
            if isinstance(current, ast.Call) and self._index.routes(current):
                target = _resolve_endpoint(_endpoint_argument(current), lexical_envs, enclosing_class)
                if target is not None:
                    self._registered[id(target)] = target
                    self._registrations.setdefault(id(target), []).append(current)
            pending.extend(
                child
                for child in children(current)
                if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            )


@final
class PreferQueryParameterModel(Rule):
    id = "prefer-query-parameter-model"
    code = "SARJ880"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Take a route's query or form parameters as one Pydantic model instead of copying them one by one.",
        rationale=(
            "A filter or form field that is a route parameter, a keyword argument and a field of the target input is "
            "written three times. Forget one copy of an optional parameter and nothing fails: the API documents it, "
            "accepts it and silently drops the input. Since FastAPI 0.115 a Pydantic model can hold query or form "
            "parameters with the same OpenAPI document and validation errors."
        ),
        remediation=(
            "Declare the parameters as fields of a Pydantic model, move the limits and descriptions from `Query()` or "
            "`Form()` to `Field()`, take `filters: Annotated[Filters, Query()]` or `form: Annotated[FormData, Form()]`, "
            "and pass the model on. Before FastAPI 0.157 a `Query()` model must hold every query parameter of the route "
            "and its dependencies (next to another query parameter, FastAPI looks for one parameter named `filters` and "
            "answers 422). Before FastAPI 0.158 a `Form()` model must likewise hold every form and `UploadFile` "
            "parameter of the route; from 0.158 onward it may sit alongside standalone `File()` or `Form()` parameters."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a decorated FastAPI route or a same-file `add_api_route` handler when one call, or a "
                "dictionary inside its arguments, receives at least five of the route's `Query()` parameters or at "
                "least five of its `Form()` parameters unchanged: as `name=name`, as a positional argument or as "
                "`'name': name`."
            ),
            (
                "Only parameters with a visible `Query()` or `Form()` count: in the signature or in an alias of the "
                "same file. Parameters that FastAPI infers, imported aliases and `add_api_route` handlers defined in "
                "other files are not read."
            ),
            "A parameter that the route assigns again, converts or renames on the way does not count.",
            (
                "The nearest pyproject.toml must require FastAPI 0.115 or later. If it does not name FastAPI, the "
                "version in the nearest uv.lock counts."
            ),
            (
                "Tests, test support and generated files are not checked. There is no fix, because the new model "
                "needs a name and a place."
            ),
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
            "copied-form-fields": RuleExample(
                title="Form fields copied one by one into a request model",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": (
                        "from typing import Annotated\n\n"
                        "from fastapi import APIRouter, Form\n\n"
                        "from service import ProfileInput, save_profile\n\n\n"
                        "router = APIRouter()\n\n\n"
                        '@router.post("/profiles", status_code=201)\n'
                        "async def create_profile(\n"
                        "    name: Annotated[str, Form()],\n"
                        "    locale: Annotated[str | None, Form()] = None,\n"
                        "    bio: Annotated[str | None, Form(max_length=500)] = None,\n"
                        "    timezone: Annotated[str | None, Form()] = None,\n"
                        "    theme: Annotated[str, Form()] = 'light',\n"
                        ") -> dict[str, str]:\n"
                        "    payload = ProfileInput(name=name, locale=locale, bio=bio, timezone=timezone, theme=theme)\n"
                        "    return await save_profile(payload)\n"
                    ),
                    "pyproject.toml": _PROJECT,
                },
                focus_path="api.py",
                expected_count=1,
                public=False,
            ),
            "form-model": RuleExample(
                title="One Pydantic model declares the form body",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": (
                        "from typing import Annotated\n\n"
                        "from fastapi import APIRouter, Form\n"
                        "from pydantic import BaseModel, Field\n\n"
                        "from service import save_profile\n\n\n"
                        "class ProfileForm(BaseModel):\n"
                        "    name: str\n"
                        "    locale: str | None = None\n"
                        "    bio: str | None = Field(default=None, max_length=500)\n"
                        "    timezone: str | None = None\n"
                        "    theme: str = 'light'\n\n\n"
                        "router = APIRouter()\n\n\n"
                        '@router.post("/profiles", status_code=201)\n'
                        "async def create_profile(form: Annotated[ProfileForm, Form()]) -> dict[str, str]:\n"
                        "    return await save_profile(form)\n"
                    ),
                    "pyproject.toml": _PROJECT,
                },
                focus_path="api.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if _should_skip_file(context) or context.tree is None:
            return []
        index = context.fastapi
        lookup = _RouteCollector(index).collect(context.tree)
        if not lookup.routes:
            return []
        matches = _find_matches(lookup, index)
        if not matches or not context.session.python_target.installs_minimum(context.path, "fastapi", _MODELS_SINCE):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=match.route.lineno,
                col=match.route.col_offset + 1,
                code=self.code,
                message=(
                    f"`{match.route.name}` copies its {match.label} parameters one by one into "
                    f"`{ast.unparse(match.call.func)}(...)`. Declare them as fields of one Pydantic model and take it "
                    f"as `Annotated[Model, {match.marker}()]`."
                ),
                severity=Severity.WARNING,
            )
            for match in matches
            if not _is_match_suppressed(match, context, self.code)
        ]


def _should_skip_file(context: PythonFileContext) -> bool:
    if context.generated or is_test_path(context.path) or is_test_support_path(context.path):
        return True
    source = context.source
    return "fastapi" not in source or ("Query" not in source and "Form" not in source)


def _direct_scope_bindings(
    body: Sequence[ast.stmt],
    params: tuple[str, ...],
) -> Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None]:
    counts: Counter[str] = Counter(params)
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            counts[stmt.name] += 1
            functions[stmt.name] = stmt
        else:
            for name in _bound_names_in_statement(stmt):
                counts[name] += 1
    return {name: (functions[name] if counts[name] == 1 and name in functions else None) for name in counts}


def _bound_names_in_statement(stmt: ast.stmt) -> tuple[str, ...]:
    match stmt:
        case ast.ClassDef(name=class_name):
            return (class_name,)
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            return tuple(alias.asname or alias.name.split(".")[0] for alias in aliases)
        case ast.Assign(targets=targets):
            return tuple(name for target in targets for name in _target_names(target))
        case ast.AnnAssign(target=target) | ast.AugAssign(target=target):
            return _target_names(target)
        case _:
            return ()


def _target_names(node: ast.expr) -> tuple[str, ...]:
    match node:
        case ast.Name(id=name):
            return (name,)
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            return tuple(name for elt in elts for name in _target_names(elt))
        case ast.Starred(value=value):
            return _target_names(value)
        case _:
            return ()


def _parameter_names(arguments: ast.arguments) -> tuple[str, ...]:
    params = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    if arguments.vararg is not None:
        params.append(arguments.vararg)
    if arguments.kwarg is not None:
        params.append(arguments.kwarg)
    return tuple(param.arg for param in params)


def _nested_statements(stmt: ast.stmt) -> tuple[ast.stmt, ...]:
    match stmt:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return (*body, *orelse)
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return tuple(body)
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            handler_stmts = tuple(inner for handler in handlers for inner in handler.body)
            return (*body, *handler_stmts, *orelse, *finalbody)
        case ast.Match(cases=cases):
            return tuple(inner for case in cases for inner in case.body)
        case _:
            return ()


def _endpoint_argument(call: ast.Call) -> ast.expr | None:
    if len(call.args) >= _ENDPOINT_ARG_COUNT:
        return call.args[1]
    return next((keyword.value for keyword in call.keywords if keyword.arg == "endpoint"), None)


def _resolve_endpoint(
    endpoint: ast.expr | None,
    lexical_envs: tuple[Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None], ...],
    enclosing_class: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef | None] | None,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    match endpoint:
        case ast.Name(id=name):
            resolved = next(
                (value for env in reversed(lexical_envs) if (value := env.get(name, _UNSET)) is not _UNSET),
                None,
            )
            return resolved if isinstance(resolved, (ast.FunctionDef, ast.AsyncFunctionDef)) else None
        case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=method_name) if enclosing_class is not None:
            return enclosing_class.get(method_name)
        case _:
            return None


def _find_matches(lookup: _RouteLookup, index: FastapiIndex) -> list[_MatchedRoute]:
    matches: list[_MatchedRoute] = []
    for route in lookup.routes:
        reg_calls = lookup.registrations.get(id(route), ())
        for spec in _MARKER_SPECS:
            names = _marker_parameters(route, index, spec.marker)
            if len(names) < _MIN_COPIED:
                continue
            call = _copying_call(route, names)
            if call is not None:
                matches.append(
                    _MatchedRoute(
                        route=route,
                        marker=spec.marker,
                        label=spec.label,
                        call=call,
                        registration_calls=reg_calls,
                    )
                )
    return matches


def _marker_parameters(
    route: ast.FunctionDef | ast.AsyncFunctionDef, index: FastapiIndex, marker_name: _MarkerKind
) -> frozenset[str]:
    return frozenset(
        parameter.arg
        for parameter, default in parameters_with_defaults(route.args)
        if (default is not None and _is_marker(default, index, marker_name))
        or (
            (parts := index.annotated_parts(parameter.annotation)) is not None
            and any(_is_marker(item, index, marker_name) for item in parts.metadata)
        )
    )


def _is_marker(node: ast.expr, index: FastapiIndex, marker_name: _MarkerKind) -> bool:
    marker = index.marker(node)
    return marker is not None and marker.name == marker_name


def _copying_call(route: ast.FunctionDef | ast.AsyncFunctionDef, names: AbstractSet[str]) -> ast.Call | None:
    unchanged = names - {name.id for name in nodes(route, ast.Name) if not isinstance(name.ctx, ast.Load)}
    if len(unchanged) < _MIN_COPIED:
        return None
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


def _is_match_suppressed(match: _MatchedRoute, context: PythonFileContext, code: str) -> bool:
    route = match.route
    start_line = min((route.lineno, *(decorator.lineno for decorator in route.decorator_list)))
    header_end = _signature_end_line(route)
    if any(context.suppressions.is_suppressed(line, code) for line in range(start_line, header_end + 1)):
        return True
    for call in match.registration_calls:
        end_line = call.end_lineno or call.lineno
        if any(context.suppressions.is_suppressed(line, code) for line in range(call.lineno, end_line + 1)):
            return True
    return False


def _signature_end_line(route: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    end_line = route.lineno
    for parameter, default in parameters_with_defaults(route.args):
        end_line = max(end_line, parameter.end_lineno or parameter.lineno)
        if parameter.annotation is not None:
            end_line = max(end_line, parameter.annotation.end_lineno or parameter.annotation.lineno)
        if default is not None:
            end_line = max(end_line, default.end_lineno or default.lineno)
    if route.returns is not None:
        end_line = max(end_line, route.returns.end_lineno or route.returns.lineno)
    return end_line
