import ast
from collections import Counter
from dataclasses import dataclass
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
    from collections.abc import Callable, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_BROAD: Final = frozenset({"Exception", "BaseException"})
_NOT_LOGGED_AS_TEXT: Final = frozenset({"exc_info", "stacklevel"})
_BINDING_METHODS: Final = frozenset({"bind", "contextualize"})
_TEXT_METHODS: Final = frozenset(
    {
        "casefold",
        "encode",
        "lower",
        "lstrip",
        "partition",
        "removeprefix",
        "removesuffix",
        "replace",
        "rstrip",
        "split",
        "splitlines",
        "strip",
        "upper",
    }
)
_FILLING_METHODS: Final = frozenset({"add", "append", "extend", "insert", "setdefault", "update"})
_RENDERERS: Final = frozenset({"ascii", "dict", "format", "list", "repr", "str", "tuple"})
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_MOST_CHECKS_PER_VALUE: Final = 8
_MESSAGE = (
    "This log line repeats the text of an exception that can be of any type. The text can quote a provider's reply, a "
    "request address or customer data. Log `type(error).__name__` instead, and the status code when the type has one. "
    "A traceback on the same line repeats the text too: leave it out, or use a sink that drops the messages of exceptions."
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
                "`.result()`, or `yield` in a context manager or fixture. Without one of these the body is taken to run local code, whose errors hold no "
                "outside text, so blocking clients and database drivers are missed."
            ),
            (
                "Reports recognized logger calls, `bind()` and `contextualize()` whose values hold the error itself, "
                "`str()`, `repr()`, its `args`, or an f-string, `%`, `+`, `format()`, `join()`, slice, `or`, conditional, "
                "comprehension or container of these. Local variables are followed on the paths that can reach the log "
                "line, except where an expression binds them only sometimes, as in `ready and (text := str(error))`."
            ),
            (
                "An error narrowed to a named class is accepted, whatever that class puts in its text: by `isinstance`, "
                "`type()`, a `case` or its guard, `assert`, or a branch that leaves otherwise. Checks made by other "
                "functions are not understood. Handlers for named classes are left to the rules for transport and "
                "validation errors."
            ),
            (
                "A line that only attaches a traceback, with `logger.exception`, `exc_info` or `opt(exception=...)`, "
                "is not reported, although a traceback shows the same text. Neither are other functions that receive "
                "the error, closures over it, a loop over collected errors, a value read from a dictionary by key, "
                "`traceback.format_exc()`, loggers with other names, and errors that are raised again with the text "
                "inside."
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
            Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for call in _log_calls(context)
            if not context.suppressions.is_suppressed(call.lineno, self.code)
            and any(errors.is_rendered_by(value) for value in _logged_values(call))
        ]


@dataclass(frozen=True, slots=True)
class _Use:
    node: ast.expr
    known: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Store:
    name: str
    value: ast.expr


@dataclass(frozen=True, slots=True)
class _Step:
    statement: ast.stmt
    always_runs: bool


@dataclass(frozen=True, slots=True)
class _Branch:
    test: ast.expr | None
    body: Sequence[ast.stmt]


@dataclass(frozen=True, slots=True)
class _Reach:
    values: tuple[ast.expr, ...]
    passes: bool


_UNTOUCHED: Final = _Reach((), passes=True)


@final
class _Trail:
    def __init__(self, name: str, known: frozenset[str]) -> None:
        self.name = name
        self.known = set(known)
        self.uses: list[_Use] = []
        self.is_error = False
        self.is_unknown = False
        self.ended = False

    def learn(self, checked: frozenset[str], kind_of: Callable[[str], bool | None]) -> None:
        for name in checked:
            kind = kind_of(name)
            if kind is False:
                self.known.add(name)
            self.is_error |= kind is True and name == self.name

    def forget(self, names: frozenset[str]) -> None:
        self.known -= names

    def add(self, values: Sequence[ast.expr]) -> None:
        known = frozenset(self.known)
        self.uses.extend(_Use(value, known) for value in values)

    def end(self, *, is_unknown: bool) -> None:
        self.is_unknown = is_unknown
        self.ended = True


@final
class _UnknownErrors:
    def __init__(self, context: PythonFileContext) -> None:
        self.parents = context.parents
        self.imports = context.imports
        self.safe: set[_Use] = set()
        self.bound: dict[ast.AST, frozenset[str]] = {}
        self.checked: dict[ast.AST, frozenset[str]] = {}

    def is_rendered_by(self, value: ast.expr) -> bool:
        pending = [_Use(value, frozenset())]
        seen: set[_Use] = set()
        times = Counter[ast.expr]()
        while pending:
            use = pending.pop()
            if times[use.node] >= _MOST_CHECKS_PER_VALUE:
                use = _Use(use.node, frozenset())
            if use in seen or use in self.safe:
                continue
            seen.add(use)
            times[use.node] += 1
            if (parts := self._parts(use)) is None:
                return True
            pending.extend(parts)
        self.safe |= seen
        return False

    def _parts(self, use: _Use) -> Sequence[_Use] | None:
        match use.node:
            case ast.Name(id=name) if name in use.known:
                return ()
            case ast.Name(id=name):
                trail = self._trail(use, name)
                return None if trail.is_unknown else trail.uses
            case ast.Call() if _is_task_error(use.node):
                return None
            case _:
                return [_Use(part, use.known) for part in _rendered_parts(use.node, self.imports)]

    def _trail(self, use: _Use, name: str) -> _Trail:
        trail = _Trail(name, use.known)
        child: ast.AST = use.node
        while not trail.ended and (parent := self.parents.get(child)) is not None:
            for step in _earlier(parent, child):
                self._follow_step(trail, step)
                if trail.ended:
                    return trail
            self._follow_header(trail, parent, child)
            child = parent
        return trail

    def _follow_step(self, trail: _Trail, step: _Step) -> None:
        statement, name = step.statement, trail.name
        if step.always_runs:
            trail.learn(self._checked_in(statement), lambda checked: self._kind_after(statement, checked))
        is_named = name in trail.known
        trail.forget(self._bound_names(statement))
        if is_named:
            trail.add(self._replacements(statement, name))
            trail.end(is_unknown=False)
        elif name in self._bound_names(statement):
            always = step.always_runs
            reach = self._after(statement, name) if always else _Reach(_stored([statement], name), passes=True)
            trail.add(reach.values)
            if not reach.passes:
                trail.end(is_unknown=trail.is_error)

    def _replacements(self, statement: ast.stmt, name: str) -> Sequence[ast.expr]:
        if not isinstance(statement, ast.If):
            return ()
        return [
            value
            for branch in _branches(statement)
            if _completes(branch.body) and self._is_replaced(branch.body, name)
            for value in self._after_suite(branch.body, name).values
        ]

    def _is_replaced(self, suite: Sequence[ast.stmt], name: str) -> bool:
        return not self._after_suite(suite, name).passes and self._kind_after_suite(suite, name) is None

    def _follow_header(self, trail: _Trail, parent: ast.AST, child: ast.AST) -> None:
        trail.learn(_checked_names(self._conditions(parent)), lambda name: self._kind_inside(parent, child, name))
        if trail.name in trail.known:
            trail.end(is_unknown=False)
            return
        trail.forget(self._header_names(parent, child))
        match self._binding(parent, child, trail.name, is_error=trail.is_error):
            case bool() as is_unknown:
                trail.end(is_unknown=is_unknown)
            case [*values]:
                trail.add(values)
                trail.end(is_unknown=False)
            case _:
                pass

    def _header_names(self, parent: ast.AST, child: ast.AST) -> frozenset[str]:
        match parent:
            case ast.ExceptHandler(name=str() as name):
                return frozenset({name})
            case ast.match_case(pattern=pattern):
                return self._bound_names(pattern)
            case _:
                return frozenset(name for header in _headers(parent, child) for name in self._bound_names(header))

    def _checked_in(self, statement: ast.stmt) -> frozenset[str]:
        if not isinstance(statement, ast.If | ast.Match | ast.Assert):
            return frozenset()
        if (checked := self.checked.get(statement)) is None:
            checked = self.checked[statement] = _checked_names([statement])
        return checked

    def _conditions(self, parent: ast.AST) -> list[ast.AST]:
        match parent:
            case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test):
                return [test]
            case ast.BoolOp(values=values):
                return [*values]
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                return [test for generator in parent.generators for test in generator.ifs]
            case ast.match_case(guard=guard):
                match = self.parents.get(parent)
                subject = ast.Match(match.subject, []) if isinstance(match, ast.Match) else None
                return [node for node in (subject, guard) if node is not None]
            case _:
                return []

    def _kind_inside(self, parent: ast.AST, child: ast.AST, name: str) -> bool | None:
        match parent:
            case ast.If(test=test, body=body) | ast.While(test=test, body=body) if child is not test:
                return self._kind(test, name, holds=child in body)
            case ast.IfExp(test=test, body=body) if child is not test:
                return self._kind(test, name, holds=child is body)
            case ast.BoolOp(op=operator, values=values):
                earlier = takewhile(lambda value: value is not child, values)
                return _all_of([self._kind(value, name, holds=isinstance(operator, ast.And)) for value in earlier])
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp() if child not in parent.generators:
                return _all_of(
                    [self._kind(test, name, holds=True) for generator in parent.generators for test in generator.ifs]
                )
            case ast.match_case():
                match = self.parents.get(parent)
                return self._case_kind(match.subject, parent, name) if isinstance(match, ast.Match) else None
            case _:
                return None

    def _kind_after(self, statement: ast.stmt, name: str) -> bool | None:
        match statement:
            case ast.Assert(test=test):
                return self._kind(test, name, holds=True)
            case ast.If():
                return self._kind_after_if(statement, name)
            case ast.Match(subject=subject, cases=cases):
                kinds = [
                    _all_of([self._case_kind(subject, case, name), self._kind_after_suite(case.body, name)])
                    for case in cases
                    if _completes(case.body)
                ]
                return _any_of(kinds if any(_catches_all(case) for case in cases) else [*kinds, None])
            case _:
                return None

    def _kind_after_if(self, statement: ast.If, name: str) -> bool | None:
        kinds: list[bool | None] = []
        failed: list[bool | None] = []
        for branch in _branches(statement):
            passed = None if branch.test is None else self._kind(branch.test, name, holds=True)
            if _completes(branch.body) and not self._is_replaced(branch.body, name):
                kinds.append(_all_of([*failed, passed, self._kind_after_suite(branch.body, name)]))
            if branch.test is not None:
                failed.append(self._kind(branch.test, name, holds=False))
        return _any_of(kinds)

    def _kind_after_suite(self, suite: Sequence[ast.stmt], name: str) -> bool | None:
        return _all_of([self._kind_after(statement, name) for statement in suite])

    def _case_kind(self, subject: ast.expr, case: ast.match_case, name: str) -> bool | None:
        guard = None if case.guard is None else self._kind(case.guard, name, holds=True)
        match subject:
            case ast.Name(id=matched) | ast.NamedExpr(target=ast.Name(id=matched)) if matched == name:
                return _all_of([guard, self._pattern_kind(case.pattern)])
            case _:
                return guard

    def _pattern_kind(self, pattern: ast.pattern) -> bool | None:
        match pattern:
            case ast.MatchClass(cls=cls):
                return self._is_broad(cls)
            case ast.MatchOr(patterns=patterns):
                return _any_of([self._pattern_kind(item) for item in patterns])
            case ast.MatchAs(pattern=ast.pattern() as inner):
                return self._pattern_kind(inner)
            case ast.MatchSingleton() | ast.MatchValue():
                return False
            case _:
                return None

    def _kind(self, test: ast.expr, name: str, *, holds: bool) -> bool | None:
        match test:
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return self._kind(operand, name, holds=not holds)
            case ast.BoolOp(op=operator, values=values):
                kinds = [self._kind(value, name, holds=holds) for value in values]
                return _all_of(kinds) if isinstance(operator, ast.And) is holds else _any_of(kinds)
            case ast.expr() if (check := _class_check(test)) is not None and check.name == name:
                return self._is_broad(check.classes) if holds is not check.negated else None
            case _:
                return None

    def _binding(
        self, parent: ast.AST, child: ast.AST, name: str, *, is_error: bool
    ) -> bool | Sequence[ast.expr] | None:
        match parent:
            case ast.ExceptHandler(name=bound, type=caught) if bound == name:
                attempt = self.parents.get(parent)
                is_unknown = isinstance(attempt, ast.Try) and self._is_broad(caught) and self._waits(attempt.body)
                return is_unknown or []
            case ast.match_case(pattern=pattern):
                return self._captured(parent, pattern, name, is_error=is_error)
            case ast.FunctionDef(args=arguments) | ast.AsyncFunctionDef(args=arguments) | ast.Lambda(args=arguments):
                return self._is_unknown_parameter(arguments, name, is_error=is_error) or []
            case ast.ClassDef():
                return []
            case _:
                headers = _headers(parent, child)
                is_bound = any(name in self._bound_names(header) for header in headers)
                return (is_error or _stored(headers, name)) if is_bound else None

    def _is_unknown_parameter(self, arguments: ast.arguments, name: str, *, is_error: bool) -> bool:
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
            if argument.arg == name:
                return self._is_broad(argument.annotation) or (is_error and _says_nothing(argument.annotation))
        return False

    def _captured(
        self, case: ast.match_case, pattern: ast.pattern, name: str, *, is_error: bool
    ) -> bool | Sequence[ast.expr] | None:
        match = self.parents.get(case)
        if not isinstance(match, ast.Match):
            return None
        if name in self._bound_names(pattern):
            match pattern:
                case ast.MatchAs(pattern=None):
                    return is_error or [match.subject]
                case ast.MatchAs(pattern=ast.pattern() as inner, name=captured) if captured == name:
                    return is_error or self._pattern_kind(inner) is True or []
                case _:
                    return is_error or []
        if name in self._bound_names(match.subject):
            return is_error or _stored([match.subject], name)
        return None

    def _bound_names(self, node: ast.AST) -> frozenset[str]:
        if (names := self.bound.get(node)) is None:
            names = self.bound[node] = _names_bound_in(node)
        return names

    def _after(self, statement: ast.stmt, name: str) -> _Reach:
        if name not in self._bound_names(statement):
            return _UNTOUCHED
        match statement:
            case ast.If():
                return self._after_if(statement, name)
            case ast.Match(subject=subject, cases=cases):
                ends = [self._after_suite(case.body, name) for case in cases if _completes(case.body)]
                if not any(_catches_all(case) for case in cases):
                    ends.append(_UNTOUCHED)
                return self._through(_merge(ends), [subject], name)
            case (
                ast.For(body=body, orelse=orelse)
                | ast.AsyncFor(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                return _Reach(_stored([*body, *orelse], name), passes=True)
            case ast.With(items=items, body=body) if any(_last_name(item.context_expr) == "suppress" for item in items):
                return _Reach(_stored(body, name), passes=True)
            case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body):
                return self._through(self._after_suite(body, name), items, name)
            case ast.Try() | ast.TryStar():
                return self._after_try(statement, name)
            case ast.Assign() | ast.AnnAssign(value=ast.expr()) | ast.Expr(value=ast.NamedExpr()):
                return _Reach(_stored([statement], name), passes=not _replaces(statement, name))
            case ast.AnnAssign():
                return _UNTOUCHED
            case ast.AugAssign() | ast.Expr():
                return _Reach(_stored([statement], name), passes=True)
            case _:
                return _Reach(_stored([statement], name), passes=False)

    def _after_if(self, statement: ast.If, name: str) -> _Reach:
        ends: list[_Reach] = []
        tests: list[ast.expr] = []
        for branch in _branches(statement):
            if branch.test is not None:
                tests.append(branch.test)
            if _completes(branch.body):
                ends.append(self._through(self._after_suite(branch.body, name), tests, name))
        return _merge(ends)

    def _after_try(self, statement: ast.Try | ast.TryStar, name: str) -> _Reach:
        last = self._after_suite(statement.finalbody, name)
        if not last.passes:
            return last
        ends: list[_Reach] = []
        if _completes([*statement.body, *statement.orelse]):
            ends.append(self._after_suite([*statement.body, *statement.orelse], name))
        for handler in statement.handlers:
            if _completes(handler.body):
                end = self._after_suite(handler.body, name)
                ends.append(_Reach((*end.values, *_stored(statement.body, name)), passes=True) if end.passes else end)
        merged = _merge(ends)
        return _Reach((*last.values, *merged.values), passes=merged.passes)

    def _after_suite(self, suite: Sequence[ast.stmt], name: str) -> _Reach:
        values: list[ast.expr] = []
        for statement in reversed(suite):
            reach = self._after(statement, name)
            values.extend(reach.values)
            if not reach.passes:
                return _Reach(tuple(values), passes=False)
        return _Reach(tuple(values), passes=True)

    def _through(self, end: _Reach, headers: Sequence[ast.AST], name: str) -> _Reach:
        if not end.passes or not any(name in self._bound_names(header) for header in headers):
            return end
        return _Reach((*end.values, *_stored(headers, name)), passes=False)

    def _waits(self, body: Sequence[ast.stmt]) -> bool:
        for node in _walk_scope(body):
            match node:
                case ast.Await() | ast.AsyncWith() | ast.AsyncFor() | ast.comprehension(is_async=1):
                    return True
                case ast.Call(func=ast.Attribute(attr="result")) if _takes_only_a_timeout(node):
                    return True
                case ast.Yield() | ast.YieldFrom() if self._runs_code_of_others(node):
                    return True
                case _:
                    pass
        return False

    def _runs_code_of_others(self, node: ast.AST) -> bool:
        current = self.parents.get(node)
        while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            current = self.parents.get(current)
        if current is None:
            return False
        names = (_last_name(decorator) for decorator in current.decorator_list)
        return any(name is not None and name.endswith(("contextmanager", "fixture")) for name in names)

    def _is_broad(self, node: ast.expr | None) -> bool:
        pending = [node]
        while pending:
            match pending.pop():
                case ast.Name(id=name) if name in _BROAD and self.imports.builtin_is_unshadowed(name):
                    return True
                case ast.Attribute(value=ast.Name(id="builtins"), attr=name) if name in _BROAD:
                    return True
                case ast.Tuple(elts=elements) | ast.Set(elts=elements):
                    pending.extend(elements)
                case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                    pending.extend((left, right))
                case ast.Subscript(value=generic, slice=inner) if _last_name(generic) in {"Optional", "Union"}:
                    pending.append(inner)
                case ast.Constant(value=str() as quoted):
                    pending.append(_parse_annotation(quoted))
                case _:
                    pass
        return False


def _headers(parent: ast.AST, child: ast.AST) -> Sequence[ast.AST]:
    match parent:
        case ast.If(test=test) | ast.While(test=test) if child is not test:
            return [test]
        case ast.For(target=target, iter=source) | ast.AsyncFor(target=target, iter=source) if child is not source:
            return [target]
        case ast.With(items=items) | ast.AsyncWith(items=items) if child not in items:
            return items
        case (
            ast.ListComp(generators=generators)
            | ast.SetComp(generators=generators)
            | ast.DictComp(generators=generators)
            | ast.GeneratorExp(generators=generators)
        ) if child not in generators:
            return [generator.target for generator in generators]
        case _:
            return ()


def _parse_annotation(text: str) -> ast.expr | None:
    try:
        return ast.parse(text.strip(), mode="eval").body
    except SyntaxError, ValueError:
        return None


def _last_name(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case ast.Call(func=called):
            return _last_name(called)
        case _:
            return None


def _says_nothing(annotation: ast.expr | None) -> bool:
    return annotation is None or _last_name(annotation) in {"object", "Any"}


def _all_of(kinds: Sequence[bool | None]) -> bool | None:
    known = [kind for kind in kinds if kind is not None]
    return all(known) if known else None


def _any_of(kinds: Sequence[bool | None]) -> bool | None:
    return None if None in kinds or not kinds else any(kinds)


@dataclass(frozen=True, slots=True)
class _ClassCheck:
    name: str
    classes: ast.expr
    negated: bool = False


def _class_check(test: ast.AST) -> _ClassCheck | None:
    match test:
        case ast.Call(
            func=ast.Name(id="isinstance"),
            args=[ast.Name(id=checked) | ast.NamedExpr(target=ast.Name(id=checked)), classes],
        ):
            return _ClassCheck(checked, classes)
        case (
            ast.Compare(
                left=ast.Call(func=ast.Name(id="type"), args=[ast.Name(id=checked)]),
                ops=[ast.Is() | ast.Eq() | ast.In() | ast.IsNot() | ast.NotEq() | ast.NotIn() as operator],
                comparators=[classes],
            )
            | ast.Compare(
                left=classes,
                ops=[ast.Is() | ast.Eq() | ast.IsNot() | ast.NotEq() as operator],
                comparators=[ast.Call(func=ast.Name(id="type"), args=[ast.Name(id=checked)])],
            )
        ):
            return _ClassCheck(checked, classes, negated=isinstance(operator, ast.IsNot | ast.NotEq | ast.NotIn))
        case _:
            return None


def _checked_names(nodes: Sequence[ast.AST]) -> frozenset[str]:
    names: set[str] = set()
    for part in _walk_scope(nodes):
        match part:
            case ast.Match(subject=ast.Name(id=name) | ast.NamedExpr(target=ast.Name(id=name))):
                names.add(name)
            case _:
                if (check := _class_check(part)) is not None:
                    names.add(check.name)
    return frozenset(names)


def _branches(statement: ast.If) -> Iterator[_Branch]:
    current = statement
    while True:
        yield _Branch(current.test, current.body)
        match current.orelse:
            case [ast.If() as following]:
                current = following
            case orelse:
                yield _Branch(None, orelse)
                return


def _completes(suite: Sequence[ast.stmt]) -> bool:
    return all(_statement_completes(statement) for statement in suite)


def _statement_completes(statement: ast.stmt) -> bool:
    match statement:
        case (
            ast.Return()
            | ast.Raise()
            | ast.Continue()
            | ast.Break()
            | ast.Expr(
                value=ast.Call(
                    func=ast.Name(id="exit" | "quit")
                    | ast.Attribute(value=ast.Name(id="sys"), attr="exit")
                    | ast.Attribute(value=ast.Name(id="os"), attr="_exit")
                )
            )
        ):
            return False
        case ast.If():
            return any(_completes(branch.body) for branch in _branches(statement))
        case ast.Match(cases=cases):
            return any(_completes(case.body) for case in cases) or not any(_catches_all(case) for case in cases)
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return _completes(body)
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            return _completes(finalbody) and (
                _completes([*body, *orelse]) or any(_completes(handler.body) for handler in handlers)
            )
        case _:
            return True


def _catches_all(case: ast.match_case) -> bool:
    match case:
        case ast.match_case(pattern=ast.MatchAs(pattern=None), guard=None):
            return True
        case _:
            return False


def _merge(ends: Sequence[_Reach]) -> _Reach:
    return _Reach(tuple(value for end in ends for value in end.values), passes=any(end.passes for end in ends))


def _log_calls(context: PythonFileContext) -> Iterator[ast.Call]:
    for call in context.nodes(ast.Call):
        match call.func:
            case ast.Attribute(value=receiver, attr=method) if (
                method in LOG_METHODS
                or (method in _BINDING_METHODS and not isinstance(context.parents.get(call), ast.Attribute))
            ) and is_logger_expr(receiver):
                yield call
            case _:
                pass


def _logged_values(call: ast.Call) -> Iterator[ast.expr]:
    yield from call.args
    yield from (field.value for field in call.keywords if field.arg not in _NOT_LOGGED_AS_TEXT)
    current = call.func
    while isinstance(current, ast.Attribute) and isinstance(current.value, ast.Call):
        chained = current.value
        if isinstance(chained.func, ast.Attribute) and chained.func.attr == "bind":
            yield from (field.value for field in chained.keywords)
        current = chained.func


def _is_task_error(call: ast.Call) -> bool:
    match call.func:
        case ast.Attribute(value=receiver, attr="exception"):
            return _takes_only_a_timeout(call) and not is_logger_expr(receiver)
        case _:
            return False


def _takes_only_a_timeout(call: ast.Call) -> bool:
    return all(
        isinstance(argument, ast.Constant) and not isinstance(argument.value, str) for argument in call.args
    ) and all(field.arg == "timeout" for field in call.keywords)


def _rendered_parts(node: ast.expr, imports: ImportIndex) -> Sequence[ast.expr]:
    match node:
        case ast.Call():
            return _rendered_arguments(node, imports)
        case ast.Subscript(slice=ast.Constant(value=str())):
            return ()
        case (
            ast.Attribute(value=value, attr="args")
            | ast.NamedExpr(value=value)
            | ast.Subscript(value=value)
            | ast.Starred(value=value)
            | ast.FormattedValue(value=value)
            | ast.ListComp(elt=value)
            | ast.SetComp(elt=value)
            | ast.GeneratorExp(elt=value)
            | ast.DictComp(value=value)
        ):
            return [value]
        case ast.IfExp(body=body, orelse=orelse):
            return [body, orelse]
        case ast.BinOp(left=left, op=ast.Mod() | ast.Add(), right=right):
            return [left, right]
        case (
            ast.JoinedStr(values=values)
            | ast.BoolOp(values=values)
            | ast.Tuple(elts=values)
            | ast.List(elts=values)
            | ast.Set(elts=values)
            | ast.Dict(values=values)
        ):
            return values
        case _:
            return ()


def _rendered_arguments(call: ast.Call, imports: ImportIndex) -> Sequence[ast.expr]:
    arguments = [*call.args, *(field.value for field in call.keywords)]
    match call.func:
        case ast.Name(id=function) if function in _RENDERERS and imports.builtin_is_unshadowed(function):
            return arguments
        case ast.Attribute(attr="format" | "join"):
            return arguments
        case ast.Attribute(value=value, attr=method) if method in _TEXT_METHODS:
            return [value]
        case _:
            return ()


def _earlier(parent: ast.AST, child: ast.AST) -> Iterator[_Step]:
    certain = [
        statement
        for suite in _suites(parent)
        if child in suite
        for statement in takewhile(lambda statement: statement is not child, suite)
    ]
    if isinstance(parent, ast.Try | ast.TryStar) and child in parent.orelse:
        certain = [*parent.body, *certain]
    yield from (_Step(statement, always_runs=True) for statement in reversed(certain))
    yield from (_Step(statement, always_runs=False) for statement in reversed(_possibly_earlier(parent, child)))


def _possibly_earlier(parent: ast.AST, child: ast.AST) -> Sequence[ast.stmt]:
    match parent:
        case ast.Try(body=body, handlers=handlers) | ast.TryStar(body=body, handlers=handlers) if child in handlers:
            return body
        case ast.Try(finalbody=last) | ast.TryStar(finalbody=last) if child in last:
            return _before_finally(parent)
        case ast.For(body=body) | ast.AsyncFor(body=body) | ast.While(body=body) if (
            child in body or child in parent.orelse
        ):
            return body
        case _:
            return ()


def _suites(parent: ast.AST) -> Sequence[Sequence[ast.stmt]]:
    match parent:
        case ast.Try(body=body, orelse=orelse, finalbody=last) | ast.TryStar(body=body, orelse=orelse, finalbody=last):
            return [body, orelse, last]
        case (
            ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
            | ast.If(body=body, orelse=orelse)
        ):
            return [body, orelse]
        case (
            ast.With(body=body)
            | ast.AsyncWith(body=body)
            | ast.ExceptHandler(body=body)
            | ast.match_case(body=body)
            | ast.FunctionDef(body=body)
            | ast.AsyncFunctionDef(body=body)
            | ast.Module(body=body)
        ):
            return [body]
        case _:
            return []


def _before_finally(statement: ast.Try | ast.TryStar) -> Sequence[ast.stmt]:
    handled = [step for handler in statement.handlers for step in handler.body]
    return [*statement.body, *handled, *statement.orelse]


def _stored(nodes: Sequence[ast.AST], name: str) -> tuple[ast.expr, ...]:
    return tuple(store.value for node in _walk_scope(nodes) for store in _stores(node) if store.name == name)


def _stores(node: ast.AST) -> Iterator[_Store]:
    match node:
        case ast.Assign(targets=targets, value=value):
            for target in targets:
                yield from _paired(target, value)
        case ast.AnnAssign(target=target, value=ast.expr() as value) | ast.NamedExpr(target=target, value=value):
            yield from _paired(target, value)
        case ast.AugAssign(target=ast.Name(id=name) as target, value=value):
            yield _Store(name, value)
            yield _Store(name, target)
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=method)) if method in _FILLING_METHODS:
            for value in (*node.args, *(field.value for field in node.keywords)):
                yield _Store(name, value)
        case _:
            pass


def _paired(target: ast.expr, value: ast.expr) -> Iterator[_Store]:
    match target, value:
        case ast.Name(id=name) | ast.Subscript(value=ast.Name(id=name)), _:
            yield _Store(name, value)
        case ast.Tuple(elts=targets) | ast.List(elts=targets), ast.Tuple(elts=values) | ast.List(elts=values) if len(
            targets
        ) == len(values):
            for part, stored in zip(targets, values, strict=True):
                yield from _paired(part, stored)
        case _:
            pass


def _replaces(statement: ast.stmt, name: str) -> bool:
    match statement:
        case ast.Assign(targets=targets):
            pending: list[ast.expr] = [*targets]
        case ast.AnnAssign(target=target) | ast.Expr(value=ast.NamedExpr(target=target)):
            pending = [target]
        case _:
            return False
    while pending:
        match pending.pop():
            case ast.Name(id=stored) if stored == name:
                return True
            case ast.Tuple(elts=parts) | ast.List(elts=parts):
                pending.extend(parts)
            case ast.Starred(value=part):
                pending.append(part)
            case _:
                pass
    return False


def _names_bound_in(node: ast.AST) -> frozenset[str]:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return frozenset({node.name})
    parts = [*_walk_scope([node])]
    comprehension_targets = [part.target for part in parts if isinstance(part, ast.comprehension)]
    hidden = {*_walk_scope(comprehension_targets)}
    return frozenset(name for part in parts if part not in hidden for name in _names_bound_by(part))


def _names_bound_by(node: ast.AST) -> Iterator[str]:
    match node:
        case (
            ast.Name(id=name, ctx=ast.Store())
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
        ):
            yield name
        case ast.MatchAs(name=str() as name):
            yield name
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            yield from (alias.asname or alias.name.split(".", maxsplit=1)[0] for alias in aliases)
        case _:
            yield from (store.name for store in _stores(node))


def _walk_scope(nodes: Sequence[ast.AST]) -> Iterator[ast.AST]:
    pending = [node for node in reversed(nodes) if not isinstance(node, _SCOPES)]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed([child for child in child_nodes(node) if not isinstance(child, _SCOPES)]))
