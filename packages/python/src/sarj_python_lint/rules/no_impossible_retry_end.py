import ast
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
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
from sarj_python_lint.rules._ast_index import children, statement_blocks
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._imports import target_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


type _Loop = ast.For | ast.AsyncFor


@dataclass(frozen=True, slots=True)
class _LastInt:
    value: int
    kind: Literal["int"] = "int"


@dataclass(frozen=True, slots=True)
class _LastNone:
    kind: Literal["none"] = "none"


type _LastValue = _LastInt | _LastNone


@dataclass(frozen=True, slots=True)
class _ModuleConstants:
    ints: Mapping[str, int]
    range_shadowed: bool


@dataclass(frozen=True, slots=True)
class _LastIteration:
    target: str
    last: _LastValue
    constants: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class _Flow:
    may_fallthrough: bool
    may_continue: bool


_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_LOOPS: Final = (ast.For, ast.AsyncFor, ast.While)
_TENACITY: Final = frozenset({"tenacity"})
_RETRYERS: Final = frozenset({"Retrying", "AsyncRetrying"})
_AFTER_TENACITY: Final = (
    "Tenacity has returned the result or raised by now, so this line never runs. Give the operation to the retryer "
    "instead of looping over it: `return Retrying(...)(operation)`."
)
_AFTER_ASYNC_TENACITY: Final = (
    "Tenacity has returned the result or raised by now, so this line never runs. Give an `async def` function to the "
    "retryer instead of looping over it: `return await AsyncRetrying(...)(operation)`. Not a lambda: Tenacity would "
    "hand back its coroutine without awaiting or repeating it."
)
_AFTER_LAST_ATTEMPT: Final = (
    "The loop already returns or raises in its last attempt, so this error should never be seen. Loop only over the "
    "attempts that may be repeated, and make the last one after the loop, where its own result or error ends the "
    "function."
)
_PATH: Final = "app/orders.py"
_HEADER: Final = """\
import asyncio
from collections.abc import Awaitable, Callable

ATTEMPTS = 3


async def save_order[T](write: Callable[[], Awaitable[T]]) -> T:
"""


@final
class NoImpossibleRetryEnd(Rule):
    id = "no-impossible-retry-end"
    code = "SARJ875"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not end a retry loop with code that cannot run.",
        rationale=(
            "A retry loop that returns or raises in its last attempt never ends by itself. Type checkers cannot see "
            "that, so a made-up `raise AssertionError` or `return None` follows it. The loop then depends on a "
            "comparison such as `attempt == ATTEMPTS`. If someone changes the range, sets the limit to 0 or repeats a "
            "waiting time, the caller gets an empty `AssertionError`, or a `None` that looks like a result, instead of "
            "the error that happened."
        ),
        remediation=(
            "Loop over the attempts that may be repeated, and make the last attempt after the loop: `return await "
            "write()`. Its error reaches the caller without a check. With Tenacity, give the operation to the retryer: "
            "`return await AsyncRetrying(..., reraise=True)(operation)`. The operation must be an `async def` function. "
            "A lambda, or another callable that only returns an awaitable, comes back un-awaited and is never repeated, "
            "and no type checker reports it. Wrap such a callable: `async def attempt(): return await write()`."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "After a loop over `Retrying(...)` or `AsyncRetrying(...)`, any statement is reported when the "
                "`with attempt:` block ends with `return`. A retryer held in a variable or returned by a function is "
                "not followed, and one with `retry_error_callback` or unpacked options is skipped, because it can end "
                "the loop."
            ),
            (
                "After another `for` loop, `raise AssertionError` and `assert False` are reported when the loop "
                "returns, raises, compares its own variable, and catches an exception or sleeps. Any following "
                "statement is also reported when the loop runs over a provably non-empty constant `range(...)` or "
                "`(..., None)` sequence whose final iteration always returns or raises without falling through or "
                "continuing."
            ),
            "Loops with `break` or `else`, `while` loops, tests, test support code and generated files are excluded.",
        ),
        examples={
            "last-attempt-inside": RuleExample(
                title="The loop has to know which attempt is the last",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: _HEADER
                    + """\
    for attempt in range(ATTEMPTS):
        try:
            return await write()
        except ConnectionError:
            if attempt == ATTEMPTS - 1:
                raise
            await asyncio.sleep(2**attempt)
    raise AssertionError("unreachable")
"""
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "last-attempt-after": RuleExample(
                title="The last attempt ends the function with its own result or error",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: _HEADER
                    + """\
    for attempt in range(ATTEMPTS - 1):
        try:
            return await write()
        except ConnectionError:
            await asyncio.sleep(2**attempt)
    return await write()
"""
                },
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        module_constants = _module_int_constants(context.tree)
        return [
            finding
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            for block in statement_blocks(function.body)
            for finding in self._impossible_ends(
                block,
                context,
                module_constants,
                mutated_nonlocals=_nonlocal_or_global_names(function),
            )
        ]

    def _impossible_ends(
        self,
        block: Sequence[ast.stmt],
        context: PythonFileContext,
        module_constants: _ModuleConstants,
        *,
        mutated_nonlocals: Collection[str],
    ) -> Iterator[Diagnostic]:
        for position, (loop, after) in enumerate(pairwise(block)):
            if not isinstance(loop, (ast.For, ast.AsyncFor)) or loop.orelse or _has_own_break(loop):
                continue
            if _ends_in_tenacity(loop, context.imports):
                message = _AFTER_ASYNC_TENACITY if isinstance(loop, ast.AsyncFor) else _AFTER_TENACITY
            elif (
                _asserts_impossible(block[position + 1 : position + 3]) and _decides_last_attempt(loop)
            ) or _provably_ends_on_last_attempt(loop, module_constants, mutated_nonlocals=mutated_nonlocals):
                message = _AFTER_LAST_ATTEMPT
            else:
                continue
            yield Diagnostic(
                context.path, after.lineno, after.col_offset + 1, self.code, message, severity=Severity.WARNING
            )


def _ends_in_tenacity(loop: _Loop, imports: ImportIndex) -> bool:
    match loop:
        case (
            ast.For(target=ast.Name(id=attempt), iter=ast.Call() as retryer, body=[ast.With() as block])
            | ast.AsyncFor(target=ast.Name(id=attempt), iter=ast.Call() as retryer, body=[ast.With() as block])
        ):
            return (
                imports.resolved_symbol(retryer.func, sources=_TENACITY) in _RETRYERS
                and not any(keyword.arg in {None, "retry_error_callback"} for keyword in retryer.keywords)
                and [ast.unparse(item) for item in block.items] == [attempt]
                and isinstance(block.body[-1], ast.Return)
            )
        case _:
            return False


def _asserts_impossible(after: Sequence[ast.stmt]) -> bool:
    match after:
        case [ast.Assign(targets=[ast.Name(id=name)]), ast.Raise(exc=ast.Call(args=[ast.Name(id=message)]) as error)]:
            return name == message and terminal_name(error.func) == "AssertionError"
        case [ast.Raise(exc=ast.Call(func=error)), *_] | [ast.Raise(exc=ast.Name() as error), *_]:
            return terminal_name(error) == "AssertionError"
        case [ast.Assert(test=ast.Constant(value=False)), *_]:
            return True
        case _:
            return False


def _decides_last_attempt(loop: _Loop) -> bool:
    names = target_names(loop.target)
    nodes = list(_own_nodes(loop.body))
    return (
        any(isinstance(node, ast.Return) for node in nodes)
        and any(isinstance(node, ast.Raise) for node in nodes)
        and any(
            isinstance(node, ast.ExceptHandler)
            or (isinstance(node, ast.Call) and terminal_name(node.func) in {"sleep", "_sleep"})
            for node in nodes
        )
        and any(
            _counts(side, names)
            for node in nodes
            if isinstance(node, ast.Compare)
            for side in (node.left, *node.comparators)
        )
    )


def _counts(side: ast.expr, names: Collection[str]) -> bool:
    match side:
        case ast.Name(id=name):
            return name in names
        case ast.BinOp(left=left, right=right):
            return _counts(left, names) or _counts(right, names)
        case _:
            return False


def _has_own_break(loop: _Loop) -> bool:
    pending: list[ast.AST] = list(loop.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Break):
            return True
        if isinstance(node, _LOOPS):
            pending.extend(node.orelse)
        elif not isinstance(node, _SCOPES):
            pending.extend(children(node))
    return False


def _provably_ends_on_last_attempt(
    loop: _Loop, module_constants: _ModuleConstants, *, mutated_nonlocals: Collection[str]
) -> bool:
    if not isinstance(loop, ast.For) or not isinstance(loop.target, ast.Name):
        return False
    last = _provable_last_value(loop.iter, module_constants)
    if (
        last is None
        or loop.target.id in mutated_nonlocals
        or _rebinds_name(loop.body, loop.target.id)
        or not _decides_last_attempt(loop)
    ):
        return False
    flow = _block_flow(loop.body, _LastIteration(loop.target.id, last, module_constants.ints))
    return not flow.may_fallthrough and not flow.may_continue


def _nonlocal_or_global_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    names: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
    return frozenset(names)


def _module_int_constants(tree: ast.Module) -> _ModuleConstants:
    bindings = _all_binding_counts(tree)
    if bindings["*"] > 0:
        return _ModuleConstants({}, range_shadowed=True)
    constants: dict[str, int] = {}
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value) if bindings[name] == 1:
                resolved = _const_int(value, constants)
                if resolved is not None:
                    constants[name] = resolved
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value) if bindings[name] == 1:
                resolved = _const_int(value, constants)
                if resolved is not None:
                    constants[name] = resolved
            case _:
                pass
    return _ModuleConstants(constants, bindings["range"] > 0)


def _all_binding_counts(tree: ast.Module) -> Counter[str]:
    counts: Counter[str] = Counter()
    for node in ast.walk(tree):
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                counts[name] += 1
            case ast.arg(arg=name):
                counts[name] += 1
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                counts[name] += 1
            case ast.ExceptHandler(name=str() as name):
                counts[name] += 1
            case ast.alias(name=raw, asname=alias):
                counts[alias or raw.split(".", 1)[0]] += 1
            case (
                ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
                | ast.TypeVar(name=str() as name)
                | ast.ParamSpec(name=str() as name)
                | ast.TypeVarTuple(name=str() as name)
            ):
                counts[name] += 1
            case _:
                pass
    return counts


def _provable_last_value(iterable: ast.expr, module_constants: _ModuleConstants) -> _LastValue | None:
    match iterable:
        case ast.Tuple(elts=[*_, ast.Constant(value=None)]) | ast.List(elts=[*_, ast.Constant(value=None)]):
            return _LastNone()
        case ast.Call(func=ast.Name(id="range"), args=args, keywords=[]) if not module_constants.range_shadowed:
            return _range_last_value(args, module_constants.ints)
        case _:
            return None


def _range_last_value(args: Sequence[ast.expr], constants: Mapping[str, int]) -> _LastInt | None:
    values = [_const_int(arg, constants) for arg in args]
    if any(value is None for value in values):
        return None
    ints = [value for value in values if value is not None]
    match ints:
        case [stop] if stop >= 1:
            return _LastInt(stop - 1)
        case [start, stop] if stop > start:
            return _LastInt(stop - 1)
        case [start, stop, step] if step != 0 and (stop - start) * step > 0:
            adjustment = 1 if step > 0 else -1
            return _LastInt(start + ((stop - start - adjustment) // step) * step)
        case _:
            return None


def _const_int(node: ast.expr, env: Mapping[str, int]) -> int | None:
    match node:
        case ast.Constant(value=int() as value) if not isinstance(value, bool):
            return value
        case ast.Name(id=name):
            return env.get(name)
        case ast.UnaryOp(op=ast.UAdd(), operand=operand):
            return _const_int(operand, env)
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            inner = _const_int(operand, env)
            return None if inner is None else -inner
        case ast.BinOp(left=left, op=ast.Add() | ast.Sub() as op, right=right):
            lhs = _const_int(left, env)
            rhs = _const_int(right, env)
            if lhs is None or rhs is None:
                return None
            return lhs + rhs if isinstance(op, ast.Add) else lhs - rhs
        case _:
            return None


def _rebinds_name(statements: Sequence[ast.stmt], target: str) -> bool:
    for node in _enclosing_scope_nodes(statements):
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if name == target:
                return True
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name) if (
                name == target
            ):
                return True
            case ast.ExceptHandler(name=name) if name == target:
                return True
            case ast.alias(name=raw, asname=alias) if (alias or raw.split(".", 1)[0]) == target:
                return True
            case ast.MatchAs(name=name) | ast.MatchStar(name=name) | ast.MatchMapping(rest=name) if name == target:
                return True
            case _:
                pass
    return False


def _enclosing_scope_nodes(statements: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        yield node
        match node:
            case (
                ast.FunctionDef(args=args, decorator_list=decorators)
                | ast.AsyncFunctionDef(args=args, decorator_list=decorators)
            ):
                pending.extend(decorators)
                pending.extend(args.defaults)
                pending.extend(default for default in args.kw_defaults if default is not None)
            case ast.Lambda(args=args):
                pending.extend(args.defaults)
                pending.extend(default for default in args.kw_defaults if default is not None)
            case ast.ClassDef(bases=bases, keywords=keywords, decorator_list=decorators):
                pending.extend(decorators)
                pending.extend(bases)
                pending.extend(keywords)
            case _:
                pending.extend(children(node))


def _block_flow(statements: Sequence[ast.stmt], iteration: _LastIteration) -> _Flow:
    may_continue = False
    for statement in statements:
        step = _stmt_flow(statement, iteration)
        may_continue = may_continue or step.may_continue
        if not step.may_fallthrough:
            return _Flow(may_fallthrough=False, may_continue=may_continue)
    return _Flow(may_fallthrough=True, may_continue=may_continue)


def _stmt_flow(statement: ast.stmt, iteration: _LastIteration) -> _Flow:
    match statement:
        case ast.Return() | ast.Raise():
            return _Flow(may_fallthrough=False, may_continue=False)
        case ast.Continue() | ast.Break():
            return _Flow(may_fallthrough=False, may_continue=True)
        case ast.If(test=test, body=body, orelse=orelse):
            verdict = _eval_condition(test, iteration)
            if verdict is True:
                return _block_flow(body, iteration)
            if verdict is False:
                return _block_flow(orelse, iteration)
            body_flow = _block_flow(body, iteration)
            else_flow = _block_flow(orelse, iteration)
            return _Flow(
                may_fallthrough=body_flow.may_fallthrough or else_flow.may_fallthrough,
                may_continue=body_flow.may_continue or else_flow.may_continue,
            )
        case ast.Try() | ast.TryStar():
            return _try_flow(statement, iteration)
        case ast.With(body=body) | ast.AsyncWith(body=body):
            body_flow = _block_flow(body, iteration)
            return _Flow(may_fallthrough=True, may_continue=body_flow.may_continue)
        case ast.For(orelse=orelse) | ast.AsyncFor(orelse=orelse) | ast.While(orelse=orelse):
            return _Flow(may_fallthrough=True, may_continue=_block_flow(orelse, iteration).may_continue)
        case ast.Match(cases=cases):
            return _Flow(may_fallthrough=True, may_continue=any(_has_own_continue(case.body) for case in cases))
        case _:
            return _Flow(may_fallthrough=True, may_continue=False)


def _try_flow(statement: ast.Try | ast.TryStar, iteration: _LastIteration) -> _Flow:
    body_flow = _block_flow(statement.body, iteration)
    if body_flow.may_fallthrough and statement.orelse:
        else_flow = _block_flow(statement.orelse, iteration)
        normal = _Flow(
            may_fallthrough=else_flow.may_fallthrough,
            may_continue=body_flow.may_continue or else_flow.may_continue,
        )
    else:
        normal = body_flow
    handler_flows = [_block_flow(handler.body, iteration) for handler in statement.handlers]
    may_fallthrough = normal.may_fallthrough or any(flow.may_fallthrough for flow in handler_flows)
    may_continue = normal.may_continue or any(flow.may_continue for flow in handler_flows)
    if statement.finalbody:
        final_flow = _block_flow(statement.finalbody, iteration)
        may_continue = may_continue or final_flow.may_continue
        if not final_flow.may_fallthrough:
            return _Flow(may_fallthrough=False, may_continue=may_continue)
    return _Flow(may_fallthrough=may_fallthrough, may_continue=may_continue)


def _eval_condition(test: ast.expr, iteration: _LastIteration) -> bool | None:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            inner = _eval_condition(operand, iteration)
            return None if inner is None else not inner
        case ast.BoolOp(op=op, values=values):
            return _eval_bool_op(op, values, iteration)
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _eval_comparison(left, op, right, iteration)
        case ast.Name(id=name) if name == iteration.target and isinstance(iteration.last, _LastNone):
            return False
        case _:
            return None


def _eval_bool_op(op: ast.boolop, values: Sequence[ast.expr], iteration: _LastIteration) -> bool | None:
    parts = [_eval_condition(value, iteration) for value in values]
    short_circuit = isinstance(op, ast.Or)
    if any(part is short_circuit for part in parts):
        return short_circuit
    if all(part is (not short_circuit) for part in parts):
        return not short_circuit
    return None


def _eval_comparison(left: ast.expr, op: ast.cmpop, right: ast.expr, iteration: _LastIteration) -> bool | None:
    match iteration.last:
        case _LastInt(value=last_int):
            env = {**iteration.constants, iteration.target: last_int}
            lhs = _const_int(left, env)
            rhs = _const_int(right, env)
            if lhs is None or rhs is None:
                return None
            return _apply_int_cmp(op, lhs, rhs)
        case _LastNone():
            return _eval_none_cmp(left, op, right, iteration.target)


def _apply_int_cmp(op: ast.cmpop, lhs: int, rhs: int) -> bool | None:
    match op:
        case ast.Lt():
            return lhs < rhs
        case ast.LtE():
            return lhs <= rhs
        case ast.Gt():
            return lhs > rhs
        case ast.GtE():
            return lhs >= rhs
        case ast.Eq():
            return lhs == rhs
        case ast.NotEq():
            return lhs != rhs
        case _:
            return None


def _eval_none_cmp(left: ast.expr, op: ast.cmpop, right: ast.expr, target: str) -> bool | None:
    matches_pair = (
        isinstance(left, ast.Name) and left.id == target and isinstance(right, ast.Constant) and right.value is None
    ) or (isinstance(right, ast.Name) and right.id == target and isinstance(left, ast.Constant) and left.value is None)
    if not matches_pair:
        return None
    match op:
        case ast.Is() | ast.Eq():
            return True
        case ast.IsNot() | ast.NotEq():
            return False
        case _:
            return None


def _has_own_continue(statements: Sequence[ast.stmt]) -> bool:
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Continue, ast.Break)):
            return True
        if isinstance(node, _LOOPS):
            pending.extend(node.orelse)
        elif not isinstance(node, _SCOPES):
            pending.extend(children(node))
    return False


def _own_nodes(statements: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPES):
            pending.extend(children(node))
