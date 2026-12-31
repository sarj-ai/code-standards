import ast
from itertools import takewhile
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
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._logging import LOG_METHODS, is_logger_expr
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_BROAD: Final = frozenset({"Exception", "BaseException"})
_NON_MESSAGE_KEYWORDS: Final = frozenset({"exc_info", "exception", "stack_info", "stacklevel"})
_TEXT_METHODS: Final = frozenset(
    {"casefold", "encode", "lower", "lstrip", "partition", "rstrip", "split", "splitlines", "strip", "upper"}
)
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_EXITS: Final = (ast.Return, ast.Raise, ast.Continue, ast.Break)
_MESSAGE = (
    "This log line repeats the text of an exception that can be of any type. The text can quote a provider's reply, a "
    "request address or customer data. Log `type(error).__name__` instead, and the status code when the type has one."
)
_TRACEBACK_MESSAGE = (
    f"{_MESSAGE} The traceback attached to this line ends with the same text, so removing this value is not enough: "
    "log without the traceback, or through a sink that leaves out the messages of exceptions."
)
_REJECTED = """\
from loguru import logger


async def close_room(rooms, room_id: str) -> None:
    try:
        await rooms.delete(room_id)
    except Exception as error:
        logger.warning("Could not close the room", room_id=room_id, error=str(error))
"""
_ACCEPTED = _REJECTED.replace("error=str(error)", "error_type=type(error).__name__")
_REJECTED_TASK = """\
import asyncio

from loguru import logger


def report(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and (error := task.exception()) is not None:
        logger.error(f"Saving the note failed: {error}")
"""
_ACCEPTED_TASK = _REJECTED_TASK.replace("{error}", "{type(error).__name__}")


@final
class NoUnknownErrorTextInLog(Rule):
    id = "no-unknown-error-text-in-log"
    code = "SARJ854"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not log the text of an exception that can be of any type.",
        rationale=(
            "A handler for `Exception`, or a helper that receives one, cannot know who wrote the text of the error. "
            "Provider SDKs put the reply in it, HTTP clients the address and database drivers the rejected row. "
            "Logging it copies names, phone numbers, tokens or model output into log storage, where masks that look "
            "at field names do not find them."
        ),
        remediation=(
            "Log `type(error).__name__`, the status code when the type has one, and an identifier you control. To "
            "keep the text of an error your own code raises, name its class in an `except` clause, an `isinstance` "
            "check or a `case`. A traceback ends with the same text, so on a line that attaches one, also drop the "
            "traceback or use a sink that leaves out the messages of exceptions."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Follows four sources: a name bound by `except Exception` or `except BaseException`, a parameter "
                "annotated with one of them, the result of a call `.exception()` on a task or future, and a value "
                "that an `isinstance` check or a `case` narrows to one of them."
            ),
            (
                "A handler counts only when its `try` body waits for other work: `await`, `async with`, `async for`, "
                "`yield` or `.result()`. Without one of these the body is taken to run local code, whose errors hold no "
                "outside text, so blocking clients and database drivers are missed."
            ),
            (
                "Reports recognized logger calls whose arguments or `bind()` fields hold the error itself, `str()`, "
                "`repr()`, its `args`, or an f-string, `%`, `+`, `format()`, slice, `or`, conditional or container of "
                "these, also through local variables."
            ),
            (
                "An error narrowed to a named class is accepted, whatever that class puts in its text. Handlers for "
                "named classes are left to the rules for transport and validation errors."
            ),
            (
                "A line that only attaches a traceback, with `logger.exception`, `exc_info` or `opt(exception=...)`, "
                "is not reported, although a traceback shows the same text. Neither are other functions that receive "
                "the error, closures over it, `traceback.format_exc()`, loggers with other names, and errors that are "
                "raised again with the text inside."
            ),
            (
                "The rule cannot see that the awaited code only raises errors whose text is safe, or that the log is a "
                "person's own terminal. Name the expected class there. `except*` is not checked, and tests and generated "
                "files are excluded."
            ),
        ),
        examples={
            "logs-any-error-text": RuleExample(
                title="The text of any failure reaches the log",
                outcome=ExampleOutcome.MATCH,
                files={"rooms/closing.py": _REJECTED},
                focus_path="rooms/closing.py",
                expected_count=1,
                public=True,
            ),
            "logs-any-error-type": RuleExample(
                title="The log keeps the type of the failure",
                outcome=ExampleOutcome.NO_MATCH,
                files={"rooms/closing.py": _ACCEPTED},
                focus_path="rooms/closing.py",
                expected_count=0,
                public=True,
            ),
            "logs-task-error-text": RuleExample(
                title="A task callback logs the text of the failure",
                outcome=ExampleOutcome.MATCH,
                files={"notes/saving.py": _REJECTED_TASK},
                focus_path="notes/saving.py",
                expected_count=1,
                public=True,
                scenario="task-callback",
            ),
            "logs-task-error-type": RuleExample(
                title="A task callback logs the type of the failure",
                outcome=ExampleOutcome.NO_MATCH,
                files={"notes/saving.py": _ACCEPTED_TASK},
                focus_path="notes/saving.py",
                expected_count=0,
                public=True,
                scenario="task-callback",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not any(name in context.symbol_source for name in ("Exception", "exception"))
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        errors = _UnknownErrors(context)
        return [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                _TRACEBACK_MESSAGE if _attaches_traceback(call) else _MESSAGE,
                severity=Severity.WARNING,
            )
            for call in _log_calls(context)
            if not context.suppressions.is_suppressed(call.lineno, self.code)
            and any(errors.is_rendered_by(value) for value in _logged_values(call))
        ]


@final
class _UnknownErrors:
    def __init__(self, context: PythonFileContext) -> None:
        self.parents = context.parents
        self.imports = context.imports

    def is_rendered_by(self, value: ast.expr) -> bool:
        pending = [value]
        seen: set[ast.expr] = set()
        while pending:
            node = pending.pop()
            if node in seen:
                continue
            seen.add(node)
            match node:
                case ast.Name(id=name):
                    origin = self._origin(node, name)
                    if origin is True:
                        return True
                    pending.extend(origin or ())
                case ast.Call(func=ast.Attribute(value=receiver, attr="exception"), args=[], keywords=[]):
                    if not is_logger_expr(receiver):
                        return True
                case _:
                    pending.extend(_rendered_parts(node, self.imports))
        return False

    def _origin(self, node: ast.AST, name: str) -> bool | list[ast.expr]:
        child = node
        while (parent := self.parents.get(child)) is not None:
            found = self._bound_before(parent, child, name)
            if found is None:
                found = self._bound_in_header(parent, child, name)
            if found is not None:
                return found
            if isinstance(parent, _SCOPES):
                return False
            child = parent
        return False

    def _bound_in_header(self, parent: ast.AST, child: ast.AST, name: str) -> bool | list[ast.expr] | None:
        match parent:
            case ast.If(test=test, body=body) | ast.While(test=test, body=body):
                if child is test:
                    return None
                narrowed = self._narrowed(test, name, holds=child in body)
                return _stored_in([test], name) if narrowed is None else narrowed
            case ast.IfExp(test=test, body=body):
                return None if child is test else self._narrowed(test, name, holds=child is body)
            case ast.ExceptHandler(name=bound, type=caught) if bound == name:
                attempt = self.parents.get(parent)
                return isinstance(attempt, ast.Try) and self._is_broad(caught) and _waits_for_other_work(attempt.body)
            case ast.match_case(pattern=pattern):
                return self._bound_by_case(parent, pattern, name)
            case ast.For(target=target) | ast.AsyncFor(target=target):
                return _stored_in([target], name) if child is not parent.iter else None
            case ast.With(items=items) | ast.AsyncWith(items=items):
                return _stored_in(items, name) if child not in items else None
            case ast.FunctionDef(args=arguments) | ast.AsyncFunctionDef(args=arguments):
                return any(
                    argument.arg == name and self._is_broad(argument.annotation)
                    for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
                )
            case _:
                return None

    def _bound_by_case(self, case: ast.match_case, pattern: ast.pattern, name: str) -> bool | list[ast.expr] | None:
        match = self.parents.get(case)
        if not isinstance(match, ast.Match):
            return None
        match pattern:
            case ast.MatchAs(pattern=None, name=bound) if bound == name:
                return [match.subject]
            case ast.MatchAs(pattern=ast.pattern() as inner, name=bound) if bound == name:
                return self._pattern_is_broad(inner) is True
            case _ if any(_captures(part, name) for part in _walk_scope([pattern])):
                return False
            case _:
                pass
        match match.subject:
            case ast.Name(id=subject) | ast.NamedExpr(target=ast.Name(id=subject)) if subject == name:
                narrowed = self._pattern_is_broad(pattern)
                return _stored_in([match.subject], name) if narrowed is None else narrowed
            case _:
                return _stored_in([match.subject], name)

    def _pattern_is_broad(self, pattern: ast.pattern) -> bool | None:
        match pattern:
            case ast.MatchClass(cls=cls):
                return self._is_broad(cls)
            case ast.MatchOr(patterns=patterns):
                kinds = [self._pattern_is_broad(item) for item in patterns]
                return None if None in kinds else any(kinds)
            case ast.MatchAs(pattern=ast.pattern() as inner):
                return self._pattern_is_broad(inner)
            case ast.MatchSingleton():
                return False
            case _:
                return None

    def _bound_before(self, parent: ast.AST, child: ast.AST, name: str) -> bool | list[ast.expr] | None:
        for earlier in _earlier_statements(parent, child):
            match earlier:
                case ast.Assert(test=test):
                    narrowed = self._narrowed(test, name, holds=True)
                case ast.If(test=test, body=[*_, last], orelse=[]) if isinstance(last, _EXITS):
                    narrowed = self._narrowed(test, name, holds=False)
                case _:
                    narrowed = None
            found = _stored_in([earlier], name) if narrowed is None else narrowed
            if found is not None:
                return found
        return None

    def _narrowed(self, test: ast.expr, name: str, *, holds: bool) -> bool | None:
        match test:
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return self._narrowed(operand, name, holds=not holds)
            case ast.BoolOp(op=operator, values=values):
                kinds = [self._narrowed(value, name, holds=holds) for value in values]
                return _narrowed_by_all(kinds) if isinstance(operator, ast.And) is holds else _narrowed_by_any(kinds)
            case _ if holds and (classes := _checked_classes(test, name)) is not None:
                return self._is_broad(classes)
            case _:
                return None

    def _is_broad(self, node: ast.expr | None) -> bool:
        pending = [node]
        while pending:
            match pending.pop():
                case ast.Name(id=name) if name in _BROAD and self.imports.builtin_is_unshadowed(name):
                    return True
                case ast.Tuple(elts=elements):
                    pending.extend(elements)
                case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                    pending.extend((left, right))
                case ast.Subscript(value=ast.Name(id="Optional") | ast.Attribute(attr="Optional"), slice=inner):
                    pending.append(inner)
                case _:
                    pass
        return False


def _narrowed_by_all(kinds: Sequence[bool | None]) -> bool | None:
    known = [kind for kind in kinds if kind is not None]
    return all(known) if known else None


def _narrowed_by_any(kinds: Sequence[bool | None]) -> bool | None:
    return None if None in kinds else any(kinds)


def _checked_classes(test: ast.expr, name: str) -> ast.expr | None:
    match test:
        case (
            ast.Call(
                func=ast.Name(id="isinstance"),
                args=[ast.Name(id=checked) | ast.NamedExpr(target=ast.Name(id=checked)), classes],
            )
            | ast.Compare(
                left=ast.Call(func=ast.Name(id="type"), args=[ast.Name(id=checked)]),
                ops=[ast.Is() | ast.Eq()],
                comparators=[classes],
            )
        ) if checked == name:
            return classes
        case _:
            return None


def _log_calls(context: PythonFileContext) -> Iterator[ast.Call]:
    for call in context.nodes(ast.Call):
        match call.func:
            case ast.Attribute(value=receiver, attr=method) if method in LOG_METHODS and is_logger_expr(receiver):
                yield call
            case _:
                pass


def _logged_values(call: ast.Call) -> Iterator[ast.expr]:
    yield from call.args
    yield from (field.value for field in call.keywords if field.arg not in _NON_MESSAGE_KEYWORDS)
    yield from (field.value for field in _chained_fields(call, "bind"))


def _attaches_traceback(call: ast.Call) -> bool:
    if isinstance(call.func, ast.Attribute) and call.func.attr == "exception":
        return True
    fields = [field.value for field in call.keywords if field.arg == "exc_info"]
    fields.extend(field.value for field in _chained_fields(call, "opt") if field.arg == "exception")
    return any(not isinstance(value, ast.Constant) or bool(value.value) for value in fields)


def _chained_fields(call: ast.Call, method: str) -> Iterator[ast.keyword]:
    current: ast.expr = call
    while isinstance(current, ast.Call) and isinstance(current.func, ast.Attribute):
        if current is not call and current.func.attr == method:
            yield from current.keywords
        current = current.func.value


def _rendered_parts(node: ast.expr, imports: ImportIndex) -> Sequence[ast.expr]:
    match node:
        case ast.Call(func=ast.Name(id="str" | "repr" as renderer), args=[value]) if imports.builtin_is_unshadowed(
            renderer
        ):
            return [value]
        case ast.Call(func=ast.Attribute(value=ast.Constant(), attr="format"), args=values, keywords=fields):
            return [*values, *(field.value for field in fields)]
        case ast.Call(func=ast.Attribute(value=ast.Call() | ast.Name() as value, attr=method)) if (
            method in _TEXT_METHODS
        ):
            return [value]
        case (
            ast.Attribute(value=value, attr="args")
            | ast.NamedExpr(value=value)
            | ast.Subscript(value=value)
            | ast.Starred(value=value)
            | ast.FormattedValue(value=value)
        ):
            return [value]
        case ast.IfExp(body=body, orelse=orelse):
            return [body, orelse]
        case ast.BinOp(left=left, op=ast.Mod() | ast.Add(), right=right):
            return [left, right]
        case ast.JoinedStr(values=values) | ast.BoolOp(values=values):
            return values
        case ast.Tuple(elts=values) | ast.List(elts=values) | ast.Set(elts=values) | ast.Dict(values=values):
            return values
        case _:
            return ()


def _earlier_statements(parent: ast.AST, child: ast.AST) -> Iterator[ast.stmt]:
    match parent:
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            suites: list[list[ast.stmt]] = [body, orelse, finalbody]
            if child in handlers:
                yield from reversed(body)
                return
            if child in orelse:
                yield from _before(orelse, child)
                yield from reversed(body)
                return
            if child in finalbody:
                yield from _before(finalbody, child)
                yield from reversed(orelse)
                yield from reversed(body)
                return
        case ast.If(body=body, orelse=orelse) | ast.While(body=body, orelse=orelse):
            suites = [body, orelse]
        case ast.For(body=body, orelse=orelse) | ast.AsyncFor(body=body, orelse=orelse):
            suites = [body, orelse]
        case (
            ast.With(body=body)
            | ast.AsyncWith(body=body)
            | ast.ExceptHandler(body=body)
            | ast.match_case(body=body)
            | ast.FunctionDef(body=body)
            | ast.AsyncFunctionDef(body=body)
            | ast.Module(body=body)
        ):
            suites = [body]
        case _:
            return
    for suite in suites:
        if child in suite:
            yield from _before(suite, child)


def _before(suite: Sequence[ast.stmt], child: ast.AST) -> Iterator[ast.stmt]:
    yield from reversed(list(takewhile(lambda statement: statement is not child, suite)))


def _waits_for_other_work(body: Sequence[ast.stmt]) -> bool:
    return any(_waits(node) for node in _walk_scope(body))


def _waits(node: ast.AST) -> bool:
    match node:
        case (
            ast.Await()
            | ast.AsyncWith()
            | ast.AsyncFor()
            | ast.Yield()
            | ast.YieldFrom()
            | ast.comprehension(is_async=1)
            | ast.Call(func=ast.Attribute(attr="result"), args=[], keywords=[])
        ):
            return True
        case _:
            return False


def _stored_in(nodes: Sequence[ast.AST], name: str) -> list[ast.expr] | None:
    values: list[ast.expr] = []
    is_stored = False
    for node in _walk_scope(nodes):
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=stored)], value=value)
                | ast.AnnAssign(target=ast.Name(id=stored), value=ast.expr() as value)
                | ast.NamedExpr(target=ast.Name(id=stored), value=value)
            ) if stored == name:
                values.append(value)
            case ast.AugAssign(target=ast.Name(id=stored) as target, value=value) if stored == name:
                values.extend((value, target))
            case ast.Name(id=stored, ctx=ast.Store()) if stored == name:
                is_stored = True
            case _:
                pass
    return values if values or is_stored else None


def _captures(node: ast.AST, name: str) -> bool:
    match node:
        case ast.MatchAs(name=captured) | ast.MatchStar(name=captured) | ast.MatchMapping(rest=captured):
            return captured == name
        case _:
            return False


def _walk_scope(nodes: Sequence[ast.AST]) -> Iterator[ast.AST]:
    pending = [node for node in reversed(nodes) if not isinstance(node, _SCOPES)]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed([child for child in child_nodes(node) if not isinstance(child, _SCOPES)]))
