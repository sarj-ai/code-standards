import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _ExceptionOrigin = Literal["fastapi", "starlette"]
type _IfChainRelation = Literal["narrow", "split", "redundant"]

_FASTAPI_EXCEPTION_MODULES: Final = frozenset({"fastapi", "fastapi.exceptions"})
_STARLETTE_EXCEPTION_MODULES: Final = frozenset({"starlette.exceptions"})
_FASTAPI_ROOT: Final = frozenset({"fastapi"})
_STARLETTE_ROOT: Final = frozenset({"starlette"})
_CONTEXTLIB_SOURCES: Final = frozenset({"contextlib"})
_SCOPE_TYPES: Final = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
_BASE_PREFILTER_MARKERS: Final = ("HTTPException", "fastapi")
_REGISTRATION_MARKER: Final = "exception_handler"
_RUNTIME_MARKERS: Final = ("except", "isinstance", "issubclass", "suppress", "match")
_TYPECHECK_ARITY: Final = 2

_MISSING_STARLETTE_MESSAGE: Final = (
    "Registering `fastapi.HTTPException` as an exception handler misses Starlette HTTP exceptions such as 404 and "
    "405; register `starlette.exceptions.HTTPException` instead."
)
_REDUNDANT_MESSAGE: Final = (
    "Redundant `fastapi.HTTPException` exception handler: `starlette.exceptions.HTTPException` is already registered "
    "for the same handler and catches `fastapi.HTTPException` as a subclass."
)
_NARROW_EXCEPT_MESSAGE: Final = (
    "Catching `fastapi.HTTPException` misses `starlette.exceptions.HTTPException`; catch "
    "`starlette.exceptions.HTTPException` instead."
)
_REDUNDANT_EXCEPT_MESSAGE: Final = (
    "Redundant `fastapi.HTTPException` in `except`: `starlette.exceptions.HTTPException` already catches "
    "`fastapi.HTTPException` as a subclass."
)
_NARROW_ISINSTANCE_MESSAGE: Final = (
    "Checking `isinstance(..., fastapi.HTTPException)` misses `starlette.exceptions.HTTPException`; check "
    "`starlette.exceptions.HTTPException` instead."
)
_NARROW_ISSUBCLASS_MESSAGE: Final = (
    "Checking `issubclass(..., fastapi.HTTPException)` misses `starlette.exceptions.HTTPException`; check "
    "`starlette.exceptions.HTTPException` instead."
)
_REDUNDANT_TYPECHECK_MESSAGE: Final = (
    "Redundant `fastapi.HTTPException` in type check: `starlette.exceptions.HTTPException` already matches "
    "`fastapi.HTTPException` as a subclass."
)
_NARROW_SUPPRESS_MESSAGE: Final = (
    "Suppressing `fastapi.HTTPException` misses `starlette.exceptions.HTTPException`; pass "
    "`starlette.exceptions.HTTPException` instead."
)
_REDUNDANT_SUPPRESS_MESSAGE: Final = (
    "Redundant `fastapi.HTTPException` in `contextlib.suppress`: `starlette.exceptions.HTTPException` already "
    "suppresses `fastapi.HTTPException` as a subclass."
)
_NARROW_MATCH_MESSAGE: Final = (
    "Matching `fastapi.HTTPException` misses `starlette.exceptions.HTTPException`; match "
    "`starlette.exceptions.HTTPException` instead."
)
_REDUNDANT_MATCH_MESSAGE: Final = (
    "Redundant `fastapi.HTTPException` case: `starlette.exceptions.HTTPException` already matches "
    "`fastapi.HTTPException` as a subclass."
)

_BAD_DECORATOR: Final = (
    "from fastapi import FastAPI, HTTPException, Request\n"
    "from fastapi.responses import JSONResponse\n\n"
    "app = FastAPI()\n\n\n"
    "@app.exception_handler(HTTPException)\n"
    "async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})\n'
)
_GOOD_STARLETTE: Final = (
    "from fastapi import FastAPI, Request\n"
    "from fastapi.responses import JSONResponse\n"
    "from starlette.exceptions import HTTPException as StarletteHTTPException\n\n"
    "app = FastAPI()\n\n\n"
    "@app.exception_handler(StarletteHTTPException)\n"
    "async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})\n'
)
_BAD_REDUNDANT: Final = (
    "from fastapi import FastAPI, HTTPException, Request\n"
    "from fastapi.responses import JSONResponse\n"
    "from starlette.exceptions import HTTPException as StarletteHTTPException\n\n"
    "app = FastAPI()\n\n\n"
    "@app.exception_handler(HTTPException)\n"
    "@app.exception_handler(StarletteHTTPException)\n"
    "async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})\n'
)
_GOOD_SPLIT: Final = (
    "from fastapi import FastAPI, HTTPException, Request\n"
    "from fastapi.responses import JSONResponse\n"
    "from starlette.exceptions import HTTPException as StarletteHTTPException\n\n"
    "app = FastAPI()\n\n\n"
    "async def handle_starlette(request: Request, exc: StarletteHTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})\n\n\n'
    "async def handle_fastapi(request: Request, exc: HTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})\n\n\n'
    "app.add_exception_handler(StarletteHTTPException, handle_starlette)\n"
    "app.add_exception_handler(HTTPException, handle_fastapi)\n"
)
_BAD_EXCEPT_AND_ISINSTANCE: Final = (
    "from fastapi import HTTPException\n\n\n"
    "def run_boundary(fn):\n"
    "    try:\n"
    "        return fn()\n"
    "    except HTTPException:\n"
    "        raise\n"
    "    except Exception as exc:\n"
    "        if isinstance(exc, HTTPException):\n"
    "            raise\n"
    '        raise HTTPException(status_code=500, detail="failed") from exc\n'
)
_GOOD_EXCEPT_AND_ISINSTANCE: Final = (
    "from fastapi import HTTPException\n"
    "from starlette.exceptions import HTTPException as StarletteHTTPException\n\n\n"
    "def run_boundary(fn):\n"
    "    try:\n"
    "        return fn()\n"
    "    except StarletteHTTPException:\n"
    "        raise\n"
    "    except Exception as exc:\n"
    '        raise HTTPException(status_code=500, detail="failed") from exc\n'
)


@dataclass(frozen=True, slots=True)
class _TargetScope:
    scope_id: int
    target_key: str


@dataclass(frozen=True, slots=True)
class _Registration:
    kind: _ExceptionOrigin
    target: _TargetScope
    handler_key: str | None
    node: ast.expr


@dataclass(frozen=True, slots=True)
class _ExceptionPartition:
    fastapi_nodes: tuple[ast.expr, ...]
    has_starlette: bool


@dataclass(frozen=True, slots=True)
class _ClauseMatches:
    line: int
    partition: _ExceptionPartition


@final
class NoFastapiHttpExceptionHandler(Rule):
    id = "no-fastapi-http-exception-handler"
    code = "SARJ892"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary=(
            "Use `starlette.exceptions.HTTPException` instead of `fastapi.HTTPException` when registering or "
            "catching HTTP exception handlers."
        ),
        rationale=(
            "`fastapi.HTTPException` subclasses `starlette.exceptions.HTTPException`, while Starlette's routing, "
            "request parsing, and middleware raise `starlette.exceptions.HTTPException` directly for errors such as "
            "400 malformed bodies, 404 Not Found, and 405 Method Not Allowed. Registering an exception handler on "
            "`fastapi.HTTPException` silently misses those Starlette exceptions and leaks Starlette's default "
            '`{"detail": ...}` body. Likewise, catching or checking `fastapi.HTTPException` in `except`, `except*`, '
            "`isinstance`, `issubclass`, `contextlib.suppress`, or `match`/`case` misses "
            "`starlette.exceptions.HTTPException` and can convert 4xx HTTP errors into 500s. Using "
            "`starlette.exceptions.HTTPException` matches both types through MRO, making any stacked or paired "
            "`fastapi.HTTPException` check redundant."
        ),
        remediation=(
            "Import `HTTPException as StarletteHTTPException` from `starlette.exceptions` and use it when "
            "registering app exception handlers or catching/checking HTTP exceptions (keeping `fastapi.HTTPException` "
            "for raising responses with structured `detail`). Verify error-response tests before changing "
            "400/404/405 payloads on an existing public API."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports only import-proven `fastapi.HTTPException` and `fastapi.exceptions.HTTPException` in "
                "`.exception_handler(...)`, `.add_exception_handler(...)`, `exception_handlers={...}` literals, and "
                "(outside tests) `except`/`except*`, `isinstance`/`issubclass`, `contextlib.suppress`, and "
                "`match`/`case` class patterns. Dynamic mappings or exception tuples passed via variables are not "
                "traced."
            ),
            (
                "Accepts intentional split handling: registering `fastapi.HTTPException` alongside a distinct "
                "`starlette.exceptions.HTTPException` handler on the same target, catching or matching "
                "`fastapi.HTTPException` before a later `starlette.exceptions.HTTPException` clause in the same "
                "`try`/`match`, checking `isinstance(..., fastapi.HTTPException)` in an `if`/`elif` chain that also "
                "checks `StarletteHTTPException`, or narrowing a value already bound or annotated as "
                "`StarletteHTTPException`."
            ),
            (
                "Generated files and custom or non-FastAPI `HTTPException` classes are ignored; test and test-support "
                "files skip the runtime catch/check diagnostics so unit tests can assert `fastapi.HTTPException` "
                "directly. No autofix is provided because widening a handler can change 400/404/405 responses."
            ),
        ),
        examples={
            "fastapi-http-exception-handler": RuleExample(
                title="Registering fastapi.HTTPException misses Starlette 404 and 405 errors",
                outcome=ExampleOutcome.MATCH,
                files={"app.py": _BAD_DECORATOR},
                focus_path="app.py",
                expected_count=1,
                public=True,
            ),
            "starlette-http-exception-handler": RuleExample(
                title="Registering starlette.exceptions.HTTPException catches both FastAPI and Starlette errors",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app.py": _GOOD_STARLETTE},
                focus_path="app.py",
                expected_count=0,
                public=True,
            ),
            "narrow-except-and-isinstance": RuleExample(
                title="Catching or checking fastapi.HTTPException misses Starlette HTTP exceptions",
                outcome=ExampleOutcome.MATCH,
                files={"boundary.py": _BAD_EXCEPT_AND_ISINSTANCE},
                focus_path="boundary.py",
                expected_count=2,
                public=False,
            ),
            "starlette-except-boundary": RuleExample(
                title="Catching starlette.exceptions.HTTPException handles both FastAPI and Starlette errors",
                outcome=ExampleOutcome.NO_MATCH,
                files={"boundary.py": _GOOD_EXCEPT_AND_ISINSTANCE},
                focus_path="boundary.py",
                expected_count=0,
                public=False,
            ),
            "redundant-stacked-handler": RuleExample(
                title="Stacking fastapi.HTTPException with StarletteHTTPException on one handler is redundant",
                outcome=ExampleOutcome.MATCH,
                files={"app.py": _BAD_REDUNDANT},
                focus_path="app.py",
                expected_count=1,
                public=False,
            ),
            "intentional-split-handlers": RuleExample(
                title="Distinct handlers for StarletteHTTPException and fastapi.HTTPException are allowed",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app.py": _GOOD_SPLIT},
                focus_path="app.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or not all(marker in context.source for marker in _BASE_PREFILTER_MARKERS):
            return []

        check_regs = _REGISTRATION_MARKER in context.source
        check_runtime = (
            not is_test_path(context.path)
            and not is_test_support_path(context.path)
            and any(marker in context.source for marker in _RUNTIME_MARKERS)
        )
        if (not check_regs and not check_runtime) or context.tree is None:
            return []

        diagnostics: list[Diagnostic] = []
        if check_regs:
            diagnostics.extend(_check_registrations(context, self.code))
        if check_runtime:
            diagnostics.extend(_check_runtime_handlers(context, self.code))

        diagnostics.sort(key=lambda diag: (diag.line, diag.col))
        return diagnostics


def _check_registrations(context: PythonFileContext, code: str) -> list[Diagnostic]:
    registrations = _collect_registrations(context)
    if not registrations:
        return []

    starlette_by_target: dict[_TargetScope, set[str | None]] = {}
    for reg in registrations:
        if reg.kind == "starlette":
            starlette_by_target.setdefault(reg.target, set()).add(reg.handler_key)

    diagnostics: list[Diagnostic] = []
    for reg in registrations:
        if reg.kind != "fastapi" or _suppressed_on_node(context, reg.node, code):
            continue
        peers = starlette_by_target.get(reg.target)
        if not peers:
            message = _MISSING_STARLETTE_MESSAGE
        elif reg.handler_key is not None and reg.handler_key in peers:
            message = _REDUNDANT_MESSAGE
        else:
            continue
        diagnostics.append(_diagnostic(context, reg.node, code, message))
    return diagnostics


def _check_runtime_handlers(context: PythonFileContext, code: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    if "except" in context.source:
        diagnostics.extend(_check_except_handlers(context, code))
    if "isinstance" in context.source or "issubclass" in context.source or "suppress" in context.source:
        diagnostics.extend(_check_runtime_calls(context, code))
    if "match" in context.source:
        diagnostics.extend(_check_match_cases(context, code))
    return diagnostics


def _check_except_handlers(context: PythonFileContext, code: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for try_stmt in context.nodes(ast.Try, ast.TryStar):
        clauses = [
            _ClauseMatches(line=handler.lineno, partition=_partition_exception_nodes(context, handler.type))
            for handler in try_stmt.handlers
        ]
        diagnostics.extend(
            _diagnose_ordered_clauses(
                context,
                clauses,
                code,
                narrow_message=_NARROW_EXCEPT_MESSAGE,
                redundant_message=_REDUNDANT_EXCEPT_MESSAGE,
            )
        )
    return diagnostics


def _check_match_cases(context: PythonFileContext, code: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for match_stmt in context.nodes(ast.Match):
        if _is_starlette_bound_expr(context, match_stmt.subject, match_stmt):
            continue
        clauses = [
            _ClauseMatches(
                line=case.pattern.lineno,
                partition=_partition_match_case(context, case),
            )
            for case in match_stmt.cases
        ]
        diagnostics.extend(
            _diagnose_ordered_clauses(
                context,
                clauses,
                code,
                narrow_message=_NARROW_MATCH_MESSAGE,
                redundant_message=_REDUNDANT_MATCH_MESSAGE,
            )
        )
    return diagnostics


def _diagnose_ordered_clauses(
    context: PythonFileContext,
    clauses: Sequence[_ClauseMatches],
    code: str,
    *,
    narrow_message: str,
    redundant_message: str,
) -> list[Diagnostic]:
    last_starlette = max((idx for idx, clause in enumerate(clauses) if clause.partition.has_starlette), default=-1)
    seen_starlette = False
    diagnostics: list[Diagnostic] = []
    for idx, clause in enumerate(clauses):
        message = _clause_message(
            clause.partition,
            idx=idx,
            seen_starlette=seen_starlette,
            last_starlette=last_starlette,
            narrow_message=narrow_message,
            redundant_message=redundant_message,
        )
        if message is not None:
            diagnostics.extend(
                _diagnostic(context, node, code, message)
                for node in clause.partition.fastapi_nodes
                if not _suppressed_on_node(context, node, code, extra_line=clause.line)
            )
        seen_starlette = seen_starlette or clause.partition.has_starlette
    return diagnostics


def _clause_message(
    partition: _ExceptionPartition,
    *,
    idx: int,
    seen_starlette: bool,
    last_starlette: int,
    narrow_message: str,
    redundant_message: str,
) -> str | None:
    if not partition.fastapi_nodes:
        return None
    if partition.has_starlette or seen_starlette:
        return redundant_message
    return None if idx < last_starlette else narrow_message


def _check_runtime_calls(context: PythonFileContext, code: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for call in context.nodes(ast.Call):
        if (
            isinstance(call.func, ast.Name)
            and call.func.id in {"isinstance", "issubclass"}
            and context.imports.builtin_is_unshadowed(call.func.id)
            and len(call.args) == _TYPECHECK_ARITY
            and not call.keywords
        ):
            diagnostics.extend(_check_typecheck_call(context, call, code))
        elif context.imports.resolves(call.func, sources=_CONTEXTLIB_SOURCES, symbol="suppress"):
            diagnostics.extend(_check_suppress_call(context, call, code))
    return diagnostics


def _check_typecheck_call(context: PythonFileContext, call: ast.Call, code: str) -> list[Diagnostic]:
    partition = _partition_nodes(context, _unpack_type_arg(call.args[1]))
    if not partition.fastapi_nodes or not isinstance(call.func, ast.Name):
        return []
    func_name = call.func.id
    if partition.has_starlette:
        message = _REDUNDANT_TYPECHECK_MESSAGE
    elif func_name == "isinstance" and _is_starlette_bound_expr(context, call.args[0], call):
        return []
    else:
        relation = _if_chain_starlette_relation(context, call, func_name)
        if relation == "split":
            return []
        if relation == "redundant":
            message = _REDUNDANT_TYPECHECK_MESSAGE
        else:
            message = _NARROW_ISINSTANCE_MESSAGE if func_name == "isinstance" else _NARROW_ISSUBCLASS_MESSAGE
    return [
        _diagnostic(context, node, code, message)
        for node in partition.fastapi_nodes
        if not _suppressed_on_node(context, node, code, extra_line=call.lineno)
    ]


def _check_suppress_call(context: PythonFileContext, call: ast.Call, code: str) -> list[Diagnostic]:
    partition = _partition_nodes(context, call.args)
    if not partition.fastapi_nodes:
        return []
    message = _REDUNDANT_SUPPRESS_MESSAGE if partition.has_starlette else _NARROW_SUPPRESS_MESSAGE
    return [
        _diagnostic(context, node, code, message)
        for node in partition.fastapi_nodes
        if not _suppressed_on_node(context, node, code, extra_line=call.lineno)
    ]


def _diagnostic(context: PythonFileContext, node: ast.expr, code: str, message: str) -> Diagnostic:
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        message=message,
        severity=Severity.WARNING,
    )


def _suppressed_on_node(
    context: PythonFileContext, node: ast.expr, code: str, *, extra_line: int | None = None
) -> bool:
    return (
        context.suppressions.is_suppressed(node.lineno, code)
        or (
            node.end_lineno is not None
            and node.end_lineno != node.lineno
            and context.suppressions.is_suppressed(node.end_lineno, code)
        )
        or (
            extra_line is not None
            and extra_line != node.lineno
            and context.suppressions.is_suppressed(extra_line, code)
        )
    )


def _partition_exception_nodes(context: PythonFileContext, exc_type: ast.expr | None) -> _ExceptionPartition:
    if exc_type is None:
        return _ExceptionPartition(fastapi_nodes=(), has_starlette=False)
    candidates = exc_type.elts if isinstance(exc_type, ast.Tuple) else (exc_type,)
    return _partition_nodes(context, candidates)


def _partition_nodes(context: PythonFileContext, nodes: Sequence[ast.expr]) -> _ExceptionPartition:
    fastapi_nodes: list[ast.expr] = []
    has_starlette = False
    for node in nodes:
        kind = _resolve_http_exception_kind(context, node)
        if kind == "fastapi":
            fastapi_nodes.append(node)
        elif kind == "starlette":
            has_starlette = True
    return _ExceptionPartition(tuple(fastapi_nodes), has_starlette)


def _unpack_type_arg(expr: ast.expr) -> list[ast.expr]:
    match expr:
        case ast.Tuple(elts=elts):
            unpacked: list[ast.expr] = []
            for elt in elts:
                unpacked.extend(_unpack_type_arg(elt))
            return unpacked
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return [*_unpack_type_arg(left), *_unpack_type_arg(right)]
        case _:
            return [expr]


def _partition_match_case(context: PythonFileContext, case: ast.match_case) -> _ExceptionPartition:
    fastapi_nodes: list[ast.expr] = []
    has_unconditional_starlette = False
    for match_cls in _subject_match_classes(case.pattern):
        kind = _resolve_http_exception_kind(context, match_cls.cls)
        if kind == "fastapi":
            fastapi_nodes.append(match_cls.cls)
        elif kind == "starlette" and case.guard is None and not match_cls.patterns and not match_cls.kwd_attrs:
            has_unconditional_starlette = True
    return _ExceptionPartition(tuple(fastapi_nodes), has_unconditional_starlette)


def _subject_match_classes(pattern: ast.pattern) -> list[ast.MatchClass]:
    match pattern:
        case ast.MatchClass():
            return [pattern]
        case ast.MatchOr(patterns=patterns):
            found: list[ast.MatchClass] = []
            for sub in patterns:
                found.extend(_subject_match_classes(sub))
            return found
        case ast.MatchAs(pattern=inner) if inner is not None:
            return _subject_match_classes(inner)
        case _:
            return []


def _is_starlette_bound_expr(context: PythonFileContext, expr: ast.expr, start: ast.AST) -> bool:
    if not isinstance(expr, ast.Name):
        return False
    name = expr.id
    current = context.parents.get(start)
    while current is not None:
        match current:
            case ast.ExceptHandler(name=bound_name, type=exc_type) if bound_name == name:
                return (
                    isinstance(context.parents.get(current), ast.Try)
                    and exc_type is not None
                    and _resolve_http_exception_kind(context, exc_type) == "starlette"
                )
            case ast.FunctionDef(args=args) | ast.AsyncFunctionDef(args=args):
                for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
                    if arg.arg == name:
                        return (
                            arg.annotation is not None
                            and _resolve_http_exception_kind(context, arg.annotation) == "starlette"
                        )
            case _:
                pass
        current = context.parents.get(current)
    return False


def _if_chain_starlette_relation(context: PythonFileContext, call: ast.Call, func_name: str) -> _IfChainRelation:
    target_key = ast.unparse(call.args[0])
    if (if_node := _enclosing_if_test(context, call)) is None:
        return "narrow"
    root = if_node
    while isinstance((parent := context.parents.get(root)), ast.If) and parent.orelse == [root]:
        root = parent
    seen_self = False
    branch: ast.If | None = root
    while branch is not None:
        if branch is if_node:
            seen_self = True
        elif _is_unconditional_starlette_check(context, branch.test, func_name, target_key):
            if not seen_self:
                return "redundant"
            if _is_positive_conjunct(if_node.test, call):
                return "split"
        branch = branch.orelse[0] if len(branch.orelse) == 1 and isinstance(branch.orelse[0], ast.If) else None
    return "narrow"


def _is_positive_conjunct(test: ast.expr, target: ast.expr) -> bool:
    if test is target:
        return True
    return (
        isinstance(test, ast.BoolOp)
        and isinstance(test.op, ast.And)
        and any(_is_positive_conjunct(value, target) for value in test.values)
    )


def _enclosing_if_test(context: PythonFileContext, node: ast.AST) -> ast.If | None:
    child: ast.AST = node
    current = context.parents.get(node)
    while current is not None and not isinstance(current, _SCOPE_TYPES):
        if isinstance(current, ast.If):
            return current if current.test is child else None
        child = current
        current = context.parents.get(current)
    return None


def _is_unconditional_starlette_check(
    context: PythonFileContext, test: ast.expr, func_name: str, target_key: str
) -> bool:
    return (
        isinstance(test, ast.Call)
        and isinstance(test.func, ast.Name)
        and test.func.id == func_name
        and context.imports.builtin_is_unshadowed(func_name)
        and len(test.args) == _TYPECHECK_ARITY
        and not test.keywords
        and ast.unparse(test.args[0]) == target_key
        and _partition_nodes(context, _unpack_type_arg(test.args[1])).has_starlette
    )


def _collect_registrations(context: PythonFileContext) -> list[_Registration]:
    registrations: list[_Registration] = []
    decorator_calls: set[int] = set()

    for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        scope_id = _enclosing_scope_id(context, fn)
        handler_key = f"func:{id(fn)}"
        for dec in fn.decorator_list:
            if not (
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Attribute)
                and dec.func.attr == "exception_handler"
            ):
                continue
            decorator_calls.add(id(dec))
            exc_arg = _exc_class_argument(dec)
            if exc_arg is None or (kind := _resolve_http_exception_kind(context, exc_arg)) is None:
                continue
            registrations.append(
                _Registration(
                    kind=kind,
                    target=_TargetScope(scope_id=scope_id, target_key=ast.unparse(dec.func.value)),
                    handler_key=handler_key,
                    node=dec,
                )
            )

    for call in context.nodes(ast.Call):
        if id(call) in decorator_calls:
            continue
        scope_id = _enclosing_scope_id(context, call)
        if (method_reg := _method_registration(context, call, scope_id)) is not None:
            registrations.append(method_reg)
        registrations.extend(_dict_registrations(context, call, scope_id))

    return registrations


def _method_registration(context: PythonFileContext, call: ast.Call, scope_id: int) -> _Registration | None:
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in {"exception_handler", "add_exception_handler"}:
        return None
    exc_arg = _exc_class_argument(call)
    if exc_arg is None or (kind := _resolve_http_exception_kind(context, exc_arg)) is None:
        return None
    handler_key = _method_handler_key(context, call, call.func.attr)
    return _Registration(
        kind=kind,
        target=_TargetScope(scope_id=scope_id, target_key=ast.unparse(call.func.value)),
        handler_key=handler_key,
        node=call,
    )


def _method_handler_key(context: PythonFileContext, call: ast.Call, attr: str) -> str | None:
    if attr == "add_exception_handler":
        handler_arg = (
            call.args[1]
            if len(call.args) > 1
            else next((kw.value for kw in call.keywords if kw.arg == "handler"), None)
        )
        return f"expr:{ast.unparse(handler_arg)}" if handler_arg is not None else None
    parent = context.parents.get(call)
    if isinstance(parent, ast.Call) and parent.func is call and len(parent.args) == 1 and not parent.keywords:
        return f"expr:{ast.unparse(parent.args[0])}"
    return None


def _dict_registrations(context: PythonFileContext, call: ast.Call, scope_id: int) -> Sequence[_Registration]:
    found: list[_Registration] = []
    for kw in call.keywords:
        if kw.arg != "exception_handlers" or not isinstance(kw.value, ast.Dict):
            continue
        target_key = _assigned_target_key(context, call) or f"dict:{id(kw.value)}"
        target = _TargetScope(scope_id=scope_id, target_key=target_key)
        for key, value in zip(kw.value.keys, kw.value.values, strict=True):
            if key is None or (kind := _resolve_http_exception_kind(context, key)) is None:
                continue
            found.append(
                _Registration(
                    kind=kind,
                    target=target,
                    handler_key=f"expr:{ast.unparse(value)}",
                    node=key,
                )
            )
    return found


def _assigned_target_key(context: PythonFileContext, call: ast.Call) -> str | None:
    match context.parents.get(call):
        case ast.Assign(targets=[target], value=value) if value is call:
            return ast.unparse(target)
        case ast.AnnAssign(target=target, value=value) if value is call:
            return ast.unparse(target)
        case _:
            return None


def _resolve_http_exception_kind(context: PythonFileContext, node: ast.expr) -> _ExceptionOrigin | None:
    imports = context.imports
    if imports.resolves(node, sources=_FASTAPI_EXCEPTION_MODULES, symbol="HTTPException") or (
        isinstance(node, ast.Attribute)
        and node.attr == "HTTPException"
        and imports.resolves(node.value, sources=_FASTAPI_ROOT, symbol="exceptions")
    ):
        return "fastapi"
    if imports.resolves(node, sources=_STARLETTE_EXCEPTION_MODULES, symbol="HTTPException") or (
        isinstance(node, ast.Attribute)
        and node.attr == "HTTPException"
        and imports.resolves(node.value, sources=_STARLETTE_ROOT, symbol="exceptions")
    ):
        return "starlette"
    return None


def _enclosing_scope_id(context: PythonFileContext, node: ast.AST) -> int:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, _SCOPE_TYPES):
        current = context.parents.get(current)
    return id(current) if current is not None else id(context.tree)


def _exc_class_argument(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == "exc_class_or_status_code"), None)
