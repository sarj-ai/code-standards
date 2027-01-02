import ast
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_values, expression_root, terminal_name
from sarj_python_lint.rules._fastapi import FastapiIndex, ScopedType, base_model_ancestry
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._request_bodies import request_bodies


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_ERROR: Final = "RequestValidationError"
_ERROR_SOURCES: Final = frozenset({"fastapi.exceptions"})
_DEFAULT_HANDLER: Final = "request_validation_exception_handler"
_DEFAULT_HANDLER_SOURCES: Final = frozenset({"fastapi.exception_handlers"})
_RESPONSES: Final = frozenset({"JSONResponse", "ORJSONResponse", "UJSONResponse"})
_RESPONSE_SOURCES: Final = frozenset({"fastapi.responses", "starlette.responses"})
_REGISTRATION: Final = re.compile(r"\bRequestValidationError\b")
_REGISTRATION_BYTES: Final = re.compile(rb"\bRequestValidationError\b")
_COPIES: Final = frozenset({"jsonable_encoder", "list", "tuple"})
_CAUGHT: Final = frozenset({"BaseException", "Exception", "ValueError"})
_APPLICATION_NAMES: Final = frozenset({"app", "application"})
_MAX_MODULE_HOPS: Final = 3
_REASON: Final = (
    "repeats the rejected input. NaN or half an emoji in a request body cannot be written as JSON, "
    "so the client gets a 500 instead of a 422."
)
_DEFAULT_MESSAGE: Final = (
    f"FastAPI's own answer to an invalid request {_REASON} Register a `RequestValidationError` handler that returns "
    "only the `type`, `loc` and `msg` of each error."
)
_RAW_MESSAGE: Final = (
    f"This answer to an invalid request {_REASON} Return only the `type`, `loc` and `msg` of each error."
)
_PATH: Final = "app/main.py"
_ROUTE: Final = (
    "class Order(BaseModel):\n    note: str\n\n\n"
    "app = FastAPI()\n\n\n"
    '@app.post("/orders", status_code=201)\nasync def create_order(order: Order) -> None: ...\n'
)
_DEFAULT: Final = f"from fastapi import FastAPI\nfrom pydantic import BaseModel\n\n\n{_ROUTE}"
_HANDLED: Final = (
    "from fastapi import FastAPI, Request\n"
    "from fastapi.exceptions import RequestValidationError\n"
    "from fastapi.responses import JSONResponse\n"
    f"from pydantic import BaseModel\n\n\n{_ROUTE}\n\n"
    "@app.exception_handler(RequestValidationError)\n"
    "async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:\n"
    '    problems = [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in error.errors()]\n'
    '    return JSONResponse({"detail": problems}, status_code=422)\n'
)
_RAW: Final = _HANDLED.replace(
    '    problems = [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in error.errors()]\n', ""
).replace('{"detail": problems}', '{"detail": error.errors()}')


@final
class RequireCrashSafeValidationResponse(ProjectRule):
    id = "require-crash-safe-validation-response"
    code = "SARJ741"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Answer an invalid FastAPI request without repeating the rejected input.",
        rationale=(
            "FastAPI's own handler for an invalid request puts the rejected input into the answer. Python reads NaN and "
            "half an emoji from a JSON body, but refuses to write them, so the handler itself fails. The client then "
            "gets a 500 for its own mistake, and the service counts a server error. Text cut off in the middle of an "
            "emoji is enough. A handler that returns `exc.errors()` fails in the same way, and without "
            "`jsonable_encoder` also whenever a validator raised ValueError."
        ),
        remediation=(
            "Register one handler for RequestValidationError that returns only `type`, `loc` and `msg` of each error. "
            "First check whether a client reads `input` or `ctx` from the answer."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "An application is reported when a POST, PUT or PATCH route with a Pydantic body is found in its file "
                "or in a router it includes. Routers that are built in a loop, by a lookup or in another package are "
                "not followed, and a router file that sets route_class is not counted."
            ),
            (
                "An application is not reported when its file, a module it is passed to, or a module that imports it "
                "names RequestValidationError, or when it is passed to a function of the same top-level package that "
                "cannot be read."
            ),
            (
                "A handler is reported when `errors()` or `body` of the error reaches a JSONResponse unchanged, "
                "directly, through a local variable, a copy or jsonable_encoder, or when it calls FastAPI's own "
                "handler. A try that catches ValueError around the answer counts as handled. Helper functions are not "
                "followed."
            ),
        ),
        examples={
            "default-answer": RuleExample(
                title="The application keeps FastAPI's own answer",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _DEFAULT},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "chosen-fields": RuleExample(
                title="The answer names the field and the problem",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _HANDLED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "raw-errors": RuleExample(
                title="A handler returns the errors with their input",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _RAW},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                scenario="own-handler",
            ),
            "own-handler-chosen-fields": RuleExample(
                title="The handler returns only what JSON can carry",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _HANDLED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="own-handler",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or "fastapi" not in context.source
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        findings = [
            *((call, _RAW_MESSAGE) for call in _raw_answers(context)),
            *((call, _DEFAULT_MESSAGE) for call in self._default_answers(context, context.tree)),
        ]
        return [
            Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, message, severity=Severity.WARNING)
            for call, message in findings
            if not context.suppressions.is_suppressed(call.lineno, self.code)
        ]

    def _default_answers(self, context: PythonFileContext, tree: ast.Module) -> Iterator[ast.Call]:
        if _ERROR in context.source or "FastAPI" not in context.source:
            return
        applications = [
            call
            for call in context.nodes(ast.Call)
            if context.fastapi.constructor_kind(call) == "FastAPI"
            and all(keyword.arg not in {None, "exception_handlers"} for keyword in call.keywords)
        ]
        project = self.project_indexes
        if not applications or project is None or (unit := project.unit(context.path)) is None:
            return
        modules = _Modules(project)
        if modules.parses_body(tree, unit) and not modules.handles_error(tree, unit):
            yield from applications


class _Modules:
    def __init__(self, project: ProjectIndexSet) -> None:
        self._project = project
        self._models: dict[Path, ast.Module | None] = {}

    def parses_body(self, tree: ast.Module, unit: SourceUnit, hops: int = _MAX_MODULE_HOPS) -> bool:
        nodes = tuple(walk_ast(tree))
        bodies = request_bodies(
            FastapiIndex(tree, path=unit.path), (node for node in nodes if isinstance(node, _FUNCTIONS))
        )
        if any(base_model_ancestry(ScopedType(unit.path, tree, body), self._models) for _, body in bodies):
            return not any(isinstance(node, ast.keyword) and node.arg == "route_class" for node in nodes)
        return hops > 0 and any(
            (provided := router.tree_without_keeping_it()) is not None and self.parses_body(provided, router, hops - 1)
            for router in self._included(nodes, unit)
        )

    def _included(self, nodes: Sequence[ast.AST], unit: SourceUnit) -> Iterator[SourceUnit]:
        values = {
            target.id: value
            for target, value in assigned_values([node for node in nodes if isinstance(node, ast.stmt)])
            if isinstance(target, ast.Name)
        }
        for node in nodes:
            match node:
                case ast.Call(func=ast.Attribute(attr="include_router"), args=[argument, *_]):
                    router = self._provider(unit, _origin(argument, values))
                    if router is not None:
                        yield router
                case _:
                    pass

    def handles_error(self, tree: ast.Module, unit: SourceUnit) -> bool:
        return self._hands_over(tree, unit, _MAX_MODULE_HOPS) or self._imported_by_handler(unit)

    def _hands_over(self, tree: ast.Module, unit: SourceUnit, hops: int) -> bool:
        nodes = tuple(walk_ast(tree))
        applications = _application_names(nodes)
        receivers = {
            name
            for node in nodes
            if isinstance(node, ast.Call) and _receives(node, applications)
            if (name := expression_root(node.func)) is not None
        }
        return any(self._may_handle(unit, name, hops) for name in receivers)

    def _may_handle(self, unit: SourceUnit, name: str, hops: int) -> bool:
        if (symbol := unit.imports.get(name)) is None:
            return False
        if (provider := self._provider(unit, name)) is None:
            return _top_level(symbol.module) == _top_level(unit.module or "")
        if not hops or _ERROR in provider.source or (tree := provider.tree_without_keeping_it()) is None:
            return True
        return self._hands_over(tree, provider, hops - 1)

    def _imported_by_handler(self, unit: SourceUnit) -> bool:
        return any(
            unit.module in {symbol.module, f"{symbol.module}.{symbol.name}"}
            for other in self._project.source_units
            if other.path != unit.path
            and not is_test_path(other.path)
            and self._project.unit_may_match_regex(other, _REGISTRATION_BYTES, _REGISTRATION)
            for symbol in other.imports.values()
        )

    def _provider(self, unit: SourceUnit, name: str | None) -> SourceUnit | None:
        if name is None or (symbol := unit.imports.get(name)) is None:
            return None
        return self._project.source_unit(f"{symbol.module}.{symbol.name}") or self._project.source_unit(symbol.module)


def _top_level(module: str) -> str:
    return module.partition(".")[0]


def _origin(expression: ast.expr, values: Mapping[str, ast.expr]) -> str | None:
    known = dict(values)
    current = expression
    while True:
        match current:
            case ast.Call(func=inner) | ast.Attribute(value=inner):
                current = inner
            case ast.Name(id=name) if name in known:
                current = known.pop(name)
            case ast.Name(id=name):
                return name
            case _:
                return None


def _application_names(nodes: Sequence[ast.AST]) -> frozenset[str]:
    assigned = {
        target.id
        for target, value in assigned_values([node for node in nodes if isinstance(node, ast.stmt)])
        if isinstance(target, ast.Name) and isinstance(value, ast.Call) and terminal_name(value.func) == "FastAPI"
    }
    declared = {
        node.arg
        for node in nodes
        if isinstance(node, ast.arg)
        and (node.arg in _APPLICATION_NAMES if node.annotation is None else terminal_name(node.annotation) == "FastAPI")
    }
    return frozenset(assigned | declared)


def _receives(call: ast.Call, names: frozenset[str]) -> bool:
    return any(
        isinstance(value, ast.Name) and value.id in names
        for value in (*call.args, *(keyword.value for keyword in call.keywords))
    )


def _raw_answers(context: PythonFileContext) -> Iterator[ast.Call]:
    if _ERROR not in context.source:
        return
    for function in context.nodes(*_FUNCTIONS):
        if (error := _error_parameter(function, context.imports)) is None:
            continue
        answer = _Answer(function, error, context.imports)
        yield from (call for call in answer.calls() if answer.is_raw(call))


def _error_parameter(function: _Function, imports: ImportIndex) -> str | None:
    def names_error(node: ast.expr | None) -> bool:
        return node is not None and imports.resolved_symbol(node, sources=_ERROR_SOURCES) == _ERROR

    parameters = [*function.args.posonlyargs, *function.args.args]
    if (declared := next((item.arg for item in parameters if names_error(item.annotation)), None)) is not None:
        return declared
    handles = any(
        isinstance(decorator, ast.Call)
        and terminal_name(decorator.func) == "exception_handler"
        and any(map(names_error, decorator.args))
        for decorator in function.decorator_list
    )
    return parameters[-1].arg if handles and parameters else None


class _Answer:
    def __init__(self, function: _Function, error: str, imports: ImportIndex) -> None:
        self._function = function
        self._error = error
        self._imports = imports
        self._values: dict[str, list[ast.expr]] = {}
        statements = [node for node in walk_ast(function) if isinstance(node, ast.stmt)]
        for target, value in assigned_values(statements):
            if isinstance(target, ast.Name):
                self._values.setdefault(target.id, []).append(value)

    def calls(self) -> Iterator[ast.Call]:
        guarded = {
            id(inner)
            for node in walk_ast(self._function)
            if isinstance(node, ast.Try) and any(map(_catches_value_error, node.handlers))
            for statement in node.body
            for inner in walk_ast(statement)
        }
        return (node for node in walk_ast(self._function) if isinstance(node, ast.Call) and id(node) not in guarded)

    def is_raw(self, call: ast.Call) -> bool:
        if self._imports.resolves(call.func, sources=_DEFAULT_HANDLER_SOURCES, symbol=_DEFAULT_HANDLER):
            return True
        if self._imports.resolved_symbol(call.func, sources=_RESPONSE_SOURCES) not in _RESPONSES:
            return False
        content = next((keyword.value for keyword in call.keywords if keyword.arg == "content"), None)
        if content is None and call.args:
            content = call.args[0]
        return content is not None and self._carries_input(content, frozenset())

    def _carries_input(self, node: ast.expr, seen: frozenset[str]) -> bool:
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="errors"), args=[], keywords=[]) | (
                ast.Attribute(value=ast.Name(id=name), attr="body")
            ):
                return name == self._error
            case ast.Call(func=function, args=[argument, *_]) if terminal_name(function) in _COPIES:
                parts = [argument]
            case ast.Dict(values=parts) | ast.List(elts=parts) | ast.Tuple(elts=parts):
                pass
            case ast.BinOp(left=left, right=right):
                parts = [left, right]
            case ast.IfExp(body=body, orelse=orelse):
                parts = [body, orelse]
            case ast.Starred(value=value):
                parts = [value]
            case ast.ListComp(elt=item, generators=[ast.comprehension(target=ast.Name(id=name), iter=source)]) if (
                _keeps_whole(item, name)
            ):
                parts = [source]
            case ast.Name(id=name) if name not in seen:
                return any(self._carries_input(value, seen | {name}) for value in self._values.get(name, ()))
            case _:
                return False
        return any(self._carries_input(part, seen) for part in parts)


def _keeps_whole(item: ast.expr, name: str) -> bool:
    match item:
        case ast.Name(id=kept):
            return kept == name
        case ast.Dict(keys=keys, values=values):
            return any(
                key is None and isinstance(value, ast.Name) and value.id == name
                for key, value in zip(keys, values, strict=True)
            )
        case _:
            return False


def _catches_value_error(handler: ast.ExceptHandler) -> bool:
    caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(item is None or terminal_name(item) in _CAUGHT for item in caught)
