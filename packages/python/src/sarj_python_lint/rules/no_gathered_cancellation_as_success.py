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
from sarj_python_lint.rules._ast_index import own_scope, walk as walk_ast
from sarj_python_lint.rules._ast_names import enclosing_scope, terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_ASYNCIO: Final = frozenset({"asyncio"})
_COVERS_CANCELLATION: Final = frozenset({"BaseException", "CancelledError"})
_EXCEPTION_SUFFIXES: Final = ("Error", "Exception", "ExceptionGroup", "Failure", "Interrupt", "Timeout", "Warning")
_LOOKUPS: Final = frozenset({"get", "pop", "popleft"})
_WRAPPERS: Final = frozenset({"create_task", "ensure_future", "shield", "wait_for"})
_MESSAGE: Final = (
    "A cancelled operation passes this check unnoticed: gather returns its CancelledError, which is a BaseException "
    "but not an Exception. Also handle BaseException, and raise what is not an expected failure."
)

_SWEEP: Final = """\
import asyncio


async def sweep(accounts: list[str]) -> None:
    results = await asyncio.gather(*(refresh(account) for account in accounts), return_exceptions=True)
    for account, result in zip(accounts, results, strict=True):
        if isinstance(result, Exception):
            logger.warning("refresh failed", account=account, error_type=type(result).__name__)
"""


@final
class NoGatheredCancellationAsSuccess(Rule):
    id = "no-gathered-cancellation-as-success"
    code = "SARJ861"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Check gathered results for cancellation as well as for ordinary failures.",
        rationale=(
            "asyncio.gather(..., return_exceptions=True) returns the CancelledError of a cancelled child as a value. "
            "CancelledError is a BaseException, not an Exception, so a result that is only checked with "
            "isinstance(result, Exception) is not noticed as a failure. That happens, for example, when the child awaits a "
            "shared task or future that other code cancelled. An `except Exception` around the same await would have let the "
            "cancellation propagate."
        ),
        remediation=(
            "Check isinstance(result, BaseException) where every failure is handled the same way. Where only ordinary "
            "failures are expected, keep the Exception branch and raise any other BaseException after it."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Inspects an import-proven asyncio.gather with a literal return_exceptions=True that is awaited directly, when every argument starts its own operation: a call, or an unpacked comprehension of calls. Tasks passed by name or looked up with get, pop or popleft are not reported, because the same code may have cancelled them on purpose. Any other call is assumed to start new work.",
            "Follows the results in the same function through a loop or comprehension, also inside zip and enumerate, through unpacking into names and through one constant index. Results assigned more than once and results rebound before the check are not followed. A helper that receives the results is not inspected, so a check there is not seen.",
            "Reports isinstance(result, Exception) and an unguarded `case Exception()`. Silent when the result is also checked against BaseException, CancelledError or a class that is not an exception by its name, when a raise outside the failure branches mentions the result, or when the else or wildcard branch itself raises or calls assert_never.",
            "One diagnostic is reported per gather. Tests, test support and generated files are excluded.",
        ),
        examples={
            "cancelled-refresh-is-not-reported": RuleExample(
                title="A cancelled refresh is counted as done",
                outcome=ExampleOutcome.MATCH,
                files={"app/sweep.py": _SWEEP},
                focus_path="app/sweep.py",
                expected_count=1,
                public=True,
            ),
            "every-failure-is-reported": RuleExample(
                title="A cancelled refresh is reported like any other failure",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/sweep.py": _SWEEP.replace("result, Exception", "result, BaseException")},
                focus_path="app/sweep.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "return_exceptions" not in context.symbol_source
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or not all(map(context.imports.builtin_is_unshadowed, ("isinstance", "Exception")))
        ):
            return []
        checks = (
            check
            for gathered in context.nodes(ast.Await)
            if _collects_fresh_failures(gathered.value, context.imports)
            and (check := _incomplete_check(list(_results(gathered, context)))) is not None
        )
        return [
            Diagnostic(
                path=context.path,
                line=check.lineno,
                col=check.col_offset + 1,
                code=self.code,
                message=_MESSAGE,
                severity=Severity.WARNING,
            )
            for check in sorted(checks, key=lambda item: (item.lineno, item.col_offset))
            if not context.suppressions.is_suppressed(check.lineno, self.code)
        ]


@dataclass(frozen=True, slots=True)
class _Result:
    name: str
    region: ast.AST


def _collects_fresh_failures(value: ast.expr, imports: ImportIndex) -> bool:
    match value:
        case ast.Call(func=function, args=[_, *_] as operations, keywords=keywords):
            return (
                any(
                    keyword.arg == "return_exceptions"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is True
                    for keyword in keywords
                )
                and imports.resolves(function, sources=_ASYNCIO, symbol="gather")
                and all(map(_starts_operation, operations))
            )
        case _:
            return False


def _starts_operation(operation: ast.expr) -> bool:
    match operation:
        case ast.Starred(value=ast.GeneratorExp(elt=started) | ast.ListComp(elt=started)):
            return _starts_operation(started)
        case ast.Call(func=function, args=[wrapped, *_]) if terminal_name(function) in _WRAPPERS:
            return _starts_operation(wrapped)
        case ast.Call(func=function):
            return terminal_name(function) not in _LOOKUPS
        case _:
            return False


def _results(gathered: ast.Await, context: PythonFileContext) -> Iterator[_Result]:
    owner = enclosing_scope(context.parents, gathered, (ast.AsyncFunctionDef,))
    if not isinstance(owner, ast.AsyncFunctionDef):
        return
    scope = list(own_scope(owner))
    stored = [node.id for node in scope if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)]
    value: ast.expr = gathered
    parent = context.parents.get(gathered)
    if isinstance(parent, ast.Subscript) and isinstance(parent.slice, ast.Constant):
        value, parent = parent, context.parents.get(parent)
    match parent:
        case ast.Assign(targets=[ast.Name(id=name)]) | ast.AnnAssign(target=ast.Name(id=name)):
            if value is not gathered:
                yield _Result(name, owner)
            elif stored.count(name) == 1:
                yield from _iterated_results(scope, ast.Name(id=name))
        case ast.Assign(targets=[ast.Tuple(elts=targets) | ast.List(elts=targets)]) if value is gathered:
            yield from (_Result(target.id, owner) for target in targets if isinstance(target, ast.Name))
        case _:
            yield from _iterated_results(scope, gathered)


def _iterated_results(scope: Sequence[ast.AST], results: ast.expr) -> Iterator[_Result]:
    for node in scope:
        match node:
            case ast.For(target=target, iter=iterable):
                loops = [(target, iterable)]
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                loops = [(generator.target, generator.iter) for generator in node.generators]
            case _:
                continue
        for target, iterable in loops:
            if (name := _item_name(target, iterable, results)) is not None:
                yield _Result(name, node)


def _item_name(target: ast.expr, iterable: ast.expr, results: ast.expr) -> str | None:
    match target, iterable:
        case ast.Name(id=name), _ if _is_same(iterable, results):
            return name
        case ast.Tuple(elts=[_, item]), ast.Call(func=ast.Name(id="enumerate"), args=[listed, *_]):
            return _item_name(item, listed, results)
        case ast.Tuple(elts=items), ast.Call(func=ast.Name(id="zip"), args=listed) if len(items) == len(listed):
            names = (_item_name(item, source, results) for item, source in zip(items, listed, strict=True))
            return next((name for name in names if name is not None), None)
        case _:
            return None


def _is_same(iterable: ast.expr, results: ast.expr) -> bool:
    return iterable is results or (
        isinstance(iterable, ast.Name) and isinstance(results, ast.Name) and iterable.id == results.id
    )


def _incomplete_check(results: Sequence[_Result]) -> ast.expr | ast.pattern | None:
    found: list[ast.expr | ast.pattern] = []
    for result in results:
        checks = [check for node in walk_ast(result.region) for check in _checks(node, result.name)]
        if any(check.covers_cancellation for check in checks) or _raises_elsewhere(result):
            return None
        found.extend(check.node for check in checks if check.names_exception and not _rebound(result, check.node))
    return min(found, key=_position, default=None)


def _position(node: ast.expr | ast.pattern) -> tuple[int, int]:
    return node.lineno, node.col_offset


def _rebound(result: _Result, check: ast.expr | ast.pattern) -> bool:
    stores = (
        node
        for node in walk_ast(result.region)
        if isinstance(node, ast.Name) and node.id == result.name and isinstance(node.ctx, ast.Store)
    )
    return sum(_position(store) < _position(check) for store in stores) > 1


@dataclass(frozen=True, slots=True)
class _Check:
    node: ast.expr | ast.pattern
    classes: frozenset[str]

    @property
    def covers_cancellation(self) -> bool:
        return any(name in _COVERS_CANCELLATION or not name.endswith(_EXCEPTION_SUFFIXES) for name in self.classes)

    @property
    def names_exception(self) -> bool:
        return "Exception" in self.classes


def _checks(node: ast.AST, name: str) -> Iterator[_Check]:
    match node:
        case ast.Call(func=ast.Name(id="isinstance"), args=[ast.Name(id=checked), classes]) if checked == name:
            yield _Check(node, _class_names(classes))
        case ast.Match(subject=ast.Name(id=checked), cases=cases) if checked == name:
            for case in cases:
                if case.guard is None:
                    yield _Check(case.pattern, _pattern_classes(case.pattern))
                if _is_wildcard(case) and _stops(case.body):
                    yield _Check(case.pattern, _COVERS_CANCELLATION)
        case ast.If() if _stops(_branches(node, name).other):
            yield _Check(node.test, _COVERS_CANCELLATION)
        case _:
            pass


def _class_names(classes: ast.expr) -> frozenset[str]:
    match classes:
        case ast.Tuple(elts=alternatives):
            return frozenset(name for alternative in alternatives for name in _class_names(alternative))
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _class_names(left) | _class_names(right)
        case _:
            return frozenset({terminal_name(classes) or ""})


def _pattern_classes(pattern: ast.pattern) -> frozenset[str]:
    match pattern:
        case ast.MatchClass(cls=kind):
            return _class_names(kind)
        case ast.MatchOr(patterns=alternatives):
            return frozenset(name for alternative in alternatives for name in _pattern_classes(alternative))
        case ast.MatchAs(pattern=ast.pattern() as captured):
            return _pattern_classes(captured)
        case _:
            return frozenset()


def _is_wildcard(case: ast.match_case) -> bool:
    return case.guard is None and isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None


def _stops(statements: Sequence[ast.stmt]) -> bool:
    return any(
        isinstance(statement, ast.Raise)
        or (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and terminal_name(statement.value.func) in {"assert_never", "unreachable"}
        )
        for statement in statements
    )


@dataclass(frozen=True, slots=True)
class _Branches:
    failure: Sequence[ast.stmt] = ()
    other: Sequence[ast.stmt] = ()


def _branches(node: ast.AST, name: str) -> _Branches:
    match node:
        case ast.If(test=ast.UnaryOp(op=ast.Not(), operand=test), body=other, orelse=failure):
            pass
        case ast.If(test=test, body=failure, orelse=other):
            pass
        case ast.Match(subject=ast.Name(id=checked), cases=cases) if checked == name:
            return _Branches([statement for case in cases if not _is_wildcard(case) for statement in case.body])
        case _:
            return _Branches()
    return _Branches(failure, other) if any(True for _ in _checks(test, name)) else _Branches()


def _raises_elsewhere(result: _Result) -> bool:
    handled = {
        raised
        for node in walk_ast(result.region)
        for statement in _branches(node, result.name).failure
        for raised in walk_ast(statement)
        if isinstance(raised, ast.Raise)
    }
    return any(
        isinstance(node, ast.Raise)
        and node not in handled
        and any(isinstance(part, ast.Name) and part.id == result.name for part in walk_ast(node))
        for node in walk_ast(result.region)
    )
